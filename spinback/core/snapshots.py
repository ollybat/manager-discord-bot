"""Nightly copies of the bot's database: one on the Railway volume, and one in a Railway bucket.

Railway's own volume backups need the Pro plan, so the bot keeps its own. Once a day it writes a consistent
SQLite copy to backups/ beside the database and keeps the newest BACKUP_KEEP (default 7). Those protect against
a bad change or a corrupted file, but they live on the same disk. So each one also goes to a Railway bucket
(the BACKUP_* variables), which keeps the last 7 days and one copy for each of the last 4 weeks. The bot owner can
download a fresh copy with /backup. BACKUPS=0 turns the copies off.

To go back to a copy, set RESTORE_BACKUP on the service to `latest` or to a day (2026-12-23). The bot puts it back
while it starts, once per value, and keeps what was there as backups/before-restore-<time>.sqlite3. When the volume
has no database at all (a new or lost volume), the newest copy comes back by itself.
"""

from __future__ import annotations

import gzip
import io
import logging
import os
import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from spinback.core.bucket import Bucket, BucketError

log = logging.getLogger("spinback-manager")
NAME = re.compile(r"^manager-(\d{4}-\d{2}-\d{2})\.sqlite3$")
BUCKET_KEY = re.compile(r"^manager/(\d{4}-\d{2}-\d{2})\.sqlite3\.gz$")
BUCKET_DAYS = 7
BUCKET_WEEKS = 4
UPLOAD_LIMIT = 9 * 1024 * 1024  # under Discord's 10 MB attachment limit for bots


def enabled() -> bool:
    return os.getenv("BACKUPS", "1").strip().lower() not in {"0", "false", "off", "no"}


def keep() -> int:
    try:
        return max(1, int(os.getenv("BACKUP_KEEP", "7")))
    except ValueError:
        return 7


def folder(database: Any) -> Path:
    return Path(database.path).parent / "backups"


def existing(database: Any) -> list[Path]:
    """Snapshots on disk, newest first."""
    where = folder(database)
    if not where.is_dir():
        return []
    return sorted((path for path in where.iterdir() if NAME.match(path.name)), reverse=True)


def take(database: Any, now: datetime | None = None, *, limit: int | None = None) -> Path | None:
    """Today's snapshot (skipped when it already exists), then delete all but the newest `limit`."""
    now = now or datetime.now(UTC)
    target = folder(database) / f"manager-{now:%Y-%m-%d}.sqlite3"
    made = None
    if not target.exists():
        partial = target.with_suffix(".partial")
        database.backup(partial)
        partial.replace(target)  # never leave a half-written file that looks like a snapshot
        made = target
        log.info("Saved database snapshot %s (%.1f MB)", target.name, target.stat().st_size / 1_048_576)
    for old in existing(database)[limit or keep() :]:
        try:
            old.unlink()
        except OSError:
            log.warning("Could not delete old snapshot %s", old)
    return made


def latest_upload(database: Any) -> tuple[str, bytes] | None:
    """A fresh copy of the database, gzipped for upload; None when it is too big for Discord."""
    where = folder(database)
    fresh = where / "manager-download.partial"
    database.backup(fresh)
    try:
        packed = gzip.compress(fresh.read_bytes(), compresslevel=9)
    finally:
        fresh.unlink(missing_ok=True)
    if len(packed) > UPLOAD_LIMIT:
        return None
    return f"spinback-manager-{datetime.now(UTC):%Y-%m-%d-%H%M}.sqlite3.gz", packed


def as_file(name: str, data: bytes):
    import discord

    return discord.File(io.BytesIO(data), filename=name)


def worth_keeping(days: Iterable[str]) -> set[str]:
    """The newest 7 days that have a copy, and the newest copy of each of the last 4 weeks that have one."""
    newest = sorted(days, reverse=True)
    weeks: dict[tuple[int, int], str] = {}
    for day in newest:
        year, week, _ = date.fromisoformat(day).isocalendar()
        weeks.setdefault((year, week), day)
    return {*newest[:BUCKET_DAYS], *list(weeks.values())[:BUCKET_WEEKS]}


class Offsite:
    """The copies in the Railway bucket. Without a bucket it does nothing."""

    def __init__(self, bucket: Bucket | None) -> None:
        self.bucket = bucket
        self.newest: str | None = None
        self.count = 0
        self.error: str | None = None

    @staticmethod
    def _key(day: str) -> str:
        return f"manager/{day}.sqlite3.gz"

    def days(self) -> list[str]:
        """The days that have a copy in the bucket, newest first."""
        if self.bucket is None:
            return []
        found = (BUCKET_KEY.match(key) for key in self.bucket.keys("manager/"))
        return sorted((match.group(1) for match in found if match), reverse=True)

    def download(self, day: str) -> bytes:
        assert self.bucket is not None
        return gzip.decompress(self.bucket.get(self._key(day)))

    def sync(self, database: Any) -> str | None:
        """Put the newest nightly copy in the bucket if it isn't there yet, then clean up old ones. Never raises."""
        copies = existing(database)
        if self.bucket is None or not copies:
            return None
        day = NAME.match(copies[0].name).group(1)
        if day == self.newest and not self.error:
            return None
        try:
            days = self.days()
            saved = day not in days
            if saved:
                packed = gzip.compress(copies[0].read_bytes(), compresslevel=9)
                self.bucket.put(self._key(day), packed)
                log.info("Saved the copy of %s to the Railway bucket (%.1f MB)", day, len(packed) / 1_048_576)
                days.append(day)
            keep_days = worth_keeping(days)
            for old in set(days) - keep_days:
                self.bucket.delete(self._key(old))
        except (BucketError, OSError) as error:
            self.error = str(error)
            log.error("Backup to the Railway bucket failed: %s", error)
            return None
        self.newest, self.count, self.error = max(keep_days), len(keep_days), None
        return day if saved else None

    def note(self) -> str:
        """One line about the bucket for the owner's /backup."""
        if self.bucket is None:
            return "Railway bucket: not set up, so there is no copy away from the volume."
        if self.error:
            return f"⚠️ Railway bucket: the last try failed ({self.error})."
        if self.newest is None:
            return "Railway bucket: none yet (the first is made within an hour of starting)."
        return f"Copies in the Railway bucket: **{self.count}** (newest `{self.newest}`)."


def _check(path: Path) -> None:
    """Raise unless `path` is a whole SQLite database of this bot."""
    with closing(sqlite3.connect(path)) as copy:
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("it is damaged")
        copy.execute("SELECT version FROM schema_migrations LIMIT 1").fetchone()


def restore(database: Any, offsite: Offsite, which: str = "latest") -> str:
    """Put a copy back and return its day. The copy is checked first; only then does the live file move aside."""
    path = Path(database.path)
    wanted = which.lower().replace("-", "")
    sources = [(NAME.match(file.name).group(1), file.read_bytes) for file in existing(database)]
    trouble: Exception | None = None
    try:
        sources += [(day, lambda day=day: offsite.download(day)) for day in offsite.days()]
    except BucketError as error:  # the copies on the volume may still have it
        trouble = error
    days = {day for day, _ in sources if wanted in ("latest", day.replace("-", ""))}
    if not days:
        raise trouble or LookupError("there is no copy " + ("yet" if wanted == "latest" else f"for {which}"))
    day = max(days)
    where = folder(database)
    where.mkdir(parents=True, exist_ok=True)
    partial = where / "restore.partial"
    for load in (load for found, load in sources if found == day):
        try:
            partial.write_bytes(load())
            _check(partial)
            break
        except (BucketError, OSError, EOFError, sqlite3.Error) as error:
            trouble = error
            partial.unlink(missing_ok=True)
    else:
        raise RuntimeError(f"the copy of {day} can't be used: {trouble}")
    aside = where / f"before-restore-{datetime.now(UTC):%Y%m%dT%H%M%S}.sqlite3"
    for ending in ("-wal", "-shm", ""):  # SQLite keeps its newest changes in the first two
        live = path.with_name(path.name + ending)
        if live.exists():
            live.replace(aside.with_name(aside.name + ending))
    partial.replace(path)
    for old in sorted(where.glob("before-restore-*.sqlite3"), reverse=True)[2:]:
        for ending in ("-wal", "-shm", ""):
            old.with_name(old.name + ending).unlink(missing_ok=True)
    return day


def restore_if_needed(
    database: Any, offsite: Offsite, *, wanted: str | None = None, on_volume: bool | None = None
) -> str | None:
    """Runs before the database is opened. Never stops the bot from starting."""
    path = Path(database.path)
    marker = path.parent / ".restored"
    asked = (os.getenv("RESTORE_BACKUP", "") if wanted is None else wanted).strip()
    try:
        done = marker.read_text(encoding="utf-8").strip() if marker.exists() else ""
        if asked and asked == done:
            return None
        if not asked:
            marker.unlink(missing_ok=True)
            if on_volume is None:
                on_volume = bool(os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").strip())
            if path.exists() or not on_volume:
                return None
        day = restore(database, offsite, asked or "latest")
        if asked:
            marker.write_text(asked + "\n", encoding="utf-8")
    except Exception as error:
        # A brand-new bot has no copies yet; that is not worth an error.
        if asked or not isinstance(error, LookupError):
            log.error("The backup was not restored: %s. Starting with the data on the volume.", error)
        return None
    log.info("Restored the backup of %s", day)
    return day

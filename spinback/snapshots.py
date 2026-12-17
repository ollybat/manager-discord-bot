"""Nightly copies of the bot's database, kept next to it on the Railway volume.

Railway's own volume backups need the Pro plan, so the bot keeps its own: once a day it writes a consistent
SQLite copy to backups/ beside the database and keeps the newest BACKUP_KEEP (default 7). They protect
against a bad change or a corrupted file. They live on the same volume, so the bot owner can also download
one with /backup and keep it somewhere else. BACKUPS=0 turns the copies off.
"""

from __future__ import annotations

import gzip
import io
import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("spinback-manager")
NAME = re.compile(r"^manager-(\d{4}-\d{2}-\d{2})\.sqlite3$")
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

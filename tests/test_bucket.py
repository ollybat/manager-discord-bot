"""Copies in the Railway bucket: signing, uploads, clean-up and putting one back."""

import gzip
import hashlib
import io
import re
import sqlite3
import tempfile
import unittest
import urllib.error
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlsplit

from spinback.core import bucket as bucket_module
from spinback.core import snapshots
from spinback.core.bucket import Bucket, BucketError, signed_headers
from spinback.core.database import Database
from spinback.core.snapshots import Offsite

SETTINGS = {
    "BACKUP_ENDPOINT": "https://files.test",
    "BACKUP_BUCKET": "spinback",
    "BACKUP_ACCESS_KEY_ID": "key",
    "BACKUP_SECRET_ACCESS_KEY": "hush",
}


class FakeStorage:
    """Stands in for the network: checks what a real bucket checks and keeps the files in a dict."""

    def __init__(self, page=1000):
        self.files = {}
        self.asked = []
        self.page = page
        self.fail = lambda method, key: None

    def open(self, request, timeout=None):
        url = urlsplit(request.full_url)
        key = unquote(url.path[1:])
        method = request.get_method()
        body = request.data or b""
        self.asked.append(f"{method} {key}")
        headers = {name.lower(): value for name, value in request.header_items()}
        problem = self.fail(method, key)
        if isinstance(problem, Exception):
            raise problem
        if not problem and url.netloc != "spinback.files.test":
            problem = 400
        if not problem and not headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=key/"):
            problem = 403
        if not problem and headers["x-amz-content-sha256"] != hashlib.sha256(body).hexdigest():
            problem = 400
        if not problem and method == "GET" and key and key not in self.files:
            problem = 404
        if problem:
            answer = b"<Error><Code>Refused</Code><Message>secret detail</Message></Error>"
            raise urllib.error.HTTPError(request.full_url, problem, "no", {}, io.BytesIO(answer))
        if method == "PUT":
            self.files[key] = body
        elif method == "DELETE":
            self.files.pop(key, None)
        elif key:
            return io.BytesIO(self.files[key])
        else:
            return io.BytesIO(self.listing(parse_qs(url.query)).encode())
        return io.BytesIO(b"")

    def listing(self, query):
        names = sorted(name for name in self.files if name.startswith(query["prefix"][0]))
        start = int(query.get("continuation-token", ["0/"])[0].rstrip("/"))
        more = start + self.page < len(names)
        rows = "".join(f"<Contents><Key>{name}</Key></Contents>" for name in names[start : start + self.page])
        token = f"<NextContinuationToken>{start + self.page}&#x2f;</NextContinuationToken>" if more else ""
        return f"<ListBucketResult><IsTruncated>{str(more).lower()}</IsTruncated>{token}{rows}</ListBucketResult>"


class SigningTests(unittest.TestCase):
    def test_requests_are_signed_like_the_examples_in_the_aws_documentation(self):
        def signature(method, path, **options):
            headers = signed_headers(
                method,
                "https://examplebucket.s3.amazonaws.com" + path,
                key_id="AKIAIOSFODNN7EXAMPLE",
                secret="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                region="us-east-1",
                now=datetime(2013, 5, 24, tzinfo=UTC),
                **options,
            )
            return headers["Authorization"].split("Signature=")[1]

        self.assertEqual(
            signature("GET", "/test.txt", headers={"Range": "bytes=0-9"}),
            "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41",
        )
        self.assertEqual(
            signature(
                "PUT",
                "/test%24file.text",
                body=b"Welcome to Amazon S3.",
                headers={
                    "Date": "Fri, 24 May 2013 00:00:00 GMT",
                    "x-amz-storage-class": "REDUCED_REDUNDANCY",
                },
            ),
            "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd",
        )
        self.assertEqual(
            signature("GET", "/?max-keys=2&prefix=J"),
            "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7",
        )

    def test_the_bucket_is_off_until_every_setting_is_there(self):
        ready = Bucket.from_env(SETTINGS)
        self.assertEqual((ready.name, ready.region), ("spinback", "auto"))
        self.assertNotIn("hush", repr(ready))
        self.assertIsNone(Bucket.from_env({}))
        for name in SETTINGS:
            self.assertIsNone(Bucket.from_env({**SETTINGS, name: " "}), name)
        self.assertIsNone(Bucket.from_env({**SETTINGS, "BACKUP_ENDPOINT": "files.test"}))


class OffsiteTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.storage = FakeStorage()
        patcher = patch.object(bucket_module, "_opener", self.storage)
        patcher.start()
        self.addCleanup(patcher.stop)

    def database(self, name="one", note="saved"):
        database = Database(self.root / name / "manager.sqlite3")
        if note:
            database.migrate()
            database.audit(1, None, 5, note)
        return database

    def offsite(self):
        return Offsite(Bucket("https://files.test", "spinback", "key", "hush", wait=lambda seconds: None))

    def notes(self, database):
        connection = sqlite3.connect(database.path)
        try:
            return [row[0] for row in connection.execute("SELECT action FROM audit_log ORDER BY rowid")]
        finally:
            connection.close()

    def test_a_copy_goes_to_the_bucket_once_a_day_and_old_ones_go(self):
        database, offsite = self.database(), self.offsite()
        self.storage.page = 4
        self.storage.files["rce/20261101T000000Z/manifest.json"] = b"the other bot"
        start = datetime(2026, 11, 1, 3, tzinfo=UTC)
        for day in range(40):
            snapshots.take(database, start + timedelta(days=day))
            self.assertEqual(offsite.sync(database), f"{start + timedelta(days=day):%Y-%m-%d}")
            self.assertIsNone(offsite.sync(database))  # an hour later: nothing to do
        days = offsite.days()
        self.assertEqual(days[:7], [f"2026-12-{day:02}" for day in range(10, 3, -1)])
        self.assertEqual(days[7:], ["2026-11-29", "2026-11-22"])
        self.assertIn("rce/20261101T000000Z/manifest.json", self.storage.files)
        self.assertIn("**9** (newest `2026-12-10`)", offsite.note())
        self.assertIsNone(self.offsite().sync(database), "a restart doesn't upload the same day again")

    def test_a_bot_that_was_off_for_months_keeps_what_it_has(self):
        old = ["2026-01-01", "2026-01-02"]
        self.assertEqual(snapshots.worth_keeping(old), set(old))
        many = [f"{date(2026, 1, 1) + timedelta(days=day)}" for day in range(100)]
        self.assertLessEqual(len(snapshots.worth_keeping(many)), 11)

    def test_a_failing_bucket_is_tried_again_and_nothing_secret_is_logged(self):
        database, offsite = self.database(), self.offsite()
        snapshots.take(database)
        hiccups = [503, urllib.error.URLError("timed out")]
        self.storage.fail = lambda method, key: hiccups.pop() if method == "PUT" and hiccups else None
        self.assertIsNotNone(offsite.sync(database))
        self.storage.files.clear()
        self.storage.asked.clear()
        self.storage.fail = lambda method, key: 403
        refused = self.offsite()
        with self.assertLogs("spinback-manager", "ERROR") as logs:
            self.assertIsNone(refused.sync(database))
        self.assertEqual(len(self.storage.asked), 1, "a refusal is not tried again")
        self.assertIn("the bucket answered 403 (Refused) to GET /", logs.output[0])
        self.assertNotRegex(logs.output[0], "hush|secret detail")
        self.assertIn("the last try failed", refused.note())
        self.storage.fail = lambda method, key: None
        self.assertIsNotNone(refused.sync(database))
        self.assertNotIn("failed", refused.note())
        self.storage.fail = lambda method, key: urllib.error.URLError("no such host")
        with self.assertRaisesRegex(BucketError, "could not be reached: no such host"):
            offsite.days()

    def test_without_a_bucket_nothing_happens(self):
        database = self.database()
        snapshots.take(database)
        off = Offsite(None)
        self.assertIsNone(off.sync(database))
        self.assertIn("not set up", off.note())
        self.assertEqual(self.storage.asked, [])

    def test_restore_works_once_per_value_and_keeps_what_was_there(self):
        database, offsite = self.database(), self.offsite()
        snapshots.take(database, datetime(2026, 12, 22, 3, tzinfo=UTC))
        offsite.sync(database)
        database.audit(1, None, 5, "a mistake")
        snapshots.take(database, datetime(2026, 12, 23, 3, tzinfo=UTC))
        for copy in snapshots.existing(database):
            copy.unlink()  # only the bucket has the 22nd
        put_back = snapshots.restore_if_needed
        self.assertIsNone(put_back(database, offsite, wanted="", on_volume=True))
        self.assertEqual(put_back(database, offsite, wanted="2026-12-22", on_volume=True), "2026-12-22")
        self.assertEqual(self.notes(database), ["saved"])
        aside = list(snapshots.folder(database).glob("before-restore-*.sqlite3"))
        self.assertEqual(len(aside), 1)
        self.assertEqual(self.notes(Database(aside[0])), ["saved", "a mistake"])
        self.assertEqual(snapshots.existing(database), [], "what was set aside is not a nightly copy")
        database.audit(1, None, 5, "after the restore")
        self.assertIsNone(
            put_back(database, offsite, wanted="2026-12-22", on_volume=True), "not again on a restart"
        )
        self.assertEqual(self.notes(database), ["saved", "after the restore"])
        put_back(database, offsite, wanted="", on_volume=True)  # the setting is taken away: usable again
        self.assertEqual(put_back(database, offsite, wanted="LATEST", on_volume=True), "2026-12-22")

    def test_the_copies_on_the_volume_are_used_when_the_bucket_is_down(self):
        database, offsite = self.database(), self.offsite()
        snapshots.take(database, datetime(2026, 12, 22, 3, tzinfo=UTC))
        database.audit(1, None, 5, "a mistake")
        self.storage.fail = lambda method, key: 500
        self.assertEqual(snapshots.restore(database, offsite, "20261222"), "2026-12-22")
        self.assertEqual(self.notes(database), ["saved"])

    def test_a_damaged_copy_never_replaces_the_live_database(self):
        database, offsite = self.database(), self.offsite()
        for bad in (b"not gzip", gzip.compress(b"not a database"), gzip.compress(b"")):
            self.storage.files["manager/2026-12-22.sqlite3.gz"] = bad
            with self.assertLogs("spinback-manager", "ERROR") as logs:
                self.assertIsNone(
                    snapshots.restore_if_needed(database, offsite, wanted="2026-12-22", on_volume=True)
                )
            self.assertRegex(logs.output[0], "not restored: the copy of 2026-12-22 can't be used")
        with self.assertLogs("spinback-manager", "ERROR") as logs:
            snapshots.restore_if_needed(database, offsite, wanted="2026-01-01", on_volume=True)
        self.assertIn("there is no copy for 2026-01-01", logs.output[0])
        self.assertEqual(self.notes(database), ["saved"])
        self.assertFalse(list(snapshots.folder(database).glob("*restore*")))

    def test_an_empty_volume_fills_itself_and_a_new_bot_just_starts(self):
        fresh, offsite = self.database("fresh", note=None), self.offsite()
        with self.assertNoLogs("spinback-manager", "ERROR"):
            self.assertIsNone(snapshots.restore_if_needed(fresh, offsite, wanted="", on_volume=True))
        saved = self.database()
        snapshots.take(saved)
        offsite.sync(saved)
        self.assertIsNone(snapshots.restore_if_needed(fresh, offsite, wanted="", on_volume=False))
        self.assertFalse(fresh.path.exists(), "only a volume fills itself")
        self.assertIsNotNone(snapshots.restore_if_needed(fresh, offsite, wanted="", on_volume=True))
        self.assertEqual(self.notes(fresh), ["saved"])
        fresh.migrate()

    def test_a_copy_goes_back_before_discord_and_the_health_page_starts_first(self):
        source = Path("spinback/bot.py").read_text(encoding="utf-8").split("def run():", 1)[1]
        order = [source.index(step) for step in ("restore_if_needed(", "health_server.start()", "bot.run(")]
        self.assertEqual(order, sorted(order))
        hook = Path("spinback/client.py").read_text(encoding="utf-8").split("async def setup_hook", 1)[1]
        self.assertIsNone(re.search(r"health_server\.start", hook))


if __name__ == "__main__":
    unittest.main()

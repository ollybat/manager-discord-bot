import gzip
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from spinback.commands.guides import BOT_OWNER, COMMAND_ACCESS
from spinback.core import snapshots
from spinback.core.database import Database


def database(tmp):
    db = Database(Path(tmp) / "manager.sqlite3")
    db.migrate()
    db.audit(1, None, 5, "test_event")
    return db


class SnapshotTests(unittest.TestCase):
    def test_one_copy_a_day_and_old_ones_are_pruned(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = database(tmp)
            start = datetime(2026, 12, 1, 3, tzinfo=UTC)
            made = snapshots.take(db, start, limit=3)
            self.assertEqual(made.name, "manager-2026-12-01.sqlite3")
            self.assertIsNone(snapshots.take(db, start + timedelta(hours=5), limit=3))  # same day: skipped
            for day in range(1, 6):
                snapshots.take(db, start + timedelta(days=day), limit=3)
            names = [path.name for path in snapshots.existing(db)]
            self.assertEqual(
                names,
                ["manager-2026-12-06.sqlite3", "manager-2026-12-05.sqlite3", "manager-2026-12-04.sqlite3"],
            )
            self.assertFalse(list(snapshots.folder(db).glob("*.partial")))
            with sqlite3.connect(snapshots.existing(db)[0]) as copy:
                self.assertEqual(copy.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], 1)

    def test_download_is_a_readable_gzipped_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = database(tmp)
            name, data = snapshots.latest_upload(db)
            self.assertTrue(name.endswith(".sqlite3.gz"))
            restored = Path(tmp) / "restored.sqlite3"
            restored.write_bytes(gzip.decompress(data))
            with sqlite3.connect(restored) as copy:
                self.assertEqual(copy.execute("SELECT action FROM audit_log").fetchone()[0], "test_event")
            self.assertFalse(list(snapshots.folder(db).glob("*.partial")))

    def test_settings_and_access(self):
        self.assertEqual(COMMAND_ACCESS["backup"], BOT_OWNER)
        self.assertGreaterEqual(snapshots.keep(), 1)


if __name__ == "__main__":
    unittest.main()

import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import app
import scansummary

DAY = scansummary.DAY_NS


def make_db(path, files):
    """files: (kind, advice, size, mtime_ns)"""
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE files_raw (id INTEGER PRIMARY KEY, kind TEXT, advice TEXT, size INTEGER, mtime INTEGER)')
        db.executemany('INSERT INTO files_raw (kind, advice, size, mtime) VALUES (?, ?, ?, ?)', files)
    db.close()


class ScanSummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'scan-test.sqlite'
        self.now = time.time_ns()
        make_db(self.db, [
            ('video', 'amber', 100, self.now - 2 * DAY),
            ('video', 'amber', 50, self.now - 2 * DAY),
            ('library', 'red', 70, self.now - 60 * DAY),
            ('log', 'green', 30, self.now - 200 * DAY),
            ('other', 'red', 5, self.now - 900 * DAY),
            ('other', 'red', 1, -5 * DAY),  # before 1970
        ])

    def tearDown(self):
        self.tmp.cleanup()

    def cutoffs(self):
        return tuple(self.now - days * DAY for days in (30, 90, 365))

    def test_totals_match_adding_up_the_database(self):
        rows = scansummary.build(self.db)
        self.assertEqual(scansummary.by_kind(rows)[0], ('video', 150, 2))
        self.assertEqual(scansummary.by_age_band(rows, self.cutoffs()),
                         {0: (150, 2), 1: (70, 1), 2: (30, 1), 3: (6, 2)})
        self.assertEqual(scansummary.by_advice(rows), {'amber': (150, 2), 'red': (76, 3), 'green': (30, 1)})
        self.assertEqual(scansummary.by_advice(rows, kind='other'), {'red': (6, 2)})
        self.assertEqual(scansummary.by_advice(rows, band=3, cutoffs=self.cutoffs()), {'red': (6, 2)})

    def test_sidecar_is_reused_until_the_database_changes(self):
        scansummary.build(self.db)
        self.assertTrue(scansummary.summary_path(self.db).name.endswith('.sqlite.summary.json'))
        self.assertIsNotNone(scansummary.load(self.db))
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO files_raw (kind, advice, size, mtime) VALUES ('doc', 'amber', 1, 0)")
        db.close()
        os.utime(self.db, ns=(time.time_ns(), time.time_ns() + 10 ** 9))
        self.assertIsNone(scansummary.load(self.db), 'a stale summary must not be used')

    def test_removing_a_scan_removes_its_summary(self):
        scansummary.build(self.db)
        app.remove_database(self.db)
        self.assertFalse(scansummary.summary_path(self.db).exists())


if __name__ == '__main__':
    unittest.main()

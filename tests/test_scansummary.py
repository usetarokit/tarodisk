import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app
import devpages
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

    def test_age_bands_match_the_file_list_on_the_boundary_day(self):
        # A file 30 days old to the hour lands in the same band in the chart and in the list it opens.
        now = time.time()
        files = [('doc', 'amber', 1, int((now - 30 * 86_400 + offset) * 1e9))
                 for offset in (-7200, -60, 0, 60, 7200, 40_000, -40_000)]
        database = Path(self.tmp.name) / 'boundary.sqlite'
        make_db(database, files)
        cutoffs = scansummary.age_cutoffs(now)
        chart = scansummary.by_age_band(scansummary.build(database), cutoffs)
        with sqlite3.connect(database) as db:
            for band in range(4):
                listed = db.execute('SELECT count(*) FROM files_raw WHERE (CASE WHEN mtime > ? THEN 0 WHEN mtime > ? '
                                    'THEN 1 WHEN mtime > ? THEN 2 ELSE 3 END) = ?', (*cutoffs, band)).fetchone()[0]
                self.assertEqual(listed, chart.get(band, (0, 0))[1], band)
        db.close()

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

    def test_refresh_summary_invalidates_cache_sidecar_and_token(self):
        scansummary.build(self.db)
        self.assertTrue(scansummary.summary_path(self.db).is_file())
        controller = app.App.__new__(app.App)
        controller.database = self.db
        controller.summary_rows = [('old',)]
        controller.summary_token = 2
        controller.viz_cache = ('key', {'data': 1})
        controller.start_summary = Mock()
        controller.refresh_summary()
        self.assertIsNone(controller.summary_rows)
        self.assertIsNone(controller.viz_cache)
        self.assertEqual(controller.summary_token, 3)
        self.assertFalse(scansummary.summary_path(self.db).exists())
        controller.start_summary.assert_called_once_with(self.db)

    def test_devpages_settings_delegates_to_locked_i18n_store(self):
        with patch.object(devpages.i18n, 'read_settings', return_value={'stale_days': 45}) as reader, \
                patch.object(devpages.i18n, 'update_settings') as writer:
            self.assertEqual(devpages.load_settings(), {'stale_days': 45})
            devpages.save_settings(stale_days=60)
        reader.assert_called_once_with()
        writer.assert_called_once_with(stale_days=60)


class PageQueryTests(unittest.TestCase):
    def test_count_drops_only_the_top_level_sort(self):
        self.assertEqual(app.count_statement('SELECT f.* FROM files f WHERE mtime <= ? ORDER BY size DESC, id'),
                         'SELECT count(*) FROM (SELECT f.* FROM files f WHERE mtime <= ?)')
        inner = 'SELECT * FROM (SELECT a FROM t ORDER BY a)'
        self.assertEqual(app.count_statement(inner), f'SELECT count(*) FROM ({inner})')

    def test_type_table_from_summary_follows_the_sort(self):
        rows = [(1, 'video', 'amber', 100, 2), (1, 'log', 'green', 300, 1), (2, 'video', 'red', 50, 5)]
        by_size = app.summary_type_rows(rows, ('size', True))
        self.assertEqual([(r['kind'], r['size'], r['count']) for r in by_size], [('log', 300, 1), ('video', 150, 7)])
        self.assertEqual([r['kind'] for r in app.summary_type_rows(rows, ('count', True))], ['video', 'log'])

    def test_dupes_sort_by_advice_and_reclaim_and_default_threshold(self):
        import engine
        import i18n
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            db = engine.connect(Path(tmp) / 'dupes.sqlite')
            try:
                db.executescript(engine.SCHEMA)
                db.execute("INSERT INTO strings (id, val) VALUES (1, 'Cache'), (2, 'Safe')")
                db.execute("INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (1, 'C:\\', NULL, 0, 0)")
                db.executemany(
                    'INSERT INTO files_raw (id, folder_id, name, ext, kind, what_id, advice, reason_id, size, mtime, ctime) '
                    'VALUES (?, 1, ?, ?, ?, 1, ?, 2, ?, 0, 0)',
                    [
                        (1, 'big_red.dll', '.dll', 'library', 'red', 500),
                        (2, 'mid_amber.dll', '.dll', 'library', 'amber', 300),
                        (3, 'small_green.dll', '.dll', 'cache', 'green', 100),
                    ],
                )
                db.executemany(
                    'INSERT INTO duplicates VALUES (?, ?, ?, 1)',
                    [(1, 'grp_red', 5000), (2, 'grp_amber', 3000), (3, 'grp_green', 1000)],
                )
                db.commit()

                c = object.__new__(app.App)
                c.db, c.preview_db, c.job, c.scan_date = db, None, None, 1
                c.mode, c.folder, c.file_folder, c.type_filter, c.age_filter = 'dupes', None, None, None, None
                c.query_text = ''
                c.verdict_filter = SimpleNamespace(get=lambda: i18n.t('filter.all'))

                c.sort = ('advice', False)
                _, sql, vals = c.query()
                self.assertEqual([r['advice'] for r in db.execute(sql, vals).fetchall()], ['green', 'amber', 'red'])

                c.sort = ('advice', True)
                _, sql, vals = c.query()
                self.assertEqual([r['advice'] for r in db.execute(sql, vals).fetchall()], ['red', 'amber', 'green'])

                c.sort = ('reclaim', True)
                _, sql, vals = c.query()
                self.assertEqual([r['digest'] for r in db.execute(sql, vals).fetchall()],
                                 ['grp_red', 'grp_amber', 'grp_green'])
            finally:
                db.close()

        settings_page = app.SettingsPage.__new__(app.SettingsPage)
        settings_page.app = SimpleNamespace(
            large_threshold=Mock(), threshold=Mock(), days=Mock(),
        )
        settings_page.defaults_feedback = Mock()
        with patch.object(app.i18n, 'update_settings') as updater:
            settings_page.reset_defaults()
        settings_page.app.threshold.set.assert_called_once_with('0.5')
        self.assertEqual(updater.call_args.kwargs['dupe_threshold_gb'], '0.5')


if __name__ == '__main__':
    unittest.main()

import io
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import app
import engine
import errorlog

NS = 10 ** 9


def make_scan(path, files):
    """A small scan database: files (path, size) under one root C:\\."""
    connection = engine.connect(path)
    connection.executescript('''
        CREATE TABLE folders (path TEXT PRIMARY KEY, parent TEXT, size INTEGER, count INTEGER);
        CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT, size INTEGER);
        CREATE TABLE growth (id INTEGER PRIMARY KEY, previous INTEGER, delta INTEGER, change TEXT);
    ''')
    connection.execute("INSERT INTO folders VALUES ('C:\\', NULL, 0, 0)")
    connection.executemany('INSERT INTO files (path, size) VALUES (?, ?)', files)
    connection.commit()
    return connection


class BaselineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.cancel = threading.Event()

    def growth(self, connection, baseline):
        engine.compare_baseline(connection, baseline, self.cancel)
        return {row['path']: (row['previous'], row['change']) for row in connection.execute(
            'SELECT f.path, g.previous, g.change FROM growth g JOIN files f ON f.id = g.id')}

    def test_compact_baseline_finds_new_grown_and_shrunk_files_ignoring_case(self):
        before = make_scan(self.directory / 'before.sqlite',
                           [('C:\\a.txt', 10), ('C:\\Big.bin', 100), ('C:\\same.txt', 5)])
        baseline = self.directory / 'b.diskscan'
        engine.save_baseline(before, baseline, self.cancel, 1)
        before.close()
        with sqlite3.connect(baseline) as stored:
            self.assertEqual(stored.execute('SELECT version FROM baseline_meta').fetchone()[0], 2)
            self.assertEqual(stored.execute("SELECT count(*) FROM pragma_table_info('baseline_files') "
                                            "WHERE name = 'path'").fetchone()[0], 0, 'no full paths are stored')
        stored.close()
        after = make_scan(self.directory / 'after.sqlite',
                          [('C:\\A.TXT', 30), ('C:\\big.bin', 40), ('C:\\same.txt', 5), ('C:\\new.txt', 7)])
        self.addCleanup(after.close)
        self.assertEqual(self.growth(after, baseline), {
            'C:\\A.TXT': (10, 'grown'), 'C:\\big.bin': (100, 'shrunk'), 'C:\\new.txt': (0, 'new')})

    def test_a_baseline_stays_small_per_file(self):
        """Size budget: a baseline must not copy full paths again (on these paths v1 costs ~214 bytes per file, v2 ~18)."""
        files = [(f'C:\\Users\\someone\\projects\\app-{n // 1000}\\node_modules\\pkg-{n % 1000}\\'
                  f'lib\\a-fairly-long-file-name-{n}.js', n) for n in range(100_000)]
        scan = make_scan(self.directory / 'scan.sqlite', files)
        self.addCleanup(scan.close)
        baseline = self.directory / 'b.diskscan'
        engine.save_baseline(scan, baseline, self.cancel, 1)
        per_file = baseline.stat().st_size / len(files)
        self.assertLess(per_file, 40, f'{per_file:.0f} bytes per file: is the baseline storing full paths again?')

    def test_baselines_from_older_versions_still_compare(self):
        old = self.directory / 'old.diskscan'
        with sqlite3.connect(old) as stored:
            stored.executescript('''
                CREATE TABLE baseline_meta (version INTEGER, captured INTEGER);
                CREATE TABLE baseline_roots (path TEXT PRIMARY KEY);
                CREATE TABLE baseline_files (path TEXT PRIMARY KEY COLLATE NOCASE, size INTEGER NOT NULL);
                INSERT INTO baseline_meta VALUES (1, 1);
            ''')
            stored.execute('INSERT INTO baseline_roots VALUES (?)', (engine.normal('C:\\'),))
            stored.execute('INSERT INTO baseline_files VALUES (?, ?)', ('C:\\a.txt', 10))
        stored.close()
        after = make_scan(self.directory / 'after.sqlite', [('C:\\a.txt', 12), ('C:\\b.txt', 1)])
        self.addCleanup(after.close)
        self.assertEqual(self.growth(after, old), {'C:\\a.txt': (10, 'grown'), 'C:\\b.txt': (0, 'new')})

    def test_automatic_baselines_keep_the_newest_scan_of_each_of_the_last_five_days(self):
        scan = make_scan(self.directory / 'scan.sqlite', [('C:\\a.txt', 1)])
        self.addCleanup(scan.close)
        noon = datetime(2026, 11, 20, 12)
        moments = [noon + timedelta(days=day, hours=hour) for day in range(7) for hour in (0, 3)]
        for moment in moments:
            captured = int(moment.timestamp()) * NS
            target = engine.baselines_dir(self.directory)
            target.mkdir(exist_ok=True)
            engine.save_baseline(scan, target / f'auto-{engine.scope_hash(["C:\\"])}-{captured}.diskscan',
                                 self.cancel, captured)
        engine.prune_baselines(self.directory, ['C:\\'])
        kept = [captured for captured, _ in engine.list_baselines(self.directory, ['C:\\'])]
        expected = [int((noon + timedelta(days=day, hours=3)).timestamp()) * NS for day in range(6, 1, -1)]
        self.assertEqual(kept, expected)


    def auto_save(self, name, files, captured, **options):
        scan = make_scan(self.directory / name, files)
        scan.close()
        return engine.auto_save_baseline(self.directory / name, self.directory, captured, **options)

    def test_the_history_compares_against_each_kept_scan(self):
        day = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        self.auto_save('s1.sqlite', [('C:\\a.txt', 10), ('C:\\b.txt', 20)], day)
        self.auto_save('s2.sqlite', [('C:\\a.txt', 15), ('C:\\c.txt', 5)], day + 86400 * NS)
        listed = engine.list_baselines(self.directory, ['C:\\'])
        self.assertEqual([captured for captured, _ in listed], [day + 86400 * NS, day])
        self.assertTrue(all(isinstance(source, engine.Snapshot) for _, source in listed))
        self.assertEqual(len(list(engine.baselines_dir(self.directory).iterdir())), 1, 'one history file')
        now = make_scan(self.directory / 'now.sqlite', [('C:\\A.txt', 30), ('C:\\b.txt', 20), ('C:\\c.txt', 5)])
        self.addCleanup(now.close)
        self.assertEqual(self.growth(now, listed[0][1]), {'C:\\A.txt': (15, 'grown'), 'C:\\b.txt': (0, 'new')})
        self.assertEqual(self.growth(now, listed[1][1]), {'C:\\A.txt': (10, 'grown'), 'C:\\c.txt': (0, 'new')})
        # A history file picked by hand compares with its newest scan.
        self.assertEqual(self.growth(now, listed[0][1].path), {'C:\\A.txt': (15, 'grown'), 'C:\\b.txt': (0, 'new')})

    def test_a_snapshot_still_compares_after_a_newer_save_replaced_its_file(self):
        day = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        self.auto_save('s1.sqlite', [('C:\\a.txt', 10)], day)
        (_, first), = engine.list_baselines(self.directory, ['C:\\'])
        self.auto_save('s2.sqlite', [('C:\\a.txt', 11)], day + 86400 * NS)
        self.assertFalse(first.path.exists())
        now = make_scan(self.directory / 'now.sqlite', [('C:\\a.txt', 12)])
        self.addCleanup(now.close)
        self.assertEqual(self.growth(now, first), {'C:\\a.txt': (10, 'grown')})

    def test_unchanged_files_are_stored_once_across_scans(self):
        """Size budget: five scans of 100,000 files with 1% changed each time must cost about one
        packed scan, not five (a single-scan export here is ~18 bytes per file, packed ~9)."""
        files = [(f'C:\\Users\\someone\\projects\\app-{n // 1000}\\node_modules\\pkg-{n % 1000}\\'
                  f'lib\\a-fairly-long-file-name-{n}.js', n) for n in range(100_000)]
        day = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        for scan in range(5):
            changed = [(path, size + scan if n % 100 == scan else size) for n, (path, size) in enumerate(files)]
            target = self.auto_save(f's{scan}.sqlite', changed, day + scan * 86400 * NS)
        self.assertEqual(len(engine.list_baselines(self.directory, ['C:\\'])), 5)
        stored = sum(path.stat().st_size for path in engine.baselines_dir(self.directory).iterdir())
        self.assertEqual(stored, target.stat().st_size, 'only the history file is left')
        per_file = stored / len(files)
        self.assertLess(per_file, 14, f'{per_file:.1f} bytes per file for five scans: are unchanged files copied again?')

    def test_older_single_scan_baselines_move_into_the_history(self):
        folder = engine.baselines_dir(self.directory)
        folder.mkdir()
        scope = engine.scope_hash(['C:\\'])
        day = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        v1 = folder / f'auto-{scope}-{day}.diskscan'
        with sqlite3.connect(v1) as stored:
            stored.executescript('''
                CREATE TABLE baseline_meta (version INTEGER, captured INTEGER);
                CREATE TABLE baseline_roots (path TEXT PRIMARY KEY);
                CREATE TABLE baseline_files (path TEXT PRIMARY KEY COLLATE NOCASE, size INTEGER NOT NULL);
            ''')
            stored.execute('INSERT INTO baseline_meta VALUES (1, ?)', (day,))
            stored.execute('INSERT INTO baseline_roots VALUES (?)', (engine.normal('C:\\'),))
            stored.execute('INSERT INTO baseline_files VALUES (?, ?)', ('C:\\a.txt', 10))
        stored.close()
        v2 = folder / f'auto-{scope}-{day + 86400 * NS}.diskscan'
        scan = make_scan(self.directory / 'old.sqlite', [('C:\\a.txt', 11)])
        engine.save_baseline(scan, v2, self.cancel, day + 86400 * NS)
        scan.close()
        self.auto_save('now.sqlite', [('C:\\a.txt', 12)], day + 2 * 86400 * NS)
        self.assertFalse(v1.exists())
        self.assertFalse(v2.exists())
        listed = engine.list_baselines(self.directory, ['C:\\'], exclude_date=day + 2 * 86400 * NS)
        self.assertEqual([captured for captured, _ in listed], [day + 86400 * NS, day])
        now = make_scan(self.directory / 'now2.sqlite', [('C:\\a.txt', 12)])
        self.addCleanup(now.close)
        self.assertEqual(self.growth(now, listed[0][1]), {'C:\\a.txt': (11, 'grown')})
        self.assertEqual(self.growth(now, listed[1][1]), {'C:\\a.txt': (10, 'grown')})

    def test_pruning_leaves_a_temp_another_scan_is_writing(self):
        folder = engine.baselines_dir(self.directory)
        folder.mkdir(exist_ok=True)
        writing = folder / f'history-{engine.scope_hash(["C:\\"])}-1-2-3.tmp'
        leftover = folder / 'trend-old.tmp'
        writing.write_bytes(b'in progress')
        leftover.write_bytes(b'crash')
        old = time.time() - engine.STALE_TEMP_SECONDS - 60
        os.utime(leftover, (old, old))
        engine.prune_baselines(self.directory, ['C:\\'])
        self.assertTrue(writing.exists())
        self.assertFalse(leftover.exists())

    def test_an_old_file_of_a_scan_already_in_the_history_is_removed(self):
        day = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        self.auto_save('s1.sqlite', [('C:\\a.txt', 10)], day)
        old = engine.baselines_dir(self.directory) / f'auto-{engine.scope_hash(["C:\\"])}-{day}.diskscan'
        scan = make_scan(self.directory / 'old.sqlite', [('C:\\a.txt', 10)])
        engine.save_baseline(scan, old, self.cancel, day)
        scan.close()
        engine.prune_baselines(self.directory, ['C:\\'])
        self.assertFalse(old.exists())

    def test_old_baselines_of_every_scope_are_upgraded_without_a_scan(self):
        folder = engine.baselines_dir(self.directory)
        folder.mkdir()
        day = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        made = {}
        for root, files in (('C:\\', [('C:\\a.txt', 10)]), ('D:\\', [('D:\\b.txt', 20)])):
            scan = make_scan(self.directory / f'{root[0]}.sqlite', files)
            scan.execute('UPDATE folders SET path = ?', (root,))
            scan.commit()
            for offset in (0, 1):
                path = folder / f'auto-{engine.scope_hash([root])}-{day + offset * 86400 * NS}.diskscan'
                engine.save_baseline(scan, path, self.cancel, day + offset * 86400 * NS)
                made.setdefault(root, []).append(path)
            scan.close()
        written = engine.upgrade_baselines(self.directory)
        self.assertEqual(len(written), 2)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted(p.name for p in written))
        for root in ('C:\\', 'D:\\'):
            self.assertEqual([c for c, _ in engine.list_baselines(self.directory, [root])], [day + 86400 * NS, day])
        now = make_scan(self.directory / 'now.sqlite', [('C:\\a.txt', 15)])
        self.addCleanup(now.close)
        self.assertEqual(self.growth(now, engine.list_baselines(self.directory, ['C:\\'])[1][1]),
                         {'C:\\a.txt': (10, 'grown')})
        self.assertEqual(engine.upgrade_baselines(self.directory), [], 'nothing left to upgrade')

    def test_a_cancelled_save_keeps_the_history_as_it_was(self):
        day = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        first = self.auto_save('s1.sqlite', [('C:\\a.txt', 10)], day)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(engine.Cancelled):
            self.auto_save('s2.sqlite', [('C:\\a.txt', 11)], day + NS, cancel=cancel)
        self.assertEqual(list(engine.baselines_dir(self.directory).iterdir()), [first])
        self.assertEqual([c for c, _ in engine.list_baselines(self.directory, ['C:\\'])], [day])

    def test_the_history_keeps_the_newest_scan_of_each_of_the_last_five_days(self):
        noon = datetime(2026, 11, 20, 12)
        moments = [noon + timedelta(days=day, hours=hour) for day in range(7) for hour in (0, 3)]
        for index, moment in enumerate(moments):
            self.auto_save(f's{index}.sqlite', [('C:\\a.txt', index), (f'C:\\only-{index}.txt', 1)],
                           int(moment.timestamp()) * NS)
        kept = [captured for captured, _ in engine.list_baselines(self.directory, ['C:\\'])]
        expected = [int((noon + timedelta(days=day, hours=3)).timestamp()) * NS for day in range(6, 1, -1)]
        self.assertEqual(kept, expected)
        history, = engine.baselines_dir(self.directory).iterdir()
        with sqlite3.connect(history) as stored:
            self.assertEqual(stored.execute('SELECT sum(count) FROM baseline_groups').fetchone()[0], 10,
                             'rows only the dropped scans used are gone')
        stored.close()

    def test_corrupt_v3_group_raises_value_error_instead_of_zlib_error(self):
        day = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        history = self.auto_save('s1.sqlite', [('C:\\a.txt', 10), ('C:\\b.txt', 20)], day)
        now = make_scan(self.directory / 'now.sqlite', [('C:\\a.txt', 15)])
        self.addCleanup(now.close)

        conn = sqlite3.connect(history)
        try:
            conn.execute("UPDATE baseline_groups SET keys = X'DEADBEEF'")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(ValueError):
            engine.compare_baseline(now, history, self.cancel)

        conn = sqlite3.connect(history)
        try:
            conn.execute('UPDATE baseline_groups SET count = 0')
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(ValueError):
            engine.compare_baseline(now, history, self.cancel)

    def test_v3_root_mismatch_fails_before_unpacking_snapshot(self):
        day = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        history = self.auto_save('s1.sqlite', [('C:\\a.txt', 10)], day)
        other = make_scan(self.directory / 'other.sqlite', [('D:\\a.txt', 10)])
        other.execute("UPDATE folders SET path = 'D:\\'")
        other.commit()
        self.addCleanup(other.close)
        with patch.object(engine, '_load_snapshot', side_effect=AssertionError('should not unpack')):
            with self.assertRaises(ValueError):
                engine.compare_baseline(other, history, self.cancel)

    def test_upgrade_recovers_from_corrupt_loose_file_and_merges_older_loose_scan(self):
        day1 = int(datetime(2026, 12, 1, 12).timestamp()) * NS
        day2 = day1 + 86400 * NS
        day3 = day2 + 86400 * NS
        scope = engine.scope_hash(['C:\\'])
        self.auto_save('s2.sqlite', [('C:\\a.txt', 20), ('C:\\b.txt', 200)], day2)

        folder = engine.baselines_dir(self.directory)
        older = folder / f'auto-{scope}-{day1}.diskscan'
        s1 = make_scan(self.directory / 's1.sqlite', [('C:\\a.txt', 10), ('C:\\b.txt', 200)])
        engine.save_baseline(s1, older, self.cancel, day1)
        s1.close()
        corrupt = folder / f'auto-{scope}-{day3}.diskscan'
        corrupt.write_bytes(b'not a sqlite db')

        written = engine.upgrade_baselines(self.directory)
        self.assertEqual(len(written), 1)
        self.assertFalse(older.exists())
        listed = engine.list_baselines(self.directory, ['C:\\'])
        self.assertEqual([captured for captured, _ in listed], [day2, day1])

        now = make_scan(self.directory / 'now.sqlite', [('C:\\a.txt', 30), ('C:\\b.txt', 200)])
        self.addCleanup(now.close)
        self.assertEqual(self.growth(now, listed[0][1]), {'C:\\a.txt': (20, 'grown')})
        self.assertEqual(self.growth(now, listed[1][1]), {'C:\\a.txt': (10, 'grown')})

    def test_v3_history_size_budget_across_five_scans(self):
        noon = datetime(2026, 11, 20, 12)
        file_count = 4000
        history = None
        for day in range(engine.BASELINE_KEEP):
            files = [(f'C:\\dir_{i % 20}\\file_{i}.bin', i + (day if i < 100 else 0)) for i in range(file_count)]
            history = self.auto_save(f's{day}.sqlite', files, int((noon + timedelta(days=day)).timestamp()) * NS)
        bytes_per_file = history.stat().st_size / file_count
        self.assertLess(bytes_per_file, 25, f'v3 history grew to {bytes_per_file:.2f} bytes/file across 5 scans')


class PackTests(unittest.TestCase):
    """_pack reads a cursor in batches into arrays instead of a list of row tuples."""

    def rows(self):
        keys = sorted({-(2 ** 63), -5, -1, 0, 7, 2 ** 40, 2 ** 63 - 1, *range(1000, 300000, 97)})
        return [(key, index * 4096) for index, key in enumerate(keys)]

    def test_cursor_packs_the_same_bytes_as_a_list(self):
        rows = self.rows()
        connection = sqlite3.connect(':memory:')
        connection.execute('CREATE TABLE t (key INTEGER PRIMARY KEY, size INTEGER)')
        connection.executemany('INSERT INTO t VALUES (?, ?)', rows)
        with patch.object(engine, 'PACK_BATCH', 1000):  # several batches
            packed = engine._pack(connection.execute('SELECT key, size FROM t ORDER BY key'))
        self.assertEqual(packed, engine._pack(rows))
        self.assertEqual(list(engine._unpack(*packed)), rows)

    def test_cursor_is_closed_so_its_table_can_be_dropped(self):
        connection = sqlite3.connect(':memory:')
        connection.execute('CREATE TEMP TABLE t (key INTEGER PRIMARY KEY, size INTEGER)')
        connection.executemany('INSERT INTO t VALUES (?, ?)', self.rows())
        engine._pack(connection.execute('SELECT key, size FROM t ORDER BY key'))
        connection.execute('DROP TABLE t')

    def test_no_rows_packs_to_none(self):
        connection = sqlite3.connect(':memory:')
        connection.execute('CREATE TABLE t (key INTEGER PRIMARY KEY, size INTEGER)')
        self.assertIsNone(engine._pack(connection.execute('SELECT key, size FROM t')))
        self.assertIsNone(engine._pack([]))


class LeftoverSweepTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.old = time.time() - 2 * app.LEFTOVER_AGE

    def make(self, name, age=None):
        path = self.directory / name
        path.write_bytes(b'x' * 10)
        if age is not None:
            os.utime(path, (age, age))
        return path

    def test_only_old_unused_scans_are_removed(self):
        current = self.make('scan-current.sqlite', self.old)
        orphan = self.make('scan-orphan.sqlite', self.old)
        orphan_wal = self.make('scan-orphan.sqlite-wal', self.old)
        orphan_summary = self.make('scan-orphan.sqlite.summary.json', self.old)
        stray_shm = self.make('scan-gone.sqlite-shm', self.old)  # its database is already gone
        preview = self.make('preview-x.sqlite', self.old)
        fresh = self.make('scan-fresh.sqlite')  # another window may have just started a scan
        cache = self.make('mft-C-v2.sqlite', self.old)
        freed = app.sweep_leftover_scans(self.directory, keep=current.name)
        self.assertEqual(freed, 50)
        for gone in (orphan, orphan_wal, orphan_summary, stray_shm, preview):
            self.assertFalse(gone.exists(), gone.name)
        for kept in (current, fresh, cache):
            self.assertTrue(kept.exists(), kept.name)

    def test_a_scan_open_in_another_window_is_left_alone(self):
        busy = self.directory / 'scan-busy.sqlite'
        connection = sqlite3.connect(busy)
        connection.execute('CREATE TABLE t (x)')
        connection.commit()
        try:
            os.utime(busy, (self.old, self.old))
            app.sweep_leftover_scans(self.directory, keep=None)
            self.assertTrue(busy.exists())
        finally:
            connection.close()


class ErrorLogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        saved = dict(errorlog._state)
        self.addCleanup(errorlog._state.update, saved)
        errorlog._state.update(path=self.directory / 'error.log', version='test', listener=None)
        self.addCleanup(setattr, sys, 'stderr', sys.stderr)
        sys.stderr = io.StringIO()  # record() also prints for source runs; keep test output clean

    def raise_and_record(self, message):
        try:
            raise RuntimeError(message)
        except RuntimeError as error:
            errorlog.record(type(error), error, error.__traceback__)

    def test_errors_are_written_down_and_the_window_is_told(self):
        listener = Mock()
        errorlog.listen(listener)
        self.raise_and_record('boom')
        text = (self.directory / 'error.log').read_text(encoding='utf-8')
        self.assertIn('RuntimeError: boom', text)
        self.assertIn('TaroDisk test', text)
        listener.assert_called_once_with(self.directory / 'error.log')

    def test_the_log_rolls_over_instead_of_growing(self):
        log = self.directory / 'error.log'
        log.write_text('x' * (errorlog.LIMIT + 1), encoding='utf-8')
        self.raise_and_record('after')
        self.assertTrue((self.directory / 'error.log.1').is_file())
        self.assertLess(log.stat().st_size, 10_000)


if __name__ == '__main__':
    unittest.main()

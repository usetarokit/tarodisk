"""The window and AI programs use the same scans at the same time: neither may lose or spoil the other's data."""

import gc

import os
import queue
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app
import devpages
import engine
import mcp_helper
import mcp_server
import scanstore
import test_scanstore
from test_scanstore import _make_drive_db

C, D = 'C:\\', 'D:\\'


class SharedScanCase(unittest.TestCase):
    def setUp(self):
        test_scanstore.ScanStoreTests.setUp(self)
        self.addCleanup(gc.collect)
        # A cleanup report saves itself: never into the history of whoever runs the tests.
        saved = patch.object(devpages, 'DATA', self.data)
        saved.start()
        self.addCleanup(saved.stop)

    def drive(self, root, files=None, **options):
        path = self.data / scanstore.make_db_name(root)
        return path, _make_drive_db(path, root, files or [(root, 'a.bin', 10)], **options)

    def publish(self, *roots, scope='all', source='ui', **options):
        made = {root: self.drive(root) for root in roots}
        registry, _ = scanstore.publish_drives(
            self.data, {root: entry for root, (_, entry) in made.items()}, active_scope=scope, source=source, **options)
        return registry, {root: path for root, (path, _) in made.items()}

    def custom(self, folder='N:\\photos'):
        path = self.data / scanstore.make_db_name(folder)
        entry = dict(_make_drive_db(path, folder, [(folder, 'p.jpg', 7)], slot=0), choice='custom', folder=folder)
        registry, _ = scanstore.publish_custom(self.data, entry)
        return registry, path

    def window(self, databases=(), registry=None):
        state = app.App.__new__(app.App)
        state.index_directory = self.data
        state.analysis_database = scanstore.analysis_db_path(self.data)
        state._use_analysis_db = True
        state.active_databases = list(databases)
        state.drive_databases = {}
        state.database = databases[0] if databases else None
        state.db = scanstore.open_view(databases, analysis_db=state.analysis_database) if databases else None
        state.last_loaded_updated_ns = registry['updated_ns'] if registry else 0
        state.pending_external_reload = state.closing = state.model_cleanup = False
        state.job = state.session_scan = state.pending_database = state.pending_preview = None
        state.session_scans, state.pending_databases, state.pages = [], [], {}
        state.keep_scan_db = Mock(get=lambda: True)
        state.drive_list = [(C, True), (D, True)]
        state.scan_started, state.scan_previous, state.scan_fast, state.is_admin = time.monotonic(), None, True, True
        state.mode, state.active_page = 'all', 'dashboard'
        state.view_token = state.summary_token = 0
        state.view_connection = state.summary_rows = None
        state.events, state.cancel, state.update_watch_stop = queue.Queue(), threading.Event(), threading.Event()
        for name in ('scope', 'status', 'root', 'start_summary', 'update_cards', 'schedule_auto_baseline', 'report',
                     'update_next_bar', 'refresh', 'page_finished', 'tick_scan', 'launch'):
            setattr(state, name, Mock())
        state.root.wm_frame.return_value = '0x0'
        self.addCleanup(lambda: state.db is not None and state.db.close())
        return state


class RegistryTests(SharedScanCase):
    def test_a_scan_by_an_ai_program_keeps_what_the_user_looks_at(self):
        registry, _ = self.publish(C, scope=C)
        _, entry = self.drive(D)
        registry, _ = scanstore.publish_drives(self.data, {D: entry}, source='mcp')
        self.assertEqual(registry['active_scope'], C)
        self.custom()
        _, entry = self.drive(D)
        registry, _ = scanstore.publish_drives(self.data, {D: entry}, source='mcp')
        self.assertEqual(registry['active_scope'], 'custom')

    def test_the_window_ignores_a_scan_of_a_drive_it_does_not_show(self):
        registry, paths = self.publish(C, scope=C)
        state = self.window([paths[C]], registry)
        shown = state.db
        _, entry = self.drive(D)
        scanstore.publish_drives(self.data, {D: entry}, source='mcp')
        self.assertFalse(state.check_external_scan())
        self.assertIs(state.db, shown)

    def test_drives_that_are_gone_are_hidden_and_retired_by_a_full_scan(self):
        registry, paths = self.publish(C, D)
        with patch.object(scanstore, 'drive_present', side_effect=lambda root: root == C):
            self.assertEqual([root for root, _, _ in scanstore.active_entries(self.data)], [C])
            self.assertEqual([root for root, _, _ in scanstore.all_drive_entries(self.data)], [C])
            _, entry = self.drive(C)
            registry, retired = scanstore.publish_drives(self.data, {C: entry}, source='mcp')
            self.assertIn(D, registry['drives'])  # one drive scanned: an unplugged disk may come back
            _, entry = self.drive(C)
            registry, retired = scanstore.publish_drives(self.data, {C: entry}, active_scope='all', prune_absent=True)
        self.assertEqual(list(registry['drives']), [C])
        self.assertIn(paths[D], retired)

    def test_a_saved_scan_is_never_discarded(self):
        _, paths = self.publish(C)
        extra, _ = self.drive(D)
        self.assertFalse(scanstore.discard_database(self.data, paths[C]))
        self.assertTrue(paths[C].is_file())
        self.assertTrue(scanstore.discard_database(self.data, extra))
        self.assertFalse(extra.exists())
        (self.data / 'last-scan.json').write_text('{broken', encoding='utf-8')
        self.assertFalse(scanstore.discard_database(self.data, paths[C]))
        self.assertTrue(paths[C].is_file())

    def test_sweep_removes_old_unreferenced_scans_only(self):
        _, paths = self.publish(C)
        orphan, _ = self.drive(D)
        fresh, _ = self.drive(D)
        old = time.time() - 2 * scanstore.LEFTOVER_AGE
        for path in (paths[C], orphan):
            os.utime(path, (old, old))
        scanstore.sweep_unreferenced(self.data)
        self.assertFalse(orphan.exists())
        self.assertTrue(paths[C].is_file() and fresh.is_file())


class LegacyTests(SharedScanCase):
    FILES = [(C, 'c.bin', 100), ('C:\\x\\y', 'd.bin', 50), (D, 'e.bin', 200), ('D:\\z', 'f.bin', 25)]

    def legacy(self, copies=1):
        """One database for both drives, as 0.3.10 wrote it."""
        path = self.data / 'scan-legacy01.sqlite'
        connection = engine.connect(str(path))
        connection.executescript(engine.SCHEMA)
        connection.execute(f'PRAGMA user_version = {engine.SCHEMA_VERSION}')
        connection.execute("INSERT INTO strings VALUES (1, 'what'), (2, 'why')")
        connection.executemany('INSERT INTO folders_raw VALUES (?,?,?,?,?)', [
            (1, C, None, 150 * copies, 2 * copies), (2, D, None, 225 * copies, 2 * copies),
            (3, 'C:\\x', 1, 50 * copies, copies), (4, 'C:\\x\\y', 3, 50 * copies, copies), (5, 'D:\\z', 2, 25 * copies, copies)])
        ids = {C: 1, D: 2, 'C:\\x\\y': 4, 'D:\\z': 5}
        rows = [(ids[folder], f'{number}-{name}', size) for number in range(copies) for folder, name, size in self.FILES]
        connection.executemany("INSERT INTO files_raw VALUES (?,?,?,'.bin','other',1,'amber',2,?,1,1,-1)",
                               [(index, *row) for index, row in enumerate(rows, 1)])
        connection.execute("INSERT INTO issues VALUES (1, 'D:\\secret', 'denied', -1)")
        connection.commit()
        connection.close()
        app.write_scan_metadata(self.data, {'database': path.name, 'count': 4 * copies, 'total': 375 * copies, 'skipped': 1,
                                            'date': 5, 'choice': 'all', 'scope': 'C:\\, D:\\'})
        return path

    def test_an_old_scan_is_split_so_no_drive_is_lost(self):
        old = self.legacy()
        with closing(sqlite3.connect(old)) as connection:
            before = connection.execute('SELECT path, size, what, reason FROM files ORDER BY path').fetchall()
        self.assertEqual(scanstore.migrate_legacy(self.data, replacing=C), [old])
        registry = scanstore.read_registry(self.data)
        self.assertEqual({root: (e['count'], e['total'], e['skipped'], e['date']) for root, e in registry['drives'].items()},
                         {C: (2, 150, 0, 5), D: (2, 225, 1, 5)})
        paths = [path for _, _, path in scanstore.active_entries(self.data, registry)]
        with closing(scanstore.open_view(paths, readonly=True)) as view:
            after = [tuple(row) for row in view.execute('SELECT path, size, what, reason FROM files ORDER BY path')]
            self.assertEqual(view.execute('SELECT count(DISTINCT id), count(*) FROM files').fetchone()[:], (4, 4))
            self.assertEqual(view.execute("SELECT parent FROM folders WHERE path = 'D:\\z'").fetchone()[0], D)
        self.assertEqual(after, before)
        self.assertEqual(scanstore.migrate_legacy(self.data), [])

    def test_a_failed_split_leaves_the_old_scan(self):
        old = self.legacy()
        with patch.object(scanstore, '_split_drive', side_effect=sqlite3.OperationalError('disk full')):
            self.assertEqual(scanstore.migrate_legacy(self.data), [])
        self.assertEqual(scanstore.read_registry(self.data)['version'], 1)
        self.assertTrue(old.is_file())

    def test_split_scans_do_not_grow_per_file(self):
        old = self.legacy(copies=5000)
        size = old.stat().st_size
        scanstore.migrate_legacy(self.data)
        new = sum(path.stat().st_size for _, _, path in scanstore.active_entries(self.data))
        self.assertLess(new, size * 1.4)  # the ids of a drive slot are longer; 4% more on a real scan of 3 million files
        self.assertLess(new / 20000, 130)


class ManyDrivesTests(SharedScanCase):
    def test_more_drives_than_sqlite_can_attach(self):
        roots = [f'{letter}:\\' for letter in 'CDEFGHIJKLMN']
        _, paths = self.publish(*roots)
        databases = [path for _, _, path in scanstore.active_entries(self.data)]
        for readonly in (True, False):
            with closing(scanstore.open_view(databases, analysis_db=scanstore.analysis_db_path(self.data), readonly=readonly)) as view:
                self.assertEqual(sorted(row[0] for row in view.execute('SELECT folder FROM files WHERE what IS NOT NULL')), roots)
                view.execute("ATTACH DATABASE ':memory:' AS baseline")  # what comparing growth needs
        merged = list(self.data.glob('scan-merged-*.sqlite'))
        self.assertEqual(len(merged), 1)
        parts = sum(path.stat().st_size for path in databases[scanstore.MAX_ATTACHED_DBS - 1:])
        self.assertLessEqual(merged[0].stat().st_size, parts)

        # A new scan of one of the combined drives makes a new copy, and the old one goes.
        path, entry = self.drive('N:\\', [('N:\\', 'new.bin', 1), ('N:\\', 'two.bin', 2)])
        scanstore.publish_drives(self.data, {'N:\\': entry}, source='mcp')
        databases = [path for _, _, path in scanstore.active_entries(self.data)]
        with closing(scanstore.open_view(databases, readonly=True)) as view:
            self.assertEqual(view.execute('SELECT count(*) FROM files').fetchone()[0], len(roots) + 1)
        self.assertEqual(len(list(self.data.glob('scan-merged-*.sqlite'))), 1)


class WindowTests(SharedScanCase):
    def scan_result(self, paths, registry=None, stopped=False):
        extra = {'drive_scan': True, 'created_dbs': list(paths), 'roots': [C, D], 'choice': 'all', 'registry': registry,
                 'retired': []}
        return (len(paths), 10, 0, stopped, 'C:\\, D:\\', {}, extra), extra

    def test_stopping_keeps_a_drive_that_was_already_saved(self):
        registry, paths = self.publish(C)
        half, _ = self.drive(D)
        state = self.window()
        value, extra = self.scan_result([paths[C], half], stopped=True)
        state._finish_drive_scan(value, extra, keep_partial=True)
        self.assertEqual(state.count, 2)
        state._stop_update_watch, state.baseline_cancel, state.models_db = None, threading.Event(), Mock()
        state._close_preview_db = Mock()
        state.destroy()
        self.assertTrue(paths[C].is_file(), 'last-scan.json points to it')
        self.assertFalse(half.exists())
        self.assertEqual(list(self.data.glob('scan-analysis-*')), [])

    def test_stopping_and_not_looking_keeps_the_saved_drive(self):
        registry, paths = self.publish(C)
        half, _ = self.drive(D)
        state = self.window([paths[C]], registry)
        value, _ = self.scan_result([paths[C], half], stopped=True)
        with patch.object(devpages, 'web_dialogs', Mock()) as dialogs:
            self.assertTrue(state.ask_keep_partial(half, value))
            dialogs.question.call_args.kwargs['on_no']()
        self.assertTrue(paths[C].is_file())
        self.assertFalse(half.exists())

    def test_the_files_stay_while_the_question_is_open(self):
        half = [self.drive(root)[0] for root in (C, D)]
        state = self.window()
        value, _ = self.scan_result(half, stopped=True)
        state.job, state.pending_databases, state.pending_database = 'scan', list(half), half[-1]
        state.preview_db = None
        for name in ('progress', 'stop_button', 'scan_button', 'fast_check', '_close_preview_db', 'check_external_scan'):
            setattr(state, name, Mock())
        with patch.object(devpages, 'web_dialogs', Mock()) as dialogs:
            state.finished('done', value)
            self.assertTrue(all(path.is_file() for path in half))
            dialogs.question.call_args.kwargs['on_no']()
        self.assertFalse(any(path.exists() for path in half))

    def test_replaced_scans_go_even_when_the_scan_was_stopped_or_they_were_in_use(self):
        old, _ = self.drive(C)
        unused, _ = self.drive(D)
        registry, paths = self.publish(C, D)
        state = self.window([old], registry)
        reader = sqlite3.connect(old)
        reader.execute('SELECT count(*) FROM files_raw').fetchone()
        state._retire([old, unused, *paths.values()])
        self.assertTrue(old.is_file() and all(path.is_file() for path in paths.values()))
        self.assertFalse(unused.exists())
        state.active_databases, state.database = list(paths.values()), paths[C]
        state.db.close()
        state._retire()
        self.assertTrue(old.is_file(), 'still read by somebody')
        reader.close()
        state._retire()
        self.assertFalse(old.exists())
        self.assertTrue(all(path.is_file() for path in paths.values()))

    def test_duplicates_are_listed_when_scans_are_not_kept(self):
        made = [self.drive(root)[0] for root in (C, D)]
        state = self.window()
        state.keep_scan_db = Mock(get=lambda: False)
        value, extra = self.scan_result(made)
        state._finish_drive_scan(value, extra)
        with closing(state._open_workspace()) as job:
            row = job.execute('SELECT id FROM files LIMIT 1').fetchone()[0]
            job.execute("INSERT INTO duplicates VALUES (?, 'x', 10, 1)", (row,))
            job.commit()
        with closing(state._open_workspace(readonly=True)) as page:
            self.assertEqual(page.execute('SELECT count(*) FROM duplicates JOIN files USING (id)').fetchone()[0], 1)
        self.assertNotEqual(state.analysis_database, scanstore.analysis_db_path(self.data))
        self.assertFalse(scanstore.analysis_db_path(self.data).exists())

    def test_duplicates_of_a_custom_folder_survive_a_restart(self):
        folder = 'N:\\photos'
        path = self.data / scanstore.make_db_name(folder)
        _make_drive_db(path, folder, [(folder, 'p.jpg', 7), (folder, 'q.jpg', 7)], slot=0)
        state = self.window()
        state.pending_scope = ('custom', folder)
        state.finish_scan(path, (2, 14, 0, False, folder, {}))
        with closing(state._open_workspace()) as job:
            job.execute("INSERT INTO duplicates SELECT id, 'x', 7, 1 FROM files")
            job.commit()
        state.db.close()
        again = self.window()
        again.restore_scan()
        self.assertEqual(again.dupe_summary[1], 1)
        self.assertEqual(again.scan_scope, folder)

    def test_a_custom_scan_keeps_the_saved_drives(self):
        registry, paths = self.publish(C, D)
        state = self.window(list(paths.values()), registry)
        folder = 'N:\\photos'
        for _ in range(2):  # the first one has no earlier custom scan to replace
            path = self.data / scanstore.make_db_name(folder)
            _make_drive_db(path, folder, [(folder, 'p.jpg', 7)], slot=0)
            state.pending_scope = ('custom', folder)
            state.finish_scan(path, (1, 7, 0, False, folder, {}))
            self.assertTrue(all(kept.is_file() for kept in paths.values()))
        self.assertEqual(len(list(self.data.glob('scan-custom-*.sqlite'))), 1)

    def test_the_time_shown_is_the_oldest_drive(self):
        _, old = self.drive(C)
        _, new = self.drive(D)
        old['date'] = new['date'] - 21 * 86400 * 10**9
        scanstore.publish_drives(self.data, {C: old, D: new}, active_scope='all')
        state = self.window()
        state.restore_scan()
        self.assertEqual((state.scan_oldest, state.scan_date), (old['date'], new['date']))
        _, summary, stamp = mcp_server.newest_scan()
        self.assertAlmostEqual(summary['age_hours'], 21 * 24, delta=1)
        self.assertEqual(stamp, new['date'])
        for path, hours in ((C, 21 * 24), (D, 0)):
            connection, age = mcp_server.open_scan(about=path)
            connection.close()
            self.assertAlmostEqual(age, hours, delta=1)


class CleanupTests(SharedScanCase):
    def setUp(self):
        super().setUp()
        self.folder = self.data / 'copies'
        self.folder.mkdir()
        self.root = str(self.folder)[:3]
        files = []
        for name in ('one.bin', 'two.bin'):
            (self.folder / name).write_bytes(b'same' * 1000)
            files.append((str(self.folder), name, 4000))
        self.files = files
        self.path, entry = self.drive(self.root, files)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            for name in ('one.bin', 'two.bin'):
                meta = (self.folder / name).stat()
                connection.execute('UPDATE files_raw SET mtime=?, ctime=? WHERE name=?', (meta.st_mtime_ns, meta.st_ctime_ns, name))
        self.registry, _ = scanstore.publish_drives(self.data, {self.root: entry}, active_scope='all')
        self.state = self.window([self.path], self.registry)
        with closing(self.state._open_workspace()) as job:
            first = job.execute("SELECT * FROM files WHERE name='one.bin'").fetchone()
            self.digest = engine.fingerprint(first, threading.Event(), True)[0]
            job.execute('INSERT INTO duplicates SELECT id, ?, 4000, 1 FROM files', (self.digest,))
            job.commit()
        self.rows = self.state.db.execute(
            'SELECT f.*, d.digest FROM files f JOIN duplicates d ON d.id=f.id ORDER BY f.name').fetchall()
        self.recycled = []

    def newer_scan(self):
        # Another file first, so the ids of the two copies move.
        path, entry = self.drive(self.root, [(str(self.folder), 'zero.bin', 5), *self.files])
        _, retired = scanstore.publish_drives(self.data, {self.root: entry}, source='mcp')
        return path

    def clean(self, rows, guard):
        def recycle(path, _):
            self.recycled.append(Path(path).name)
            os.unlink(path)
        self.state.cleanup(rows, guard)
        task = self.state.launch.call_args.args[2]
        policy = SimpleNamespace(classify=lambda path, meta: ('other', next(iter(engine.RECYCLABLE))))
        with patch.object(app.windows, 'recycle', recycle), patch.object(engine, 'Policy', return_value=policy), \
                patch.object(devpages, 'CleanupReport', Mock()):
            return task()

    def names(self, path):
        with closing(sqlite3.connect(path)) as connection:
            return sorted(row[0] for row in connection.execute('SELECT name FROM files_raw'))

    def test_one_copy_stays_when_an_ai_program_scans_during_the_question(self):
        guard = self.state.duplicate_guard(self.rows)
        newer = self.newer_scan()
        self.assertTrue(self.state.check_external_scan())
        moved, _, errors, _ = self.clean(self.rows, guard)
        self.assertEqual((moved, len(errors)), (0, 2))  # both selected: no copy would be left
        self.assertTrue(all((self.folder / name).is_file() for name in ('one.bin', 'two.bin')))

        moved, _, errors, _ = self.clean(self.rows[:1], guard)
        self.assertEqual((moved, errors, self.recycled), (1, [], ['one.bin']))
        self.assertEqual(self.names(newer), ['two.bin', 'zero.bin'])  # the right row, although its id changed

    def test_rows_of_a_replaced_scan_stay_protected(self):
        self.newer_scan()
        self.assertTrue(self.state.check_external_scan())
        guard = self.state.duplicate_guard(self.rows)  # the list still shows the old scan
        moved, _, errors, _ = self.clean(self.rows[:1], guard)
        self.assertEqual((moved, len(errors)), (0, 1))

    def test_a_scan_published_during_the_cleanup_forgets_the_file_too(self):
        guard = self.state.duplicate_guard(self.rows)
        newer = self.newer_scan()
        self.state.job = None
        moved, _, _, _ = self.clean(self.rows[:1], guard)
        self.assertEqual(moved, 1)
        self.assertEqual(self.names(newer), ['two.bin', 'zero.bin'])
        self.assertEqual(self.names(self.path), ['two.bin'])

    def test_a_reader_delays_the_bookkeeping_but_not_the_result(self):
        guard = self.state.duplicate_guard(self.rows)
        self.state.db.close()
        self.state.db = Mock()
        real = sqlite3.connect
        reader = real(self.path)
        cursor = reader.execute('SELECT a.id FROM files_raw a, files_raw b')
        cursor.fetchone()
        impatient = lambda *args, **options: real(*args, **{**options, 'timeout': 0.05})
        later = self.state._forget_later
        self.state._forget_later = lambda waiting: later(waiting, pause=0.05)
        with patch.object(scanstore.sqlite3, 'connect', impatient):
            moved, _, errors, _ = self.clean(self.rows[:1], guard)
            self.assertEqual((moved, errors), (1, []))
            self.assertEqual(self.names(self.path), ['one.bin', 'two.bin'])
            cursor.close()
            reader.close()
            self.assertEqual(self.state.events.get(timeout=10)[0], 'files_forgotten')
        self.assertEqual(self.names(self.path), ['two.bin'])
        with closing(real(self.path)) as connection:
            self.assertEqual(connection.execute('SELECT size, count FROM folders_raw WHERE path=?', (str(self.folder),)).fetchone()[1], 0)


class McpTests(SharedScanCase):
    def scan(self, *roots, engine_scan=None):
        def fake(database, targets, cancel, progress, skip, **options):
            _make_drive_db(database, targets[0], [(targets[0], 'n.bin', 3)])
            return 1, 3, 0, {'methods': {targets[0]: 'mft'}}
        with patch.object(engine, 'scan_to_file', engine_scan or fake), patch.object(engine, 'auto_save_baseline'):
            return mcp_helper._scan_shared_drives(list(roots), True, threading.Event(), lambda *_: None)

    def test_private_drive_and_private_custom_root(self):
        self.publish(C, D)
        with patch('mcp_access.private_folders', return_value=[C, 'N:\\']):
            self.assertEqual(mcp_server.find_files()['matching_files'], 1)
            self.assertEqual(mcp_server.query_scan('SELECT path FROM folders_raw')['rows'], [[D]])
            self.custom()
            self.assertEqual(mcp_server.find_files()['matching_files'], 0)
            self.assertEqual(mcp_server.query_scan('SELECT name FROM files_raw')['rows'], [])

    def test_the_newest_custom_folder_is_seen(self):
        self.publish(C)
        self.assertEqual(mcp_server.newest_scan()[1]['scanned'], [C])
        _, path = self.custom()
        paths, summary, _ = mcp_server.newest_scan()
        self.assertEqual((paths, summary['scanned']), ([path], 'N:\\photos'))
        self.scan(C)
        self.assertEqual(mcp_server.newest_scan()[1]['scanned'], [C])

    def test_a_custom_scan_does_not_hide_the_drives_from_a_question_about_them(self):
        self.publish(C, D)
        self.custom()
        self.assertEqual(mcp_server.newest_scan()[1]['other_scans']['scanned'], [[C, D]])
        for folder, files in ((C, 1), ('D:', 1), ('N:\\photos', 1)):
            self.assertEqual(mcp_server.find_files(folder=folder)['matching_files'], files, folder)

    def test_a_drive_is_counted_without_the_private_folder_in_it(self):
        made = {root: self.drive(root, [(root + 'Open', 'a.txt', 5), (root + 'Diary', 'secret.txt', 30)]) for root in (C, D)}
        scanstore.publish_drives(self.data, {root: entry for root, (_, entry) in made.items()}, active_scope='all', source='ui')
        with patch.object(mcp_server.mcp_access, 'private_folders', return_value=['D:\\Diary']):
            for folder, files, size in ((None, 3, 40), (C, 2, 35), (D, 1, 5), ('d:\\OPEN', 1, 5)):
                found = mcp_server.find_files(folder=folder)
                self.assertEqual((found['matching_files'], found['matching_bytes']), (files, size), folder)
                self.assertNotIn('D:\\Diary\\secret.txt', [file['path'] for file in found['files']])

    def test_a_search_of_most_files_does_not_follow_the_size_index(self):
        """One random read per file: 95 seconds on a real scan of 3 million files, against 2."""
        self.publish(C, D)
        plans, opened = [], mcp_server.open_scan

        class Recorder:
            def __init__(self, connection):
                self.connection = connection

            def execute(self, sql, values=()):
                if sql.startswith('SELECT'):
                    plans.append(' '.join(row[3] for row in self.connection.execute('EXPLAIN QUERY PLAN ' + sql, values)))
                return self.connection.execute(sql, values)

            def close(self):
                self.connection.close()

        def open_scan(**options):
            connection, age = opened(**options)
            return Recorder(connection), age

        with patch.object(mcp_server, 'open_scan', side_effect=open_scan):
            for arguments, indexed in (({}, False), ({'folder': C}, False), ({'extensions': ['iso']}, False), ({'min_mb': 100}, True)):
                plans.clear()
                mcp_server.find_files(**arguments)
                self.assertEqual(len(plans), 2)
                for plan in plans:
                    self.assertEqual('files_size' in plan, indexed, (arguments, plan))

    def test_every_drive_an_ai_program_scans_first_is_shown(self):
        self.scan(C, D)
        self.assertEqual([root for root, _, _ in scanstore.active_entries(self.data)], [C, D])
        self.assertEqual(scanstore.read_registry(self.data)['active_scope'], 'all')

    def test_a_failed_scan_leaves_no_file(self):
        self.publish(C)
        before = set(self.data.glob('scan-*'))

        def broken(database, *args, **options):
            Path(database).write_bytes(b'half')
            raise OSError('unplugged')
        with self.assertRaises(OSError):
            self.scan(C, engine_scan=broken)
        with patch.object(scanstore, 'publish_drives', side_effect=PermissionError), self.assertRaises(PermissionError):
            self.scan(C)
        self.assertEqual(set(self.data.glob('scan-*')), before)

    def test_a_scan_that_was_being_read_goes_after_a_later_scan(self):
        _, paths = self.publish(C)
        reader = sqlite3.connect(paths[C])
        reader.execute('SELECT count(*) FROM files_raw').fetchone()
        self.scan(C)
        self.assertTrue(paths[C].is_file())
        reader.close()
        old = time.time() - 2 * scanstore.LEFTOVER_AGE
        os.utime(paths[C], (old, old))
        self.scan(C)
        self.assertFalse(paths[C].exists())
        self.assertEqual(len(list(self.data.glob('scan-*.sqlite'))), 1)

    def test_scanning_one_drive_after_an_upgrade_keeps_the_other(self):
        LegacyTests.legacy(self)
        self.scan(C)
        registry = scanstore.read_registry(self.data)
        self.assertEqual({root: entry['source'] for root, entry in registry['drives'].items()}, {C: 'mcp', D: 'ui'})

    def test_finding_duplicates_does_not_hold_the_scan(self):
        path, _ = self.drive(C)
        with closing(scanstore.open_view([path], analysis_db=self.data / 'none.sqlite', readonly=True)) as connection:
            def hashing(*_):
                with closing(sqlite3.connect(path, timeout=0.1)) as writer, writer:
                    writer.execute('DELETE FROM files_raw WHERE 0')
                raise OSError('unplugged')
            with closing(sqlite3.connect(path)) as setup, setup:
                setup.execute('INSERT INTO files_raw SELECT id + 1, folder_id, name || 2, ext, kind, what_id, advice, reason_id, '
                              'size, mtime, ctime, block FROM files_raw')
            with patch.object(engine, 'fingerprint', side_effect=hashing) as called:
                skipped = engine.compare(connection, 1, threading.Event(), lambda *_: None, read_first=True)[4]
            self.assertEqual([error for _, error in skipped], ['unplugged'] * 2)  # and not 'database is locked'
            self.assertEqual(called.call_count, 2)


McpTests.FILES = LegacyTests.FILES

if __name__ == '__main__':
    unittest.main()

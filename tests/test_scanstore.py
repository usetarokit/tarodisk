"""Tests for unified per-drive scan storage, locking, zero-CPU event sync, federation, and MCP privacy."""

import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app
import engine
import i18n
import mcp_access
import mcp_helper
import mcp_server
import scansummary
import scanstore


def _make_drive_db(path, root, files, *, slot=None, seal=False):
    """Build a normalized scan DB for one drive root using deterministic per-drive ID offsets."""
    if slot is None:
        slot = scanstore.drive_slot(root)
    fb, db_base, sb = engine.id_bases(slot)
    now = time.time_ns()
    conn = engine.connect(str(path))
    conn.executescript(engine.SCHEMA)
    conn.execute(f'PRAGMA user_version = {engine.SCHEMA_VERSION}')
    conn.execute('INSERT INTO strings (id, val) VALUES (?, ?), (?, ?)', (sb, 'what', sb + 1, 'why'))
    folders = {root: db_base}
    total_size = sum(size for _, _, size, *_ in files)
    conn.execute('INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (?, ?, NULL, ?, ?)',
                 (db_base, root, total_size, len(files)))
    for folder, name, size, *rest in files:
        if folder not in folders:
            fid = db_base + len(folders)
            parent = os.path.dirname(folder.rstrip('\\'))
            if len(parent) == 2 and parent[1] == ':':
                parent += '\\'
            if parent not in folders:
                pfid = db_base + len(folders)
                folders[parent] = pfid
                conn.execute('INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (?, ?, ?, 0, 0)',
                             (pfid, parent, db_base))
            folders[folder] = fid
            conn.execute('INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (?, ?, ?, ?, 1)',
                         (fid, folder, folders.get(parent, db_base), size))
    for idx, (folder, name, size, *rest) in enumerate(files, start=1):
        kind = rest[0] if rest else 'other'
        advice = rest[1] if len(rest) > 1 else 'amber'
        ext = os.path.splitext(name)[1].lower()
        conn.execute(
            'INSERT INTO files_raw (id, folder_id, name, ext, kind, what_id, advice, reason_id, size, mtime, ctime) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (fb + idx, folders[folder], name, ext, kind, sb, advice, sb + 1, size, now, now),
        )
    conn.commit()
    conn.close()
    if seal:
        Path(str(path) + '.seal').write_bytes(b'{"version":1,"blake3":"abc","bytes":0}')
    return {
        'database': Path(path).name,
        'count': len(files),
        'total': total_size,
        'skipped': 0,
        'date': time.time_ns(),
        'partial': False,
        'scope': root,
        'elapsed': 1.0,
        'fast': True,
        'method': 'mft',
        'source': 'ui',
    }


def _explain(conn, sql, params=()):
    return '\n'.join(row[3] for row in conn.execute(f'EXPLAIN QUERY PLAN {sql}', params).fetchall())


class ScanStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data = Path(mcp_helper.long_path(tmp.name))
        self.mcp_dir = self.data / 'mcp'
        self.mcp_dir.mkdir()
        for owner, name, value in (
            (i18n, 'DATA_DIR', self.data),
            (i18n, 'SETTINGS_FILE', self.data / 'settings.json'),
            (mcp_helper, 'FOLDER', self.mcp_dir),
            (mcp_helper, 'LATEST', self.mcp_dir / 'latest-scan.json'),
            (mcp_helper, 'SHOW', self.mcp_dir / 'show.json'),
        ):
            patcher = patch.object(owner, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_per_drive_id_offsets_and_federated_query_plans(self):
        c_db = self.data / scanstore.make_db_name('C:\\')
        d_db = self.data / scanstore.make_db_name('D:\\')
        _make_drive_db(c_db, 'C:\\', [
            ('C:\\Work', 'alpha.bin', 500),
            ('C:\\Work', 'beta.log', 100, 'log', 'green'),
        ])
        _make_drive_db(d_db, 'D:\\', [
            ('D:\\Media', 'movie.mkv', 2000, 'video', 'amber'),
            ('D:\\Media', 'small.txt', 50, 'doc', 'amber'),
        ])

        analysis = scanstore.analysis_db_path(self.data)
        with closing(scanstore.open_view([c_db, d_db], analysis_db=analysis, readonly=False)) as conn:
            self.assertTrue(engine.is_normalized(conn))
            rows = conn.execute('SELECT name, size, path FROM files ORDER BY size DESC, id').fetchall()
            self.assertEqual([r['name'] for r in rows], ['movie.mkv', 'alpha.bin', 'beta.log', 'small.txt'])
            ids = [r[0] for r in conn.execute('SELECT id FROM files_raw').fetchall()]
            self.assertEqual(len(ids), len(set(ids)), 'file IDs must not collide across drives')
            self.assertEqual(scanstore.owner_database(ids[0], '', [c_db, d_db]), c_db)
            self.assertEqual(scanstore.owner_database(ids[-1], '', [c_db, d_db]), d_db)

            # Query plans must use MERGE (UNION ALL) + index scans instead of materializing full views.
            plan_files = _explain(conn, 'SELECT f.* FROM files f ORDER BY size DESC, id LIMIT 50')
            self.assertIn('MERGE (UNION ALL)', plan_files)
            self.assertIn('USING INDEX files_size', plan_files)
            self.assertNotIn('USE TEMP B-TREE FOR ORDER BY', plan_files)

            first_id = conn.execute('SELECT id FROM files_raw LIMIT 1').fetchone()[0]
            conn.execute("INSERT INTO duplicates VALUES (?, 'deadbeef', 100, 1)", (first_id,))
            conn.commit()
            plan_dupes = _explain(conn, 'SELECT f.*, d.digest, d.reclaim FROM duplicates d CROSS JOIN files f ON f.id=d.id')
            self.assertNotIn('MATERIALIZE files_raw', plan_dupes)
            self.assertIn('SEARCH r USING INTEGER PRIMARY KEY', plan_dupes)

            plan_children = _explain(conn, app.DRIVE_CHILDREN_NORMALIZED, ('C:\\',))
            self.assertIn('folders_parent', plan_children)
            self.assertIn('folders_path', plan_children)

    def test_single_drive_update_preserves_other_drive_and_keeps_1x_storage(self):
        c_db = self.data / scanstore.make_db_name('C:\\')
        d_old = self.data / scanstore.make_db_name('D:\\')
        c_entry = _make_drive_db(c_db, 'C:\\', [('C:\\', 'keep.txt', 100)], seal=True)
        d_entry_old = _make_drive_db(d_old, 'D:\\', [('D:\\', 'old.bin', 200)], seal=True)
        scansummary.build(c_db)
        scansummary.build(d_old)
        c_sum_mtime = scansummary.summary_path(c_db).stat().st_mtime_ns
        c_seal_bytes = Path(str(c_db) + '.seal').read_bytes()

        scanstore.publish_drives(self.data, {'C:\\': c_entry, 'D:\\': d_entry_old}, active_scope='all', source='ui')

        # Now update ONLY D:\ (as MCP does).
        d_new = self.data / scanstore.make_db_name('D:\\')
        d_entry_new = _make_drive_db(d_new, 'D:\\', [('D:\\', 'new.bin', 900)], seal=True)
        _, retired = scanstore.publish_drives(self.data, {'D:\\': d_entry_new}, source='mcp')
        for path in retired:
            scanstore.remove_database(path)

        # C:\ untouched (including seal and summary); D:\ old removed; exactly 2 drive DBs on disk.
        self.assertTrue(c_db.is_file())
        self.assertEqual(Path(str(c_db) + '.seal').read_bytes(), c_seal_bytes)
        self.assertEqual(scansummary.summary_path(c_db).stat().st_mtime_ns, c_sum_mtime)
        self.assertFalse(d_old.exists())
        self.assertFalse(Path(str(d_old) + '.seal').exists())
        self.assertTrue(d_new.is_file())
        self.assertEqual(sorted(p.name for p in self.data.glob('scan-*.sqlite')), sorted([c_db.name, d_new.name]))

        # Merged summary reflects C:\ + new D:\.
        merged = scansummary.build_many([c_db, d_new])
        self.assertEqual(sum(size for _, _, _, size, _ in merged), 1000)
        self.assertEqual(sum(cnt for _, _, _, _, cnt in merged), 2)

    def test_per_drive_locks_allow_parallel_different_drives_and_join_same_drive(self):
        with scanstore.acquire_drive_lock(self.data, 'C:\\', wait=False) as lock_c:
            self.assertTrue(lock_c.acquired)
            self.assertFalse(lock_c.waited)
            with scanstore.acquire_drive_lock(self.data, 'D:\\', wait=False) as lock_d:
                self.assertTrue(lock_d.acquired)

        # Test waiting/joining across threads on the same drive.
        started = threading.Event()
        release = threading.Event()
        holder_done = threading.Event()

        def holder():
            with scanstore.acquire_drive_lock(self.data, 'C:\\', wait=True) as lock:
                self.assertTrue(lock.acquired)
                started.set()
                release.wait(timeout=5)
            holder_done.set()

        t = threading.Thread(target=holder)
        t.start()
        self.assertTrue(started.wait(timeout=5))

        waiter_result = {}

        def waiter():
            with scanstore.acquire_drive_lock(self.data, 'C:\\', wait=True) as lock:
                waiter_result['acquired'] = lock.acquired
                waiter_result['waited'] = lock.waited

        w = threading.Thread(target=waiter)
        w.start()
        time.sleep(0.15)
        release.set()
        t.join(timeout=5)
        w.join(timeout=5)
        self.assertTrue(holder_done.is_set())
        self.assertEqual(waiter_result, {'acquired': True, 'waited': True})

    def test_external_update_event_reloads_ui_and_deletes_old_db(self):
        d_old = self.data / scanstore.make_db_name('D:\\')
        d_entry_old = _make_drive_db(d_old, 'D:\\', [('D:\\', 'old.bin', 100)])
        reg_old, _ = scanstore.publish_drives(self.data, {'D:\\': d_entry_old}, active_scope='all', source='ui')

        state = app.App.__new__(app.App)
        state.index_directory = self.data
        state.analysis_database = scanstore.analysis_db_path(self.data)
        state._use_analysis_db = True
        state.active_databases = [d_old]
        state.drive_databases = {'D:\\': d_old}
        state.database = d_old
        state.db = scanstore.open_view([d_old], analysis_db=state.analysis_database, readonly=False)
        state.last_loaded_updated_ns = reg_old['updated_ns']
        state.pending_external_reload = False
        state.closing = False
        state.job = None
        state.pages = {}
        state.keep_scan_db = Mock(get=lambda: True)
        state.active_page = 'dashboard'
        state.drive_list = [('D:\\', True)]
        state.scope = Mock()
        state.status = Mock()
        state.view_token = 0
        state.view_connection = None
        state.summary_token = 0
        state.summary_rows = None
        state.start_summary = Mock()
        state.update_cards = Mock()
        state.page_finished = Mock()
        state.refresh = Mock()
        self.addCleanup(lambda: state.db and state.db.close())

        # Start OS event watcher (0% idle CPU).
        fired = threading.Event()
        stop_event = threading.Event()
        stop_watch = scanstore.watch_updates(self.data, fired.set, stop_event)
        self.addCleanup(lambda: stop_watch() if stop_watch else stop_event.set())

        # Simulate MCP publishing a new D:\ scan and notifying the UI.
        d_new = self.data / scanstore.make_db_name('D:\\')
        d_entry_new = _make_drive_db(d_new, 'D:\\', [('D:\\', 'new.bin', 999), ('D:\\', 'two.bin', 1)])
        scanstore.publish_drives(self.data, {'D:\\': d_entry_new}, source='mcp')
        scanstore.notify_updated(self.data)

        self.assertTrue(fired.wait(timeout=3), 'named update event must wake watcher')
        self.assertTrue(state.check_external_scan())
        self.assertEqual(state.database, d_new)
        self.assertEqual((state.count, state.total), (2, 1000))
        self.assertFalse(d_old.exists(), 'UI must delete retired DB right after closing old handle')

    def test_notify_before_watch_opens_existing_event(self):
        # Calling notify_updated first creates the restricted-SDDL event; watch_updates must open it via OpenEventW.
        self.assertTrue(scanstore.notify_updated(self.data))
        fired = threading.Event()
        stop_event = threading.Event()
        stop_watch = scanstore.watch_updates(self.data, fired.set, stop_event)
        self.assertIsNotNone(stop_watch)
        self.addCleanup(stop_watch)
        self.assertTrue(scanstore.notify_updated(self.data))
        self.assertTrue(fired.wait(timeout=3))

    def test_multidrive_mcp_privacy_shield_blocks_attached_aliases(self):
        c_db = self.data / scanstore.make_db_name('C:\\')
        d_db = self.data / scanstore.make_db_name('D:\\')
        c_entry = _make_drive_db(c_db, 'C:\\', [('C:\\Open', 'public.txt', 10)])
        d_entry = _make_drive_db(d_db, 'D:\\', [
            ('D:\\Diary', 'secret.txt', 20),
            ('D:\\Diary\\Sub', 'deeper.txt', 30),
            ('D:\\Work', 'ok.txt', 40),
        ])
        scanstore.publish_drives(self.data, {'C:\\': c_entry, 'D:\\': d_entry}, source='ui')
        mcp_access.set_private(['D:\\Diary'])

        rows = mcp_server.call_tool('query_scan', {'sql': 'SELECT name FROM files_raw ORDER BY name'})['rows']
        self.assertEqual(rows, [['ok.txt'], ['public.txt']])
        self.assertEqual(mcp_server.call_tool('find_files', {})['matching_files'], 2)

        for sql in (
            'SELECT * FROM d0.files_raw',
            'SELECT * FROM d1.files_raw',
            'SELECT * FROM d1.folders_raw',
            'SELECT * FROM d1.files',
            'SELECT * FROM d1.issues',
            'SELECT * FROM main.files_raw',
            'SELECT * FROM files',
            'SELECT * FROM issues',
            'SELECT * FROM sqlite_temp_master',
        ):
            with self.subTest(sql):
                try:
                    text = json.dumps(mcp_server.call_tool('query_scan', {'sql': sql}))
                except mcp_server.ToolError:
                    continue
                self.assertNotIn('secret', text)
                self.assertNotIn('deeper', text)
                self.assertNotIn('Diary', text)

    def test_legacy_v1_read_and_upgrade_retires_old_file(self):
        old_db = self.data / 'scan-legacy1.sqlite'
        meta = _make_drive_db(old_db, 'C:\\', [('C:\\', 'old.txt', 50)], slot=0)
        app.write_scan_metadata(self.data, {
            'database': old_db.name,
            'count': 1,
            'total': 50,
            'skipped': 0,
            'date': meta['date'],
            'choice': 'all',
            'scope': 'C:\\',
        })
        reg = scanstore.read_registry(self.data)
        self.assertEqual(reg['version'], 1)
        self.assertEqual(scanstore.active_entries(self.data, reg)[0][2], old_db)

        new_db = self.data / scanstore.make_db_name('C:\\')
        new_entry = _make_drive_db(new_db, 'C:\\', [('C:\\', 'new.txt', 75)])
        upgraded, retired = scanstore.publish_drives(self.data, {'C:\\': new_entry}, source='mcp')
        self.assertEqual(upgraded['version'], 2)
        self.assertIn(old_db, retired)

    def test_keep_scan_db_false_stays_isolated_in_mcp(self):
        i18n.update_settings(keep_scan_db=False)
        source = self.data / 'folder'
        source.mkdir()
        (source / 'f.bin').write_bytes(b'x' * 32)
        res = mcp_helper.scan('c' * 16, [str(source)], False, threading.Event())
        self.assertEqual(res['status'], 'done')
        self.assertFalse((self.data / 'last-scan.json').exists())
        self.assertTrue((self.mcp_dir / 'latest-scan.json').is_file())
        mcp_helper.forget_scans(self.mcp_dir)
        self.assertEqual(list(self.mcp_dir.iterdir()), [])

    def test_analysis_db_invalidates_when_drive_db_changes(self):
        c_db = self.data / scanstore.make_db_name('C:\\')
        d_old = self.data / scanstore.make_db_name('D:\\')
        _make_drive_db(c_db, 'C:\\', [('C:\\', 'a.txt', 100)])
        _make_drive_db(d_old, 'D:\\', [('D:\\', 'old.bin', 200)])
        analysis = scanstore.analysis_db_path(self.data)
        with closing(scanstore.open_view([c_db, d_old], analysis_db=analysis, readonly=False)) as conn:
            conn.execute("INSERT INTO duplicates VALUES (1, 'deadbeef', 100, 1)")
            conn.commit()
        # Even if clear_analysis never ran (e.g. locked), opening with a new D:\ DB wipes stale rows.
        d_new = self.data / scanstore.make_db_name('D:\\')
        _make_drive_db(d_new, 'D:\\', [('D:\\', 'new.bin', 300)])
        with closing(scanstore.open_view([c_db, d_new], analysis_db=analysis, readonly=True)) as ro:
            self.assertEqual(ro.execute('SELECT count(*) FROM duplicates').fetchone()[0], 0)
        with closing(scanstore.open_view([c_db, d_new], analysis_db=analysis, readonly=False)) as rw:
            self.assertEqual(rw.execute('SELECT count(*) FROM duplicates').fetchone()[0], 0)

    def test_shield_blocks_main_plan_on_federated_connection(self):
        c_db = self.data / scanstore.make_db_name('C:\\')
        _make_drive_db(c_db, 'C:\\', [('C:\\Open', 'ok.txt', 10), ('C:\\Secret', 'hidden.txt', 20)])
        analysis = scanstore.analysis_db_path(self.data)
        with closing(scanstore.open_view([c_db], analysis_db=analysis, readonly=False)) as conn:
            conn.execute("INSERT INTO plan VALUES (1, 1, 10, 'keep', 'C:\\Secret\\hidden.txt')")
            conn.commit()
            allow = mcp_access.shield(conn, ['C:\\Secret'])
            conn.set_authorizer(allow)
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute('SELECT * FROM main.plan').fetchall()
            self.assertEqual([r[0] for r in conn.execute('SELECT name FROM files_raw').fetchall()], ['ok.txt'])

    def test_open_view_handles_empty_analysis_and_rejects_mixed_formats(self):
        c_db = self.data / scanstore.make_db_name('C:\\')
        legacy_db = self.data / scanstore.make_db_name('D:\\')
        _make_drive_db(c_db, 'C:\\', [('C:\\', 'a.txt', 10)])
        empty_analysis = self.data / 'empty-analysis.sqlite'
        empty_analysis.write_bytes(b'')
        with closing(scanstore.open_view([c_db], analysis_db=empty_analysis, readonly=True)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM duplicates').fetchone()[0], 0)

        with closing(sqlite3.connect(legacy_db)) as lc:
            lc.executescript(engine.LEGACY_SCHEMA)
        with self.assertRaisesRegex(sqlite3.OperationalError, 'Cannot combine'):
            scanstore.open_view([c_db, legacy_db], readonly=True)

    def test_open_view_enforces_max_attached_limit(self):
        dummy = [self.data / f'scan-{i}.sqlite' for i in range(scanstore.MAX_ATTACHED_DBS + 1)]
        with self.assertRaisesRegex(sqlite3.OperationalError, 'Too many scan databases'):
            scanstore.open_view(dummy, readonly=True)

    def test_watch_updates_stop_is_safe_and_idempotent(self):
        stop_event = threading.Event()
        stop = scanstore.watch_updates(self.data, lambda: None, stop_event)
        self.assertIsNotNone(stop)
        stop()
        stop()  # calling stop twice must never touch a closed handle


if __name__ == '__main__':
    unittest.main()

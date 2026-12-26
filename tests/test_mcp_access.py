"""What the user allows AI programs: access level, private folders, kept items, the record, and putting things back."""
import json
import os
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import tomllib
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import cleaners
import engine
import i18n
import mcp_access
import mcp_agents
import mcp_connect
import mcp_helper
import mcp_insight
import mcp_restore
import mcp_server

DAY_NS = mcp_server.DAY_NS


class Isolated(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.data = Path(mcp_helper.long_path(temporary.name))
        folder = self.data / 'mcp'
        folder.mkdir()
        for owner, name, value in (
                (i18n, 'DATA_DIR', self.data), (i18n, 'SETTINGS_FILE', self.data / 'settings.json'),
                (mcp_helper, 'FOLDER', folder), (mcp_helper, 'LATEST', folder / 'latest-scan.json'),
                (mcp_helper, 'SHOW', folder / 'show.json')):
            patcher = patch.object(owner, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def call(self, name, **arguments):
        return mcp_server.call_tool(name, arguments)


class PrivateTests(Isolated):
    def setUp(self):
        super().setUp()
        now = time.time_ns()
        path = mcp_helper.FOLDER / 'scan-test.sqlite'
        with closing(engine.connect(path)) as db:
            db.executescript(engine.SCHEMA)
            db.execute("INSERT INTO strings VALUES (1, 'what')")
            db.executemany('INSERT INTO folders_raw VALUES (?, ?, ?, ?, ?)', [
                (1, 'Q:\\', None, 60, 3), (2, 'Q:\\Diary', 1, 30, 2), (3, 'Q:\\Diary\\Deep', 2, 20, 1), (4, 'Q:\\Diary2', 1, 5, 1)])
            db.executemany(
                "INSERT INTO files_raw (id, folder_id, name, ext, kind, what_id, advice, reason_id, size, mtime, ctime) "
                "VALUES (?, ?, ?, '.txt', 'doc', 1, 'amber', 1, ?, ?, ?)",
                [(1, 2, 'secret1.txt', 10, now, now), (2, 3, 'secret2.txt', 20, now, now), (3, 4, 'open.txt', 5, now, now)])
            db.commit()
        mcp_helper.write_json(mcp_helper.LATEST, {'database': path.name, 'roots': ['Q:\\'], 'time': time.time(), 'files': 3, 'bytes': 60})
        mcp_access.set_private(['q:\\DIARY'])

    def test_private_parent_outside_the_scan_is_still_hidden(self):
        with closing(sqlite3.connect(mcp_helper.FOLDER / 'scan-test.sqlite')) as db:
            db.execute('UPDATE folders_raw SET parent_id=NULL WHERE id IN (3,4)')
            db.execute('DELETE FROM files_raw WHERE id=1')
            db.execute('DELETE FROM folders_raw WHERE id IN (1,2)')
            db.commit()
        self.assertEqual(self.call('query_scan', sql='SELECT name FROM files_raw')['rows'], [['open.txt']])
        self.assertEqual(self.call('find_files')['matching_bytes'], 5)

    def test_parent_totals_exclude_nested_private_folders_once(self):
        mcp_access.set_private([r'Q:\Diary', r'Q:\Diary\Deep'])
        self.assertEqual(self.call('query_scan', sql='SELECT size,count FROM folders_raw WHERE id=1')['rows'], [[30, 1]])
        with patch('mcp_insight.drives', return_value=[]):
            summary = self.call('overview')
        self.assertEqual(summary['scanned_folders'][0]['size'], 30)
        self.assertNotIn('bytes', summary['last_scan'])

    def test_no_tool_and_no_sql_reveals_a_private_name(self):
        attempts = ['SELECT * FROM files_raw', 'SELECT * FROM main.files_raw', 'SELECT * FROM folders_raw',
                    'SELECT * FROM main.folders_raw', 'SELECT * FROM files', 'SELECT * FROM main.files', 'SELECT * FROM folders',
                    'WITH files_raw AS (SELECT * FROM main.files_raw) SELECT * FROM files_raw',
                    'WITH x AS (SELECT * FROM main.files_raw) SELECT * FROM x',
                    'SELECT * FROM (SELECT * FROM main.files_raw) AS files_raw',
                    'SELECT (SELECT group_concat(name) FROM main.files_raw)',
                    'SELECT * FROM sqlite_temp_master', 'SELECT * FROM temp.sqlite_schema', 'SELECT * FROM issues',
                    "SELECT * FROM pragma_table_list", 'SELECT count(*) FROM main.files_raw WHERE name LIKE \'secret%\'']
        for sql in attempts:
            with self.subTest(sql):
                try:
                    text = json.dumps(self.call('query_scan', sql=sql))
                except mcp_server.ToolError:
                    continue
                self.assertNotIn('secret', text)
                self.assertNotIn('Diary\\\\', text)
        self.assertEqual(self.call('query_scan', sql='SELECT name FROM files_raw')['rows'], [['open.txt']])
        self.assertEqual(self.call('query_scan', sql='SELECT path FROM folders_raw ORDER BY id')['rows'], [['Q:\\'], ['Q:\\Diary2']])
        self.assertEqual(self.call('find_files')['matching_files'], 1)
        for folder in ('Q:\\', 'q:', 'Q:\\Diary2'):  # a parent of the private folder must not count what is in it
            for min_mb in (0, 1e-6):
                found = self.call('find_files', folder=folder, min_mb=min_mb)
                self.assertEqual((found['matching_files'], found['matching_bytes']), (1, 5), folder)
                self.assertEqual([file['path'] for file in found['files']], ['Q:\\Diary2\\open.txt'])
        for name, arguments in (('inspect', {'path': 'Q:\\Diary\\Deep'}), ('find_files', {'folder': 'Q:\\diary'}),
                                ('remember', {'keep': ['Q:\\Diary']}), ('show_in_app', {'path': 'Q:\\Diary'})):
            with self.subTest(name), self.assertRaisesRegex(mcp_server.ToolError, 'private'):
                self.call(name, **arguments)

    def test_a_private_folder_is_private_under_its_other_names(self):
        diary, link = self.data / 'tree' / 'Diary', self.data / 'link'
        (diary / 'Deep').mkdir(parents=True)
        (self.data / 'tree' / 'open').mkdir()
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(diary)], check=True, capture_output=True)
        self.addCleanup(os.rmdir, link)
        self.assertFalse(mcp_access.is_private(link, [str(self.data / 'tree' / 'open')]))
        self.assertTrue(mcp_access.is_private(link / 'Deep', [str(diary)]))
        self.assertTrue(mcp_access.is_private(diary / 'Deep', [str(link)]))  # the user chose the link

        tree, real = str(self.data / 'tree'), mcp_access._real
        # Q: stands for a folder, as after "subst Q: <tree>".
        with patch.object(mcp_access, '_real', lambda path: real(str(path).replace('Q:', tree, 1))):
            names = mcp_access.spellings([str(diary)], ['Q:\\', 'C:\\'])
            self.assertEqual(names, [str(diary), 'Q:\\Diary'])
            self.assertEqual(mcp_access.spellings([str(self.data)], ['Q:\\'])[1:], ['Q:\\'])
            mcp_access.set_private([str(diary)])  # the scan of Q: made in setUp
            self.assertEqual(self.call('query_scan', sql='SELECT name FROM files_raw')['rows'], [['open.txt']])

    def test_a_network_name_of_this_pc_is_refused(self):
        share = f'\\\\localhost\\{self.data.drive[0]}$'
        if not os.path.isdir(share):
            self.skipTest('the administrative shares are off')
        for path in (share, share + str(self.data)[2:], share + '\\not there'):
            with self.subTest(path), self.assertRaisesRegex(mcp_server.ToolError, 'drive letter'):
                mcp_server.full(path)
        self.assertFalse(mcp_access.other_name_for_this_pc(str(self.data)))

    def test_a_private_folder_is_taken_out_of_every_answer_and_proposal(self):
        answer = {'rows': [{'path': 'Q:\\Diary\\a'}, {'path': 'Q:\\Diary2\\b', 'size': 1}], 'error': 'cannot read Q:\\Diary\\a',
                  'groups': [{'size': 3, 'copies': [{'path': 'Q:\\diary\\x'}, {'path': 'Q:\\y'}]}]}
        self.assertEqual(mcp_access.hide(answer, ['Q:\\Diary']), {
            'rows': [{'path': 'Q:\\Diary2\\b', 'size': 1}], 'error': mcp_access.HIDDEN,
            'groups': [{'size': 3, 'copies': [{'path': 'Q:\\y'}]}]})
        folder = self.data / 'work'
        (folder / 'hidden').mkdir(parents=True)
        (folder / 'hidden' / 'x').write_bytes(b'1' * 7)
        (folder / 'y').write_bytes(b'1' * 3)
        mcp_access.set_private([str(folder / 'hidden')])
        with patch.object(i18n, 'DATA_DIR', self.data / 'elsewhere'), \
                patch.object(mcp_helper, 'check_picked', side_effect=lambda path: path):
            seen = self.call('preview_cleanup', paths=[str(folder)])
            self.assertEqual(seen['total_bytes'], 3)
            with self.assertRaisesRegex(mcp_server.ToolError, 'private'):
                self.call('preview_cleanup', paths=[str(folder / 'hidden')])
            with patch.object(mcp_server, 'run_helper', return_value={'status': 'declined'}) as helper:
                self.call('propose_cleanup', paths=[str(folder)])
        self.assertIn(str(folder / 'hidden'), helper.call_args.kwargs['kept'])


class AccessTests(Isolated):
    def test_each_level_allows_only_its_tools(self):
        i18n.update_settings(mcp_access='look')
        self.assertFalse(set(mcp_server.offered()) & mcp_server.CHANGES)
        with patch.object(mcp_server, 'run_helper', side_effect=AssertionError('opened a window')):
            with self.assertRaisesRegex(mcp_server.ToolError, 'look but not propose'):
                self.call('propose_cleanup', caches=['uv'])
        for value in ('off', 'something newer'):
            i18n.update_settings(mcp_access=value)
            self.assertEqual(mcp_server.offered(), [])
            with self.assertRaisesRegex(mcp_server.ToolError, 'turned AI access off'):
                self.call('overview')

    def test_kept_items_never_enter_a_plan(self):
        folder = self.data / 'keepme'
        (folder / 'in').mkdir(parents=True)
        self.call('remember', keep=[str(folder), 'uv'], reason='holiday photos')
        self.assertEqual(len(mcp_access.kept()), 2)
        with self.assertRaisesRegex(mcp_server.ToolError, 'keep'):
            self.call('preview_cleanup', caches=['uv'])
        with patch.object(mcp_helper, 'check_picked', side_effect=lambda path: path), \
                self.assertRaisesRegex(mcp_server.ToolError, 'holiday photos'):
            self.call('preview_cleanup', paths=[str(folder / 'in')])
        self.assertIn(str(folder), mcp_server.always_kept())
        self.assertEqual(self.call('remember', forget=['uv'])['forgotten'], 1)
        self.assertEqual([entry['item'] for entry in mcp_access.kept()], [str(folder)])
        with self.assertRaises(mcp_server.ToolError):
            self.call('remember', keep=[str(self.data / 'missing')])

    def test_every_call_is_recorded_and_the_record_stays_small(self):
        self.call('query_scan')
        with self.assertRaises(mcp_server.ToolError):
            self.call('nope')
        self.assertEqual([(entry['tool'], entry['ok']) for entry in mcp_access.calls()], [('nope', False), ('query_scan', True)])
        for _ in range(2500):
            mcp_access.record_call('x', 'find_files', {'folder': 'D:\\' + 'a' * 500}, True, 1)
        self.assertLessEqual((mcp_helper.FOLDER / 'calls.jsonl').stat().st_size, mcp_access.MAX_LOG_BYTES)
        self.assertEqual(mcp_access.calls(1)[0]['client'], 'x')

    def test_show_in_app_leaves_one_request(self):
        with patch.object(mcp_server, 'start_process', return_value=None) as start:
            self.call('show_in_app', path=str(self.data))
        self.assertFalse(start.call_args.args[1])
        self.assertNotIn('--mcp-scan', start.call_args.args[0])
        self.assertEqual(json.loads(mcp_helper.SHOW.read_text(encoding='utf-8'))['path'], str(self.data))


class RestoreTests(Isolated):
    def setUp(self):
        super().setUp()
        self.bin = self.data / 'bin'
        self.bin.mkdir()
        self.when = time.time()

    def binned(self, name, original, content=b'data', when=None):
        path = str(original)
        filetime = int((when or self.when) * 1e7) + mcp_restore.EPOCH
        (self.bin / f'$I{name}').write_bytes(
            struct.pack('<qqqi', 2, len(content), filetime, len(path) + 1) + (path + '\0').encode('utf-16-le'))
        (self.bin / f'$R{name}').write_bytes(content)

    def test_only_the_items_of_that_cleanup_go_back_and_nothing_is_replaced(self):
        root = self.data / 'project'
        self.binned('A.bin', root / 'gone' / 'a.bin')
        self.binned('B.bin', root / 'b.bin', b'old')
        self.binned('C.bin', root / 'earlier.bin', when=self.when - 900)
        self.binned('D.bin', self.data / 'other' / 'd.bin')
        (self.bin / '$Ibroken').write_bytes(b'xx')
        root.mkdir()
        (root / 'b.bin').write_bytes(b'new')
        receipt = {'id': 'x', 'start': self.when - 1, 'end': self.when + 1, 'roots': [str(root)]}
        with patch.object(mcp_restore, 'bin_folders', return_value=[str(self.bin)]):
            session = mcp_helper.RestoreSession('0' * 16, receipt)
            session.prepare()
            self.assertEqual((session.snapshot()['count'], session.snapshot()['bytes']), (1, 7))
            session.act('toggle', 0)
            session.act('start')
            self.assertEqual(session.stage, 'asking')  # nothing ticked
            session.act('toggle', 0)
            session.finish(session.chosen())
        self.assertEqual((root / 'gone' / 'a.bin').read_bytes(), b'data')
        self.assertEqual((root / 'b.bin').read_bytes(), b'new')
        self.assertEqual((self.bin / '$RB.bin').read_bytes(), b'old')
        self.assertFalse((root / 'earlier.bin').exists())
        self.assertEqual((session.result['restored_bytes'], session.result['items'][0]['left_in_place']), (4, 1))

    def test_receipts_do_not_grow_with_the_files(self):
        for index in range(mcp_restore.MAX_RECEIPTS + 5):
            mcp_restore.save_receipt(str(index), 1, 2, ['C:\\a'], 5, False)
        self.assertEqual(len(mcp_restore.receipts()), mcp_restore.MAX_RECEIPTS)
        self.assertLess(mcp_restore._receipts_file().stat().st_size, 200 * mcp_restore.MAX_RECEIPTS)

    def test_the_server_asks_before_restoring(self):
        mcp_restore.save_receipt('abc', self.when - 1, self.when + 1, [str(self.data / 'p')], 4, False)
        with patch.object(mcp_restore, 'bin_folders', return_value=[str(self.bin)]), \
                patch.object(mcp_server, 'run_helper', return_value={'status': 'declined'}) as helper:
            with self.assertRaisesRegex(mcp_server.ToolError, 'Nothing of that'):
                self.call('propose_restore', id='abc')
            self.binned('A', self.data / 'p' / 'a')
            self.assertEqual(self.call('cleanup_history')['proposed_by_ai'][0]['still_restorable_items'], 1)
            self.assertEqual(self.call('propose_restore', id='abc')['status'], 'declined')
        self.assertEqual(helper.call_args.kwargs['restore']['id'], 'abc')


class ConnectTests(Isolated):
    def setUp(self):
        super().setUp()
        self.home = self.data / 'home'
        self.home.mkdir()
        environment = {'USERPROFILE': str(self.home), 'APPDATA': str(self.home / 'r'), 'LOCALAPPDATA': str(self.home / 'l')}
        for patcher in (patch.dict(os.environ, environment), patch.object(mcp_connect.shutil, 'which', return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_other_settings_survive_connecting_and_disconnecting(self):
        (self.home / '.cursor').mkdir()
        config = self.home / '.cursor' / 'mcp.json'
        before = {'mcpServers': {'other': {'command': 'x'}}, 'theme': '深色'}
        config.write_text(json.dumps(before), encoding='utf-8')
        self.assertEqual(mcp_connect.overview(), [{'key': 'cursor', 'label': 'Cursor', 'state': 'available'}])
        mcp_connect.connect('cursor')
        self.assertEqual(mcp_connect.overview()[0]['state'], 'connected')
        self.assertEqual(json.loads(config.read_text(encoding='utf-8'))['mcpServers']['other'], {'command': 'x'})
        mcp_connect.disconnect('cursor')
        self.assertEqual(json.loads(config.read_text(encoding='utf-8')), before)

    def test_all_local_json_clients_preserve_existing_servers(self):
        for key in ('antigravity', 'antigravity_ide', 'antigravity_old', 'windsurf', 'gemini',
                    'vscode', 'lmstudio', 'cursor', 'claude_desktop', 'claude_code'):
            with self.subTest(key=key):
                client = mcp_connect.BY_KEY[key]
                file = mcp_connect._config(client)
                file.parent.mkdir(parents=True, exist_ok=True)
                original = {client.section: {'other': {'command': 'other.exe'}}}
                file.write_text(json.dumps(original), encoding='utf-8')
                mcp_connect.connect(key)
                self.assertEqual(mcp_connect.state(client), 'connected')
                self.assertEqual(json.loads(file.read_text(encoding='utf-8'))[client.section]['other'],
                                 {'command': 'other.exe'})
                mcp_connect.disconnect(key)
                self.assertEqual(json.loads(file.read_text(encoding='utf-8')), original)

    def test_antigravity_profiles_and_grok(self):
        for name in ('config', 'antigravity', 'antigravity-ide'):
            (self.home / '.gemini' / name).mkdir(parents=True)
        (self.home / '.grok').mkdir()
        keys = {c.key for c in mcp_connect.installed()}
        self.assertTrue({'antigravity', 'antigravity_ide', 'grok'} <= keys)
        self.assertNotIn('antigravity_old', keys)
        mcp_connect.connect('antigravity')
        self.assertTrue((self.home / '.gemini/config/mcp_config.json').is_file())
        mcp_connect.connect('grok')
        config = self.home / '.grok/config.toml'
        self.assertIn('tarodisk', tomllib.loads(config.read_text())['mcp_servers'])
        mcp_connect.disconnect('grok')
        self.assertNotIn('tarodisk', config.read_text())

    def test_codex_toml_keeps_comments_and_replaces_an_old_entry(self):
        (self.home / '.codex').mkdir()
        config = self.home / '.codex' / 'config.toml'
        original = '# mine\nmodel = "x"\n\n[mcp_servers.other]\ncommand = "y"\n'
        config.write_text(original + '\n[mcp_servers.tarodisk]\ncommand = "old.exe"\n[mcp_servers.tarodisk.env]\nA = "1"\n', encoding='utf-8')
        self.assertEqual(mcp_connect.state(mcp_connect.BY_KEY['codex']), 'outdated')
        mcp_connect.connect('codex')
        text = config.read_text(encoding='utf-8')
        self.assertTrue(text.startswith(original.rstrip()))
        self.assertEqual(set(tomllib.loads(text)['mcp_servers']), {'other', 'tarodisk'})
        self.assertNotIn('env', tomllib.loads(text)['mcp_servers']['tarodisk'])
        self.assertTrue((self.home / '.agents/skills/tarodisk/SKILL.md').is_file())
        mcp_connect.disconnect('codex')
        self.assertEqual(config.read_text(encoding='utf-8').strip(), original.strip())
        self.assertFalse((self.home / '.agents/skills/tarodisk').exists())

    def test_a_file_it_cannot_read_is_left_alone(self):
        (self.home / 'r/Code/User').mkdir(parents=True)
        config = self.home / 'r/Code/User/mcp.json'
        config.write_text('{ // comment\n "servers": {} }', encoding='utf-8')
        with self.assertRaises(OSError):
            mcp_connect.connect('vscode')
        self.assertIn('// comment', config.read_text(encoding='utf-8'))


class ConcurrentScanTests(Isolated):
    def scan(self, suffix):
        return mcp_helper.scan(suffix * 16, [str(self.data / suffix)], False, threading.Event())

    @staticmethod
    def fake(database, *args, **kwargs):
        Path(database).touch()
        return 0, 0, 0, {}

    def test_two_clients_never_remove_the_newer_result(self):
        from concurrent.futures import ThreadPoolExecutor
        started, resume = threading.Event(), threading.Event()

        def baseline(database, *_):
            if database.name.startswith('scan-a'):
                started.set()
                resume.wait(4)

        with patch.object(engine, 'scan_to_file', self.fake), patch.object(engine, 'auto_save_baseline', baseline), \
                ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.scan, 'a')
            self.assertTrue(started.wait(4))
            second = pool.submit(self.scan, 'b')
            try:
                second.result(timeout=0.5)
            except TimeoutError:
                pass  # serialized writers may wait for the first baseline
            finally:
                resume.set()
            first.result(timeout=5)
            newest = second.result(timeout=5)
        meta = json.loads(mcp_helper.LATEST.read_text())
        self.assertEqual(meta['database'], newest['database'])
        self.assertTrue((mcp_helper.FOLDER / newest['database']).is_file())

    def test_retirement_does_not_remove_another_process_scan(self):
        import sys
        script = (
            "import scanstore,sys; from pathlib import Path; "
            "lock=scanstore.acquire_drive_lock(Path(sys.argv[1]), 'custom', required=True); "
            "print(lock.acquired,flush=True); sys.stdin.readline(); lock.release()")
        with patch.object(engine, 'scan_to_file', self.fake), patch.object(engine, 'auto_save_baseline'):
            first = self.scan('a')
        with subprocess.Popen([sys.executable, '-c', script, str(mcp_helper.FOLDER)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), 'True')
                mcp_helper.forget_scans(before=time.time())
                self.assertTrue(mcp_helper.LATEST.is_file())
                self.assertTrue((mcp_helper.FOLDER / first['database']).exists())
            finally:
                child.communicate('done\n', timeout=10)
        mcp_helper.forget_scans()
        self.assertFalse(mcp_helper.LATEST.exists())

    def test_failed_publication_and_expired_retirement_keep_the_current_scan(self):
        with patch.object(engine, 'scan_to_file', self.fake), patch.object(engine, 'auto_save_baseline'):
            first = self.scan('a')
            with patch.object(mcp_helper, 'write_json', side_effect=PermissionError), self.assertRaises(PermissionError):
                self.scan('b')
        self.assertEqual([p.name for p in mcp_helper.FOLDER.glob('scan-*')], [first['database']])
        mcp_helper.forget_scans(before=first['time'] - 1)
        self.assertTrue(mcp_helper.LATEST.is_file())
        self.assertTrue((mcp_helper.FOLDER / first['database']).exists())


class InsightTests(Isolated):
    def scan(self, root):
        result = mcp_helper.scan(os.urandom(8).hex(), [str(root)], False, threading.Event())
        self.assertEqual(result['status'], 'done')
        return result

    def test_overview_and_growth_select_one_snapshot_each(self):
        root = self.data / 'snapshot'
        root.mkdir()
        self.scan(root)
        selected = mcp_server.newest_scan()
        for tool in ('overview', 'what_changed'):
            with self.subTest(tool=tool), patch.object(mcp_insight, 'drives', return_value=[]), \
                    patch.object(mcp_server, 'newest_scan', side_effect=[selected, AssertionError('reread')]), \
                    patch.object(mcp_insight, 'growth', return_value={}) as growth:
                result = self.call(tool)
                if tool == 'overview':
                    self.assertEqual(result['last_scan']['made_at'], selected[1]['made_at'])
                    self.assertEqual(len(result['scanned_folders']), 1)
                else:
                    self.assertEqual(growth.call_args.args[1], selected[2])

    def test_growth_duplicates_and_waste_leave_the_scan_untouched(self):
        root = self.data / 'files'
        (root / 'big' / 'deep').mkdir(parents=True)
        (root / 'crash.dmp').write_bytes(b'd' * 10)
        self.scan(root)
        with self.assertRaisesRegex(mcp_server.ToolError, 'no earlier scan'):
            self.call('what_changed')
        time.sleep(0.01)
        block = os.urandom(3 * 1024 * 1024)
        (root / 'big' / 'deep' / 'movie.mp4').write_bytes(block)
        (root / 'big' / 'deep' / 'movie (1).mp4').write_bytes(block)
        # One scan a day is kept as a baseline, so the first is moved back a day.
        history = next((self.data / 'baselines').glob('history-*'))
        with closing(sqlite3.connect(history)) as db:
            db.execute('UPDATE baseline_snapshots SET captured = captured - ?', (DAY_NS,))
            db.commit()
        self.scan(root)
        database = mcp_server.newest_scan()[0][0]
        # A runner's temp folder can be protected AppData. Model ordinary user media
        # explicitly so the waste detector can include these two copies on any host.
        with closing(sqlite3.connect(database)) as db:
            self.assertEqual(db.execute("UPDATE files_raw SET advice='amber' WHERE ext='.mp4'").rowcount, 2)
            db.commit()
        before = database.read_bytes()
        grown = self.call('what_changed')
        self.assertEqual(grown['grown_bytes'], 2 * len(block))
        self.assertTrue(grown['folders'][0]['path'].endswith('big\\deep'))
        found = self.call('find_duplicates', min_mb=1)
        self.assertEqual((found['groups_found'], found['reclaimable_bytes']), (1, len(block)))
        kinds = {group['kind'] for group in self.call('list_items', kind='waste')['waste']}
        self.assertLessEqual({'crash_dumps', 'saved_twice'}, kinds)
        self.assertEqual(database.read_bytes(), before)

    @unittest.skipUnless(mcp_agents.shutil.which('git'), 'Git')
    def test_a_worktree_is_finished_only_when_nothing_would_be_lost(self):
        def git(folder, *arguments):
            subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-C', str(folder), *arguments],
                           check=True, capture_output=True, env=dict(os.environ))
        main = self.data / 'repo'
        main.mkdir()
        git(main, 'init')
        (main / 'a').write_text('1')
        git(main, 'add', '.')
        git(main, 'commit', '-m', 'one')
        done, dirty, loose = (self.data / name for name in ('done', 'dirty', 'loose'))
        git(main, 'worktree', 'add', '-b', 'x', str(done))
        git(main, 'worktree', 'add', '-b', 'y', str(dirty))
        git(main, 'worktree', 'add', '--detach', str(loose))
        (dirty / 'new').write_text('2')
        (loose / 'a').write_text('3')
        git(loose, 'commit', '-am', 'only here')
        cancel = threading.Event()
        self.assertEqual([mcp_agents.worktree(str(path), cancel)['finished'] for path in (done, dirty, loose)], [True, False, False])
        self.assertIsNone(mcp_agents.worktree(str(main), cancel))

    def test_only_old_versions_and_proven_leftovers_open_appdata(self):
        inside = os.path.join(Path.home(), 'AppData', 'Local')
        with patch.object(mcp_insight, 'appdata_exceptions', return_value=[inside + '\\GoneApp']):
            self.assertTrue(mcp_helper.in_exceptions(inside + '\\goneapp'))
            for path in (inside, inside + '\\GoneApp\\x', inside + '\\Other', 'C:\\Windows'):
                self.assertFalse(mcp_helper.in_exceptions(path), path)
        folder = self.data / 'versions'
        for name in ('2.1.9', '2.1.10', 'notes'):
            (folder / name).mkdir(parents=True)
        with patch.object(mcp_agents, 'VERSION_FOLDERS', (('X', str(folder)),)):
            self.assertEqual([os.path.basename(path) for _, path, _ in mcp_agents.old_version_paths()], ['2.1.9'])


class RegistryTests(unittest.TestCase):
    def test_the_bundle_is_the_same_every_time_and_matches_its_listing(self):
        import hashlib
        import sys
        import zipfile
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
        import build_mcpb
        with tempfile.TemporaryDirectory() as folder:
            first, listing = build_mcpb.build(Path(folder) / 'a')
            second, _ = build_mcpb.build(Path(folder) / 'b')
            self.assertEqual(first.read_bytes(), second.read_bytes())
            data = json.loads(listing.read_text(encoding='utf-8'))
            self.assertEqual(data['packages'][0]['fileSha256'], hashlib.sha256(first.read_bytes()).hexdigest())
            self.assertLessEqual(len(data['description']), 100)
            with zipfile.ZipFile(first) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertIn(manifest['server']['entry_point'], archive.namelist())
            self.assertEqual({tool['name'] for tool in manifest['tools']}, set(mcp_server.TOOLS))


if __name__ == '__main__':
    unittest.main()

"""The tools offered to AI programs: read-only by design, and no cleanup without the user's window."""
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cleaners
import engine
import i18n
import mcp_helper
import mcp_server


class ToolTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.data = Path(mcp_helper.long_path(temporary.name))
        folder = self.data / 'mcp'
        folder.mkdir()
        for owner, name, value in ((i18n, 'DATA_DIR', self.data), (mcp_helper, 'FOLDER', folder),
                                   (mcp_helper, 'LATEST', folder / 'latest-scan.json')):
            patcher = patch.object(owner, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.home = str(Path.home())
        now = time.time_ns()
        db = engine.connect(folder / 'scan-test.sqlite')
        db.executescript(engine.SCHEMA)
        db.execute("INSERT INTO strings (id, val) VALUES (1, 'what'), (2, 'why')")
        db.executemany('INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (?, ?, ?, ?, ?)', [
            (1, 'C:\\', None, 600, 3), (2, self.home, 1, 500, 2), (3, 'C:\\Other', 1, 60, 1)])
        db.executemany('INSERT INTO files_raw (id, folder_id, name, ext, kind, what_id, advice, reason_id, size, '
                       'mtime, ctime) VALUES (?, ?, ?, ?, ?, 1, ?, 2, ?, ?, ?)', [
                           (1, 2, 'Big.ISO', '.iso', 'installer', 'amber', 400, now - 400 * mcp_server.DAY_NS, now),
                           (2, 2, 'new.log', '.log', 'log', 'green', 100, now, now),
                           (3, 3, 'x.dll', '.dll', 'library', 'red', 60, now, now)])
        db.commit()
        db.close()
        mcp_helper.write_json(mcp_helper.LATEST, {'database': 'scan-test.sqlite', 'roots': ['C:\\'],
                                                  'time': time.time(), 'files': 3, 'bytes': 560})

    def call(self, name, **arguments):
        return mcp_server.call_tool(name, arguments)

    def test_folders_can_be_drilled_into(self):
        self.assertEqual(self.call('overview')['scanned_folders'][0]['path'], 'C:\\')
        top = self.call('inspect', path='c:\\')
        self.assertEqual([folder['size'] for folder in top['folders']], [500, 60])
        self.assertFalse(top['can_be_proposed'])

    def test_file_filters_combine_and_names_are_redacted(self):
        found = self.call('find_files', folder='%USERPROFILE%', extensions=['iso'], not_modified_for_days=365)
        self.assertEqual((found['matching_files'], found['matching_bytes']), (1, 400))
        self.assertEqual(found['files'][0]['path'], '%USERPROFILE%\\Big.ISO')
        self.assertEqual(self.call('find_files', verdict='red')['files'][0]['size'], 60)
        self.assertEqual(self.call('find_files', folder='C:\\Oth')['matching_files'], 0)  # whole folder names only

    @unittest.skipUnless(mcp_server._ACCOUNT_RE, 'generic account name')
    def test_the_account_name_is_hidden_everywhere_and_can_be_sent_back(self):
        name = os.environ['USERNAME']
        hidden = mcp_server.redact({'a': [f'C:\\Temp\\tool_{name.upper()}\\x', f'{name}ish']})
        self.assertEqual(hidden, {'a': ['C:\\Temp\\tool_%USERNAME%\\x', f'{name}ish']})
        self.assertEqual(mcp_server.full(hidden['a'][0]).lower(), f'c:\\temp\\tool_{name}\\x'.lower())

    def test_sql_reads_and_nothing_else(self):
        rows = self.call('query_scan', sql="SELECT size FROM folders_raw WHERE path = '%USERPROFILE%'")['rows']
        self.assertEqual(rows, [[500]])
        for sql in ('DELETE FROM files_raw', "ATTACH 'x.db' AS x", 'PRAGMA user_version = 3', 'DROP TABLE strings',
                    "SELECT load_extension('x')", 'CREATE TEMP TABLE a (b)', 'SELECT 1; SELECT 2'):
            with self.subTest(sql), self.assertRaises(mcp_server.ToolError):
                self.call('query_scan', sql=sql)

    def test_a_runaway_query_is_stopped(self):
        endless = 'WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT count(*) FROM n'
        with patch.object(mcp_server, 'QUERY_SECONDS', 0.2), self.assertRaisesRegex(mcp_server.ToolError, 'longer'):
            self.call('query_scan', sql=endless)

    def test_arguments_are_checked(self):
        for name, arguments in (('nope', {}), ('find_files', {'limit': 'x'}), ('find_files', {'min_mb': True}),
                                ('inspect', {}), ('find_duplicates', {'paths': 'C:\\a'}), ('list_items', {'kind': 'caches', 'a': 1}),
                                ('list_items', {'kind': 'caches', 'idle_days': 3}),
                                ('find_files', {'verdict': 'blue'})):
            with self.subTest(name), self.assertRaises(mcp_server.ToolError):
                mcp_server.call_tool(name, arguments)

    def test_compare_files_reads_content(self):
        for name, content in (('a', b'same'), ('b', b'same'), ('c', b'else')):
            (self.data / name).write_bytes(content)
        os.link(self.data / 'c', self.data / 'd')
        result = self.call('find_duplicates', paths=[str(self.data / name) for name in 'abcd'])
        self.assertEqual([group['same_file_on_disk'] for group in result['identical']], [False, True])

    def test_only_one_scan_is_kept(self):
        source = self.data / 'files'
        source.mkdir()
        (source / 'one.bin').write_bytes(b'1' * 50)
        first = mcp_helper.scan('a' * 16, [str(source)], False, threading.Event())
        self.assertEqual((first['status'], first['files'], first['bytes']), ('done', 1, 50))
        mcp_helper.scan('b' * 16, [str(source)], False, threading.Event())
        self.assertEqual([path.name for path in mcp_helper.FOLDER.glob('scan-*')], [f"scan-{'b' * 16}.sqlite"])

    def test_a_slow_tool_answers_and_can_be_joined(self):
        release = threading.Event()
        jobs, task = mcp_server.Jobs(), Mock(side_effect=lambda: release.wait(5) and 'finished')
        self.assertEqual(jobs.run('key', task, 0.05)['status'], 'running')
        release.set()
        self.assertEqual(jobs.run('key', task, 5), 'finished')
        task.assert_called_once()

    def test_a_result_nobody_collected_is_not_returned_later(self):
        jobs, task = mcp_server.Jobs(), Mock(side_effect=['old', 'new'])
        release = threading.Event()
        self.assertEqual(jobs.run('key', lambda: release.wait(5) and task(), 0.05)['status'], 'running')
        job = jobs.running['key']
        release.set()
        job['done'].wait(5)
        job['ended'] -= mcp_server.RESULT_SECONDS + 1
        self.assertEqual(jobs.run('key', task, 5), 'new')

    def test_only_complete_paths_are_accepted(self):
        self.assertEqual(mcp_helper.full_path('c:').lower(), 'c:\\')
        for path in ('docs', 'C:docs', '\\docs', '..', '', 'C:\\Users\\%OTHER_USER%\\x'):
            with self.subTest(path), self.assertRaises(ValueError):
                mcp_helper.full_path(path)

    def test_other_accounts_are_never_mistaken_for_this_one(self):
        users = os.path.dirname(self.home)
        hidden = mcp_server.redact(users + '\\Bob Smith\\Videos\\a.mp4')
        self.assertEqual(hidden, users + '\\%OTHER_USER%\\Videos\\a.mp4')
        with self.assertRaises(mcp_server.ToolError):
            mcp_server.full(hidden)
        backup = 'Q:\\Users\\' + os.environ['USERNAME'] + '\\a.mp4'
        self.assertEqual(mcp_server.full(mcp_server.redact(backup)).lower(), backup.lower())
        self.assertEqual(mcp_server.redact('C:\\Users\\Public\\a'), 'C:\\Users\\Public\\a')

    def test_scans_are_forgotten(self):
        mcp_helper.forget_scans()
        self.assertEqual(list(mcp_helper.FOLDER.iterdir()), [])

    def test_a_scan_another_account_would_run_falls_back(self):
        done = {'status': 'done', 'database': 'x', 'time': 1}
        for own, helper in ((False, AssertionError('prompted')), (True, mcp_server.HelperLost('gone'))):
            with self.subTest(own), patch.object(cleaners, 'is_admin', return_value=False), \
                    patch('windows.elevates_as_self', return_value=own), \
                    patch.object(mcp_server, 'run_helper', side_effect=helper), \
                    patch.object(mcp_helper, 'scan', side_effect=lambda *_: dict(done)) as scan:
                self.assertIn('slower', self.call('scan', roots=['C:'])['note'])
                self.assertEqual(scan.call_args.args[1:3], (['C:\\'], False))

    # ---- cleanup ----

    def test_a_keep_entry_that_protects_nothing_is_an_error(self):
        root, _ = self.tree('a/1', 'b')
        (self.data / 'elsewhere').write_bytes(b'')
        self.assertEqual(mcp_server.check_keep((), [str(root)], [str(root / 'a')]), [mcp_helper.long_path(root / 'a')])
        for keep in (root / 'typo', self.data / 'elsewhere', 'a'):
            with self.subTest(keep), self.assertRaises(mcp_server.ToolError):
                mcp_server.check_keep((), [str(root)], [str(keep)])

    def test_links_go_with_their_folder_and_are_never_followed(self):
        import _winapi
        root, _ = self.tree('real/1')
        outside = self.data / 'outside'
        outside.mkdir()
        (outside / 'precious').write_bytes(b'x' * 99)
        _winapi.CreateJunction(str(outside), str(root / 'link'))
        plan = cleaners.prepare(mcp_helper.Picked(str(root), 'files', (), cleaners.COST), threading.Event(), paths=[str(root)])
        self.assertEqual((plan.size, plan.errors), (10, []))
        with patch('recyclebin.room', return_value=1 << 40), patch('recyclebin.send') as send:
            cleaners.clean(plan, threading.Event(), Mock(), to_bin=True)
        self.assertEqual(send.call_args_list[0].args[0], [str(root)])
        cache = cleaners.prepare(cleaners.Target('t', 'windows', (str(root),), cleaners.SAFE), threading.Event())
        self.assertEqual((cache.size, len(cache.errors)), (10, 1))  # caches still leave links alone

    def test_a_stopped_cleanup_says_so(self):
        plans = [cleaners.CleanupPlan(mcp_helper.Picked(path, 'files', (), cleaners.COST), size=30, files=3, whole=True)
                 for path in ('C:\\x', 'C:\\y')]
        cancel = threading.Event()
        with patch.object(cleaners, 'clean', side_effect=lambda *_, **__: cancel.set() or (10, 1, [])), \
                patch('devpages.CleanupReport'):
            result = mcp_helper.execute(plans, True, cancel, Mock())
        self.assertEqual((result['status'], result['not_reached_bytes'], len(result['items'])), ('stopped', 50, 2))


    def tree(self, *names):
        root = self.data / 'project'
        for name in names:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x' * 10)
        target = mcp_helper.Picked(str(root), 'files', (), cleaners.COST)
        return root, cleaners.prepare(target, threading.Event(), paths=[str(root)])

    def test_the_preview_shows_signs_that_something_still_matters(self):
        root, plan = self.tree('old.bin', 'repo/.git/HEAD', 'repo/new.py')
        os.utime(root / 'old.bin', (1, 1))
        plan = cleaners.prepare(plan.target, threading.Event(), paths=[str(root)])
        seen = mcp_helper.describe(plan)
        self.assertEqual((seen['files'], seen['changed_in_last_7_days']['files']), (3, 2))
        self.assertEqual(seen['git_repositories'], [str(root / 'repo')])

    def test_what_the_ai_keeps_is_left_out(self):
        root, plan = self.tree('a/1', 'a/2', 'b/3')
        mcp_helper.without(plan, [str(root / 'a' / '1').upper(), str(root / 'b')])
        self.assertEqual((plan.files, plan.size), (1, 10))
        with patch('recyclebin.room', return_value=1 << 40), patch('recyclebin.send', side_effect=lambda paths, _: [
                os.remove(path) for path in paths]) as send:
            cleaners.clean(plan, threading.Event(), Mock(), to_bin=True)
        self.assertEqual(send.call_args.args[0], [str(root / 'a' / '2')])
        mcp_helper.without(plan, [str(root)])
        self.assertEqual((plan.files, plan.roots), (0, []))

    def test_the_window_session_cleans_only_what_stays_ticked(self):
        _, first = self.tree('a/1')
        second = cleaners.CleanupPlan(cleaners.BY_KEY['windows_temp'])
        session = mcp_helper.Session('0' * 16, ['windows_temp'], ['x'], note='n' * 9999)
        self.assertEqual(len(session.note), mcp_helper.MAX_NOTE)
        with patch.object(mcp_helper, 'build_plans', side_effect=[[second], [first]]), \
                patch('recyclebin.room', return_value=1 << 40):
            session.act('start')
            self.assertEqual(session.stage, 'preparing')
            session.prepare()
            self.assertEqual(session.chosen(), [first])
            session.act('toggle', 1)
            session.act('start')  # nothing ticked
            self.assertEqual(session.stage, 'asking')
            session.act('toggle', 1)
            with patch.object(session, 'work') as work:
                session.act('start')
        self.assertEqual((session.stage, work.call_count), ('cleaning', 1))

    @staticmethod
    def short(path):
        import ctypes
        buffer = ctypes.create_unicode_buffer(300)
        ctypes.windll.kernel32.GetShortPathNameW(path, buffer, 300)
        return buffer.value or path

    def test_protected_places_cannot_be_proposed(self):
        env = os.environ
        for path in ('C:\\', env['WINDIR'], env['WINDIR'] + '\\System32', env['ProgramFiles'] + '\\App',
                     env['LOCALAPPDATA'] + '\\x', self.home, self.home + '\\Documents', os.path.dirname(self.home),
                     'C:\\$Recycle.Bin\\x', '\\\\server\\share\\x', 'C:', 'docs', self.short(env['ProgramFiles'] + '\\Common Files')):
            with self.subTest(path), self.assertRaises((OSError, ValueError)):
                mcp_helper.check_picked(path)

    def test_the_server_never_deletes_and_passes_on_the_users_answer(self):
        with patch.object(mcp_server, 'run_helper', return_value={'status': 'declined'}) as helper, \
                patch.object(cleaners, 'is_admin', return_value=False), \
                patch('windows.elevates_as_self', return_value=True), \
                patch.object(cleaners, 'clean', side_effect=AssertionError('cleaned without the window')):
            result = self.call('propose_cleanup', caches=['user_temp' if 'user_temp' in cleaners.BY_KEY else 'uv'])
            self.assertEqual(result['status'], 'declined')
            self.assertFalse(helper.call_args.args[1])
            self.call('propose_cleanup', caches=['windows_temp'])
            self.assertEqual(helper.call_args.args[:2], ('--mcp-clean', True))
            for keys in (['recyclebin'], ['hiberfil'], ['made-up'], []):
                with self.subTest(keys), self.assertRaises(mcp_server.ToolError):
                    self.call('propose_cleanup', caches=keys)
            self.assertEqual(helper.call_count, 2)

    def test_files_the_ai_picked_always_go_to_the_bin(self):
        picked = cleaners.CleanupPlan(mcp_helper.Picked('C:\\x', 'files', (), cleaners.COST), whole=True)
        cache = cleaners.CleanupPlan(cleaners.BY_KEY['windows_temp'])
        with patch.object(cleaners, 'clean', return_value=(5, 1, [])) as clean, \
                patch('devpages.save_cache') as saved, patch('devpages.CleanupReport'):
            result = mcp_helper.execute([picked, cache], False, threading.Event(), Mock())
        saved.assert_called_once_with('quick', {})  # the app must not keep offering what is gone
        self.assertEqual([call.kwargs['to_bin'] for call in clean.call_args_list], [False, True])
        self.assertEqual((result['recycled_bytes'], result['deleted_bytes']), (5, 5))

    def test_a_folder_covers_the_files_inside_it(self):
        self.assertEqual(mcp_helper.outermost(['C:\\a\\b', 'C:\\a', 'C:\\ab']), ['C:\\a', 'C:\\ab'])


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        # Neither the user's own access level nor their record of AI calls belongs in a test.
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        for owner, name, value in ((mcp_helper, 'FOLDER', Path(temporary.name)),
                                   (i18n, 'SETTINGS_FILE', Path(temporary.name) / 'settings.json')):
            patcher = patch.object(owner, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def talk(self, *lines):
        out = io.StringIO()
        with patch.object(mcp_server, 'CANCEL', threading.Event()):
            mcp_server.Server(io.StringIO('\n'.join(lines) + '\n'), out).run()
        return {message.get('id'): message for message in map(json.loads, out.getvalue().splitlines())}

    def test_handshake_tools_and_errors(self):
        def request(number, method, **params):
            return json.dumps({'jsonrpc': '2.0', 'id': number, 'method': method, 'params': params})
        answers = self.talk(
            request(1, 'initialize', protocolVersion='2024-11-05'), request(2, 'initialize', protocolVersion='1999-01-01'),
            json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'}), request(3, 'tools/list'),
            request(4, 'tools/call', name='nope'), request(5, 'other'), request(6, 'ping'),
            request(7, 'prompts/get', name='free-up-space', arguments={'goal': '50 GB'}), '{broken')
        self.assertEqual(answers[1]['result']['protocolVersion'], '2024-11-05')
        self.assertEqual(answers[2]['result']['protocolVersion'], mcp_server.PROTOCOLS[0])
        tools = {tool['name']: tool for tool in answers[3]['result']['tools']}
        self.assertEqual([name for name, tool in tools.items() if not tool['annotations']['readOnlyHint']],
                         ['propose_cleanup', 'propose_restore', 'remember'])
        self.assertTrue(answers[4]['result']['isError'])
        self.assertEqual(answers[5]['error']['code'], -32601)
        self.assertEqual(answers[6]['result'], {})
        self.assertIn('50 GB', answers[7]['result']['messages'][0]['content']['text'])
        self.assertEqual(answers[None]['error']['code'], -32700)
        self.assertEqual(len(answers), 8)

    def test_every_request_is_answered(self):
        call = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'x'}})
        with patch.object(mcp_server, 'call_tool', return_value={'path': 'D:\\bad\ud800name'}):
            answer = self.talk(call)[1]
        self.assertEqual(json.loads(answer['result']['content'][0]['text']), {'path': 'D:\\bad\ud800name'})
        with patch.object(mcp_server.Server, 'answer', side_effect=RuntimeError('broken')):
            self.assertEqual(self.talk(call)[1]['error']['code'], -32603)

    def test_the_skill_names_only_real_tools(self):
        import re
        text = (Path(__file__).parents[1] / 'skills' / 'tarodisk' / 'SKILL.md').read_text(encoding='utf-8')
        for name in mcp_server.TOOLS:
            self.assertIn(name, text)
        for name in re.findall(r'& \$taro (\w+)', text):
            self.assertIn(name, {*mcp_server.TOOLS, 'tools', 'forget'})


if __name__ == '__main__':
    unittest.main()

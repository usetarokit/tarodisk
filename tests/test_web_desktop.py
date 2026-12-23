"""Contract tests for the local desktop bridge. No real files or shell actions."""
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app
import devpages
import i18n
import web_desktop
import web_explorer


class DesktopBridgeTests(unittest.TestCase):
    def setUp(self):
        self.app = Mock(active_page='dashboard', closing=False, drive_list=[('D:\\', True)])
        self.app.root.grab_current.return_value = None
        self.app.busy_anywhere.return_value = False
        self.control = web_desktop.Controller(self.app, app)
        self.control.snapshot = Mock(return_value={'mode': 'dashboard'})
        devpages.web_dialogs = self.control.dialogs  # as _controller() does
        self.addCleanup(setattr, devpages, 'web_dialogs', None)

    def test_disk_scan_newer_than_comfy_audit_needs_a_rescan(self):
        scans = Mock(model_summary=(10, 2, 0, 0, []), scan_date=2_000_000_000, model_audit_time=1)
        self.assertTrue(app.App.model_audit_stale(scans))
        scans.model_audit_time = 3
        self.assertFalse(app.App.model_audit_stale(scans))
        scans.model_audit_time = None
        self.assertTrue(app.App.model_audit_stale(scans))
        scans.model_summary = None
        self.assertFalse(app.App.model_audit_stale(scans))

    def test_cleanup_questions_open_in_the_web_window_not_behind_it(self):
        # A Tk window opened from the invisible root hid behind the app and froze it.
        accepted = Mock()
        with patch.object(devpages, 'confirm', side_effect=AssertionError('Tk dialog opened')):
            devpages.ask(None, None, 'Title', 'Delete 2', ['a', 'b'], 'Careful', 'Delete', accepted)
        dialog = self.control.dialogs.current()
        self.assertEqual((dialog['kind'], dialog['lines'], dialog['action']), ('confirm', ['a', 'b'], 'Delete'))
        accepted.assert_not_called()
        self.control.request('dialog.answer', {'id': dialog['id'] + 1, 'ok': True})  # a stale answer
        self.control.request('dialog.answer', {'id': dialog['id'], 'ok': 'yes'})  # not a bool
        accepted.assert_not_called()
        self.control.request('dialog.answer', {'id': dialog['id'], 'ok': True})
        accepted.assert_called_once_with()
        self.assertIsNone(self.control.dialogs.current())

        declined = Mock()
        devpages.ask(None, None, 'Title', 'Delete', [], '', 'Delete', declined)
        self.control.request('dialog.answer', {'id': self.control.dialogs.current()['id'], 'ok': False})
        declined.assert_not_called()

    def test_cleanup_report_and_notices_queue_in_order(self):
        cleanup = Mock()
        cleanup.space_summary.return_value = 'C:\\ +3 GB'
        with patch.object(devpages.tk, 'Toplevel', side_effect=AssertionError('Tk dialog opened')):
            devpages.show_cleanup_report(None, None, 'Freed 3 GB', cleanup, ['1 GB  a'], ['b failed'])
        report = self.control.dialogs.current()
        self.assertEqual(report['kind'], 'report')
        self.assertEqual(report['summary'], 'C:\\ +3 GB')
        self.assertEqual(report['lines'], ['1 GB  a', '', i18n.t('quick.report_examples'), 'b failed'])
        self.assertTrue(report['notDone'])
        devpages.inform(None, 'Busy', 'Wait', error=True)  # the newest dialog is on top
        notice = self.control.dialogs.current()
        self.assertEqual(notice['kind'], 'error')
        self.control.request('dialog.answer', {'id': notice['id'], 'ok': False})
        self.assertEqual(self.control.dialogs.current()['id'], report['id'])

    def test_yes_no_questions_and_notices_use_the_web_window(self):
        accepted = Mock()
        with patch.object(devpages.messagebox, 'askyesno', side_effect=AssertionError('Tk dialog opened')), \
                patch.object(devpages.messagebox, 'showinfo', side_effect=AssertionError('Tk dialog opened')):
            devpages.ask_yes(None, 'Clear', 'Delete 3 entries?', 'Clear log', accepted)
            question = self.control.dialogs.current()
            devpages.inform(None, 'Busy', 'Wait')
        self.assertEqual((question['kind'], question['body'], question['action']),
                         ('confirm', 'Delete 3 entries?', 'Clear log'))
        notice = self.control.dialogs.current()
        self.assertEqual(notice['body'], 'Wait')
        self.control.request('dialog.answer', {'id': notice['id'], 'ok': False})
        self.control.request('dialog.answer', {'id': question['id'], 'ok': True})
        accepted.assert_called_once_with()
        self.assertIsNone(self.control.dialogs.current())

    def test_without_the_web_window_the_tk_dialogs_still_ask(self):
        devpages.web_dialogs = None
        accepted = Mock()
        with patch.object(devpages.messagebox, 'askyesno', return_value=False):
            devpages.ask_yes(None, 'T', 'M', 'Go', accepted)
        accepted.assert_not_called()
        with patch.object(devpages, 'confirm', return_value=True):
            devpages.ask(None, None, 'T', 'H', [], '', 'Go', accepted)
        accepted.assert_called_once_with()

    def test_a_running_cleanup_is_shown_on_every_page(self):
        page = Mock(busy=True, cleanup_running=True)
        page.status.get.return_value = 'Deleting 1/2'
        page.timer.get.return_value = '0:03'
        self.app.pages = {'projects': page}
        self.app.cleanup_active = False
        self.assertIsNone(self.control.cleaning())
        self.app.cleanup_active = True
        self.assertEqual(self.control.cleaning(), 'Deleting 1/2 · 0:03')
        page.busy = False
        self.app.status.get.return_value = 'Moving 3/9'
        self.assertEqual(self.control.cleaning(), 'Moving 3/9')

    def test_tick_list_answers_only_valid_rows(self):
        picked = Mock()
        opened = Mock()
        items = [dict(text=f'C:\\old{n}', detail='', size=n, checked=n == 0) for n in range(3)]
        self.control.dialogs.choose('T', 'H', 'note', items, 'apps.leftovers_recycle', 'Keep', picked,
                                    extras={'open': opened})
        dialog = self.control.dialogs.current()
        self.control.request('dialog.extra', {'id': dialog['id'], 'key': 'open', 'value': 2})
        opened.assert_called_once()
        self.assertEqual(opened.call_args.args[1], 2)
        for bad in ([3], [0, 0], ['1'], None, [True]):
            self.control.request('dialog.answer', {'id': dialog['id'], 'ok': True, 'value': bad})
        picked.assert_not_called()
        self.assertIsNotNone(self.control.dialogs.current())
        self.control.request('dialog.answer', {'id': dialog['id'], 'ok': True, 'value': [2, 0]})
        picked.assert_called_once_with([0, 2])
        self.assertIsNone(self.control.dialogs.current())

    def test_third_answer_and_cancel_callbacks(self):
        chosen = []
        self.control.dialogs.question('T', 'M', 'Wait', lambda: chosen.append('wait'),
                                      on_no=lambda: chosen.append('cancel'), alt=('Stop', lambda: chosen.append('stop')))
        self.assertEqual(self.control.dialogs.current()['alt'], 'Stop')
        self.control.request('dialog.answer', {'id': self.control.dialogs.current()['id'], 'ok': True, 'value': 'alt'})
        self.control.dialogs.question('T', 'M', 'Wait', lambda: chosen.append('wait'), on_no=lambda: chosen.append('cancel'))
        self.control.request('dialog.answer', {'id': self.control.dialogs.current()['id'], 'ok': False})
        self.assertEqual(chosen, ['stop', 'cancel'])

    def test_folder_lists_change_in_place_and_stay_open_until_valid(self):
        groups = [dict(key='models', title='', subtitle='', paths=['C:\\m'])]
        started = []

        def remove(dialog, value):
            del dialog['groups'][0]['paths'][value]

        def run(dialog):
            if not dialog['groups'][0]['paths']:
                return False
            started.append(list(dialog['groups'][0]['paths']))

        self.control.dialogs.folders('T', groups, [], 'Go', run, {'remove': remove})
        before = self.control.dialogs.current()
        self.control.request('dialog.extra', {'id': before['id'], 'key': 'remove', 'value': 0})
        after = self.control.dialogs.current()
        self.assertEqual((before['groups'][0]['paths'], after['groups'][0]['paths']), (['C:\\m'], []))
        self.control.request('dialog.answer', {'id': after['id'], 'ok': True})
        self.assertEqual(started, [])
        self.assertIsNotNone(self.control.dialogs.current())
        self.control.request('dialog.extra', {'id': after['id'], 'key': 'nope'})
        self.control.request('dialog.answer', {'id': after['id'], 'ok': False})
        self.assertIsNone(self.control.dialogs.current())

    def test_long_dialog_lists_are_cut(self):
        devpages.ask(None, None, 'T', 'H', [str(n) for n in range(1000)], '', 'Go', Mock())
        lines = self.control.dialogs.current()['lines']
        self.assertEqual(len(lines), web_desktop.WebDialogs.LINES + 1)
        self.assertEqual(lines[-1], i18n.t('web.dialog_more_lines', count=1000 - web_desktop.WebDialogs.LINES))
        json.dumps(self.control.dialogs.current(), allow_nan=False)

    def test_catalog_and_deduplication(self):
        response = self.control.request('bootstrap', {})
        self.assertEqual(response['catalog']['nav.dashboard'], i18n.t('nav.dashboard'))
        json.dumps(response, allow_nan=False)
        self.assertEqual(self.control.request('snapshot', {}), {})
        self.control.snapshot.return_value = {'mode': 'overview'}
        self.assertEqual(self.control.request('snapshot', {})['state']['mode'], 'overview')
        self.assertIn('catalog', self.control.request('bootstrap', {}))

    def test_cancelled_close_does_not_lock_bridge_when_cleanup_finishes(self):
        class FakePipe:
            def __init__(self, control):
                self.control = control
                self.last = None

            def send_bytes(self, data):
                import json
                name, args = json.loads(data)
                self.last = json.dumps(self.control.request(name, args)).encode()

            def recv_bytes(self):
                return self.last

        self.app.busy_anywhere.return_value = False
        bridge = web_desktop.Bridge(FakePipe(self.control))
        self.assertEqual(bridge.request('close', {}), {'closing': False})
        self.assertFalse(bridge._closing)
        self.assertEqual(bridge.request('snapshot', {})['state']['mode'], 'dashboard')

        self.app.close.side_effect = lambda: setattr(self.app, 'closing', True)
        self.assertEqual(bridge.request('close', {}), {'closing': True})
        self.assertTrue(bridge._closing)

    def test_native_grab_blocks_navigation_and_close(self):
        dialog = self.app.root.grab_current.return_value = Mock()
        for action in ('close', 'navigate', 'drive'):
            self.control.request(action, {'mode': 'settings', 'root': 'D:\\'})
        self.app.close.assert_not_called()
        self.app.show.assert_not_called()
        self.app.start_scan.assert_not_called()
        dialog.winfo_toplevel.return_value.lift.assert_called()

    def test_scope_only_and_scan_are_distinct(self):
        self.control.request('scope', {'root': 'D:\\'})
        self.app.scope.set.assert_called_once_with('D:\\')
        self.app.show.assert_called_once_with('overview')
        self.app.start_scan.assert_not_called()
        self.control.request('drive', {'root': 'D:\\'})
        self.app.start_scan.assert_called_once_with()
        for root in ['unknown', 'C:\\']:
            with self.assertRaises(ValueError):
                self.control.request('drive', {'root': root})
        self.app.start_scan.assert_called_once_with()

    def test_scan_all_selects_all_fixed_drives_and_starts_scan(self):
        self.control.request('scan_all', {})
        self.app.scope.set.assert_called_once_with(app.scope_all())
        self.app.show.assert_called_once_with('overview')
        self.app.start_scan.assert_called_once_with()

    def test_expired_selection_rejects_entire_batch(self):
        self.app.rows = {'current': {}}
        self.assertEqual(web_explorer.select(self.app, {'ids': ['current', 'expired']}), [])
        self.app.table.selection_set.assert_not_called()

    def test_first_run_measures_only_once_and_does_not_scan(self):
        with tempfile.TemporaryDirectory() as folder:
            self.app.index_directory = Path(folder)
            self.app.scan_date = None
            self.control.first_run = True
            for _ in range(2):
                self.control.request('bootstrap', {})
            self.app.page_for.assert_called_once_with('quick')
            self.app.start_scan.assert_not_called()
            self.control.request('stop_measure', {})
            self.app.page_for.return_value.cancel.set.assert_called_once()
            (Path(folder) / 'quick.json').write_text('{}')
            self.control.first_run = True
            self.control.request('bootstrap', {})
            self.app.page_for.assert_called_once()

    def test_drive_scan_allowed_during_first_estimate_only(self):
        self.app.busy_anywhere.return_value = True
        self.app.job = None
        self.app.cleanup_active = False
        self.app.pages = {'quick': Mock(busy=True)}
        self.control.measuring = self.app.pages['quick']
        self.assertTrue(self.control.can_scan())
        self.app.cleanup_active = True
        self.assertFalse(self.control.can_scan())
        self.app.cleanup_active = False
        self.app.job = 'scan'
        self.assertFalse(self.control.can_scan())

    @patch('app.cleaners.relaunch_as_admin')
    @patch('app.cleaners.is_admin', return_value=False)
    @patch('app.i18n.read_settings', return_value={})
    def test_elevation_is_opt_in_and_does_not_loop(self, settings, admin, launch):
        args = ['--page', 'overview', '--scope', 'D:\\']
        self.assertFalse(app.request_startup_admin(args))
        launch.assert_not_called()
        settings.return_value = {'always_admin': True}
        launch.return_value = False
        self.assertFalse(app.request_startup_admin(args))
        self.assertEqual(launch.call_args.args[1], [*args, '--admin-requested'])
        self.assertFalse(app.request_startup_admin([*args, '--admin-requested']))
        admin.return_value = True
        self.assertFalse(app.request_startup_admin(args))
        launch.assert_called_once()

    @patch('disk_health.collect')
    def test_health_query_is_nonblocking_cached_and_single_flight(self, collect):
        gate = threading.Event()
        def sample():
            gate.wait(3)
            return [{'number': 0, 'used': 0}]
        collect.side_effect = sample
        reader = web_desktop.HealthReader()
        self.assertTrue(reader.snapshot()['busy'])
        first = reader.worker
        self.assertTrue(reader.snapshot(refresh=True)['busy'])
        self.assertIs(first, reader.worker)
        gate.set()
        first.join(3)
        self.assertEqual(reader.snapshot()['disks'][0]['used'], 0)
        collect.assert_called_once()
        reader.snapshot(refresh=True)
        reader.worker.join(3)
        self.assertEqual(collect.call_count, 2)

    def test_boot_html_injection_and_escaping(self):
        payload = {'version': '0.3.4', 'strings': {'note': '</script><script>alert(1)</script> & ok'}}
        html = '<!doctype html><html><head><title>T</title></head><body></body></html>'
        injected = web_desktop.inject_boot_html(html, payload)
        self.assertIn('id="tarodisk-boot"', injected)
        self.assertNotIn('</script><script>', injected)
        match = re.search(r'<script id="tarodisk-boot" type="application/json">(.*?)</script></head>', injected)
        self.assertIsNotNone(match)
        self.assertEqual(json.loads(match.group(1)), payload)
        fallback = web_desktop.inject_boot_html('<div id="app"></div>', payload)
        self.assertTrue(fallback.startswith('<script id="tarodisk-boot"'))

    def test_theme_resolution_and_initial_background(self):
        with patch.object(web_desktop, '_windows_prefers_dark', return_value=True):
            self.assertEqual(web_desktop.resolve_theme('system'), 'dark')
            self.assertEqual(web_desktop.initial_background_color('system'), '#101922')
        with patch.object(web_desktop, '_windows_prefers_dark', return_value=False):
            self.assertEqual(web_desktop.resolve_theme('system'), 'light')
            self.assertEqual(web_desktop.initial_background_color('system'), '#F3F6FA')
        self.assertEqual(web_desktop.resolve_theme('dark'), 'dark')
        self.assertEqual(web_desktop.initial_background_color('dark'), '#101922')
        self.assertEqual(web_desktop.resolve_theme('light'), 'light')
        self.assertEqual(web_desktop.initial_background_color('light'), '#F3F6FA')

    def test_boot_payload_contains_splash_strings_and_validates_appearance(self):
        with patch.object(web_desktop.i18n, 'read_settings', return_value={'appearance': 'bogus'}), \
                patch.object(web_desktop, '_windows_prefers_dark', return_value=True):
            payload = web_desktop.boot_payload(version='0.3.4', fast_splash=True)
        self.assertEqual(payload['appearance'], 'system')
        self.assertEqual(payload['resolvedTheme'], 'dark')
        self.assertEqual(payload['version'], '0.3.4')
        self.assertTrue(payload['fastSplash'])
        self.assertEqual(
            set(payload['strings']),
            {
                'app.brand_name', 'app.tagline', 'app.splash_starting', 'app.startup_failed',
                'web.retry', 'win.minimize', 'win.maximize', 'win.restore', 'btn.close',
            },
        )
        self.assertTrue(all(payload['strings'].values()))

    def test_close_button_hides_to_tray_unless_the_setting_is_off(self):
        window = Mock()
        on_close = Mock(return_value=True)
        bridge = web_desktop.Bridge(Mock())
        bridge._bind_window(window, on_close)
        tray = web_desktop.TrayMinimizer(window, bridge, 'icon.ico')
        tray._on_ui_thread = Mock()  # no WinForms in tests
        bridge._hide_on_close = tray.on_close_button
        with patch.object(web_desktop.i18n, 'read_settings', return_value={'to_tray': False}):
            self.assertTrue(bridge.window_close())
        on_close.assert_called_once()
        window.destroy.assert_called_once()
        on_close.reset_mock(); window.destroy.reset_mock()
        with patch.object(web_desktop.i18n, 'read_settings', return_value={}):  # on by default
            self.assertFalse(bridge.window_close())
            tray._on_ui_thread.assert_called_once()
            on_close.assert_not_called()
            window.destroy.assert_not_called()
            # The tray icon's Exit always quits, whatever the setting says.
            self.assertTrue(bridge._quit())
        on_close.assert_called_once()
        window.destroy.assert_called_once()

    def test_window_drag_validates_hit_test_names(self):
        bridge = web_desktop.Bridge(Mock())
        with self.assertRaises(ValueError):
            bridge.window_drag('bogus')
        self.assertFalse(bridge.window_drag('caption'))

    def test_management_snapshot_computes_row_usage_ratios(self):
        import web_management
        from types import SimpleNamespace

        class FakeTree:
            def __init__(self, rows):
                self._rows = rows
            def get_children(self):
                return list(self._rows.keys())
            def focus(self):
                return ''
            def item(self, iid):
                return self._rows[iid]

        rows = {
            'g1': {'text': 'Big Game', 'values': ['Steam', 'D:\\', '100 GB', '2026-12-01', 'D:\\Big'], 'tags': []},
            'g2': {'text': 'Half Game', 'values': ['Steam', 'D:\\', '50 GB', '2026-12-01', 'D:\\Half'], 'tags': []},
            'g3': {'text': 'Empty Game', 'values': ['Steam', 'D:\\', '0 B', '2026-12-01', 'D:\\Empty'], 'tags': []},
        }
        page = SimpleNamespace(
            busy=False,
            events=SimpleNamespace(empty=lambda: True),
            COLUMNS=[('name', 'Name'), ('platform', 'Platform'), ('drive', 'Drive'),
                     ('size', 'Size'), ('mtime', 'Modified'), ('path', 'Path')],
            tree=FakeTree(rows),
            found={
                'g1': SimpleNamespace(size=1000),
                'g2': SimpleNamespace(size=500),
                'g3': SimpleNamespace(size=0),
            },
            summary=SimpleNamespace(cget=lambda _: 'summary'),
            status=SimpleNamespace(get=lambda: ''),
            timer=SimpleNamespace(get=lambda: ''),
            platform_filter=SimpleNamespace(get=lambda: 'All'),
            _platform_options=[('all', 'All')],
            drive_filter=SimpleNamespace(get=lambda: 'All'),
            _drive_options=[('all', 'All')],
            chart_mode=SimpleNamespace(get=lambda: 'Treemap'),
            _chart_modes=[('treemap', 'Treemap')],
            lookup_button=SimpleNamespace(instate=lambda _: False, cget=lambda _: 'Lookup'),
        )
        fake_app = SimpleNamespace(active_page='games', pages={'games': page})
        snap = web_management.snapshot(fake_app)
        ratios = {r['id']: r['ratio'] for r in snap['rows']}
        self.assertAlmostEqual(ratios['g1'], 0.92, places=3)
        self.assertAlmostEqual(ratios['g2'], 0.46, places=3)
        self.assertEqual(ratios['g3'], 0)

    def test_quick_clean_hides_empty_rows_sorts_by_size_and_applies_presets(self):
        import cleaners
        import devpages
        import web_management
        from types import SimpleNamespace

        catalog = [
            SimpleNamespace(key='small', group='a', safety=cleaners.SAFE, admin=False, command_only=False, name='Small'),
            SimpleNamespace(key='big', group='a', safety=cleaners.SAFE, admin=False, command_only=False, name='Big'),
            SimpleNamespace(key='rebuild', group='b', safety=cleaners.COST, admin=False, command_only=False, name='Rebuild'),
            SimpleNamespace(key='empty', group='b', safety=cleaners.SAFE, admin=False, command_only=False, name='Empty'),
            SimpleNamespace(key='note', group='b', safety=cleaners.INFO, admin=False, command_only=False, name='Note'),
        ]
        gb = 1 << 30
        measures = {
            'small': cleaners.Measure(size=10, eligible=10, roots=['x']),
            'big': cleaners.Measure(size=2 * gb, eligible=2 * gb, roots=['x']),
            'rebuild': cleaners.Measure(size=gb, eligible=gb, roots=['x']),
            'empty': cleaners.Measure(size=0, eligible=0),
            'note': cleaners.Measure(size=0, eligible=0),
        }
        children = {'A': ['i-small', 'i-big'], 'B': ['i-rebuild', 'i-empty', 'i-note']}

        class FakeTree:
            def get_children(self, item=''):
                return children.get(item, [])

            def focus(self):
                return ''

        page = devpages.QuickClean.__new__(devpages.QuickClean)
        page.__dict__.update(
            admin=False, worker=None, measures=measures, checked={'small'}, touched=set(),
            items={f'i-{target.key}': target for target in catalog}, groups={'a': 'A', 'b': 'B'},
            tree=FakeTree(), events=SimpleNamespace(empty=lambda: True))
        page.set_checked = lambda key, state: (page.checked.add if state else page.checked.discard)(key)
        page.update_summary = lambda: None

        with patch.object(cleaners, 'CATALOG', catalog):
            self.assertTrue(page.has_nothing(catalog[3]))
            self.assertTrue(page.has_nothing(catalog[4]))
            self.assertFalse(page.has_nothing(catalog[2]))
            # Group A holds the largest total, so it comes first; rows go largest first; empty rows are hidden.
            self.assertEqual(web_management._ids(page, 'quick'), ['A', 'i-big', 'i-small', 'B', 'i-rebuild'])
            self.assertEqual(web_management._quick_hidden(page), 2)
            page._web_show_empty = True
            self.assertIn('i-empty', web_management._ids(page, 'quick'))
            page._web_show_empty = False
            page._web_collapsed = {'A'}
            self.assertEqual(web_management._ids(page, 'quick'), ['A', 'B', 'i-rebuild'])

            self.assertEqual(page.preset_keys('safe'), {'small', 'big'})
            self.assertEqual(page.preset_keys('more'), {'small', 'big', 'rebuild'})
            self.assertEqual(page.preset_keys('large'), {'big', 'rebuild'})
            self.assertEqual(page.preset_keys('none'), set())
            self.assertIsNone(page.preset_keys('bogus'))
            page.select_preset('large')
            self.assertEqual(page.checked, {'big', 'rebuild'})
            presets = {item['id']: item for item in web_management._quick_presets(page)}
            self.assertTrue(presets['large']['active'])
            self.assertFalse(presets['safe']['active'])
            page.select_preset('none')
            self.assertEqual(page.checked, set())

    def test_management_preview_collects_eligible_files_and_validates_reveal_ids(self):
        import os
        import time
        import web_management
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_big = root / 'old-big.bin'
            old_small = root / 'old-small.bin'
            fresh = root / 'fresh.bin'
            old_big.write_bytes(b'a' * 2048)
            old_small.write_bytes(b'b' * 512)
            fresh.write_bytes(b'c' * 4096)
            ten_days_ago = time.time() - 10 * 86400
            os.utime(old_big, (ten_days_ago, ten_days_ago))
            os.utime(old_small, (ten_days_ago, ten_days_ago))

            preview = web_management._collect_preview([str(root)], min_age_days=7, limit=1)
            self.assertEqual(preview['totalFiles'], 2)
            self.assertTrue(preview['truncated'])
            self.assertEqual([Path(item['path']).name for item in preview['items']], ['old-big.bin'])

            class FakeTree:
                def get_children(self, _item=''):
                    return ['t1']
                def focus(self):
                    return 't1'

            target = SimpleNamespace(key='app_updaters', min_age_days=7, safety='safe')
            measured = SimpleNamespace(roots=[str(root)], eligible=2560, size=6656)
            page = SimpleNamespace(
                busy=False,
                events=SimpleNamespace(empty=lambda: True),
                tree=FakeTree(),
                groups={'g1': 'grp'},
                items={'t1': target},
                measures={'app_updaters': measured},
                has_nothing=lambda _target: False,
                found={'t1': SimpleNamespace(path=str(root))},
            )
            fake_app = SimpleNamespace(active_page='quick', closing=False, pages={'quick': page, 'projects': page})
            res_quick = web_management.action(fake_app, 'preview', {'mode': 'quick'})
            self.assertEqual(res_quick['totalFiles'], 2)
            self.assertEqual(len(res_quick['items']), 2)
            self.assertEqual(Path(res_quick['items'][0]['path']).name, 'old-big.bin')

            fake_app.active_page = 'projects'
            res_proj = web_management.action(fake_app, 'preview', {'mode': 'projects'})
            self.assertEqual(res_proj['totalFiles'], 3)
            with patch.object(web_management.windows, 'reveal') as reveal:
                web_management.action(fake_app, 'revealPreview', {'mode': 'projects', 'value': 'bogus'})
                reveal.assert_not_called()
                web_management.action(fake_app, 'revealPreview', {'mode': 'projects', 'value': '0'})
                reveal.assert_called_once_with(str(fresh), directory=False)

            # A repeat preview within the TTL is served from the cache, but a cleanup action drops it.
            old_small.unlink()
            self.assertEqual(web_management.action(fake_app, 'preview', {'mode': 'projects'})['totalFiles'], 3)
            page.delete = lambda: None
            web_management.action(fake_app, 'apply', {'mode': 'projects'})
            self.assertEqual(web_management.action(fake_app, 'preview', {'mode': 'projects'})['totalFiles'], 2)

    def test_bridge_grants_foreground_for_actions_not_polling(self):
        class FakePipe:
            def __init__(self):
                self.calls = []
            def send_bytes(self, data):
                self.calls.append(json.loads(data))
            def recv_bytes(self):
                return b'{}'

        bridge = web_desktop.Bridge(FakePipe())
        with patch.object(web_desktop.windows, 'allow_foreground') as allow:
            bridge.request('snapshot', {})
            allow.assert_not_called()
            bridge.request('management.reveal', {'mode': 'quick'})
            allow.assert_called_once_with()

    def test_vue_translation_keys(self):
        catalog = i18n._load_json('zh-tw')
        src = Path(__file__).resolve().parents[1] / 'frontend' / 'src'
        for path in (*src.glob('*.vue'), *src.glob('*.ts')):
            for key in re.findall(r"\bt\('([\w.]+)'\s*[,)]", path.read_text(encoding='utf-8')):
                self.assertIn(key, catalog, path.name)

    def test_action_setting_closing_skips_snapshot_and_marks_bridge_closing(self):
        self.app.relaunch_as_admin.side_effect = lambda: setattr(self.app, 'closing', True)
        self.control.snapshot.reset_mock()

        class FakePipe:
            def __init__(self, control):
                self.control = control
                self.last = None

            def send_bytes(self, data):
                name, args = json.loads(data)
                self.last = json.dumps(self.control.request(name, args)).encode()

            def recv_bytes(self):
                return self.last

        bridge = web_desktop.Bridge(FakePipe(self.control))
        reply = bridge.request('admin', {})
        self.assertEqual(reply, {'closing': True})
        self.control.snapshot.assert_not_called()
        self.assertTrue(bridge._closing)

    def test_bridge_request_timeout_returns_busy_without_deadlock(self):
        pipe = Mock()
        bridge = web_desktop.Bridge(pipe)
        bridge._lock.acquire()
        try:
            reply = bridge.request('close', {}, timeout=0.05)
        finally:
            bridge._lock.release()
        self.assertEqual(reply, {'busy': True})
        pipe.send_bytes.assert_not_called()

    def test_bootstrap_merges_fallback_catalog_with_active_locale(self):
        with patch.object(web_desktop.i18n, 'active_locale', return_value='en'), \
                patch.object(web_desktop.i18n, '_fallback_catalog', {'fallback.only': 'FB', 'shared': 'TW'}), \
                patch.object(web_desktop.i18n, '_load_json', return_value={'shared': 'EN'}):
            reply = self.control.request('bootstrap', {})
        self.assertEqual(reply['catalog']['fallback.only'], 'FB')
        self.assertEqual(reply['catalog']['shared'], 'EN')

    def test_i18n_init_does_not_alias_fallback_and_update_settings_leaves_no_tmp(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / 'settings.json'
            with patch.object(i18n, 'SETTINGS_FILE', settings_path):
                i18n.init(i18n.DEFAULT_LOCALE)
                self.assertIsNot(i18n._catalog, i18n._fallback_catalog)
                i18n.update_settings(appearance='dark', language='en')
                self.assertEqual(json.loads(settings_path.read_text(encoding='utf-8'))['appearance'], 'dark')
                self.assertEqual([p.name for p in Path(tmp).iterdir()], ['settings.json'])


class MaximizedBoundsTests(unittest.TestCase):
    def test_bounds_are_relative_to_the_monitor_the_window_is_on(self):
        import web_desktop
        # Primary monitor with the taskbar at the bottom.
        self.assertEqual(web_desktop.maximized_rect((0, 0, 2048, 1104), (0, 0, 2048, 1152)), (0, 0, 2048, 1104))
        # A second monitor to the right: before the fix the window went to x=3840, off every screen.
        self.assertEqual(web_desktop.maximized_rect((1920, 0, 2560, 1400), (1920, 0, 2560, 1440)), (0, 0, 2560, 1400))
        # Monitors to the left of or above the primary have negative coordinates.
        self.assertEqual(web_desktop.maximized_rect((-1920, 0, 1920, 1040), (-1920, 0, 1920, 1080)), (0, 0, 1920, 1040))
        self.assertEqual(web_desktop.maximized_rect((0, -1080, 1920, 1080), (0, -1080, 1920, 1080)), (0, 0, 1920, 1080))
        # Taskbar at the top or left of the second monitor.
        self.assertEqual(web_desktop.maximized_rect((1968, 0, 2512, 1440), (1920, 0, 2560, 1440)), (48, 0, 2512, 1440))

"""Cleaning into the Recycle Bin: only the confirmed snapshot goes, and never what the bin cannot keep."""
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cleaners
import recyclebin


@unittest.skipUnless(os.name == 'nt', 'Windows Recycle Bin')
class RecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'cache'
        self.root.mkdir()
        self.cancel = threading.Event()
        self.target = cleaners.Target('test', 'windows', (str(self.root),), cleaners.SAFE)
        self.sent, self.stuck, self.free = [], set(), 1 << 40
        for name, fake in (('send', self.fake_send), ('room', lambda drive: self.free)):
            patcher = patch.object(recyclebin, name, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_send(self, paths, hwnd=None):
        for path in paths:
            self.sent.append(os.path.relpath(path, self.root))
            held = any(cleaners.within(stuck, path) for stuck in self.stuck)
            if not held:
                shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)

    def make(self, *names):
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x' * 10)

    def clean(self, plan):
        return cleaners.clean(plan, self.cancel, Mock(), to_bin=True)

    def test_an_unchanged_folder_goes_as_one_item(self):
        self.make('a/1', 'a/deep/2', '3')
        self.assertEqual(self.clean(cleaners.prepare(self.target, self.cancel)), (30, 3, []))
        self.assertEqual(sorted(self.sent), ['3', 'a'])
        self.assertTrue(self.root.is_dir())

    def test_new_and_changed_files_stay(self):
        self.make('a/1', 'a/2')
        plan = cleaners.prepare(self.target, self.cancel)
        self.make('a/new')
        (self.root / 'a/2').write_bytes(b'changed')
        size, count, errors = self.clean(plan)
        self.assertEqual((size, count, len(errors)), (10, 1, 1))
        self.assertEqual(sorted(os.listdir(self.root / 'a')), ['2', 'new'])

    def test_a_file_in_use_keeps_only_itself(self):
        self.make('a/1', 'a/held', 'a/3')
        self.stuck = {str(self.root / 'a/held')}
        size, count, errors = self.clean(cleaners.prepare(self.target, self.cancel))
        self.assertEqual((size, count, len(errors)), (20, 2, 1))
        self.assertEqual(os.listdir(self.root / 'a'), ['held'])

    def test_nothing_is_sent_without_room(self):
        self.make('1')
        plan = cleaners.prepare(self.target, self.cancel)
        self.free = 9
        self.assertEqual(cleaners.bin_shortfall([plan]), {'test'})
        size, _, errors = self.clean(plan)
        self.assertEqual((size, len(errors), self.sent), (0, 1, []))
        cleaners.keep_to_bin_room([plan])
        self.assertEqual((plan.files, plan.roots), (0, []))

    def test_room_is_shared_between_plans(self):
        self.make('1')
        self.free = 15
        first, second = (cleaners.prepare(cleaners.Target(key, 'windows', (str(self.root),), cleaners.SAFE), self.cancel)
                         for key in ('first', 'second'))
        self.assertEqual(cleaners.bin_shortfall([first, second]), {'second'})

    def test_a_path_too_long_for_the_bin_is_never_sent(self):
        name = 'L' * 90
        folder = cleaners.extended(self.root / name / name / name)
        os.makedirs(folder)
        with open(os.path.join(folder, 'x'), 'wb') as stream:
            stream.write(b'x')
        self.make('short')
        size, count, errors = self.clean(cleaners.prepare(self.target, self.cancel))
        self.assertEqual((size, count, len(errors), self.sent), (10, 1, 1, ['short']))
        shutil.rmtree(cleaners.extended(self.root / name))

    def test_a_picked_folder_goes_whole(self):
        self.make('a/1')
        plan = cleaners.prepare(self.target, self.cancel, paths=[str(self.root / 'a')])
        self.assertEqual(self.clean(plan), (10, 1, []))
        self.assertFalse((self.root / 'a').exists())

    def test_the_setting_defaults_to_the_bin(self):
        for saved, expected in (({}, True), ({'cache_to_bin': True}, True), ({'cache_to_bin': False}, False)):
            with patch.object(cleaners, 'read_settings', return_value=saved):
                self.assertIs(cleaners.to_bin_setting(), expected)

    def test_a_bin_that_is_off_is_not_called_full(self):
        self.make('1')
        plan = cleaners.prepare(self.target, self.cancel)
        for usable, key in ((True, 'cleaners.err.bin_full'), (False, 'cleaners.err.bin_off')):
            with patch.object(recyclebin, 'usable', return_value=usable):
                self.assertEqual(cleaners.bin_problem(plan), cleaners.t(key))
        plan.direct = True  # the user chose permanent deletion for this one
        self.free = 0
        self.assertEqual(self.clean(plan), (10, 1, []))
        self.assertEqual(self.sent, [])

    def test_unknown_limits_leave_no_room(self):
        patch.stopall()
        for limit, taken in ((None, 0), (0, 0), (100, None)):
            with patch.object(recyclebin, 'capacity', return_value=limit), \
                    patch.object(recyclebin, 'used', return_value=taken):
                self.assertEqual(recyclebin.room('C:\\'), 0)


class QuickCleanWordingTests(unittest.TestCase):
    """What the confirmation says must match what happens to each item."""

    def confirm(self, plans, short=(), answers=()):
        import devpages
        page = devpages.QuickClean.__new__(devpages.QuickClean)
        page.app, page.frame, page.status = Mock(closing=False), Mock(), Mock()
        page.root, page.px, page.to_bin, page.worker = Mock(), None, True, None
        page.cleanup_blocked = lambda: False
        yes = iter(answers)
        with patch.object(devpages, 'ask') as ask, patch.object(devpages, 'inform'), patch.object(
                devpages, 'ask_yes', side_effect=lambda *a: a[4]() if next(yes) else a[5]()):
            page.confirm_cleanup(plans, '', [{}] * len(plans), short)
        return ask.call_args.args[5] if ask.called else None

    @staticmethod
    def plan(key, **values):
        return cleaners.CleanupPlan(cleaners.BY_KEY[key], size=10, files=1, **values)

    def test_emptying_the_bin_is_called_permanent(self):
        warning = self.confirm([self.plan('recyclebin', recycle_bin=(10, 1))])
        self.assertEqual(warning, cleaners.t('quick.warning_permanent', names=cleaners.BY_KEY['recyclebin'].name))

    def test_what_does_not_fit_is_deleted_only_on_a_yes(self):
        plan = self.plan('windows_temp')
        self.assertIsNone(self.confirm([plan], {'windows_temp'}, [False]))
        self.assertEqual((plan.files, plan.direct), (0, False))
        plan = self.plan('windows_temp')
        warning = self.confirm([plan], {'windows_temp'}, [True])
        self.assertTrue(plan.direct)
        self.assertIn(plan.target.name, warning)


if __name__ == '__main__':
    unittest.main()

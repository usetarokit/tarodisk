import aging
import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import cleaners

GB = 1024 ** 3
VIEW_ONLY = ('chrome_ai', 'claude_vm', 'capability_log')


@unittest.skipUnless(os.name == 'nt', 'Windows paths')
class MonitoredItemTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cancel = threading.Event()

    def measure(self, target):
        """Measure with both implementations, which must agree."""
        python = cleaners.measure(target, self.cancel)
        self.assertEqual(cleaners.measure_batch([target], self.cancel)[target.key], python)
        return python

    def test_view_only_items_are_never_cleaned(self):
        for key in VIEW_ONLY:
            target = cleaners.BY_KEY[key]
            self.assertIsNotNone(cleaners.can_clean(target, cleaners.Measure(size=GB, eligible=GB), True))
            with patch.object(cleaners, 'resolve', side_effect=AssertionError('looked for files to delete')):
                plan = cleaners.prepare(target, self.cancel)
            self.assertEqual((plan.roots, plan.files), ([], 0))

    def test_updater_cleanup_removes_only_old_known_files(self):
        def put(path, days):
            path = self.root / path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x' * 10)
            then = time.time() - days * cleaners.DAY
            aging.age(path, then)
            return path

        gone = [put('a-updater/installer.exe', 30), put('a-updater/pending/a.exe', 30), put('b-updater/package.7z', 30)]
        kept = [put('a-updater/settings.json', 30), put('c-updater/installer.exe', 1), put('d-updater/pending/d.exe', 1),
                put('my-app/installer.exe', 30)]
        with patch.dict(os.environ, {'LOCALAPPDATA': str(self.root)}):
            target = cleaners.BY_KEY['app_updaters']
            self.assertEqual(self.measure(target).eligible, 30)
            freed, count, errors = cleaners.clean(cleaners.prepare(target, self.cancel), self.cancel, lambda *_: None)
        self.assertEqual((freed, count, errors), (30, 3, []))
        self.assertFalse(any(path.exists() for path in gone))
        self.assertTrue(all(path.exists() for path in kept))

    def test_refused_log_is_unknown_not_zero(self):
        log = self.root / 'x.db-wal'
        target = replace(cleaners.BY_KEY['capability_log'], paths=(str(log),))
        self.assertFalse(self.measure(target).denied)
        real = os.lstat

        def refuse(path, *args, **kwargs):
            if str(path).endswith('.db-wal'):
                raise PermissionError(13, 'denied')
            return real(path, *args, **kwargs)

        with patch.object(cleaners.os, 'lstat', refuse):
            result = self.measure(target)
        self.assertTrue(result.denied)
        self.assertEqual(result.size, 0)

    def test_readable_log_is_measured(self):
        log = self.root / 'x.db-wal'
        log.write_bytes(b'x' * 100)
        result = self.measure(replace(cleaners.BY_KEY['capability_log'], paths=(str(log),)))
        self.assertEqual((result.size, result.denied), (100, False))


if __name__ == '__main__':
    unittest.main()

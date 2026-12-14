import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

import cleaners


class DefaultTickTests(unittest.TestCase):
    """Items ticked by default must never hold anything the user made or would miss."""

    def test_items_that_can_hold_user_work_are_not_ticked_by_default(self):
        # Outlook saves edits of an opened attachment only in Content.Outlook; Wef keeps add-in state.
        # Driver installers allow an offline reinstall; CapCut effects are downloaded again while editing.
        for key in ('outlook_attachments', 'office_addins', 'nvidia_installers', 'capcut'):
            self.assertNotEqual(cleaners.BY_KEY[key].safety, cleaners.SAFE, key)

    def test_cache_roots_skip_environments_and_program_data(self):
        poetry = ' '.join(cleaners.BY_KEY['poetry'].paths).lower()
        self.assertNotIn('virtualenvs', poetry)
        self.assertFalse(any(path.lower().endswith(r'\pypoetry\cache') for path in cleaners.BY_KEY['poetry'].paths))
        deno = cleaners.BY_KEY['deno'].paths
        self.assertFalse(any(path.lower().endswith(r'\deno') for path in deno))
        self.assertNotIn('location_data', ' '.join(deno).lower())

    def test_app_targets_list_only_cache_folders(self):
        caches = {'cache', 'code cache', 'gpucache', 'shadercache', 'grshadercache', 'graphitedawncache',
                  'dawngraphitecache', 'dawnwebgpucache'}
        for key in ('discord', 'slack', 'other_browsers', 'chrome', 'edge', 'brave'):
            target = cleaners.BY_KEY[key]
            self.assertTrue(target.processes, key)  # never ticked while the app runs
            for path in target.paths:
                self.assertIn(path.rsplit('\\', 1)[-1].lower(), caches, path)

    def test_temp_waits_a_week(self):
        self.assertGreaterEqual(cleaners.BY_KEY['user_temp'].min_age_days, 7)

    @unittest.skipUnless(os.name == 'nt', 'creation time is a Windows stat field')
    def test_file_just_unpacked_with_an_old_write_time_is_not_old(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'cache'
            root.mkdir()
            unpacked = root / 'from-archive.docx'
            unpacked.write_bytes(b'x' * 10)
            old = time.time() - 30 * 86400
            os.utime(unpacked, (old, old))  # an archive keeps the original write time
            target = cleaners.Target('test', 'windows', (str(root),), cleaners.SAFE, min_age_days=7)
            self.assertEqual(cleaners.measure(target, threading.Event()).eligible, 0)
            self.assertEqual(cleaners.prepare(target, threading.Event()).files, 0)


if __name__ == '__main__':
    unittest.main()

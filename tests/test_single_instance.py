"""Single-instance lock: real Windows mutex and event, each test with its own data folder name."""
import subprocess
import sys
import threading
import time
import unittest
import uuid
from pathlib import Path

import single_instance

ROOT = Path(__file__).resolve().parents[1]


def _folder():
    return Path('C:/test-data') / uuid.uuid4().hex


@unittest.skipUnless(sys.platform == 'win32', 'Windows only')
class SingleInstanceTests(unittest.TestCase):
    def test_second_launch_is_refused_and_brings_the_first_forward(self):
        folder = _folder()
        first = single_instance.claim(folder)
        self.assertIsNotNone(first)
        shown = threading.Event()
        first.listen(shown.set)
        self.assertIsNone(single_instance.claim(folder))
        self.assertTrue(single_instance.show_existing(folder))
        self.assertTrue(shown.wait(5))
        shown.clear()
        self.assertTrue(single_instance.show_existing(folder))  # it keeps listening
        self.assertTrue(shown.wait(5))

    def test_other_data_folders_do_not_collide(self):
        self.assertIsNotNone(single_instance.claim(_folder()))
        self.assertIsNotNone(single_instance.claim(_folder()))
        self.assertFalse(single_instance.show_existing(_folder()))  # nobody to ask

    def test_folder_name_case_does_not_matter(self):
        folder = _folder()
        self.assertIsNotNone(single_instance.claim(Path(str(folder).upper())))
        self.assertIsNone(single_instance.claim(Path(str(folder).lower())))

    def test_replacing_copy_waits_for_the_old_one_to_exit(self):
        folder = _folder()
        holder = subprocess.Popen(
            [sys.executable, '-c',
             'import sys, time, single_instance; '
             f'assert single_instance.claim({str(folder)!r}); print("held", flush=True); time.sleep(1.5)'],
            cwd=ROOT, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), 'held')
            self.assertIsNone(single_instance.claim(folder))
            started = time.monotonic()
            self.assertIsNotNone(single_instance.claim(folder, wait_seconds=20))
            self.assertGreater(time.monotonic() - started, 0.5)
        finally:
            holder.communicate(timeout=10)

    def test_replacing_copy_gives_up_when_the_old_one_stays(self):
        folder = _folder()
        holder = subprocess.Popen(
            [sys.executable, '-c',
             'import time, single_instance; '
             f'assert single_instance.claim({str(folder)!r}); print("held", flush=True); time.sleep(20)'],
            cwd=ROOT, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), 'held')
            self.assertIsNone(single_instance.claim(folder, wait_seconds=0.6))
        finally:
            holder.kill()
            holder.communicate(timeout=10)


if __name__ == '__main__':
    unittest.main()

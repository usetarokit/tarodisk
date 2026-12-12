import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import devpages
import history


def report_items(count, size=1000):
    return [{'target': f'C:\\Projects\\app{index}\\node_modules', 'status': 'completed', 'bytes': size + index,
             'errors': []} for index in range(count)]


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_an_entry_keeps_totals_and_only_the_largest_items(self):
        items = report_items(50)
        items[3].update(status='skipped', bytes=0, errors=['locked'])
        entry = history.from_report('projects', items, {'C:\\': 4096}, 12.34, when=100.0)
        self.assertEqual(entry['total'], 50)
        self.assertEqual(entry['counts']['completed'], 49)
        self.assertEqual(entry['counts']['skipped'], 1)
        self.assertEqual(entry['errors'], 1)
        self.assertEqual(entry['freed'], sum(item['bytes'] for item in items))
        self.assertEqual(len(entry['items']), history.MAX_ITEMS)
        self.assertEqual(entry['items'][0][1], 1049, 'largest first')
        self.assertEqual(entry['elapsed'], 12.3)

    def test_the_log_is_newest_first_and_drops_the_oldest(self):
        for index in range(history.MAX_ENTRIES + 5):
            history.record(history.from_report('quick', report_items(1), {}, None, when=1000.0 + index), self.data)
        entries = history.load(self.data)
        self.assertEqual(len(entries), history.MAX_ENTRIES)
        self.assertEqual(entries[0]['time'], 1000.0 + history.MAX_ENTRIES + 4)
        self.assertEqual(entries[-1]['time'], 1005.0)

    def test_the_log_file_stays_small_however_much_is_cleaned(self):
        """Entries and items per entry are capped, so the file has a fixed upper bound."""
        long_path = 'C:\\' + '\\'.join(['very long folder name'] * 30)
        items = [{'target': long_path + str(index), 'status': 'completed', 'bytes': 10 ** 12, 'errors': ['x'] * 5}
                 for index in range(10_000)]
        entry = history.from_report('files', items, {'C:\\': 10 ** 12, 'D:\\': -5}, 3600.0)
        self.assertLess(len(json.dumps(entry, ensure_ascii=False).encode('utf-8')), 7_000)
        for _ in range(history.MAX_ENTRIES):
            history.record(entry, self.data)
        size = (self.data / history.NAME).stat().st_size
        self.assertLess(size, 2_000_000, f'{size} bytes for a full log')

    def test_an_unreadable_or_foreign_log_reads_as_empty(self):
        (self.data / history.NAME).write_text('not json', encoding='utf-8')
        self.assertEqual(history.load(self.data), [])
        (self.data / history.NAME).write_text(json.dumps({'entries': [{'kind': 'other', 'time': 1}, 'x']}),
                                              encoding='utf-8')
        self.assertEqual(history.load(self.data), [])
        self.assertTrue(history.clear(self.data))
        self.assertFalse((self.data / history.NAME).exists())

    def test_every_cleanup_report_is_logged_unless_nothing_started(self):
        with mock.patch.object(devpages, 'DATA', self.data):
            report = devpages.CleanupReport('ai', ['C:\\models\\a.gguf', 'C:\\models\\b.gguf'])
            self.assertTrue(report.save())
            self.assertEqual(history.load(self.data), [], 'a cleanup that never started is not an operation')
            report.start(0)
            report.finish(0, 2048, ())
            self.assertTrue(report.save())
        entries = history.load(self.data)
        self.assertEqual([(entry['kind'], entry['freed'], entry['counts']['completed']) for entry in entries],
                         [('ai', 2048, 1)])
        self.assertTrue((self.data / 'last-cleanup.json').is_file())

    def test_an_uninstall_records_the_program_not_space_freed(self):
        entry = history.uninstall_entry('Editor', '2.0', 5000, 'C:\\Program Files\\Editor', when=time.time())
        self.assertEqual((entry['kind'], entry['freed'], entry['items'][0][:2]), ('uninstall', 0, ['Editor 2.0', 5000]))


if __name__ == '__main__':
    unittest.main()

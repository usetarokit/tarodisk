import sys
import unittest
from unittest.mock import Mock, patch

import disk_health


class NormalizeTests(unittest.TestCase):
    def test_drive_roots_are_normalized_and_unique(self):
        records = disk_health._normalize([
            {'number': 0, 'model': ' NVMe model ', 'bus': 'NVMe', 'kind': 'ssd',
             'status': 'Healthy', 'roots': ['c', 'C:\\', 'not a drive']},
        ])
        self.assertEqual(records, [{
            'number': 0, 'model': 'NVMe model', 'bus': 'NVMe', 'kind': 'ssd',
            'status': 'healthy', 'roots': ['C:\\'],
        }])

    def test_drive_letter_owned_by_multiple_disks_is_omitted(self):
        records = disk_health._normalize([
            {'number': 0, 'model': 'Disk A', 'bus': 'SATA', 'roots': ['C:', 'D']},
            {'number': 1, 'model': 'Disk B', 'bus': 'SATA', 'roots': ['c', 'E:\\']},
        ])
        self.assertEqual(records[0]['roots'], ['D:\\'])
        self.assertEqual(records[1]['roots'], ['E:\\'])

    def test_duplicate_disk_number_is_marked_ambiguous(self):
        records = disk_health._normalize([
            {'number': 2, 'roots': ['C']}, {'number': 2, 'roots': ['D']},
        ])
        self.assertEqual([row['number'] for row in records], [None, None])
        self.assertEqual([row['roots'] for row in records], [[], []])

    def test_invalid_fields_are_safely_normalized(self):
        records = disk_health._normalize([
            {'number': True, 'model': None, 'bus': 'Spaces', 'kind': ['ssd'],
             'status': 'failed', 'roots': ['C:\\', 'Z:\\network']},
        ])
        self.assertEqual(records, [{
            'number': None, 'model': '', 'bus': 'RAID', 'kind': 'unknown',
            'status': 'unknown', 'roots': [],
        }])


class DirectMetricsTests(unittest.TestCase):
    def test_nvme_metrics_merge_and_health_worsens_os_health(self):
        module = Mock(read=Mock(return_value={
            'status': 'warning', 'metrics': {'temperature_c': 55, 'critical_warning': 0},
        }))
        record = {'number': 3, 'model': 'Drive', 'bus': 'NVMe', 'kind': 'ssd'}
        with patch.dict(sys.modules, {'disk_nvme': module}):
            self.assertEqual(disk_health._direct_metrics(record), (
                {'temperature_c': 55, 'critical_warning': 0}, 'warning', None,
            ))
        module.read.assert_called_once_with(3)

    def test_usb_and_raid_are_never_sent_to_direct_readers(self):
        for bus, reason in [('USB', 'usb'), ('RAID', 'raid')]:
            with self.subTest(bus=bus):
                record = {'number': 1, 'model': 'Disk', 'bus': bus, 'kind': 'ssd'}
                self.assertEqual(disk_health._direct_metrics(record), ({}, None, reason))

    def test_sata_unknown_kind_is_not_guessed_as_hdd(self):
        record = {'number': 1, 'model': 'Disk', 'bus': 'SATA', 'kind': 'unknown'}
        self.assertEqual(disk_health._direct_metrics(record), ({}, None, 'unsupported'))

    def test_ata_reader_receives_disk_number_model_and_media_kind(self):
        module = Mock(read=Mock(return_value={'status': 'healthy', 'wear_percent': 4}))
        record = {'number': 6, 'model': 'SATA SSD', 'bus': 'SATA', 'kind': 'ssd'}
        with patch.dict(sys.modules, {'disk_ata': module}):
            result = disk_health._direct_metrics(record)
        self.assertEqual(result, ({'wear_percent': 4}, 'healthy', None))
        module.read.assert_called_once_with(6, 'SATA SSD', ssd=True)

    def test_collect_keeps_os_health_when_smart_is_unavailable(self):
        row = {'number': 0, 'model': 'Disk', 'bus': 'NVMe', 'kind': 'ssd',
               'status': 'healthy', 'roots': ['C']}
        with patch.object(disk_health, '_run_inventory', return_value=[row]), \
                patch.object(disk_health, '_direct_metrics', return_value=({}, None, 'permission')):
            result = disk_health.collect()
        self.assertEqual(result[0]['status'], 'healthy')
        self.assertEqual(result[0]['reason'], 'permission')
        self.assertEqual(result[0]['roots'], ['C:\\'])

    def test_collect_aggregates_direct_unhealthy_status(self):
        row = {'number': 0, 'model': 'Disk', 'bus': 'NVMe', 'kind': 'ssd',
               'status': 'healthy', 'roots': []}
        with patch.object(disk_health, '_run_inventory', return_value=[row]), \
                patch.object(disk_health, '_direct_metrics',
                             return_value=({'temperature_c': 91}, 'unhealthy', None)):
            result = disk_health.collect()
        self.assertEqual(result[0]['status'], 'unhealthy')
        self.assertEqual(result[0]['temperature_c'], 91)


class ProcessTests(unittest.TestCase):
    @patch('cleaners._system_tool', return_value=r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe')
    @patch.object(disk_health.os.path, 'isfile', return_value=True)
    @patch.object(disk_health.subprocess, 'run')
    def test_inventory_uses_hidden_bounded_utf8_powershell(self, run, _isfile, _system_tool):
        run.return_value = Mock(returncode=0, stdout='[{"number":0}]'.encode('utf-8'))
        self.assertEqual(disk_health._run_inventory(), [{'number': 0}])
        args, kwargs = run.call_args
        self.assertIn('-NoProfile', args[0])
        self.assertIn('-NonInteractive', args[0])
        self.assertNotIn('-ExecutionPolicy', args[0])
        self.assertEqual(args[0][0], r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe')
        self.assertEqual(kwargs['timeout'], disk_health._TIMEOUT_SECONDS)
        self.assertTrue(kwargs['creationflags'])

    def test_inventory_failures_return_no_records(self):
        with patch.object(disk_health, '_powershell', return_value='powershell.exe'), \
                patch.object(disk_health.subprocess, 'run', side_effect=__import__('subprocess').TimeoutExpired('powershell', 8)):
            self.assertIsNone(disk_health._run_inventory())
        with patch.object(disk_health, '_powershell', return_value=None):
            self.assertIsNone(disk_health._run_inventory())

    def test_power_shell_script_does_not_emit_serials(self):
        self.assertNotIn('SerialNumber', disk_health._POWERSHELL)
        self.assertIn('Get-Partition -DiskNumber $number', disk_health._POWERSHELL)


if __name__ == '__main__':
    unittest.main()

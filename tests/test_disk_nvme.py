import ctypes
import struct
import unittest
from unittest.mock import Mock, patch

import disk_nvme


def response(*, kelvin=312, used=115, offset=40):
    payload = bytearray(512)
    payload[0] = 4
    struct.pack_into('<H', payload, 1, kelvin)
    payload[5] = used
    payload[48:64] = (2 ** 64 + 10).to_bytes(16, 'little')
    payload[128:144] = (1234).to_bytes(16, 'little')
    payload[160:176] = (3).to_bytes(16, 'little')
    return struct.pack('<12I', 48, 48, 3, 2, 2, 0, offset, 512, 0, 0, 0, 0) + bytes(offset - 40) + payload


class NvmeTests(unittest.TestCase):
    def test_reads_full_counters_at_the_reported_offset(self):
        result = disk_nvme._decode(response(offset=48))
        self.assertEqual(result, {
            'warning': 4, 'temperature': 39, 'used': 115,
            'writes': (2 ** 64 + 10) * 512_000, 'hours': 1234, 'errors': 3,
        })

    def test_preserves_zero_wear_and_omits_unreported_temperature(self):
        for kelvin in (0, 0xFFFF):
            with self.subTest(kelvin=kelvin):
                result = disk_nvme._decode(response(kelvin=kelvin, used=0))
                self.assertEqual(result['used'], 0)
                self.assertNotIn('temperature', result)

    def test_rejects_truncated_or_malformed_descriptors(self):
        for invalid in (b'', response()[:-1]):
            self.assertEqual(disk_nvme._decode(invalid), {'reason': 'unavailable'})
        for field, corrupt_value in ((0, 50), (1, 47), (2, 0), (3, 0), (6, 39), (7, 511), (7, 513)):
            with self.subTest(field=field, value=corrupt_value):
                invalid = bytearray(response())
                struct.pack_into('<I', invalid, field * 4, corrupt_value)
                self.assertEqual(disk_nvme._decode(invalid), {'reason': 'unavailable'})

    def test_uses_a_metadata_handle_and_retains_async_events(self):
        kernel = Mock()
        kernel.CreateFileW.return_value = 42

        def ioctl(handle, control, request, request_size, output, output_size, returned, overlapped):
            self.assertEqual((handle, control), (42, 0x2D1400))
            self.assertIs(request, output)
            self.assertEqual((request_size, output_size), (560, 560))
            self.assertEqual(struct.unpack_from('<12I', request), (50, 0, 3, 2, 2, 0, 40, 512, 0, 0, 0, 1))
            self.assertIsNone(overlapped)
            output.raw = response()
            returned._obj.value = output_size
            return 1

        kernel.DeviceIoControl.side_effect = ioctl
        with patch.object(disk_nvme.sys, 'platform', 'win32'), patch.object(disk_nvme, '_kernel', return_value=kernel):
            result = disk_nvme.read(7)
        self.assertEqual(result['hours'], 1234)
        kernel.CreateFileW.assert_called_once_with(r'\\.\PhysicalDrive7', 0, 3, None, 3, 0, None)
        kernel.CloseHandle.assert_called_once_with(42)

    def test_maps_open_and_query_errors_and_closes_a_valid_handle(self):
        with patch.object(disk_nvme.sys, 'platform', 'win32'):
            for code, reason in ((5, 'permission'), (50, 'unsupported'), (21, 'unavailable')):
                for opens in (True, False):
                    with self.subTest(code=code, opens=opens):
                        kernel = Mock()
                        kernel.CreateFileW.return_value = 42 if opens else ctypes.c_void_p(-1).value
                        kernel.DeviceIoControl.return_value = 0
                        with (
                            patch.object(disk_nvme, '_kernel', return_value=kernel),
                            patch.object(disk_nvme.ctypes, 'get_last_error', return_value=code, create=True),
                        ):
                            self.assertEqual(disk_nvme.read(7), {'reason': reason})
                        if opens:
                            kernel.CloseHandle.assert_called_once_with(42)
                        else:
                            kernel.DeviceIoControl.assert_not_called()
                            kernel.CloseHandle.assert_not_called()

    def test_does_not_open_devices_for_bad_arguments_or_on_other_platforms(self):
        with patch.object(disk_nvme, '_kernel') as kernel:
            with patch.object(disk_nvme.sys, 'platform', 'win32'):
                for value in (-1, '7', True, 1 << 32):
                    self.assertEqual(disk_nvme.read(value), {'reason': 'unavailable'})
            with patch.object(disk_nvme.sys, 'platform', 'linux'):
                self.assertEqual(disk_nvme.read(7), {'reason': 'unsupported'})
            kernel.assert_not_called()


if __name__ == '__main__':
    unittest.main()

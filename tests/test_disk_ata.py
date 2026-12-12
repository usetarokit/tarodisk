import ctypes as ct
import unittest
from contextlib import contextmanager
from struct import pack_into
from unittest.mock import patch

import disk_ata as ata


def smart_page(*entries):
    sector = bytearray(512)
    sector[:2] = b'\x10\x00'
    for index, (attribute, current, raw) in enumerate(entries):
        start = 2 + index * 12
        sector[start] = attribute
        sector[start + 1:start + 3] = b'\x32\x00'
        sector[start + 3:start + 5] = bytes((current, current))
        sector[start + 5:start + 11] = raw.to_bytes(6, 'little')
    sector[-1] = -sum(sector) % 256
    return bytes(sector)


class DecodeSmart(unittest.TestCase):
    def test_hdd_decodes_only_documented_counter_fields(self):
        data = smart_page((194, 52, 37 | 48 << 16), (9, 93, 1420 | 10 << 32), (5, 100, 5 | 4 << 16),
                          (197, 100, 9), (198, 100, 0), (202, 97, 3), (241, 90, 3000))
        self.assertEqual(ata._decode(data, 'HDD', False),
                         dict(temperature=37, hours=1420, reallocated=5, pending=9, uncorrectable=0))

    def test_hdd_falls_back_to_airflow_temperature(self):
        data = smart_page((194, 100, 127), (190, 49, 34), (9, 100, ata.MAX_RAW))
        self.assertEqual(ata._decode(data, 'HDD', False), {'temperature': 34})

    def test_unknown_ssd_keeps_common_fields_without_fabricating_wear_or_write_units(self):
        data = smart_page((194, 100, 39), (9, 100, 200), (177, 85, 112), (202, 98, 2), (233, 90, 10),
                          (241, 100, 100), (246, 100, 200), (197, 100, 10))
        self.assertEqual(ata._decode(data, 'OTHER SATA SSD 1TB', True),
                         dict(temperature=39, hours=200, life_reason='vendor'))

    def test_samsung_uses_normalized_remaining_and_512_byte_write_units(self):
        data = smart_page((177, 83, 999), (241, 100, 1 << 35), (190, 70, 30))
        for model in ('SAMSUNG SSD 845DC EVO 960GB', 'SAMSUNG MZ7KM960HAJP-00005',
                      'SAMSUNG SSD 860 EVO 500GB', 'SAMSUNG SSD 870 EVO 4TB'):
            with self.subTest(model=model):
                self.assertEqual(ata._decode(data, model, True),
                                 dict(temperature=30, used=17, writes=(1 << 35) * 512))

    def test_micron_uses_raw_wear_and_requires_the_logical_sector_size_for_writes(self):
        data = smart_page((202, 0, 122), (246, 100, 4097))
        model = ata._model_name(' Crucial_CT525MX300SSD1 ATA Device ')
        self.assertEqual(ata._decode(data, model, True), dict(used=122))
        self.assertEqual(ata._decode(data, model, True, 4096), dict(used=122, writes=4097 * 4096))

    def test_mx500_ignores_wrapped_normalized_wear_byte(self):
        data = smart_page((202, 142, 214), (246, 100, 1000))
        self.assertEqual(ata._decode(data, 'CT500MX500SSD1', True, 512), dict(used=214, writes=512000))

    def test_intel_wear_scale_and_write_unit(self):
        data = smart_page((233, 1, 80), (241, 100, 1234))
        self.assertEqual(ata._decode(data, 'INTEL SSDSC2KW480H6', True),
                         dict(used=100, writes=1234 * 32 * 1024**2))

    def test_blank_corrupt_and_duplicate_attribute_pages_are_unavailable(self):
        valid = smart_page((9, 90, 90))
        duplicate = smart_page((9, 99, 90), (9, 80, 80))
        for data in (b'\0' * 512, valid[:-1], valid[:-1] + bytes((valid[-1] ^ 1,)), duplicate):
            with self.subTest(length=len(data)), self.assertRaisesRegex(ata._Unreadable, 'unavailable'):
                ata._decode(data, 'HDD', False)


class ReadPhysicalDisk(unittest.TestCase):
    def transport(self, buses, *, payload=None, status=0x50, error=0, returned=None, short_transfer=False):
        @contextmanager
        def disk(number, access):
            self.assertEqual(number, 8)

            def control(code, source, dest):
                self.codes.append((access, code))
                if code == ata.IOCTL_STORAGE_QUERY_PROPERTY:
                    if source[0] == 6:
                        pack_into('<I', dest, 16, 4096)
                        return 28
                    self.assertEqual(list(source), [0, 0, 0])
                    pack_into('<I', dest, 28, next(buses))
                    return 36
                self.assertEqual(code, ata.IOCTL_ATA_PASS_THROUGH)
                self.assertEqual(access, 0xC0000000)
                header = ata._AtaPassThrough.from_buffer(dest)
                self.assertIs(source, dest)
                self.assertEqual(header.length, 48 if ct.sizeof(ct.c_void_p) == 8 else 40)
                self.assertEqual(header.flags, ata.ATA_FLAGS_DATA_IN)
                self.assertEqual(tuple(header.current), (0xD0, 1, 0, 0x4F, 0xC2, 0, 0xB0, 0))
                self.assertEqual(list(header.previous), [0] * 8)
                self.assertEqual(header.transfer_length, 512)
                header.current[6], header.current[0] = status, error
                if short_transfer:
                    header.transfer_length = 64
                dest[header.offset:] = payload or smart_page((9, 100, 100))
                return returned if returned is not None else len(dest)

            yield control
        return disk

    def read_with(self, buses, model='HDD', ssd=False, **options):
        self.codes = []
        with patch.object(ata.os, 'name', 'nt'), patch.object(ata, '_disk_handle', self.transport(iter(buses), **options)):
            return ata.read(8, model, ssd)

    def test_direct_bus_uses_one_read_only_ata_command(self):
        for bus in (3, 11):
            with self.subTest(bus=bus):
                self.assertEqual(self.read_with([bus, bus]), {'hours': 100})
                self.assertEqual(self.codes, [(0, ata.IOCTL_STORAGE_QUERY_PROPERTY),
                                              (0xC0000000, ata.IOCTL_STORAGE_QUERY_PROPERTY),
                                              (0xC0000000, ata.IOCTL_ATA_PASS_THROUGH)])

    def test_non_ata_and_changed_bus_rejected_before_passthrough(self):
        for buses in ([7], [8], [17], [11, 7]):
            with self.subTest(buses=buses):
                self.assertEqual(self.read_with(buses), {'reason': 'unsupported'})
                self.assertNotIn(ata.IOCTL_ATA_PASS_THROUGH, [code for _, code in self.codes])

    def test_reads_real_logical_sector_size_for_micron_model(self):
        result = self.read_with([11, 11], 'CT525MX300SSD1', True, payload=smart_page((202, 92, 8), (246, 100, 11)))
        self.assertEqual(result, dict(used=8, writes=11 * 4096))

    def test_classifies_ata_abort_and_rejects_incomplete_transfers(self):
        self.assertEqual(self.read_with([11, 11], status=0x51, error=0x04), {'reason': 'unsupported'})
        for options in ({'status': 0x58}, {'returned': 64}, {'short_transfer': True}):
            with self.subTest(options=options):
                self.assertEqual(self.read_with([11, 11], **options), {'reason': 'unavailable'})

    def test_permission_failure_is_explicit(self):
        with patch.object(ata.os, 'name', 'nt'), patch.object(ata, '_disk_handle', side_effect=PermissionError):
            self.assertEqual(ata.read(8, 'HDD', False), {'reason': 'permission'})


if __name__ == '__main__':
    unittest.main()

import struct
import threading
import unittest
from contextlib import closing, nullcontext
from unittest.mock import patch

import engine
import ntfs


def record(flags, used):
    raw = bytearray(1024)
    raw[:4] = b'FILE'
    struct.pack_into('<HH', raw, 4, 48, 3)
    struct.pack_into('<H', raw, 16, 1)
    struct.pack_into('<HHI', raw, 20, 56, flags, used)
    struct.pack_into('<I', raw, used - 4, 0xffffffff)
    return raw


def named_file(name):
    file = record(1, 260)
    for offset, kind, size in ((56, 0x10, 64), (120, 0x30, 104), (224, 0x80, 32)):
        struct.pack_into('<II', file, offset, kind, size)
        struct.pack_into('<IH', file, offset + 16, size - 24, 24)
    struct.pack_into('<Q', file, 144, (1 << 48) | 5)  # parent: the root
    file[208] = len(name)
    file[210:210 + 2 * len(name)] = name.encode('utf-16-le')
    return file


def volume(*names):
    """A minimal NTFS: one MFT extent, the root, and one file in the root per name."""
    table = bytearray((16 + len(names)) * 1024)
    header = record(1, 132)
    struct.pack_into('<IIB', header, 56, 0x80, 72, 1)
    clusters = 2 * (16 + len(names))  # 512-byte clusters, 1 KB records
    struct.pack_into('<QQH', header, 72, 0, clusters - 1, 64)
    header[120:124] = bytes([0x11, clusters, 1, 0])
    table[:1024] = header
    table[5 * 1024:6 * 1024] = record(3, 60)
    for number, name in enumerate(names, 16):
        table[number * 1024:(number + 1) * 1024] = named_file(name)
    return (lambda offset, size: table[offset - 512:offset - 512 + size], 512, 512, 1024, len(table), 1, 100)


class UnsafeNameTests(unittest.TestCase):
    def test_unsafe_names(self):
        for name in ('nul', 'NUL.txt', 'con', 'aux.log', 'COM1', 'name.', 'name '):
            self.assertTrue(ntfs.unsafe_name(name), name)
        for name in ('null', 'console.txt', 'nul_file', 'demo', '.gitignore'):
            self.assertFalse(ntfs.unsafe_name(name), name)

    def test_nul_file_is_skipped_and_the_fast_scan_goes_on(self):
        # A `nul` file left by `2>nul` in bash used to make the whole drive fall back to the slow scan.
        reader = volume('nul', 'safe')
        with patch.object(ntfs, 'volume_reader', return_value=nullcontext(reader)):
            index = ntfs.open_index('C:\\', threading.Event(), lambda *_: None)
        entries = {entry.name: entry for entry in index.scandir('C:\\')}
        self.assertIsInstance(entries['nul'], ntfs.UnsafeNameEntry)
        with patch.object(ntfs.os, 'lstat', side_effect=AssertionError('the path must never be opened')):
            with self.assertRaises(OSError):
                entries['nul'].stat(follow_symlinks=False)

        with (closing(engine.connect(':memory:')) as connection,
              patch.object(ntfs, 'volume_reader', return_value=nullcontext(volume('nul', 'safe'))),
              patch.object(engine, '_walk_parallel', side_effect=AssertionError('unexpected fallback'))):
            engine.scan(connection, ['C:\\'], threading.Event(), lambda *_: None, fast=True)
            self.assertEqual([row[0] for row in connection.execute('SELECT name FROM files')], ['safe'])
            issues = connection.execute('SELECT path FROM issues').fetchall()
            self.assertEqual([row[0] for row in issues], ['C:\\nul'])


if __name__ == '__main__':
    unittest.main()

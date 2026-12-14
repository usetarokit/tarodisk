import sqlite3
import unittest

import app


class RemainderTilesTest(unittest.TestCase):
    def test_splits_direct_files_from_smaller_folders(self):
        # 13 GB left out of the map, of which only 9 MB are files directly in the folder.
        gb, mb = 1024 ** 3, 1024 ** 2
        parts = app.remainder_tiles(13 * gb, 9 * mb, 107 * gb)
        self.assertEqual(parts, [('other', 13 * gb - 9 * mb)])  # 9 MB is under 1%: no tile

    def test_keeps_both_parts_when_large_enough(self):
        self.assertEqual(app.remainder_tiles(50, 20, 100), [('direct', 20), ('other', 30)])

    def test_unknown_direct_size_keeps_one_mixed_tile(self):
        self.assertEqual(app.remainder_tiles(50, None, 100), [('mixed', 50)])

    def test_direct_size_is_clamped_to_the_rest(self):
        self.assertEqual(app.remainder_tiles(50, 80, 100), [('direct', 50)])

    def test_nothing_left_out(self):
        self.assertEqual(app.remainder_tiles(0, 0, 100), [])

    def test_folder_without_subfolders_maps_its_own_files(self):
        # C:\Users\me\.cache\whisper holds only two model files and no folders.
        import types
        import web_explorer
        folder = 'C:\\Users\\me\\.cache\\whisper'
        stub = types.SimpleNamespace(folder=folder, direct_sizes={folder: 4500},
                                     show=lambda *a, **k: None, open_folder=lambda *a: None)
        items = web_explorer.folder_items(stub, web_explorer.View(), [], 4500, folder)
        self.assertEqual([(item['value'], 'id' in item) for item in items], [(4500, True)])


class DirectFilesSizeTest(unittest.TestCase):
    def test_counts_only_files_directly_in_the_folder(self):
        connection = sqlite3.connect(':memory:')
        connection.executescript('''
            CREATE TABLE folders_raw (id INTEGER PRIMARY KEY, path TEXT, parent_id INTEGER, size INTEGER, count INTEGER);
            CREATE TABLE files_raw (id INTEGER PRIMARY KEY, folder_id INTEGER, size INTEGER);
            INSERT INTO folders_raw VALUES (1, 'D:\\1_Wifi', NULL, 1000, 3), (2, 'D:\\1_Wifi\\sub', 1, 900, 1);
            INSERT INTO files_raw VALUES (1, 1, 60), (2, 1, 40), (3, 2, 900);
        ''')
        self.assertEqual(app.direct_files_size(connection, 'D:\\1_Wifi'), 100)
        self.assertEqual(app.direct_files_size(connection, 'D:\\missing'), 0)


if __name__ == '__main__':
    unittest.main()

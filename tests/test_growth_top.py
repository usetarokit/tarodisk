import unittest

import engine
import verdict


class GrowthTopTests(unittest.TestCase):
    def setUp(self):
        self.db = engine.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript(engine.SCHEMA)
        self.next = 0

    def add(self, folder, name, what, delta, *, kind='game', advice=verdict.RED, previous=0):
        self.next += 1
        number = self.next
        for text in (what, 'why'):
            self.db.execute('INSERT OR IGNORE INTO strings(val) VALUES (?)', (text,))
        self.db.execute('INSERT OR IGNORE INTO folders_raw(id, path, size, count) VALUES (?, ?, 0, 0)', (number, folder))
        self.db.execute('''INSERT INTO files_raw SELECT ?, (SELECT id FROM folders_raw WHERE path = ?), ?, '', ?,
                           (SELECT id FROM strings WHERE val = ?), ?, (SELECT id FROM strings WHERE val = 'why'),
                           ?, 0, 0, -1''', (number, folder, name, kind, what, advice, previous + delta))
        self.db.execute('INSERT INTO growth VALUES (?, ?, ?, ?)', (number, previous, delta, 'new'))

    def test_one_games_files_become_one_entry_that_can_outrank_bigger_files(self):
        for index in range(20):
            self.add(rf'D:\S\GTA\{"update" if index % 2 else "x64"}', f'{index}.rpf', 'Steam: GTA', 10)
        self.add('C:\\', 'big.vhdx', 'VM', 100, kind='vm')
        top = engine.growth_top(self.db)
        self.assertEqual([(e['what'], e['delta'], e['count'], e['folder']) for e in top],
                         [('Steam: GTA', 200, 20, r'D:\S\GTA'), ('VM', 100, 1, None)])

    def test_a_single_changed_game_file_is_shown_as_the_file(self):
        self.add(r'D:\S\A', 'a.pak', 'Steam: A', 5)
        self.assertEqual([(e['name'], e['folder']) for e in engine.growth_top(self.db)], [('a.pak', None)])

    def test_unidentified_game_files_are_not_mixed_together(self):
        self.add(r'D:\A', 'a.pak', 'Game file', 5, advice=verdict.AMBER)
        self.add(r'D:\B', 'b.pak', 'Game file', 4, advice=verdict.AMBER)
        self.assertEqual([e['count'] for e in engine.growth_top(self.db)], [1, 1])

    def test_the_same_game_on_two_drives_has_no_common_folder(self):
        self.add(r'C:\S\A', 'a.pak', 'Steam: A', 5)
        self.add(r'D:\S\A', 'a.pak', 'Steam: A', 5)
        self.assertEqual([e['folder'] for e in engine.growth_top(self.db)], [''])

    def test_shrinking_counts_too_and_the_list_is_capped(self):
        for index in range(12):
            self.add('C:\\', f'{index}', 'x', index + 1, kind='log')
        self.add('C:\\', 'page', 'x', -50, kind='system', previous=90)
        top = engine.growth_top(self.db)
        self.assertEqual((len(top), top[0]['delta']), (8, -50))


if __name__ == '__main__':
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import games


def found(*paths):
    return [SimpleNamespace(path=path) for path in paths]


class GameLibraryTests(unittest.TestCase):
    def test_launcher_folders_holding_games_are_libraries(self):
        known = found('D:\\SteamLibrary\\steamapps\\common\\A', 'D:\\Epic Games\\B')
        for path in ('D:\\SteamLibrary', 'd:\\steamlibrary', 'D:\\Epic Games'):
            self.assertTrue(games.is_library(path, known), path)

    def test_ordinary_folders_and_drives_are_not_libraries(self):
        known = found('D:\\Program Files\\Epic Games\\B')
        for path in ('D:\\', 'D:\\Program Files', 'D:\\Video'):
            self.assertFalse(games.is_library(path, known), path)

    def test_launcher_folder_without_games_is_opened_normally(self):
        self.assertFalse(games.is_library('C:\\ProgramData\\Epic Games', found('D:\\Epic Games\\B')))
        self.assertFalse(games.is_library('C:\\Epic Games', []))

    def test_before_any_search_the_folder_name_is_enough(self):
        self.assertTrue(games.is_library('D:\\SteamLibrary', None))

    def test_browsing_inside_a_library_is_never_interrupted(self):
        known = found('D:\\SteamLibrary\\steamapps\\common\\A')
        self.assertFalse(games.is_library('D:\\SteamLibrary\\steamapps', known))

    def test_a_steam_library_with_another_name_is_recognised(self):
        with tempfile.TemporaryDirectory() as folder:
            library = Path(folder) / 'MyGames'
            game = library / 'steamapps' / 'common' / 'A'
            game.mkdir(parents=True)
            self.assertTrue(games.is_library(str(library), found(str(game))))


    def test_a_game_is_recognised_by_its_name_in_every_language(self):
        import gametitles
        import i18n
        game = games.Game('hoyoplay', 'Genshin Impact game', 'D:\\', 1, 0, 'D:\\HoYoPlay\\games\\Genshin Impact game')
        previous = i18n.active_locale()
        try:
            for code in ('en', 'pt-br', 'zh-tw'):
                i18n.init(code)
                names = gametitles.all_names(game)
                self.assertIn('原神', names, code)
                self.assertIn('Genshin Impact', names, code)
        finally:
            i18n.init(previous)

if __name__ == '__main__':
    unittest.main()

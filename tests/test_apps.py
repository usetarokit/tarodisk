import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import apps


def entry(name, **values):
    row = {'key': f'HKLM64\\{name}', 'name': name, 'publisher': '', 'version': '1.0', 'location': '', 'icon': '',
           'uninstall': f'"C:\\Program Files\\{name}\\unins000.exe"', 'install_date': '', 'estimated': None,
           'system': None, 'parent': '', 'release': '', 'changed': 0}
    row.update(values)
    return row


def run_find(rows, **options):
    found = []
    with mock.patch.object(apps, 'blocked_folders', return_value=(set(), set())), \
            mock.patch.object(apps, 'launch_record', return_value=options.pop('launches', {})):
        result = apps.find([], threading.Event(), found.append, lambda _: None, entries=rows, **options)
    return result, found


def fill(folder, size):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'data.bin').write_bytes(b'x' * size)


class ListingTests(unittest.TestCase):
    def test_only_what_installed_apps_would_show_is_listed(self):
        self.assertTrue(apps.listed(entry('Editor')))
        self.assertFalse(apps.listed(entry('')))
        self.assertFalse(apps.listed(entry('Driver', system=1)))
        self.assertFalse(apps.listed(entry('KB500', parent='Office')))
        self.assertFalse(apps.listed(entry('Patch', release='Security Update')))
        self.assertFalse(apps.listed(entry('No uninstaller', uninstall='')))

    def test_install_date_falls_back_to_when_the_key_changed(self):
        when, source = apps.install_time(entry('A', install_date='20260131'))
        self.assertEqual((time.localtime(when)[:3], source), ((2026, 1, 31), 'date'))
        self.assertEqual(apps.install_time(entry('A', install_date='2026-13-45', changed=1234.0)), (1234.0, 'key'))
        self.assertEqual(apps.install_time(entry('A')), (0.0, ''))

    def test_commands_split_into_program_and_parameters(self):
        self.assertEqual(apps.split_command('"C:\\Program Files\\A b\\unins000.exe" /SILENT'),
                         ('C:\\Program Files\\A b\\unins000.exe', '/SILENT'))
        self.assertEqual(apps.split_command('MsiExec.exe /X{1234}'), ('MsiExec.exe', '/X{1234}'))
        self.assertEqual(apps.split_command('C:\\Program Files\\A\\uninstall.exe --remove'),
                         ('C:\\Program Files\\A\\uninstall.exe', '--remove'))
        self.assertEqual(apps.command_file('C:\\Apps\\a.exe,0'), 'C:\\Apps\\a.exe')
        self.assertEqual(apps.split_command(''), ('', ''))

    def test_shared_and_system_folders_are_never_one_programs_folder(self):
        blocked = ({apps.normal('C:\\Program Files'), apps.normal('C:\\ProgramData')}, {apps.normal('C:\\Windows')})
        for folder in ('C:\\', 'D:\\', 'C:\\Program Files', 'C:\\Windows\\System32', 'C:\\ProgramData',
                       'C:\\ProgramData\\Package Cache\\{1}', 'C:\\Windows\\Installer\\x'):
            self.assertFalse(apps.acceptable(folder, blocked), folder)
        self.assertTrue(apps.acceptable('C:\\Program Files\\7-Zip', blocked))

    def test_folder_comes_from_the_icon_when_install_location_is_missing(self):
        blocked = ({apps.normal('C:\\Program Files')}, {apps.normal('C:\\Windows')})
        isdir = lambda path: True
        row = entry('Tool', icon='C:\\Program Files\\Tool\\tool.exe,0')
        self.assertEqual(apps.resolve_folder(row, blocked, isdir), 'C:\\Program Files\\Tool')
        msi = entry('Msi', uninstall='MsiExec.exe /X{1}', icon='C:\\Windows\\Installer\\{1}\\icon.ico')
        self.assertEqual(apps.resolve_folder(msi, blocked, isdir), '')


class FindTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_one_folder_named_by_several_entries_is_counted_once(self):
        launcher = self.root / 'Launcher'
        fill(launcher, 1000)
        rows = [entry('Some Game', location=str(launcher)), entry('Launcher', location=str(launcher))]
        result, _ = run_find(rows)
        by_name = {app.name: app for app in result}
        self.assertEqual((by_name['Launcher'].size, by_name['Launcher'].size_source), (1000, 'measured'))
        self.assertEqual((by_name['Some Game'].size, by_name['Some Game'].shared_with), (0, 'Launcher'))

    def test_a_program_folder_inside_another_is_left_out_of_the_outer_size(self):
        outer, inner = self.root / 'Suite', self.root / 'Suite' / 'Plugin'
        fill(outer, 300)
        fill(inner, 700)
        result, _ = run_find([entry('Suite', location=str(outer)), entry('Plugin', location=str(inner))])
        sizes = {app.name: app.size for app in result}
        self.assertEqual(sizes, {'Suite': 300, 'Plugin': 700})

    def test_games_take_their_size_from_the_games_page_and_are_not_measured_twice(self):
        launcher, game_dir = self.root / 'HoYo', self.root / 'HoYo' / 'games' / 'GI'
        fill(launcher, 50)
        fill(game_dir, 5000)
        game = SimpleNamespace(name='Genshin Impact', path=str(game_dir), size=5000)
        rows = [entry('原神', location=str(launcher)), entry('HoYo', location=str(launcher))]
        result, _ = run_find(rows, games_found=[game], game_names=lambda g: {g.name, '原神'})
        by_name = {app.name: app for app in result}
        self.assertTrue(by_name['原神'].game)
        self.assertEqual((by_name['原神'].size, by_name['原神'].path), (5000, str(game_dir)))
        self.assertEqual(by_name['HoYo'].size, 50)  # the game folder inside the launcher is not counted again

    def test_registered_size_is_used_only_when_no_folder_is_known(self):
        result, _ = run_find([entry('NoFolder', estimated=2048, uninstall='MsiExec.exe /X{1}')])
        self.assertEqual((result[0].size, result[0].size_source), (2048 * 1024, 'estimated'))

    def test_the_same_program_registered_twice_is_listed_once(self):
        rows = [entry('Runtime', key='HKLM64\\a'), entry('Runtime', key='HKLM32\\a'), entry('Runtime', version='2.0')]
        result, emitted = run_find(rows)
        self.assertEqual(len(result), 2)
        self.assertEqual(len(emitted), 2)

    def test_results_are_sorted_by_size_and_a_stopped_search_emits_nothing(self):
        small, big = self.root / 'Small', self.root / 'Big'
        fill(small, 10)
        fill(big, 900)
        result, _ = run_find([entry('Small', location=str(small)), entry('Big', location=str(big))])
        self.assertEqual([app.name for app in result], ['Big', 'Small'])
        cancel = threading.Event()
        cancel.set()
        emitted = []
        with mock.patch.object(apps, 'blocked_folders', return_value=(set(), set())):
            apps.find([], cancel, emitted.append, lambda _: None, entries=[entry('Big', location=str(big))])
        self.assertEqual(emitted, [])

    def test_last_use_comes_from_launch_records_inside_the_program_folder(self):
        folder = self.root / 'Tool'
        fill(folder, 10)
        (folder / 'bin').mkdir()
        (folder / 'bin' / 'tool.exe').write_bytes(b'MZ')
        launches = {apps.normal(str(folder / 'bin' / 'tool.exe')): 1000.0,
                    apps.normal(str(self.root / 'Other' / 'tool.exe')): 9999.0}
        result, _ = run_find([entry('Tool', location=str(folder))], launches=launches)
        self.assertEqual((result[0].last_used, result[0].used_source), (1000.0, 'jumplist'))
        with mock.patch.object(apps, 'prefetch_record', return_value={'tool.exe': 5000.0}):
            result, _ = run_find([entry('Tool', location=str(folder))], launches=launches, admin=True)
        self.assertEqual((result[0].last_used, result[0].used_source), (5000.0, 'prefetch'))

    def test_saved_results_stay_small(self):
        """The cache grows with the number of programs, so keep each one well under a kilobyte."""
        long_name = 'Microsoft Visual C++ 2015-2022 Redistributable (x64) - 14.44.35211'
        folder = 'C:\\Program Files (x86)\\Microsoft Visual Studio\\Shared\\VC\\Redist\\MSVC\\14.44.35211'
        listed = [apps.App(f'HKLM64\\{{{index:08d}-0000-0000-0000-000000000000}}', long_name, 'Microsoft Corporation',
                           '14.44.35211.0', 123456789, 'measured', 1.7e9, 'date', 1.7e9, 'prefetch', folder,
                           long_name, False) for index in range(500)]
        per_app = len(json.dumps([app.to_json() for app in listed], ensure_ascii=False).encode('utf-8')) / len(listed)
        self.assertLess(per_app, 700)


class FilterTests(unittest.TestCase):
    def test_unused_needs_a_record_and_recent_needs_a_date(self):
        now = 100 * 86400
        app = apps.App('k', 'A', '', '', 2 * apps.LARGE, 'measured', 0, '', 0, '', '')
        self.assertTrue(apps.matches(app, 'large', now))
        self.assertFalse(apps.matches(app, 'unused', now))  # no record does not mean unused
        self.assertFalse(apps.matches(app, 'recent', now))
        app.last_used, app.installed = now - 91 * 86400, now - 86400
        self.assertTrue(apps.matches(app, 'unused', now))
        self.assertTrue(apps.matches(app, 'recent', now))
        self.assertTrue(apps.matches(app, 'all', now))


class PrefetchTests(unittest.TestCase):
    def test_prefetch_names_map_to_exe_names(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('GIT.EXE-1A2B3C4D.pf', 'GIT.EXE-99999999.pf', 'NOTANEXE.pf', 'Layout.ini'):
                Path(folder, name).write_bytes(b'')
            os.utime(Path(folder, 'GIT.EXE-99999999.pf'), (2000, 2000))
            os.utime(Path(folder, 'GIT.EXE-1A2B3C4D.pf'), (1000, 1000))
            self.assertEqual(apps.prefetch_record(folder), {'git.exe': 2000})
        self.assertEqual(apps.prefetch_record(os.path.join(folder, 'missing')), {})


if __name__ == '__main__':
    unittest.main()

"""Regression tests for Batch 3 security hardening and previously uncovered modules."""

import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import aimodels
import app
import i18n
import memory
import projects
import updates
import windows


class SecurityHardeningTests(unittest.TestCase):
    def test_allowed_url_blocks_traversal_prefix_bypass_userinfo_and_http(self):
        fb = 'https://tarokit.com/'
        bad = [
            '',
            None,
            'http://tarokit.com/tarodisk',
            'https://tarokit.com/\n',
            'https://user:pass@tarokit.com/tarodisk',
            'https://github.com/usetarokit/tarodisk-other',
            'https://github.com/usetarokit/tarodisk/../../evil/repo',
            'https://github.com/usetarokit/tarodisk\\..\\evil',
            'https://evil.com/usetarokit/tarodisk',
        ]
        for url in bad:
            self.assertEqual(updates._allowed_url(url, fb), fb, repr(url))

        good = [
            'https://tarokit.com/tarodisk',
            'https://www.tarokit.com/en/',
            'https://github.com/usetarokit/tarodisk',
            'https://github.com/usetarokit/tarodisk/releases/tag/v0.3.5',
            'https://github.com/usetarokit/disk-inspector/releases',
        ]
        for url in good:
            self.assertEqual(updates._allowed_url(url, fb), url, repr(url))

    def test_updates_version_helpers_and_due(self):
        self.assertEqual(updates.parse_version('v0.3.5'), (0, 3, 5))
        self.assertEqual(updates.parse_version('V1.2.3'), (1, 2, 3))
        self.assertEqual(updates.parse_version('0.3'), ())
        self.assertEqual(updates.parse_version('0.3.x'), ())
        self.assertTrue(updates.is_newer('0.3.6', '0.3.5'))
        self.assertFalse(updates.is_newer('0.3.5', '0.3.5'))
        self.assertFalse(updates.is_newer('0.3.4', '0.3.5'))

        now = 10_000_000.0
        with patch.object(updates.i18n, 'read_settings', return_value={'update_check': False}):
            self.assertFalse(updates.due(now))
        with patch.object(updates.i18n, 'read_settings', return_value={'update_check': True, 'update_last_check': now - 100}):
            self.assertFalse(updates.due(now))
        with patch.object(updates.i18n, 'read_settings',
                          return_value={'update_check': True, 'update_last_check': now - updates.CHECK_INTERVAL - 1}):
            self.assertTrue(updates.due(now))

    def test_projects_delete_guards_protected_roots_exclusions_and_deletes_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / 'demo'
            artifact = proj / 'node_modules'
            (artifact / 'pkg').mkdir(parents=True)
            (artifact / 'pkg' / 'index.js').write_text('x', encoding='utf-8')
            (proj / 'package.json').write_text('{}', encoding='utf-8')

            # Excluded path is refused without touching disk
            errors = []
            self.assertFalse(projects.delete(str(artifact), errors, excluded=(str(proj),)))
            self.assertTrue(artifact.is_dir())
            self.assertTrue(errors)

            # Protected folder (WINDIR) is refused
            errors.clear()
            self.assertFalse(projects.delete(os.environ.get('WINDIR', r'C:\Windows'), errors))
            self.assertTrue(errors)

            # Valid project artifact is deleted cleanly
            errors.clear()
            self.assertTrue(projects.delete(str(artifact), errors), errors)
            self.assertFalse(artifact.exists())

    def test_remove_ollama_rejects_bad_tags_and_avoids_cwd_hijack(self):
        for bad_tag in ('', '-help', '--rm', 'bad tag', 'name;calc', None):
            model = aimodels.Model('Ollama', 'bad', 'LLM', 100, 0, 'p', remove='ollama', extra={'tag': bad_tag})
            with self.assertRaises(OSError):
                aimodels.remove_ollama(model)

        tmp_obj = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_obj.cleanup)
        tmp_path = Path(tmp_obj.name)
        (tmp_path / 'ollama.exe').write_bytes(b'')
        (tmp_path / 'ollama.bat').write_text('@echo pwned', encoding='utf-8')
        real_bin_dir = tmp_path / 'real'
        real_bin_dir.mkdir()
        real_ollama = real_bin_dir / 'ollama.exe'
        real_ollama.write_bytes(b'')

        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        self.addCleanup(os.chdir, old_cwd)
        env = {'PATH': f'.{os.pathsep}{real_bin_dir}', 'LOCALAPPDATA': str(tmp_path / 'local')}
        model = aimodels.Model('Ollama', 'llama3:latest', 'LLM', 100, 0, 'p', remove='ollama',
                               extra={'tag': 'llama3:latest'})
        with patch.dict(os.environ, env, clear=False), \
                patch.object(aimodels.subprocess, 'run',
                             return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
            aimodels.remove_ollama(model)
        self.assertEqual(run.call_args.args[0], [str(real_ollama), 'rm', 'llama3:latest'])

    @unittest.skipUnless(os.name == 'nt', 'Windows Explorer reveal')
    def test_reveal_directory_rejects_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            file_path = Path(tmp) / 'script.bat'
            file_path.write_text('echo hi', encoding='utf-8')
            with patch.object(windows.os, 'startfile') as startfile:
                with self.assertRaises(NotADirectoryError):
                    windows.reveal(str(file_path), directory=True)
            startfile.assert_not_called()

    def test_csv_cell_escapes_formula_prefixes(self):
        for raw, expected in [
            ('=CMD()', "'=CMD()"),
            ('+1+1', "'+1+1"),
            ('-2+3', "'-2+3"),
            ('@SUM(A1)', "'@SUM(A1)"),
            ('\t=1', "'\t=1"),
            ('\r=1', "'\r=1"),
            ('C:\\normal\\file.txt', 'C:\\normal\\file.txt'),
            (12345, 12345),
        ]:
            self.assertEqual(app.csv_cell(raw), expected)


class CoreModuleCoverageTests(unittest.TestCase):
    def test_i18n_normalize_locale_and_t_recovery(self):
        cases = {
            None: 'en',
            '': 'en',
            'zh-Hant-TW': 'zh-tw',
            'zh_HK': 'zh-hk',
            'zh-MO': 'zh-hk',
            'zh-Hans-CN': 'zh-cn',
            'zh-SG': 'zh-cn',
            'ja-JP': 'ja',
            'ko-KR': 'ko',
            'es-MX': 'es',
            'pt-PT': 'pt-br',
            'en-US': 'en',
            'fr-FR': 'en',
        }
        for raw, expected in cases.items():
            self.assertEqual(i18n.normalize_locale(raw), expected, repr(raw))

        self.assertEqual(i18n.t('missing.key.xyz'), '[MISSING: missing.key.xyz]')
        with patch.dict(i18n._catalog, {'__broken__': '{missing_arg}'}, clear=False), \
                patch.dict(i18n._fallback_catalog, {'__broken__': 'ok {value}'}, clear=False):
            self.assertEqual(i18n.t('__broken__', value='42'), 'ok 42')
            self.assertEqual(i18n.t('__broken__', wrong='x'), '{missing_arg}')

    def test_memory_helpers_and_pagefile_suggestion(self):
        self.assertEqual(memory.round_gib(1), 4 * memory.GIB)
        self.assertEqual(memory.round_gib(8 * memory.GIB), 8 * memory.GIB)
        self.assertEqual(memory.dump_label(99), '99')
        self.assertEqual(memory.dump_label(7), i18n.t('memory.dump.7'))

        report = memory.MemoryReport(
            ram=32 * memory.GIB,
            commit_total=28 * memory.GIB,
            commit_limit=32 * memory.GIB,
            commit_peak=40 * memory.GIB,
            uptime_hours=5.0,
            files=[memory.PageFile(r'C:\pagefile.sys', 8 * memory.GIB, 2 * memory.GIB, 6 * memory.GIB)],
            dump=7,
        )
        memory.suggest(report)
        self.assertGreaterEqual(report.suggest_min, 8 * memory.GIB)
        self.assertGreaterEqual(report.suggest_max, report.suggest_min + 8 * memory.GIB)
        self.assertEqual(report.suggest_min % (4 * memory.GIB), 0)
        self.assertEqual(report.suggest_max % (4 * memory.GIB), 0)
        self.assertGreaterEqual(len(report.reasons), 4)

    def test_memory_pagefile_zero_length_and_spaced_paging_config(self):
        import ctypes as ct
        buf = ct.create_string_buffer(256)
        self.assertEqual(memory._parse_page_files(buf, 0, 4096), [])
        self.assertEqual(memory._parse_page_files(buf, 8, 4096), [])
        self.assertTrue(memory._is_auto_paging([r'C:\Program Files\Page Folder\pagefile.sys 0 0']))
        self.assertFalse(memory._is_auto_paging([r'C:\Program Files\Page Folder\pagefile.sys 4096 8192']))


if __name__ == '__main__':
    unittest.main()

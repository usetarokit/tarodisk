"""Tests for zero-API-key web AI lookup, username redaction, and enriched growth hover info."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app
import askai
import engine
import i18n
import web_desktop
import web_explorer
import web_management


class AskAiTests(unittest.TestCase):
    def test_redact_path_hides_userprofile_and_users_segment_without_touching_public(self):
        with patch.dict(os.environ, {'USERPROFILE': r'C:\Users\Alice'}, clear=False), \
                patch.object(os.path, 'expanduser', return_value=r'C:\Users\Alice'):
            self.assertEqual(
                askai.redact_path(r'c:\users\alice\Downloads\secret.bin'),
                r'%USERPROFILE%\Downloads\secret.bin',
            )
            self.assertEqual(
                askai.redact_path(r'C:\Users\Alice2\file.bin'),
                r'%USERPROFILE%\file.bin',
            )
            self.assertEqual(
                askai.redact_path(r'C:\Users\Public\Desktop\readme.txt'),
                r'C:\Users\Public\Desktop\readme.txt',
            )

    def test_redact_text_hides_whole_profile_name_with_spaces(self):
        with patch.dict(os.environ, {'USERPROFILE': r'C:\Users\Alice'}, clear=False), \
                patch.object(os.path, 'expanduser', return_value=r'C:\Users\Alice'):
            self.assertEqual(
                askai.redact_text(r'C:\Users\John Smith\Documents\a.txt'),
                r'%USERPROFILE%\Documents\a.txt',
            )
            self.assertEqual(
                askai.redact_text(r'Found in D:\Users\Mary Ann Lee\x and E:\Users\bob'),
                r'Found in %USERPROFILE%\x and %USERPROFILE%',
            )
            self.assertEqual(
                askai.redact_text(r'C:\Users\Public Files\x and C:\Users\Public\y'),
                r'%USERPROFILE%\x and C:\Users\Public\y',
            )
            # Prose after a bare profile path stays: a later "/" is not the separator the path uses.
            self.assertEqual(
                askai.redact_text(r'C:\Users\bob and docs/readme'),
                r'%USERPROFILE% and docs/readme',
            )
            self.assertEqual(
                askai.redact_text('C:/Users/Jo Lee/x.txt'),
                '%USERPROFILE%/x.txt',
            )

    def test_build_prompt_and_provider_urls_redact_username_and_validate_provider(self):
        with patch.dict(os.environ, {'USERPROFILE': r'C:\Users\Alex'}, clear=False), \
                patch.object(os.path, 'expanduser', return_value=r'C:\Users\Alex'):
            prompt = askai.build_prompt(
                r'Alex C:\Users\Alex\file.bin',
                r'C:\Users\Alex\AppData\Local\Temp\content.bin',
                '737.7 MB',
                what=i18n.t('cleaners.target.delivery_opt.name'),
                advice='Deletable',
                reason=r'Found in \\?\C:\Users\Alex\AppData\Local\Temp and \\SERVER\Users\Alex\share',
            )
        self.assertIn('%USERPROFILE%', prompt)
        self.assertNotIn(r'\Alex', prompt)
        self.assertNotIn(r'\alex', prompt.lower())

        self.assertEqual(askai.provider_url('gemini', prompt), 'https://gemini.google.com/app')
        self.assertTrue(askai.provider_url('chatgpt', prompt).startswith('https://chatgpt.com/?q='))
        self.assertTrue(askai.provider_url('perplexity', prompt).startswith('https://www.perplexity.ai/search?q='))
        self.assertTrue(askai.provider_url('google', prompt).startswith('https://www.google.com/search?q='))
        huge = askai.provider_url('google', 'x' * 5000)
        self.assertLess(len(huge), 2000)
        with self.assertRaises(ValueError):
            askai.provider_url('unknown-ai', prompt)

    def test_web_explorer_dispatches_ask_ai_and_rejects_invalid_provider(self):
        fake_app = Mock(active_page='growth', mode='growth', closing=False, job=None, db=True)
        fake_app.root.grab_current.return_value = None
        fake_app.rows = {'r1': {'path': r'C:\Windows\Temp\x.tmp'}}
        fake_app.table.selection.return_value = ['r1']
        fake_app.selection.return_value = [fake_app.rows['r1']]
        fake_app.ask_ai_selection.return_value = 'opened'

        result = web_explorer.action(fake_app, 'askAi', {'ids': ['r1'], 'provider': 'perplexity'})
        fake_app.ask_ai_selection.assert_called_once_with('perplexity')
        self.assertEqual(result, {'notice': 'opened'})

        fake_app.ask_ai_selection.reset_mock()
        self.assertEqual(web_explorer.action(fake_app, 'askAi', {'ids': ['r1'], 'provider': 'bogus'}), {})
        fake_app.ask_ai_selection.assert_not_called()

    def test_growth_top_includes_reason_for_hover_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'growth.sqlite'
            db = engine.connect(db_path)
            try:
                db.executescript(engine.SCHEMA)
                db.execute("INSERT INTO strings (id, val) VALUES (1, 'Windows Update Cache'), (2, 'Safe to clear')")
                db.execute("INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (1, 'C:\\', NULL, 1000, 1)")
                db.execute("INSERT INTO files_raw (id, folder_id, name, ext, kind, what_id, advice, reason_id, size, mtime, ctime) "
                           "VALUES (10, 1, 'content.bin', '.bin', 'cache', 1, 'green', 2, 1000, 0, 0)")
                db.execute("INSERT INTO growth VALUES (10, 0, 1000, 'new')")
                db.commit()
                top = engine.growth_top(db)
            finally:
                db.close()
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0]['what'], 'Windows Update Cache')
        self.assertEqual(top[0]['reason'], 'Safe to clear')

    def test_default_provider_defaults_to_chatgpt_and_persists_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / 'settings.json'
            with patch.object(i18n, 'SETTINGS_FILE', settings_path):
                self.assertEqual(askai.default_provider(), 'chatgpt')
                askai.set_default_provider('perplexity')
                self.assertEqual(askai.default_provider(), 'perplexity')
                self.assertEqual(i18n.read_settings().get('ai_provider'), 'perplexity')
                with self.assertRaises(ValueError):
                    askai.set_default_provider('bogus')

    def test_web_desktop_configures_ai_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / 'settings.json'
            with patch.object(i18n, 'SETTINGS_FILE', settings_path):
                fake_app = Mock(active_page='settings', closing=False, drive_list=[])
                fake_app.pages = {'settings': Mock()}
                control = web_desktop.Controller(fake_app, app)
                control.configure('aiProvider', {'value': 'google'})
                self.assertEqual(askai.default_provider(), 'google')
                with self.assertRaises(ValueError):
                    control.configure('aiProvider', {'value': 'bogus'})

    def test_web_management_ask_ai_for_cleanup_modes_and_preview(self):
        empty_events = Mock()
        empty_events.empty.return_value = True

        quick_target = SimpleNamespace(key='temp', name='User Temp', safety='safe')
        quick_page = SimpleNamespace(
            busy=False,
            events=empty_events,
            groups={'g1': 'grp'},
            items={'t1': quick_target},
            measures={'temp': SimpleNamespace(size=4096, eligible=4096, roots=[r'C:\Users\Alex\AppData\Local\Temp'])},
            has_nothing=lambda _target: False,
            detail=SimpleNamespace(cget=lambda _: 'Temp folder'),
            tree=Mock(),
        )
        quick_page.tree.focus.return_value = 't1'
        quick_page.tree.get_children.return_value = ['t1']

        projects_page = SimpleNamespace(
            busy=False,
            events=empty_events,
            found={'p1': SimpleNamespace(path=r'D:\proj\node_modules', size=2048, label='Node dependencies', stack='Node.js')},
            detail=SimpleNamespace(cget=lambda _: 'Old deps'),
            tree=Mock(),
        )
        projects_page.tree.focus.return_value = 'p1'
        projects_page.tree.get_children.return_value = ['p1']

        ai_page = SimpleNamespace(
            busy=False,
            events=empty_events,
            found={'m1': SimpleNamespace(name='flux.safetensors', path=r'D:\AI\flux.safetensors', size=1024, source='ComfyUI')},
            detail=SimpleNamespace(cget=lambda _: 'Diffusion model'),
            tree=Mock(),
        )
        ai_page.tree.focus.return_value = 'm1'
        ai_page.tree.get_children.return_value = ['m1']

        apps_page = SimpleNamespace(
            busy=False,
            events=empty_events,
            found={'a1': SimpleNamespace(name='DemoApp', path=r'C:\Program Files\DemoApp', size=512, publisher='DemoCorp')},
            detail=SimpleNamespace(cget=lambda _: 'Installed app'),
            tree=Mock(),
        )
        apps_page.tree.focus.return_value = 'a1'
        apps_page.tree.get_children.return_value = ['a1']

        games_page = SimpleNamespace(
            busy=False,
            events=empty_events,
            found={'gm1': SimpleNamespace(name='DemoGame', path=r'D:\Games\DemoGame', size=8192, platform='Steam')},
            detail=SimpleNamespace(cget=lambda _: 'Game folder'),
            tree=Mock(),
        )
        games_page.tree.focus.return_value = 'gm1'
        games_page.tree.get_children.return_value = ['gm1']

        pages = {'quick': quick_page, 'projects': projects_page, 'ai': ai_page, 'apps': apps_page, 'games': games_page}
        for mode, page in pages.items():
            fake_app = Mock(active_page=mode, closing=False, pages=pages)
            fake_app.ask_ai_item.return_value = f'ok-{mode}'
            res = web_management.action(fake_app, 'askAi', {'mode': mode, 'provider': 'chatgpt'})
            self.assertEqual(res, {'notice': f'ok-{mode}'})
            fake_app.ask_ai_item.assert_called_once()
            self.assertEqual(fake_app.ask_ai_item.call_args.kwargs['provider'], 'chatgpt')

        fake_app = Mock(active_page='quick', closing=False, pages=pages)
        fake_app.ask_ai_item.return_value = 'ok-preview'
        quick_page._web_preview_paths = ('t1', {'0': r'C:\Windows\Temp\junk.tmp'})
        quick_page._web_preview_sizes = ('t1', {'0': '4 KB'})
        res = web_management.action(fake_app, 'askAiPreview', {'mode': 'quick', 'value': '0'})
        self.assertEqual(res, {'notice': 'ok-preview'})
        fake_app.ask_ai_item.assert_called_once_with('junk.tmp', r'C:\Windows\Temp\junk.tmp', '4 KB', provider=None)

        fake_app.ask_ai_item.reset_mock()
        self.assertIsNone(web_management.action(fake_app, 'askAi', {'mode': 'quick', 'provider': 'bogus'}))
        fake_app.ask_ai_item.assert_not_called()


if __name__ == '__main__':
    unittest.main()

"""Downloads discovery and per-file source attribution tests."""

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as tarodisk_app
import engine
import i18n
import windows


class DownloadDiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.dl = self.root / 'Downloads'
        self.docs = self.root / 'Documents'
        self.local = self.root / 'AppData' / 'Local'
        self.roaming = self.root / 'AppData' / 'Roaming'
        for folder in (self.dl, self.docs, self.local, self.roaming):
            folder.mkdir(parents=True, exist_ok=True)

    def test_discovers_messaging_and_mail_folders_safely_and_deduplicates(self):
        # WeChat 3.x default under Documents + excluded Msg / All Users
        wx3_acc = self.docs / 'WeChat Files' / 'wxid_legacy'
        wx3_file = wx3_acc / 'FileStorage' / 'File'
        wx3_video = wx3_acc / 'FileStorage' / 'Video'
        wx3_msg = wx3_acc / 'Msg'
        wx3_all = self.docs / 'WeChat Files' / 'All Users' / 'FileStorage' / 'File'
        for p in (wx3_file, wx3_video, wx3_msg, wx3_all):
            p.mkdir(parents=True)

        # WeChat 4.0 moved via xwechat ini
        wx4_base = self.root / 'D_Data'
        wx4_file = wx4_base / 'xwechat_files' / 'wxid_new' / 'msg' / 'file'
        wx4_video = wx4_base / 'xwechat_files' / 'wxid_new' / 'msg' / 'video'
        wx4_file.mkdir(parents=True)
        wx4_video.mkdir(parents=True)
        xwechat_cfg = self.roaming / 'Tencent' / 'xwechat' / 'config'
        xwechat_cfg.mkdir(parents=True)
        (xwechat_cfg / '51a1fffe.ini').write_text(str(wx4_base) + '\x00', encoding='utf-8')

        # Outlook default + registry override
        outlook_default = self.local / 'Microsoft' / 'Windows' / 'INetCache' / 'Content.Outlook'
        outlook_reg = self.root / 'OutlookTemp'
        outlook_default.mkdir(parents=True)
        outlook_reg.mkdir(parents=True)

        # New Teams WebView2 custom download dir + Classic Teams
        teams_new = self.root / 'TeamsDownloads'
        teams_classic = self.root / 'ClassicTeamsDownloads'
        teams_new.mkdir()
        teams_classic.mkdir()
        teams_prefs = self.local / 'Packages' / 'MSTeams_8wekyb3d8bbwe' / 'LocalCache' / 'Microsoft' / 'MSTeams' / 'EBWebView' / 'Default' / 'Preferences'
        teams_prefs.parent.mkdir(parents=True)
        teams_prefs.write_text(json.dumps({'download': {'default_directory': str(teams_new)}}), encoding='utf-8')
        classic_cfg = self.roaming / 'Microsoft' / 'Teams' / 'desktop-config.json'
        classic_cfg.parent.mkdir(parents=True)
        classic_cfg.write_text(json.dumps({'appPreferenceSettings': {'downloadPath': str(teams_classic)}}), encoding='utf-8')

        # Slack custom dir + duplicate pointing at Windows Downloads
        slack_dir = self.root / 'SlackFiles'
        slack_dir.mkdir()
        slack_cfg = self.roaming / 'Slack' / 'local-settings.json'
        slack_cfg.parent.mkdir(parents=True)
        slack_cfg.write_text(json.dumps({'downloadPath': str(slack_dir)}), encoding='utf-8')
        slack_store_cfg = self.local / 'Packages' / 'com.tinyspeck.slackdesktop_abc' / 'LocalCache' / 'Roaming' / 'Slack' / 'storage' / 'root-state.json'
        slack_store_cfg.parent.mkdir(parents=True)
        slack_store_cfg.write_text(json.dumps({'defaults': {'DownloadPath': str(self.dl)}}), encoding='utf-8')

        # LINE & Telegram subfolders
        line_dl = self.dl / 'LINE'
        line_docs = self.docs / 'LINE'
        tg_dl = self.dl / 'Telegram Desktop'
        for p in (line_dl, line_docs, tg_dl):
            p.mkdir(parents=True)

        def fake_reg(hive, subkey, name):
            if name == 'OutlookSecureTempFolder' and '16.0' in subkey:
                return str(outlook_reg)
            return None

        env_patch = {'LOCALAPPDATA': str(self.local), 'APPDATA': str(self.roaming)}
        with (patch.dict(os.environ, env_patch, clear=False),
              patch.object(windows, 'downloads_folder', return_value=str(self.dl)),
              patch.object(windows, 'documents_folder', return_value=str(self.docs)),
              patch.object(windows, '_reg_str', side_effect=fake_reg)):
            found = windows.download_folders()

        by_path = {os.path.normcase(p): src for p, src in found}
        self.assertEqual(by_path[os.path.normcase(self.dl)], i18n.t('windows.downloads_label'))
        self.assertEqual(by_path[os.path.normcase(wx3_file)], 'WeChat')
        self.assertEqual(by_path[os.path.normcase(wx3_video)], 'WeChat')
        self.assertEqual(by_path[os.path.normcase(wx4_file)], 'WeChat')
        self.assertEqual(by_path[os.path.normcase(wx4_video)], 'WeChat')
        self.assertNotIn(os.path.normcase(wx3_msg), by_path)
        self.assertNotIn(os.path.normcase(wx3_all), by_path)
        self.assertEqual(by_path[os.path.normcase(outlook_default)], 'Outlook')
        self.assertEqual(by_path[os.path.normcase(outlook_reg)], 'Outlook')
        self.assertEqual(by_path[os.path.normcase(teams_new)], 'Teams')
        self.assertEqual(by_path[os.path.normcase(teams_classic)], 'Teams')
        self.assertEqual(by_path[os.path.normcase(slack_dir)], 'Slack')
        self.assertEqual(by_path[os.path.normcase(line_dl)], 'LINE')
        self.assertEqual(by_path[os.path.normcase(line_docs)], 'LINE')
        self.assertEqual(by_path[os.path.normcase(tg_dl)], 'Telegram')
        # Deduplication: Windows Downloads appears only once even though Slack store also referenced it.
        self.assertEqual(sum(1 for p, _ in found if os.path.normcase(p) == os.path.normcase(self.dl)), 1)

    def test_handles_env_vars_ini_encodings_equals_cjk_firefox_and_bad_json(self):
        # WeChat 3.x INI in UTF-16LE with BOM + bare path containing '='; 4.0 msg\attach
        wx3_eq = self.root / 'Data=2026' / 'WeChat Files' / 'wxid_eq' / 'FileStorage' / 'File'
        wx4_attach = self.root / 'WX4Base' / 'xwechat_files' / 'wxid_4' / 'msg' / 'attach'
        wx3_eq.mkdir(parents=True)
        wx4_attach.mkdir(parents=True)
        wx3_cfg = self.roaming / 'Tencent' / 'WeChat' / 'All Users' / 'config' / '3ebffe94.ini'
        wx3_cfg.parent.mkdir(parents=True)
        wx3_cfg.write_bytes((str(self.root / 'Data=2026') + '\n').encode('utf-16-le'))
        wx4_cfg = self.roaming / 'Tencent' / 'xwechat' / 'config' / 'user.ini'
        wx4_cfg.parent.mkdir(parents=True)
        wx4_cfg.write_bytes(b'\xff\xfe' + (str(self.root / 'WX4Base') + '\n').encode('utf-16-le'))

        # Malformed Chromium Preferences & Teams desktop-config.json (list/non-dict) must not abort discovery
        chrome_prefs = self.local / 'Google' / 'Chrome' / 'User Data' / 'Default' / 'Preferences'
        chrome_prefs.parent.mkdir(parents=True)
        chrome_prefs.write_text('[]', encoding='utf-8')
        teams_cfg = self.roaming / 'Microsoft' / 'Teams' / 'desktop-config.json'
        teams_cfg.parent.mkdir(parents=True)
        teams_cfg.write_text(json.dumps({'appPreferenceSettings': ['bad']}), encoding='utf-8')

        # Relative / empty path must be ignored
        slack_cfg = self.roaming / 'Slack' / 'local-settings.json'
        slack_cfg.parent.mkdir(parents=True)
        slack_cfg.write_text(json.dumps({'downloadPath': 'relative/folder'}), encoding='utf-8')

        # Firefox prefs.js with non-ASCII CJK path
        ff_dir = self.root / '火狐下載'
        ff_dir.mkdir()
        ff_prefs = self.roaming / 'Mozilla' / 'Firefox' / 'Profiles' / 'abc.default' / 'prefs.js'
        ff_prefs.parent.mkdir(parents=True)
        escaped = str(ff_dir).replace('\\', '\\\\')
        ff_prefs.write_text(f'user_pref("browser.download.dir", "{escaped}");\n', encoding='utf-8')

        # %USERPROFILE%-style env var from Registry
        outlook_env = self.root / 'EnvOutlook'
        outlook_env.mkdir()
        with patch.dict(os.environ, {'TEST_OUTLOOK_DIR': str(outlook_env)}, clear=False), \
                patch.object(windows, '_reg_str', return_value=os.path.expandvars('%TEST_OUTLOOK_DIR%')):
            # Direct _usable_folder check for %VAR% expansion + relative path rejection
            self.assertEqual(windows._usable_folder('%TEST_OUTLOOK_DIR%'), str(outlook_env))
            self.assertEqual(windows._usable_folder('relative/dir'), '')

        env_patch = {'LOCALAPPDATA': str(self.local), 'APPDATA': str(self.roaming),
                     'TEST_SLACK_DIR': str(self.root / 'EnvSlack')}
        (self.root / 'EnvSlack').mkdir()
        with (patch.dict(os.environ, env_patch, clear=False),
              patch.object(windows, 'downloads_folder', return_value=str(self.dl)),
              patch.object(windows, 'documents_folder', return_value=str(self.docs)),
              patch.object(windows, '_reg_str',
                           side_effect=lambda hive, sub, name: '%TEST_SLACK_DIR%' if name == 'DownloadPath' else None)):
            found = windows.download_folders()

        by_path = {os.path.normcase(p): src for p, src in found}
        self.assertEqual(by_path[os.path.normcase(wx3_eq)], 'WeChat')
        self.assertEqual(by_path[os.path.normcase(wx4_attach)], 'WeChat')
        self.assertEqual(by_path[os.path.normcase(ff_dir)], 'Firefox')
        self.assertEqual(by_path[os.path.normcase(self.root / 'EnvSlack')], 'Slack')
        self.assertNotIn(os.path.normcase(os.path.abspath('relative/folder')), by_path)


class DownloadsQuerySourceTests(unittest.TestCase):
    def test_downloads_query_attributes_specific_and_nested_sources(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        dl = root / 'Downloads'
        line = dl / 'LINE'
        wx = root / 'WeChat Files' / 'wxid_1' / 'FileStorage' / 'File'
        outlook = root / 'OutlookTemp'
        for p in (dl, line, wx, outlook):
            p.mkdir(parents=True)

        (dl / 'installer.exe').write_bytes(b'a' * 100)
        (line / 'quote.pdf').write_bytes(b'b' * 200)
        (wx / 'spec.zip').write_bytes(b'c' * 300)
        (outlook / 'attach.docx').write_bytes(b'd' * 400)

        db_path = root / 'scan.sqlite'
        engine.scan_to_file(db_path, [root], threading.Event(), lambda *_: None, fast=False)
        conn = engine.connect(str(db_path))
        self.addCleanup(conn.close)

        dl_label = i18n.t('windows.downloads_label')
        fake_sources = [
            (str(dl), dl_label),
            (str(line), 'LINE'),
            (str(wx), 'WeChat'),
            (str(outlook), 'Outlook'),
        ]

        controller = object.__new__(tarodisk_app.App)
        controller.db = conn
        controller.preview_db = None
        controller.job = None
        controller.scan_date = 1
        controller.download_cache = (None, [])
        controller.download_root_sources = []
        controller.mode = 'downloads'
        controller.folder = None
        controller.file_folder = None
        controller.type_filter = None
        controller.age_filter = None
        controller.sort = ('size', True)
        controller.query_text = ''
        controller.verdict_filter = type('Var', (), {'get': lambda self: i18n.t('filter.all')})()

        with patch.object(windows, 'download_folders', return_value=fake_sources):
            columns, sql, values = controller.query()
        self.assertEqual(columns[0][0], 'dl_source')

        rows = conn.execute(sql, values).fetchall()
        got = {row['name']: row['dl_source'] for row in rows}
        self.assertEqual(got, {
            'installer.exe': dl_label,
            'quote.pdf': 'LINE',
            'spec.zip': 'WeChat',
            'attach.docx': 'Outlook',
        })

        prev_locale = i18n.configured_locale()
        self.addCleanup(i18n.init, prev_locale)
        i18n.init('en')
        controller.download_cache = (None, [])
        with patch.object(windows, 'download_folders', return_value=[(str(line), 'LINE')]):
            controller.find_download_roots(conn)
        self.assertIn(f'{line} (LINE)', controller.download_sources)
        self.assertNotIn('（LINE）', ''.join(controller.download_sources))


if __name__ == '__main__':
    unittest.main()

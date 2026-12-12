"""Write the WinGet manifests for one TaroDisk release, ready to submit to microsoft/winget-pkgs.

    py -3.12 tools/winget_manifest.py 0.3.4                      # hash from the published GitHub release
    py -3.12 tools/winget_manifest.py 0.3.4 --setup <Setup.exe>  # hash from a local file (same bytes as the release)

Writes release/winget/<version>/manifests/t/TaroKit/TaroDisk/<version>/ and runs `winget validate` on it.
Submit only after the GitHub release exists: WinGet downloads the installer from its URL and checks the hash.
Nothing here uploads anything.
"""

import argparse
import datetime
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = 'usetarokit/tarodisk'
IDENTIFIER = 'TaroKit.TaroDisk'
SCHEMA = '1.10.0'
APP_ID = '{8E7B4F2A-6C3D-4F1E-9A5B-2D8C1E7F4A90}'  # installer.iss AppId: never changes
DISPLAY_NAME = 'TaroKit Disk Inspector {version}'  # what Installed apps shows: installer.iss AppVerName

# Describe only what the released version does: update this when a release adds a page (the next one adds
# Installed Apps, uninstall leftovers and the activity log).
LOCALES = {
    'en-US': {
        'ShortDescription': 'Windows disk space analyzer and cleaner for developers, local AI models and PC games',
        'Description': (
            'TaroDisk shows where disk space went and what is safe to remove. It rates every finding green, amber '
            'or red with the reason, cleans about 50 known caches, finds stale node_modules, .venv and build '
            'folders, lists local AI models (Hugging Face, Ollama, LM Studio, ComfyUI) and checks which ComfyUI '
            'models your workflows still use, ranks installed games by size, finds duplicate files by content and '
            'shows how space changed between scans. It also lists installed programs by size and last use, reads drive '
            'health (temperature, wear, SMART) without writing to the drive and keeps a log of every cleanup. Every '
            'deletion is listed for you to confirm first.'),
        'ReleaseNotesHeading': 'Release notes',
    },
    'zh-TW': {
        'ShortDescription': 'Windows 磁碟空間分析與清理工具，涵蓋開發者快取、本機 AI 模型和 PC 遊戲',
        'Description': (
            'TaroDisk 告訴你空間用到哪裡、哪些可以安全刪除。每個項目都標上綠、橘、紅風險等級並說明原因；'
            '可清理約 50 個已知快取，找出久未使用的 node_modules、.venv 和建置資料夾，盤點本機 AI 模型'
            '（Hugging Face、Ollama、LM Studio、ComfyUI）並核對 ComfyUI 工作流還用到哪些模型，依大小列出已安裝的'
            '遊戲，依內容找出重複檔案，並比較兩次掃描之間的空間變化。也能依大小與最後使用時間列出已安裝程式、'
            '只讀取不寫入地查看硬碟健康（溫度、壽命、SMART），並保存每次清理的紀錄。每次刪除前都會先列出清單讓你確認。'),
        'ReleaseNotesHeading': '版本資訊',
    },
}
TAGS = ['disk-space-analyzer', 'disk-cleaner', 'disk-cleanup', 'treemap', 'duplicate-finder', 'large-files',
        'cache-cleaner', 'node-modules', 'developer-tools', 'ai-models', 'comfyui', 'ollama', 'huggingface',
        'steam', 'pc-games', 'storage']


def setup_name(version):
    return f'TaroKit-DiskInspector-Setup-{version}.exe'


def release_digest(version):
    """SHA-256 of the Setup in the published release, as GitHub reports it."""
    output = subprocess.run(['gh', 'api', f'repos/{REPO}/releases/tags/v{version}'], capture_output=True,
                            text=True, encoding='utf-8')
    if output.returncode:
        raise SystemExit(f'release v{version} not found on GitHub: {output.stderr.strip()}')
    release = json.loads(output.stdout)
    for asset in release.get('assets', []):
        if asset['name'] == setup_name(version):
            digest = asset.get('digest') or ''
            if not digest.startswith('sha256:'):
                raise SystemExit('GitHub gave no SHA-256 for the Setup; pass --setup with the downloaded file')
            published = (release.get('published_at') or '')[:10]
            return digest.removeprefix('sha256:'), published
    raise SystemExit(f'{setup_name(version)} is not attached to release v{version}')


def file_digest(path):
    hasher = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            hasher.update(block)
    return hasher.hexdigest()


def quote(value):
    return json.dumps(value, ensure_ascii=False)


def header(kind):
    return (f'# yaml-language-server: $schema=https://aka.ms/winget-manifest.{kind}.{SCHEMA}.schema.json\n'
            '# Created by tools/winget_manifest.py\n\n')


def manifests(version, sha256, released):
    url = f'https://github.com/{REPO}/releases/download/v{version}/{setup_name(version)}'
    files = {}
    files[f'{IDENTIFIER}.yaml'] = header('version') + (
        f'PackageIdentifier: {IDENTIFIER}\n'
        f'PackageVersion: {version}\n'
        'DefaultLocale: en-US\n'
        'ManifestType: version\n'
        f'ManifestVersion: {SCHEMA}\n')
    files[f'{IDENTIFIER}.installer.yaml'] = header('installer') + (
        f'PackageIdentifier: {IDENTIFIER}\n'
        f'PackageVersion: {version}\n'
        'InstallerType: inno\n'
        'InstallModes:\n- interactive\n- silent\n- silentWithProgress\n'
        'UpgradeBehavior: install\n'
        'MinimumOSVersion: 10.0.17763.0\n'
        f'ProductCode: {quote(APP_ID + "_is1")}\n'
        + (f'ReleaseDate: {released}\n' if released else '') +
        'AppsAndFeaturesEntries:\n'
        f'- DisplayName: {quote(DISPLAY_NAME.format(version=version))}\n'
        '  Publisher: TaroKit\n'
        f'  DisplayVersion: {quote(version)}\n'
        f'  ProductCode: {quote(APP_ID + "_is1")}\n'
        # PrivilegesRequiredOverridesAllowed=dialog also accepts these switches, and either one skips the dialog.
        # Both scopes are listed so an upgrade keeps an all-users install for all users, not a second per-user copy.
        'Installers:\n'
        '- Architecture: x64\n'
        '  Scope: user\n'
        f'  InstallerUrl: {url}\n'
        f'  InstallerSha256: {sha256.upper()}\n'
        '  InstallerSwitches:\n'
        '    Custom: /CURRENTUSER\n'
        '- Architecture: x64\n'
        '  Scope: machine\n'
        f'  InstallerUrl: {url}\n'
        f'  InstallerSha256: {sha256.upper()}\n'
        '  ElevationRequirement: elevatesSelf\n'
        '  InstallerSwitches:\n'
        '    Custom: /ALLUSERS\n'
        'ManifestType: installer\n'
        f'ManifestVersion: {SCHEMA}\n')
    for index, (locale, text) in enumerate(LOCALES.items()):
        kind = 'defaultLocale' if index == 0 else 'locale'
        page = 'en' if locale == 'en-US' else 'tw'
        body = (
            f'PackageIdentifier: {IDENTIFIER}\n'
            f'PackageVersion: {version}\n'
            f'PackageLocale: {locale}\n'
            'Publisher: TaroKit\n'
            'PublisherUrl: https://tarokit.com/\n'
            f'PublisherSupportUrl: https://github.com/{REPO}/issues\n'
            'Author: TaroKit\n'
            'PackageName: TaroDisk\n'
            f'PackageUrl: https://tarokit.com/{page}/tarodisk/\n'
            'License: GPL-3.0\n'
            f'LicenseUrl: https://github.com/{REPO}/blob/master/LICENSE\n'
            'Copyright: Copyright (c) TaroKit\n'
            f'ShortDescription: {quote(text["ShortDescription"])}\n'
            f'Description: {quote(text["Description"])}\n')
        if index == 0:
            body += 'Moniker: tarodisk\nTags:\n' + ''.join(f'- {tag}\n' for tag in TAGS)
        body += (f'ReleaseNotesUrl: https://github.com/{REPO}/releases/tag/v{version}\n'
                 f'ManifestType: {kind}\n'
                 f'ManifestVersion: {SCHEMA}\n')
        files[f'{IDENTIFIER}.locale.{locale}.yaml'] = header(kind) + body
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('version')
    parser.add_argument('--setup', type=Path, help='local Setup.exe to hash instead of asking GitHub')
    parser.add_argument('--out', type=Path, default=ROOT / 'release' / 'winget')
    args = parser.parse_args()
    if not re.fullmatch(r'\d+\.\d+\.\d+', args.version):
        raise SystemExit('version must look like 0.3.4')
    if args.setup:
        if args.setup.name != setup_name(args.version):
            raise SystemExit(f'expected {setup_name(args.version)}, got {args.setup.name}')
        sha256, released = file_digest(args.setup), datetime.date.today().isoformat()
    else:
        sha256, released = release_digest(args.version)
    folder = args.out / args.version / 'manifests' / 't' / 'TaroKit' / 'TaroDisk' / args.version
    folder.mkdir(parents=True, exist_ok=True)  # OneDrive may hold the folder itself open, so only its files go
    for stale in folder.glob('*.yaml'):
        stale.unlink()
    for name, text in manifests(args.version, sha256, released).items():
        (folder / name).write_text(text, encoding='utf-8', newline='\n')
    print(folder)
    winget = shutil.which('winget')
    if not winget:
        print('winget not found: validate before submitting')
        return 0
    result = subprocess.run([winget, 'validate', '--manifest', str(folder), '--disable-interactivity'],
                            capture_output=True, text=True, encoding='utf-8', errors='replace')
    print(result.stdout.strip() or result.stderr.strip())
    return result.returncode


if __name__ == '__main__':
    sys.exit(main())

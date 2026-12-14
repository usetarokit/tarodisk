"""Generate anonymized, populated screenshots of TaroDisk's window for all 8 locales.

Opens the real app window (the Vue/WebView2 interface and its Tk controller process) once per locale and
captures Dashboard, Quick Clean, Projects, AI Models, Games, Installed Apps and Activity log with made-up
demo data, using an isolated temporary LOCALAPPDATA so real user data, drives and paths never appear.
The controller runs in a spawned process that re-imports this file, so every demo patch below sits at
module level and applies in both processes.

Usage (from the repo root):
    py -3.12 tools/capture_screenshots.py [--out <folder>] [--locales zh-tw,en]

Writes <page>-<locale>.png to --out (default: ../luck/src/software/tarodisk, the website's
screenshot folder) and refreshes the README images in docs/images (zh-tw and en).
The update check is switched off, so nothing is sent to tarokit.com.
"""

import argparse
import ctypes as ct
import json
import os
import shutil
import sys
import tempfile
import time
from ctypes import wintypes as wt
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parents[1]
OUT_DIR = REPO.parent / 'luck' / 'src' / 'software' / 'tarodisk'
DOCS_DIR = REPO / 'docs' / 'images'
sys.path.insert(0, str(REPO))

# Isolate LOCALAPPDATA before importing app/i18n/devpages. The spawned controller process inherits it.
if os.environ.get('TARODISK_SHOTS_ROOT'):
    TMP_ROOT = Path(os.environ['TARODISK_SHOTS_ROOT'])
else:
    TMP_ROOT = Path(tempfile.mkdtemp(prefix='disk_inspector_shots_'))
    os.environ['TARODISK_SHOTS_ROOT'] = str(TMP_ROOT)
os.environ['LOCALAPPDATA'] = str(TMP_ROOT)

import aimodels
import cleaners
import dashboard
import devpages
import apps
import disk_health
import games
import history
import i18n
import projects
import updates
import windows
import app as disk_app
from i18n import t

updates.due = lambda now=None: False  # never contact tarokit.com while taking screenshots


def refuse_real_scan(*args, **kwargs):
    # A demo cache the app does not accept would make a page search this PC and put real paths in a screenshot.
    raise RuntimeError('screenshot run tried to read this PC; update the demo data to the current cache format')


aimodels.find = games.find = apps.find = apps.find_leftovers = projects.find = cleaners.measure = refuse_real_scan
# Saved project folders that do not exist here fall back to this PC's own folders (and user name).
projects.auto_roots = lambda drives: [r'D:\code', r'C:\Users\dev\source\repos']
# Drive letters, volume names and drive health come from this PC otherwise.
windows.drives = lambda: [('C:\\', True), ('D:\\', True)]
windows.volume_label = lambda root: {'C:\\': 'Windows', 'D:\\': 'Data'}.get(root, '')
disk_health.collect = lambda: [
    {'number': 0, 'model': 'NVMe SSD 1TB', 'bus': 'NVMe', 'kind': 'ssd', 'status': 'healthy', 'roots': ['C:\\'],
     'temperature': 41, 'hours': 6240, 'used': 7, 'writes': 38_400_000_000_000, 'errors': 0},
    {'number': 1, 'model': 'NVMe SSD 2TB', 'bus': 'NVMe', 'kind': 'ssd', 'status': 'healthy', 'roots': ['D:\\'],
     'temperature': 38, 'hours': 3110, 'used': 3, 'writes': 21_700_000_000_000, 'errors': 0},
]

GB = 1024 ** 3
MB = 1024 ** 2
NOW = time.time() - 3 * 3600  # caches look recent
DAY = 86400


def make_quick_cache():
    """Realistic anonymized Quick Clean cache covering every target in cleaners.CATALOG."""
    populated = {
        'user_temp': (1.42 * GB, 4120, [r'C:\Users\dev\AppData\Local\Temp']),
        'app_updaters': (2.41 * GB, 9, [r'C:\Users\dev\AppData\Local\example-updater\installer.exe']),
        'windows_temp': (380 * MB, 610, [r'C:\Windows\Temp']),
        'wu_download': (2.15 * GB, 420, [r'C:\Windows\SoftwareDistribution\Download']),
        'delivery_opt': (1.68 * GB, 88, [r'C:\Windows\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache']),
        'user_dumps': (640 * MB, 6, [r'C:\Users\dev\AppData\Local\CrashDumps']),
        'thumbcache': (290 * MB, 34, [r'C:\Users\dev\AppData\Local\Microsoft\Windows\Explorer']),
        'shader_cache': (1.26 * GB, 512, [r'C:\Users\dev\AppData\Local\NVIDIA\DXCache']),
        'recyclebin': (6.84 * GB, 195, [r'C:\$Recycle.Bin']),
        'hiberfil': (12.8 * GB, 1, [r'C:\hiberfil.sys']),
        'chrome': (1.85 * GB, 3840, [r'C:\Users\dev\AppData\Local\Google\Chrome\User Data\Default\Cache']),
        'edge': (620 * MB, 1420, [r'C:\Users\dev\AppData\Local\Microsoft\Edge\User Data\Default\Cache']),
        'npm': (2.94 * GB, 18400, [r'C:\Users\dev\AppData\Local\npm-cache']),
        'pnpm': (4.35 * GB, 29100, [r'C:\Users\dev\AppData\Local\pnpm\store\v3']),
        'pip': (3.12 * GB, 890, [r'C:\Users\dev\AppData\Local\pip\Cache']),
        'uv': (4.86 * GB, 11200, [r'C:\Users\dev\AppData\Local\uv\cache']),
        'nuget_packages': (3.45 * GB, 14600, [r'C:\Users\dev\.nuget\packages']),
        'gradle': (5.20 * GB, 9800, [r'C:\Users\dev\.gradle\caches']),
        'cargo': (2.38 * GB, 7400, [r'C:\Users\dev\.cargo\registry\cache']),
        'go_build': (1.54 * GB, 4200, [r'C:\Users\dev\AppData\Local\go-build']),
        'playwright': (1.92 * GB, 680, [r'C:\Users\dev\AppData\Local\ms-playwright']),
        'vscode': (940 * MB, 2150, [r'C:\Users\dev\AppData\Roaming\Code\Cache']),
        'cursor': (1.18 * GB, 2640, [r'C:\Users\dev\AppData\Roaming\Cursor\Cache']),
        'vscode_workspaces': (780 * MB, 910, [r'C:\Users\dev\AppData\Roaming\Code\User\workspaceStorage']),
        'hf_hub': (38.6 * GB, 142, [r'C:\Users\dev\.cache\huggingface\hub']),
        'hf_xet': (3.75 * GB, 64, [r'C:\Users\dev\.cache\huggingface\xet']),
        'torch': (4.10 * GB, 18, [r'C:\Users\dev\.cache\torch\hub']),
        'ml_compile': (1.35 * GB, 920, [r'C:\Users\dev\.triton\cache']),
        'ollama': (24.4 * GB, 36, [r'C:\Users\dev\.ollama\models']),
        'lmstudio': (16.2 * GB, 12, [r'C:\Users\dev\.lmstudio\models']),
        'chrome_ai': (3.98 * GB, 6, [r'C:\Users\dev\AppData\Local\Google\Chrome\User Data\OptGuideOnDeviceModel']),
        'capability_log': (2 * MB, 1, [r'C:\ProgramData\Microsoft\Windows\CapabilityAccessManager\CapabilityAccessManager.db-wal']),
        'claude_vm': (10.7 * GB, 12, [r'C:\Users\dev\AppData\Roaming\Claude\vm_bundles']),
        'docker': (31.5 * GB, 1, [r'C:\Users\dev\AppData\Local\Docker\wsl\disk\docker_data.vhdx']),
        'wsl': (18.9 * GB, 1, [r'C:\Users\dev\AppData\Local\Packages\CanonicalGroupLimited.Ubuntu\LocalState\ext4.vhdx']),
    }
    measures = {}
    checked = []
    for target in cleaners.CATALOG:
        if target.key in populated:
            size, files, roots = populated[target.key]
            size = int(size)
            tool = target.command[0] if target.command else None
            measures[target.key] = {
                'size': size,
                'files': files,
                'eligible': size,
                'roots': roots,
                'running': [],
                'tool': tool,
            }
            if target.safety == cleaners.SAFE and not target.admin:
                checked.append(target.key)
        else:
            measures[target.key] = {
                'size': 0, 'files': 0, 'eligible': 0, 'roots': [], 'running': [], 'tool': None
            }
    return {'measures': measures, 'checked': checked, 'touched': []}


def make_projects_cache():
    """Realistic anonymized ProjectArtifacts cache translated into the active locale."""
    rows = [
        (r'D:\code\nextjs-storefront\node_modules', 'nextjs-storefront', 'Node.js', t('projects.label.node_modules'), int(1.64 * GB), 48200, 92, 'npm install / pnpm install', True),
        (r'D:\code\comfy-video-tools\.venv', 'comfy-video-tools', 'Python', t('projects.label.venv'), int(4.82 * GB), 31500, 74, 'uv sync / pip install -r requirements.txt', True),
        (r'D:\code\rust-media-indexer\target', 'rust-media-indexer', 'Rust', t('projects.label.cargo'), int(3.95 * GB), 6420, 61, 'cargo build', False),
        (r'D:\code\analytics-dashboard\node_modules', 'analytics-dashboard', 'Node.js', t('projects.label.node_modules'), int(1.18 * GB), 36100, 48, 'npm install / pnpm install', True),
        (r'D:\code\rag-eval-bench\.venv', 'rag-eval-bench', 'Python', t('projects.label.venv'), int(2.74 * GB), 19400, 43, 'uv sync / pip install -r requirements.txt', True),
        (r'D:\code\flutter-companion\build', 'flutter-companion', 'Flutter', t('projects.label.flutter_build'), int(1.42 * GB), 4900, 55, 'flutter build', False),
        (r'D:\code\nextjs-storefront\.next', 'nextjs-storefront', 'Node.js', t('projects.label.next'), int(680 * MB), 2180, 92, 'npm run build / dev', False),
        (r'D:\code\desktop-sync\bin', 'desktop-sync', '.NET', t('projects.label.named_build', name='bin'), int(510 * MB), 890, 38, 'dotnet build', False),
        (r'D:\code\tarokit-web\node_modules', 'tarokit-web', 'Node.js', t('projects.label.node_modules'), int(890 * MB), 24100, 3, 'npm install / pnpm install', True),
        (r'D:\code\agent-sandbox\.venv', 'agent-sandbox', 'Python', t('projects.label.venv'), int(1.96 * GB), 14800, 1, 'uv sync / pip install -r requirements.txt', True),
        (r'D:\code\image-upscaler\__pycache__', 'image-upscaler', 'Python', t('projects.label.pycache'), int(145 * MB), 420, 118, t('projects.rebuild.auto'), False),
    ]
    items = []
    checked = []
    for path, proj, stack, label, size, files, idle, rebuild, heavy in rows:
        items.append({
            'path': path, 'project': proj, 'stack': stack, 'label': label,
            'size': size, 'files': files, 'idle_days': idle, 'rebuild': rebuild, 'heavy': heavy,
        })
        if idle >= 30:
            checked.append(path)
    return {'items': items, 'checked': checked}


def make_aimodels_cache():
    """Realistic anonymized AiModels cache translated into the active locale."""
    cat_model = t('ai.cat_model')
    cat_pre = t('ai.cat_pretrained')
    cat_ds = t('ai.cat_dataset')
    rows = [
        aimodels.Model('Hugging Face', 'black-forest-labs/FLUX.1-dev', cat_model, int(23.8 * GB), NOW - 12 * DAY,
                       r'C:\Users\dev\.cache\huggingface\hub\models--black-forest-labs--FLUX.1-dev', 'recycle', t('ai.note_hf')),
        aimodels.Model('ComfyUI / SD', 'flux1-dev-fp8.safetensors', t('verdict.comfy.diffusion_models'), int(11.9 * GB), NOW - 45 * DAY,
                       r'D:\AI\ComfyUI\models\diffusion_models\flux1-dev-fp8.safetensors', 'recycle',
                       t('ai.note_comfy', root=r'D:\AI\ComfyUI\models'), digest='demo:flux', file_id=[1, 1]),
        aimodels.Model('ComfyUI / SD', 'flux1-dev-fp8.safetensors', t('verdict.comfy.diffusion_models'), int(11.9 * GB), NOW - 18 * DAY,
                       r'D:\AI\StabilityMatrix\Models\DiffusionModels\flux1-dev-fp8.safetensors', 'recycle',
                       t('ai.note_comfy', root=r'D:\AI\StabilityMatrix\Models'),
                       digest='demo:flux', file_id=[1, 2]),
        aimodels.Model('Ollama', 'qwen2.5-coder:32b', cat_model, int(19.8 * GB), NOW - 4 * DAY,
                       r'C:\Users\dev\.ollama\models\manifests\registry.ollama.ai\library\qwen2.5-coder\32b', 'ollama',
                       t('ai.note_ollama', tag='qwen2.5-coder:32b', root=r'C:\Users\dev\.ollama\models'),
                       extra={'tag': 'qwen2.5-coder:32b'}),
        aimodels.Model('LM Studio', 'Meta-Llama-3.1-8B-Instruct-Q6_K.gguf', cat_model, int(6.6 * GB), NOW - 26 * DAY,
                       r'C:\Users\dev\.lmstudio\models\lmstudio-community\Meta-Llama-3.1-8B-Instruct-GGUF\Meta-Llama-3.1-8B-Instruct-Q6_K.gguf',
                       'recycle', t('ai.note_lmstudio')),
        aimodels.Model('ComfyUI / SD', 'sd_xl_base_1.0.safetensors', t('verdict.comfy.checkpoints'), int(6.94 * GB), NOW - 91 * DAY,
                       r'D:\AI\ComfyUI\models\checkpoints\sd_xl_base_1.0.safetensors', 'recycle',
                       t('ai.note_comfy', root=r'D:\AI\ComfyUI\models'), digest='demo:sdxl', file_id=[1, 3]),
        aimodels.Model('ComfyUI / SD', 'sd_xl_base_1.0.safetensors', t('verdict.comfy.checkpoints'), int(6.94 * GB), NOW - 62 * DAY,
                       r'D:\AI\ComfyUI_backup\models\checkpoints\sd_xl_base_1.0.safetensors', 'recycle',
                       t('ai.note_comfy', root=r'D:\AI\ComfyUI_backup\models'),
                       digest='demo:sdxl', file_id=[1, 4]),
        aimodels.Model('Ollama', 'llama3.2:latest', cat_model, int(2.02 * GB), NOW - 8 * DAY,
                       r'C:\Users\dev\.ollama\models\manifests\registry.ollama.ai\library\llama3.2\latest', 'ollama',
                       t('ai.note_ollama', tag='llama3.2:latest', root=r'C:\Users\dev\.ollama\models'),
                       extra={'tag': 'llama3.2:latest'}),
        aimodels.Model('Hugging Face', 'openai/whisper-large-v3', cat_model, int(3.09 * GB), NOW - 33 * DAY,
                       r'C:\Users\dev\.cache\huggingface\hub\models--openai--whisper-large-v3', 'recycle', t('ai.note_hf')),
        aimodels.Model('Hugging Face', 'BAAI/bge-m3', cat_model, int(2.27 * GB), NOW - 21 * DAY,
                       r'C:\Users\dev\.cache\huggingface\hub\models--BAAI--bge-m3', 'recycle', t('ai.note_hf')),
        aimodels.Model('PyTorch Hub', 'sam_vit_h_4b8939.pth', cat_pre, int(2.56 * GB), NOW - 54 * DAY,
                       r'C:\Users\dev\.cache\torch\hub\checkpoints\sam_vit_h_4b8939.pth', 'recycle', t('ai.note_torch')),
        aimodels.Model('Hugging Face', 'wikimedia/wikipedia', cat_ds, int(4.45 * GB), NOW - 40 * DAY,
                       r'C:\Users\dev\.cache\huggingface\hub\datasets--wikimedia--wikipedia', 'recycle', t('ai.note_hf')),
    ]
    return {'version': 2, 'models': [m.to_json() for m in rows]}


def make_games_cache():
    """Realistic anonymized GameLibrary cache across major PC launchers."""
    rows = [
        games.Game('steam', 'Call of Duty', 'D:\\', int(162.3 * GB), NOW - 2 * DAY,
                   r'D:\SteamLibrary\steamapps\common\Call of Duty HQ', appid='1938090'),
        games.Game('steam', 'Black Myth: Wukong', 'D:\\', int(128.6 * GB), NOW - 6 * DAY,
                   r'D:\SteamLibrary\steamapps\common\BlackMythWukong', appid='2358720'),
        games.Game('xbox', 'Forza Horizon 5', 'D:\\', int(138.9 * GB), NOW - 31 * DAY,
                   r'D:\XboxGames\Forza Horizon 5'),
        games.Game('steam', 'Grand Theft Auto V', 'D:\\', int(110.4 * GB), NOW - 12 * DAY,
                   r'D:\SteamLibrary\steamapps\common\Grand Theft Auto V', appid='271590'),
        games.Game('hoyoplay', 'Genshin Impact', 'C:\\', int(104.2 * GB), NOW - 1 * DAY,
                   r'C:\Program Files\HoYoPlay\games\Genshin Impact game'),
        games.Game('battlenet', 'Diablo IV', 'D:\\', int(94.8 * GB), NOW - 27 * DAY,
                   r'D:\Games\Diablo IV'),
        games.Game('steam', 'Cyberpunk 2077', 'D:\\', int(89.5 * GB), NOW - 41 * DAY,
                   r'D:\SteamLibrary\steamapps\common\Cyberpunk 2077', appid='1091500'),
        games.Game('steam', 'Monster Hunter Wilds', 'D:\\', int(78.2 * GB), NOW - 4 * DAY,
                   r'D:\SteamLibrary\steamapps\common\MonsterHunterWilds', appid='2246340'),
        games.Game('hoyoplay', 'Honkai: Star Rail', 'C:\\', int(68.7 * GB), NOW - 3 * DAY,
                   r'C:\Program Files\HoYoPlay\games\Star Rail Games'),
        games.Game('steam', 'Elden Ring', 'D:\\', int(66.3 * GB), NOW - 74 * DAY,
                   r'D:\SteamLibrary\steamapps\common\ELDEN RING', appid='1245620'),
        games.Game('steam', 'Marvel Rivals', 'D:\\', int(62.1 * GB), NOW - 5 * DAY,
                   r'D:\SteamLibrary\steamapps\common\MarvelRivals', appid='2767030'),
        games.Game('riot', 'VALORANT', 'C:\\', int(48.2 * GB), NOW - 2 * DAY,
                   r'C:\Riot Games\VALORANT'),
        games.Game('epic', 'Fortnite', 'C:\\', int(36.2 * GB), NOW - 1 * DAY,
                   r'C:\Program Files\Epic Games\Fortnite'),
        games.Game('steam', 'Counter-Strike 2', 'D:\\', int(33.4 * GB), NOW - 1 * DAY,
                   r'D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive', appid='730'),
    ]
    return [g.to_json() for g in rows]


def make_cleanup_cache():
    return {'kind': 'quick', 'space_delta': {}, 'items': [
        {'target': key, 'status': 'completed', 'bytes': int(size * GB), 'errors': []}
        for key, size in (('npm', 2.9), ('pip', 3.1), ('user_temp', 1.4))]}


def make_apps_cache():
    rows = [
        ('Visual Studio Community 2022', 'Microsoft Corporation', '17.12.3', 14.2, 210, 1, r'C:\Program Files\Microsoft Visual Studio\2022\Community'),
        ('Adobe Premiere Pro 2025', 'Adobe Inc.', '25.1', 9.8, 160, 4, r'C:\Program Files\Adobe\Adobe Premiere Pro 2025'),
        ('Unreal Engine 5.4', 'Epic Games, Inc.', '5.4.4', 48.6, 300, 95, r'D:\Epic Games\UE_5.4'),
        ('Android Studio', 'Google LLC', '2024.2', 4.1, 180, 12, r'C:\Program Files\Android\Android Studio'),
        ('DaVinci Resolve', 'Blackmagic Design', '19.1', 3.6, 120, 140, r'C:\Program Files\Blackmagic Design\DaVinci Resolve'),
        ('Docker Desktop', 'Docker Inc.', '4.36.0', 2.9, 90, 2, r'C:\Program Files\Docker\Docker'),
        ('Blender', 'Blender Foundation', '4.3.2', 1.4, 60, 33, r'C:\Program Files\Blender Foundation\Blender 4.3'),
        ('OBS Studio', 'OBS Project', '31.0.0', 0.62, 75, 8, r'C:\Program Files\obs-studio'),
        ('Microsoft Office', 'Microsoft Corporation', '16.0', 3.2, 400, 0, r'C:\Program Files\Microsoft Office'),
        ('Zoom Workplace', 'Zoom Video Communications', '6.3.0', 0.48, 280, 210, r'C:\Users\dev\AppData\Roaming\Zoom'),
        ('Steam', 'Valve Corporation', '2.10.91', 0.75, 500, 1, r'C:\Program Files (x86)\Steam'),
    ]
    found = []
    for index, (name, publisher, version, size, installed, used, path) in enumerate(rows):
        found.append(apps.App(f'HKLM64\\demo-{index}', name, publisher, version, int(size * GB), 'measured',
                              NOW - installed * DAY, 'date', NOW - used * DAY, 'prefetch', path).to_json())
    return found


def write_history():
    entries = [
        history.from_report('quick', [{'target': key, 'status': 'completed', 'bytes': int(size * GB), 'errors': []}
                                      for key, size in (('npm', 2.9), ('pip', 3.1), ('user_temp', 1.4))],
                            {'C:\\': int(7.4 * GB)}, 18.4, when=NOW - 2 * DAY),
        history.uninstall_entry('Zoom Workplace', '6.2.0', int(0.46 * GB), r'C:\Users\dev\AppData\Roaming\Zoom',
                                when=NOW - 5 * DAY),
        history.from_report('projects', [{'target': path, 'status': 'completed', 'bytes': int(size * GB), 'errors': []}
                                         for path, size in ((r'D:\code\rust-media-indexer\target', 3.95),
                                                            (r'D:\code\flutter-companion\build', 1.42))],
                            {'D:\\': int(5.37 * GB)}, 6.1, when=NOW - 9 * DAY),
        history.from_report('ai', [{'target': r'D:\AI\ComfyUI_backup\models\checkpoints\sd_xl_base_1.0.safetensors',
                                    'status': 'completed', 'bytes': int(6.94 * GB), 'errors': []}],
                            {'D:\\': int(6.94 * GB)}, 2.3, when=NOW - 16 * DAY),
    ]
    history._write(devpages.DATA, entries)


def demo_dashboard():
    """Drive sizes and the space trend come from this PC otherwise, so both are replaced with demo values."""
    dashboard.Dashboard.drives = lambda self: [
        {'root': root, 'total': total * GB, 'free': free * GB, 'ratio': (total - free) / total}
        for root, total, free in (('C:\\', 953, 86), ('D:\\', 1863, 612))]

    def load_trend(self):
        self.trend_key = ('first', 'second', 'third')
        stamps = [int((NOW - days * DAY) * 1e9) for days in (30, 14, 0)]
        self.trend_result = {
            'points': list(zip(stamps, (int(1795 * GB), int(1938 * GB), int(2118 * GB)))),
            'since': stamps[1],
            'growth': [(r'D:\SteamLibrary\steamapps\common', int(128.6 * GB)),
                       (r'C:\Users\dev\.cache\huggingface', int(26.1 * GB)),
                       (r'D:\code\comfy-video-tools\.venv', int(4.8 * GB))],
        }

    dashboard.Dashboard.load_trend = load_trend


demo_dashboard()  # module level: the spawned controller process needs it as well


# Space Overview needs a finished scan: a made-up one of demo drive D:, same size as on the dashboard.
DEMO_DRIVES = {'C:\\': (953, 86), 'D:\\': (1863, 612)}  # GB total, GB free
DEMO_FOLDERS = {  # leaf folder -> (GB, files): only D:, many top-level folders so its map shows many kinds
    'D:\\': [(r'D:\SteamLibrary\steamapps\common', 274.0, 118000), (r'D:\SteamLibrary\steamapps\shadercache', 6.0, 5200), (r'D:\Videos', 168.0, 860),
             (r'D:\Backup', 132.0, 52000), (r'D:\AI\ComfyUI\models', 96.0, 240), (r'D:\AI\ollama', 28.0, 60),
             (r'D:\VirtualBox VMs', 88.0, 40), (r'D:\Photos', 74.0, 26000), (r'D:\Epic Games', 64.0, 31000),
             (r'D:\Projects\Premiere', 58.0, 3400), (r'D:\code', 52.0, 410000), (r'D:\Downloads', 46.0, 1320),
             (r'D:\Archive', 41.0, 7200), (r'D:\Recordings', 37.0, 210), (r'D:\Music', 34.0, 2900),
             (r'D:\Documents', 28.0, 8800), (r'D:\ISO', 22.0, 14)],
}
DEMO_ROOT_FILES = {'D:\\': []}


def demo_drive_metrics(self, path):
    total, free = DEMO_DRIVES.get(path, (0, 0))
    if not total:
        return None, None, None, None
    return total * GB, (total - free) * GB, free * GB, (total - free) / total


def demo_disk_usage(path):
    total, free = DEMO_DRIVES.get(str(path)[:2].upper() + '\\', (0, 0))
    if not total:
        raise OSError('not a demo drive')
    return shutil._ntuple_diskusage(total * GB, (total - free) * GB, free * GB)


disk_app.App.drive_metrics = demo_drive_metrics
# The scope line and drive bars would show this PC's own disks otherwise.
disk_app.shutil = type('DemoShutil', (), {name: staticmethod(value) if callable(value) else value
                                          for name, value in vars(shutil).items() if not name.startswith('__')})
disk_app.shutil.disk_usage = staticmethod(demo_disk_usage)


def make_scan_db(directory):
    """A finished, normalized scan of the demo drives, with the last-scan.json that restores it."""
    import sqlite3
    import engine
    database = directory / 'scan-demo.sqlite'
    database.unlink(missing_ok=True)
    connection = sqlite3.connect(database)
    connection.executescript(engine.SCHEMA)
    connection.execute(f'PRAGMA user_version = {engine.SCHEMA_VERSION}')
    connection.execute("INSERT INTO strings (id, val) VALUES (1, '')")
    sizes, counts, direct = {}, {}, {}
    for drive, leaves in DEMO_FOLDERS.items():
        sizes.setdefault(drive, 0)
        counts.setdefault(drive, 0)
        for leaf, gb, count in leaves:
            parts = leaf.split('\\')
            for depth in range(1, len(parts) + 1):
                folder = drive if depth == 1 else '\\'.join(parts[:depth])
                sizes[folder] = sizes.get(folder, 0) + int(gb * GB)
                counts[folder] = counts.get(folder, 0) + count
            direct[leaf] = [(f'{Path(leaf).name}-{n}.bin', int(gb * GB) // 3 + (int(gb * GB) % 3 if n == 0 else 0))
                            for n in range(3)]
        for name, gb in DEMO_ROOT_FILES[drive]:
            for folder in (drive,):
                sizes[folder] += int(gb * GB)
                counts[folder] += 1
            direct.setdefault(drive, []).append((name, int(gb * GB)))
    ids = {}
    for number, folder in enumerate(sorted(sizes, key=lambda path: (path.count('\\'), path)), start=1):
        ids[folder] = number
        parent = None if folder.endswith(':\\') else (str(Path(folder).parent) if Path(folder).parent.parent != Path(folder).parent
                                                       else str(Path(folder).parent))
        connection.execute('INSERT INTO folders_raw (id, path, parent_id, size, count) VALUES (?, ?, ?, ?, ?)',
                           (number, folder, ids.get(parent), sizes[folder], counts[folder]))
    for index, (folder, files) in enumerate(direct.items()):
        for name, size in files:
            mtime = int((NOW - (index * 37 % 400) * DAY) * 1e9)
            connection.execute(
                'INSERT INTO files_raw (folder_id, name, ext, kind, what_id, advice, reason_id, size, mtime, ctime) '
                "VALUES (?, ?, ?, 'other', 1, ?, 1, ?, ?, ?)",
                (ids[folder], name, Path(name).suffix.lower(), 'green' if 'shadercache' in folder else 'red',
                 size, mtime, mtime))
    connection.commit()
    connection.close()
    total = sum(sizes[drive] for drive in DEMO_FOLDERS)
    files = sum(counts[drive] for drive in DEMO_FOLDERS)
    (directory / 'last-scan.json').write_text(json.dumps({
        'database': database.name, 'count': files, 'total': total, 'skipped': 0,
        'date': int((NOW - 2 * 3600) * 1e9), 'partial': False, 'scope': 'D:\\', 'choice': 'D:\\',
        'folder': None, 'elapsed': 41.6, 'fast': True}), encoding='utf-8')

SHOT_SIZE = (1542, 979)  # physical pixels; the website lays screenshots out at this size
# (controller page, file name stem). Management pages get their first row selected so the detail panel shows.
SHOTS = (
    ('dashboard', 'dashboard'),
    ('overview', 'overview'),
    ('quick', 'quick-clean'),
    ('projects', 'projects'),
    ('ai', 'ai-models'),
    ('games', 'games'),
    ('apps', 'apps'),
    ('history', 'history'),
)
SELECT_ROW = {'projects': 0, 'ai': 1, 'games': 0, 'apps': 0, 'history': 0}


class BITMAPINFOHEADER(ct.Structure):
    _fields_ = [
        ('biSize', wt.DWORD), ('biWidth', wt.LONG), ('biHeight', wt.LONG),
        ('biPlanes', wt.WORD), ('biBitCount', wt.WORD), ('biCompression', wt.DWORD),
        ('biSizeImage', wt.DWORD), ('biXPelsPerMeter', wt.LONG), ('biYPelsPerMeter', wt.LONG),
        ('biClrUsed', wt.DWORD), ('biClrImportant', wt.DWORD),
    ]


class BITMAPINFO(ct.Structure):
    _fields_ = [('bmiHeader', BITMAPINFOHEADER), ('bmiColors', wt.DWORD * 3)]


def print_window(hwnd):
    """The window's pixels via PrintWindow (PW_RENDERFULLCONTENT also renders WebView2's composition)."""
    user32, gdi32 = ct.windll.user32, ct.windll.gdi32
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ct.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    hwnd_dc = user32.GetWindowDC(hwnd)
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old = gdi32.SelectObject(mem_dc, bmp)
    user32.PrintWindow(hwnd, mem_dc, 2)
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ct.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth, bmi.bmiHeader.biHeight = width, -height
    bmi.bmiHeader.biPlanes, bmi.bmiHeader.biBitCount = 1, 32
    buf = ct.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(mem_dc, bmp, 0, height, buf, ct.byref(bmi), 0)
    gdi32.SelectObject(mem_dc, old)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(hwnd, hwnd_dc)
    return Image.frombuffer('RGB', (width, height), buf, 'raw', 'BGRX', 0, 1), rect


DESKTOP_PAD = (69, 60)  # the window sits on a made-up desktop, so dark captures stand apart from a dark page


def desktop_backdrop(size):
    """A soft purple-to-teal wallpaper in TaroDisk's colours: a gradient with two blurred light blobs."""
    from PIL import ImageDraw, ImageFilter
    small = Image.new('RGB', (2, 2))
    small.putdata([(58, 36, 92), (34, 52, 96), (30, 70, 92), (24, 92, 96)])
    base = small.resize(size, Image.BICUBIC)
    glow = Image.new('RGB', size, (0, 0, 0))
    draw = ImageDraw.Draw(glow)
    w, h = size
    draw.ellipse((int(-0.15 * w), int(-0.35 * h), int(0.55 * w), int(0.55 * h)), fill=(150, 96, 210))
    draw.ellipse((int(0.55 * w), int(0.45 * h), int(1.25 * w), int(1.35 * h)), fill=(60, 170, 170))
    glow = glow.filter(ImageFilter.GaussianBlur(w // 6))
    return Image.blend(base, glow, 0.45)


def on_desktop(window_img):
    from PIL import ImageDraw, ImageFilter
    pad_x, pad_y = DESKTOP_PAD
    w, h = window_img.size
    canvas = desktop_backdrop((w + 2 * pad_x, h + 2 * pad_y))
    radius = 14
    mask = Image.new('L', (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=255)
    shadow = Image.new('L', canvas.size, 0)
    ImageDraw.Draw(shadow).rounded_rectangle((pad_x, pad_y + 14, pad_x + w, pad_y + h + 14), radius, fill=150)
    shadow = shadow.filter(ImageFilter.GaussianBlur(26))
    canvas.paste(Image.new('RGB', canvas.size, (6, 4, 12)), (0, 0), shadow)
    canvas.paste(window_img, (pad_x, pad_y), mask)
    return canvas


def capture_window(hwnd, out_path: Path):
    img, rect = print_window(hwnd)
    # A blank capture (all one colour) means PrintWindow missed the web content: grab the screen instead.
    if len(img.resize((32, 20)).getcolors(1024) or ()) < 4:
        from PIL import ImageGrab
        img = ImageGrab.grab((rect.left, rect.top, rect.right, rect.bottom), all_screens=True)
    img = on_desktop(img.convert('RGB'))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format='PNG', optimize=True)
    return img.size


def write_caches_for_locale(locale_code: str):
    i18n.init(locale_code)
    devpages.DATA.mkdir(parents=True, exist_ok=True)
    (devpages.DATA / 'settings.json').write_text(json.dumps(
        {'language': locale_code, 'stale_days': 30, 'appearance': 'dark', 'auto_update': False,
         'project_roots': [r'D:\code', r'C:\Users\dev\source\repos']},
        ensure_ascii=False), encoding='utf-8')
    for name, payload in (('quick', make_quick_cache()), ('projects', make_projects_cache()),
                          ('aimodels', make_aimodels_cache()), ('games', make_games_cache()),
                          ('apps', make_apps_cache()), ('last-cleanup', make_cleanup_cache())):
        (devpages.DATA / f'{name}.json').write_text(json.dumps({'time': NOW, 'data': payload}, ensure_ascii=False),
                                                    encoding='utf-8')
    write_history()
    make_scan_db(devpages.DATA)


def capture_locale(locale_code: str):
    """Runs in its own process (pywebview starts once per process). Returns {stem: (width, height)}."""
    import multiprocessing
    import threading
    import webview
    import web_desktop

    write_caches_for_locale(locale_code)
    assert str(devpages.DATA).startswith(str(TMP_ROOT)), devpages.DATA
    payload = web_desktop.boot_payload(version=disk_app.VERSION, fast_splash=True)
    html = web_desktop.inject_boot_html(i18n.resource_path('frontend', 'dist', 'index.html').read_text(encoding='utf-8'),
                                        payload)
    context = multiprocessing.get_context('spawn')
    parent, child = context.Pipe()
    process = context.Process(target=web_desktop._controller, args=(child, 'dashboard', None, False))
    api = web_desktop.Bridge(parent)
    window = webview.create_window(t('app.title'), html=html, js_api=api, width=1360, height=900,
                                   frameless=True, easy_drag=False,
                                   background_color=web_desktop.initial_background_color('dark'))
    api._bind_window(window, lambda: True)
    results, failure = {}, []

    def until(script, seconds=30):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if window.evaluate_js(script):
                return True
            time.sleep(0.2)
        return False

    def drive():
        try:
            if not until("!!document.querySelector('nav .selected') && !!document.querySelector('.home .driveGrid')", 60):
                raise RuntimeError('the window never showed the dashboard')
            hwnd = int(window.native.Handle.ToInt64())
            user32 = ct.windll.user32
            user32.SetWindowPos(hwnd, 0, 40, 40, *SHOT_SIZE, 0x0040)  # SWP_SHOWWINDOW
            for mode, stem in SHOTS:
                reply = api.request('navigate', {'mode': mode})
                state = reply.get('state') or {}
                rows = (state.get('data') or {}).get('rows') or []
                if mode in SELECT_ROW and len(rows) > SELECT_ROW[mode]:
                    api.request('management.select', {'mode': mode, 'value': rows[SELECT_ROW[mode]]['id']})
                # Requests from here leave the window's own poll seeing "no change", so press the page's
                # button in the window as well: an action always returns the full state, which Vue draws.
                label = json.dumps(t(f'mode.{mode}.title' if mode == 'overview' else 'nav.' + mode))
                window.evaluate_js(f"document.querySelector('aside button[aria-label={label}]').click()")
                if mode == 'dashboard':
                    until("!document.querySelector('.spin')", 15)
                if mode == 'overview' and not until("document.querySelectorAll('.drive-map .map-cell').length > 10", 20):
                    raise RuntimeError('the drive maps never appeared')
                # Wait for the poll to render the page, then for animations and images to settle.
                if not until(f"document.querySelector('header.top h1')?.textContent.trim() === {label}", 15):
                    raise RuntimeError(f'the window did not open {mode}')
                time.sleep(2.5)
                user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0003 | 0x0040)  # topmost, no move/size
                results[stem] = capture_window(hwnd, OUT_DIR / f'{stem}-{locale_code}.png')
                user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0003)
        except Exception as exc:
            import traceback
            failure.append(''.join(traceback.format_exception(exc)))
        finally:
            try:
                api.request('close', {})
            except (EOFError, OSError):
                pass
            process.join(30)
            window.destroy()

    process.start()
    child.close()
    webview.start(drive, gui='edgechromium', private_mode=True, storage_path=str(TMP_ROOT / 'webview'))
    parent.close()
    if process.is_alive():
        process.kill()
    if failure:
        raise RuntimeError(failure[0])
    return results

# README images: (website file, docs/images file)
DOCS_COPIES = (
    ('dashboard-zh-tw.png', 'dashboard-zh-tw.png'),
    ('dashboard-en.png', 'dashboard-en.png'),
    ('overview-zh-tw.png', 'overview-zh-tw.png'),
    ('overview-en.png', 'overview-en.png'),
    ('quick-clean-zh-tw.png', 'quick-clean.png'),
    ('quick-clean-en.png', 'quick-clean-en.png'),
    ('projects-zh-tw.png', 'projects-zh-tw.png'),
    ('projects-en.png', 'projects-en.png'),
    ('ai-models-zh-tw.png', 'ai-models-zh-tw.png'),
    ('ai-models-en.png', 'ai-models-en.png'),
    ('games-zh-tw.png', 'games-zh-tw.png'),
    ('games-en.png', 'games-en.png'),
    ('apps-zh-tw.png', 'apps-zh-tw.png'),
    ('apps-en.png', 'apps-en.png'),
    ('history-zh-tw.png', 'history-zh-tw.png'),
    ('history-en.png', 'history-en.png'),
)


def main():
    global OUT_DIR
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', type=Path, default=OUT_DIR, help='folder for <page>-<locale>.png')
    parser.add_argument('--locales', default='', help='comma-separated locale codes (default: all 8)')
    parser.add_argument('--one', default='', help=argparse.SUPPRESS)  # internal: capture one locale here
    args = parser.parse_args()
    OUT_DIR = args.out
    if args.one:
        try:
            ct.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        print(f'{args.one}: {capture_locale(args.one)}', flush=True)
        return
    try:
        ct.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    locales = [code for code, _ in i18n.SUPPORTED_LOCALES]
    if args.locales:
        wanted = [code.strip() for code in args.locales.split(',') if code.strip()]
        unknown = [code for code in wanted if code not in locales]
        if unknown:
            parser.error(f'unknown locale(s): {", ".join(unknown)}')
        locales = wanted
    import subprocess
    for code in locales:
        # A fresh process per locale: pywebview can start only once, and caches must not leak between locales.
        done = subprocess.run([sys.executable, '-u', __file__, '--one', code, '--out', str(OUT_DIR)])
        if done.returncode:
            raise SystemExit(f'{code}: screenshot run failed ({done.returncode})')
    for source, target in DOCS_COPIES:
        if (OUT_DIR / source).is_file():
            shutil.copyfile(OUT_DIR / source, DOCS_DIR / target)
    shutil.rmtree(TMP_ROOT, ignore_errors=True)


if __name__ == '__main__':
    main()

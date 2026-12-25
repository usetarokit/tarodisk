"""Known Windows, browser, developer-tool and AI caches.

Each target can be measured on its own, without a full disk scan. Automatic
cleanup removes files from a confirmed snapshot and preserves each cache root.
"""

import ctypes as ct
import glob
import heapq
import os
import shutil
import stat
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import native_scanner
import recyclebin
import windows
from i18n import read_settings, t

SAFE, COST, INFO = 'safe', 'cost', 'info'
REPARSE = 0x400
OFFLINE = 0x1000 | 0x40000 | 0x400000
CLOUD_TAG, CLOUD_TAG_MASK = 0x9000001A, 0xFFFF0FFF  # IO_REPARSE_TAG_CLOUD and CLOUD_1..F
NO_WINDOW = 0x08000000
DAY = 86400
BIN_MAX_PATH = 248  # below MAX_PATH, the limit of what the Recycle Bin takes
BIN_PREFIX = 80  # X:\$Recycle.Bin\<user SID>\$RXXXXXX, the folder an item gets inside the bin
LINK = 'link'  # the kind of a link in a snapshot, where files and folders have their S_IFMT
BIN_BATCH = 200  # items handed to Windows per Recycle Bin operation


def safety_label(level):
    return t(f'cleaners.safety.{level}')


def group_label(group):
    return t(f'cleaners.group.{group}')


@dataclass(frozen=True)
class Target:
    key: str
    group: str
    paths: tuple
    safety: str
    command: tuple = ()
    command_only: bool = False
    min_age_days: float = 0
    admin: bool = False
    processes: tuple = ()
    alert_size: int = 0  # bytes; a monitored file above this size signals a known Windows bug

    @property
    def name(self):
        return t(f'cleaners.target.{self.key}.name')

    @property
    def note(self):
        return t(f'cleaners.target.{self.key}.note')

    @property
    def group_label(self):
        return group_label(self.group)

    def method(self, to_bin=False):
        if self.key == 'recyclebin':
            return t('cleaners.method.recyclebin')
        if self.safety == INFO:
            return t('cleaners.method.manual')
        age = t('cleaners.method.age_suffix', days=self.min_age_days) if self.min_age_days else ''
        if self.command_only:
            return t('cleaners.method.manual')
        return t('cleaners.method.bin_contents' if to_bin else 'cleaners.method.delete_contents', age=age)


@dataclass
class Measure:
    size: int = 0
    files: int = 0
    eligible: int = 0
    roots: list = field(default_factory=list)
    running: list = field(default_factory=list)
    tool: str | None = None
    denied: bool = False  # Windows refused to let us read a monitored file


L, R, U, W, P = '%LOCALAPPDATA%', '%APPDATA%', '%USERPROFILE%', '%WINDIR%', '%ProgramData%'
CHROMIUM = ('Cache', 'Code Cache', 'GPUCache', 'DawnGraphiteCache', 'DawnWebGPUCache')
JETBRAINS = ('idea64.exe', 'pycharm64.exe', 'webstorm64.exe', 'rider64.exe', 'clion64.exe',
             'goland64.exe', 'phpstorm64.exe', 'rustrover64.exe', 'datagrip64.exe', 'studio64.exe')


# Shader caches Chromium keeps once for all profiles, directly in User Data.
CHROMIUM_SHARED = ('ShaderCache', 'GrShaderCache', 'GraphiteDawnCache')


def chromium(base):
    return (tuple(rf'{L}\{base}\User Data\*\{name}' for name in CHROMIUM)
            + tuple(rf'{L}\{base}\User Data\{name}' for name in CHROMIUM_SHARED))


def opera(base):
    # Opera keeps its single profile in the folder itself, its cache under Local and the rest under Roaming.
    return tuple(rf'{root}\Opera Software\{base}\{name}' for root in (L, R) for name in CHROMIUM + CHROMIUM_SHARED)


def electron_app(base):
    return tuple(rf'{R}\{base}\{name}' for name in
                 ('Cache', 'CachedData', 'CachedExtensionVSIXs', 'Code Cache', 'GPUCache', 'logs',
                  'DawnGraphiteCache', 'DawnWebGPUCache'))


GROUPS = ('windows', 'browsers', 'office', 'apps', 'pkg', 'ide', 'ai', 'media', 'containers')

CATALOG = (
    # Windows
    Target('user_temp', 'windows', (r'%TEMP%',), SAFE, min_age_days=7),
    Target('windows_temp', 'windows', (rf'{W}\Temp',), SAFE, min_age_days=7, admin=True),
    Target('wu_download', 'windows', (rf'{W}\SoftwareDistribution\Download',), SAFE, min_age_days=10, admin=True),
    # electron-updater keeps each app's last installer here. Only its known files are listed, so other
    # data in a folder that happens to end in -updater is left alone.
    Target('app_updaters', 'windows',
           tuple(rf'{L}\*-updater\{name}' for name in ('installer.exe', 'package.7z', 'current.blockmap', 'pending')),
           SAFE, min_age_days=7),
    Target('delivery_opt', 'windows',
           (rf'{W}\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache',),
           SAFE, command=('powershell', '-NoProfile', '-Command', 'Delete-DeliveryOptimizationCache -Force'),
           command_only=True, admin=True),
    Target('user_dumps', 'windows',
           (rf'{L}\CrashDumps', rf'{L}\Microsoft\Windows\WER\ReportArchive', rf'{L}\Microsoft\Windows\WER\ReportQueue'), SAFE),
    Target('system_dumps', 'windows',
           (rf'{W}\Minidump', rf'{W}\MEMORY.DMP', rf'{W}\LiveKernelReports',
            rf'{P}\Microsoft\Windows\WER\ReportArchive', rf'{P}\Microsoft\Windows\WER\ReportQueue'), SAFE, admin=True),
    Target('thumbcache', 'windows', (rf'{L}\Microsoft\Windows\Explorer\thumbcache_*.db',
                                     rf'{L}\Microsoft\Windows\Explorer\iconcache_*.db'), SAFE),
    Target('shader_cache', 'windows',
           (rf'{L}\D3DSCache', rf'{L}\NVIDIA\DXCache', rf'{L}\NVIDIA\GLCache', rf'{L}\AMD\DxCache',
            rf'{L}\AMD\DxcCache', rf'{L}\AMD\GLCache', rf'{L}\Intel\ShaderCache', rf'{L}\NVIDIA\DXC', rf'{L}Low\NVIDIA\PerDriverVersion\DXCache'), COST),
    # Graphics driver installers NVIDIA App or GeForce Experience downloaded and unpacked, one set per
    # driver version. The installed driver does not use them; they allow reinstalling it offline.
    Target('nvidia_installers', 'windows',
           (rf'{P}\NVIDIA Corporation\NVIDIA App\UpdateFramework\ota-artifacts', rf'{P}\NVIDIA Corporation\Downloader', rf'{P}\NVIDIA\Downloader',
            r'%SystemDrive%\NVIDIA\DisplayDriver'), COST, min_age_days=7, admin=True),
    Target('recyclebin', 'windows', (), COST),
    Target('windows_old', 'windows', (r'%SystemDrive%\Windows.old',), INFO),
    Target('hiberfil', 'windows', (r'%SystemDrive%\hiberfil.sys',), INFO),
    # Normally a few MB; a Windows 11 bug fixed in July 2026 let it grow to hundreds of GB.
    Target('capability_log', 'windows',
           (rf'{P}\Microsoft\Windows\CapabilityAccessManager\CapabilityAccessManager.db-wal',), INFO, admin=True,
           alert_size=1024 ** 3),

    # Browsers
    Target('chrome', 'browsers', chromium(r'Google\Chrome'), SAFE, processes=('chrome.exe',)),
    Target('edge', 'browsers', chromium(r'Microsoft\Edge'), SAFE, processes=('msedge.exe',)),
    Target('brave', 'browsers', chromium(r'BraveSoftware\Brave-Browser'), SAFE, processes=('brave.exe',)),
    Target('firefox', 'browsers', (rf'{L}\Mozilla\Firefox\Profiles\*\cache2',), SAFE, processes=('firefox.exe',)),
    Target('other_browsers', 'browsers',
           opera('Opera Stable') + opera('Opera GX Stable') + chromium('Vivaldi') + chromium(r'Yandex\YandexBrowser')
           + chromium(r'360Chrome\Chrome') + chromium(r'Tencent\QQBrowser'), SAFE,
           processes=('opera.exe', 'vivaldi.exe', 'browser.exe', '360chrome.exe', 'QQBrowser.exe')),

    # Office and Teams
    Target('office_updates', 'office',
           (r'%ProgramFiles%\Microsoft Office\Updates\Download', r'%ProgramFiles(x86)%\Microsoft Office\Updates\Download'),
           SAFE, min_age_days=10, admin=True),
    Target('office_addins', 'office', (rf'{L}\Microsoft\Office\16.0\Wef',), COST,
           processes=('WINWORD.EXE', 'EXCEL.EXE', 'POWERPNT.EXE', 'OUTLOOK.EXE')),
    Target('outlook_attachments', 'office', (rf'{L}\Microsoft\Windows\INetCache\Content.Outlook',), COST,
           processes=('OUTLOOK.EXE',)),
    Target('office_filecache', 'office', (rf'{L}\Microsoft\Office\16.0\OfficeFileCache',), COST,
           processes=('WINWORD.EXE', 'EXCEL.EXE', 'POWERPNT.EXE', 'OUTLOOK.EXE', 'ONENOTE.EXE')),
    Target('teams', 'office',
           (rf'{L}\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams', rf'{R}\Microsoft\Teams\Cache',
            rf'{R}\Microsoft\Teams\Code Cache', rf'{R}\Microsoft\Teams\GPUCache', rf'{R}\Microsoft\Teams\Service Worker\CacheStorage'),
           COST, processes=('ms-teams.exe', 'Teams.exe')),
    Target('outlook_ost', 'office', (rf'{L}\Microsoft\Outlook\*.ost',), INFO),

    # Chat and launcher apps built on Electron or CEF: their web caches only, never messages or logins.
    Target('discord', 'apps', tuple(rf'{R}\discord\{name}' for name in ('Cache', 'Code Cache', 'GPUCache')), SAFE,
           processes=('Discord.exe',)),
    Target('slack', 'apps', tuple(rf'{R}\Slack\{name}' for name in ('Cache', 'Code Cache', 'GPUCache')), SAFE,
           processes=('slack.exe',)),
    Target('epic_web', 'apps', (rf'{L}\EpicGamesLauncher\Saved\webcache*',), SAFE,
           processes=('EpicGamesLauncher.exe',)),

    # Package managers
    Target('npm', 'pkg', (rf'{L}\npm-cache\_cacache', rf'{L}\npm-cache\_npx', rf'{L}\npm-cache\_logs'), SAFE,
           command=('npm', 'cache', 'clean', '--force')),
    Target('yarn', 'pkg', (rf'{L}\Yarn\Cache', rf'{L}\Yarn\Berry\cache'), SAFE, command=('yarn', 'cache', 'clean')),
    Target('pnpm', 'pkg', (rf'{L}\pnpm\store', rf'{L}\pnpm-store'), SAFE, command=('pnpm', 'store', 'prune'), command_only=True),
    Target('bun', 'pkg', (rf'{U}\.bun\install\cache',), SAFE, command=('bun', 'pm', 'cache', 'rm')),
    Target('pip', 'pkg', (rf'{L}\pip\Cache', rf'{L}\pip\cache'), SAFE, command=('pip', 'cache', 'purge')),
    Target('uv', 'pkg', (rf'{L}\uv\cache',), SAFE, command=('uv', 'cache', 'clean')),
    Target('poetry', 'pkg', (rf'{L}\pypoetry\Cache\cache', rf'{L}\pypoetry\Cache\artifacts'), SAFE),
    Target('conda', 'pkg',
           (rf'{U}\anaconda3\pkgs', rf'{U}\miniconda3\pkgs', rf'{U}\miniforge3\pkgs', rf'{U}\mambaforge\pkgs',
            rf'{U}\.conda\pkgs', rf'{P}\anaconda3\pkgs', rf'{P}\miniconda3\pkgs'), SAFE,
           command=('conda', 'clean', '--all', '-y'), command_only=True),
    Target('nuget_http', 'pkg', (rf'{L}\NuGet\v3-cache', rf'{L}\NuGet\plugins-cache', rf'{L}\Temp\NuGetScratch'), SAFE,
           command=('dotnet', 'nuget', 'locals', 'http-cache', '--clear')),
    Target('nuget_packages', 'pkg', (rf'{U}\.nuget\packages',), COST,
           command=('dotnet', 'nuget', 'locals', 'global-packages', '--clear'), processes=('devenv.exe', 'rider64.exe')),
    Target('gradle', 'pkg', (rf'{U}\.gradle\caches', rf'{U}\.gradle\wrapper\dists'), COST,
           processes=('java.exe', 'studio64.exe', 'idea64.exe')),
    Target('maven', 'pkg', (rf'{U}\.m2\repository',), COST),
    Target('cargo', 'pkg', (rf'{U}\.cargo\registry\cache', rf'{U}\.cargo\registry\src', rf'{U}\.cargo\git\checkouts'), SAFE),
    Target('go_build', 'pkg', (rf'{L}\go-build',), SAFE, command=('go', 'clean', '-cache')),
    Target('go_mod', 'pkg', (rf'{U}\go\pkg\mod',), COST, command=('go', 'clean', '-modcache')),
    Target('pub', 'pkg', (rf'{L}\Pub\Cache',), COST, command=('dart', 'pub', 'cache', 'clean', '-f')),
    Target('composer', 'pkg', (rf'{L}\Composer',), SAFE, command=('composer', 'clear-cache')),
    Target('deno', 'pkg', tuple(rf'{L}\deno\{name}' for name in ('remote', 'deps', 'gen', 'npm', 'registries')), SAFE),
    Target('vcpkg', 'pkg', (rf'{L}\vcpkg\archives', rf'{L}\vcpkg\downloads'), SAFE),
    Target('sccache', 'pkg', (rf'{L}\Mozilla\sccache\cache',), SAFE),
    Target('node_gyp', 'pkg', (rf'{L}\node-gyp\Cache', rf'{L}\electron\Cache', rf'{L}\electron-builder\Cache'), SAFE),
    Target('playwright', 'pkg', (rf'{L}\ms-playwright', rf'{U}\.cache\puppeteer', rf'{L}\Cypress\Cache'), COST),

    # IDEs
    Target('vscode', 'ide', electron_app('Code') + electron_app('Code - Insiders'), SAFE,
           processes=('Code.exe', 'Code - Insiders.exe')),
    Target('cursor', 'ide', electron_app('Cursor') + electron_app('Windsurf'), SAFE,
           processes=('Cursor.exe', 'Windsurf.exe')),
    Target('vscode_workspaces', 'ide',
           (rf'{R}\Code\User\workspaceStorage', rf'{R}\Cursor\User\workspaceStorage', rf'{R}\Windsurf\User\workspaceStorage'),
           COST, min_age_days=60, processes=('Code.exe', 'Cursor.exe', 'Windsurf.exe')),
    Target('vs_cache', 'ide',
           (rf'{L}\Microsoft\VisualStudio\*\ComponentModelCache', rf'{L}\Microsoft\VSApplicationInsights',
            rf'{L}\Microsoft\VisualStudio\*\Designer\ShadowCache'), SAFE, processes=('devenv.exe',)),
    Target('vs_packages', 'ide', (rf'{P}\Microsoft\VisualStudio\Packages',), COST, admin=True),
    Target('jetbrains', 'ide', (rf'{L}\JetBrains\*\caches', rf'{L}\JetBrains\*\log',
                                rf'{L}\Google\AndroidStudio*\caches'), SAFE, processes=JETBRAINS),
    Target('android_avd', 'ide', (rf'{U}\.android\avd', rf'{L}\Android\Sdk\system-images'), INFO),

    # AI
    Target('hf_hub', 'ai', (rf'{U}\.cache\huggingface\hub', r'%HF_HOME%\hub'), COST),
    Target('hf_xet', 'ai', (rf'{U}\.cache\huggingface\xet', r'%HF_HOME%\xet'), SAFE),
    Target('torch', 'ai', (rf'{U}\.cache\torch', r'%TORCH_HOME%'), COST),
    Target('ml_compile', 'ai', (rf'{U}\.triton\cache', rf'{R}\NVIDIA\ComputeCache', rf'{L}\NVIDIA\ComputeCache',
                                rf'{L}\torch_extensions', r'%TEMP%\torchinductor_*'), SAFE),
    Target('ollama', 'ai', (rf'{U}\.ollama\models', r'%OLLAMA_MODELS%'), INFO),
    Target('lmstudio', 'ai', (rf'{U}\.lmstudio\models', rf'{U}\.cache\lm-studio\models'), INFO),

    Target('chrome_ai', 'ai', (rf'{L}\Google\Chrome*\User Data\OptGuideOnDeviceModel',), INFO),

    # Video editors. Only the caches: projects and drafts are elsewhere and never listed.
    Target('capcut', 'media', (rf'{L}\CapCut\User Data\Cache', rf'{L}\JianyingPro\User Data\Cache'), COST,
           processes=('CapCut.exe', 'JianyingPro.exe')),

    # Containers
    Target('docker', 'containers',
           (rf'{L}\Docker\wsl\disk\docker_data.vhdx', rf'{L}\Docker\wsl\data\ext4.vhdx', rf'{L}\Docker\wsl\main\ext4.vhdx'), INFO),
    Target('wsl', 'containers', (rf'{L}\Packages\*\LocalState\ext4.vhdx', rf'{L}\wsl\*\ext4.vhdx'), INFO),
    Target('claude_vm', 'containers',
           (rf'{R}\Claude\vm_bundles', rf'{L}\Packages\Claude_*\LocalCache\Roaming\Claude\vm_bundles'), INFO),
)
BY_KEY = {target.key: target for target in CATALOG}


def _system_tool(name):
    """Resolve Windows built-in CLI tools from System32 so PATH entries cannot hijack them."""
    sys_root = os.environ.get('SystemRoot') or os.environ.get('WINDIR') or r'C:\Windows'
    candidates = {
        'powershell': os.path.join(sys_root, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe'),
        'tasklist': os.path.join(sys_root, 'System32', 'tasklist.exe'),
    }
    fixed = candidates.get(name.lower())
    if fixed and os.path.isfile(fixed):
        return fixed
    return shutil.which(name)


def is_admin():
    try:
        return bool(ct.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def relaunch_as_admin(script, args=()):
    shell32 = ct.WinDLL('shell32', use_last_error=True)
    shell32.ShellExecuteW.restype = ct.c_void_p
    shell32.ShellExecuteW.argtypes = (
        wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ct.c_int,
    )
    extra = [str(arg) for arg in args]
    if getattr(sys, 'frozen', False):
        params = subprocess.list2cmdline(extra)
        result = shell32.ShellExecuteW(None, 'runas', sys.executable, params, None, 1)
    else:
        executable = sys_executable()
        params = subprocess.list2cmdline([str(script), *extra])
        result = shell32.ShellExecuteW(None, 'runas', executable, params, None, 1)
    return int(result or 0) > 32


def sys_executable():
    executable = sys.executable
    windowed = os.path.join(os.path.dirname(executable), 'pythonw.exe')
    return windowed if os.path.isfile(windowed) else executable


def running_processes():
    try:
        tool = _system_tool('tasklist') or 'tasklist'
        output = subprocess.run([tool, '/FO', 'CSV', '/NH'], capture_output=True, text=True,
                                timeout=15, creationflags=NO_WINDOW, errors='replace').stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {line.split('","', 1)[0].strip('"').lower() for line in output.splitlines() if line.startswith('"')}


def normal(path):
    return os.path.normcase(os.path.abspath(path))


def within(path, root):
    path, root = normal(path), normal(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def extended(path):
    path = os.path.abspath(path)
    return path if path.startswith('\\\\') else '\\\\?\\' + path


def plain_path(path):
    return path.removeprefix('\\\\?\\')


def cloud_folder(meta):
    """OneDrive and other sync roots carry a cloud reparse tag but are ordinary local folders."""
    attrs = getattr(meta, 'st_file_attributes', 0)
    tag = getattr(meta, 'st_reparse_tag', 0)
    return bool(attrs & REPARSE) and (tag & CLOUD_TAG_MASK) == CLOUD_TAG and not attrs & OFFLINE


def file_age_time(meta):
    """The later of write and creation time. A file just unpacked from an archive keeps an old
    write time but is new on this disk, so it must not count as old."""
    created = getattr(meta, 'st_birthtime', None)
    return max(meta.st_mtime, meta.st_ctime if created is None else created)


def unsafe(meta):
    """Links, mount points and online-only placeholders: never followed, never counted."""
    if cloud_folder(meta):
        return 0
    return getattr(meta, 'st_file_attributes', 0) & (REPARSE | OFFLINE)


def configured_paths(target):
    """Expand catalog paths without consulting the filesystem."""
    for pattern in target.paths:
        expanded = os.path.expandvars(pattern)
        if '%' not in expanded and os.path.isabs(expanded):
            yield expanded


def resolve(target):
    """Existing files or folders for a target, without links and duplicates."""
    found = {}
    for expanded in configured_paths(target):
        for path in glob.glob(expanded) if any(char in expanded for char in '*?[') else [expanded]:
            try:
                meta = os.lstat(path)
            except OSError:
                meta = stat_from_parent(path)
            if meta is None or unsafe(meta):
                continue
            key = normal(path)
            if not any(within(key, other) for other in found):
                found = {other: value for other, value in found.items() if not within(other, key)}
                found[key] = (path, meta)
    return list(found.values())


def stat_from_parent(path):
    # Files such as hiberfil.sys refuse a direct stat but are listed by their folder.
    parent, name = os.path.split(path)
    try:
        with os.scandir(parent) as entries:
            for entry in entries:
                if entry.name.lower() == name.lower():
                    return entry.stat(follow_symlinks=False)
    except OSError:
        pass
    return None


def access_denied(target):
    """True when Windows refuses to show a monitored file, so its size is unknown rather than zero."""
    for path in configured_paths(target):
        try:
            os.lstat(path)
        except PermissionError:
            return True
        except OSError:
            pass
    return False


def walk_files(root, cancel):
    """Yield (path, stat) for regular files below root, never following links."""
    stack = [extended(root)]
    while stack:
        if cancel.is_set():
            return
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        meta = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if unsafe(meta):
                        continue
                    if stat.S_ISDIR(meta.st_mode):
                        stack.append(entry.path)
                    elif stat.S_ISREG(meta.st_mode):
                        yield entry.path, meta
        except OSError:
            continue


@cache
def _shell_api():
    shell32 = ct.WinDLL('shell32', use_last_error=True)
    shell32.SHQueryRecycleBinW.argtypes = (wt.LPCWSTR, ct.c_void_p)
    shell32.SHQueryRecycleBinW.restype = ct.c_long
    shell32.SHEmptyRecycleBinW.argtypes = (wt.HWND, wt.LPCWSTR, wt.DWORD)
    shell32.SHEmptyRecycleBinW.restype = ct.c_long
    return shell32


def recycle_bin_size():
    class Info(ct.Structure):
        _fields_ = [('cbSize', wt.DWORD), ('i64Size', ct.c_longlong), ('i64NumItems', ct.c_longlong)]
    info = Info()
    info.cbSize = ct.sizeof(Info)
    if _shell_api().SHQueryRecycleBinW(None, ct.byref(info)) != 0:
        return 0, 0
    return info.i64Size, info.i64NumItems


def measure(target, cancel, running=frozenset(), excluded=()):
    result = Measure()
    result.running = [name for name in target.processes if name.lower() in running]
    if target.command:
        result.tool = _system_tool(target.command[0])
    if target.key == 'recyclebin':
        result.size, result.files = recycle_bin_size()
        result.eligible = result.size
        result.roots = ['shell:RecycleBinFolder'] if result.size else []
        return result
    result.denied = bool(target.alert_size) and access_denied(target)
    cutoff = time.time() - target.min_age_days * DAY if target.min_age_days else float('inf')
    for path, meta in resolve(target):
        result.roots.append(path)
        if stat.S_ISREG(meta.st_mode):
            items = [(path, meta)]
        else:
            items = walk_files(path, cancel)
        for file_path, file_meta in items:
            if excluded and any(within(plain_path(file_path), root) for root in excluded):
                continue
            result.size += file_meta.st_size
            result.files += 1
            if file_age_time(file_meta) <= cutoff:
                result.eligible += file_meta.st_size
    return result


def measure_batch(targets, cancel, running=frozenset(), excluded=(), on_target=None, *, force_python=False):
    """Measure all targets, delegating directory walks to parallel native Rust when available."""
    out = {}
    targets = list(targets)
    if force_python or native_scanner.find_binary() is None:
        for target in targets:
            if cancel.is_set():
                break
            res = measure(target, cancel, running, excluded)
            out[target.key] = res
            if on_target is not None:
                on_target(target, res)
        return out

    now = time.time()
    by_key = {tgt.key: tgt for tgt in targets}
    rust_tasks = []
    pending_bases = {}

    for target in targets:
        if cancel.is_set():
            break
        if target.key == 'recyclebin':
            res = measure(target, cancel, running, excluded)
            out[target.key] = res
            if on_target is not None:
                on_target(target, res)
            continue

        result = Measure()
        result.running = [name for name in target.processes if name.lower() in running]
        if target.command:
            result.tool = _system_tool(target.command[0])
        result.denied = bool(target.alert_size) and access_denied(target)
        cutoff = now - target.min_age_days * DAY if target.min_age_days else float('inf')
        dir_roots = []
        for path, meta in resolve(target):
            result.roots.append(path)
            if stat.S_ISREG(meta.st_mode):
                if not (excluded and any(within(plain_path(path), root) for root in excluded)):
                    result.size += meta.st_size
                    result.files += 1
                    if file_age_time(meta) <= cutoff:
                        result.eligible += meta.st_size
            else:
                dir_roots.append(path)

        if not dir_roots:
            out[target.key] = result
            if on_target is not None:
                on_target(target, result)
        else:
            pending_bases[target.key] = result
            rust_tasks.append({
                'id': target.key,
                'roots': dir_roots,
                'cutoff_ns': int(cutoff * 1_000_000_000) if target.min_age_days else None,
            })

    if rust_tasks and not cancel.is_set():
        def on_measured(tid, triple):
            target = by_key.get(tid)
            res = pending_bases.get(tid)
            if target is None or res is None:
                return
            d_size, d_files, d_eligible = triple
            res.size += d_size
            res.files += d_files
            res.eligible += d_eligible
            out[tid] = res
            if on_target is not None:
                on_target(target, res)

        native_res = native_scanner.run_measure_dirs(rust_tasks, excluded, cancel, on_measured=on_measured)
        if native_res is None:
            for target in targets:
                if target.key in out or cancel.is_set():
                    continue
                res = measure(target, cancel, running, excluded)
                out[target.key] = res
                if on_target is not None:
                    on_target(target, res)
        elif not cancel.is_set():
            for tid, res in pending_bases.items():
                if tid not in out:
                    out[tid] = res
                    if on_target is not None:
                        on_target(by_key[tid], res)

    return out


def can_clean(target, measured, admin):
    """Return None when the target may be cleaned, otherwise the reason it may not."""
    if target.safety == INFO:
        return t('cleaners.can_clean.info')
    if target.admin and not admin:
        return t('cleaners.can_clean.admin')
    if not measured or (not measured.eligible and target.key != 'recyclebin'):
        return t('cleaners.can_clean.empty')
    if target.key == 'recyclebin' and not measured.size:
        return t('cleaners.can_clean.recycle_empty')
    if target.command_only:
        return t('cleaners.can_clean.manual_scope', cmd=' '.join(target.command))
    return None


@dataclass(frozen=True, slots=True)
class CleanupEntry:
    name: str
    identity: tuple
    children: tuple | None  # None for files


@dataclass(slots=True)
class CleanupPlan:
    target: Target
    roots: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    size: int = 0
    files: int = 0
    recycle_bin: tuple | None = None
    whole: bool = False  # the roots themselves go too, not only what is inside them
    direct: bool = False  # the user chose permanent deletion because the Recycle Bin cannot take it


class FileIDInfo(ct.Structure):
    _fields_ = [('volume', ct.c_ulonglong), ('file_id', ct.c_ubyte * 16)]


def cleanup_identity(path, meta):
    if not meta.st_ino or stat.S_ISLNK(meta.st_mode) or unsafe(meta):
        raise OSError(t('engine.err.skip_item', path=path))
    identity = (meta.st_dev, meta.st_ino, getattr(meta, 'st_birthtime_ns', meta.st_ctime_ns),
                stat.S_IFMT(meta.st_mode))
    if stat.S_ISREG(meta.st_mode):
        identity += (meta.st_size, meta.st_mtime_ns, meta.st_nlink)
    return identity


def link_identity(path, meta):
    """The identity of a junction or symbolic link itself, which is moved with its folder and never followed.
    None for anything else, including a mounted volume."""
    if getattr(meta, 'st_file_attributes', 0) & OFFLINE or not meta.st_ino:
        return None
    if not stat.S_ISLNK(meta.st_mode) and getattr(meta, 'st_reparse_tag', 0) != stat.IO_REPARSE_TAG_MOUNT_POINT:
        return None
    if 'volume{' in os.readlink(extended(path)).lower():
        return None
    return (meta.st_dev, meta.st_ino, getattr(meta, 'st_birthtime_ns', meta.st_ctime_ns), LINK, 0, meta.st_mtime_ns)


@cache
def cleanup_api():
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE)
    kernel.CreateFileW.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = (wt.HANDLE,)
    kernel.CloseHandle.restype = wt.BOOL
    kernel.GetFileInformationByHandleEx.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
    kernel.GetFileInformationByHandleEx.restype = wt.BOOL
    kernel.SetFileInformationByHandle.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
    kernel.SetFileInformationByHandle.restype = wt.BOOL
    return kernel


@contextmanager
def locked_path(path, expected, *, delete=False):
    """Pin a local path without following its final reparse point or sharing write/delete access."""
    kernel = cleanup_api()
    access = (0x10000 if delete else 1) | 0x80  # DELETE or READ_DATA/LIST_DIRECTORY, plus READ_ATTRIBUTES
    flags = 0x00200000 | 0x02000000  # OPEN_REPARSE_POINT | BACKUP_SEMANTICS
    handle = kernel.CreateFileW(extended(path), access, 1, None, 3, flags, None)
    if handle == ct.c_void_p(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        file_id = FileIDInfo()
        if not kernel.GetFileInformationByHandleEx(handle, 18, ct.byref(file_id), ct.sizeof(file_id)):
            raise ct.WinError(ct.get_last_error())
        meta = os.lstat(extended(path))
        if ((file_id.volume, int.from_bytes(file_id.file_id, 'little')) != expected[:2]
                or cleanup_identity(path, meta) != expected):
            raise OSError(t('dialog.err_replaced'))
        yield kernel, handle, meta
    finally:
        kernel.CloseHandle(handle)


def delete_locked(path, identity):
    with locked_path(path, identity, delete=True) as (kernel, handle, meta):
        if getattr(meta, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_READONLY:
            # FileDispositionInfoEx, DELETE | IGNORE_READONLY_ATTRIBUTE. This preserves
            # the attribute of any other hard links to the file.
            info_class, data = 21, wt.DWORD(0x11)
        else:
            info_class, data = 4, ct.c_ubyte(1)  # FileDispositionInfo.DeleteFile
        if not kernel.SetFileInformationByHandle(handle, info_class, ct.byref(data), ct.sizeof(data)):
            raise ct.WinError(ct.get_last_error())
        return meta.st_size


def cleanup_root(path, excluded):
    path = Path(path)
    if not path.is_absolute() or len(path.drive) != 2:
        raise OSError(t('engine.err.need_dir'))
    path = Path(os.path.abspath(path))
    home = Path.home()
    protected = [path.anchor, home, *excluded]
    protected.extend(home / name for name in ('Desktop', 'Documents', 'Downloads', 'Music', 'Pictures', 'Videos'))
    for getter in (windows.downloads_folder, windows.documents_folder):
        try:
            folder = getter()
            if folder:
                protected.append(folder)
        except (AttributeError, OSError, ValueError):
            pass
    for env_name in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial'):
        root = os.environ.get(env_name)
        if root:
            protected.append(root)
            protected.extend(os.path.join(root, name) for name in ('Desktop', 'Documents', 'Downloads', 'Music', 'Pictures', 'Videos'))
    protected.extend(os.environ[key] for key in ('WINDIR', 'LOCALAPPDATA', 'APPDATA', 'ProgramFiles',
                                                 'ProgramFiles(x86)', 'ProgramData') if os.environ.get(key))
    if (any(within(other, path) for other in protected)
            or any(within(path, other) for other in excluded)
            or any(':' in part for part in path.parts[1:])):
        raise OSError(t('engine.err.skip_item', path=path))
    ancestors = []
    for parent in reversed(path.parents):
        meta = os.lstat(extended(parent))
        ancestors.append((parent, cleanup_identity(parent, meta)))
    return path, ancestors


def prepare(target, cancel, excluded=(), *, paths=None):
    """Snapshot the exact paths eligible for cleanup before the user confirms.

    paths replaces the catalog locations with exact files and folders, which are then moved whole."""
    plan = CleanupPlan(target, whole=paths is not None)
    if target.safety == INFO or target.command_only:
        return plan
    if target.key == 'recyclebin':
        plan.recycle_bin = recycle_bin_size()
        plan.size, plan.files = plan.recycle_bin
        return plan
    cutoff = time.time() - target.min_age_days * DAY if target.min_age_days else float('inf')

    def collect(path, meta):
        if cancel.is_set() or any(within(path, folder) for folder in excluded):
            return None
        try:
            link = link_identity(path, meta) if plan.whole else None
            if link:
                plan.files += 1
                return CleanupEntry(path.name, link, None)
            identity = cleanup_identity(path, meta)
            if stat.S_ISREG(meta.st_mode):
                if file_age_time(meta) > cutoff:
                    return None
                plan.size += meta.st_size
                plan.files += 1
                return CleanupEntry(path.name, identity, None)
            if stat.S_ISDIR(meta.st_mode):
                children = []
                with locked_path(path, identity), os.scandir(extended(path)) as entries:
                    for entry in entries:
                        if cancel.is_set():
                            break
                        child = path / entry.name
                        try:
                            item = collect(child, os.lstat(extended(child)))
                        except OSError as error:
                            plan.errors.append(f'{child} · {error}')
                            continue
                        if item is not None:
                            children.append(item)
                return CleanupEntry(path.name, identity, tuple(children))
        except OSError as error:
            plan.errors.append(f'{path} · {error}')
        return None

    for resolved in paths if paths is not None else [path for path, _ in resolve(target)]:
        if cancel.is_set():
            break
        try:
            path, ancestors = cleanup_root(resolved, excluded)
            with ExitStack() as stack:
                for parent, identity in ancestors:
                    stack.enter_context(locked_path(parent, identity))
                root = collect(path, os.lstat(extended(path)))
            if root is not None:
                plan.roots.append((path, ancestors, root))
        except OSError as error:
            plan.errors.append(f'{resolved} · {error}')
    return plan


def largest_files(plan, limit):
    """The biggest files a plan would delete, as (size, path), largest first."""
    def walk():
        stack = [(path, item) for path, _, item in plan.roots]
        while stack:
            path, item = stack.pop()
            if item.children is None:
                yield item.identity[4], str(path)  # cleanup_identity stores the size fifth for files
            else:
                stack.extend((path / child.name, child) for child in item.children)
    return heapq.nlargest(limit, walk())


def to_bin_setting():
    """Whether caches go to the Recycle Bin (the default) instead of being deleted at once."""
    return read_settings().get('cache_to_bin', True) is not False


def entry_size(item):
    return item.identity[4] if item.children is None else sum(map(entry_size, item.children))


def entry_files(item):
    return 1 if item.children is None else sum(map(entry_files, item.children))


def bin_shortfall(plans):
    """Keys of plans the Recycle Bin has no room for, filling it in order. Those are never moved."""
    left, short = {}, set()
    emptied = any(plan.recycle_bin is not None for plan in plans)
    for plan in plans:
        for path, _, item in plan.roots:
            drive = windows.volume_root(path)
            if drive not in left:
                free = recyclebin.room(drive) if drive else 0
                if emptied and drive:  # the bin is emptied first, so its present contents do not count
                    free = int((recyclebin.capacity(drive) or 0) * recyclebin.MARGIN)
                left[drive] = free
            size = entry_size(item)
            if size > left[drive]:
                short.add(plan.target.key)
            else:
                left[drive] -= size
    return short


def bin_problem(plan):
    """Why the Recycle Bin does not take a plan: it is off or unreadable on that drive, or too full."""
    drives = {windows.volume_root(path) for path, _, _ in plan.roots}
    return t('cleaners.err.bin_full' if all(map(recyclebin.usable, drives)) else 'cleaners.err.bin_off')


def keep_to_bin_room(plans, short=None):
    """Empty the plans that do not fit in the Recycle Bin, so the confirmation shows they are left alone."""
    short = bin_shortfall(plans) if short is None else short
    for plan in plans:
        if plan.target.key in short:
            problem = bin_problem(plan)
            plan.roots.clear()
            plan.size = plan.files = 0
            plan.errors.insert(0, problem)


def _unchanged(path, item):
    """True when path still holds exactly the confirmed snapshot, so it can be moved as one piece."""
    try:
        found = link_identity if item.identity[3] == LINK else cleanup_identity
        if found(path, os.lstat(extended(path))) != item.identity:
            return False
        if item.children is None:
            return True
        with os.scandir(extended(path)) as entries:
            names = {entry.name for entry in entries}
    except OSError:
        return False
    return (names == {child.name for child in item.children}
            and all(_unchanged(path / child.name, child) for child in item.children))


def _fits_bin_path(path, item):
    """False when a name inside is too long for the Recycle Bin. Windows would then offer to delete the
    item for good, with Yes as the default answer, so such an item must never be handed over."""
    def longest(item):
        return max((1 + len(child.name) + longest(child) for child in item.children or ()), default=0)
    inside = longest(item)
    return len(str(path)) + inside < BIN_MAX_PATH and BIN_PREFIX + inside < BIN_MAX_PATH


def _recycle(plan, cancel, progress, hwnd):
    """Move a confirmed snapshot to the Recycle Bin. Whole folders go as one item when nothing in
    them changed; otherwise only their confirmed files do."""
    moved = count = 0
    errors = list(plan.errors)

    def split(path, item):
        """The pieces of a folder to move, after checking each one against the snapshot."""
        pieces = []
        try:
            if cleanup_identity(path, os.lstat(extended(path))) != item.identity:
                raise OSError(t('dialog.err_replaced'))
            for child in item.children:
                if cancel.is_set():
                    break
                place = path / child.name
                if _unchanged(place, child):
                    if _fits_bin_path(place, child):
                        pieces.append((place, child))
                    elif child.children:
                        pieces.extend(split(place, child))
                    else:
                        errors.append(t('cleaners.err.bin_path', path=place))
                elif child.children is None:
                    errors.append(f"{place} · {t('dialog.err_replaced')}")
                else:
                    pieces.extend(split(place, child))
        except OSError as error:
            errors.append(f'{path} · {error}')
        return pieces

    for path, ancestors, root in plan.roots:
        if cancel.is_set():
            break
        try:
            drive = windows.volume_root(path)
            if not drive or entry_size(root) > recyclebin.room(drive):
                raise OSError(bin_problem(plan))
            with ExitStack() as stack:
                for parent, identity in ancestors:
                    stack.enter_context(locked_path(parent, identity))
                if plan.whole and _fits_bin_path(path, root) and _unchanged(path, root):
                    pieces = [(path, root)]
                elif root.children is not None:
                    pieces = split(path, root)
                elif not _fits_bin_path(path, root):
                    raise OSError(t('cleaners.err.bin_path', path=path))
                elif _unchanged(path, root):
                    pieces = [(path, root)]
                else:
                    raise OSError(t('dialog.err_replaced'))
                while pieces and not cancel.is_set():
                    batch, pieces = pieces[:BIN_BATCH], pieces[BIN_BATCH:]
                    recyclebin.send([str(place) for place, _ in batch], hwnd)
                    for place, item in batch:
                        if not os.path.lexists(extended(place)):
                            moved += entry_size(item)
                            count += entry_files(item)
                        elif item.children:  # something inside is in use: move the rest of it
                            pieces.extend(split(place, item))
                        elif item.children is None:
                            errors.append(t('cleaners.err.in_use', path=place))
                    progress(str(batch[-1][0]), moved)
        except OSError as error:
            errors.append(f'{path} · {error}')
    return moved, count, errors


def clean(plan, cancel, progress, hwnd=None, *, to_bin=False):
    """Execute only the items in a confirmed snapshot. to_bin moves them to the Recycle Bin, and the
    first number returned is then the size moved: the space is free once the user empties the bin."""
    if to_bin and not plan.direct and plan.recycle_bin is None and not cancel.is_set():
        return _recycle(plan, cancel, progress, hwnd)
    freed = count = 0
    errors = list(plan.errors)
    if cancel.is_set():
        return freed, count, errors
    if plan.recycle_bin is not None:
        before, items = plan.recycle_bin
        if recycle_bin_size() != plan.recycle_bin:
            errors.append(t('dialog.err_replaced'))
        elif items:
            # Windows shows the final confirmation for its managed, all-volumes bin.
            code = _shell_api().SHEmptyRecycleBinW(hwnd, None, 0)
            if code:
                errors.append(t('cleaners.err.recycle_win', code=code & 0xffffffff))
            after, remaining = recycle_bin_size()
            return max(0, before - after), max(0, items - remaining), errors
        return freed, count, errors

    def remove(path, item, *, root=False):
        nonlocal freed, count
        if cancel.is_set():
            return
        try:
            if item.children is None:
                freed += delete_locked(path, item.identity)
                count += 1
                if count % 200 == 0:
                    progress(str(path), freed)
                return
            with locked_path(path, item.identity):
                for child in item.children:
                    if cancel.is_set():
                        return
                    remove(path / child.name, child)
            if not root and not cancel.is_set():
                try:
                    delete_locked(path, item.identity)
                except OSError as error:
                    if getattr(error, 'winerror', None) != 145:  # A directory with remaining items stays in place.
                        raise
        except OSError as error:
            errors.append(f'{path} · {error}')

    for path, ancestors, root in plan.roots:
        if cancel.is_set():
            break
        try:
            with ExitStack() as stack:
                for parent, identity in ancestors:
                    stack.enter_context(locked_path(parent, identity))
                remove(path, root, root=True)
        except OSError as error:
            errors.append(f'{path} · {error}')
    return freed, count, errors

"""Installed desktop programs: what Windows lists in Installed apps, with measured sizes and last use.

Nothing here deletes anything. Uninstalling runs the program's own uninstaller, as Windows Settings does,
after the page has asked. Data comes from the Uninstall registry keys; sizes come from measuring each
program's folder because the sizes programs register are often missing or wrong. Last use comes from the
Start menu and taskbar launch record and, when the app runs as administrator, from Windows Prefetch.
The last-access time of program files is not used: antivirus scans and duplicate checks touch it, so
every program would look recently used.
"""

import ctypes
import ctypes.wintypes as wt
import os
import re
import stat
import time
import winreg
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

import engine
from cleaners import extended, unsafe

ROOTS = (
    ('HKLM64', winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', winreg.KEY_WOW64_64KEY),
    ('HKLM32', winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', winreg.KEY_WOW64_32KEY),
    ('HKCU', winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Uninstall', 0),
)
ROOT_BY_LABEL = {label: (hive, sub, flag) for label, hive, sub, flag in ROOTS}
UPDATE_TYPES = frozenset(('update', 'hotfix', 'security update', 'service pack'))
JUMPLIST = r'Software\Microsoft\Windows\CurrentVersion\Search\JumplistData'
PREFETCH = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Prefetch')
EXE_DEPTH = 3  # program .exe files are looked for this many folders below the program folder
LARGE = 1024 ** 3
RECENT_DAYS = 30
UNUSED_DAYS = 90
FILETIME_EPOCH = 116444736000000000


@dataclass
class App:
    key: str            # registry root label and subkey name, e.g. 'HKLM64\\{GUID}'
    name: str
    publisher: str
    version: str
    size: int           # bytes; 0 when unknown or held by another entry
    size_source: str    # 'measured', 'estimated', 'game', 'shared' or ''
    installed: float    # epoch seconds; 0 when unknown
    installed_source: str  # 'date' (InstallDate) or 'key' (the registry key last changed then)
    last_used: float    # epoch seconds; 0 when no record was found
    used_source: str    # 'prefetch', 'jumplist' or ''
    path: str           # program folder, or '' when Windows does not say where it is
    shared_with: str = ''  # name of the entry whose size includes this one's folder
    game: bool = False  # the Games page lists this program

    def to_json(self):
        return asdict(self)


def normal(path):
    return os.path.normcase(os.path.normpath(path)).rstrip('\\') if path else ''


def inside(path, root):
    """True when normalised path is root or below it."""
    return path == root or path.startswith(root + '\\')


def filetime(value):
    return (value - FILETIME_EPOCH) / 1e7 if value and value > FILETIME_EPOCH else 0.0


# ---- reading the registry ----

def _value(key, name):
    try:
        return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def _text(key, name):
    value = _value(key, name)
    return str(value).strip() if value is not None else ''


def read_entries():
    """Yield one dict per Uninstall subkey, with the values this module uses."""
    for label, hive, sub, flag in ROOTS:
        try:
            root = winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | flag)
        except OSError:
            continue
        with root:
            index = 0
            while True:
                try:
                    name = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(root, name) as item:
                        yield {
                            'key': f'{label}\\{name}',
                            'name': _text(item, 'DisplayName'),
                            'publisher': _text(item, 'Publisher'),
                            'version': _text(item, 'DisplayVersion'),
                            'location': _text(item, 'InstallLocation'),
                            'icon': _text(item, 'DisplayIcon'),
                            'uninstall': _text(item, 'UninstallString'),
                            'install_date': _text(item, 'InstallDate'),
                            'estimated': _value(item, 'EstimatedSize'),
                            'system': _value(item, 'SystemComponent'),
                            'parent': _text(item, 'ParentKeyName'),
                            'release': _text(item, 'ReleaseType'),
                            'changed': filetime(winreg.QueryInfoKey(item)[2]),
                        }
                except OSError:
                    continue


def listed(entry):
    """Whether Windows Installed apps would show this entry."""
    if not entry['name'] or not entry['uninstall'] or entry['parent']:
        return False
    if entry['system'] == 1:
        return False
    return entry['release'].lower() not in UPDATE_TYPES


def install_time(entry):
    """(epoch, source): InstallDate when it is a real YYYYMMDD date, else when the registry key last changed."""
    value = re.sub(r'\D', '', entry.get('install_date') or '')
    if len(value) == 8:
        try:
            return time.mktime(time.strptime(value, '%Y%m%d')), 'date'
        except (ValueError, OverflowError):
            pass
    changed = entry.get('changed') or 0
    return (changed, 'key') if changed else (0.0, '')


def command_file(command):
    """The program a command line starts: the quoted part, or everything up to the first '.exe'."""
    command = (command or '').strip()
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 0 else command[1:]
    match = re.match(r'(.+?\.exe)(?=\s|$|,)', command, re.IGNORECASE)
    return match.group(1) if match else command.split(' ')[0] if command else ''


def split_command(command):
    """(file, parameters) for ShellExecute."""
    command = (command or '').strip()
    file = command_file(command)
    if command.startswith('"'):
        rest = command[len(file) + 2:]
    else:
        rest = command[len(file):]
    return file, rest.strip()


def _env(name, default=''):
    return normal(os.environ.get(name, default))


def blocked_folders():
    """Folders that hold many programs or Windows itself: never treated as one program's folder."""
    home = normal(os.path.expanduser('~'))
    local = _env('LOCALAPPDATA')
    roaming = _env('APPDATA')
    exact = {home, local, roaming, _env('ProgramData'), _env('ProgramFiles'), _env('ProgramFiles(x86)'),
             _env('ProgramW6432'), _env('CommonProgramFiles'), _env('CommonProgramFiles(x86)'),
             _env('CommonProgramW6432'), _env('PUBLIC'), _env('ALLUSERSPROFILE')}
    if local:
        exact.add(normal(os.path.join(local, 'Programs')))
        exact.add(normal(os.path.join(local, 'Temp')))
    exact.discard('')
    below = {_env('WINDIR', r'C:\Windows'), _env('TEMP')}
    below.discard('')
    return exact, below


def acceptable(folder, blocked=None):
    """A folder that is plausibly one program's own: not a drive root, Windows, an installer cache or a shared root."""
    if not folder:
        return False
    norm = normal(folder)
    if len(norm) <= 3:  # drive root
        return False
    exact, below = blocked or blocked_folders()
    if norm in exact or any(inside(norm, root) for root in below):
        return False
    lowered = norm + '\\'
    return '\\package cache\\' not in lowered and '\\installer\\' not in lowered and '\\installshield installation information\\' not in lowered


def resolve_folder(entry, blocked=None, isdir=os.path.isdir):
    """The program's folder: InstallLocation, else the folder of its icon or uninstaller. '' when none fits."""
    location = entry['location'].strip().strip('"')
    if location and acceptable(location, blocked) and isdir(location):
        return os.path.normpath(location)
    for field in ('icon', 'uninstall'):
        target = command_file(entry[field].split(',')[0] if field == 'icon' and not entry[field].startswith('"')
                              else entry[field])
        if not target or not os.path.isabs(target):
            continue
        folder = os.path.dirname(target)
        if acceptable(folder, blocked) and isdir(folder):
            return os.path.normpath(folder)
    return ''


# ---- last use ----

class _KnownFolder:
    """Expands the known-folder GUIDs Windows writes at the start of launch-record paths."""

    def __init__(self):
        self.cache = {}

    def __call__(self, text):
        if text in self.cache:
            return self.cache[text]
        path = ''
        try:
            import uuid
            raw = uuid.UUID(text.strip('{}')).bytes_le
            buffer = ctypes.create_string_buffer(raw, 16)
            out = ctypes.c_wchar_p()
            shell32 = ctypes.windll.shell32
            shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wt.DWORD, wt.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
            if shell32.SHGetKnownFolderPath(buffer, 0, None, ctypes.byref(out)) == 0:
                path = out.value or ''
            ctypes.windll.ole32.CoTaskMemFree(out)
        except (ValueError, OSError, AttributeError):
            path = ''
        self.cache[text] = path
        return path


def launch_record():
    """{normalised exe path: epoch} from the Start menu and taskbar launch record (JumplistData)."""
    found = {}
    expand = _KnownFolder()
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, JUMPLIST)
    except OSError:
        return found
    with key:
        index = 0
        while True:
            try:
                name, value, _ = winreg.EnumValue(key, index)
            except OSError:
                break
            index += 1
            if not isinstance(value, int) or not name.lower().endswith('.exe'):
                continue
            if name.startswith('{'):
                guid, _, rest = name.partition('}\\')
                base = expand(guid + '}')
                if not base:
                    continue
                name = os.path.join(base, rest)
            if os.path.isabs(name):
                when = filetime(value)
                path = normal(name)
                found[path] = max(found.get(path, 0), when)
    return found


def prefetch_record(folder=PREFETCH):
    """{exe name in lower case: epoch of its last run}. Empty unless the app runs as administrator."""
    found = {}
    try:
        entries = os.scandir(folder)
    except OSError:
        return found
    with entries:
        for entry in entries:
            name = entry.name.lower()
            if not name.endswith('.pf') or '.exe-' not in name:
                continue
            exe = name[:name.rindex('.exe-') + 4]
            try:
                when = entry.stat().st_mtime
            except OSError:
                continue
            found[exe] = max(found.get(exe, 0), when)
    return found


def last_use(folder, exes, launches, prefetch):
    """(epoch, source) of the newest recorded run of any .exe in the program's folder."""
    best, source = 0.0, ''
    if prefetch:
        for exe in exes:
            when = prefetch.get(exe, 0)
            if when > best:
                best, source = when, 'prefetch'
    root = normal(folder)
    if root:
        for path, when in launches.items():
            if when > best and inside(path, root):
                best, source = when, 'jumplist'
    return best, source


# ---- measuring ----

def measure(folder, skip, cancel):
    """(bytes, exe names) of folder, leaving out the folders in skip (other programs' and games' folders)."""
    size = 0
    exes = set()
    base_depth = folder.rstrip('\\').count('\\')
    stack = [folder]
    while stack and not cancel.is_set():
        current = stack.pop()
        try:
            entries = os.scandir(extended(current))
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    meta = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if unsafe(meta):
                    continue
                path = os.path.join(current, entry.name)
                if stat.S_ISDIR(meta.st_mode):
                    if normal(path) not in skip:
                        stack.append(path)
                else:
                    size += meta.st_size
                    if entry.name.lower().endswith('.exe') and path.count('\\') - base_depth <= EXE_DEPTH:
                        exes.add(entry.name.lower())
    return size, exes


def _game_key(name):
    return re.sub(r'[\s\W_]+', '', (name or '').casefold())


def find(drives, cancel, emit, progress, *, games_found=(), game_names=None, admin=False, entries=None,
         isdir=os.path.isdir):
    """List installed programs, sorted by size. games_found holds the Games page's results to avoid counting twice.

    progress receives ('reading'|'measuring'|'usage', done, total) tuples; emit receives each App.
    """
    progress(('reading', 0, 0))
    rows = list(read_entries() if entries is None else entries)
    blocked = blocked_folders()
    seen = set()
    picked = []
    for entry in rows:
        if cancel.is_set():
            return []
        if not listed(entry):
            continue
        ident = (entry['name'].casefold(), entry['version'].casefold())
        if ident in seen:  # the same program registered for 32- and 64-bit
            continue
        seen.add(ident)
        picked.append(entry)

    games_by_name = {}
    game_paths = []
    for game in games_found:
        names = game_names(game) if game_names else {getattr(game, 'name', '')}
        for name in names:
            if len(_game_key(name)) >= 2:
                games_by_name.setdefault(_game_key(name), game)
        if getattr(game, 'path', ''):
            game_paths.append((normal(game.path), game))

    apps = []
    folders = {}
    for entry in picked:
        when, when_source = install_time(entry)
        folder = resolve_folder(entry, blocked, isdir)
        app = App(entry['key'], entry['name'], entry['publisher'], entry['version'], 0, '', when, when_source,
                  0.0, '', folder)
        game = games_by_name.get(_game_key(entry['name']))
        if game is None and folder:
            norm = normal(folder)
            game = next((g for path, g in game_paths if inside(norm, path)), None)
        if game is not None:
            app.game = True
            app.size, app.size_source = int(getattr(game, 'size', 0) or 0), 'game'
            app.path = getattr(game, 'path', '') or folder
        elif folder:
            folders.setdefault(normal(folder), []).append(app)
        else:
            estimated = entry['estimated']
            if isinstance(estimated, int) and estimated > 0:
                app.size, app.size_source = estimated * 1024, 'estimated'
        apps.append(app)

    # Several entries can name one folder (a launcher and the games it installed): one of them holds the size.
    holders = {}
    for norm, owners in folders.items():
        tail = os.path.basename(norm)
        holder = next((app for app in owners if _game_key(app.name) == _game_key(tail)), owners[0])
        holders[norm] = holder
        for app in owners:
            if app is not holder:
                app.size_source, app.shared_with = 'shared', holder.name

    unique = sorted(holders)
    skip_all = set(unique) | {path for path, _ in game_paths}
    launches = launch_record()
    prefetch = prefetch_record() if admin else {}
    exes_by_folder = {}
    total = len(unique)
    done = [0]
    progress(('measuring', 0, total))

    def work(norm):
        holder = holders[norm]
        skip = {path for path in skip_all if path != norm and inside(path, norm)}
        result = measure(holder.path, skip, cancel)
        done[0] += 1
        progress(('measuring', done[0], total))
        return norm, result

    sample = drives[0] if drives else (holders[unique[0]].path if unique else '')
    workers = min(4, max(2, engine.scan_worker_count(sample))) if len(unique) > 1 and sample else 1
    if workers <= 1:
        results = [work(norm) for norm in unique if not cancel.is_set()]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(work, unique))
    for norm, (size, exes) in results:
        holder = holders[norm]
        holder.size, holder.size_source = size, 'measured'
        exes_by_folder[norm] = exes

    progress(('usage', 0, 0))
    for app in apps:
        if app.path:
            norm = normal(app.path)
            app.last_used, app.used_source = last_use(app.path, exes_by_folder.get(norm, ()), launches, prefetch)
    apps.sort(key=lambda app: app.size, reverse=True)
    if not cancel.is_set():
        for app in apps:
            emit(app)
    return apps


# ---- filters (stable codes; the page turns them into text) ----

FILTERS = ('all', 'large', 'recent', 'unused')


def matches(app, code, now=None):
    now = now or time.time()
    if code == 'large':
        return app.size >= LARGE
    if code == 'recent':
        return bool(app.installed) and now - app.installed <= RECENT_DAYS * 86400
    if code == 'unused':
        return bool(app.last_used) and now - app.last_used > UNUSED_DAYS * 86400
    return True


# ---- uninstalling ----

def uninstall_command(key):
    """The current UninstallString of an entry, or '' when the entry is gone."""
    label, _, name = key.partition('\\')
    if label not in ROOT_BY_LABEL or not name:
        return ''
    hive, sub, flag = ROOT_BY_LABEL[label]
    try:
        with winreg.OpenKey(hive, f'{sub}\\{name}', 0, winreg.KEY_READ | flag) as item:
            return _text(item, 'UninstallString')
    except OSError:
        return ''


def still_installed(key):
    return bool(uninstall_command(key))


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [('cbSize', wt.DWORD), ('fMask', ctypes.c_ulong), ('hwnd', wt.HWND), ('lpVerb', wt.LPCWSTR),
                ('lpFile', wt.LPCWSTR), ('lpParameters', wt.LPCWSTR), ('lpDirectory', wt.LPCWSTR),
                ('nShow', ctypes.c_int), ('hInstApp', wt.HINSTANCE), ('lpIDList', ctypes.c_void_p),
                ('lpClass', wt.LPCWSTR), ('hkeyClass', wt.HKEY), ('dwHotKey', wt.DWORD),
                ('hIconOrMonitor', wt.HANDLE), ('hProcess', wt.HANDLE)]


ERROR_CANCELLED = 1223


def launch(command, hwnd=None):
    """Start an uninstaller the way Explorer would, so it can ask for administrator rights itself.

    Returns None when it started, 'cancelled' when the person declined the Windows prompt, 'missing' when its
    file is gone and 'failed' otherwise.
    """
    file, parameters = split_command(command)
    if not file:
        return 'missing'
    if os.path.isabs(file) and not os.path.isfile(file):
        return 'missing'
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000400  # SEE_MASK_FLAG_NO_UI: report errors here instead of in a Windows box
    info.hwnd = hwnd
    info.lpVerb = 'open'
    info.lpFile = file
    info.lpParameters = parameters or None
    info.nShow = 1
    shell32 = ctypes.WinDLL('shell32', use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wt.BOOL
    if shell32.ShellExecuteExW(ctypes.byref(info)):
        return None
    error = ctypes.get_last_error()
    return 'cancelled' if error == ERROR_CANCELLED else 'failed'

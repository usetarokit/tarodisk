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
    """The program a command line starts: the quoted part, or everything up to the first executable suffix."""
    command = os.path.expandvars((command or '').strip())
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 0 else command[1:]
    match = re.match(r'(.+?\.(?:exe|bat|cmd|msi|msc))(?=\s|$|,)', command, re.IGNORECASE)
    return match.group(1) if match else command.split(' ')[0] if command else ''


def split_command(command):
    """(file, parameters) for ShellExecute."""
    command = os.path.expandvars((command or '').strip())
    file = command_file(command)
    if command.startswith('"'):
        rest = command[len(file) + 2:]
    else:
        rest = command[len(file):]
    return file, rest.strip()


def _env(name, default=''):
    return normal(os.environ.get(name, default))


PERSONAL_FOLDERS = ('Desktop', 'Documents', 'Downloads', 'Music', 'Pictures', 'Videos', 'OneDrive')


def personal_folders():
    """The user's own folders, including ones moved to another drive or into OneDrive.

    A portable program unpacked straight into Downloads or onto the Desktop registers that folder as its own;
    it must never be offered as the program's leftover folder.
    """
    import windows
    home = os.path.expanduser('~')
    found = {normal(os.path.join(home, name)) for name in PERSONAL_FOLDERS}
    for reader in (windows.downloads_folder, windows.documents_folder):
        try:
            found.add(normal(reader()))
        except (AttributeError, OSError, ValueError):
            pass
    for name in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial'):
        root = _env(name)
        if root:
            found.add(root)
            found.update(normal(os.path.join(root, sub)) for sub in PERSONAL_FOLDERS[:-1])
    found.discard('')
    return found


def blocked_folders():
    """Folders that hold many programs, Windows itself or the user's own files: never one program's folder."""
    home = normal(os.path.expanduser('~'))
    local = _env('LOCALAPPDATA')
    roaming = _env('APPDATA')
    exact = {home, local, roaming, _env('ProgramData'), _env('ProgramFiles'), _env('ProgramFiles(x86)'),
             _env('ProgramW6432'), _env('CommonProgramFiles'), _env('CommonProgramFiles(x86)'),
             _env('CommonProgramW6432'), _env('PUBLIC'), _env('ALLUSERSPROFILE')}
    if local:
        exact.add(normal(os.path.join(local, 'Programs')))
        exact.add(normal(os.path.join(local, 'Temp')))
    exact |= personal_folders()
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
    if norm in exact or any(inside(root, norm) for root in exact) or any(inside(norm, root) for root in below):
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
            shell32 = ctypes.WinDLL('shell32', use_last_error=True)
            shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wt.DWORD, wt.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
            shell32.SHGetKnownFolderPath.restype = ctypes.c_long
            ole32 = ctypes.WinDLL('ole32', use_last_error=True)
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ole32.CoTaskMemFree.restype = None
            if shell32.SHGetKnownFolderPath(buffer, 0, None, ctypes.byref(out)) == 0:
                path = out.value or ''
            if out.value is not None:
                ole32.CoTaskMemFree(out)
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


# ---- leftovers after uninstalling ----

# Folder names that hold many programs' data or mean nothing on their own: never one program's leftovers.
GENERIC = frozenset((
    'microsoft', 'windows', 'google', 'apple', 'intel', 'nvidia', 'amd', 'realtek', 'common', 'commonfiles',
    'temp', 'tmp', 'cache', 'caches', 'programs', 'packages', 'data', 'user', 'users', 'local', 'locallow',
    'roaming', 'application', 'applications', 'app', 'apps', 'tools', 'bin', 'setup', 'installer', 'update',
    'updater', 'uninstall', 'crashdumps', 'crashpad', 'default', 'system', 'software', 'publisher',
    'tarokit', 'diskinspector', 'tarodisk',
))
LEFTOVER_WAIT_MS = 5000  # uninstallers often finish deleting files after their registry entry is gone


@dataclass
class Leftover:
    path: str
    size: int
    kind: str  # 'program': the program folder the uninstaller left; 'data': settings or caches in AppData or ProgramData


def name_key(text):
    """'Mozilla Firefox (x64 zh-TW) 128.0' -> 'mozillafirefox': letters and digits, no version or architecture."""
    text = re.sub(r'\(.*?\)|\[.*?\]', ' ', str(text).casefold())
    text = re.sub(r'(?<![a-z0-9])(v?\d+(\.\d+)+|v\d+|x64|x86|64-bit|32-bit|amd64|arm64)(?![a-z0-9])', ' ', text)
    return re.sub(r'[\W_]+', '', text)


def meaningful(key):
    if not key or key in GENERIC:
        return False
    return len(key) >= 3 or not key.isascii()  # CJK names such as 原神 are two characters


def leftover_names(app):
    """Folder names that would belong to this program: its folder's name, its name, and its name without the publisher."""
    names = {name_key(app.name)}
    if app.path:
        names.add(name_key(os.path.basename(app.path.rstrip('\\'))))
    publisher = name_key(app.publisher)
    for name in list(names):
        if publisher and name.startswith(publisher) and len(name) > len(publisher):
            names.add(name[len(publisher):])
    return {name for name in names if meaningful(name)}


def data_roots():
    """Where settings and caches live. Not %LOCALAPPDATA%\\Programs: that holds programs, and a program's own folder
    is found from its registry entry instead."""
    roots = [_env('APPDATA'), _env('LOCALAPPDATA'), _env('ProgramData')]
    return [root for root in dict.fromkeys(roots) if root]


def linked(path, parents=False):
    """A link, junction or offline placeholder: never offered, because recycling it could reach somewhere else.

    parents also checks every folder above it, so a junction higher up cannot redirect the recycle.
    """
    try:
        engine.checked_stat(path, parents=parents)
        return False
    except OSError:
        return True


def overlaps(path, protected):
    return any(inside(path, other) or inside(other, path) for other in protected)


def find_leftovers(app, remaining, cancel, *, roots=None, own=(), blocked=None, isdir=os.path.isdir,
                   measure_folder=None):
    """Folders the uninstalled app left behind, biggest first.

    remaining are the programs still installed: a folder that is, contains or sits inside one of their folders,
    or that carries one of their names or publishers, is never offered. own are folders this app itself uses.
    Nothing is deleted here.
    """
    blocked = blocked or blocked_folders()
    measure_folder = measure_folder or (lambda folder: measure(folder, set(), cancel))
    protected = {normal(other.path) for other in remaining if other.path}
    protected.update(normal(path) for path in own if path)
    taken = set()
    for other in remaining:
        taken |= leftover_names(other)
        publisher = name_key(other.publisher)
        if publisher:
            taken.add(publisher)
    names = leftover_names(app) - taken
    publisher = name_key(app.publisher)
    home = normal(app.path)
    found = {}

    def offer(path, kind):
        norm = normal(path)
        if norm in found or not acceptable(path, blocked) or overlaps(norm, protected):
            return
        if kind == 'data' and home and inside(home, norm) and norm != home:
            return  # a folder holding the program folder is wider than this program's settings
        if not isdir(path) or linked(path, parents=True):
            return
        found[norm] = (path, kind)

    if app.path:
        offer(app.path, 'program')
    for root in roots if roots is not None else data_roots():
        if cancel.is_set():
            break
        try:
            children = [entry.name for entry in os.scandir(root) if entry.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for child in children:
            key = name_key(child)
            if key in names:
                offer(os.path.join(root, child), 'data')
            elif publisher and key == publisher and meaningful(key) and key not in taken:
                # Publisher\Program: only the program's own subfolder, never the publisher's folder itself.
                nested = os.path.join(root, child)
                try:
                    inner = [entry.name for entry in os.scandir(nested) if entry.is_dir(follow_symlinks=False)]
                except OSError:
                    continue
                for name in inner:
                    if name_key(name) in names:
                        offer(os.path.join(nested, name), 'data')
    result = []
    for path, kind in found.values():
        if cancel.is_set():
            break
        size, exes = measure_folder(path)
        if kind == 'data' and exes:
            continue  # a settings folder holding programs may be another install, such as a second Python
        result.append(Leftover(path, size, kind))
    result.sort(key=lambda item: (item.kind != 'program', -item.size))
    return result


def installed_now(exclude_key, entries=None):
    """Every program the registry lists right now, hidden components included, as protection for find_leftovers.

    Read fresh because the page's list may be from an older search or half filled by a running one.
    """
    blocked = blocked_folders()
    result = []
    for entry in read_entries() if entries is None else entries:
        if entry['key'] == exclude_key or not (entry['name'] or entry['location'] or entry['uninstall']):
            continue
        result.append(App(entry['key'], entry['name'], entry['publisher'], entry['version'], 0, '', 0, '', 0, '',
                          resolve_folder(entry, blocked)))
    return result


def still_leftover(item, key):
    """Recheck right before recycling: the program is still gone and the folder is still a plain folder."""
    return (not still_installed(key) and os.path.isdir(item.path) and not linked(item.path, parents=True)
            and acceptable(item.path))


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


_BUILTIN_UNINSTALLERS = frozenset(('msiexec', 'msiexec.exe', 'rundll32', 'rundll32.exe', 'cmd', 'cmd.exe'))


def launch(command, hwnd=None):
    """Start an uninstaller the way Explorer would, so it can ask for administrator rights itself.

    Returns None when it started, 'cancelled' when the person declined the Windows prompt, 'missing' when its
    file is gone and 'failed' otherwise.
    """
    file, parameters = split_command(command)
    if not file:
        return 'missing'
    if file.startswith('\\\\'):
        return 'missing'
    if ':' in file and not (len(file) >= 3 and file[0].isalpha() and file[1] == ':' and file[2] in ('\\', '/')):
        return 'missing'
    if not os.path.isabs(file):
        if file.lower() not in _BUILTIN_UNINSTALLERS:
            return 'missing'
        sys_root = os.environ.get('SystemRoot') or os.environ.get('WINDIR') or r'C:\Windows'
        name = file if file.lower().endswith('.exe') else file + '.exe'
        file = os.path.join(sys_root, 'System32', name)
    if not os.path.isfile(file):
        return 'missing'
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000400  # SEE_MASK_FLAG_NO_UI: report errors here instead of in a Windows box
    info.hwnd = hwnd
    info.lpVerb = 'open'
    info.lpFile = file
    info.lpParameters = parameters or None
    info.lpDirectory = os.path.dirname(file) or None
    info.nShow = 1
    shell32 = ctypes.WinDLL('shell32', use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wt.BOOL
    if shell32.ShellExecuteExW(ctypes.byref(info)):
        return None
    error = ctypes.get_last_error()
    return 'cancelled' if error == ERROR_CANCELLED else 'failed'

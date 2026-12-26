"""Shared per-drive scan registry, cross-privilege locks, update events, and federated SQLite views.

Every fixed drive (A:\\..Z:\\) gets its own SQLite file (scan-C-<hex>.sqlite, scan-D-<hex>.sqlite, ...)
with non-overlapping ID ranges derived from the drive letter slot (1..26). Custom folder scans use
slot 0. Both the UI and MCP read and update the same last-scan.json registry (v2), while keeping
legacy v1 last-scan.json readable. Analysis tables (duplicates, growth, plan) live in a small
analysis.sqlite so drive databases stay read-only during inspection and keep their BLAKE3 .seal.
"""

from contextlib import contextmanager, suppress
import ctypes as ct
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import json

if os.name == 'nt':
    from ctypes import wintypes as wt

DATABASE_SUFFIXES = ('', '.seal', '.seal.tmp', '-wal', '-shm', '-journal', '.summary.json')
DB_NAME_RE = re.compile(r'scan-[a-zA-Z0-9_-]+\.sqlite')
REGISTRY_VERSION = 2
MAX_ATTACHED_DBS = 9  # SQLite attaches at most 10; growth comparisons need one for the baseline
LEFTOVER_AGE = 3600  # seconds; never touch a scan file another process may have just created

FILE_ID_STRIDE = 1 << 30
FOLDER_ID_STRIDE = 1 << 26
STRING_ID_STRIDE = 100_000

WAIT_OBJECT_0 = 0
WAIT_ABANDONED = 0x80
WAIT_TIMEOUT = 0x102
INFINITE = 0xFFFFFFFF
ERROR_ALREADY_EXISTS = 183
ERROR_ACCESS_DENIED = 5
MUTEX_ACCESS = 0x00100001  # SYNCHRONIZE | MUTEX_MODIFY_STATE
EVENT_ACCESS = 0x00100002  # SYNCHRONIZE | EVENT_MODIFY_STATE
EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000

# Match single_instance.py SDDL: authenticated users may acquire/wait/signal across normal <-> elevated.
_MUTEX_SDDL = 'D:(A;;0x00100001;;;AU)(A;;GA;;;SY)S:(ML;;NW;;;ME)'
_EVENT_SDDL = 'D:(A;;0x00100002;;;AU)(A;;GA;;;SY)S:(ML;;NW;;;ME)'

ANALYSIS_SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS duplicates (id INTEGER PRIMARY KEY, digest TEXT, reclaim INTEGER, links INTEGER);
CREATE TABLE IF NOT EXISTS growth (id INTEGER PRIMARY KEY, previous INTEGER, delta INTEGER, change TEXT);
CREATE TABLE IF NOT EXISTS plan (rank INTEGER PRIMARY KEY, id INTEGER UNIQUE, estimate INTEGER, action TEXT, keep TEXT);
CREATE INDEX IF NOT EXISTS duplicates_digest ON duplicates(digest);
"""

_NON_WIN_LOCKS_GUARD = threading.Lock()
_NON_WIN_LOCKS = {}
_LOCAL_META_LOCK = threading.Lock()


class _SecurityAttributes(ct.Structure):
    _fields_ = [
        ('nLength', wt.DWORD if os.name == 'nt' else ct.c_uint32),
        ('lpSecurityDescriptor', ct.c_void_p),
        ('bInheritHandle', wt.BOOL if os.name == 'nt' else ct.c_int),
    ]


def _kernel32():
    k = ct.WinDLL('kernel32', use_last_error=True)
    k.CreateMutexW.restype = wt.HANDLE
    k.CreateMutexW.argtypes = (ct.c_void_p, wt.BOOL, wt.LPCWSTR)
    k.OpenMutexW.restype = wt.HANDLE
    k.OpenMutexW.argtypes = (wt.DWORD, wt.BOOL, wt.LPCWSTR)
    k.CreateEventW.restype = wt.HANDLE
    k.CreateEventW.argtypes = (ct.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR)
    k.OpenEventW.restype = wt.HANDLE
    k.OpenEventW.argtypes = (wt.DWORD, wt.BOOL, wt.LPCWSTR)
    k.SetEvent.argtypes = (wt.HANDLE,)
    k.SetEvent.restype = wt.BOOL
    k.WaitForSingleObject.restype = wt.DWORD
    k.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
    k.WaitForMultipleObjects.restype = wt.DWORD
    k.WaitForMultipleObjects.argtypes = (wt.DWORD, ct.POINTER(wt.HANDLE), wt.BOOL, wt.DWORD)
    k.ReleaseMutex.argtypes = (wt.HANDLE,)
    k.ReleaseMutex.restype = wt.BOOL
    k.CloseHandle.argtypes = (wt.HANDLE,)
    k.CloseHandle.restype = wt.BOOL
    k.LocalFree.argtypes = (ct.c_void_p,)
    return k


def _security(sddl):
    advapi = ct.WinDLL('advapi32', use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = (wt.LPCWSTR, wt.DWORD, ct.POINTER(ct.c_void_p), ct.c_void_p)
    convert.restype = wt.BOOL
    descriptor = ct.c_void_p()
    if not convert(sddl, 1, ct.byref(descriptor), None):
        return None, None
    attributes = _SecurityAttributes(ct.sizeof(_SecurityAttributes), descriptor, False)
    return attributes, descriptor


def _data_key(data_dir):
    normalized = os.path.normcase(os.path.abspath(str(data_dir)))
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()[:16]


def _meta_mutex_name(data_dir):
    return f'Local\\TaroKit.DiskInspector.{_data_key(data_dir)}.meta'


def _drive_mutex_name(data_dir, root):
    return f'Local\\TaroKit.DiskInspector.{_data_key(data_dir)}.scan.{drive_key(root)}'


def _updated_event_name(data_dir):
    return f'Local\\TaroKit.DiskInspector.{_data_key(data_dir)}.updated'


# ---- drive & path helpers ----

def is_drive_root(path):
    """True for a local Windows drive root such as C:\\ (case-insensitive, with or without trailing slash)."""
    if not isinstance(path, str):
        return False
    text = path.strip()
    return (len(text) == 3 and text[0].isalpha() and text[1] == ':' and text[2] in ('\\', '/')) or (
        len(text) == 2 and text[0].isalpha() and text[1] == ':'
    )


def canon_root(path):
    """Canonical drive root ('C:\\\\') for drive roots, or normalized path otherwise."""
    text = str(path).strip()
    if is_drive_root(text):
        return text[0].upper() + ':\\'
    abs_path = os.path.abspath(text)
    if len(abs_path) >= 2 and abs_path[1] == ':' and abs_path[0].isalpha():
        return abs_path[0].upper() + abs_path[1:]
    return abs_path


def drive_key(root):
    text = str(root).strip()
    if is_drive_root(text):
        return text[0].upper()
    return 'custom'


def drive_slot(root):
    """Deterministic ID slot: 1..26 for A:\\..Z:\\, 0 for custom folders or non-drive roots."""
    text = str(root).strip()
    if is_drive_root(text):
        letter = text[0].upper()
        if 'A' <= letter <= 'Z':
            return ord(letter) - ord('A') + 1
    return 0


def slot_for_id(entity_id):
    try:
        value = int(entity_id)
    except (TypeError, ValueError):
        return 0
    return value >> 30 if value > 0 else 0


def make_db_name(root):
    return f'scan-{drive_key(root)}-{secrets.token_hex(6)}.sqlite'


def analysis_db_path(directory):
    return Path(directory) / 'analysis.sqlite'


def drive_present(root):
    """False once a drive was unplugged or its letter changed."""
    if os.name != 'nt' or not is_drive_root(root):
        return True
    return bool(ct.WinDLL('kernel32').GetLogicalDrives() >> (ord(root.strip()[0].upper()) - ord('A')) & 1)


def remove_database(path):
    """Remove a scan database and its sidecar files. Returns False if any part is still in use.

    A database another process reads keeps its sidecars too, so it stays complete until it can go.
    """
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        return False
    removed = True
    for suffix in DATABASE_SUFFIXES:
        try:
            Path(str(path) + suffix).unlink(missing_ok=True)
        except OSError:
            removed = False
    return removed


def discard_database(directory, path):
    """Remove a scan nobody kept. One that last-scan.json points to is saved data and stays."""
    registry = read_registry(directory, keep_missing=True)
    if registry is None and (Path(directory) / 'last-scan.json').is_file():
        return False  # unreadable right now: do not guess
    if registry is not None and Path(path).name in _referenced(registry):
        return False
    return remove_database(path)


def sweep_leftovers(directory, keep=(), now=None):
    """Remove scan and preview files that nothing uses any more. Returns the bytes freed.

    A file that another process has open cannot be deleted on Windows, so its scan is safe;
    recent files are skipped, because a scan may be about to publish them.
    """
    now = time.time() if now is None else now
    directory = Path(directory)
    places = [(directory, set(keep), ('scan-', 'preview-'))]
    mcp_dir = directory / 'mcp'
    if mcp_dir.is_dir():
        kept = set()
        with suppress(OSError, ValueError, TypeError, AttributeError, KeyError):
            latest = json.loads((mcp_dir / 'latest-scan.json').read_text(encoding='utf-8'))
            kept.add(Path(latest['database']).name)
        places.append((mcp_dir, kept, ('scan-',)))
    bases = set()
    for folder, kept, prefixes in places:
        for path in folder.glob('*.sqlite*'):
            name = path.name
            if not name.startswith(prefixes):
                continue
            for suffix in sorted(DATABASE_SUFFIXES, key=len, reverse=True):
                if suffix and name.endswith(suffix):
                    name = name[:-len(suffix)]
                    break
            if name.endswith('.sqlite') and name not in kept:
                bases.add(folder / name)
    freed = 0
    for base in bases:
        try:
            stats = [part.stat() for part in (Path(str(base) + suffix) for suffix in DATABASE_SUFFIXES) if part.exists()]
        except OSError:
            continue
        if not stats or any(now - meta.st_mtime < LEFTOVER_AGE for meta in stats):
            continue
        if remove_database(base):
            freed += sum(meta.st_size for meta in stats)
    return freed


def sweep_unreferenced(directory):
    """sweep_leftovers for a process that never shows a scan itself, such as the MCP server."""
    registry = read_registry(directory, keep_missing=True)
    return sweep_leftovers(directory, _referenced(registry)) if registry is not None else 0


def owner_database(row_id, row_path, databases):
    """Return the owning scan database Path for a file row among active databases."""
    dbs = [Path(p) for p in databases if p]
    if not dbs:
        return None
    if len(dbs) == 1:
        return dbs[0]
    slot = slot_for_id(row_id)
    if 1 <= slot <= 26:
        letter = chr(ord('A') + slot - 1)
        prefix = f'scan-{letter}-'.lower()
        for db in dbs:
            if db.name.lower().startswith(prefix):
                return db
    if isinstance(row_path, str) and len(row_path) >= 2 and row_path[1] == ':' and row_path[0].isalpha():
        letter = row_path[0].upper()
        prefix = f'scan-{letter}-'.lower()
        for db in dbs:
            if db.name.lower().startswith(prefix):
                return db
    return None


# ---- cross-privilege named mutexes & events ----

def _non_win_lock(name):
    with _NON_WIN_LOCKS_GUARD:
        lock = _NON_WIN_LOCKS.get(name)
        if lock is None:
            lock = _NON_WIN_LOCKS[name] = threading.Lock()
        return lock


class DriveLock:
    """Handle for an acquired per-drive scan mutex. Must be released on the same thread."""

    def __init__(self, *, acquired=False, waited=False, kernel32=None, handle=None, py_lock=None):
        self.acquired = acquired
        self.waited = waited
        self._k = kernel32
        self._handle = handle
        self._py_lock = py_lock
        self._released = False

    def release(self):
        if self._released:
            return
        self._released = True
        if self._py_lock is not None:
            with suppress(RuntimeError):
                self._py_lock.release()
            self._py_lock = None
        if self._handle is not None and self._k is not None:
            try:
                if self.acquired:
                    self._k.ReleaseMutex(self._handle)
            finally:
                self._k.CloseHandle(self._handle)
                self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.release()


def _open_or_create_mutex(k, name):
    """Create a named mutex with cross-privilege SDDL, falling back to OpenMutexW on ERROR_ACCESS_DENIED."""
    attrs, desc = _security(_MUTEX_SDDL)
    ptr = ct.byref(attrs) if attrs is not None else None
    try:
        for _ in range(2):
            handle = k.CreateMutexW(ptr, False, name)
            if handle:
                return handle
            if ct.get_last_error() == ERROR_ACCESS_DENIED:
                handle = k.OpenMutexW(MUTEX_ACCESS, False, name)
                if handle:
                    return handle
        return None
    finally:
        if desc is not None:
            k.LocalFree(desc)


def _open_or_create_event(k, name):
    """Create a named auto-reset event with cross-privilege SDDL, falling back to OpenEventW on ERROR_ACCESS_DENIED."""
    attrs, desc = _security(_EVENT_SDDL)
    ptr = ct.byref(attrs) if attrs is not None else None
    try:
        for _ in range(2):
            handle = k.CreateEventW(ptr, False, False, name)
            if handle:
                return handle
            if ct.get_last_error() == ERROR_ACCESS_DENIED:
                handle = k.OpenEventW(EVENT_ACCESS, False, name)
                if handle:
                    return handle
        return None
    finally:
        if desc is not None:
            k.LocalFree(desc)


@contextmanager
def meta_lock(data_dir):
    """Short cross-process mutex guarding read-modify-write of last-scan.json."""
    if os.name != 'nt':
        with _LOCAL_META_LOCK:
            yield
        return
    k = _kernel32()
    handle = _open_or_create_mutex(k, _meta_mutex_name(data_dir))
    acquired = False
    try:
        if handle:
            res = k.WaitForSingleObject(handle, 10_000)
            acquired = res in (WAIT_OBJECT_0, WAIT_ABANDONED)
            if not acquired:
                raise TimeoutError('Timed out acquiring scan registry mutex')
        yield
    finally:
        if handle:
            try:
                if acquired:
                    k.ReleaseMutex(handle)
            finally:
                k.CloseHandle(handle)


def acquire_drive_lock(data_dir, root, *, cancel=None, wait=True, on_wait=None, required=False):
    """Acquire the named scan mutex for one drive (or custom scope).

    Returns a DriveLock. When wait=True and cancel is set while waiting, acquired is False.
    When another process held the lock before we acquired it, lock.waited is True so the
    caller can check last-scan.json to adopt the freshly completed scan instead of rescanning.
    """
    name = _drive_mutex_name(data_dir, root)
    if os.name != 'nt':
        lock = _non_win_lock(name)
        if lock.acquire(blocking=False):
            return DriveLock(acquired=True, waited=False, py_lock=lock)
        if not wait:
            return DriveLock(acquired=False, waited=False)
        if on_wait is not None:
            on_wait()
        while True:
            if cancel is not None and cancel.is_set():
                return DriveLock(acquired=False, waited=True)
            if lock.acquire(timeout=0.2):
                return DriveLock(acquired=True, waited=True, py_lock=lock)

    k = _kernel32()
    handle = _open_or_create_mutex(k, name)
    if not handle:
        # A shared cleanup must not run unlocked if Windows denies the mutex.
        if required:
            return DriveLock(acquired=False)
        # Independent drive scans can still proceed.
        return DriveLock(acquired=True, waited=False)

    res = k.WaitForSingleObject(handle, 0)
    if res in (WAIT_OBJECT_0, WAIT_ABANDONED):
        return DriveLock(acquired=True, waited=False, kernel32=k, handle=handle)
    if not wait:
        k.CloseHandle(handle)
        return DriveLock(acquired=False, waited=False)

    if on_wait is not None:
        on_wait()
    while True:
        if cancel is not None and cancel.is_set():
            k.CloseHandle(handle)
            return DriveLock(acquired=False, waited=True)
        res = k.WaitForSingleObject(handle, 200)
        if res in (WAIT_OBJECT_0, WAIT_ABANDONED):
            return DriveLock(acquired=True, waited=True, kernel32=k, handle=handle)
        if res != WAIT_TIMEOUT:
            k.CloseHandle(handle)
            return DriveLock(acquired=False, waited=True)


def notify_updated(data_dir):
    """Signal any open UI window that last-scan.json was updated. Zero-cost when no UI listens."""
    if os.name != 'nt':
        return False
    k = _kernel32()
    event = _open_or_create_event(k, _updated_event_name(data_dir))
    if not event:
        return False
    try:
        return bool(k.SetEvent(event))
    finally:
        k.CloseHandle(event)


def watch_updates(data_dir, callback, stop_event):
    """Start a daemon thread sleeping on the OS updated event (0% idle CPU).

    Returns a wake callable that immediately ends the watcher thread (also called automatically
    when stop_event is set via the returned handle's stop() method).
    """
    if os.name != 'nt':
        return None
    k = _kernel32()
    ext_event = _open_or_create_event(k, _updated_event_name(data_dir))
    local_stop = k.CreateEventW(None, True, False, None)
    if not ext_event or not local_stop:
        if ext_event:
            k.CloseHandle(ext_event)
        if local_stop:
            k.CloseHandle(local_stop)
        return None

    stop_lock = threading.Lock()
    state = {'closed': False}

    def wait_loop():
        handles = (wt.HANDLE * 2)(local_stop, ext_event)
        try:
            while not stop_event.is_set():
                res = k.WaitForMultipleObjects(2, handles, False, INFINITE)
                if res == WAIT_OBJECT_0:
                    break
                if res == WAIT_OBJECT_0 + 1:
                    if stop_event.is_set():
                        break
                    try:
                        callback()
                    except Exception:
                        pass
                else:
                    break
        finally:
            k.CloseHandle(ext_event)
            with stop_lock:
                state['closed'] = True
                k.CloseHandle(local_stop)

    thread = threading.Thread(target=wait_loop, name='scanstore-watch', daemon=True)
    thread.start()

    def stop():
        stop_event.set()
        with stop_lock:
            if not state['closed']:
                with suppress(Exception):
                    k.SetEvent(local_stop)
        thread.join(timeout=1.0)

    return stop


# ---- registry (last-scan.json v2 with v1 read compatibility) ----

def _valid_entry(entry, directory, *, keep_missing=False):
    if not isinstance(entry, dict):
        return False
    name = entry.get('database')
    if not isinstance(name, str) or not DB_NAME_RE.fullmatch(name):
        return False
    if not all(type(entry.get(k)) is int for k in ('count', 'total', 'skipped', 'date')):
        return False
    if not keep_missing and not (Path(directory) / name).is_file():
        return False
    return True


def _write_registry_raw(directory, data):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as stream:
            pending = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, directory / 'last-scan.json')
    finally:
        if pending is not None:
            with suppress(OSError):
                pending.unlink(missing_ok=True)


def read_registry(directory, *, keep_missing=False):
    """Read last-scan.json as a normalized dict (v2 native or adapted v1), or None."""
    directory = Path(directory)
    try:
        raw = json.loads((directory / 'last-scan.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None

    if raw.get('version') == REGISTRY_VERSION and isinstance(raw.get('drives'), dict):
        drives = {}
        for root, entry in raw['drives'].items():
            if isinstance(root, str) and is_drive_root(root) and _valid_entry(entry, directory, keep_missing=keep_missing):
                drives[canon_root(root)] = dict(entry)
        custom = dict(raw['custom']) if _valid_entry(raw.get('custom'), directory, keep_missing=keep_missing) else None
        updated_ns = raw.get('updated_ns')
        if type(updated_ns) is not int:
            dates = [e['date'] for e in drives.values()] + ([custom['date']] if custom else [])
            updated_ns = max(dates) if dates else 0
        active_scope = raw.get('active_scope')
        if not isinstance(active_scope, str):
            active_scope = 'all' if drives else ('custom' if custom else '')
        if not drives and custom is None and not keep_missing:
            return None
        return {
            'version': REGISTRY_VERSION,
            'updated_ns': updated_ns,
            'active_scope': active_scope,
            'active_roots': list(raw.get('active_roots') or sorted(drives)),
            'drives': drives,
            'custom': custom,
        }

    # Legacy v1 format
    if _valid_entry(raw, directory, keep_missing=keep_missing):
        choice = raw.get('choice')
        if choice in ('all', '所有本機固定磁碟'):
            active_scope = 'all'
        elif choice in ('custom', '自訂資料夾'):
            active_scope = 'custom'
        elif isinstance(choice, str) and is_drive_root(choice):
            active_scope = canon_root(choice)
        else:
            active_scope = 'all'
        return {
            'version': 1,
            'updated_ns': raw['date'],
            'active_scope': active_scope,
            'active_roots': [],
            'drives': {},
            'custom': None,
            'legacy': dict(raw),
        }
    return None


def publish_drives(directory, drive_entries, *, active_scope=None, active_roots=None, source='ui', prune_absent=False):
    """Atomically merge one or more per-drive entries into last-scan.json v2.

    Without active_scope (scans by AI programs) the scope the user is looking at stays. prune_absent also
    retires the scans of drives that are gone; pass it when every drive of the PC is scanned.

    Returns (new_registry, retired_db_paths). Caller should unlink retired paths best-effort
    after releasing any open handles.
    """
    directory = Path(directory)
    retired = []
    with meta_lock(directory):
        current = read_registry(directory, keep_missing=True)
        if current is None:
            drives = {}
            custom = None
            prev_updated = 0
            cur_scope = None
            cur_roots = []
        elif current['version'] == 1:
            drives = {}
            custom = None
            prev_updated = current['updated_ns']
            cur_scope = current['active_scope']
            cur_roots = []
            legacy_db = current['legacy'].get('database')
            if legacy_db:
                retired.append(directory / legacy_db)
        else:
            drives = dict(current['drives'])
            custom = current['custom']
            prev_updated = current['updated_ns']
            cur_scope = current['active_scope']
            cur_roots = list(current['active_roots'])

        new_names = set()
        for raw_root, raw_entry in drive_entries.items():
            root = canon_root(raw_root)
            entry = dict(raw_entry)
            entry.setdefault('source', source)
            old = drives.get(root)
            if old and old.get('database') and old['database'] != entry.get('database'):
                retired.append(directory / old['database'])
            drives[root] = entry
            if entry.get('database'):
                new_names.add(entry['database'])

        if prune_absent:
            for root in [root for root in drives if not drive_present(root)]:
                retired.append(directory / drives.pop(root)['database'])

        if active_scope is not None:
            scope = active_scope
        elif (cur_scope in (None, '') or (cur_scope == 'custom' and custom is None)
              or (is_drive_root(cur_scope) and canon_root(cur_scope) not in drives)):
            scope = 'all'  # nobody chose a drive: the next ones an AI program scans must show up too
        else:
            scope = cur_scope

        roots = list(active_roots) if active_roots is not None else sorted(drives)
        updated_ns = max(time.time_ns(), prev_updated + 1)
        registry = {
            'version': REGISTRY_VERSION,
            'updated_ns': updated_ns,
            'active_scope': scope,
            'active_roots': roots,
            'drives': drives,
            'custom': custom,
        }
        _write_registry_raw(directory, registry)

    retired_unique = []
    seen = set()
    for path in retired:
        if path.name in new_names or path.name in seen:
            continue
        seen.add(path.name)
        retired_unique.append(path)
    return registry, retired_unique


def publish_custom(directory, custom_entry, *, source='ui'):
    """Atomically publish a custom-folder scan while keeping per-drive scans intact."""
    directory = Path(directory)
    retired = []
    with meta_lock(directory):
        current = read_registry(directory, keep_missing=True)
        if current is None:
            drives = {}
            prev_custom = None
            prev_updated = 0
            cur_roots = []
        elif current['version'] == 1:
            drives = {}
            prev_custom = None
            prev_updated = current['updated_ns']
            cur_roots = []
            legacy_db = current['legacy'].get('database')
            if legacy_db:
                retired.append(directory / legacy_db)
        else:
            drives = dict(current['drives'])
            prev_custom = current['custom']
            prev_updated = current['updated_ns']
            cur_roots = list(current['active_roots'])

        entry = dict(custom_entry)
        entry.setdefault('source', source)
        if prev_custom and prev_custom.get('database') and prev_custom['database'] != entry.get('database'):
            retired.append(directory / prev_custom['database'])

        updated_ns = max(time.time_ns(), prev_updated + 1)
        registry = {
            'version': REGISTRY_VERSION,
            'updated_ns': updated_ns,
            'active_scope': 'custom',
            'active_roots': cur_roots,
            'drives': drives,
            'custom': entry,
        }
        _write_registry_raw(directory, registry)

    return registry, [p for p in retired if p.name != entry.get('database')]


def referenced_databases(directory):
    """Set of all scan-*.sqlite basenames currently referenced by last-scan.json."""
    registry = read_registry(directory, keep_missing=True)
    return set() if registry is None else _referenced(registry)


def _referenced(registry):
    names = set()
    if registry['version'] == 1:
        name = registry['legacy'].get('database')
        if name:
            names.add(name)
        return names
    for entry in registry['drives'].values():
        if entry.get('database'):
            names.add(entry['database'])
    if registry.get('custom') and registry['custom'].get('database'):
        names.add(registry['custom']['database'])
    return names


def active_entries(directory, registry=None):
    """Entries the UI should display for the registry's active_scope: [(root_or_label, entry_dict, Path)]."""
    directory = Path(directory)
    if registry is None:
        registry = read_registry(directory)
    if registry is None:
        return []
    if registry['version'] == 1:
        leg = registry['legacy']
        path = directory / leg['database']
        if path.is_file():
            return [(leg.get('scope', ''), leg, path)]
        return []

    scope = registry.get('active_scope') or ''
    drives = registry.get('drives') or {}
    custom = registry.get('custom')
    if scope == 'custom' and custom:
        path = directory / custom['database']
        if path.is_file():
            return [(custom.get('folder') or custom.get('scope', ''), custom, path)]
    if is_drive_root(scope):
        root = canon_root(scope)
        entry = drives.get(root)
        if entry and (directory / entry['database']).is_file():
            return [(root, entry, directory / entry['database'])]
    items = []
    for root in sorted(drives):
        entry = drives[root]
        path = directory / entry['database']
        if path.is_file() and drive_present(root):
            items.append((root, entry, path))
    if not items and custom and (directory / custom['database']).is_file():
        items.append((custom.get('folder') or custom.get('scope', ''), custom, directory / custom['database']))
    return items


def all_drive_entries(directory, registry=None):
    """All valid per-drive entries (for MCP): [(canon_root, entry_dict, Path)]."""
    directory = Path(directory)
    if registry is None:
        registry = read_registry(directory)
    if registry is None:
        return []
    if registry['version'] == 1:
        leg = registry['legacy']
        path = directory / leg['database']
        return [(leg.get('scope', ''), leg, path)] if path.is_file() else []
    items = []
    for root in sorted(registry.get('drives') or {}):
        entry = registry['drives'][root]
        path = directory / entry['database']
        if path.is_file() and drive_present(root):
            items.append((root, entry, path))
    if not items and registry.get('custom'):
        custom = registry['custom']
        path = directory / custom['database']
        if path.is_file():
            items.append((custom.get('folder') or custom.get('scope', ''), custom, path))
    return items


# ---- upgrade from one database for all drives (0.3.10 and earlier) ----

def migrate_legacy(directory, *, replacing=None, cancel=None):
    """Split a v1 scan into one database per drive, so scanning one drive does not lose the others.

    replacing: the only drive about to be scanned; a v1 scan of just that drive needs no split.
    Returns the retired databases to remove. A scan that cannot be split is left as it is.
    """
    directory = Path(directory)
    registry = read_registry(directory)
    if registry is None or registry['version'] != 1:
        return []
    with acquire_drive_lock(directory, 'legacy', cancel=cancel) as lock:
        registry = read_registry(directory)
        if not lock.acquired or registry is None or registry['version'] != 1 or registry['legacy'].get('partial'):
            return []
        legacy = registry['legacy']
        source = directory / legacy['database']
        created = []
        try:
            connection = sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True, timeout=10.0)
            try:
                if not _db_is_normalized(connection, 'main'):
                    return []
                roots = connection.execute(
                    'SELECT id, path, size, count FROM folders_raw WHERE parent_id IS NULL').fetchall()
            finally:
                connection.close()
            if not roots:
                return []
            if not all(is_drive_root(row[1]) for row in roots):
                if registry['active_scope'] == 'custom':
                    publish_custom(directory, legacy)  # the same file, now listed as the custom folder
                return []
            if len(roots) == 1 and replacing and canon_root(replacing) == canon_root(roots[0][1]):
                return []
            if shutil.disk_usage(directory).free < source.stat().st_size * 1.5:
                return []
            entries = {}
            for root_id, path, size, count in roots:
                root = canon_root(path)
                target = directory / make_db_name(root)
                created.append(target)
                skipped = _split_drive(source, target, root_id, root, cancel)
                entries[root] = {
                    'database': target.name, 'count': count, 'total': size, 'skipped': skipped,
                    'date': legacy['date'], 'partial': False, 'scope': root,
                    'elapsed': round(float(legacy.get('elapsed') or 0) * count / max(1, legacy['count']), 1),
                    'fast': bool(legacy.get('fast')), 'method': '', 'source': 'ui'}
            _, retired = publish_drives(directory, entries, active_scope=registry['active_scope'])
        except (OSError, sqlite3.Error, ValueError, TypeError):
            for target in created:
                discard_database(directory, target)
            return []
    notify_updated(directory)
    return retired


def _split_drive(source, target, root_id, root, cancel):
    """Copy one drive of a scan into its own database, with the ids of its slot. Returns its unread items."""
    import engine
    files, folders, strings = engine.id_bases(drive_slot(root))
    connection = sqlite3.connect(target, uri=True)
    try:
        connection.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-131072;')
        connection.execute('ATTACH DATABASE ? AS old', (source.resolve().as_uri() + '?mode=ro',))
        if cancel is not None:
            connection.set_progress_handler(cancel.is_set, 10_000)
        for table, stride in (('files_raw', engine.FILE_ID_STRIDE), ('folders_raw', engine.FOLDER_ID_STRIDE),
                              ('strings', engine.STRING_ID_STRIDE)):
            if (connection.execute(f'SELECT max(id) FROM old.{table}').fetchone()[0] or 0) >= stride:
                raise ValueError(f'{table}: too many rows for a drive slot')
        connection.executescript(engine.TABLES_SCHEMA)

        def block(table):
            return 'block' if any(row[1] == 'block' for row in connection.execute(f'PRAGMA old.table_info({table})')) else '-1'

        connection.execute('CREATE TEMP TABLE inside (id INTEGER PRIMARY KEY)')
        connection.execute('INSERT INTO inside WITH RECURSIVE below(id) AS (SELECT ? UNION ALL SELECT f.id '
                           'FROM old.folders_raw f JOIN below ON f.parent_id = below.id) SELECT id FROM below', (root_id,))
        connection.execute('INSERT INTO strings SELECT id + ?, val FROM old.strings', (strings,))
        connection.execute('INSERT INTO folders_raw SELECT id + ?, path, parent_id + ?, size, count FROM old.folders_raw '
                           'WHERE id IN (SELECT id FROM inside)', (folders, folders))
        connection.execute(
            'INSERT INTO files_raw SELECT id + ?, folder_id + ?, name, ext, kind, what_id + ?, advice, reason_id + ?, size, '
            f'mtime, ctime, {block("files_raw")} FROM old.files_raw WHERE folder_id IN (SELECT id FROM inside) ORDER BY id',
            (files, folders, strings, strings))
        connection.execute(f'INSERT INTO issues SELECT id + ?, path, reason, {block("issues")} FROM old.issues '
                           'WHERE lower(substr(path, 1, 2)) = lower(?)', (files, root[:2]))
        skipped = connection.execute('SELECT count(*) FROM main.issues').fetchone()[0]
        version = connection.execute('PRAGMA old.user_version').fetchone()[0]
        connection.executescript(engine.INDEXES_SCHEMA)
        connection.execute(f'PRAGMA main.user_version = {int(version)}')
        connection.commit()
        connection.execute('DETACH DATABASE old')
        connection.execute('PRAGMA journal_mode=DELETE')
        return skipped
    finally:
        connection.close()


# ---- files the user removed ----

def forget_files(database, rows, *, analysis=False):
    """Take removed files out of a scan. Rows are found by folder and name, as ids belong to one scan only.

    analysis: this database also holds its own duplicates, growth and plan. Raises sqlite3.Error when
    another process reads the database for too long.
    """
    database = Path(database)
    if not database.is_file():
        return
    connection = sqlite3.connect(database.resolve().as_uri() + '?mode=rw', uri=True, timeout=10.0)
    try:
        connection.execute('PRAGMA trusted_schema=OFF')
        raw = _db_is_normalized(connection, 'main')
        changed = False
        with connection:
            for row in rows:
                if raw:
                    found = connection.execute(
                        'SELECT id, size FROM files_raw WHERE name = ? AND folder_id = (SELECT id FROM folders_raw WHERE path = ?)',
                        (row['name'], row['folder'])).fetchone()
                else:
                    found = connection.execute('SELECT id, size FROM files WHERE path = ?', (row['path'],)).fetchone()
                if found is None:
                    continue
                changed = True
                if raw:
                    connection.execute('DELETE FROM files_raw WHERE id = ?', (found[0],))
                    connection.execute('''
                        WITH RECURSIVE ancestors(id) AS (
                            SELECT id FROM folders_raw WHERE path=?
                            UNION ALL
                            SELECT f.parent_id FROM folders_raw f
                            JOIN ancestors a ON f.id=a.id WHERE f.parent_id IS NOT NULL
                        ) UPDATE folders_raw SET size=size-?, count=count-1 WHERE id IN (SELECT id FROM ancestors)
                    ''', (row['folder'], found[1]))
                else:
                    connection.execute('DELETE FROM files WHERE id = ?', (found[0],))
                    connection.execute('''
                        WITH RECURSIVE ancestors(path) AS (
                            SELECT ? UNION ALL SELECT f.parent FROM folders f
                            JOIN ancestors a ON f.path=a.path WHERE f.parent IS NOT NULL
                        ) UPDATE folders SET size=size-?, count=count-1 WHERE path IN (SELECT path FROM ancestors)
                    ''', (row['folder'], found[1]))
            if changed and analysis:
                for table in ('duplicates', 'plan', 'growth'):
                    connection.execute(f'DELETE FROM {table}')
    finally:
        connection.close()
    if changed:
        for suffix in ('.seal', '.seal.tmp', '.summary.json'):
            with suppress(OSError):
                Path(str(database) + suffix).unlink(missing_ok=True)


# ---- analysis.sqlite & federated SQLite views ----

def ensure_analysis_db(path):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(target), timeout=10.0)
    try:
        connection.execute('PRAGMA trusted_schema=OFF')
        connection.executescript(ANALYSIS_SCHEMA)
        connection.commit()
    finally:
        connection.close()
    return target


def _analysis_key(paths):
    return json.dumps(sorted(Path(p).name for p in paths if p), separators=(',', ':'))


def _analysis_has_tables(connection):
    rows = {
        row[0] for row in connection.execute(
            "SELECT name FROM main.sqlite_master WHERE type='table'"
        ).fetchall()
    }
    return {'duplicates', 'growth', 'plan'}.issubset(rows)


def _sync_analysis_meta(connection, paths, *, readonly):
    """Ensure analysis.sqlite matches the exact set of attached drive DB basenames."""
    expected = _analysis_key(paths)
    has_meta = connection.execute(
        "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='analysis_meta' LIMIT 1"
    ).fetchone() is not None
    current = None
    if has_meta:
        row = connection.execute("SELECT value FROM main.analysis_meta WHERE key='dbs'").fetchone()
        current = row[0] if row else None
    if current == expected:
        return True
    if readonly:
        return False
    connection.executescript(ANALYSIS_SCHEMA)
    with connection:
        connection.execute('DELETE FROM main.duplicates')
        connection.execute('DELETE FROM main.growth')
        connection.execute('DELETE FROM main.plan')
        connection.execute("INSERT OR REPLACE INTO main.analysis_meta(key, value) VALUES ('dbs', ?)", (expected,))
    return True


def clear_analysis(path):
    target = Path(path)
    if not target.is_file():
        return False
    connection = sqlite3.connect(str(target), timeout=10.0)
    try:
        connection.execute('PRAGMA trusted_schema=OFF')
        connection.executescript(ANALYSIS_SCHEMA)
        with connection:
            connection.execute('DELETE FROM duplicates')
            connection.execute('DELETE FROM growth')
            connection.execute('DELETE FROM plan')
            connection.execute("DELETE FROM analysis_meta WHERE key='dbs'")
        return True
    except sqlite3.Error:
        return False
    finally:
        connection.close()


def _db_is_normalized(connection, schema):
    row = connection.execute(
        f"SELECT 1 FROM {schema}.sqlite_master WHERE type='table' AND name='files_raw' LIMIT 1"
    ).fetchone()
    return row is not None


def merge_overflow(db_paths):
    """At most MAX_ATTACHED_DBS paths with the same rows: a PC with more drives gets the rest copied together.

    The ids of the drives never collide, so the copy is a plain one. It is reused until one of its scans
    changes, and removed as a leftover once nothing has it open.
    """
    paths = [Path(p) for p in db_paths if p]
    if len(paths) <= MAX_ATTACHED_DBS:
        return paths
    import engine
    single, rest = paths[:MAX_ATTACHED_DBS - 1], paths[MAX_ATTACHED_DBS - 1:]
    stamps = [(path.name, path.stat().st_size, path.stat().st_mtime_ns) for path in rest]
    key = hashlib.sha256(json.dumps(stamps).encode('utf-8')).hexdigest()[:16]
    target = rest[0].with_name(f'scan-merged-{key}.sqlite')
    if not target.is_file():
        pending = target.with_name(f'scan-merged-{key}-{secrets.token_hex(4)}.sqlite')
        try:
            connection = sqlite3.connect(pending, uri=True)
            try:
                connection.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;')
                connection.executescript(engine.TABLES_SCHEMA)
                connection.execute(f'PRAGMA user_version = {engine.SCHEMA_VERSION}')
                # Texts repeat between drives, but each drive looks up its own ids.
                connection.executescript('DROP TABLE strings; CREATE TABLE strings (id INTEGER PRIMARY KEY, val TEXT NOT NULL);')
                for path in rest:
                    connection.execute('ATTACH DATABASE ? AS part', (path.resolve().as_uri() + '?mode=ro',))
                    if not _db_is_normalized(connection, 'part'):
                        raise sqlite3.OperationalError('Cannot combine normalized and legacy scan databases')
                    for table in ('strings', 'folders_raw', 'files_raw', 'issues'):
                        connection.execute(f'INSERT INTO main.{table} SELECT * FROM part.{table}')
                    connection.commit()
                    connection.execute('DETACH DATABASE part')
                connection.executescript(engine.INDEXES_SCHEMA)
                connection.execute('PRAGMA journal_mode=DELETE')
            finally:
                connection.close()
            for old in target.parent.glob('scan-merged-*.sqlite'):
                if old != pending and old != target:
                    remove_database(old)
            try:
                os.replace(pending, target)
            except OSError:
                if not target.is_file():  # otherwise another process was faster with the same copy
                    raise
        finally:
            remove_database(pending)
    return [*single, target]


def open_view(db_paths, *, analysis_db=None, readonly=False, timeout=10.0):
    """Open one or more scan DBs as a unified SQLite connection.

    - Single DB with analysis_db=None: opens the DB directly (legacy/single fast path).
    - Multiple DBs or analysis_db supplied: opens analysis_db (or :memory:) as main,
      attaches each drive DB read-only as d0..dN, and creates bare-column UNION ALL TEMP VIEWs
      (preserving SQLite 3.49 MERGE (UNION ALL) index scans and keeping drive .seal untouched).
    """
    paths = [Path(p) for p in db_paths if p]
    if not paths:
        raise sqlite3.OperationalError('No scan databases available')

    if len(paths) == 1 and analysis_db is None:
        uri = paths[0].resolve().as_uri() + ('?mode=ro' if readonly else '')
        connection = sqlite3.connect(uri, uri=True, timeout=timeout)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA trusted_schema=OFF')
        return connection

    use_memory = True
    main_uri = ':memory:'
    if analysis_db is not None:
        target = Path(analysis_db)
        if readonly:
            if target.is_file() and target.stat().st_size > 0:
                probe = None
                try:
                    probe = sqlite3.connect(target.resolve().as_uri() + '?mode=ro', uri=True, timeout=timeout)
                    probe.execute('PRAGMA trusted_schema=OFF')
                    if _analysis_has_tables(probe) and _sync_analysis_meta(probe, paths, readonly=True):
                        main_uri = target.resolve().as_uri() + '?mode=ro'
                        use_memory = False
                except sqlite3.Error:
                    pass
                finally:
                    if probe is not None:
                        probe.close()
        else:
            ensure_analysis_db(target)
            main_uri = target.resolve().as_uri()
            use_memory = False

    connection = sqlite3.connect(main_uri, uri=True, timeout=timeout)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA trusted_schema=OFF')
        if use_memory:
            connection.executescript(ANALYSIS_SCHEMA)
        elif not readonly:
            _sync_analysis_meta(connection, paths, readonly=False)

        aliases = []
        for index, path in enumerate(merge_overflow(paths)):
            alias = f'd{index}'
            uri = path.resolve().as_uri() + '?mode=ro'
            connection.execute(f'ATTACH DATABASE ? AS {alias}', (uri,))
            aliases.append(alias)

        all_normalized = all(_db_is_normalized(connection, alias) for alias in aliases)
        any_normalized = any(_db_is_normalized(connection, alias) for alias in aliases)
        if not all_normalized and len(paths) == 1:
            # Legacy unnormalized single DB: open it directly so older views/tables still work.
            connection.close()
            uri = paths[0].resolve().as_uri() + ('?mode=ro' if readonly else '')
            legacy = sqlite3.connect(uri, uri=True, timeout=timeout)
            legacy.row_factory = sqlite3.Row
            legacy.execute('PRAGMA trusted_schema=OFF')
            return legacy
        if any_normalized and not all_normalized:
            raise sqlite3.OperationalError('Cannot combine normalized and legacy scan databases')

        if all_normalized:
            for table in ('strings', 'folders_raw', 'files_raw', 'issues', 'folders', 'files'):
                union = ' UNION ALL '.join(f'SELECT * FROM {alias}.{table}' for alias in aliases)
                connection.execute(f'CREATE TEMP VIEW {table} AS {union}')
        else:
            for table in ('folders', 'files', 'issues'):
                union = ' UNION ALL '.join(f'SELECT * FROM {alias}.{table}' for alias in aliases)
                connection.execute(f'CREATE TEMP VIEW {table} AS {union}')

        return connection
    except Exception:
        connection.close()
        raise

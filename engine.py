"""Local filesystem inventory and content comparison."""

import ctypes as ct
import hashlib
import json
import os
import operator
import queue
import shutil
import sqlite3
import stat
import sys
import threading
import time
import zlib
from array import array
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from datetime import datetime
from itertools import accumulate, groupby, islice
from pathlib import Path

try:
    from blake3 import blake3 as _blake3
except ImportError:
    _blake3 = None

import cleaners
import native_scanner
import ntfs
import verdict
from i18n import t

GIB = 1024 ** 3
DAY = 86400
REPARSE = 0x400
OFFLINE_OR_RECALL = 0x1000 | 0x40000 | 0x400000
SAMPLE = 256 * 1024
BLOCK = 4 * 1024 * 1024
SCHEMA_VERSION = 6
LEGACY_SCHEMA = """
CREATE TABLE files (
    id INTEGER PRIMARY KEY, path TEXT, folder TEXT, name TEXT, ext TEXT,
    kind TEXT, what TEXT, advice TEXT, reason TEXT, size INTEGER, mtime INTEGER, ctime INTEGER
);
CREATE TABLE folders (path TEXT PRIMARY KEY, parent TEXT, size INTEGER, count INTEGER);
CREATE TABLE issues (id INTEGER PRIMARY KEY, path TEXT, reason TEXT);
CREATE TABLE duplicates (id INTEGER PRIMARY KEY, digest TEXT, reclaim INTEGER, links INTEGER);
CREATE TABLE growth (id INTEGER PRIMARY KEY, previous INTEGER, delta INTEGER, change TEXT);
CREATE TABLE plan (rank INTEGER PRIMARY KEY, id INTEGER UNIQUE, estimate INTEGER, action TEXT, keep TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS files_path ON files(path);
CREATE INDEX IF NOT EXISTS files_size ON files(size DESC);
CREATE INDEX IF NOT EXISTS files_advice ON files(advice);
CREATE INDEX IF NOT EXISTS folders_parent ON folders(parent, size DESC);
CREATE INDEX IF NOT EXISTS duplicates_digest ON duplicates(digest);
"""
TABLES_SCHEMA = """
CREATE TABLE strings (id INTEGER PRIMARY KEY, val TEXT UNIQUE NOT NULL);
CREATE TABLE folders_raw (id INTEGER PRIMARY KEY, path TEXT NOT NULL, parent_id INTEGER, size INTEGER NOT NULL, count INTEGER NOT NULL);
CREATE TABLE files_raw (
    id INTEGER PRIMARY KEY, folder_id INTEGER NOT NULL, name TEXT NOT NULL, ext TEXT NOT NULL,
    kind TEXT NOT NULL, what_id INTEGER NOT NULL, advice TEXT NOT NULL, reason_id INTEGER NOT NULL,
    size INTEGER NOT NULL, mtime INTEGER NOT NULL, ctime INTEGER NOT NULL,
    block INTEGER NOT NULL DEFAULT -1
);
CREATE TABLE issues (id INTEGER PRIMARY KEY, path TEXT, reason TEXT, block INTEGER NOT NULL DEFAULT -1);
CREATE TABLE duplicates (id INTEGER PRIMARY KEY, digest TEXT, reclaim INTEGER, links INTEGER);
CREATE TABLE growth (id INTEGER PRIMARY KEY, previous INTEGER, delta INTEGER, change TEXT);
CREATE TABLE plan (rank INTEGER PRIMARY KEY, id INTEGER UNIQUE, estimate INTEGER, action TEXT, keep TEXT);
CREATE VIEW folders AS
SELECT f.path, p.path AS parent, f.size, f.count
FROM folders_raw f LEFT JOIN folders_raw p ON p.id = f.parent_id;
CREATE VIEW files AS
SELECT r.id,
       CASE WHEN substr(d.path, -1) IN ('\\', '/') THEN d.path || r.name ELSE d.path || '\\' || r.name END AS path,
       d.path AS folder,
       r.name, r.ext, r.kind,
       sw.val AS what,
       r.advice,
       sr.val AS reason,
       r.size, r.mtime, r.ctime
FROM files_raw r
LEFT JOIN folders_raw d ON d.id = r.folder_id
LEFT JOIN strings sw ON sw.id = r.what_id
LEFT JOIN strings sr ON sr.id = r.reason_id;
"""
INDEXES_SCHEMA = """
CREATE UNIQUE INDEX IF NOT EXISTS folders_path ON folders_raw(path);
CREATE INDEX IF NOT EXISTS folders_parent ON folders_raw(parent_id, size DESC);
CREATE INDEX IF NOT EXISTS files_folder ON files_raw(folder_id);
CREATE INDEX IF NOT EXISTS files_size ON files_raw(size DESC);
CREATE INDEX IF NOT EXISTS files_advice ON files_raw(advice);
CREATE INDEX IF NOT EXISTS duplicates_digest ON duplicates(digest);
"""
SCHEMA = TABLES_SCHEMA + INDEXES_SCHEMA


FILE_ID_STRIDE = 1 << 30
FOLDER_ID_STRIDE = 1 << 26
STRING_ID_STRIDE = 100_000


def id_bases(id_slot):
    slot = int(id_slot or 0)
    return slot * FILE_ID_STRIDE, slot * FOLDER_ID_STRIDE, slot * STRING_ID_STRIDE


def is_normalized(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='files_raw' "
        "UNION ALL SELECT 1 FROM sqlite_temp_master WHERE type='view' AND name='files_raw' LIMIT 1"
    ).fetchone() is not None

RECYCLABLE = (verdict.GREEN, verdict.AMBER, '可刪除', '看情況')
normal = verdict.normal


def growth_label(value):
    mapping = {'new': 'engine.growth.new', 'grown': 'engine.growth.grown', 'shrunk': 'engine.growth.shrunk',
               '新出現': 'engine.growth.new', '變大': 'engine.growth.grown', '變小': 'engine.growth.shrunk'}
    key = mapping.get(value)
    return t(key) if key else value


def plan_action_label(value):
    mapping = {'deletable': 'engine.plan.deletable', 'duplicate': 'engine.plan.duplicate',
               '可刪除': 'engine.plan.deletable', '重複副本': 'engine.plan.duplicate'}
    key = mapping.get(value)
    return t(key) if key else value


def within(path, root):
    return verdict.within(path, root)


class Policy(verdict.Judge):
    """Scan-time classifier: what a file is and whether it can be deleted."""

    def classify(self, path, meta, folder=None, name=None, ext=None, *, lower=None, info=None):
        kind, what, advice, reason = self.judge(path, meta, folder, name, ext, lower=lower, info=info)
        return kind, advice, reason, what


def link_reason(path, meta):
    """Explain why a link or cloud placeholder is skipped, naming the link target."""
    attrs = getattr(meta, 'st_file_attributes', 0)
    if attrs & REPARSE:
        try:
            target = os.readlink(path).removeprefix('\\\\?\\')
        except (OSError, ValueError):
            target = None
        kind = t('engine.link.dir') if stat.S_ISDIR(meta.st_mode) else t('engine.link.file')
        if target:
            return t('engine.link.with_target', kind=kind, target=target)
        return t('engine.link.no_target', kind=kind)
    return t('engine.link.cloud')


def unsafe_attributes(meta):
    # OneDrive folders carry a cloud reparse tag yet hold local files; see cleaners.unsafe.
    return cleaners.unsafe(meta)


def checked_stat(path, parents=False):
    if parents:
        for ancestor in reversed(Path(path).parents):
            meta = os.lstat(cleaners.extended(ancestor))
            if unsafe_attributes(meta) or not stat.S_ISDIR(meta.st_mode):
                raise OSError(t('engine.err.skip_parent', path=ancestor))
    meta = os.lstat(cleaners.extended(path))
    if unsafe_attributes(meta):
        raise OSError(t('engine.err.skip_item', path=path))
    return meta


def snapshot(meta):
    # Python 3.12's Windows path and handle stats can report different st_ctime values.
    return meta.st_size, meta.st_mtime_ns, getattr(meta, 'st_birthtime_ns', meta.st_ctime_ns)


def connect(database, *, timeout=10.0):
    connection = sqlite3.connect(database, uri=True, timeout=timeout)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA trusted_schema=OFF')
    return connection


@dataclass(slots=True)
class Frame:
    path: str
    parent: str | None
    entries: object
    info: dict
    size: int = 0
    count: int = 0


class _StoragePropertyQuery(ct.Structure):
    _fields_ = [
        ('PropertyId', wt.DWORD),
        ('QueryType', wt.DWORD),
        ('AdditionalParameters', ct.c_byte * 1),
    ]


class _DeviceSeekPenaltyDescriptor(ct.Structure):
    _fields_ = [
        ('Version', wt.DWORD),
        ('Size', wt.DWORD),
        ('IncursSeekPenalty', wt.BOOLEAN),
    ]


class _DiskExtent(ct.Structure):
    _fields_ = [
        ('DiskNumber', wt.DWORD),
        ('StartingOffset', ct.c_longlong),
        ('ExtentLength', ct.c_longlong),
    ]


class _VolumeDiskExtents(ct.Structure):
    _fields_ = [
        ('NumberOfDiskExtents', wt.DWORD),
        ('Extents', _DiskExtent * 1),
    ]


def _query_seek_penalty(handle, device_io_control) -> bool | None:
    """Query StorageDeviceSeekPenaltyProperty on an open volume or disk handle."""
    query = _StoragePropertyQuery(7, 0)
    desc = _DeviceSeekPenaltyDescriptor()
    returned = wt.DWORD()
    ok = device_io_control(
        handle,
        0x002D1400,
        ct.byref(query),
        ct.sizeof(query),
        ct.byref(desc),
        ct.sizeof(desc),
        ct.byref(returned),
        None,
    )
    if ok and returned.value >= ct.sizeof(_DeviceSeekPenaltyDescriptor):
        return bool(desc.IncursSeekPenalty)
    return None


def detect_storage_kind(path: str) -> str:
    """Detect whether path resides on an SSD, HDD, removable, network, or optical drive."""
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if drive.startswith('\\\\'):
        return 'network'
    if os.name != 'nt' or not (len(drive) == 2 and drive[1] == ':' and drive[0].isalpha()):
        return 'unknown'

    try:
        kernel = ct.WinDLL('kernel32', use_last_error=True)
        get_drive_type = kernel.GetDriveTypeW
        get_drive_type.restype = wt.UINT
        get_drive_type.argtypes = [wt.LPCWSTR]

        drive_type = get_drive_type(drive + '\\')
        if drive_type == 4:
            return 'network'
        if drive_type == 5:
            return 'optical'
        if drive_type == 6:
            return 'ssd'
        if drive_type not in (2, 3):
            return 'unknown'

        create_file = kernel.CreateFileW
        create_file.restype = wt.HANDLE
        create_file.argtypes = [
            wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE,
        ]
        device_io_control = kernel.DeviceIoControl
        device_io_control.restype = wt.BOOL
        device_io_control.argtypes = [
            wt.HANDLE, wt.DWORD, ct.c_void_p, wt.DWORD,
            ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD), ct.c_void_p,
        ]
        close_handle = kernel.CloseHandle
        close_handle.restype = wt.BOOL
        close_handle.argtypes = [wt.HANDLE]

        bad_handle = ct.c_void_p(-1).value
        seek_penalty = None
        handle = create_file(f'\\\\.\\{drive}', 0, 7, None, 3, 0, None)
        if handle not in (None, bad_handle):
            try:
                seek_penalty = _query_seek_penalty(handle, device_io_control)
                if seek_penalty is None:
                    extents = _VolumeDiskExtents()
                    returned = wt.DWORD()
                    if (
                        device_io_control(
                            handle,
                            0x00560000,
                            None,
                            0,
                            ct.byref(extents),
                            ct.sizeof(extents),
                            ct.byref(returned),
                            None,
                        )
                        and extents.NumberOfDiskExtents >= 1
                    ):
                        phys_path = f'\\\\.\\PhysicalDrive{extents.Extents[0].DiskNumber}'
                        phys_handle = create_file(phys_path, 0, 7, None, 3, 0, None)
                        if phys_handle not in (None, bad_handle):
                            try:
                                seek_penalty = _query_seek_penalty(phys_handle, device_io_control)
                            finally:
                                close_handle(phys_handle)
            finally:
                close_handle(handle)

        if seek_penalty is True:
            return 'hdd'
        if seek_penalty is False:
            return 'ssd' if drive_type == 3 else 'removable'
        return 'removable' if drive_type == 2 else 'unknown'
    except (OSError, AttributeError, ValueError):
        return 'unknown'


def scan_worker_count(path: str, storage_kind: str | None = None) -> int:
    """Return optimal directory-walk worker thread count for the target storage kind."""
    cpu = os.cpu_count() or 4
    kind = storage_kind or detect_storage_kind(path)
    counts = {
        'ssd': min(12, max(4, cpu)),
        'hdd': 2,
        'optical': 1,
        'network': 4,
        'removable': min(6, max(4, cpu)),
    }
    return counts.get(kind, min(8, max(4, cpu)))


def _walk_parallel(root, policy, exclusions, excluded_names, cancel, win_managed_msg, on_batch):
    """Traverse a directory tree in parallel using os.scandir and stream batches to on_batch."""
    work = deque([(root, None)])
    active = 0
    cond = threading.Condition()
    stop = threading.Event()
    results_queue = queue.Queue(maxsize=256)
    n_workers = scan_worker_count(root)
    worker_errors = []

    def worker():
        nonlocal active
        while not (cancel.is_set() or stop.is_set()):
            with cond:
                while not work and active > 0 and not (cancel.is_set() or stop.is_set()):
                    cond.wait(timeout=0.05)
                if cancel.is_set() or stop.is_set() or not work:
                    break
                dir_path, parent_path = work.pop()
                active += 1
            dir_size = 0
            dir_count = 0
            file_batch = []
            issues_batch = []
            subdirs = []
            try:
                try:
                    info = policy.folder(dir_path)
                    with os.scandir(cleaners.extended(dir_path)) as it:
                        for entry in it:
                            if cancel.is_set() or stop.is_set():
                                break
                            entry_path = os.path.join(dir_path, entry.name)
                            lower_name = entry.name.lower()
                            if lower_name in {'$recycle.bin', 'system volume information'}:
                                issues_batch.append((entry_path, win_managed_msg))
                                continue
                            if lower_name in excluded_names and normal(entry_path) in exclusions:
                                continue
                            try:
                                meta = entry.stat(follow_symlinks=False)
                                if unsafe_attributes(meta) or entry.is_symlink():
                                    issues_batch.append((entry_path, link_reason(entry_path, meta)))
                                elif stat.S_ISDIR(meta.st_mode):
                                    subdirs.append((entry_path, dir_path))
                                elif stat.S_ISREG(meta.st_mode):
                                    ext = os.path.splitext(lower_name)[1]
                                    kind, advice, reason, what = policy.classify(
                                        entry_path, meta, dir_path, entry.name, ext, lower=lower_name, info=info
                                    )
                                    sz = meta.st_size
                                    file_batch.append((
                                        entry.name, ext, kind, what, advice, reason,
                                        sz, meta.st_mtime_ns, getattr(meta, 'st_birthtime_ns', meta.st_ctime_ns),
                                    ))
                                    dir_size += sz
                                    dir_count += 1
                            except OSError as error:
                                issues_batch.append((entry_path, error))
                except OSError as error:
                    issues_batch.append((dir_path, error))
            except Exception as exc:
                worker_errors.append(exc)
                stop.set()
            finally:
                with cond:
                    if subdirs and not (cancel.is_set() or stop.is_set()):
                        work.extend(subdirs)
                    active -= 1
                    cond.notify_all()
            if not stop.is_set():
                item = (dir_path, parent_path, dir_size, dir_count, file_batch, issues_batch)
                while not stop.is_set():
                    try:
                        results_queue.put(item, timeout=0.05)
                        break
                    except queue.Full:
                        continue

    def run_workers():
        threads = [threading.Thread(target=worker, daemon=True) for _ in range(n_workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        results_queue.put(None)

    feeder = threading.Thread(target=run_workers, daemon=True)
    feeder.start()
    try:
        while True:
            item = results_queue.get()
            if item is None:
                break
            on_batch(*item)
    finally:
        stop.set()
        with cond:
            cond.notify_all()
        while feeder.is_alive():
            try:
                results_queue.get_nowait()
            except queue.Empty:
                feeder.join(timeout=0.05)
        feeder.join(timeout=1.0)
    if worker_errors:
        raise worker_errors[0]


def scan(connection, roots, cancel, progress, exclusions=(), *, fast=False, stage=None, trace=None, conflict_trace=None, phase=None, cache_dir=None, id_slot=0):
    connection.execute('PRAGMA journal_mode=WAL')
    connection.execute('PRAGMA synchronous=FULL')
    connection.execute('PRAGMA temp_store=MEMORY')
    connection.execute('PRAGMA cache_size=-65536')
    return _scan_core(
        connection, roots, cancel, progress, exclusions,
        fast=fast, stage=stage, trace=trace, conflict_trace=conflict_trace, phase=phase, cache_dir=cache_dir,
        id_slot=id_slot,
    )


def _scan_core(connection, roots, cancel, progress, exclusions=(), *, fast=False, stage=None, trace=None, conflict_trace=None, phase=None, cache_dir=None, id_slot=0):
    connection.executescript(TABLES_SCHEMA)
    connection.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
    id_slot = int(id_slot or 0)
    file_base, folder_base, string_base = id_bases(id_slot)
    policy = Policy()
    exclusions = {normal(path) for path in exclusions}
    excluded_names = {os.path.basename(path) for path in exclusions}
    win_managed_msg = t('engine.skip.windows_managed')
    files = []
    issues = []
    folder_parent = {}
    totals = {}
    string_ids = {}
    folder_ids = {}
    postorder = True
    count = total = skipped = 0
    next_file_id = file_base + 1
    next_issue_id = file_base + 1
    next_update = 0

    write_seconds = 0.0
    write_batches = 0

    def sid(text):
        idx = string_ids.get(text)
        if idx is None:
            idx = string_base + len(string_ids)
            if id_slot > 0 and idx >= string_base + STRING_ID_STRIDE:
                raise OverflowError('string id overflow for drive slot')
            string_ids[text] = idx
        return idx

    def fid(folder_path):
        idx = folder_ids.get(folder_path)
        if idx is None:
            idx = folder_base + len(folder_ids)
            if id_slot > 0 and idx >= folder_base + FOLDER_ID_STRIDE:
                raise OverflowError('folder id overflow for drive slot')
            folder_ids[folder_path] = idx
        return idx

    def issue(path, reason):
        nonlocal skipped, next_issue_id
        skipped += 1
        if skipped <= 200:
            issues.append((next_issue_id, path, str(reason)))
            next_issue_id += 1

    def flush_files():
        nonlocal write_seconds, write_batches
        if files:
            if trace:
                started = time.perf_counter()
            connection.executemany(
                'INSERT INTO files_raw(id, folder_id, name, ext, kind, what_id, advice, reason_id, size, mtime, ctime) '
                'VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                files,
            )
            if trace:
                write_seconds += time.perf_counter() - started
                write_batches += 1
            files.clear()

    def on_batch(dir_path, parent_path, dir_size, dir_count, file_batch, issues_batch):
        nonlocal count, total, next_update, next_file_id
        folder_id = fid(dir_path)
        folder_parent[dir_path] = parent_path
        totals[dir_path] = [dir_size, dir_count]
        if file_batch:
            if id_slot > 0 and next_file_id + len(file_batch) > file_base + FILE_ID_STRIDE:
                raise OverflowError('file id overflow for drive slot')
            for name, ext, kind, what, advice, reason, sz, mt, ct in file_batch:
                files.append((next_file_id, folder_id, name, ext, kind, sid(what), advice, sid(reason), sz, mt, ct))
                next_file_id += 1
            count += dir_count
            total += dir_size
        if issues_batch:
            for ipath, ireason in issues_batch:
                issue(ipath, ireason)
        if len(files) >= 16384:
            flush_files()
        now = time.monotonic()
        if now >= next_update:
            progress(count, total, skipped, dir_path)
            next_update = now + 0.2

    def finish_root():
        nonlocal write_seconds, write_batches
        flush_files()
        trace('root_done', root=root, files=count - count_before, skipped=skipped - skipped_before,
              seconds=time.perf_counter() - root_started, walk_classify_write_seconds=time.perf_counter() - walk_started,
              file_insert_seconds=write_seconds, file_insert_batches=write_batches)
        write_seconds = 0.0
        write_batches = 0

    # Eliminate overlapping roots before walking them, normalizing drive letters to uppercase.
    def _canon_abs(path):
        abs_path = os.path.abspath(path)
        if len(abs_path) >= 2 and abs_path[1] == ':' and abs_path[0].isalpha():
            return abs_path[0].upper() + abs_path[1:]
        return abs_path

    normalized = sorted({normal(path): _canon_abs(path) for path in roots}.items(),
                        key=lambda pair: len(pair[0]))
    selected = {}
    for location, path in normalized:
        if not any(within(location, previous) for previous in selected):
            selected[location] = path

    for root in selected.values():
        if cancel.is_set():
            break
        if trace:
            root_started = time.perf_counter()
            count_before, skipped_before = count, skipped
            trace('root_start', root=root)
        try:
            if not stat.S_ISDIR(checked_stat(root, parents=True).st_mode) or normal(root) in exclusions:
                raise OSError(t('engine.err.need_dir'))
        except OSError as error:
            issue(root, error)
            if trace:
                trace('root_skipped', root=root, reason=str(error))
            continue
        scandir = os.scandir
        drive, suffix = os.path.splitdrive(root)
        method = t('engine.method.standard')
        if fast and len(drive) == 2 and drive[1] == ':' and suffix == os.sep:
            last_stage = 0

            def mft_progress(done, estimated):
                nonlocal last_stage
                now = time.monotonic()
                if stage and now - last_stage >= 0.35:
                    stage(root, t('engine.method.mft_progress', done=done, estimated=estimated), False)
                    last_stage = now
                if phase and done == estimated:
                    phase('merge')

            if stage:
                stage(root, t('engine.method.mft_opening'), False)
            try:
                index = ntfs.open_index(root, cancel, mft_progress, trace=trace, conflict_trace=conflict_trace, cache_dir=cache_dir)
                if index is None or cancel.is_set():
                    break
                scandir = index.scandir
                method = t('engine.method.mft_fast')
            except ntfs.UnsupportedMft as error:
                method = t('engine.method.standard_reason', reason=error)
            except OSError as error:
                code = getattr(error, 'winerror', None)
                reason = t('engine.method.mft_admin') if code in (5, 1314) else t('engine.method.mft_read_err', err=code or error)
                method = t('engine.method.standard_reason', reason=reason)
        elif fast:
            method = t('engine.method.mft_ntfs_only')
        if trace:
            walk_started = time.perf_counter()
            trace('method', root=root, method='directory' if scandir is os.scandir else 'mft', detail=method)
        if stage:
            stage(root, method, True)

        if scandir is os.scandir:
            postorder = False
            _walk_parallel(root, policy, exclusions, excluded_names, cancel, win_managed_msg, on_batch)
            if trace:
                finish_root()
            continue

        try:
            stack = [Frame(root, None, scandir(root), policy.folder(root))]
        except OSError as error:
            issue(root, error)
            continue
        try:
            while stack and not cancel.is_set():
                frame = stack[-1]
                now = time.monotonic()
                if now >= next_update:
                    progress(count, total, skipped, frame.path)
                    next_update = now + 0.2
                try:
                    entry = next(frame.entries, None)
                except OSError as error:
                    issue(frame.path, error)
                    entry = None
                if entry is None:
                    frame.entries.close()
                    stack.pop()
                    folder_parent[frame.path] = frame.parent
                    totals[frame.path] = [frame.size, frame.count]
                    continue
                lower_name = entry.name.lower()
                if lower_name in {'$recycle.bin', 'system volume information'}:
                    issue(entry.path, win_managed_msg)
                    continue
                if lower_name in excluded_names and normal(entry.path) in exclusions:
                    continue
                try:
                    meta = entry.stat(follow_symlinks=False)
                    if unsafe_attributes(meta) or entry.is_symlink():
                        issue(entry.path, link_reason(entry.path, meta))
                    elif stat.S_ISDIR(meta.st_mode):
                        stack.append(Frame(entry.path, frame.path, scandir(entry.path), policy.folder(entry.path)))
                    elif stat.S_ISREG(meta.st_mode):
                        ext = os.path.splitext(lower_name)[1]
                        kind, advice, reason, what = policy.classify(
                            entry.path, meta, frame.path, entry.name, ext, lower=lower_name, info=frame.info
                        )
                        if id_slot > 0 and next_file_id >= file_base + FILE_ID_STRIDE:
                            raise OverflowError('file id overflow for drive slot')
                        files.append((next_file_id, fid(frame.path), entry.name, ext, kind, sid(what), advice,
                                      sid(reason), *snapshot(meta)))
                        next_file_id += 1
                        count += 1
                        total += meta.st_size
                        frame.count += 1
                        frame.size += meta.st_size
                except OSError as error:
                    issue(entry.path, error)
                if len(files) >= 16384:
                    flush_files()
        finally:
            while stack:
                frame = stack.pop()
                frame.entries.close()
                folder_parent[frame.path] = frame.parent
                totals[frame.path] = [frame.size, frame.count]
        if trace:
            finish_root()

    if trace:
        started = time.perf_counter()
    if phase:
        phase('folders')
    flush_files()
    if issues:
        connection.executemany('INSERT INTO issues(id, path, reason) VALUES (?, ?, ?)', issues)
    # MFT traversal closes children before parents, including cancellation unwinding.
    # Parallel directory workers may deliver folders in either order.
    paths = folder_parent if postorder else sorted(folder_parent, key=len, reverse=True)
    for path in paths:
        parent = folder_parent[path]
        if parent is not None and parent in totals:
            sz, cnt = totals[path]
            totals[parent][0] += sz
            totals[parent][1] += cnt
    if totals:
        for path in totals:
            fid(path)
        connection.executemany(
            'INSERT INTO folders_raw(id, path, parent_id, size, count) VALUES (?,?,?,?,?)',
            ((folder_ids[path], path, folder_ids.get(folder_parent[path]), sz, cnt) for path, (sz, cnt) in totals.items()),
        )
    if string_ids:
        connection.executemany(
            'INSERT INTO strings(id, val) VALUES (?,?)',
            ((idx, text) for text, idx in string_ids.items()),
        )
    if trace:
        trace('folder_totals', seconds=time.perf_counter() - started, folders=len(totals))
        started = time.perf_counter()
    if phase:
        phase('indexes')
    for statement in INDEXES_SCHEMA.strip().rstrip(';').split(';'):
        connection.execute(statement)
    if trace:
        trace('sqlite_indexes', seconds=time.perf_counter() - started)
        started = time.perf_counter()
    if phase:
        phase('commit')
    connection.commit()
    if trace:
        trace('commit', seconds=time.perf_counter() - started)
    return count, total, skipped


_REAL_SCAN = scan


def scan_to_file(
    destination,
    roots,
    cancel,
    progress,
    exclusions=(),
    *,
    fast=False,
    stage=None,
    trace=None,
    conflict_trace=None,
    phase=None,
    cache_dir=None,
    previous_db=None,
    preview_db=None,
    on_preview=None,
    force_python=False,
    id_slot=0,
):
    """Scan roots directly into a SQLite destination file using the native Rust engine when available."""
    dest_path = Path(destination)
    if not force_python and scan is _REAL_SCAN and native_scanner.find_binary() is not None:
        config = native_scanner.build_config(
            roots,
            dest_path,
            exclusions,
            fast=fast,
            preview_db=preview_db,
            previous_db=previous_db,
            trace=trace is not None,
            conflict_trace=conflict_trace is not None or trace is not None,
            schema_version=SCHEMA_VERSION,
            id_slot=id_slot,
        )
        return native_scanner.run_native_scan(
            config,
            cancel,
            progress,
            stage=stage,
            phase=phase,
            trace=trace,
            conflict_trace=conflict_trace,
            on_preview=on_preview,
        )

    methods = {}

    def stage_wrapper(root, message, selected):
        if selected and root:
            methods[root] = message
        if stage:
            stage(root, message, selected)

    connection = sqlite3.connect(str(dest_path))
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('PRAGMA trusted_schema=OFF')
        if scan is _REAL_SCAN:
            connection.execute('PRAGMA journal_mode=OFF')
            connection.execute('PRAGMA synchronous=OFF')
            connection.execute('PRAGMA temp_store=MEMORY')
            connection.execute('PRAGMA cache_size=-131072')
            connection.execute('PRAGMA locking_mode=EXCLUSIVE')
            count, total, skipped = _scan_core(
                connection,
                roots,
                cancel,
                progress,
                exclusions,
                fast=fast,
                stage=stage_wrapper,
                trace=trace,
                conflict_trace=conflict_trace,
                phase=phase,
                cache_dir=cache_dir,
                id_slot=id_slot,
            )
            connection.execute('PRAGMA locking_mode=NORMAL')
            connection.execute('PRAGMA journal_mode=DELETE')
        else:
            count, total, skipped = scan(
                connection,
                roots,
                cancel,
                progress,
                exclusions,
                fast=fast,
                stage=stage_wrapper,
                trace=trace,
                conflict_trace=conflict_trace,
                phase=phase,
                cache_dir=cache_dir,
                id_slot=id_slot,
            )
    finally:
        connection.close()
    try:
        with dest_path.open('r+b') as stream:
            os.fsync(stream.fileno())
    except OSError:
        pass
    return count, total, skipped, {'methods': methods, 'incremental': False, 'cancelled': cancel.is_set()}


class Cancelled(Exception):
    pass


def checked_file(row):
    meta = checked_stat(row['path'], parents=True)
    if not stat.S_ISREG(meta.st_mode) or snapshot(meta) != (row['size'], row['mtime'], row['ctime']):
        raise OSError(t('engine.err.changed_since_scan'))
    return meta


def _new_hasher(full):
    if _blake3 is not None:
        return _blake3(max_threads=_blake3.AUTO) if full else _blake3()
    return hashlib.sha256()


def fingerprint_algorithm():
    return 'blake3' if _blake3 is not None else 'sha256'


def fingerprint(row, cancel, full):
    if cancel.is_set():
        raise Cancelled
    meta = checked_file(row)
    identity = (meta.st_dev, meta.st_ino)
    digest = _new_hasher(full)
    with open(cleaners.extended(row['path']), 'rb') as stream:
        current = os.fstat(stream.fileno())
        if (current.st_dev, current.st_ino) != identity or snapshot(current) != snapshot(meta):
            raise OSError(t('engine.err.changed_on_open'))
        if full:
            while data := stream.read(BLOCK):
                if cancel.is_set():
                    raise Cancelled
                digest.update(data)
        else:
            for offset in sorted({0, max(0, (meta.st_size - SAMPLE) // 2), max(0, meta.st_size - SAMPLE)}):
                stream.seek(offset)
                digest.update(stream.read(SAMPLE))
        current = os.fstat(stream.fileno())
        if snapshot(current) != snapshot(meta):
            raise OSError(t('engine.err.changed_during_compare'))
    current = checked_file(row)
    if (current.st_dev, current.st_ino) != identity:
        raise OSError(t('engine.err.replaced_during_compare'))
    return digest.hexdigest(), identity if meta.st_ino else ('path', row['path']), meta.st_nlink


def _iter_candidate_chunks(candidates, chunk_limit=64):
    """Yield (first_path, [(size, [row, ...]), ...]) batches of size groups up to chunk_limit rows."""
    batch = []
    batch_rows = 0
    first_path = None
    for size, rows in groupby(candidates, key=lambda row: row['size']):
        group = list(rows)
        if not group:
            continue
        if first_path is None:
            first_path = group[0]['path']
        batch.append((size, group))
        batch_rows += len(group)
        if batch_rows >= chunk_limit:
            yield first_path, batch
            batch = []
            batch_rows = 0
            first_path = None
    if batch:
        yield first_path, batch


def compare(connection, minimum, cancel, progress, *, read_first=False):
    """Find identical files. read_first reads the whole candidate list before hashing, so a scan shared with
    another process is not locked for the minutes the hashing takes."""
    skipped = []
    checked = groups = reclaim = 0
    next_update = 0
    if is_normalized(connection):
        candidates = connection.execute('''
            SELECT r.id,
                   CASE WHEN substr(d.path, -1) IN ('\\', '/') THEN d.path || r.name ELSE d.path || '\\' || r.name END AS path,
                   r.size, r.mtime, r.ctime
            FROM files_raw r
            JOIN folders_raw d ON d.id = r.folder_id
            WHERE r.size IN (
                SELECT size FROM files_raw WHERE size >= ? GROUP BY size HAVING count(*) > 1
            ) ORDER BY r.size DESC, r.id
        ''', (max(1, minimum),))
    else:
        candidates = connection.execute('''
            SELECT * FROM files WHERE size IN (
                SELECT size FROM files WHERE size >= ? GROUP BY size HAVING count(*) > 1
            ) ORDER BY size DESC, id
        ''', (max(1, minimum),))
    if read_first:
        candidates = candidates.fetchall()

    def update(path):
        nonlocal next_update
        if cancel.is_set():
            raise Cancelled
        now = time.monotonic()
        if now >= next_update:
            progress(checked, groups, reclaim, path)
            next_update = now + 0.25

    def sample_one(row):
        if cancel.is_set():
            raise Cancelled
        return fingerprint(row, cancel, False)

    connection.execute('DELETE FROM duplicates')
    pool = None
    try:
        for first_path, batch in _iter_candidate_chunks(candidates):
            if cancel.is_set():
                raise Cancelled
            if pool is None:
                sample_workers = min(4, max(2, scan_worker_count(first_path)))
                pool = ThreadPoolExecutor(max_workers=sample_workers)
            futures = [
                (size, row, pool.submit(sample_one, row))
                for size, group in batch
                for row in group
            ]
            sampled_by_size = defaultdict(lambda: defaultdict(list))
            seen_by_size = defaultdict(set)
            for size, row, future in futures:
                update(row['path'])
                try:
                    digest, identity, links = future.result()
                    if identity not in seen_by_size[size]:
                        sampled_by_size[size][digest].append((row, identity, links))
                        seen_by_size[size].add(identity)
                    checked += 1
                except OSError as error:
                    skipped.append((row['path'], str(error)))
            for size, _ in batch:
                sampled = sampled_by_size.get(size)
                if not sampled:
                    continue
                for bucket in sampled.values():
                    if len(bucket) < 2:
                        continue
                    verified = defaultdict(list)
                    for row, expected, _ in bucket:
                        update(row['path'])
                        try:
                            digest, identity, links = fingerprint(row, cancel, True)
                            if identity != expected:
                                raise OSError(t('engine.err.replaced_after_sample'))
                            verified[digest].append((row['id'], links))
                        except OSError as error:
                            skipped.append((row['path'], str(error)))
                    for digest, matches in verified.items():
                        if len(matches) < 2:
                            continue
                        linked = sum(links != 1 for _, links in matches)
                        estimate = (len(matches) - max(1, linked)) * size
                        connection.executemany(
                            'INSERT INTO duplicates VALUES (?,?,?,?)',
                            ((file_id, digest, estimate, links) for file_id, links in matches),
                        )
                        groups += 1
                        reclaim += estimate
        if cancel.is_set():
            raise Cancelled
        connection.execute('DELETE FROM plan')
    except BaseException:
        connection.rollback()
        raise
    finally:
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)
    connection.commit()
    return checked, groups, reclaim, len(skipped), skipped[:200]


def scan_roots(connection):
    if is_normalized(connection):
        return sorted(normal(row['path']) for row in connection.execute('SELECT path FROM folders_raw WHERE parent_id IS NULL'))
    return sorted(normal(row['path']) for row in connection.execute('SELECT path FROM folders WHERE parent IS NULL'))


BASELINE_KEEP = 5
STALE_TEMP_SECONDS = 6 * 3600  # a baseline temp this old is a leftover from a crash, not a write in progress
# Version 1 stored every full path (larger than the scan itself); version 2 stores an
# 8-byte key per path. Version 3 is the automatic history: every kept scan of one scope in
# a single file, where a file whose size did not change between scans is stored once.
# All are read, so baselines exported by older versions still work.
BASELINE_VERSION = 2
HISTORY_VERSION = 3
BASELINE_VERSIONS = (1, 2, 3)


class _CorruptBaseline(ValueError):
    """Raised when a packed baseline group cannot be unpacked safely."""


@dataclass(frozen=True)
class Snapshot:
    """One scan inside a baseline history file; equal by scan time, as the file is rewritten."""
    path: Path = field(compare=False)
    captured: int


def path_key(path):
    """A 64-bit key for a path, case-insensitive like Windows paths."""
    digest = hashlib.blake2b(path.lower().encode('utf-8', 'surrogatepass'), digest_size=8).digest()
    return int.from_bytes(digest, 'little', signed=True)


def scope_hash(roots):
    key = '\n'.join(sorted(normal(path) for path in roots))
    return hashlib.sha256(key.encode('utf-8')).hexdigest()[:12]


def baselines_dir(directory):
    return Path(directory) / 'baselines'


def _stamp(path):
    try:
        return int(path.stem.rsplit('-', 1)[1])
    except (IndexError, ValueError):
        return -1


def history_files(folder, scope):
    """History files of one scope, newest first. Normally one; an older one stays only
    while it was open elsewhere when a newer one replaced it."""
    return sorted(Path(folder).glob(f'history-{scope}-*.diskscan'), key=_stamp, reverse=True)


def _loose_baselines(folder, scope):
    """[(captured, Path)] of single-scan automatic baselines written by versions up to 0.3.6."""
    found = []
    for path in Path(folder).glob(f'auto-{scope}-*.diskscan'):
        connection = None
        try:
            connection = connect(path.resolve().as_uri() + '?mode=ro')
            meta = connection.execute('SELECT version, captured FROM baseline_meta LIMIT 1').fetchone()
            if meta and meta['version'] in (1, 2):
                found.append((meta['captured'], path))
        except (OSError, sqlite3.Error):
            continue
        finally:
            if connection is not None:
                connection.close()
    return found


def _history_snapshots(path):
    connection = connect(Path(path).resolve().as_uri() + '?mode=ro')
    try:
        return [(row[0], row[1]) for row in connection.execute('SELECT id, captured FROM baseline_snapshots ORDER BY id')]
    finally:
        connection.close()


def list_baselines(directory, roots, exclude_date=None):
    """Return [(captured_ns, source), ...] newest-first for matching scan roots.

    A source is a Snapshot in the history file or the Path of an older single-scan file;
    compare_baseline takes either.
    """
    if not roots:
        return []
    folder = baselines_dir(directory)
    if not folder.is_dir():
        return []
    scope = scope_hash(roots)
    found = {}
    for history in history_files(folder, scope):
        try:
            for _, captured in _history_snapshots(history):
                found.setdefault(captured, Snapshot(history, captured))
            break
        except (OSError, sqlite3.Error):
            continue
    for captured, path in _loose_baselines(folder, scope):
        found.setdefault(captured, path)
    return sorted(((captured, source) for captured, source in found.items() if captured != exclude_date),
                  key=lambda item: item[0], reverse=True)


def _days_to_keep(captured_values, keep):
    """Keep the newest scan of each day, for the last `keep` days that have one: five scans
    in one afternoon would otherwise push out last week, which is what growth is about."""
    days, kept = set(), set()
    for captured in sorted(captured_values, reverse=True):
        day = datetime.fromtimestamp(captured / 1e9).date()
        if day not in days and len(days) < keep:
            days.add(day)
            kept.add(captured)
    return kept


def prune_baselines(directory, roots, keep=BASELINE_KEEP):
    """Remove leftovers: temp files, replaced history files and single-scan baselines that
    the history already holds or that are past the days kept."""
    folder = baselines_dir(directory)
    if not folder.is_dir():
        return
    # Only leftovers: a recent temp may be a history or trend file another scan is writing right now.
    cutoff = time.time() - STALE_TEMP_SECONDS
    for temp in folder.glob('*.tmp'):
        try:
            if temp.stat().st_mtime < cutoff:
                temp.unlink(missing_ok=True)
        except OSError:
            pass
    if not roots:
        return
    scope = scope_hash(roots)
    stale = history_files(folder, scope)[1:]
    for old in stale:
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass  # open in a comparison right now; removed next time
    entries = list_baselines(directory, roots)
    kept = _days_to_keep([captured for captured, _ in entries], keep)
    in_history = {captured for captured, source in entries if isinstance(source, Snapshot)}
    for captured, path in _loose_baselines(folder, scope):
        if captured in in_history or captured not in kept:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def _scan_keys(connection, cancel):
    """Batches of (path key, size) for every file of a scan database."""
    if is_normalized(connection):
        folders = {fid: (path if path.endswith(('\\', '/')) else path + '\\')
                   for fid, path in connection.execute('SELECT id, path FROM folders_raw')}
        source = connection.execute('SELECT folder_id, name, size FROM files_raw')
        while batch := source.fetchmany(8192):
            if cancel is not None and cancel.is_set():
                raise Cancelled
            # Two paths sharing a 64-bit key is about a one-in-ten-million chance per scan; the
            # first one wins and the other shows as new, which only affects the growth list.
            yield [(path_key(folders[fid] + name), size) for fid, name, size in batch if fid in folders]
    else:
        source = connection.execute('SELECT path, size FROM files')
        while batch := source.fetchmany(8192):
            if cancel is not None and cancel.is_set():
                raise Cancelled
            yield [(path_key(path), size) for path, size in batch]


def _baseline_keys(path, cancel):
    """Batches of (path key, size) from a single-scan baseline of version 1 or 2."""
    connection = connect(Path(path).resolve().as_uri() + '?mode=ro')
    try:
        version = connection.execute('SELECT version FROM baseline_meta LIMIT 1').fetchone()[0]
        column = 'path' if version == 1 else 'key'
        source = connection.execute(f'SELECT {column}, size FROM baseline_files')
        while batch := source.fetchmany(8192):
            if cancel is not None and cancel.is_set():
                raise Cancelled
            yield [(path_key(key) if version == 1 else key, size) for key, size in batch]
    finally:
        connection.close()


def _shuffle(values):
    """Bytes of an array, grouped by byte position: the high bytes of small numbers are all
    zero, so they end up together and compress to almost nothing."""
    if sys.byteorder == 'big':
        values.byteswap()
    raw = values.tobytes()
    width = values.itemsize
    return zlib.compress(b''.join(raw[i::width] for i in range(width)), 6)


def _unshuffle(data, count, typecode):
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise _CorruptBaseline('Invalid packed group count')
    values = array(typecode)
    width = values.itemsize
    try:
        data = zlib.decompress(data)
    except zlib.error as error:
        raise _CorruptBaseline(str(error)) from error
    if len(data) != count * width:
        raise _CorruptBaseline('Corrupt packed group length')
    if count == 0:
        return values
    raw = bytearray(count * width)
    for i in range(width):
        raw[i::width] = data[i * count:(i + 1) * count]
    values.frombytes(bytes(raw))
    if sys.byteorder == 'big':
        values.byteswap()
    return values


PACK_BATCH = 65536
# SQLite settings while a baseline history is written (KiB). With the scan's 2.4 million keys
# held in temp tables in memory and 256 MB caches the save peaked at 704 MB; with temp tables on
# disk and 32 MB caches it peaks at 238 MB and takes about 10% longer (29 s instead of 27 s on
# the developer's 2.4-million-file history). The file it writes is byte for byte the same.
HISTORY_CACHE_KIB = 32768
HISTORY_TEMP_STORE = 'FILE'
HISTORY_TEMP_CACHE_KIB = 32768


def _pack(rows):
    """(count, first key, keys, sizes) for rows of (key, size) in key order, or None if there
    are none. Keys are random 64-bit numbers, so sorted they are stored as the gap to the
    previous one (about 5.4 bytes each at 2.4 million files) instead of 8 bytes.

    rows may be a list or a cursor. A cursor is read in batches straight into two arrays of
    16 bytes per file; a list of row tuples of 2.4 million files would take about 300 MB.
    """
    keys, sizes = array('q'), array('q')  # keys are signed SQLite integers; their sorted gaps are not
    fetch = getattr(rows, 'fetchmany', None)
    batches = iter(lambda: fetch(PACK_BATCH), []) if fetch else (rows,)
    try:
        for batch in batches:
            for key, size in batch:
                keys.append(key)
                sizes.append(size)
    finally:
        if fetch:
            rows.close()  # an open statement keeps its temp table locked against DROP
    if not keys:
        return None
    gaps = array('Q', map(operator.sub, islice(keys, 1, None), keys))
    return len(keys), keys[0], _shuffle(gaps), _shuffle(sizes)


def _unpack(count, first, keys, sizes):
    """Rows of (key, size) back from _pack."""
    if (not isinstance(count, int) or isinstance(count, bool) or count < 1
            or not isinstance(first, int) or isinstance(first, bool)):
        raise _CorruptBaseline('Invalid packed group header')
    return zip(accumulate(_unshuffle(keys, count - 1, 'Q'), initial=first), _unshuffle(sizes, count, 'q'))


def _create_history(history, roots):
    history.executescript(f'''
        CREATE TABLE baseline_meta (version INTEGER, captured INTEGER);
        CREATE TABLE baseline_roots (path TEXT PRIMARY KEY);
        CREATE TABLE baseline_snapshots (id INTEGER PRIMARY KEY, captured INTEGER NOT NULL UNIQUE);
        -- Files of the same path and size in snapshots `since` through `until` (NULL: still in the
        -- newest), packed by _pack. A file that did not change between scans is stored once.
        -- A snapshot is every group whose range holds it.
        CREATE TABLE baseline_groups (since INTEGER NOT NULL, until INTEGER, count INTEGER NOT NULL,
                                      first INTEGER NOT NULL, keys BLOB NOT NULL, sizes BLOB NOT NULL);
        INSERT INTO baseline_meta VALUES ({HISTORY_VERSION}, 0);
    ''')
    history.executemany('INSERT INTO baseline_roots VALUES (?)', ((path,) for path in roots))


def _add_group(history, since, until, rows):
    packed = _pack(rows)
    if packed is not None:
        history.execute('INSERT INTO baseline_groups VALUES (?, ?, ?, ?, ?, ?)', (since, until, *packed))


def _append_snapshot(history, captured, batches, cancel=None):
    """Add one scan to the history, keeping files unchanged since the newest snapshot as they are."""
    if cancel is not None and cancel.is_set():
        raise Cancelled
    previous = history.execute('SELECT max(id) FROM baseline_snapshots').fetchone()[0]
    current = (previous or 0) + 1
    history.executescript('''
        CREATE TEMP TABLE scan_now (key INTEGER PRIMARY KEY, size INTEGER NOT NULL);
        CREATE TEMP TABLE open_now (key INTEGER PRIMARY KEY, size INTEGER NOT NULL, since INTEGER NOT NULL);
    ''')
    try:
        for batch in batches:
            if cancel is not None and cancel.is_set():
                raise Cancelled
            history.executemany('INSERT OR IGNORE INTO scan_now VALUES (?, ?)', batch)
        groups = history.execute('SELECT rowid, since, count, first, keys, sizes FROM baseline_groups '
                                 'WHERE until IS NULL').fetchall()
        for _, since, *packed in groups:
            if cancel is not None and cancel.is_set():
                raise Cancelled
            history.executemany(f'INSERT OR IGNORE INTO open_now VALUES (?, ?, {int(since)})', _unpack(*packed))
        # Each open group splits into the files that are unchanged now and those that ended with
        # the previous snapshot; the rest of the scan is new.
        history.executemany('DELETE FROM baseline_groups WHERE rowid = ?', ((group[0],) for group in groups))
        same = 'EXISTS (SELECT 1 FROM scan_now n WHERE n.key = o.key AND n.size = o.size)'
        for since in sorted({group[1] for group in groups}):
            if cancel is not None and cancel.is_set():
                raise Cancelled
            for until, test in ((None, same), (previous, f'NOT {same}')):
                _add_group(history, since, until, history.execute(
                    f'SELECT o.key, o.size FROM open_now o WHERE o.since = ? AND {test} ORDER BY o.key', (since,)))
        if cancel is not None and cancel.is_set():
            raise Cancelled
        _add_group(history, current, None, history.execute('''
            SELECT n.key, n.size FROM scan_now n WHERE NOT EXISTS (
                SELECT 1 FROM open_now o WHERE o.key = n.key AND o.size = n.size) ORDER BY n.key
        '''))
        history.execute('INSERT INTO baseline_snapshots VALUES (?, ?)', (current, captured))
        history.execute('UPDATE baseline_meta SET captured = ?', (captured,))
    finally:
        history.executescript('DROP TABLE IF EXISTS scan_now; DROP TABLE IF EXISTS open_now;')


def _prune_history(history, keep):
    snapshots = dict(history.execute('SELECT captured, id FROM baseline_snapshots').fetchall())
    kept = _days_to_keep(snapshots, keep)
    dropped = [snapshots[captured] for captured in snapshots if captured not in kept]
    if not dropped:
        return
    history.executemany('DELETE FROM baseline_snapshots WHERE id = ?', ((sid,) for sid in dropped))
    history.execute('''
        DELETE FROM baseline_groups WHERE NOT EXISTS (
            SELECT 1 FROM baseline_snapshots s WHERE s.id >= since AND s.id <= coalesce(until, s.id))
    ''')


def _load_snapshot(connection, sid, cancel):
    """Unpack snapshot `sid` of the attached history into temp.baseline_now(key, size)."""
    connection.execute('CREATE TEMP TABLE baseline_now (key INTEGER PRIMARY KEY, size INTEGER NOT NULL)')
    groups = connection.execute('SELECT count, first, keys, sizes FROM previous.baseline_groups '
                                'WHERE since <= ? AND coalesce(until, ?) >= ?', (sid, sid, sid))
    for packed in groups.fetchall():
        if cancel.is_set():
            raise Cancelled
        connection.executemany('INSERT OR IGNORE INTO temp.baseline_now VALUES (?, ?)', _unpack(*packed))


TREND_DEPTH = 4  # scan root plus three folder levels, e.g. C:\Users\name\Downloads
TREND_MINIMUM = 1024 ** 2  # smaller folders cannot matter in a "grew the most" list


def trends_dir(directory):
    return Path(directory) / 'trends'


def save_trend_summary(connection, directory, scan_date):
    """Store the total and per-folder sizes of one scan in a small file for the dashboard.

    The folders table already holds each folder's total, so only the top levels are read,
    never the file list. A folder above the deepest level counts only what its listed
    subfolders do not, so no byte appears twice.
    """
    roots = scan_roots(connection)
    if not roots:
        return None
    folder = trends_dir(directory)
    scope = scope_hash(roots)
    target = folder / f'{scope}-{scan_date}.json'
    if target.is_file():
        return target
    if is_normalized(connection):
        rows = connection.execute('''
            WITH RECURSIVE top(id, path, parent, size, depth) AS (
                SELECT id, path, NULL, size, 1 FROM folders_raw WHERE parent_id IS NULL
                UNION ALL
                SELECT f.id, f.path, top.path, f.size, top.depth + 1 FROM folders_raw f JOIN top ON f.parent_id = top.id
                WHERE top.depth < ?)
            SELECT path, parent, size, depth FROM top''', (TREND_DEPTH,)).fetchall()
    else:
        rows = connection.execute('''
            WITH RECURSIVE top(path, parent, size, depth) AS (
                SELECT path, parent, size, 1 FROM folders WHERE parent IS NULL
                UNION ALL
                SELECT f.path, f.parent, f.size, top.depth + 1 FROM folders f JOIN top ON f.parent = top.path
                WHERE top.depth < ?)
            SELECT path, parent, size, depth FROM top''', (TREND_DEPTH,)).fetchall()
    own = {row[0]: row[2] for row in rows}
    total = 0
    for path, parent, size, depth in rows:
        if depth == 1:
            total += size
        elif parent in own:
            own[parent] -= size
    record = {'version': 1, 'captured': scan_date, 'total': total,
              'folders': {path: size for path, size in own.items() if size >= TREND_MINIMUM}}
    folder.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix('.tmp')
    try:
        temp.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    def _trend_stamp(path):
        try:
            return int(path.stem.rsplit('-', 1)[1])
        except (IndexError, ValueError):
            return -1

    saved = sorted((path for path in folder.glob(f'{scope}-*.json') if _trend_stamp(path) >= 0),
                   key=_trend_stamp, reverse=True)
    for old in saved[BASELINE_KEEP:]:
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass
    return target


def _existing_snapshot_batches(connection, sid, cancel):
    groups = connection.execute(
        'SELECT count, first, keys, sizes FROM baseline_groups WHERE since <= ? AND coalesce(until, ?) >= ?',
        (sid, sid, sid),
    ).fetchall()
    for packed in groups:
        if cancel is not None and cancel.is_set():
            raise Cancelled
        yield list(_unpack(*packed))


def _extend_history(directory, roots, scan_date=None, scan_keys=None, cancel=None, keep=BASELINE_KEEP):
    """Add single-scan baselines of 0.3.6 and earlier, oldest first, then the scan if one is
    given, to the history of the scope. Returns the history file, or None if there is none.

    The history is written to a new file that replaces the old one, so a comparison reading
    the old file at the same time is never disturbed and a cancelled save changes nothing.
    """
    folder = baselines_dir(directory)
    folder.mkdir(parents=True, exist_ok=True)
    scope = scope_hash(roots)
    existing, snapshots = None, []
    for candidate in history_files(folder, scope):
        try:
            existing, snapshots = candidate, _history_snapshots(candidate)
            break
        except (OSError, sqlite3.Error):
            continue
    existing_map = {captured: sid for sid, captured in snapshots}
    newest = max(existing_map) if existing_map else -1
    all_loose = sorted(_loose_baselines(folder, scope))
    kept_all = _days_to_keep(
        [*existing_map, *(captured for captured, _ in all_loose), *([scan_date] if scan_date is not None else [])],
        keep,
    )
    older_loose = [(captured, path) for captured, path in all_loose
                   if captured < newest and captured not in existing_map and captured in kept_all]
    newer_loose = [(captured, path) for captured, path in all_loose
                   if captured > newest and (scan_date is None or captured < scan_date)]
    if scan_date is not None and newest >= scan_date and not older_loose:
        prune_baselines(directory, roots, keep)
        return existing  # this scan (or a newer one) is already in
    if scan_date is None and not older_loose and not newer_loose:
        prune_baselines(directory, roots, keep)
        return existing
    merged_loose = older_loose + newer_loose
    stamp = max(
        c for c in [*existing_map, *(c for c, _ in merged_loose), *([scan_date] if scan_date is not None else [])]
        if c in kept_all or c == scan_date
    )
    target = folder / f'history-{scope}-{stamp}.diskscan'
    temp = folder / f'history-{scope}-{stamp}-{os.getpid()}-{threading.get_ident()}.tmp'
    temp.unlink(missing_ok=True)
    try:
        if existing is not None and not older_loose:
            shutil.copyfile(existing, temp)
        history = connect(temp)
        existing_conn = None
        try:
            if cancel is not None:
                history.set_progress_handler(cancel.is_set, 10_000)
            # The file is private until it replaces the old one, so no journal is needed. The
            # scan's keys go to a temp table in random order; see HISTORY_CACHE_KIB for why that
            # table is on disk with a 32 MB cache rather than all in memory.
            history.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; '
                                  f'PRAGMA cache_size=-{HISTORY_CACHE_KIB}; PRAGMA temp_store={HISTORY_TEMP_STORE}; '
                                  f'PRAGMA temp.cache_size=-{HISTORY_TEMP_CACHE_KIB};')
            if existing is None or older_loose:
                _create_history(history, roots)
                if existing is not None:
                    existing_conn = connect(existing.resolve().as_uri() + '?mode=ro')
                    timeline = {captured: ('history', sid) for captured, sid in existing_map.items()}
                    for captured, path in merged_loose:
                        timeline.setdefault(captured, ('loose', path))
                    if scan_date is not None and scan_date not in timeline:
                        timeline[scan_date] = ('scan', scan_keys)
                    for captured in sorted(c for c in timeline if c in kept_all):
                        kind, src = timeline[captured]
                        batches = (_existing_snapshot_batches(existing_conn, src, cancel) if kind == 'history'
                                   else _baseline_keys(src, cancel) if kind == 'loose'
                                   else src)
                        _append_snapshot(history, captured, batches, cancel=cancel)
                else:
                    for captured, path in merged_loose:
                        _append_snapshot(history, captured, _baseline_keys(path, cancel), cancel=cancel)
                    if scan_date is not None:
                        _append_snapshot(history, scan_date, scan_keys, cancel=cancel)
            else:
                for captured, path in newer_loose:
                    _append_snapshot(history, captured, _baseline_keys(path, cancel), cancel=cancel)
                if scan_date is not None:
                    _append_snapshot(history, scan_date, scan_keys, cancel=cancel)
            _prune_history(history, keep)
            history.commit()
            if cancel is not None and cancel.is_set():
                raise Cancelled
            free, pages = (history.execute(f'PRAGMA {name}').fetchone()[0] for name in ('freelist_count', 'page_count'))
            if free * 4 > pages:
                history.execute('VACUUM')
        except sqlite3.Error as error:
            if cancel is not None and cancel.is_set():
                raise Cancelled from error
            raise
        finally:
            if cancel is not None:
                history.set_progress_handler(None, 0)
            if existing_conn is not None:
                existing_conn.close()
            history.close()
        if cancel is not None and cancel.is_set():
            raise Cancelled
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    for _, old in merged_loose:
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass
    prune_baselines(directory, roots, keep)
    return target


def auto_save_baseline(db_path, directory, scan_date, cancel=None, keep=BASELINE_KEEP):
    """Add a completed scan (one DB path or a list of per-drive DB paths) to its scope's history."""
    if not db_path or not scan_date:
        return None
    if isinstance(db_path, (list, tuple)):
        import scanstore
        paths = [Path(p) for p in db_path if p and Path(p).is_file()]
        if not paths:
            return None
        connection = scanstore.open_view(paths, readonly=True)
    else:
        if not Path(db_path).is_file():
            return None
        connection = connect(Path(db_path).resolve().as_uri() + '?mode=ro')
    try:
        roots = scan_roots(connection)
        if not roots:
            return None
        try:
            save_trend_summary(connection, directory, scan_date)
        except (OSError, sqlite3.Error):
            pass  # the trend is optional; the baseline below must still be saved
        return _extend_history(directory, roots, scan_date, _scan_keys(connection, cancel), cancel, keep)
    finally:
        connection.close()


def upgrade_baselines(directory, cancel=None, keep=BASELINE_KEEP):
    """Move the single-scan baselines of 0.3.6 and earlier into the history of every scope,
    including scopes that are never scanned again. Returns the history files written."""
    folder = baselines_dir(directory)
    if not folder.is_dir():
        return []
    scopes = defaultdict(list)
    for path in folder.glob('auto-*-*.diskscan'):
        parts = path.stem.split('-')
        if len(parts) >= 3:
            scopes[parts[1]].append(path)
    written = []
    for scope, samples in sorted(scopes.items()):
        if cancel is not None and cancel.is_set():
            raise Cancelled
        roots = []
        for sample in sorted(samples, reverse=True):
            connection = None
            try:
                connection = connect(sample.resolve().as_uri() + '?mode=ro')
                candidate = [row[0] for row in connection.execute('SELECT path FROM baseline_roots ORDER BY path')]
            except (OSError, sqlite3.Error):
                continue
            finally:
                if connection is not None:
                    connection.close()
            if candidate and scope_hash(candidate) == scope:
                roots = candidate
                break
        if not roots:
            continue
        before = history_files(folder, scope)[:1]
        before_snapshots = None
        if before:
            try:
                before_snapshots = _history_snapshots(before[0])
            except (OSError, sqlite3.Error):
                before_snapshots = None
        try:
            target = _extend_history(directory, roots, cancel=cancel, keep=keep)
        except (OSError, sqlite3.Error, _CorruptBaseline):
            continue
        if target is not None:
            try:
                after_snapshots = _history_snapshots(target)
            except (OSError, sqlite3.Error):
                after_snapshots = None
            if [target] != before or after_snapshots != before_snapshots:
                written.append(target)
    return written


def save_baseline(connection, destination, cancel, scan_date):
    """Export one scan as a single-scan baseline file (version 2) to compare on any PC."""
    baseline = connect(destination)
    try:
        # Keys arrive in random order; with the whole table in cache the inserts never touch
        # the disk until commit. The file is new and unused until written, so no journal.
        baseline.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-262144;')
        baseline.executescript('''
            CREATE TABLE baseline_meta (version INTEGER, captured INTEGER);
            CREATE TABLE baseline_roots (path TEXT PRIMARY KEY);
            CREATE TABLE baseline_files (key INTEGER PRIMARY KEY, size INTEGER NOT NULL);
        ''')
        baseline.execute('INSERT INTO baseline_meta VALUES (?, ?)', (BASELINE_VERSION, scan_date))
        baseline.executemany('INSERT INTO baseline_roots VALUES (?)', ((path,) for path in scan_roots(connection)))
        for batch in _scan_keys(connection, cancel):
            baseline.executemany('INSERT OR IGNORE INTO baseline_files VALUES (?,?)', batch)
        baseline.commit()
    finally:
        baseline.close()


def _history_now(snapshot):
    """The history file holding a snapshot, even if a newer save has replaced the listed one."""
    if snapshot.path.is_file():
        return snapshot.path
    scope = snapshot.path.stem.rsplit('-', 1)[0].removeprefix('history-')
    newer = history_files(snapshot.path.parent, scope)
    return newer[0] if newer else snapshot.path


def compare_baseline(connection, path, cancel):
    wanted = None
    if isinstance(path, Snapshot):
        wanted, path = path.captured, _history_now(path)
    attached = False
    connection.set_progress_handler(cancel.is_set, 10_000)
    try:
        connection.execute('ATTACH DATABASE ? AS previous', (Path(path).resolve().as_uri() + '?mode=ro',))
        attached = True
        meta = connection.execute('SELECT version, captured FROM previous.baseline_meta LIMIT 1').fetchone()
        if not meta or meta['version'] not in BASELINE_VERSIONS:
            raise ValueError(t('engine.err.baseline_version'))
        roots = [row['path'] for row in connection.execute('SELECT path FROM previous.baseline_roots ORDER BY path')]
        if roots != scan_roots(connection):
            raise ValueError(t('engine.err.baseline_roots'))
        captured, table = meta['captured'], 'previous.baseline_files b'
        if meta['version'] == HISTORY_VERSION:
            if wanted is None:  # a history file picked by hand: compare with its newest scan
                row = connection.execute('SELECT id, captured FROM previous.baseline_snapshots ORDER BY id DESC LIMIT 1').fetchone()
            else:
                row = connection.execute('SELECT id, captured FROM previous.baseline_snapshots WHERE captured = ?', (wanted,)).fetchone()
            if row is None:
                raise ValueError(t('engine.err.baseline_version'))
            captured, table = row['captured'], 'temp.baseline_now b'
            connection.execute('PRAGMA temp.cache_size=-131072')
            _load_snapshot(connection, row['id'], cancel)
        if is_normalized(connection):
            path_expr = "CASE WHEN substr(d.path, -1) IN ('\\', '/') THEN d.path || r.name ELSE d.path || '\\' || r.name END"
            if meta['version'] == 1:
                match, found = f'b.path = ({path_expr})', 'b.path'
            else:
                connection.create_function('path_key', 1, path_key, deterministic=True)
                if meta['version'] == BASELINE_VERSION:
                    connection.execute('PRAGMA previous.cache_size=-131072')  # lookups go in random key order
                match, found = f'b.key = path_key({path_expr})', 'b.key'
            with connection:
                connection.execute('DELETE FROM growth')
                connection.execute(f'''
                    INSERT INTO growth
                    SELECT r.id, coalesce(b.size, 0), r.size - coalesce(b.size, 0),
                           CASE WHEN {found} IS NULL THEN 'new' WHEN r.size > b.size THEN 'grown' ELSE 'shrunk' END
                    FROM files_raw r
                    JOIN folders_raw d ON d.id = r.folder_id
                    LEFT JOIN {table} ON {match}
                    WHERE {found} IS NULL OR b.size != r.size
                ''')
                count, grown, smaller = connection.execute('''
                    SELECT count(*), coalesce(sum(max(delta, 0)), 0), coalesce(sum(min(delta, 0)), 0) FROM growth
                ''').fetchone()
        else:
            if meta['version'] == 1:
                match, found = 'b.path = f.path', 'b.path'
            else:
                connection.create_function('path_key', 1, path_key, deterministic=True)
                if meta['version'] == BASELINE_VERSION:
                    connection.execute('PRAGMA previous.cache_size=-131072')  # lookups go in random key order
                match, found = f'b.key = path_key(f.path)', 'b.key'
            with connection:
                connection.execute('DELETE FROM growth')
                connection.execute(f'''
                    INSERT INTO growth
                    SELECT f.id, coalesce(b.size, 0), f.size - coalesce(b.size, 0),
                           CASE WHEN {found} IS NULL THEN 'new' WHEN f.size > b.size THEN 'grown' ELSE 'shrunk' END
                    FROM files f LEFT JOIN {table} ON {match}
                    WHERE {found} IS NULL OR b.size != f.size
                ''')
                count, grown, smaller = connection.execute('''
                    SELECT count(*), coalesce(sum(max(delta, 0)), 0), coalesce(sum(min(delta, 0)), 0) FROM growth
                ''').fetchone()
        return captured, count, grown, smaller
    except (sqlite3.Error, zlib.error, _CorruptBaseline) as error:
        if cancel.is_set():
            raise Cancelled from error
        raise ValueError(t('engine.err.baseline_read', error=error)) from error
    finally:
        connection.set_progress_handler(None, 0)
        if connection.in_transaction:
            connection.rollback()
        connection.execute('DROP TABLE IF EXISTS temp.baseline_now')
        if attached:
            connection.execute('DETACH DATABASE previous')


def growth_top(connection, limit=8):
    """The biggest space changes, with all of one game's files added up into a single entry.

    Each entry is a dict; folder is None for a single file.
    """
    red = verdict.db_values(verdict.RED)
    if is_normalized(connection):
        path_expr = "CASE WHEN substr(d.path, -1) IN ('\\', '/') THEN d.path || r.name ELSE d.path || '\\' || r.name END"
        game_cond = "r.kind = 'game' AND r.advice IN (?, ?)"
        entries = [{'name': row['name'], 'path': row['path'], 'folder': None, 'what': row['what'] or '',
                    'reason': row['reason'] or '', 'count': 1,
                    'delta': row['delta'], 'previous': row['previous'], 'size': row['size']}
                   for row in connection.execute(f'''
                       WITH top_g AS (
                           SELECT g.id, g.delta, g.previous
                           FROM growth g JOIN files_raw r ON r.id = g.id
                           WHERE NOT ({game_cond})
                           ORDER BY abs(g.delta) DESC LIMIT ?
                       )
                       SELECT r.name, {path_expr} AS path, sw.val AS what, sr.val AS reason,
                              r.size, top_g.delta, top_g.previous
                       FROM top_g
                       JOIN files_raw r ON r.id = top_g.id
                       JOIN folders_raw d ON d.id = r.folder_id
                       LEFT JOIN strings sw ON sw.id = r.what_id
                       LEFT JOIN strings sr ON sr.id = r.reason_id
                       ORDER BY abs(top_g.delta) DESC''', (*red, limit))]
        game_rows = connection.execute(f'''
            SELECT sw.val AS what, min(r.name) AS name, min({path_expr}) AS low, max({path_expr}) AS high,
                   count(*) AS count, sum(g.delta) AS delta, sum(g.previous) AS previous, sum(r.size) AS size
            FROM growth g
            JOIN files_raw r ON r.id = g.id
            JOIN folders_raw d ON d.id = r.folder_id
            LEFT JOIN strings sw ON sw.id = r.what_id
            WHERE {game_cond}
            GROUP BY sw.val HAVING sum(g.delta) != 0 ORDER BY abs(sum(g.delta)) DESC LIMIT ?''', (*red, limit))
    else:
        game = "f.kind = 'game' AND f.advice IN (?, ?)"
        entries = [{'name': row['name'], 'path': row['path'], 'folder': None, 'what': row['what'] or '',
                    'reason': row['reason'] or '', 'count': 1,
                    'delta': row['delta'], 'previous': row['previous'], 'size': row['size']}
                   for row in connection.execute(f'''
                       SELECT f.name, f.path, f.what, f.reason, f.size, g.delta, g.previous FROM growth g JOIN files f ON f.id = g.id
                       WHERE NOT ({game}) ORDER BY abs(g.delta) DESC LIMIT ?''', (*red, limit))]
        game_rows = connection.execute(f'''
            SELECT f.what, min(f.name) AS name, min(f.path) AS low, max(f.path) AS high, count(*) AS count,
                   sum(g.delta) AS delta, sum(g.previous) AS previous, sum(f.size) AS size
            FROM growth g JOIN files f ON f.id = g.id WHERE {game}
            GROUP BY f.what HAVING sum(g.delta) != 0 ORDER BY abs(sum(g.delta)) DESC LIMIT ?''', (*red, limit))
    for row in game_rows:
        folder = None
        if row['count'] > 1:
            try:  # the first and last path in order share exactly what all of them share
                folder = os.path.commonpath([row['low'], row['high']])
            except ValueError:  # the same game on two drives
                folder = ''
        entries.append({'name': row['name'], 'path': row['low'], 'folder': folder, 'what': row['what'] or '',
                        'reason': '', 'count': row['count'], 'delta': row['delta'], 'previous': row['previous'],
                        'size': row['size']})
    return sorted(entries, key=lambda entry: abs(entry['delta']), reverse=True)[:limit]


PLAN_MINIMUM = 1024 ** 2  # files under 1 MB barely move the total and made plans take minutes


def cleanup_plan(connection, volume, target, cancel, allocation, progress=None):
    """Pick deletable files, then verified duplicate copies, on one volume until target bytes are reached."""
    policy = Policy()
    prefix = normal(volume).rstrip(os.sep) + os.sep
    # Match both uppercase and lowercase drive letters in case an older scan stored a lowercase root.
    low_u, high_u = prefix.upper(), prefix.upper()[:-1] + chr(ord(os.sep) + 1)
    low_l, high_l = prefix.lower(), prefix.lower()[:-1] + chr(ord(os.sep) + 1)
    vol_range_d = '((d.path >= ? AND d.path < ?) OR (d.path >= ? AND d.path < ?))'
    vol_range_p = '((path >= ? AND path < ?) OR (path >= ? AND path < ?))'
    vol_params = (low_u, high_u, low_l, high_l)
    connection.set_progress_handler(cancel.is_set, 20000)
    try:
        green_vals = verdict.db_values(verdict.GREEN)
        amber_vals = verdict.db_values(verdict.AMBER)
        if is_normalized(connection):
            deletable = connection.execute(f'''
                SELECT r.id,
                       CASE WHEN substr(d.path, -1) IN ('\\', '/') THEN d.path || r.name ELSE d.path || '\\' || r.name END AS path,
                       d.path AS folder, r.name, r.ext, r.kind, sw.val AS what, r.advice, sr.val AS reason,
                       r.size, r.mtime, r.ctime, NULL AS keep, 'deletable' AS action
                FROM files_raw r
                JOIN folders_raw d ON d.id = r.folder_id
                LEFT JOIN strings sw ON sw.id = r.what_id
                LEFT JOIN strings sr ON sr.id = r.reason_id
                WHERE r.advice IN (?, ?) AND r.size >= ? AND {vol_range_d}
                ORDER BY r.size DESC, r.id''', (*green_vals, PLAN_MINIMUM, *vol_params)).fetchall()
            # One kept copy per duplicate group: other volume, then protected, then amber, then green (so green
            # copies already marked 'deletable' are never picked as 'keep' while an amber copy is deleted).
            path_expr = "CASE WHEN substr(d.path, -1) IN ('\\', '/') THEN d.path || r.name ELSE d.path || '\\' || r.name END"
            on_vol_expr = f'(({path_expr}) >= ? AND ({path_expr}) < ?) OR (({path_expr}) >= ? AND ({path_expr}) < ?)'
            copies = connection.execute(f'''
                WITH grouped AS MATERIALIZED (
                    SELECT r.id, {path_expr} AS path,
                           d.path AS folder, r.name, r.ext, r.kind, sw.val AS what, r.advice, sr.val AS reason,
                           r.size, r.mtime, r.ctime, dup.digest, dup.links,
                           first_value({path_expr}) OVER (
                               PARTITION BY dup.digest
                               ORDER BY CASE WHEN NOT ({on_vol_expr}) THEN 0
                                             WHEN dup.links <> 1 OR r.advice NOT IN (?, ?, ?, ?) THEN 1
                                             WHEN r.advice IN (?, ?) THEN 2
                                             ELSE 3 END,
                                        r.mtime, {path_expr}) AS keep
                    FROM duplicates dup
                    CROSS JOIN files_raw r ON r.id = dup.id
                    JOIN folders_raw d ON d.id = r.folder_id
                    LEFT JOIN strings sw ON sw.id = r.what_id
                    LEFT JOIN strings sr ON sr.id = r.reason_id)
                SELECT *, 'duplicate' AS action FROM grouped
                WHERE advice IN (?, ?) AND path <> keep AND {vol_range_p}
                ORDER BY size DESC, id''', (*vol_params, *green_vals, *amber_vals, *amber_vals, *amber_vals, *vol_params)).fetchall()
        else:
            deletable = connection.execute(f'''
                SELECT f.*, NULL AS keep, 'deletable' AS action FROM files f
                WHERE f.advice IN (?, ?) AND ((f.path >= ? AND f.path < ?) OR (f.path >= ? AND f.path < ?)) AND f.size >= ?
                ORDER BY f.size DESC, f.id''', (*green_vals, *vol_params, PLAN_MINIMUM)).fetchall()
            # One kept copy per duplicate group: other volume, then protected, then amber, then green.
            on_vol_f = '((f.path >= ? AND f.path < ?) OR (f.path >= ? AND f.path < ?))'
            copies = connection.execute(f'''
                WITH grouped AS MATERIALIZED (
                    SELECT f.*, d.digest, d.links,
                           first_value(f.path) OVER (
                               PARTITION BY d.digest
                               ORDER BY CASE WHEN NOT ({on_vol_f}) THEN 0
                                             WHEN d.links <> 1 OR f.advice NOT IN (?, ?, ?, ?) THEN 1
                                             WHEN f.advice IN (?, ?) THEN 2
                                             ELSE 3 END,
                                        f.mtime, f.path) AS keep
                    FROM duplicates d JOIN files f ON f.id=d.id)
                SELECT *, 'duplicate' AS action FROM grouped
                WHERE advice IN (?, ?) AND path <> keep AND {vol_range_p}
                ORDER BY size DESC, id''', (*vol_params, *green_vals, *amber_vals, *amber_vals, *amber_vals, *vol_params)).fetchall()
    except sqlite3.OperationalError as error:
        if cancel.is_set():
            raise Cancelled from error
        raise
    finally:
        connection.set_progress_handler(None, 0)
    rows = []
    total = skipped = 0
    candidates = deletable + copies
    for index, row in enumerate(candidates):
        if cancel.is_set():
            raise Cancelled
        if progress and index % 200 == 0:
            progress(index, len(candidates), total, row['path'])
        try:
            meta = checked_file(row)
            if meta.st_nlink != 1 or policy.classify(row['path'], meta)[1] != verdict.normalize(row['advice']):
                raise OSError(t('engine.err.plan_eligibility'))
            estimate = allocation(row['path'])
        except OSError:
            skipped += 1
            continue
        if estimate <= 0:
            continue
        rows.append((len(rows) + 1, row['id'], estimate, row['action'], row['keep']))
        total += estimate
        if total >= target:
            break
    if cancel.is_set():
        raise Cancelled
    with connection:
        connection.execute('DELETE FROM plan')
        connection.executemany('INSERT INTO plan VALUES (?,?,?,?,?)', rows)
    return volume, target, total, len(rows), skipped


class _FileMeta:
    __slots__ = ('st_size', 'st_mtime')

    def __init__(self, st_size, st_mtime):
        self.st_size = st_size
        self.st_mtime = st_mtime


def upgrade_game_classification(db_path, cancel=None):
    """Backfill games and repair shader classifications on older scan indexes."""
    connection = sqlite3.connect(db_path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA trusted_schema=OFF')
    if cancel is not None:
        connection.set_progress_handler(cancel, 10_000)
    try:
        current_ver = connection.execute('PRAGMA user_version').fetchone()[0]
        if current_ver >= SCHEMA_VERSION:
            return 0
        if current_ver >= 5:
            with connection:
                connection.execute('BEGIN IMMEDIATE')
                if ((cancel is not None and cancel())
                        or connection.execute('PRAGMA user_version').fetchone()[0] != current_ver):
                    return 0
                connection.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
            return 0
        policy = Policy()
        cols = 'id, path, folder, name, ext, kind, what, advice, reason, size, mtime'
        updates_by_id = {}

        if current_ver < 3:
            hints = verdict.GAME_PATH_HINTS
            matched_folders = []
            for row in connection.execute('SELECT path FROM folders'):
                if cancel is not None and cancel():
                    return 0
                path = row['path']
                lower = path.lower()
                if not any(hint in lower for hint in hints):
                    continue
                info = policy.folder(path)
                if 'game' in info and 'cache' not in info and 'hf' not in info and not info.get('ollama'):
                    matched_folders.append((normal(path), path))
            matched_folders.sort(key=lambda pair: len(pair[0]))
            kept_norms = []
            minimal_roots = []
            for norm_path, orig_path in matched_folders:
                if not any(within(norm_path, prev) for prev in kept_norms):
                    kept_norms.append(norm_path)
                    minimal_roots.append(orig_path)

            candidates = {}
            for root in minimal_roots:
                if cancel is not None and cancel():
                    return 0
                prefix = root.rstrip(os.sep) + os.sep
                upper = prefix[:-1] + chr(ord(os.sep) + 1)
                for row in connection.execute(f'SELECT {cols} FROM files WHERE path >= ? AND path < ?', (prefix, upper)):
                    candidates[row['id']] = row
            if verdict.GAME_EXT:
                placeholders = ','.join('?' for _ in verdict.GAME_EXT)
                for row in connection.execute(
                    f'SELECT {cols} FROM files WHERE ext IN ({placeholders})', tuple(verdict.GAME_EXT)
                ):
                    candidates[row['id']] = row

            for row in candidates.values():
                if cancel is not None and cancel():
                    return 0
                meta = _FileMeta(row['size'], (row['mtime'] or 0) / 1e9)
                kind, advice, reason, what = policy.classify(row['path'], meta, row['folder'], row['name'], row['ext'])
                if kind == 'game' and (kind, advice, reason, what) != (row['kind'], row['advice'], row['reason'], row['what']):
                    updates_by_id[row['id']] = (kind, advice, reason, what, row['id'])

        shader_updated = False
        roots = {normal(path) for path in cleaners.configured_paths(cleaners.BY_KEY['shader_cache'])}
        if not roots:
            return 0  # Retry when the profile configuration is available.
        prefixes = tuple(root.rstrip(os.sep) + os.sep for root in roots)

        def in_shader_cache(path):
            location = normal(path)
            return location in roots or location.startswith(prefixes)

        connection.create_function('in_shader_cache', 1, in_shader_cache, deterministic=True)
        for row in connection.execute(f'SELECT {cols} FROM files WHERE in_shader_cache(path)'):
            if cancel is not None and cancel():
                return 0
            meta = _FileMeta(row['size'], (row['mtime'] or 0) / 1e9)
            kind, advice, reason, what = policy.classify(row['path'], meta, row['folder'], row['name'], row['ext'])
            if (kind, advice, reason, what) != (row['kind'], row['advice'], row['reason'], row['what']):
                updates_by_id[row['id']] = (kind, advice, reason, what, row['id'])
                shader_updated = True

        all_updates = list(updates_by_id.values())
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            if ((cancel is not None and cancel())
                    or connection.execute('PRAGMA user_version').fetchone()[0] != current_ver):
                return 0
            if all_updates:
                connection.executemany('UPDATE files SET kind=?, advice=?, reason=?, what=? WHERE id=?', all_updates)
            if shader_updated:
                connection.execute('DELETE FROM plan')
            if cancel is not None and cancel():
                raise Cancelled
            connection.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
        if all_updates or shader_updated:
            for suffix in ('.seal', '.summary.json'):
                try:
                    Path(str(db_path) + suffix).unlink(missing_ok=True)
                except OSError:
                    pass
        return len(all_updates)
    except Cancelled:
        return 0
    except sqlite3.OperationalError:
        if cancel is not None and cancel():
            return 0
        raise
    finally:
        connection.set_progress_handler(None, 0)
        connection.close()

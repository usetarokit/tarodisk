"""The parts of the MCP server that run in their own process: the fast scan and the cleanup window.

mcp_server.py talks to an AI program and keeps ordinary rights. It starts one of these when it needs
more: a fast scan has to read the NTFS file table as administrator, and a cleanup needs the user's
own click in a window the AI cannot answer through MCP. Requests and results are small JSON files in
the data folder.
"""

import ctypes as ct
import heapq
import json
import os
import re
import secrets
import stat
import tempfile
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import cleaners
import i18n
import windows
from i18n import t

FOLDER = i18n.DATA_DIR / 'mcp'
LATEST = FOLDER / 'latest-scan.json'
SHOW = FOLDER / 'show.json'  # the folder an AI program asks the app to open
IDENTIFIER = re.compile(r'[0-9a-f]{16}')
MAX_PICKED = 200
MAX_NOTE = 600  # characters of the AI's explanation shown in the window


def request_path(identifier):
    return FOLDER / f'request-{identifier}.json'


def result_path(identifier):
    return FOLDER / f'result-{identifier}.json'


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=path.parent, suffix='.tmp', encoding='utf-8', delete=False) as stream:
        json.dump(data, stream, ensure_ascii=False)
    os.replace(stream.name, path)


def when_process_ends(pid, then):
    """Call then() once the process that started this one is gone."""
    kernel = ct.WinDLL('kernel32')
    kernel.OpenProcess.restype = ct.c_void_p
    kernel.WaitForSingleObject.argtypes = (ct.c_void_p, ct.c_ulong)
    handle = kernel.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE

    def watch():
        if handle:
            kernel.WaitForSingleObject(handle, 0xFFFFFFFF)
        then()
    threading.Thread(target=watch, daemon=True).start()


# ---- paths ----

OTHER_USER = '%OTHER_USER%'  # stands for another account's name in results; never accepted back


def long_path(path):
    """The path with short names such as PROGRA~1 written out, so it can be compared with others."""
    kernel = ct.WinDLL('kernel32')
    kernel.GetLongPathNameW.argtypes = (ct.c_wchar_p, ct.c_wchar_p, ct.c_ulong)
    buffer = ct.create_unicode_buffer(32768)
    length = kernel.GetLongPathNameW(cleaners.extended(path), buffer, len(buffer))
    return cleaners.plain_path(buffer.value) if 0 < length < len(buffer) else os.path.abspath(path)


def full_path(path):
    """One exact path from an AI's argument. ValueError unless it is complete: anything relative would
    silently mean the folder this program happens to run in."""
    if OTHER_USER.lower() in path.lower():
        raise ValueError(f'{path}: belongs to another Windows account and cannot be used here')
    path = os.path.expandvars(path.strip())
    if re.fullmatch(r'[A-Za-z]:', path):
        path += os.sep
    if not Path(path).is_absolute():
        raise ValueError(f'{path}: give a full path such as C:\\Folder')
    return long_path(path)


# ---- scanning ----

def _retire_scans(folder, keep=None):
    import scanstore
    for path in folder.glob('scan-*.sqlite'):
        if path != keep:
            scanstore.remove_database(path)  # preserve the sidecars of a busy reader too


def forget_scans(folder=None, *, before=None):
    """Do not block window shutdown or retire a newer, concurrently published folder scan."""
    import scanstore
    folder = folder or FOLDER
    with scanstore.acquire_drive_lock(folder, 'custom', wait=False, required=True) as lock:
        if not lock.acquired:
            return
        latest = folder / LATEST.name
        if before is not None:
            try:
                meta = json.loads(latest.read_text(encoding='utf-8'))
                if float(meta.get('time', 0)) > before:
                    return
            except FileNotFoundError:
                pass
            except (OSError, ValueError, TypeError, AttributeError):
                return  # never guess whether another publisher owns this file
        try:
            latest.unlink(missing_ok=True)
        except OSError:
            return
        _retire_scans(folder)


def keeps_scans():
    return i18n.read_settings().get('keep_scan_db', True) is not False


def scan(identifier, roots, fast, cancel, progress=lambda *_: None):
    """Scan drives into the shared per-drive store (or subfolders / session-only scans into mcp/)."""
    import scanstore
    roots = [scanstore.canon_root(root) for root in roots]
    use_shared = keeps_scans() and bool(roots) and all(scanstore.is_drive_root(r) for r in roots)
    if use_shared:
        return _scan_shared_drives(roots, fast, cancel, progress)

    FOLDER.mkdir(parents=True, exist_ok=True)
    # Standalone folder scans share a single latest-scan.json. Use a separate
    # mutex from the UI and per-drive writers, including while files are created.
    with scanstore.acquire_drive_lock(FOLDER, 'custom', cancel=cancel, required=True) as lock:
        if not lock.acquired and not cancel.is_set():
            raise PermissionError(FOLDER)
        if cancel.is_set():
            return {'status': 'cancelled'}
        return _scan_folder(identifier, roots, fast, cancel, progress)


def _scan_folder(identifier, roots, fast, cancel, progress):
    import engine
    import scanstore
    database = FOLDER / f'scan-{identifier}.sqlite'
    started = time.time()
    try:
        files, size, skipped, info = engine.scan_to_file(
            database, roots, cancel, progress, [i18n.DATA_DIR], fast=fast, cache_dir=i18n.DATA_DIR)
        if cancel.is_set():
            scanstore.remove_database(database)
            return {'status': 'cancelled'}
        summary = {'status': 'done', 'database': database.name, 'roots': list(roots), 'files': files, 'bytes': size,
                   'skipped': skipped, 'seconds': round(time.time() - started, 1), 'time': time.time(),
                   'methods': {root: str(method) for root, method in (info.get('methods') or {}).items()}}
        write_json(LATEST, summary)
    except BaseException:
        scanstore.remove_database(database)
        raise
    _retire_scans(FOLDER, keep=database)
    if keeps_scans() and i18n.read_settings().get('auto_baseline', True) is not False:
        with suppress(Exception):  # only costs a later comparison; the scan itself is fine
            engine.auto_save_baseline(database, i18n.DATA_DIR, int(summary['time'] * 1e9), cancel)
    return summary


def _scan_shared_drives(roots, fast, cancel, progress):
    """Scan one or more fixed drives into shared per-drive SQLite files and update last-scan.json."""
    import engine
    import scanstore
    data_dir = Path(i18n.DATA_DIR)
    data_dir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    total_files = total_bytes = total_skipped = 0
    methods = {}
    joined = []
    auto_baseline = i18n.read_settings().get('auto_baseline', True) is not False
    every_drive = {root for root, fixed in windows.drives() if fixed} <= set(roots)
    for old_path in scanstore.migrate_legacy(data_dir, replacing=roots[0] if len(roots) == 1 else None, cancel=cancel):
        scanstore.remove_database(old_path)

    for root in dict.fromkeys(roots):
        wait_started_ns = time.time_ns()
        with scanstore.acquire_drive_lock(data_dir, root, cancel=cancel, wait=True) as lock:
            if not lock.acquired or cancel.is_set():
                return {'status': 'cancelled'}
            registry = scanstore.read_registry(data_dir)
            existing = (registry or {}).get('drives', {}).get(root) if registry and registry['version'] == 2 else None
            if lock.waited and existing and existing['date'] >= wait_started_ns:
                total_files += existing['count']
                total_bytes += existing['total']
                total_skipped += existing['skipped']
                if existing.get('method'):
                    methods[root] = str(existing['method'])
                joined.append(root)
                continue

            prev_db = data_dir / existing['database'] if existing else None
            if prev_db is not None and not prev_db.is_file():
                prev_db = None
            database = data_dir / scanstore.make_db_name(root)
            one_started = time.monotonic()
            try:
                files, size, skipped, info = engine.scan_to_file(
                    database, [root], cancel, progress, [data_dir], fast=fast,
                    cache_dir=data_dir, previous_db=prev_db, id_slot=scanstore.drive_slot(root))
            except BaseException:
                scanstore.remove_database(database)
                raise
            if cancel.is_set():
                scanstore.remove_database(database)
                return {'status': 'cancelled'}
            elapsed = max(0.1, round(time.monotonic() - one_started, 1))
            captured = time.time_ns()
            method_map = {str(k): str(v) for k, v in (info.get('methods') or {}).items()}
            method = method_map.get(root) or next(iter(method_map.values()), '')
            entry = {
                'database': database.name,
                'count': int(files),
                'total': int(size),
                'skipped': int(skipped),
                'date': captured,
                'partial': False,
                'scope': root,
                'elapsed': elapsed,
                'fast': bool(fast),
                'method': method,
                'source': 'mcp',
            }
            try:
                # analysis.sqlite is left alone: it belongs to the scans a window shows, and is emptied
                # by that window once it opens the new ones.
                _, retired = scanstore.publish_drives(data_dir, {root: entry}, source='mcp', prune_absent=every_drive)
            except BaseException:
                scanstore.discard_database(data_dir, database)
                raise
            for old_path in retired:
                scanstore.remove_database(old_path)
            scanstore.notify_updated(data_dir)
            if auto_baseline:
                with suppress(Exception):
                    engine.auto_save_baseline(database, data_dir, captured, cancel)
            total_files += files
            total_bytes += size
            total_skipped += skipped
            if method:
                methods[root] = method

    if auto_baseline and not cancel.is_set():
        all_entries = scanstore.all_drive_entries(data_dir)
        if len(all_entries) > 1:
            all_paths = [path for _, _, path in all_entries]
            max_date = max(entry['date'] for _, entry, _ in all_entries)
            with suppress(Exception):
                engine.auto_save_baseline(all_paths, data_dir, max_date, cancel)

    forget_scans(FOLDER, before=started)
    with suppress(OSError):
        scanstore.sweep_unreferenced(data_dir)  # old scans that were being read when they were replaced
    summary = {
        'status': 'done',
        'roots': list(roots),
        'files': total_files,
        'bytes': total_bytes,
        'skipped': total_skipped,
        'seconds': round(time.time() - started, 1),
        'time': time.time(),
        'methods': methods,
    }
    if joined:
        summary['joined_drives'] = joined
    return summary


# ---- what may be cleaned ----

@dataclass(frozen=True)
class Picked(cleaners.Target):
    """A file or folder the AI chose itself, rather than an entry of TaroDisk's own catalog."""

    @property
    def name(self):
        return self.key

    @property
    def note(self):
        return t('mcp.picked_note')


def cleanable(target):
    """Catalog entries the AI may propose. The Recycle Bin is not one: emptying it is left to the user."""
    return target.safety != cleaners.INFO and not target.command_only and target.key != 'recyclebin'


def in_exceptions(path):
    """True for the few AppData folders that may go: proven program leftovers and old coding program versions."""
    appdata = long_path(os.path.join(Path.home(), 'AppData'))
    if not cleaners.within(path, appdata) or cleaners.normal(path) == cleaners.normal(appdata):
        return False
    import mcp_insight
    return any(cleaners.normal(long_path(other)) == cleaners.normal(path)
               for other in mcp_insight.appdata_exceptions())


def check_picked(path):
    """The full path of a file or folder that may be proposed, or OSError saying why not."""
    path = full_path(path)
    env = os.environ
    closed = [env.get(name) for name in ('WINDIR', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432', 'ProgramData')]
    closed += [os.path.join(Path.home(), 'AppData'), env.get('APPDATA'), env.get('LOCALAPPDATA')]
    closed = [long_path(folder) for folder in closed if folder]
    places = {path, cleaners.plain_path(os.path.realpath(path))}  # a mapped drive letter may lead elsewhere
    for place in places:
        parts = [part.lower() for part in Path(place).parts[1:]]
        if not parts or parts[0] in ('$recycle.bin', 'system volume information', 'recovery', 'boot', '$windows.~bt'):
            raise PermissionError(t('mcp.err_protected'))
        if any(cleaners.within(place, folder) for folder in closed) and not in_exceptions(place):
            raise PermissionError(t('mcp.err_protected'))
    meta = os.lstat(cleaners.extended(path))
    if cleaners.unsafe(meta) or getattr(meta, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_SYSTEM:
        raise PermissionError(t('mcp.err_protected'))
    try:
        for place in places:
            cleaners.cleanup_root(place, (str(i18n.DATA_DIR),))
    except OSError as error:
        raise PermissionError(t('mcp.err_protected')) from error
    return path


def outermost(paths):
    kept = []
    for path in sorted(paths, key=len):
        if not any(cleaners.within(path, other) for other in kept):
            kept.append(path)
    return kept


def without(plan, kept):
    """Take the files and folders in kept out of a snapshot, so they stay where they are."""
    kept = [cleaners.normal(long_path(path)) for path in kept]

    def prune(place, item):
        if any(cleaners.within(place, other) for other in kept):
            return None
        if item.children is None or not any(cleaners.within(other, place) for other in kept):
            return item
        children = (prune(os.path.join(place, os.path.normcase(child.name)), child) for child in item.children)
        return cleaners.CleanupEntry(item.name, item.identity, tuple(child for child in children if child))

    plan.roots = [(path, ancestors, left) for path, ancestors, item in plan.roots
                  if (left := prune(cleaners.normal(long_path(path)), item))]
    plan.size = sum(cleaners.entry_size(item) for _, _, item in plan.roots)
    plan.files = sum(cleaners.entry_files(item) for _, _, item in plan.roots)
    return plan


def describe(plan, shown=25):
    """What a snapshot holds, with the signs that something in it may still matter."""
    now, files, kinds, repositories = time.time_ns(), [], {}, []
    stack = [(path, item) for path, _, item in plan.roots]
    while stack:
        path, item = stack.pop()
        if item.children is None:
            files.append((item.identity[4], item.identity[5], path))
            total = kinds.setdefault(path.suffix.lower(), [0, 0])
            total[0] += item.identity[4]
            total[1] += 1
        else:
            if any(child.name.lower() == '.git' for child in item.children):
                repositories.append(str(path))
            stack.extend((path / child.name, child) for child in item.children)

    def rows(chosen):
        return [{'path': str(path), 'size': size, 'days_since_change': max(0, (now - changed) // 86_400_000_000_000)}
                for size, changed, path in chosen]
    week = [file for file in files if now - file[1] < 7 * 86_400_000_000_000]
    return {'size': plan.size, 'files': plan.files, 'roots': [str(path) for path, _, _ in plan.roots],
            'largest_files': rows(heapq.nlargest(shown, files, key=lambda file: file[0])),
            'changed_in_last_7_days': {'files': len(week), 'bytes': sum(file[0] for file in week),
                                       'newest': rows(heapq.nlargest(5, week, key=lambda file: file[1]))},
            'by_extension': [{'extension': extension, 'bytes': size, 'files': count} for extension, (size, count)
                             in heapq.nlargest(8, kinds.items(), key=lambda entry: entry[1][0])],
            'git_repositories': repositories[:20], 'problems': plan.errors[:5]}


def build_plans(keys, paths, cancel, kept=()):
    """Snapshot every proposed item. Paths that may not be cleaned become empty plans with the reason."""
    excluded = (str(i18n.DATA_DIR),)
    plans = [cleaners.prepare(cleaners.BY_KEY[key], cancel, excluded) for key in dict.fromkeys(keys)
             if key in cleaners.BY_KEY and cleanable(cleaners.BY_KEY[key])]
    allowed = []
    for path in paths[:MAX_PICKED]:
        try:
            allowed.append(check_picked(path))
        except (OSError, ValueError) as error:
            plan = cleaners.CleanupPlan(Picked(str(path), 'files', (), cleaners.COST), whole=True)
            plan.errors.append(f'{path} · {error}')
            plans.append(plan)
    for path in outermost(allowed):
        plans.append(cleaners.prepare(Picked(path, 'files', (), cleaners.COST), cancel, excluded, paths=[path]))
    return [without(plan, kept) for plan in plans] if kept else plans


def goes_to_bin(plan, to_bin):
    return plan.whole or to_bin  # files the AI picked itself are never deleted for good


def short_of_room(plans, to_bin):
    return cleaners.bin_shortfall([plan for plan in plans if goes_to_bin(plan, to_bin)])


def execute(plans, to_bin, cancel, progress, hwnd=None):
    """Clean the confirmed plans and return what the AI is told."""
    from devpages import CleanupReport, save_cache
    outcome = []
    for kind, group in (('quick', [plan for plan in plans if not plan.whole]),
                        ('files', [plan for plan in plans if plan.whole])):
        if not group:
            continue
        report = CleanupReport(kind, [plan.target.key for plan in group])
        if kind == 'quick':
            save_cache('quick', {})  # the sizes the app remembers are about to be wrong
        report.begin_space(path for plan in group for path, _, _ in plan.roots)
        for index, plan in enumerate(group):
            if cancel.is_set():
                outcome.append({'item': plan.target.key, 'name': plan.target.name, 'bytes': 0, 'files': 0,
                                'recycled': goes_to_bin(plan, to_bin), 'left_in_place': 0, 'examples_left': [],
                                'not_reached_bytes': plan.size, 'not_started': True})
                continue
            report.start(index)
            binned = goes_to_bin(plan, to_bin)
            began = time.time()
            size, files, errors = cleaners.clean(
                plan, cancel, lambda path, done, name=plan.target.name: progress(name, done), hwnd, to_bin=binned)
            report.finish(index, size, errors, cancelled=cancel.is_set())
            if binned and files:
                import mcp_restore
                with suppress(OSError):
                    mcp_restore.save_receipt(secrets.token_hex(4), began, time.time(),
                                             [str(path) for path, _, _ in plan.roots], size, cleaners.is_admin())
            outcome.append({'item': plan.target.key, 'name': plan.target.name, 'bytes': size, 'files': files,
                            'recycled': binned, 'left_in_place': len(errors), 'examples_left': errors[:3]})
            if cancel.is_set() and files < plan.files:
                outcome[-1]['not_reached_bytes'] = max(0, plan.size - size)
        report.finish_space()
        report.save()
    stopped = any('not_reached_bytes' in item for item in outcome)
    return {'status': 'stopped' if stopped else 'cleaned', 'items': outcome,
            **({'not_reached_bytes': sum(item.get('not_reached_bytes', 0) for item in outcome)} if stopped else {}),
            'recycled_bytes': sum(item['bytes'] for item in outcome if item['recycled']),
            'deleted_bytes': sum(item['bytes'] for item in outcome if not item['recycled'])}


# ---- the confirmation window ----

class Session:
    """One proposed cleanup: what it would remove, what the user ticked and how far it is. No UI in here."""

    mode = 'cleanup'

    def __init__(self, identifier, keys, paths, kept=(), note=''):
        self.identifier = identifier
        self.keys, self.paths, self.kept = keys, paths, kept
        self.note = note[:MAX_NOTE]
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.stage = 'preparing'  # then asking, cleaning, finished
        self.plans, self.cards, self.ticked, self.short = [], [], set(), set()
        self.to_bin = cleaners.to_bin_setting()
        self.progress = None
        self.result = {'status': 'declined'}

    def work(self, task):
        def run():
            try:
                task()
            except Exception as error:  # the window must report a failure instead of waiting forever
                with self.lock:
                    self.stage = 'finished'
                    self.result = {'status': 'failed', 'error': str(error)}
        threading.Thread(target=run, daemon=True).start()

    def prepare(self):
        """Snapshot the items one by one, so the list fills while a large cache is still being checked."""
        from devpages import cleanup_card
        for keys, paths in (*(([key], []) for key in self.keys), ([], self.paths)):
            plans = [(plan, cleanup_card(plan)) for plan in build_plans(keys, paths, self.cancel, self.kept)]
            with self.lock:
                for plan, card in plans:
                    if plan.files:
                        self.ticked.add(len(self.plans))
                    self.plans.append(plan)
                    self.cards.append(card)
        with self.lock:
            self.check_room()
            self.stage = 'asking'

    def check_room(self):
        self.short = short_of_room([self.plans[index] for index in sorted(self.ticked)], self.to_bin)

    def chosen(self):
        return [self.plans[index] for index in sorted(self.ticked) if self.plans[index].target.key not in self.short]

    def act(self, name, value=None):
        with self.lock:
            if name == 'stop':
                self.cancel.set()
            elif self.stage != 'asking':
                return
            elif name == 'toggle' and isinstance(value, int) and 0 <= value < len(self.plans) and self.plans[value].files:
                self.ticked ^= {value}
                self.check_room()
            elif name == 'to_bin' and isinstance(value, bool):
                self.to_bin = value
                self.check_room()
            elif name == 'start' and self.chosen():
                self.stage = 'cleaning'
                self.work(lambda plans=self.chosen(): self.finish(plans))

    def finish(self, plans):
        def report(name, size):
            self.progress = {'name': name, 'bytes': size}
        result = execute(plans, self.to_bin, self.cancel, report)
        with self.lock:
            self.result = result
            self.stage = 'finished'
        write_json(result_path(self.identifier), result)  # the AI need not wait for the window to be closed

    def snapshot(self):
        with self.lock:
            items = [{**card, 'bytes': plan.size, 'ticked': index in self.ticked and plan.target.key not in self.short,
                      'empty': not plan.files,
                      'blocked': cleaners.bin_problem(plan) if plan.target.key in self.short else '',
                      'bin': goes_to_bin(plan, self.to_bin)}
                     for index, (plan, card) in enumerate(zip(self.plans, self.cards))]
            chosen = self.chosen()
            return {'mode': self.mode, 'stage': self.stage, 'note': self.note, 'items': items, 'expected': len(self.keys) + len(self.paths),
                    'count': len(chosen), 'bytes': sum(plan.size for plan in chosen), 'toBin': self.to_bin,
                    'caches': bool(self.keys), 'progress': self.progress,
                    'result': self.result if self.stage == 'finished' else None}


class RestoreSession(Session):
    """One proposed restore: the folders of an earlier cleanup whose items are still in the Recycle Bin."""

    mode = 'restore'

    def __init__(self, identifier, receipt, note=''):
        super().__init__(identifier, [], [], note=note)
        self.receipt = receipt
        self.groups = []

    def prepare(self):
        import mcp_restore
        from devpages import pretty
        found = {}
        for item in mcp_restore.from_cleanup(self.receipt, mcp_restore.bin_items()):
            root = next(root for root in self.receipt['roots'] if cleaners.within(item.original, root))
            found.setdefault(root, []).append(item)
        with self.lock:
            for root, items in found.items():
                items.sort(key=lambda item: item.size, reverse=True)
                size = sum(item.size for item in items)
                self.groups.append(items)
                self.ticked.add(len(self.cards))
                self.cards.append({
                    'name': root, 'size': pretty(size), 'bytes': size, 'level': '', 'tag': '', 'note': '',
                    'caption': t('mcp.restore_items', count=len(items)),
                    'files': [{'path': item.original, 'size': pretty(item.size)} for item in items[:5]], 'errors': []})
            self.stage = 'asking'

    def chosen(self):
        return [index for index in sorted(self.ticked)]

    def act(self, name, value=None):
        with self.lock:
            if name == 'stop':
                self.cancel.set()
            elif self.stage != 'asking':
                return
            elif name == 'toggle' and isinstance(value, int) and 0 <= value < len(self.groups):
                self.ticked ^= {value}
            elif name == 'start' and self.ticked:
                self.stage = 'cleaning'
                self.work(lambda chosen=self.chosen(): self.finish(chosen))

    def finish(self, chosen):
        import mcp_restore
        rows, left = [], 0
        for index in chosen:
            row = {'item': self.cards[index]['name'], 'name': self.cards[index]['name'], 'bytes': 0, 'files': 0,
                   'recycled': True, 'left_in_place': 0, 'examples_left': []}
            for item in self.groups[index]:
                if self.cancel.is_set():
                    left += item.size
                    continue
                self.progress = {'name': item.original, 'bytes': sum(done['bytes'] for done in rows) + row['bytes']}
                try:
                    mcp_restore.restore(item)
                    row['bytes'] += item.size
                    row['files'] += 1
                except OSError as error:
                    row['left_in_place'] += 1
                    row['examples_left'] = [*row['examples_left'], str(error)][:3]
            rows.append(row)
        with self.lock:
            self.result = {'status': 'stopped' if left else 'restored', 'items': rows,
                           'restored_bytes': sum(row['bytes'] for row in rows),
                           **({'not_reached_bytes': left} if left else {})}
            self.stage = 'finished'
        write_json(result_path(self.identifier), self.result)

    def snapshot(self):
        with self.lock:
            items = [{**card, 'ticked': index in self.ticked, 'empty': False, 'blocked': '', 'bin': True}
                     for index, card in enumerate(self.cards)]
            return {'mode': self.mode, 'stage': self.stage, 'note': self.note, 'items': items,
                    'expected': len(self.receipt['roots']), 'count': len(self.ticked),
                    'bytes': sum(card['bytes'] for index, card in enumerate(self.cards) if index in self.ticked),
                    'toBin': True, 'caches': False, 'progress': self.progress,
                    'result': self.result if self.stage == 'finished' else None}


def words(session):
    """(title, explanation, button) of the window for this kind of request."""
    if session.mode == 'restore':
        return t('mcp.restore_title'), t('mcp.restore_asked', action=t('mcp.restore_action')), t('mcp.restore_action')
    return t('mcp.title'), t('mcp.asked', action=t('quick.confirm_action')), t('quick.confirm_action')


def show_web(session):
    """The window in the app's own interface. Raises when WebView2 is not there."""
    import webview
    import web_desktop

    class Api:
        def cleanup(self, name, value=None):
            if name == 'close':
                threading.Thread(target=window.destroy, daemon=True).start()
            elif name != 'snapshot':
                session.act(name, value)
            return session.snapshot()

    page = i18n.resource_path('frontend', 'dist', 'index.html').read_text(encoding='utf-8')
    payload = web_desktop.boot_payload(fast_splash=True)
    payload.update(view='cleanup', strings=i18n.catalog())
    window = webview.create_window(
        f"{t('app.brand_name')} · {words(session)[0]}", html=web_desktop.inject_boot_html(page, payload), js_api=Api(),
        width=860, height=680, min_size=(620, 460), on_top=True,
        background_color=web_desktop.initial_background_color(payload['appearance']))

    def closing():
        session.cancel.set()
        return session.stage != 'cleaning'  # stops at the next safe point; the page then shows the outcome

    def shown():
        time.sleep(1.5)
        window.on_top = False  # in front once, then an ordinary window

    window.events.closing += closing
    window.events.initialized += lambda renderer: renderer == 'edgechromium'
    session.abandon = lambda: session.stage in ('preparing', 'asking') and window.destroy()
    windows.enable_dpi_awareness()
    webview.start(shown, gui='edgechromium', private_mode=True, storage_path=str(FOLDER / 'webview'),
                  icon=str(i18n.resource_path('assets', 'disk-inspector.ico')))
    if webview.renderer != 'edgechromium':
        raise RuntimeError('WebView2 unavailable')


def show_plain(session):
    """A bare Tk window for PCs without WebView2."""
    import tkinter as tk
    from tkinter import ttk
    import devpages
    windows.enable_dpi_awareness()
    root = tk.Tk()
    root.tk.call('tk', 'scaling', windows.system_dpi() / 72)
    title, asked, action = words(session)
    root.title(f"{t('app.brand_name')} · {title}")
    root.geometry(f'{devpages.app_px(root, 820)}x{devpages.app_px(root, 560)}')
    panel = ttk.Frame(root, padding=16)
    panel.pack(fill='both', expand=True)
    ttk.Label(panel, text=asked, wraplength=devpages.app_px(root, 780)).pack(anchor='w')
    if session.note:
        ttk.Label(panel, text=t('mcp.ai_note', note=session.note), wraplength=devpages.app_px(root, 780)).pack(anchor='w')
    footer = ttk.Frame(panel)
    footer.pack(side='bottom', fill='x', pady=8)
    status = ttk.Label(footer)
    status.pack(side='left')
    go = ttk.Button(footer, text=action, command=lambda: session.act('start'))
    go.pack(side='right')
    to_bin = tk.BooleanVar(value=session.to_bin)
    if session.keys:
        ttk.Checkbutton(panel, text=t('mcp.to_bin'), variable=to_bin,
                        command=lambda: session.act('to_bin', to_bin.get())).pack(side='bottom', anchor='w', pady=8)
    tree = ttk.Treeview(panel, columns=('size', 'method'))
    for column, key in (('#0', 'quick.col_item'), ('size', 'quick.col_reclaim'), ('method', 'quick.col_method')):
        tree.heading(column, text=t(key), anchor='w')
    tree.pack(fill='both', expand=True, pady=8)

    def close():
        session.cancel.set()
        if session.stage != 'cleaning':
            root.destroy()

    def click(event):
        row = tree.identify_row(event.y)
        if row.isdigit() and tree.identify_element(event.x, event.y) != 'Treeitem.indicator':
            session.act('toggle', int(row))

    def refresh():
        now = session.snapshot()
        for index, item in enumerate(now['items']):
            if not tree.exists(str(index)):
                tree.insert('', 'end', iid=str(index))
                for line in (item['note'], item['caption'], *(file['path'] for file in item['files']), *item['errors']):
                    tree.insert(str(index), 'end', text=line)
            tree.item(str(index), text=f"{devpages.ON if item['ticked'] else devpages.OFF} {item['name']}", values=(
                item['size'], '' if now['mode'] == 'restore' else item['blocked'] if item['blocked'] else
                t('cleanup.to_recycle' if item['bin'] else 'cleanup.permanent')))
        done = now['result']
        if done:
            text = done.get('error') or (t('mcp.stopped', size=devpages.pretty(done['not_reached_bytes'])) + ' '
                                         if done['status'] == 'stopped' else '') + t(
                                             'mcp.restored' if now['mode'] == 'restore' else 'quick.report_freed', freed=devpages.pretty(
                done.get('recycled_bytes', 0) + done.get('deleted_bytes', 0) + done.get('restored_bytes', 0)))
        elif now['stage'] == 'asking':
            text = t('mcp.restore_heading' if now['mode'] == 'restore' else 'quick.confirm_heading',
                     count=now['count'], size=devpages.pretty(now['bytes']))
        else:
            text = t('mcp.preparing') if now['stage'] == 'preparing' else t('label.loading')
        status.configure(text=text)
        go.state(['!disabled' if now['stage'] == 'asking' and now['count'] else 'disabled'])
        root.after(200, refresh)

    ttk.Button(footer, text=t('btn.close'), command=close).pack(side='right', padx=8)
    tree.bind('<Button-1>', click)
    root.protocol('WM_DELETE_WINDOW', close)
    session.abandon = lambda: session.stage in ('preparing', 'asking') and root.after(0, root.destroy)
    refresh()
    root.mainloop()


def ask_user(identifier, request):
    if 'restore' in request:
        session = RestoreSession(identifier, request['restore'], str(request.get('note', '')))
    else:
        session = Session(identifier, [str(key) for key in request['keys']], [str(path) for path in request['paths']],
                          [str(path) for path in request.get('kept', ())], str(request.get('note', '')))
    session.abandon = lambda: None
    # When the AI program is gone, drop a question nobody waits for, but never a running cleanup.
    when_process_ends(request['parent'], lambda: session.abandon())
    session.work(session.prepare)
    try:
        show_web(session)
    except Exception:
        if session.stage in ('cleaning', 'finished'):
            raise
        import errorlog
        import sys
        errorlog.record(*sys.exc_info())
        session.cancel.clear()
        show_plain(session)
    return session.result


def main(argv):
    """--mcp-scan|--mcp-clean <id>: run one request file and leave a result file."""
    mode, identifier = argv[0], argv[1] if len(argv) > 1 else ''
    if not IDENTIFIER.fullmatch(identifier):
        return 2
    try:
        request = json.loads(request_path(identifier).read_text(encoding='utf-8'))
        if mode == '--mcp-scan':
            cancel = threading.Event()
            when_process_ends(request['parent'], cancel.set)
            result = scan(identifier, [str(root) for root in request['roots']], True, cancel)
        else:
            result = ask_user(identifier, request)
    except Exception as error:  # the server waits for a result file, so every failure must leave one
        result = {'status': 'failed', 'error': f'{type(error).__name__}: {error}'}
    write_json(result_path(identifier), result)
    return 0

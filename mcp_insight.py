"""Answers for AI programs that the app's own pages also give, or that need more than one source: drive space,
what a folder is, what grew, proven duplicates, wasted space, installed programs and what they left behind.

Functions that take a connection expect the latest scan opened read-only. Their results go into temporary
tables, so the user's scan is never written to.
"""

import functools
import os
import re
import shutil
import threading
import time
from collections import defaultdict
from types import SimpleNamespace

import cleaners
import i18n
import mcp_agents
import recyclebin
import windows
from mcp_access import ToolError

MB = 1024 * 1024
DAY_NS = 86_400 * 1_000_000_000


def drives():
    rows = []
    for root, fixed in windows.drives():
        try:
            usage = shutil.disk_usage(root)
        except OSError:
            continue  # an empty card reader
        limit = recyclebin.capacity(root)
        rows.append({'drive': root, 'type': 'fixed' if fixed else 'removable', 'size': usage.total, 'free': usage.free,
                     'free_percent': round(usage.free * 100 / usage.total, 1) if usage.total else 0,
                     'recycle_bin_bytes': recyclebin.used(root) or 0,
                     **({'recycle_bin_limit': limit} if limit else {}),
                     **({'recycle_bin_off': True} if limit == 0 else {})})
    return rows


def disk_health():
    import disk_health as reader
    names = {'used': 'percent_of_life_used', 'writes': 'bytes_written', 'hours': 'power_on_hours', 'roots': 'drives',
             'temperature': 'temperature_celsius', 'reason': 'details_missing_because'}
    return [{names.get(key, key): value for key, value in record.items() if key != 'number' and value not in (None, '', [])}
            for record in reader.collect()]


# ---- what a folder is ----

def _catalog_entries(path):
    """(the catalog entry this path is part of or None, the keys of entries inside it)."""
    here, inside = cleaners.normal(path), []
    for target in cleaners.CATALOG:
        for root, _ in cleaners.resolve(target):
            root = cleaners.normal(root)
            if cleaners.within(here, root):
                return target, []
            if cleaners.within(root, here) and target.key not in inside:
                inside.append(target.key)
    return None, inside


def _owner(path):
    """The installed program a path belongs to: by its folder, or by its name inside a settings folder."""
    import apps
    here = apps.normal(path)
    blocked = apps.blocked_folders()
    entries = [entry for entry in apps.read_entries() if entry['name']]
    best = None
    for entry in entries:
        folder = apps.resolve_folder(entry, blocked)
        if folder and apps.inside(here, apps.normal(folder)) and (best is None or len(folder) > len(best[1])):
            best = entry, folder
    if best:
        return {'program': best[0]['name'], 'publisher': best[0]['publisher'], 'known_by': 'its program folder'}
    for root in apps.data_roots():
        if not cleaners.within(here, apps.normal(root)):
            continue
        parts = os.path.relpath(here, apps.normal(root)).split('\\')[:2]
        names = {apps.name_key(part) for part in parts} - apps.GENERIC - {''}
        for entry in entries:
            app = SimpleNamespace(name=entry['name'], path='', publisher=entry['publisher'])
            if names & apps.leftover_names(app):
                return {'program': entry['name'], 'publisher': entry['publisher'], 'known_by': 'the folder name'}
    return None


def _inside(connection, folder_id):
    """What TaroDisk's rules say about everything below a folder."""
    below = ('WITH RECURSIVE inside(id) AS (SELECT ? UNION ALL SELECT f.id FROM folders_raw f JOIN inside '
             'ON f.parent_id = inside.id) ')
    advice = connection.execute(below + 'SELECT advice, sum(size), count(*) FROM files_raw WHERE folder_id IN inside '
                                'GROUP BY advice ORDER BY 2 DESC', (folder_id,)).fetchall()
    kinds = connection.execute(below + 'SELECT kind, sum(size) FROM files_raw WHERE folder_id IN inside '
                               'GROUP BY kind ORDER BY 2 DESC LIMIT 5', (folder_id,)).fetchall()
    newest = connection.execute(below + 'SELECT max(mtime) FROM files_raw WHERE folder_id IN inside '
                                'AND mtime < ?', (folder_id, time.time_ns())).fetchone()[0]
    return {'verdicts': [{'verdict': row[0], 'bytes': row[1], 'files': row[2]} for row in advice],
            'largest_kinds': [{'kind': row[0], 'bytes': row[1]} for row in kinds],
            **({'days_since_newest_file': max(0, (time.time_ns() - newest) // DAY_NS)} if newest else {})}


def explain(path):
    """What is known about a path without a scan."""
    import projects
    found = {}
    target, inside = _catalog_entries(path)
    if target:
        found['cache'] = {'key': target.key, 'name': target.name, 'safety': target.safety, 'note': target.note}
    if inside:
        found['caches_inside'] = inside
    parent, name = os.path.split(path.rstrip('\\'))
    try:
        names = {entry.name.lower() for entry in os.scandir(parent)}
        own = {entry.name.lower() for entry in os.scandir(path)} if os.path.isdir(path) else set()
    except OSError:
        names, own = set(), set()
    artifact = projects.match(name, parent, names) if name and names else None
    if artifact:
        found['rebuildable'] = {'stack': artifact[0], 'what': artifact[1], 'rebuild_with': artifact[2],
                                'needs_reinstall': artifact[3]}
    if '.git' in own:
        found['git_worktree' if mcp_agents.is_worktree(path) else 'git_repository'] = True
    if owner := _owner(path):
        found['belongs_to'] = owner
    return found


# ---- growth ----

def _temporary(connection):
    """Tables of the same names in the temporary database take the results that would go into the scan."""
    connection.executescript('''
        CREATE TEMP TABLE IF NOT EXISTS growth (id INTEGER PRIMARY KEY, previous INTEGER, delta INTEGER, change TEXT);
        CREATE TEMP TABLE IF NOT EXISTS duplicates (id INTEGER PRIMARY KEY, digest TEXT, reclaim INTEGER, links INTEGER);
        CREATE TEMP TABLE IF NOT EXISTS plan (rank INTEGER PRIMARY KEY, id INTEGER UNIQUE, estimate INTEGER, action TEXT, keep TEXT);
    ''')


def changed_folders(connection, limit):
    """The folders that explain the growth: the deepest one that holds nearly all of its parent's change."""
    own = dict(connection.execute('SELECT r.folder_id, sum(g.delta) FROM growth g JOIN files_raw r ON r.id = g.id '
                                  'GROUP BY r.folder_id'))
    folders = {row[0]: (row[1], row[2], row[3]) for row in
               connection.execute('SELECT id, parent_id, path, size FROM folders_raw')}
    total, children = defaultdict(int), defaultdict(list)
    for folder, delta in own.items():
        while folder in folders:
            total[folder] += delta
            folder = folders[folder][0]
    for folder in total:
        children[folders[folder][0]].append(folder)
    rows, stack = [], list(children[None])
    while stack:
        folder = stack.pop()
        if abs(total[folder]) < MB:
            continue
        inner = children[folder]
        if any(abs(total[child]) >= abs(total[folder]) * 0.2 for child in inner):
            stack += inner  # the change comes from a few places below; name those instead
        else:
            rows.append(folder)
    rows.sort(key=lambda folder: abs(total[folder]), reverse=True)
    return [{'path': folders[folder][1], 'change': total[folder], 'size_now': folders[folder][2]}
            for folder in rows[:limit]]


def growth(connection, scan_date, days, limit, cancel):
    import dashboard_data
    import engine
    roots = engine.scan_roots(connection)
    saved = [entry for entry in engine.list_baselines(i18n.DATA_DIR, roots, exclude_date=scan_date)
             if entry[0] < scan_date]
    if not saved:
        raise ToolError('There is no earlier scan of the same drives to compare with. TaroDisk keeps one per day, for '
                        'the last 5 days with a scan. Scan again another day, or use query_scan on ctime and mtime.')
    wanted = scan_date - (days or 0) * DAY_NS
    captured, source = next((entry for entry in saved if entry[0] <= wanted), saved[-1])  # newest first
    _temporary(connection)
    _, count, grown, smaller = engine.compare_baseline(connection, source, cancel)
    result = {'compared_with': day_time(captured), 'days_between': round((scan_date - captured) / DAY_NS, 1),
              'other_scans': [day_time(entry[0]) for entry in saved if entry[0] != captured],
              'changed_or_new_files': count, 'grown_bytes': grown, 'shrunk_bytes': smaller,
              'folders': changed_folders(connection, limit),
              'files': [{'path': entry['folder'] or entry['path'], 'change': entry['delta'], 'size_before': entry['previous'],
                         'size_now': entry['size'], **({'files': entry['count']} if entry['count'] > 1 else {})}
                        for entry in engine.growth_top(connection, limit)],
              'note': 'Deleted files are not in these numbers. total_change includes them.'}
    points = dashboard_data.trend(dashboard_data.trend_files(i18n.DATA_DIR, scan_date))['points']
    before = dict(points).get(captured)
    if before is not None and not i18n.read_settings().get('mcp_private'):
        result['total_change'] = points[-1][1] - before
    return result


def day_time(ns):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(ns / 1e9))


# ---- duplicates ----

def duplicates(connection, min_bytes, folder, limit, cancel):
    import engine
    _temporary(connection)
    checked, _, _, skipped, _ = engine.compare(connection, min_bytes, cancel, lambda *_: None, read_first=True)
    groups = defaultdict(list)
    for row in connection.execute(
            'SELECT u.digest, u.reclaim, u.links, d.path AS folder, r.name, r.size, r.mtime, r.advice FROM duplicates u '
            'JOIN files_raw r ON r.id = u.id JOIN folders_raw d ON d.id = r.folder_id'):
        groups[row['digest'], row['size']].append(row)
    prefix = cleaners.normal(folder) if folder else ''
    found = []
    for (_, size), rows in groups.items():
        copies = [{'path': os.path.join(row['folder'], row['name']), 'modified': day_time(row['mtime'])[:10],
                   'verdict': row['advice'], **({'hard_linked': True} if row['links'] > 1 else {})} for row in rows]
        if prefix and not any(cleaners.within(cleaners.normal(copy['path']), prefix) for copy in copies):
            continue
        found.append({'size': size, 'reclaimable': rows[0]['reclaim'], 'copies': copies})
    found.sort(key=lambda group: group['reclaimable'], reverse=True)
    return {'files_compared': checked, 'unreadable': skipped, 'groups_found': len(found),
            'reclaimable_bytes': sum(group['reclaimable'] for group in found), 'groups': found[:limit],
            'note': 'Every group is proven identical by content. Keep one copy of each. Copies marked verdict red '
                    'belong to a program and must stay.'}


# ---- wasted space ----

_COPY = re.compile(r'^(.*?)(?: ?\(\d+\)| - (?:Copy|複製|副本|コピー)(?: ?\(\d+\))?)(\.[^.]*)?$', re.IGNORECASE)
WASTE = (
    ('crash_dumps', "f.ext IN ('.dmp', '.mdmp', '.hdmp')", 'Memory snapshots of crashed programs. Only useful to whoever is looking into the crash.'),
    ('huge_logs', "f.ext IN ('.log', '.etl', '.trace', '.evtx') AND f.size > 104857600", 'A log this large often means a program writes errors nonstop. Find the program too.'),
    ('unfinished_downloads', "f.ext IN ('.crdownload', '.part', '.partial', '.opdownload', '.aria2', '.!ut', '.!qb') AND f.mtime < :week", 'Untouched for a week. A download program may still list it as paused.'),
    ('old_installers', "f.kind = 'installer' AND f.ext NOT IN ('.img', '.iso') AND f.advice != 'red' AND f.mtime < :quarter", 'Untouched for 90 days. Needed again only to reinstall.'),
    ('disk_images', "f.ext IN ('.iso', '.img', '.vhd', '.vhdx', '.vmdk', '.vdi', '.avhdx', '.qcow2') AND f.size > 104857600", 'Virtual machine disks hold a whole system: ask first. An .iso can usually be downloaded again.'),
)
SYSTEM_FILES = (
    (r'%SystemDrive%\hiberfil.sys', 'Hibernation and Fast Startup. An administrator can turn it off with: powercfg /h off'),
    (r'%SystemDrive%\pagefile.sys', 'Virtual memory, managed by Windows. Leave it unless the user moves it to another drive.'),
    (r'%SystemDrive%\Windows.old', 'The previous Windows version. Settings > System > Storage > Temporary files removes it, and with it the way back.'),
)


def waste(connection, limit):
    now = time.time_ns()
    times = {'week': now - 7 * DAY_NS, 'quarter': now - 90 * DAY_NS}
    found = []

    def add(kind, note, rows, total=None, count=None):
        if rows:
            found.append({'kind': kind, 'bytes': total if total is not None else sum(row['size'] for row in rows),
                          'files': count if count is not None else len(rows), 'note': note, 'largest': rows[:limit]})
    source = 'FROM files_raw f JOIN folders_raw d ON d.id = f.folder_id WHERE '
    for kind, where, note in WASTE:
        used = {key: value for key, value in times.items() if f':{key}' in where}
        count, total = connection.execute(f'SELECT count(*), sum(f.size) FROM files_raw f WHERE {where}', used).fetchone()
        rows = connection.execute(f'SELECT d.path, f.name, f.size, f.mtime, f.advice {source}{where} '
                                  f'ORDER BY +f.size DESC LIMIT {int(limit)}', used).fetchall() if count else []
        add(kind, note, [{'path': os.path.join(row[0], row[1]), 'size': row[2], 'modified': day_time(row[3])[:10],
                          'verdict': row[4]} for row in rows], total, count)

    copies = connection.execute(
        "SELECT f.folder_id, d.path, f.name, f.size FROM files_raw f JOIN folders_raw d ON d.id = f.folder_id "
        "WHERE f.size >= 1048576 AND f.advice != 'red' AND (f.name LIKE '%(_)%' OR f.name LIKE '% - %') "
        'ORDER BY f.size DESC LIMIT 5000').fetchall()
    twice = []
    for folder, path, name, size in copies:
        match = _COPY.match(name)
        if match and connection.execute('SELECT 1 FROM files_raw WHERE folder_id = ? AND size = ? AND name = ? COLLATE NOCASE',
                                        (folder, size, match[1].rstrip() + (match[2] or ''))).fetchone():
            twice.append({'path': os.path.join(path, name), 'size': size, 'probably_copy_of': match[1].rstrip() + (match[2] or '')})
    add('saved_twice', 'Same folder, same size and a name such as "file (1)". Prove it with find_duplicates before '
        'proposing it.', twice)

    system = []
    for pattern, note in SYSTEM_FILES:
        path = os.path.expandvars(pattern)
        meta = cleaners.stat_from_parent(path)
        size = meta.st_size if meta else 0
        if path.endswith('.old'):
            row = connection.execute('SELECT size FROM folders_raw WHERE path = ? COLLATE NOCASE', (path,)).fetchone()
            size = row[0] if row else 0
        if size:
            system.append({'path': path, 'size': size, 'how': note})
    if system:
        found.append({'kind': 'windows_files', 'bytes': sum(row['size'] for row in system), 'files': len(system),
                      'note': 'Cannot be cleaned with propose_cleanup. Tell the user how.', 'largest': system})
    return sorted(found, key=lambda group: group['bytes'], reverse=True)


# ---- programs ----

def programs(cancel, unused_days, limit):
    import apps
    fixed = [root for root, is_fixed in windows.drives() if is_fixed]
    found = apps.find(fixed, cancel, lambda _: None, lambda *_: None, admin=cleaners.is_admin())
    now = time.time()
    if unused_days:
        found = [app for app in found if app.last_used and now - app.last_used > unused_days * 86400]
    return {'count': len(found), 'programs': [
        {'name': app.name, 'publisher': app.publisher, 'version': app.version, 'size': app.size,
         'path': app.path, **({'size_is': app.size_source} if app.size_source not in ('measured', '') else {}),
         **({'installed': time.strftime('%Y-%m-%d', time.localtime(app.installed))} if app.installed else {}),
         **({'days_since_last_use': int((now - app.last_used) // 86400)} if app.last_used else {})}
        for app in found[:limit]],
        'removing': 'Programs cannot be removed from here. The user uninstalls them in TaroDisk > Installed Programs or '
                    'in Windows Settings.',
        'note': 'Windows only records programs opened from the desktop. One started by other programs or in a terminal, such as Git, looks unused or has no date: ask.'}


def leftovers(cancel):
    """Settings and caches of programs TaroDisk listed before and Windows no longer does."""
    import apps
    import devpages
    _, saved = devpages.load_cache('apps')
    if not isinstance(saved, list):
        return []
    remaining = apps.installed_now('')
    present = {app.key for app in remaining} | {apps.name_key(app.name) for app in remaining}
    found = {}
    for row in saved:
        if cancel.is_set() or not isinstance(row, dict) or not row.get('name') or row.get('game'):
            continue
        if row.get('key') in present or apps.name_key(row['name']) in present:
            continue
        gone = SimpleNamespace(name=row['name'], publisher=row.get('publisher', ''), path=row.get('path', ''), key=row.get('key', ''))
        for item in apps.find_leftovers(gone, remaining, cancel, own=(str(i18n.DATA_DIR),)):
            if not item.size:
                continue
            found.setdefault(cleaners.normal(item.path), {
                'program': row['name'], 'path': item.path, 'size': item.size,
                'what': 'program folder' if item.kind == 'program' else 'settings or caches'})
    return sorted(found.values(), key=lambda item: item['size'], reverse=True)


def unmatched_folders(connection, limit):
    """Large, long untouched settings folders that no installed program's name explains. Only a hint."""
    import apps
    known = set()
    for app in apps.installed_now(''):
        known |= apps.leftover_names(app) | {apps.name_key(app.publisher)}
    known.discard('')
    blocked, rows = apps.blocked_folders(), []
    for root in apps.data_roots():
        parent = connection.execute('SELECT id FROM folders_raw WHERE path = ? COLLATE NOCASE', (os.path.normpath(root),)).fetchone()
        for folder in connection.execute('SELECT id, path, size FROM folders_raw WHERE parent_id = ? AND size > ?',
                                         (parent[0], 100 * MB)).fetchall() if parent else ():
            key = apps.name_key(os.path.basename(folder['path']))
            if not apps.meaningful(key) or any(key in name or name in key for name in known if len(name) > 3):
                continue
            if not apps.acceptable(folder['path'], blocked) or any(_catalog_entries(folder['path'])):
                continue  # Package Cache is needed to uninstall; caches are listed elsewhere
            idle = _inside(connection, folder['id']).get('days_since_newest_file')
            if idle and idle > 180:
                rows.append({'path': folder['path'], 'size': folder['size'], 'days_since_newest_file': idle})
    return sorted(rows, key=lambda row: row['size'], reverse=True)[:limit]


@functools.lru_cache(maxsize=1)
def _appdata_exceptions(minute):
    cancel = threading.Event()
    paths = [path for _, path, _ in mcp_agents.old_version_paths()]
    return paths + [item['path'] for item in leftovers(cancel)]


def appdata_exceptions():
    """The only places inside AppData a proposal may name: proven leftovers and old copies of coding programs.
    Worked out at most once a minute, because a proposal checks every path."""
    return _appdata_exceptions(int(time.monotonic() // 60))

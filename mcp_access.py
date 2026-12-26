"""What AI programs may see and do through TaroDisk, as the user set it, and a record of what they did.

Settings hold the access level and the private folders. Three small files in the mcp data folder hold the
things the user decided to keep, the calls AI programs made and the cleanups that can be put back. All
three keep a fixed number of entries, so they stay small however long TaroDisk is used.
"""

import json
import os
import sqlite3
import time
from contextlib import suppress

import cleaners
import i18n
import mcp_helper
import windows

OFF, LOOK, SUGGEST = 'off', 'look', 'suggest'
LEVELS = (OFF, LOOK, SUGGEST)
MAX_KEPT = 300
MAX_PRIVATE = 100
MAX_CALLS = 300
MAX_LOG_BYTES = 256 * 1024
MAX_DETAIL = 160
MAX_REASON = 200
HIDDEN = '[private]'


class ToolError(Exception):
    """A failure the AI should read and act on."""


def level():
    value = i18n.read_settings().get('mcp_access', SUGGEST)
    return value if value in LEVELS else OFF  # a value from a newer version must not open more than intended


def _file(name):
    return mcp_helper.FOLDER / name


def _load(name):
    try:
        data = json.loads(_file(name).read_text(encoding='utf-8'))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


# ---- private folders ----

def private_folders():
    saved = i18n.read_settings().get('mcp_private', [])
    return [path for path in saved if isinstance(path, str)] if isinstance(saved, list) else []


def set_private(paths):
    kept = {cleaners.normal(path): path for path in paths}
    i18n.update_settings(mcp_private=list(kept.values())[:MAX_PRIVATE])


def _real(path):
    """Where a path really is: without folder links, short names and drive letters made with "subst"."""
    try:
        return cleaners.plain_path(os.path.realpath(path))
    except (OSError, ValueError):
        return os.path.abspath(path)


def hidden_folders(roots=None):
    """The private folders under every name they can have below these roots (default: all drives)."""
    folders = private_folders()
    return spellings(folders, [root for root, _ in windows.drives()] if roots is None else roots) if folders else []


def spellings(folders, roots):
    actual = [_real(folder) for folder in folders]
    found = {cleaners.normal(folder): folder for folder in (*folders, *actual)}
    for root in roots:
        place = _real(root)
        if cleaners.normal(place) == cleaners.normal(root):
            continue
        for folder in actual:
            if cleaners.within(folder, place):
                other = os.path.join(root, os.path.relpath(folder, place))
            elif cleaners.within(place, folder):
                other = root
            else:
                continue
            found.setdefault(cleaners.normal(other), os.path.normpath(other))
    return list(found.values())


def is_private(path, folders=None):
    folders = private_folders() if folders is None else folders
    places = [cleaners.normal(place) for place in (path, _real(path))] if folders else ()
    return any(cleaners.within(place, cleaners.normal(name)) for folder in folders
               for name in (folder, _real(folder)) for place in places)


def other_name_for_this_pc(path):
    """True for a network or device path that leads to a drive of this PC, such as \\\\localhost\\C$.
    The private folders are not recognised below it, and the drive letter works just as well."""
    path = _real(path)
    if not path.startswith('\\\\'):
        return False
    if path[2:4] in ('?\\', '.\\'):
        return True
    while True:  # the volume's serial number is the same however it is reached
        try:
            volume = os.stat(path).st_dev
            break
        except OSError:
            above = os.path.dirname(path)
            if above == path:
                return False
            path = above
    for root, _ in windows.drives():
        with suppress(OSError):
            if os.stat(root).st_dev == volume:
                return True
    return False


def hide(value, folders):
    """Take everything that names a private folder out of a result: list entries go, other texts are blanked."""
    needles = [cleaners.normal(folder).rstrip('\\') for folder in folders]

    def named(text):
        text = text.lower().replace('/', '\\')
        for needle in needles:
            start = text.find(needle)
            while start >= 0:
                if text[start + len(needle):start + len(needle) + 1] in ('', '\\', '"', "'", ' ', ':', ')', ',', ';', '|'):
                    return True
                start = text.find(needle, start + 1)
        return False

    def touched(item):
        if isinstance(item, str):
            return named(item)
        # Only an entry's own texts decide: a group stays, without the private part inside it.
        return isinstance(item, dict) and any(isinstance(text, str) and named(text) for text in item.values())

    def clean(item):
        if isinstance(item, str):
            return HIDDEN if named(item) else item
        if isinstance(item, dict):
            return {key: clean(part) for key, part in item.items()}
        if isinstance(item, (list, tuple)):
            return [clean(part) for part in item if not touched(part)]
        return item
    return clean(value) if needles else value


# The tables an AI's own SQL may read, and the ones that would name files outside the filtered views.
_FILTERED = ('files_raw', 'folders_raw')
_READS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, 33}  # 33: SQLITE_RECURSIVE


def shield(connection, folders):
    """Hide private folders from every query on this connection. Returns an authorizer for the AI's own SQL.

    Temporary views with the names of the real tables come first when a query names a table. SQL could still
    say main.files_raw or d0.files_raw (on federated multi-drive connections), so the authorizer allows the
    real tables only from inside the views. Those have random names, because SQLite reports a common table
    expression by its name in the same way as a view.
    """
    if not folders:
        return lambda action, *_: sqlite3.SQLITE_OK if action in _READS else sqlite3.SQLITE_DENY
    import secrets
    folders = spellings(folders, [row[0] for row in connection.execute(
        'SELECT path FROM folders_raw WHERE parent_id IS NULL').fetchall()])
    mark = secrets.token_hex(16)
    attached = [row[1] for row in connection.execute('PRAGMA database_list').fetchall()
                if row[1] not in ('main', 'temp')]
    sources = attached if attached else ['main']
    source_set = set(sources)

    connection.execute(f'CREATE TEMP TABLE hidden_{mark} (id INTEGER PRIMARY KEY)')
    wanted = {cleaners.normal(folder) for folder in folders}
    for path in {os.path.normpath(folder) for folder in folders}:
        connection.execute(f'INSERT OR IGNORE INTO hidden_{mark} SELECT id FROM folders_raw WHERE path = ?', (path,))
    if connection.execute(f'SELECT count(*) FROM hidden_{mark}').fetchone()[0] < len(wanted):
        # Another spelling, or not in this scan. SQLite's own NOCASE knows only English letters.
        candidates = connection.execute('SELECT id, path FROM folders_raw')
        connection.executemany(f'INSERT OR IGNORE INTO hidden_{mark} VALUES (?)',
                               ((row[0],) for row in candidates if cleaners.normal(row[1]) in wanted))
    # A custom scan can start *inside* a private folder, without an entry for its parent.
    roots = connection.execute('SELECT id,path FROM folders_raw WHERE parent_id IS NULL')
    connection.executemany(f'INSERT OR IGNORE INTO hidden_{mark} VALUES (?)',
                           ((row[0],) for row in roots if is_private(row[1], folders)))
    connection.execute(f'''
        INSERT OR IGNORE INTO hidden_{mark}
        WITH RECURSIVE inside(id) AS (
            SELECT id FROM hidden_{mark}
            UNION SELECT f.id FROM folders_raw f JOIN inside ON f.parent_id = inside.id)
        SELECT id FROM inside''')
    # Subtract only the outermost hidden subtrees from the precomputed ancestor totals.
    connection.execute(f'CREATE TEMP TABLE removed_{mark} (id INTEGER PRIMARY KEY, bytes INTEGER, files INTEGER)')
    connection.execute(f'''
        INSERT INTO removed_{mark}
        WITH RECURSIVE ancestors(id, bytes, files) AS (
            SELECT f.parent_id, f.size, f.count FROM hidden_{mark} h JOIN folders_raw f ON f.id=h.id
            WHERE f.parent_id IS NOT NULL AND f.parent_id NOT IN (SELECT id FROM hidden_{mark})
            UNION ALL
            SELECT f.parent_id, a.bytes, a.files FROM ancestors a JOIN folders_raw f ON f.id=a.id
            WHERE f.parent_id IS NOT NULL)
        SELECT id, sum(bytes), sum(files) FROM ancestors GROUP BY id''')
    connection.commit()

    # Replace any federated temp views so they cannot bypass the hidden-folder filter.
    for old_view in ('files', 'folders', 'issues', 'files_raw', 'folders_raw'):
        connection.execute(f'DROP VIEW IF EXISTS temp.{old_view}')

    for table, column in (('files_raw', 'folder_id'), ('folders_raw', 'id')):
        select, join = 'f.*', ''
        if table == 'folders_raw':
            select = ('f.id, f.path, f.parent_id, max(0, f.size-coalesce(r.bytes,0)) AS size, '
                      'max(0, f.count-coalesce(r.files,0)) AS count')
            join = f'LEFT JOIN temp.removed_{mark} r ON r.id=f.id'
        union = ' UNION ALL '.join(
            f'SELECT {select} FROM {src}.{table} f {join} WHERE f.{column} NOT IN (SELECT id FROM temp.hidden_{mark})'
            for src in sources
        )
        connection.execute(f'CREATE TEMP VIEW {table}_{mark} AS {union}')
        connection.execute(f'CREATE TEMP VIEW {table} AS SELECT * FROM temp.{table}_{mark}')
    inner = {f'{table}_{mark}' for table in _FILTERED}

    def allow(action, first, second, database, source):
        if action not in _READS:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ and source not in inner:
            if database == 'temp' and second and first in (f'hidden_{mark}', f'removed_{mark}'):
                return sqlite3.SQLITE_DENY
            if 'schema' in first or 'master' in first:
                return sqlite3.SQLITE_DENY
            if database in source_set and first not in ('strings', 'duplicates', 'growth'):
                return sqlite3.SQLITE_DENY
            if database == 'main' and first not in ('strings', 'duplicates', 'growth'):
                return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    return allow


# ---- what the user decided to keep ----

def kept():
    return [entry for entry in _load('kept.json') if isinstance(entry, dict) and isinstance(entry.get('item'), str)]


def _same(first, second):
    return cleaners.normal(first) == cleaners.normal(second) if ':' in first and ':' in second else first == second


def keep(items, reason=''):
    entries = [entry for entry in kept() if not any(_same(entry['item'], item) for item in items)]
    entries += [{'item': item, 'reason': reason[:MAX_REASON], 'time': time.time()} for item in dict.fromkeys(items)]
    if len(entries) > MAX_KEPT:
        raise ToolError(f'TaroDisk remembers at most {MAX_KEPT} items. Forget some first, or keep a parent folder.')
    mcp_helper.write_json(_file('kept.json'), entries)


def forget(items):
    entries = kept()
    left = [entry for entry in entries if not any(_same(entry['item'], item) for item in items)]
    if len(left) != len(entries):
        mcp_helper.write_json(_file('kept.json'), left)
    return len(entries) - len(left)


def protected_paths():
    """Paths no proposal may include: what the user keeps and what the user hides."""
    return [entry['item'] for entry in kept() if ':' in entry['item']] + hidden_folders()


# ---- what AI programs did ----

def record_call(client, tool, arguments, ok, seconds):
    """One line per tool call, for the user to read in Settings. Failing to write must never fail the call."""
    detail = json.dumps(arguments, ensure_ascii=False) if arguments else ''
    line = json.dumps({'time': time.time(), 'client': str(client)[:60], 'tool': str(tool)[:40],
                       'detail': detail[:MAX_DETAIL], 'ok': ok, 'seconds': round(seconds, 1)}, ensure_ascii=False)
    path = _file('calls.jsonl')
    with suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8', errors='backslashreplace') as stream:
            stream.write(line + '\n')
        if path.stat().st_size > MAX_LOG_BYTES:
            lines = path.read_text(encoding='utf-8').splitlines()[-MAX_CALLS // 2:]
            path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def calls(limit=MAX_CALLS):
    """The newest calls first."""
    try:
        lines = _file('calls.jsonl').read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return []
    found = []
    for line in reversed(lines[-limit:]):
        with suppress(ValueError):
            entry = json.loads(line)
            if isinstance(entry, dict):
                found.append(entry)
    return found


def clear_calls():
    with suppress(OSError):
        _file('calls.jsonl').unlink(missing_ok=True)

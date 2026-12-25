"""Pre-computed totals for the analysis charts, kept next to a scan database.

The File types, File age and file-list charts each add up every file of the scan. On a few
million files that is a full pass over the database per page, which is slow the first time a page
opens. After a scan the app builds one small table of totals per (day last modified, type, verdict)
in the background, and the charts add those rows up instead.

The totals live in a sidecar file (<database>.summary.json), not inside the scan database: the
database is sealed with a checksum that the next incremental scan verifies, and writing to it would
break that seal. The sidecar records the database's size and modification time and is ignored when
they no longer match.
"""

from contextlib import suppress
import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path

VERSION = 1
DAY_NS = 86_400 * 1_000_000_000


def summary_path(database):
    return Path(str(database) + '.summary.json')


def _stamp(database):
    stat = os.stat(database)
    return stat.st_size, stat.st_mtime_ns


def build(database):
    """Add up the scan once and write the sidecar. Returns the rows, or None if the scan has no files."""
    database = Path(database)
    stamp = _stamp(database)
    connection = sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        connection.execute('PRAGMA trusted_schema=OFF')
        table = 'files_raw' if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='files_raw'").fetchone() else 'files'
        # Floor division, so files modified before 1970 land in the right (negative) day too.
        rows = [tuple(row) for row in connection.execute(
            f'SELECT CASE WHEN mtime >= 0 THEN mtime / {DAY_NS} ELSE (mtime - {DAY_NS - 1}) / {DAY_NS} END AS day, '
            f'kind, advice, sum(size), count(*) FROM {table} GROUP BY day, kind, advice')]
    finally:
        connection.close()
    if _stamp(database) != stamp:
        return None  # the database changed while it was read; the next build will catch up
    payload = {'version': VERSION, 'size': stamp[0], 'mtime_ns': stamp[1], 'rows': rows}
    target = summary_path(database)
    pending = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=target.parent, delete=False) as stream:
            pending = Path(stream.name)
            json.dump(payload, stream, separators=(',', ':'))
        os.replace(pending, target)
    except OSError:
        if pending is not None:
            with suppress(OSError):
                pending.unlink(missing_ok=True)
    return rows


def load(database):
    """The rows for this database, or None when there is no sidecar or it belongs to an older state."""
    try:
        payload = json.loads(summary_path(database).read_text(encoding='utf-8'))
        if (payload.get('version') == VERSION
                and (payload.get('size'), payload.get('mtime_ns')) == _stamp(database)):
            return [tuple(row) for row in payload['rows']]
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def merge(row_lists):
    """Combine multiple per-drive summary row lists into one aggregated list."""
    totals = {}
    for rows in row_lists:
        if not rows:
            continue
        for day, kind, advice, size, count in rows:
            key = (day, kind, advice)
            s, c = totals.get(key, (0, 0))
            totals[key] = (s + size, c + count)
    return [(day, kind, advice, size, count) for (day, kind, advice), (size, count) in totals.items()]


def load_many(databases):
    """Return merged rows only when every database has an up-to-date sidecar, else None."""
    paths = [Path(db) for db in databases if db]
    if not paths:
        return None
    loaded = []
    for path in paths:
        rows = load(path)
        if rows is None:
            return None
        loaded.append(rows)
    return merge(loaded)


def build_many(databases):
    """Load cached sidecars where valid, build only missing/stale drives, and return merged rows."""
    paths = [Path(db) for db in databases if db]
    if not paths:
        return None
    results = []
    for path in paths:
        rows = load(path)
        if rows is None:
            rows = build(path)
        if rows is None:
            return None
        results.append(rows)
    return merge(results)


def age_cutoffs(now=None, days=(30, 90, 365)):
    """The File age band limits in ns, newest first. Each is the last nanosecond of a day, so a
    file list filtered with `mtime > cutoff` holds exactly the files this summary counts per day."""
    now = time.time() if now is None else now
    return tuple((int((now - day * 86_400) * 1_000_000_000) // DAY_NS + 1) * DAY_NS - 1 for day in days)


def _day(ns):
    return ns // DAY_NS


def by_kind(rows):
    """[(kind, size, count)], largest first: the File types chart."""
    totals = {}
    for _, kind, _, size, count in rows:
        s, c = totals.get(kind, (0, 0))
        totals[kind] = (s + size, c + count)
    return sorted(((k, s, c) for k, (s, c) in totals.items()), key=lambda item: item[1], reverse=True)


def by_age_band(rows, cutoffs):
    """{band: (size, count)} for the File age bands; cutoffs are the 30/90/365-day marks in ns, newest first."""
    days = [_day(cutoff) for cutoff in cutoffs]
    totals = {}
    for day, _, _, size, count in rows:
        band = next((index for index, cut in enumerate(days) if day > cut), len(days))
        s, c = totals.get(band, (0, 0))
        totals[band] = (s + size, c + count)
    return totals


def by_advice(rows, *, kind=None, band=None, cutoffs=()):
    """{advice: (size, count)} for a file list, optionally only one type or one age band."""
    days = [_day(cutoff) for cutoff in cutoffs]
    totals = {}
    for day, row_kind, advice, size, count in rows:
        if kind is not None and row_kind != kind:
            continue
        if band is not None and next((i for i, cut in enumerate(days) if day > cut), len(days)) != band:
            continue
        s, c = totals.get(advice, (0, 0))
        totals[advice] = (s + size, c + count)
    return totals

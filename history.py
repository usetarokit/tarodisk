"""Activity log: every cleanup and uninstall the app carried out, newest first.

Stored as one small JSON file in the data folder. Each entry keeps totals and at most MAX_ITEMS
example items, and the file keeps at most MAX_ENTRIES entries, so it stays well under a megabyte
however much is cleaned. Display strings are not stored: only stable codes, paths and numbers.
"""

import json
import os
import tempfile
import threading
import time
from pathlib import Path

DATA = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'TaroKit' / 'DiskInspector'
NAME = 'history.json'
MAX_ENTRIES = 300
MAX_ITEMS = 20
MAX_TEXT = 260  # characters kept of one path or name
KINDS = ('quick', 'projects', 'ai', 'comfy', 'files', 'leftovers', 'uninstall')
STATUSES = ('completed', 'incomplete', 'skipped', 'not_started')


def _short(text):
    text = str(text)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + '…'


def from_report(kind, items, space_delta, elapsed, when=None):
    """An entry for one CleanupReport: items are its {'target', 'status', 'bytes', 'errors'} dicts."""
    freed = sum(int(item.get('bytes') or 0) for item in items)
    counts = {status: 0 for status in STATUSES}
    for item in items:
        counts[item.get('status') if item.get('status') in counts else 'not_started'] += 1
    biggest = sorted(items, key=lambda item: int(item.get('bytes') or 0), reverse=True)[:MAX_ITEMS]
    return {
        'time': when or time.time(),
        'kind': kind,
        'freed': freed,
        'total': len(items),
        'counts': counts,
        'errors': sum(len(item.get('errors') or ()) for item in items),
        'space': {root: int(delta) for root, delta in (space_delta or {}).items()},
        'elapsed': None if elapsed is None else round(float(elapsed), 1),
        'items': [[_short(item.get('target', '')), int(item.get('bytes') or 0), item.get('status', '')]
                  for item in biggest],
    }


def uninstall_entry(name, version, size, path, when=None):
    """An uninstall finished by the program's own uninstaller. size is what the program used, not what was freed."""
    return {
        'time': when or time.time(),
        'kind': 'uninstall',
        'freed': 0,
        'total': 1,
        'counts': {'completed': 1},
        'errors': 0,
        'space': {},
        'elapsed': None,
        'items': [[_short(' '.join(part for part in (name, version) if part)), int(size or 0), 'completed']],
        'path': _short(path or ''),
    }


def load(directory=None):
    """Entries newest first; an unreadable or foreign file gives an empty list."""
    try:
        data = json.loads((Path(directory or DATA) / NAME).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    entries = data.get('entries') if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    kept = [entry for entry in entries if isinstance(entry, dict) and entry.get('kind') in KINDS
            and isinstance(entry.get('time'), (int, float))]
    return sorted(kept, key=lambda entry: entry['time'], reverse=True)


def _write(directory, entries):
    directory = Path(directory or DATA)
    pending = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', dir=directory, encoding='utf-8', delete=False) as stream:
            pending = Path(stream.name)
            json.dump({'version': 1, 'entries': entries}, stream, ensure_ascii=False, separators=(',', ':'))
        os.replace(pending, directory / NAME)
        pending = None
    except OSError:
        return False
    finally:
        if pending is not None:
            try:
                pending.unlink(missing_ok=True)
            except OSError:
                pass
    return True


_RECORD_LOCK = threading.Lock()


def record(entry, directory=None):
    """Add one entry, dropping the oldest beyond MAX_ENTRIES. False when the file could not be written."""
    with _RECORD_LOCK:
        entries = [entry, *load(directory)][:MAX_ENTRIES]
        return _write(directory, entries)


def clear(directory=None):
    with _RECORD_LOCK:
        try:
            (Path(directory or DATA) / NAME).unlink(missing_ok=True)
        except OSError:
            return False
        return True


def totals(entries):
    """Space freed by all cleanups and how many operations there were."""
    total = 0
    for entry in entries:
        try:
            total += int(entry.get('freed') or 0)
        except (TypeError, ValueError, AttributeError):
            continue
    return total, len(entries)

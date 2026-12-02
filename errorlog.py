"""Write unexpected errors to error.log in the data folder.

The packaged app has no console, so an error in a click handler or a background thread
would otherwise vanish without a trace. The log stays on this PC; nothing is sent anywhere.
"""

import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

LIMIT = 1024 * 1024  # keep error.log under 1 MB; the previous one is kept as error.log.1

_lock = threading.Lock()
_state = {'path': None, 'version': '', 'listener': None}


def install(directory, root=None, version=''):
    """Send uncaught errors of the main thread, worker threads and Tk callbacks to the log."""
    _state['path'] = Path(directory) / 'error.log'
    _state['version'] = version
    sys.excepthook = record
    threading.excepthook = lambda args: (
        None if args.exc_type is SystemExit else record(args.exc_type, args.exc_value, args.exc_traceback))
    if root is not None:
        root.report_callback_exception = record


def listen(listener):
    """listener(path) is called, from any thread, after an error was written."""
    _state['listener'] = listener


def log_path():
    return _state['path']


def record(exc_type, exc_value, tb):
    text = ''.join(traceback.format_exception(exc_type, exc_value, tb))
    if sys.stderr is not None:  # a source run still prints it
        try:
            sys.stderr.write(text)
        except (OSError, ValueError):
            pass
    path = _state['path']
    if path is None:
        return
    stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    entry = f'--- {stamp} · TaroDisk {_state["version"]} · {threading.current_thread().name}\n{text}\n'
    try:
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file() and path.stat().st_size > LIMIT:
                path.replace(path.with_name(path.name + '.1'))
            with path.open('a', encoding='utf-8', errors='replace') as stream:
                stream.write(entry)
    except OSError:
        return  # a full or read-only disk must not turn one error into two
    listener = _state['listener']
    if listener is not None:
        try:
            listener(path)
        except Exception:  # noqa: BLE001 - reporting must never raise
            pass

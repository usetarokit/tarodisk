"""Scan and query real drives from the window and several AI programs at once, and check nothing breaks.

    py -3.12 tools/stress_scans.py [seconds]

Reads the fixed drives of this PC but only writes to a temporary data folder: the user's own scans, history
and settings are never opened. Uses the slow scan, so Windows asks for nothing. Exits 1 if a check fails.
"""
import collections
import ctypes as ct
import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_robot  # noqa: E402  first: it moves LOCALAPPDATA into a sandbox, which the servers inherit

import engine  # noqa: E402
import mcp_helper  # noqa: E402
import scanstore  # noqa: E402
import windows  # noqa: E402

engine.scan = ui_robot.real_scan  # the robot's stand-in would keep the native scanner out
DATA, REPO = ui_robot.DATA, ui_robot.REPO
DRIVES = [root for root, fixed in windows.drives() if fixed]
MIN_FREE = 10 << 30
stop, finished = threading.Event(), threading.Event()
problems, notes, seconds = [], collections.Counter(), collections.defaultdict(list)
started = time.monotonic()


def say(text):
    print(f'{time.monotonic() - started:6.1f}s  {text}', flush=True)


def problem(text):
    problems.append(text)
    say(f'PROBLEM  {text}')


class Client:
    """One AI program with its own MCP server."""

    def __init__(self, name):
        self.name, self.number = name, 0
        self.process = subprocess.Popen([sys.executable, str(REPO / 'mcp_server.py')], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding='utf-8')
        self.ask('initialize', clientInfo={'name': name})

    def ask(self, method, **params):
        self.number += 1
        self.process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': self.number, 'method': method, 'params': params}) + '\n')
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise ConnectionError(f'{self.name}: the server ended')
        return json.loads(line)['result']

    def tool(self, name, **arguments):
        begun = time.monotonic()
        while True:
            answer = self.ask('tools/call', name=name, arguments=arguments)
            text = answer['content'][0]['text']
            if answer['isError']:
                raise RuntimeError(text)
            result = json.loads(text)
            if not isinstance(result, dict) or result.get('status') != 'running':
                seconds[name].append(time.monotonic() - begun)
                return result

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            problem(f'{self.name}: the server did not end with its AI program')
            self.process.kill()
        self.process.stdout.close()


def program(name, work):
    """Repeat work(client, round) until time is up. A refused call is counted, a lost server is a problem."""
    def body():
        client = Client(name)
        turn = 0
        try:
            while not stop.is_set():
                try:
                    work(client, turn)
                except RuntimeError as error:
                    if 'no scan yet' in str(error):
                        notes[f'{name}: {error}'] += 1
                        time.sleep(1)
                    else:
                        problem(f'{name}: {error}')
                turn += 1
        except Exception as error:
            problem(f'{name}: {type(error).__name__}: {error}')
        finally:
            client.close()
    thread = threading.Thread(target=body, name=name)
    thread.start()
    return thread


def scan(client, roots):
    result = client.tool('scan', roots=roots, fast=False)
    notes[f'{client.name}: scans' + (' (joined)' if result.get('joined_drives') else '')] += 1
    say(f'{client.name} scanned {roots}: {result.get("files"):,} files in {result.get("seconds")} s'
        + (f', joined {result["joined_drives"]}' if result.get('joined_drives') else ''))


def every_drive(client, turn):
    scan(client, DRIVES)


def one_drive(client, turn):
    scan(client, [DRIVES[turn % len(DRIVES)]])


def folder(client, turn):
    scan(client, [str((REPO, Path(sys.base_prefix))[turn % 2])])
    stop.wait(20)  # these are quick; leave the questions time with the big scans


def questions(client, turn):
    result = client.tool('overview')
    if 'scanned_folders' in result:
        shown, counted = result['last_scan'].get('files'), sum(row['files'] for row in result['scanned_folders'])
        if shown != counted:
            problem(f'overview mixes two scans: {shown} and {counted} files')
    client.tool('find_files', min_mb=random.choice((1, 100, 1000)), limit=5)
    client.tool('find_files', folder=random.choice(DRIVES), extensions=['zip'], limit=5)
    client.tool('query_scan', sql='SELECT count(*) AS n, sum(size) AS s FROM files_raw')
    client.tool('inspect', path=str(REPO))
    try:
        client.tool('what_changed', limit=5)
    except RuntimeError as error:
        if 'no earlier scan' not in str(error):
            raise
        notes['nothing to compare with yet'] += 1
    notes['question rounds'] += 1


def killed():
    """An AI program that is closed by force in the middle of a scan, again and again."""
    while not stop.wait(5):
        client = Client('killed')
        try:
            client.process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': 9, 'method': 'tools/call', 'params': {
                'name': 'scan', 'arguments': {'roots': [random.choice(DRIVES)], 'fast': False}}}) + '\n')
            client.process.stdin.flush()
            stop.wait(random.uniform(1, 12))
        finally:
            client.process.kill()
            client.process.wait()
            client.process.stdin.close()
            client.process.stdout.close()
        notes['killed during a scan'] += 1


peak = collections.Counter()


def watch():
    """The registry must always name scans that exist, and old scans must not pile up."""
    while not finished.wait(0.2):
        try:
            registry = scanstore.read_registry(DATA, keep_missing=True)
        except Exception as error:
            problem(f'registry: {error!r}')
            continue
        missing = [root for root, entry in ((registry or {}).get('drives') or {}).items()
                   if not (DATA / entry['database']).is_file()]
        if missing:  # it may have been replaced since it was read
            again = scanstore.read_registry(DATA, keep_missing=True)
            for root in missing:
                if again['drives'][root]['database'] == registry['drives'][root]['database']:
                    problem(f'the registry names a scan of {root} that is gone')
        size = files = 0
        for path in list(DATA.glob('scan-*')) + list(mcp_helper.FOLDER.glob('scan-*')):
            try:
                size += path.stat().st_size
                files += path.suffix == '.sqlite'
            except OSError:
                pass
        peak['MB of scans'] = max(peak['MB of scans'], size >> 20)
        peak['scan files'] = max(peak['scan files'], files)
        if shutil.disk_usage(DATA).free < MIN_FREE and not stop.is_set():
            problem('stopped early: less than 10 GB free')
            stop.set()


def scanners_left():
    """Native scanners that write into the sandbox."""
    script = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -like '*scanner*' } | "
              'ForEach-Object { "$($_.ProcessId) $($_.Name) $($_.CommandLine)" }')
    out = subprocess.run(['powershell', '-NoProfile', '-Command', script], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if ui_robot.SANDBOX.name in line]


def check_files(app):
    """After everything stopped: what is published is whole, and it is what the window shows."""
    registry = scanstore.read_registry(DATA, keep_missing=True)
    entries = scanstore.all_drive_entries(DATA, registry)
    if {root for root, _, _ in entries} != set(DRIVES):
        problem(f'published drives {[root for root, _, _ in entries]}, expected {DRIVES}')

    def check(path, count, label):
        with closing(sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True)) as connection:
            state = connection.execute('PRAGMA quick_check').fetchone()[0]
            rows = connection.execute('SELECT count(*) FROM files_raw').fetchone()[0]
        if state != 'ok' or rows != count:
            problem(f'{label}: {state}, {rows} rows, {count} published')
        say(f'{label}: {rows:,} files, {state}')

    checks = [(path, entry['count'], root) for root, entry, path in entries]
    if mcp_helper.LATEST.is_file():
        latest = json.loads(mcp_helper.LATEST.read_text(encoding='utf-8'))
        checks.append((mcp_helper.FOLDER / latest['database'], latest['files'], 'folder scan'))
    threads = [threading.Thread(target=check, args=item) for item in checks]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    shown = [path.name for path in app._active_db_list()]
    wanted = [path.name for _, _, path in scanstore.active_entries(DATA, registry)]
    if shown != wanted:
        problem(f'the window shows {shown}, published is {wanted}')
    if app.count != sum(entry['count'] for _, entry, _ in entries):
        problem(f'the window counts {app.count} files')
    left = {path.name for path in DATA.glob('scan-*.sqlite')} - {path.name for _, _, path in entries}
    say(f'unreferenced scans left: {len(left)}, by {notes["killed during a scan"]} forced ends')
    # What a killed program leaves is swept an hour later; make that hour pass.
    for path in DATA.glob('scan-*'):
        if not any(path.name.startswith(name) for name in wanted):
            os.utime(path, (time.time() - 2 * scanstore.LEFTOVER_AGE,) * 2)
    scanstore.sweep_unreferenced(DATA)
    left = {path.name for path in DATA.glob('scan-*.sqlite')} - {path.name for _, _, path in entries}
    if left:
        problem(f'scans never removed: {sorted(left)}')


def main(length):
    windows.enable_dpi_awareness()
    robot = ui_robot.Robot()
    app = robot.app
    app.fast_scan.set(False)
    threads = [program('all-drives', every_drive), program('one-drive', one_drive), program('folders', folder),
               program('questions', questions), threading.Thread(target=killed)]
    threads[-1].start()
    watcher = threading.Thread(target=watch)
    watcher.start()
    slowest, scans, last = 0.0, 0, None
    end = time.monotonic() + length

    def pump():
        nonlocal slowest
        begun = time.monotonic()
        robot.root.update()
        slowest = max(slowest, time.monotonic() - begun)
        time.sleep(0.02)

    try:
        while time.monotonic() < end and not stop.is_set():
            if not app.job and not app.pending_external_reload:
                if last is not None:
                    say(f'window scanned {last}: shows {app.count:,} files')
                    for _ in range(100):  # look at the result a moment, as a person would
                        pump()
                last = ui_robot.disk_app.scope_all() if scans % 2 == 0 else DRIVES[-1]
                app.scope.set(last)
                app.start_scan()
                scans += 1
            pump()
        say('time is up: letting everything finish')
        stop.set()
        finish = time.monotonic() + 300
        while (app.job or app.pending_external_reload or any(t.is_alive() for t in threads)) and time.monotonic() < finish:
            pump()
        if app.job or any(t.is_alive() for t in threads):
            problem(f'still running after 5 minutes: window {app.job}, {[t.name for t in threads if t.is_alive()]}')
        finished.set()
        watcher.join()
        for _ in range(150):
            pump()
        app.check_external_scan()
        app.scope.set(ui_robot.disk_app.scope_all())
        check_files(app)
        for line in scanners_left():
            problem(f'a scanner outlived its program: {line}')
        errors = [dialog for dialog in robot.dialogs.take() if dialog[0] == 'showerror']
        for error in robot.errors + errors:
            problem(f'window: {error}')
    finally:
        stop.set()
        finished.set()
        robot.close()
        shutil.rmtree(ui_robot.SANDBOX, ignore_errors=True)
    say(f'window: {scans} scans, slowest reaction {slowest:.2f} s')
    for name, times in sorted(seconds.items()):
        times.sort()
        say(f'{name}: {len(times)} calls, median {times[len(times) // 2]:.2f} s, slowest {times[-1]:.2f} s')
    for label, count in sorted((notes + peak).items()):
        say(f'{label}: {count}')
    print(f'{len(problems)} problems' if problems else 'PASSED')
    return 1 if problems else 0


if __name__ == '__main__':
    code = main(float(sys.argv[1]) if len(sys.argv) > 1 else 300)
    sys.stdout.flush()
    os._exit(code)

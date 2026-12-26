"""What AI coding programs leave behind: finished Git worktrees and old copies of the programs themselves."""

import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cleaners

# Folders where every entry is one complete version of a program, and only the newest is started.
VERSION_FOLDERS = (
    ('Claude Code', r'%USERPROFILE%\.local\share\claude\versions'),
    ('Claude Code (Claude app)', r'%APPDATA%\Claude\claude-code'),
    ('Claude Code (Claude app)', r'%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude\claude-code'),
)
VERSION = re.compile(r'v?(\d+(?:\.\d+)+)')
GIT_SECONDS = 20
MAX_WORKTREES = 200


def _size(path, cancel):
    if os.path.isfile(path):
        return os.path.getsize(path)
    import projects
    return projects.folder_size(path, cancel)[0]


def old_version_paths():
    """[(program, path, newest version)] for every version but the newest."""
    import glob
    found = []
    for program, pattern in VERSION_FOLDERS:
        for folder in glob.glob(os.path.expandvars(pattern)):
            try:
                versions = [(tuple(map(int, match[1].split('.'))), entry.name, entry.path)
                            for entry in os.scandir(folder) if (match := VERSION.fullmatch(entry.name))]
            except OSError:
                continue
            versions.sort()
            found += [(program, path, versions[-1][1]) for _, _, path in versions[:-1]]
    return found


def old_versions(cancel):
    return [{'program': program, 'path': path, 'size': _size(path, cancel), 'newest_kept': newest,
             'note': 'Only the newest version is started. A copy that is still running stays in place.'}
            for program, path, newest in old_version_paths()]


def _git(folder, *arguments):
    """Read from a repository without running its hooks, its file monitor or anything that writes."""
    environment = {**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0'}
    try:
        done = subprocess.run(['git', '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=NUL', '-C', folder, *arguments],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=GIT_SECONDS,
                              stdin=subprocess.DEVNULL, env=environment, creationflags=cleaners.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def is_worktree(folder):
    """The main repository's record of this worktree, or '' when the folder is not a linked worktree."""
    try:
        text = Path(folder, '.git').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''
    target = text.partition('gitdir:')[2].strip().replace('/', '\\')
    return target if '\\worktrees\\' in target.lower() else ''


def worktree(folder, cancel):
    """How finished one worktree is. finished means nothing would be lost: no changes, and every commit is elsewhere."""
    record = is_worktree(folder)
    if not record:
        return None
    main = os.path.dirname(re.split(r'\\worktrees\\', record, flags=re.IGNORECASE)[0])
    item = {'path': folder, 'repository': main, 'size': _size(folder, cancel)}
    status = _git(folder, 'status', '--porcelain', '--untracked-files=normal')
    if status is None:
        return {**item, 'finished': False, 'why': 'Git could not read it, so its state is unknown.'}
    changed = len(status.splitlines())
    # Commits no other branch or remote has. The worktree's own branch stays in the main repository.
    detached = _git(folder, 'symbolic-ref', '-q', 'HEAD') is None
    only_here = _git(folder, 'rev-list', '--count', 'HEAD', '--not', '--branches', '--tags', '--remotes') if detached else '0'
    last = _git(folder, 'log', '-1', '--format=%ct')
    item['branch'] = (_git(folder, 'rev-parse', '--abbrev-ref', 'HEAD') or '').strip()
    if last and last.strip().isdigit():
        item['days_since_commit'] = max(0, int((time.time() - int(last)) // 86400))
    lost = int(only_here) if only_here and only_here.strip().isdigit() else 1
    ignored = _git(folder, 'status', '--porcelain', '--ignored', '--untracked-files=normal') or ''
    item['ignored_items'] = [line[3:] for line in ignored.splitlines() if line.startswith('!!')][:10]
    item['finished'] = not changed and not lost
    item['why'] = ('No uncommitted changes, and its commits are in the main repository. Check ignored_items for '
                   'files Git does not keep, such as .env.' if item['finished'] else
                   f'{changed} uncommitted changes' + (f', {lost} commits that exist only here' if lost else ''))
    return item


def worktrees(connection, cancel):
    """Linked worktrees of the latest scan. Git keeps a small .git file, not a folder, in each."""
    if not shutil.which('git'):
        return None
    rows = connection.execute("SELECT d.path FROM files_raw f JOIN folders_raw d ON d.id = f.folder_id "
                              "WHERE +f.size BETWEEN 8 AND 4096 AND f.name = '.git' LIMIT 5000").fetchall()
    folders = [row[0] for row in rows if is_worktree(row[0])][:MAX_WORKTREES]
    with ThreadPoolExecutor(max_workers=4) as pool:
        found = [item for item in pool.map(lambda folder: worktree(folder, cancel), folders) if item]
    return sorted(found, key=lambda item: (not item['finished'], -item['size']))

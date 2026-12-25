"""Connecting TaroDisk to the AI programs on this PC with one click, and disconnecting it again.

Each AI program keeps its MCP servers in its own settings file. Only the entry named tarodisk is written,
the rest of the file stays as it is, the previous version is kept beside it as .tarodisk-backup, and a file
that cannot be read is left alone.
"""

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

import cleaners
import i18n
from i18n import t

NAME = 'tarodisk'
CLI_SECONDS = 30


@dataclass(frozen=True)
class Client:
    key: str
    label: str        # a product name, the same in every language
    config: str       # the settings file; * for the folder Windows gives a Store app
    home: str         # exists when the program is installed or was used
    section: str = 'mcpServers'
    skills: str = ''  # the folder this program reads skills from
    command: str = '' # its own command line, preferred because the program may rewrite its file at any time


CLIENTS = (
    Client('claude_code', 'Claude Code', r'%USERPROFILE%\.claude.json', r'%USERPROFILE%\.claude',
           skills=r'%USERPROFILE%\.claude\skills', command='claude'),
    Client('claude_store', 'Claude', r'%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude\claude_desktop_config.json',
           r'%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude'),
    Client('claude_desktop', 'Claude', r'%APPDATA%\Claude\claude_desktop_config.json', r'%APPDATA%\Claude'),
    Client('codex', 'Codex', r'%USERPROFILE%\.codex\config.toml', r'%USERPROFILE%\.codex', section='mcp_servers',
           skills=r'%USERPROFILE%\.agents\skills'),
    Client('cursor', 'Cursor', r'%USERPROFILE%\.cursor\mcp.json', r'%USERPROFILE%\.cursor'),
    Client('vscode', 'VS Code', r'%APPDATA%\Code\User\mcp.json', r'%APPDATA%\Code\User', section='servers'),
    Client('gemini', 'Gemini CLI', r'%USERPROFILE%\.gemini\settings.json', r'%USERPROFILE%\.gemini',
           skills=r'%USERPROFILE%\.agents\skills'),
    Client('grok', 'Grok', r'%USERPROFILE%\.grok\config.toml', r'%USERPROFILE%\.grok', section='mcp_servers'),
    Client('antigravity', 'Antigravity', r'%USERPROFILE%\.gemini\config\mcp_config.json', r'%USERPROFILE%\.gemini\config'),
    Client('antigravity_ide', 'Antigravity', r'%USERPROFILE%\.gemini\antigravity-ide\mcp_config.json',
           r'%USERPROFILE%\.gemini\antigravity-ide'),
    Client('antigravity_old', 'Antigravity', r'%USERPROFILE%\.gemini\antigravity\mcp_config.json', r'%USERPROFILE%\.gemini\antigravity'),
    Client('windsurf', 'Windsurf', r'%USERPROFILE%\.codeium\windsurf\mcp_config.json', r'%USERPROFILE%\.codeium\windsurf'),
    Client('lmstudio', 'LM Studio', r'%USERPROFILE%\.lmstudio\mcp.json', r'%USERPROFILE%\.lmstudio'),
)
BY_KEY = {client.key: client for client in CLIENTS}


def server_command():
    if getattr(sys, 'frozen', False):
        return [str(Path(sys.executable).with_name('TaroDiskMCP.exe'))]
    python = Path(cleaners.sys_executable())  # may be pythonw, which has no console streams of its own
    return [str(python.with_name('python.exe')), str(Path(__file__).resolve().with_name('mcp_server.py'))]


def _place(pattern):
    """The path of a pattern, or None when no such folder exists."""
    path = os.path.expandvars(pattern)
    if '*' not in path:
        return Path(path)
    found = sorted(glob.glob(path))
    return Path(found[0]) if found else None


def _config(client):
    home = _place(client.home)
    return home / os.path.basename(client.config) if '*' in client.config and home else _place(client.config)


def installed():
    found = [client for client in CLIENTS if (home := _place(client.home)) and home.is_dir()]
    if any(client.key == 'claude_store' for client in found):  # the Store app does not read the other folder
        found = [client for client in found if client.key != 'claude_desktop']
    if BY_KEY['antigravity'] in found and BY_KEY['antigravity_old'] in found:
        if state(BY_KEY['antigravity_old']) == 'available':
            found.remove(BY_KEY['antigravity_old'])
    return found


# ---- settings files ----

def _read(client):
    """(text, parsed) of a settings file; ('', {}) when there is none. ValueError when it cannot be understood."""
    path = _config(client)
    try:
        text = path.read_bytes().decode('utf-8-sig')
    except FileNotFoundError:
        return '', {}
    data = tomllib.loads(text) if path.suffix == '.toml' else json.loads(text or '{}')
    if not isinstance(data, dict) or not isinstance(data.get(client.section, {}), dict):
        raise ValueError(path.name)
    return text, data


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        shutil.copy2(path, path.with_name(path.name + '.tarodisk-backup'))
    with tempfile.NamedTemporaryFile('w', dir=path.parent, prefix='tarodisk-', suffix='.tmp', encoding='utf-8',
                                     newline='', delete=False) as stream:
        stream.write(text)
    try:
        os.replace(stream.name, path)
    except OSError:
        os.unlink(stream.name)
        raise


def _entry_command(entry):
    if not isinstance(entry, dict) or not isinstance(entry.get('command'), str):
        return None
    arguments = entry.get('args')
    return [entry['command'], *(arguments if isinstance(arguments, list) else ())]


def state(client):
    """'connected', 'outdated' (it starts another copy of TaroDisk), 'available' or 'unreadable'."""
    try:
        entry = _read(client)[1].get(client.section, {}).get(NAME)
    except (OSError, ValueError):
        return 'unreadable'
    if entry is None:
        return 'available'
    now, wanted = _entry_command(entry), server_command()
    same = now and len(now) == len(wanted) and all(os.path.normcase(a) == os.path.normcase(b) for a, b in zip(now, wanted))
    return 'connected' if same else 'outdated'


def _toml_without(text):
    """The file without the [mcp_servers.tarodisk] tables, every other line untouched."""
    kept, ours = [], False
    for line in text.splitlines(keepends=True):
        header = line.strip()
        if header.startswith('['):
            name = header.strip('[]').split(']')[0].replace('"', '').replace("'", '').replace(' ', '')
            ours = name == f'mcp_servers.{NAME}' or name.startswith(f'mcp_servers.{NAME}.')
        if not ours:
            kept.append(line)
    return ''.join(kept)


def _toml(client, text, command):
    ending = '\r\n' if '\r\n' in text else '\n'
    text = _toml_without(text)
    if command:
        lines = [f'[{client.section}.{NAME}]', f'command = {json.dumps(command[0], ensure_ascii=False)}']
        if command[1:]:
            lines.append(f'args = {json.dumps(command[1:], ensure_ascii=False)}')
        text = (text.rstrip() + ending * 2 if text.strip() else '') + ending.join(lines) + ending
    return text


def _change(client, command):
    """Write our entry, or remove it when command is None."""
    path = _config(client)
    text, data = _read(client)
    if path.suffix == '.toml':
        changed = _toml(client, text, command)
        expected = {key: value for key, value in data.get(client.section, {}).items() if key != NAME}
        after = tomllib.loads(changed)
        servers = dict(after.get(client.section, {}))
        ours = _entry_command(servers.pop(NAME, None))
        others = {key: value for key, value in after.items() if key != client.section}
        if (servers != expected or ours != command
                or others != {key: value for key, value in data.items() if key != client.section}):
            raise ValueError(path.name)  # written in a form this does not know: leave the file alone
    else:
        servers = data.setdefault(client.section, {})
        if command:
            servers[NAME] = {**({'type': 'stdio'} if client.key in ('vscode', 'claude_code') else {}),
                             'command': command[0], 'args': command[1:]}
        else:
            servers.pop(NAME, None)
        changed = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
    _write(path, changed)


def _run(client, *arguments):
    program = shutil.which(client.command) if client.command else None
    if not program:
        return False
    try:
        return subprocess.run([program, 'mcp', *arguments], capture_output=True, timeout=CLI_SECONDS,
                              stdin=subprocess.DEVNULL, creationflags=cleaners.NO_WINDOW).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---- the skill ----

def _skill_source():
    return i18n.resource_path('skills', NAME, 'SKILL.md')


def _add_skill(client):
    if client.skills:
        folder = _place(client.skills) / NAME
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_skill_source(), folder / 'SKILL.md')


def _remove_skill(client, others):
    """Only an unchanged copy goes, and not while another connected program reads the same folder."""
    if not client.skills or any(other.skills == client.skills for other in others):
        return
    path = _place(client.skills) / NAME / 'SKILL.md'
    try:
        if path.read_bytes() == _skill_source().read_bytes():
            path.unlink()
            path.parent.rmdir()
    except OSError:
        pass


# ---- what the settings page calls ----

def _label(client):
    if client.key == 'antigravity_old':
        return t('assistant.antigravity_old')
    if client.key == 'antigravity_ide':
        return t('assistant.antigravity_ide')
    if client.key == 'grok':
        return t('assistant.grok')
    return client.label


def connect(key):
    client = BY_KEY[key]
    try:
        before = state(client)
        if before == 'unreadable':
            raise ValueError
        if before != 'connected':
            if before == 'outdated':
                _run(client, 'remove', '--scope', 'user', NAME)
            _run(client, 'add', '--scope', 'user', NAME, '--', *server_command())
            if state(client) != 'connected':
                _change(client, server_command())
        _add_skill(client)
    except (OSError, ValueError) as error:
        raise OSError(t('mcp.connect_failed', name=_label(client), path=_config(client))) from error


def disconnect(key):
    client = BY_KEY[key]
    try:
        if state(client) == 'unreadable':
            raise ValueError
        _run(client, 'remove', '--scope', 'user', NAME)
        if state(client) != 'available':
            _change(client, None)
        _remove_skill(client, [other for other in installed() if other != client and state(other) == 'connected'])
    except (OSError, ValueError) as error:
        raise OSError(t('mcp.connect_failed', name=_label(client), path=_config(client))) from error


def overview():
    return [{'key': client.key, 'label': _label(client), 'state': state(client)} for client in installed()]

"""Build the files that list TaroDisk's MCP server in the official MCP Registry.

    py -3.12 tools/build_mcpb.py [output folder, default release]

Writes tarodisk-mcp-<version>.mcpb and server.json. The .mcpb holds no TaroDisk code: a small launcher finds the
installed TaroDisk and starts its TaroDiskMCP.exe, so it never goes out of date. Attach the .mcpb to the GitHub
release first, then publish server.json with "mcp-publisher publish" (sign in as usetarokit).
The same source always gives the same bytes, so the hash in server.json can be checked.
"""

import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
NAME = 'io.github.usetarokit/tarodisk'
REPOSITORY = 'https://github.com/usetarokit/tarodisk'
SUMMARY = 'See what fills a Windows PC and clean it safely. Nothing is removed until the user confirms.'  # 100 at most

LAUNCHER = r'''// Starts the MCP server of the TaroDisk installed on this PC.
const { spawn, spawnSync } = require('node:child_process')
const { existsSync } = require('node:fs')
const { join } = require('node:path')

const KEY = 'Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{8E7B4F2A-6C3D-4F1E-9A5B-2D8C1E7F4A90}_is1'
const reg = join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'reg.exe')

function installed() {
  for (const hive of ['HKCU', 'HKLM']) {
    // Code page 65001 keeps folder names that are not English readable.
    const found = spawnSync(process.env.ComSpec || 'cmd.exe',
      ['/d', '/s', '/c', `"chcp 65001>nul & "${reg}" query "${hive}\\${KEY}" /v InstallLocation"`],
      { encoding: 'utf8', windowsHide: true, windowsVerbatimArguments: true })
    const folder = /InstallLocation\s+REG_SZ\s+(.+)/.exec(found.stdout || '')
    const program = folder && join(folder[1].trim(), 'TaroDiskMCP.exe')
    if (program && existsSync(program)) return program
  }
}

const program = installed()
if (!program) {
  console.error('TaroDisk 0.3.11 or later is not installed. Get it from https://tarokit.com/en/tarodisk/')
  process.exit(1)
}
const server = spawn(program, [], { stdio: 'inherit', windowsHide: true })
server.on('error', (error) => { console.error(String(error)); process.exit(1) })
server.on('exit', (code) => process.exit(code ?? 1))
'''


def app_version():
    return re.search(r"^VERSION = '([\d.]+)'", (ROOT / 'app.py').read_text(encoding='utf-8'), re.M).group(1)


def manifest(version):
    import mcp_server
    return {
        'manifest_version': '0.3', 'name': 'tarodisk', 'display_name': 'TaroDisk', 'version': version,
        'description': SUMMARY,
        'long_description': 'Needs TaroDisk 0.3.11 or later, a free and open source disk space analyzer for Windows: '
                            'https://tarokit.com/en/tarodisk/',
        'author': {'name': 'TaroKit', 'url': 'https://tarokit.com'},
        'repository': {'type': 'git', 'url': REPOSITORY}, 'homepage': 'https://tarokit.com/en/tarodisk/',
        'license': 'GPL-3.0-only',
        'server': {'type': 'node', 'entry_point': 'server/index.js',
                   'mcp_config': {'command': 'node', 'args': ['${__dirname}/server/index.js']}},
        'tools': [{'name': name, 'description': tool[1]} for name, tool in mcp_server.TOOLS.items()],
        'compatibility': {'platforms': ['win32'], 'runtimes': {'node': '>=18.0.0'}}}


def build(folder):
    folder.mkdir(parents=True, exist_ok=True)
    version = app_version()
    bundle = folder / f'tarodisk-mcp-{version}.mcpb'
    with zipfile.ZipFile(bundle, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, text in (('manifest.json', json.dumps(manifest(version), ensure_ascii=False, indent=2)),
                           ('server/index.js', LAUNCHER),
                           ('LICENSE', (ROOT / 'LICENSE').read_text(encoding='utf-8'))):
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), text.replace('\r\n', '\n'), zipfile.ZIP_DEFLATED)
    listing = {
        '$schema': 'https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json',
        'name': NAME, 'title': 'TaroDisk', 'description': SUMMARY, 'version': version,
        'websiteUrl': 'https://tarokit.com/en/tarodisk/', 'repository': {'url': REPOSITORY, 'source': 'github'},
        'packages': [{'registryType': 'mcpb', 'identifier': f'{REPOSITORY}/releases/download/v{version}/{bundle.name}',
                      'fileSha256': hashlib.sha256(bundle.read_bytes()).hexdigest(), 'transport': {'type': 'stdio'}}]}
    server = folder / 'server.json'
    server.write_text(json.dumps(listing, indent=2) + '\n', encoding='utf-8', newline='\n')
    return bundle, server


if __name__ == '__main__':
    for path in build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'release'):
        print(path, path.stat().st_size, 'bytes')

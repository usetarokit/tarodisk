import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools import build_mcpb


class DistributionTests(unittest.TestCase):
    def test_shared_launcher(self):
        root = build_mcpb.ROOT
        package = json.loads((root / 'mcp/package.json').read_text(encoding='utf-8'))
        plugin = json.loads((root / '.claude-plugin/plugin.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as tmp:
            bundle, listing = build_mcpb.build(Path(tmp))
            self.assertEqual(listing.name, 'server.json')
            base = json.loads((Path(tmp) / 'server-mcpb.json').read_text(encoding='utf-8'))
            both = json.loads(listing.read_text(encoding='utf-8'))
            npm = both['packages'].pop()
            self.assertEqual(npm['registryType'], 'npm')
            self.assertEqual(base, both)
            self.assertEqual(package['mcpName'], base['name'])
            self.assertEqual(npm['identifier'], package['name'])
            self.assertEqual(npm['version'], package['version'])
            entry = 'mcp/' + package['bin'][package['name']]
            self.assertEqual(plugin['mcpServers']['tarodisk']['args'], ['$' + '{CLAUDE_PLUGIN_ROOT}/' + entry])
            with zipfile.ZipFile(bundle) as archive:
                self.assertEqual(archive.read('server/index.js').decode(), (root / entry).read_text(encoding='utf-8'))

    @unittest.skipUnless(sys.platform == 'win32' and shutil.which('node'), 'needs Windows and Node.js')
    def test_launcher_finds_a_scoop_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'apps/tarodisk/current'
            folder.mkdir(parents=True)
            shutil.copy(Path(os.environ['SystemRoot']) / 'System32/whoami.exe', folder / 'TaroDiskMCP.exe')
            launcher = Path(tmp) / 'index.js'  # looks up a program that is not installed, so only Scoop's copy is left
            launcher.write_text(build_mcpb.LAUNCHER.replace('8E7B4F2A', '00000000'), encoding='utf-8')
            run = lambda scoop: subprocess.run(['node', str(launcher)], capture_output=True, timeout=60,
                                               env={**os.environ, 'SCOOP': str(scoop)})
            self.assertEqual(run(tmp).returncode, 0)
            missing = run(Path(tmp) / 'none')
            self.assertEqual(missing.returncode, 1)
            self.assertIn(b'not installed', missing.stderr)

    def test_server_lists_its_tools_without_windows(self):
        """MCP directories start the server in a Linux container before they show it in search."""
        script = (
            'import ctypes, runpy, subprocess, sys\n'
            'sys.modules["winreg"] = sys.modules["msvcrt"] = None\n'
            'del ctypes.WinDLL, ctypes.windll\n'
            'sys.platform = "linux"\n'
            'sys.argv = ["mcp_server.py"]\n'
            'runpy.run_path("mcp_server.py", run_name="__main__")\n')
        requests = [{'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
                    {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'overview'}}]
        with tempfile.TemporaryDirectory() as tmp:  # never the settings and scans of whoever runs the tests
            done = subprocess.run([sys.executable, '-c', script], cwd=build_mcpb.ROOT, capture_output=True, timeout=60,
                                  env={**os.environ, 'LOCALAPPDATA': tmp},
                                  input='\n'.join(map(json.dumps, requests)).encode())
        answers = {answer['id']: answer['result'] for answer in map(json.loads, done.stdout.splitlines())}
        self.assertEqual(done.returncode, 0, done.stderr.decode(errors='replace'))
        self.assertIn('overview', [tool['name'] for tool in answers[1]['tools']])
        self.assertTrue(answers[2]['isError'])
        self.assertIn('only on Windows', answers[2]['content'][0]['text'])

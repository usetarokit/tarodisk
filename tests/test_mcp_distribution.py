import json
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
            base = json.loads(listing.read_text(encoding='utf-8'))
            both = json.loads((Path(tmp) / 'server-npm.json').read_text(encoding='utf-8'))
            npm = both['packages'].pop(0)
            self.assertEqual(base, both)
            self.assertEqual(package['mcpName'], base['name'])
            self.assertEqual(npm['identifier'], package['name'])
            self.assertEqual(npm['version'], package['version'])
            entry = 'mcp/' + package['bin'][package['name']]
            self.assertEqual(plugin['mcpServers']['tarodisk']['args'], ['$' + '{CLAUDE_PLUGIN_ROOT}/' + entry])
            with zipfile.ZipFile(bundle) as archive:
                self.assertEqual(archive.read('server/index.js').decode(), (root / entry).read_text(encoding='utf-8'))

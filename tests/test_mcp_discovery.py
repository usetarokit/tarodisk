import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import build_mcpb, check_mcp_discovery as discovery


class DiscoveryTests(unittest.TestCase):
    def test_publication_distribution_and_search_are_independent(self):
        with tempfile.TemporaryDirectory() as folder:
            bundle, listing = build_mcpb.build(Path(folder))
            data = bundle.read_bytes()
            server = json.loads(listing.read_bytes())
        entry = {'server': server, '_meta': {'io.modelcontextprotocol.registry/official': {'status': 'active'}}}
        objects = [{'package': discovery.PACKAGE}]

        def fetch(url):
            if url.endswith('.mcpb'):
                return data
            if url.endswith('/server.json'):
                return json.dumps(server)
            if 'npmjs.org' in url:
                if 'search?' in url:
                    self.assertIn('text=tarodisk&', url)
                    return json.dumps({'objects': objects})
                return json.dumps(discovery.PACKAGE)
            if url.startswith(discovery.REGISTRY):
                return json.dumps(entry if '/versions/' in url else {'servers': [entry]})
            return (discovery.GITHUB + ' TaroDisk does not currently have a deployable release').encode()

        def audit():
            with patch.object(discovery, 'fetch', side_effect=fetch):
                return discovery.audit(server['version'], discovery.PACKAGE['version'], ['disk'])

        report = audit()
        self.assertTrue(report['distribution_verified'])
        self.assertTrue(report['search_verified'])
        self.assertEqual(report['directory_probes']['glama']['deployment'], 'unavailable')
        objects.clear()
        self.assertFalse(audit()['search_verified'])
        server['packages'].pop()
        report = audit()
        self.assertTrue(report['publication_verified'])
        self.assertFalse(report['distribution_verified'])
        server['packages'][0]['fileSha256'] = '0' * 64
        self.assertFalse(audit()['publication_verified'])

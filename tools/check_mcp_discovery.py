"""Read-only post-release audit. Emits JSON only. See docs/mcp-discovery.md."""

import argparse
import hashlib
import io
import json
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = json.loads((ROOT / 'mcp/package.json').read_text(encoding='utf-8'))
NAME = PACKAGE['mcpName']
NPM = PACKAGE['name']
GITHUB = 'https://github.com/usetarokit/tarodisk'
REGISTRY = 'https://registry.modelcontextprotocol.io/v0.1/servers'
LIMIT = 8 * 1024 * 1024


def fetch(url):
    request = Request(url, headers={'User-Agent': 'TaroDisk-Discovery/1.0'})
    with urlopen(request, timeout=15) as response:
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError('response_size')
    return data


def check(url, verify):
    row = {'url': url}
    try:
        row['status'] = 'verified' if verify(fetch(url)) else 'no_match'
    except HTTPError as exc:
        row.update(status='not_found' if exc.code == 404 else 'unverified', http=exc.code)
    except (URLError, OSError, ValueError, KeyError, TypeError, AttributeError, zipfile.BadZipFile) as exc:
        row.update(status='unverified', error=type(exc).__name__)
    return row


def active(entry, version):
    server = entry['server']
    return (server['name'] == NAME and server['version'] == version
            and entry['_meta']['io.modelcontextprotocol.registry/official']['status'] == 'active')


def audit(version, npm_version, keywords):
    asset = f'tarodisk-mcp-{version}.mcpb'
    base = f'{GITHUB}/releases/download/v{version}'
    bundle_url = f'{base}/{asset}'
    hashes = {}

    def bundle(data):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.getinfo('manifest.json').file_size > LIMIT:
                return False
            manifest = json.loads(archive.read('manifest.json'))
            if (manifest['version'] != version or manifest['name'] != 'tarodisk'
                    or manifest['server']['entry_point'] not in archive.namelist()):
                return False
        hashes['download'] = hashlib.sha256(data).hexdigest()
        return True

    def npm(data):
        pkg = json.loads(data)
        return (pkg['name'] == NPM and pkg['version'] == npm_version and pkg['mcpName'] == NAME
                and pkg['bin'][NPM] == 'index.js' and 'win32' in pkg['os'])

    def listing(server, origin):
        packages = server['packages']
        if server['name'] != NAME or server['version'] != version or server['repository']['url'] != GITHUB:
            return False
        for package in packages:
            if package['registryType'] == 'mcpb' and package['identifier'] == bundle_url:
                if package['transport']['type'] == 'stdio':
                    hashes[origin] = package['fileSha256'].lower()
        return origin in hashes and any(
            p['registryType'] == 'npm' and p['identifier'] == NPM and p['version'] == npm_version
            and p['transport']['type'] == 'stdio' for p in packages)

    def registry(data):
        entry = json.loads(data)
        return active(entry, version) and listing(entry['server'], 'registry')

    def search(data):
        return any(active(row, version) for row in json.loads(data)['servers'])

    def npm_search(data):
        return any(row['package']['name'] == NPM and row['package']['version'] == npm_version
                   for row in json.loads(data)['objects'])

    jobs = {
        'npm': (f'https://registry.npmjs.org/{NPM}/{npm_version}', npm),
        'npm_search': (f'https://registry.npmjs.org/-/v1/search?text={NPM}&size=100', npm_search),
        'mcpb': (bundle_url, bundle),
        'github_listing': (f'{base}/server.json', lambda data: listing(json.loads(data), 'github')),
        'registry': (f'{REGISTRY}/{quote(NAME, safe="")}/versions/{version}', registry),
    }
    for word in keywords:
        query = urlencode({'search': word, 'version': 'latest', 'limit': 100})
        jobs[f'search/{word}'] = (f'{REGISTRY}?{query}', search)
    external = {
        'mcpcentral': (f'https://mcpcentral.io/servers/{NAME}',
                       lambda data: NAME.encode() in data and GITHUB.encode() in data),
        'glama': ('https://glama.ai/mcp/servers/usetarokit/tarodisk',
                  lambda data: GITHUB.encode() in data and b'TaroDisk' in data),
    }
    with ThreadPoolExecutor(max_workers=6) as pool:
        tasks = {key: pool.submit(check, *args) for key, args in (jobs | external).items()}
        results = {key: task.result() for key, task in tasks.items()}
    digest_ok = len(hashes) == 3 and len(set(hashes.values())) == 1
    core_ok = digest_ok and all(results[key]['status'] == 'verified' for key in jobs)
    third_party = {key: results[key] for key in external}
    return {
        'utc': datetime.now(timezone.utc).isoformat(), 'name': NAME, 'version': version,
        'npm_version': npm_version, 'checks': {key: results[key] for key in jobs},
        'sha256': hashes, 'sha256_verified': digest_ok, 'publication_verified': core_ok,
        'directory_probes': third_party,
        'directory_probes_verified': all(row['status'] == 'verified' for row in third_party.values()),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--version', default=PACKAGE['version'])
    parser.add_argument('--npm-version', default=PACKAGE['version'])
    parser.add_argument('--keyword', action='append')
    parser.add_argument('--require-directories', action='store_true')
    args = parser.parse_args()
    if not all(re.fullmatch(r'\d+\.\d+\.\d+', v) for v in (args.version, args.npm_version)):
        parser.error('version')
    report = audit(args.version, args.npm_version, args.keyword or ['tarodisk', 'disk', 'cleanup', 'windows'])
    print(json.dumps(report, indent=2))
    if not report['publication_verified']:
        return 1
    return 2 if args.require_directories and not report['directory_probes_verified'] else 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Sign a release so the app's one-click update accepts it (developer tool).

Run on the release PC after downloading the CI-built Setup, then attach the result to the GitHub release:

    py -3.12 tools/sign_release.py path/to/TaroKit-DiskInspector-Setup-0.3.5.exe

It writes update-0.3.5.json next to the installer. The private key stays in ~/.tarokit, never in this
repository or on GitHub. Keep a backup: without it, installed copies cannot be updated with one click.
"""

import argparse
import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import selfupdate  # noqa: E402

KEY = Path.home() / '.tarokit' / 'tarodisk-update-key.pem'


def find_openssl():
    found = shutil.which('openssl')
    bundled = Path(r'C:\Program Files\Git\usr\bin\openssl.exe')
    if found or bundled.is_file():
        return found or str(bundled)
    raise SystemExit('openssl not found. Install Git for Windows, which includes it.')


def sign(setup: Path, key: Path = KEY, modulus: int | None = None) -> Path:
    match = re.fullmatch(r'TaroKit-DiskInspector-Setup-(\d+\.\d+\.\d+)\.exe', setup.name)
    if not match:
        raise SystemExit(f'Unexpected installer name: {setup.name}')
    if not key.is_file():
        raise SystemExit(f'No signing key at {key}')
    version, data = match[1], setup.read_bytes()
    manifest = json.dumps({'version': version, 'file': setup.name, 'size': len(data),
                           'sha256': hashlib.sha256(data).hexdigest()})
    signature = subprocess.run([find_openssl(), 'dgst', '-sha256', '-sign', str(key)],
                               input=manifest.encode('utf-8'), capture_output=True, check=True).stdout
    if not selfupdate.verify(manifest.encode('utf-8'), signature, modulus):
        raise SystemExit('The key does not match the public key in selfupdate.py; the app would refuse this update.')
    output = setup.with_name(f'update-{version}.json')
    output.write_text(json.dumps({'manifest': manifest, 'signature': base64.b64encode(signature).decode()}, indent=1),
                      encoding='utf-8', newline='\n')
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('setup', type=Path)
    print(f'Signed: {sign(parser.parse_args().setup)}')

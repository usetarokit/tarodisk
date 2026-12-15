import base64
import hashlib
import io
import json
import re
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import selfupdate
import updates

# A throwaway key built from two well-known primes, only for these tests.
P = 2 ** 521 - 1
Q = 2 ** 607 - 1
N = P * Q
D = pow(65537, -1, (P - 1) * (Q - 1))
LENGTH = (N.bit_length() + 7) // 8
VERSION = '0.3.9'
CURRENT = '0.3.4'
SETUP = b'MZ pretend installer' * 100


def raw_sign(padded):
    return pow(int.from_bytes(padded, 'big'), D, N).to_bytes(LENGTH, 'big')


def sign(message):
    tail = selfupdate._SHA256_PREFIX + hashlib.sha256(message).digest()
    return raw_sign(b'\x00\x01' + b'\xff' * (LENGTH - len(tail) - 3) + b'\x00' + tail)


def manifest(**changes):
    return {'version': VERSION, 'file': selfupdate.setup_name(VERSION), 'size': len(SETUP),
            'sha256': hashlib.sha256(SETUP).hexdigest(), **changes}


def package(content=None, signature=None):
    text = json.dumps(content or manifest())
    signature = base64.b64encode(signature or sign(text.encode())).decode()
    return json.dumps({'manifest': text, 'signature': signature}).encode()


class SelfUpdateTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(selfupdate, 'PUBLIC_MODULUS', N)
        patcher.start()
        self.addCleanup(patcher.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / 'updates'

    def refused(self, code, call, *args, **kwargs):
        with self.assertRaises(selfupdate.UpdateError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def download(self, setup=SETUP, data=None, **kwargs):
        self.requested = []

        def fake(url):
            self.requested.append(url)
            if url.endswith('.json'):
                return io.BytesIO(package() if data is None else data)
            return io.BytesIO(setup)

        with patch.object(selfupdate, '_open', fake):
            return selfupdate.download(VERSION, CURRENT, self.folder, **kwargs)

    def leftovers(self):
        return list(self.folder.iterdir()) if self.folder.exists() else []

    def test_a_signed_update_downloads_from_the_fixed_address(self):
        seen = []
        path, found = self.download(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(path.read_bytes(), SETUP)
        self.assertEqual(found['version'], VERSION)
        self.assertEqual(seen[-1], (len(SETUP), len(SETUP)))
        self.assertTrue(all(url.startswith('https://github.com/usetarokit/tarodisk/releases/download/v0.3.9/')
                            for url in self.requested))

    def test_a_changed_installer_is_refused_and_removed(self):
        self.refused('untrusted', self.download, setup=SETUP[:-1] + b'!')
        self.refused('untrusted', self.download, setup=SETUP + b'!')
        self.refused('network', self.download, setup=SETUP[:-1])
        self.assertEqual(self.leftovers(), [])

    def test_a_manifest_signed_by_someone_else_never_reaches_the_installer(self):
        text = json.dumps(manifest()).encode()
        for signature in (bytes(LENGTH), b'\x01' * LENGTH, sign(text)[:-1], sign(text + b' '), b'x'):
            self.refused('untrusted', self.download, data=package(signature=signature))
            self.assertEqual(len(self.requested), 1)
        for data in (b'', b'[]', b'{}', b'null', b'{"manifest": 1, "signature": 2}', b'\xff'):
            self.refused('untrusted', self.download, data=data)

    def test_loosely_padded_signatures_are_refused(self):
        text = json.dumps(manifest()).encode()
        tail = selfupdate._SHA256_PREFIX + hashlib.sha256(text).digest()
        short = b'\x00\x01' + b'\xff' * 8 + b'\x00' + tail
        forged = short + b'\x00' * (LENGTH - len(short))  # Bleichenbacher-style: rubbish after the hash
        self.refused('untrusted', self.download, data=package(signature=raw_sign(forged)))
        wrapped = (int.from_bytes(sign(text), 'big') + N).to_bytes(LENGTH + 1, 'big')
        self.assertFalse(selfupdate.verify(text, wrapped))

    def test_signed_but_wrong_manifests_are_refused(self):
        for changes in ({'version': '0.3.8'}, {'file': '../evil.exe'}, {'size': 0}, {'size': -1}, {'size': True},
                        {'size': selfupdate.MAX_SETUP + 1}, {'sha256': 'zz'}, {'sha256': ''}, {'sha256': None}):
            self.refused('untrusted', self.download, data=package(manifest(**changes)))

    def test_an_old_signed_release_cannot_downgrade(self):
        for current in (VERSION, '0.4.0'):
            self.refused('untrusted', selfupdate.read_manifest, package(), VERSION, current)

    def test_odd_versions_never_become_addresses(self):
        for version in ('', '0.3', '0.3.9/../x', 'latest', ' 0.3.9', 'v0.3.9', '0.3.9.1'):
            self.refused('untrusted', selfupdate.download, version, CURRENT, self.folder)

    def test_a_missing_release_file_and_cancelling(self):
        error = urllib.error.HTTPError('u', 404, 'Not Found', {}, None)
        with patch.object(selfupdate, '_open', side_effect=error):
            self.refused('network', selfupdate.download, VERSION, CURRENT, self.folder)
        with self.assertRaises(selfupdate.Cancelled):
            self.download(cancelled=lambda: True)
        self.assertEqual(self.leftovers(), [])

    def test_setup_is_checked_again_before_it_starts(self):
        path, found = self.download()
        with patch.object(selfupdate.subprocess, 'Popen') as popen:
            selfupdate.start_setup(path, found, 'user', self.folder / 'log')
            self.assertEqual(popen.call_args.args[0][0], str(path))
            self.assertIn('/CURRENTUSER', popen.call_args.args[0])
            popen.reset_mock()
            path.write_bytes(SETUP + b'!')
            self.refused('untrusted', selfupdate.start_setup, path, found, 'user', self.folder / 'log')
            path.unlink()
            self.refused('start', selfupdate.start_setup, path, found, 'user', self.folder / 'log')
            popen.assert_not_called()

    def test_a_locked_file_cannot_be_replaced(self):
        path, _ = self.download()
        with selfupdate._locked(path):
            with self.assertRaises(PermissionError):
                path.write_bytes(b'')
            with self.assertRaises(PermissionError):
                path.unlink()

    def test_source_and_portable_copies_have_no_one_click_update(self):
        self.assertIsNone(selfupdate.install_scope())
        with patch.object(selfupdate.sys, 'frozen', True, create=True), \
                patch.object(selfupdate.winreg, 'OpenKey', side_effect=OSError):
            self.assertIsNone(selfupdate.install_scope())

    def test_the_settings_match_the_installer(self):
        script = (Path(selfupdate.__file__).parent / 'installer.iss').read_text(encoding='utf-8')
        self.assertEqual(re.search(r'^AppId=\{(\{.+\})$', script, re.M)[1], selfupdate.APP_ID)
        self.assertIn('/RELAUNCH=1', selfupdate.setup_arguments('user', Path('x')))
        self.assertIn('/LOG=x', selfupdate.setup_arguments('user', Path('x')))
        self.assertFalse(any(arg.startswith('/LOG=') for arg in selfupdate.setup_arguments('machine', Path('x'))))
        self.assertIn('{param:RELAUNCH|0}', script)

    def test_allowed_url_blocks_encoded_traversal_and_ports_and_https_downgrade(self):
        import urllib.request
        bad_urls = (
            'https://github.com/usetarokit/tarodisk/%2e%2e/%2e%2e/attacker/evil',
            'https://github.com/usetarokit/tarodisk/../../attacker/evil',
            'https://github.com:8443/usetarokit/tarodisk/releases',
            'http://tarokit.com/tarodisk',
            'https://github.com/usetarokit/tarodisk%2f..%2fevil',
        )
        for bad in bad_urls:
            self.assertEqual(updates._allowed_url(bad), 'https://tarokit.com/', bad)
        self.assertEqual(updates._allowed_url('https://github.com/usetarokit/tarodisk/releases'),
                         'https://github.com/usetarokit/tarodisk/releases')
        self.assertEqual(updates.parse_version('0.3.+9'), ())

        handler = updates._HttpsOnlyRedirectHandler()
        req = urllib.request.Request('https://tarokit.com/tarodisk/release.json')
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, 'Found', {}, 'http://tarokit.com/evil')

    def test_the_result_is_reported_once(self):
        stored = {}
        with patch.object(updates.i18n, 'read_settings', lambda: dict(stored)), \
                patch.object(updates.i18n, 'update_settings', lambda **changes: stored.update(changes)):
            updates.set_installing(VERSION)
            self.assertEqual((updates.take_installing(), updates.take_installing()), (VERSION, ''))


class RealKeyTests(unittest.TestCase):
    def test_the_shipped_key_is_a_strong_rsa_key(self):
        self.assertEqual(selfupdate.PUBLIC_MODULUS.bit_length(), 3072)
        self.assertEqual(selfupdate.PUBLIC_MODULUS % 2, 1)


if __name__ == '__main__':
    unittest.main()

"""One-click update: download the new installer from GitHub, prove it is ours, and run it.

Trust comes only from the signature: each release carries update-<version>.json, whose manifest (version,
file, size, SHA-256) is signed on the release PC with a key that is never on GitHub or the website. Nothing
downloaded is run unless that signature and the installer's own hash both match, so neither a stolen GitHub
account nor a hijacked connection can deliver a program. See tools/sign_release.py.
"""

import base64
import contextlib
import ctypes as ct
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import winreg
from ctypes import wintypes as wt
from pathlib import Path

import updates

BASE_URL = 'https://github.com/usetarokit/tarodisk/releases/download'
APP_ID = '{8E7B4F2A-6C3D-4F1E-9A5B-2D8C1E7F4A90}'  # AppId in installer.iss
UNINSTALL_KEY = rf'Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1'
MAX_SETUP = 200 * 1024 ** 2
CHUNK = 256 * 1024
TIMEOUT = 30

PUBLIC_EXPONENT = 65537
PUBLIC_MODULUS = int(
    'C70DF8B7AC91AFFD7FE13AA83F639396423D490AA81D3E3B9DE13FB6D79A6A986AB61AC82878DC2C046A8962424F7F7A'
    '79A0943D07C2FAB67D5A10D28CA6F841C0D8FB04D6188D4A3CF3ED2F4CE929FBFA6AA8E4F20DA5D476443064596C7DA6'
    '648A394240CC1131CFAAA868D2F1EE0C171B0F80B78BEDBDC9E8B8610BFB2F245426539FA8DAA35A98BCECBD53AADED2'
    'B3F025E49E99DFFA4D3B2D36259E472488AA3C36307C8C6E3F14F5D9A6141BC0F22056DB851B865AF70E31CB3D2A53AB'
    '87947D9D0605A2EEEC982EDE6D1C18EF1BBAFDEC0D30B234BB2FC59BD4473E193C11D3FAE0F9653431D1DF9A139DAAC3'
    '1074B23CD67CA23BF2C6E84694B92DFD05269EBF9C92E66620A58388EA80903181B5EE92A9A749912CF56870AC4134C5'
    '518456EA65555A873FAECA2C84B313266505980B219CBD285EE76EF629FE5E76C7381A1BA9FEDA37156A301135776C62'
    '5C516CEBC58FD23F6EC686063AA08E4CDDB327480238621EDABECAA9E8CF68AD654512535F6E1B833FED5EB231DEA1DF',
    16)

_SHA256_PREFIX = bytes.fromhex('3031300d060960864801650304020105000420')  # DER DigestInfo for SHA-256


class UpdateError(Exception):
    """The update could not be used. code is 'network', 'untrusted', 'disk' or 'start'."""

    def __init__(self, code, detail=''):
        super().__init__(detail or code)
        self.code = code


class Cancelled(Exception):
    pass


def verify(message: bytes, signature: bytes, modulus: int = None) -> bool:
    """RSA PKCS#1 v1.5 with SHA-256: the decoded signature must equal the only valid padding, byte for byte."""
    modulus = PUBLIC_MODULUS if modulus is None else modulus
    length = (modulus.bit_length() + 7) // 8
    number = int.from_bytes(signature, 'big')
    if len(signature) != length or number >= modulus:
        return False
    digest = _SHA256_PREFIX + hashlib.sha256(message).digest()
    expected = b'\x00\x01' + b'\xff' * (length - len(digest) - 3) + b'\x00' + digest
    return pow(number, PUBLIC_EXPONENT, modulus).to_bytes(length, 'big') == expected


def setup_name(version: str) -> str:
    return f'TaroKit-DiskInspector-Setup-{version}.exe'


def read_manifest(data: bytes, version: str, current: str) -> dict:
    """The signed manifest inside an update-<version>.json file, or UpdateError('untrusted')."""
    try:
        outer = json.loads(data.decode('utf-8'))
        message = outer['manifest'].encode('utf-8')
        if not verify(message, base64.b64decode(outer['signature'], validate=True)):
            raise UpdateError('untrusted', 'bad signature')
        manifest = json.loads(message)
        size = manifest['size']
        valid = (
            manifest['version'] == version
            and updates.is_newer(version, current)  # a correctly signed old release must not downgrade anyone
            and manifest['file'] == setup_name(version)
            and type(size) is int and 0 < size <= MAX_SETUP
            and len(bytes.fromhex(manifest['sha256'])) == 32
        )
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise UpdateError('untrusted', f'unreadable manifest: {error}') from error
    if not valid:
        raise UpdateError('untrusted', 'manifest does not match this update')
    return manifest


def install_scope() -> str | None:
    """'user' or 'machine' when this copy was installed by our Setup; None for portable and source copies."""
    if not getattr(sys, 'frozen', False):
        return None
    here = os.path.normcase(os.path.dirname(os.path.abspath(sys.executable)))
    for scope, root in (('user', winreg.HKEY_CURRENT_USER), ('machine', winreg.HKEY_LOCAL_MACHINE)):
        with contextlib.suppress(OSError):
            with winreg.OpenKey(root, UNINSTALL_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                location = winreg.QueryValueEx(key, 'InstallLocation')[0]
            if isinstance(location, str) and location and os.path.normcase(os.path.abspath(location)) == here:
                return scope
    return None


def _open(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'TaroDisk'})
    return updates._HTTPS_OPENER.open(request, timeout=TIMEOUT)


def download(version: str, current: str, folder: Path, progress=None, cancelled=lambda: False) -> tuple[Path, dict]:
    """Fetch and check the installer. Returns its path and manifest; runs on a worker thread."""
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version):
        raise UpdateError('untrusted', 'bad version')
    try:
        with _open(f'{BASE_URL}/v{version}/update-{version}.json') as response:
            data = response.read(64 * 1024)
    except (OSError, ValueError) as error:
        raise UpdateError('network', str(error)) from error
    manifest = read_manifest(data, version, current)
    target = None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target = Path(tempfile.mkdtemp(dir=folder)) / manifest['file']
        output = target.open('xb')
    except OSError as error:
        if target is not None:
            shutil.rmtree(target.parent, ignore_errors=True)
        raise UpdateError('disk', str(error)) from error
    size, done, digest, complete = manifest['size'], 0, hashlib.sha256(), False
    try:
        with output:
            try:
                response = _open(f'{BASE_URL}/v{version}/{manifest["file"]}')
            except (OSError, ValueError) as error:
                raise UpdateError('network', str(error)) from error
            with response:
                while True:
                    if cancelled():
                        raise Cancelled
                    try:
                        chunk = response.read(CHUNK)
                    except (OSError, ValueError) as error:
                        raise UpdateError('network', str(error)) from error
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > size:
                        raise UpdateError('untrusted', 'the file is larger than signed')
                    digest.update(chunk)
                    try:
                        output.write(chunk)
                    except OSError as error:
                        raise UpdateError('disk', str(error)) from error
                    if progress is not None:
                        progress(done, size)
        if done < size:
            raise UpdateError('network', 'the download ended early')
        if digest.hexdigest() != manifest['sha256'].lower():
            raise UpdateError('untrusted', 'the file does not match its signed hash')
        complete = True
        return target, manifest
    finally:
        if not complete:
            shutil.rmtree(target.parent, ignore_errors=True)


@contextlib.contextmanager
def _locked(path):
    """Hold a file so nothing can replace or write to it, yielding a reader; running it stays possible."""
    import msvcrt
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE)
    kernel.CreateFileW.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = (wt.HANDLE,)
    kernel.CloseHandle.restype = wt.BOOL
    handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x80, None)  # GENERIC_READ, share read only
    if handle == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except OSError:
        kernel.CloseHandle(handle)
        raise
    try:
        stream = os.fdopen(fd, 'rb')
    except OSError:
        os.close(fd)
        raise
    with stream:
        yield stream


def setup_arguments(scope: str, log: Path) -> list[str]:
    args = ['/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-',
            '/CURRENTUSER' if scope == 'user' else '/ALLUSERS', '/RELAUNCH=1']
    # Never instruct an elevated /ALLUSERS installer to write logs into a user-writable folder.
    if scope == 'user' and log is not None:
        args.append(f'/LOG={log}')
    return args


def clean_environment() -> dict:
    """The environment for Setup, and so for the new version it starts, without this copy's PyInstaller state."""
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith('_PYI_')}
    for name in ('TCL_LIBRARY', 'TK_LIBRARY', '_MEIPASS2'):
        environment.pop(name, None)
    environment['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    return environment


def start_setup(path: Path, manifest: dict, scope: str, log: Path) -> None:
    """Check the installer once more and start it. The caller must close the app straight afterwards."""
    try:
        with _locked(path) as stream:  # nobody can swap the file between this check and the start
            if hashlib.file_digest(stream, 'sha256').hexdigest() != manifest['sha256'].lower():
                raise UpdateError('untrusted', 'the file changed after the download')
            previous_dll_dir = None
            kernel = None
            if getattr(sys, 'frozen', False):
                kernel = ct.WinDLL('kernel32', use_last_error=True)
                kernel.GetDllDirectoryW.argtypes = (wt.DWORD, wt.LPWSTR)
                kernel.GetDllDirectoryW.restype = wt.DWORD
                kernel.SetDllDirectoryW.argtypes = (wt.LPCWSTR,)
                kernel.SetDllDirectoryW.restype = wt.BOOL
                needed = kernel.GetDllDirectoryW(0, None)
                if needed:
                    buf = ct.create_unicode_buffer(needed)
                    if kernel.GetDllDirectoryW(needed, buf):
                        previous_dll_dir = buf.value
                kernel.SetDllDirectoryW(None)  # PyInstaller's setting would be inherited
            try:
                subprocess.Popen([str(path), *setup_arguments(scope, log)],
                                 cwd=str(path.parent), env=clean_environment(), close_fds=True)
            except OSError:
                if kernel is not None and previous_dll_dir is not None:
                    kernel.SetDllDirectoryW(previous_dll_dir)
                raise
    except OSError as error:
        raise UpdateError('start', str(error)) from error


def clean_up(folder: Path) -> None:
    """Remove installers left by earlier updates. One that is still running stays until next time."""
    shutil.rmtree(folder, ignore_errors=True)

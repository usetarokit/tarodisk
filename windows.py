"""Windows drive discovery, Explorer integration and Recycle Bin operations."""

import ctypes as ct
import os
import subprocess
import uuid
from ctypes import wintypes as wt
from functools import cache

from i18n import t


@cache
def _win32():
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    kernel.GetUserDefaultUILanguage.argtypes = ()
    kernel.GetUserDefaultUILanguage.restype = wt.WORD
    kernel.LCIDToLocaleName.argtypes = (wt.DWORD, wt.LPWSTR, ct.c_int, wt.DWORD)
    kernel.LCIDToLocaleName.restype = ct.c_int
    kernel.GetUserDefaultLocaleName.argtypes = (wt.LPWSTR, ct.c_int)
    kernel.GetUserDefaultLocaleName.restype = ct.c_int
    kernel.GetCompressedFileSizeW.argtypes = (wt.LPCWSTR, ct.POINTER(wt.DWORD))
    kernel.GetCompressedFileSizeW.restype = wt.DWORD

    user = ct.WinDLL('user32', use_last_error=True)
    user.AllowSetForegroundWindow.argtypes = (wt.DWORD,)
    user.AllowSetForegroundWindow.restype = wt.BOOL

    shell = ct.WinDLL('shell32', use_last_error=True)
    shell.SHGetKnownFolderPath.argtypes = (ct.c_void_p, wt.DWORD, wt.HANDLE, ct.POINTER(ct.c_wchar_p))
    shell.SHGetKnownFolderPath.restype = ct.c_long
    shell.ILCreateFromPathW.argtypes = (wt.LPCWSTR,)
    shell.ILCreateFromPathW.restype = ct.c_void_p
    shell.SHOpenFolderAndSelectItems.argtypes = (ct.c_void_p, wt.UINT, ct.c_void_p, wt.DWORD)
    shell.SHOpenFolderAndSelectItems.restype = ct.c_long
    shell.ILFree.argtypes = (ct.c_void_p,)
    shell.ILFree.restype = None
    shell.SHCreateItemFromParsingName.argtypes = (wt.LPCWSTR, ct.c_void_p, ct.c_void_p, ct.POINTER(ct.c_void_p))
    shell.SHCreateItemFromParsingName.restype = ct.c_long

    ole = ct.WinDLL('ole32', use_last_error=True)
    ole.CoTaskMemFree.argtypes = (ct.c_void_p,)
    ole.CoTaskMemFree.restype = None
    ole.CoInitialize.argtypes = (ct.c_void_p,)
    ole.CoInitialize.restype = ct.c_long
    ole.CoUninitialize.argtypes = ()
    ole.CoUninitialize.restype = None
    ole.CoInitializeEx.argtypes = (ct.c_void_p, wt.DWORD)
    ole.CoInitializeEx.restype = ct.c_long
    ole.CoCreateInstance.argtypes = (ct.c_void_p, ct.c_void_p, wt.DWORD, ct.c_void_p, ct.POINTER(ct.c_void_p))
    ole.CoCreateInstance.restype = ct.c_long
    return kernel, user, shell, ole


def ui_language():
    """Return the user's Windows UI display language as a BCP-47 tag (e.g. 'zh-TW', 'en-US')."""
    try:
        kernel, _, _, _ = _win32()
        lang_id = kernel.GetUserDefaultUILanguage()
        buffer = ct.create_unicode_buffer(85)
        if kernel.LCIDToLocaleName(wt.DWORD(lang_id), buffer, len(buffer), 0) > 0 and buffer.value:
            return buffer.value
    except (AttributeError, OSError):
        pass
    try:
        kernel, _, _, _ = _win32()
        buffer = ct.create_unicode_buffer(85)
        if kernel.GetUserDefaultLocaleName(buffer, len(buffer)) > 0 and buffer.value:
            return buffer.value
    except (AttributeError, OSError):
        pass
    return None


def enable_dpi_awareness():
    """Keep Tk 8.6 at one native DPI throughout the process."""
    user = ct.windll.user32
    try:
        set_awareness = user.SetProcessDpiAwarenessContext
    except AttributeError:
        user.SetProcessDPIAware()
    else:
        set_awareness.argtypes = (ct.c_void_p,)
        set_awareness.restype = wt.BOOL
        set_awareness(ct.c_void_p(-2))  # DPI_AWARENESS_CONTEXT_SYSTEM_AWARE


def system_dpi():
    try:
        return ct.windll.user32.GetDpiForSystem() or 96
    except AttributeError:
        return 96


def work_area():
    area = wt.RECT()
    if ct.windll.user32.SystemParametersInfoW(0x0030, 0, ct.byref(area), 0):  # SPI_GETWORKAREA
        return area.left, area.top, area.right, area.bottom
    return None


def drives():
    kernel = ct.windll.kernel32
    mask = kernel.GetLogicalDrives()
    return [(root, kind == 3) for index in range(26) if mask & (1 << index)
            for root in [f'{chr(65 + index)}:\\']
            for kind in [kernel.GetDriveTypeW(ct.c_wchar_p(root))] if kind in (2, 3)]


def elevates_as_self():
    """True when the administrator prompt keeps this account, because it is an administrator running with
    ordinary rights. A standard user's prompt starts the program as somebody else, with other folders."""
    kernel, advapi = ct.WinDLL('kernel32'), ct.WinDLL('advapi32')
    kernel.GetCurrentProcess.restype = wt.HANDLE
    advapi.OpenProcessToken.argtypes = (wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE))
    advapi.GetTokenInformation.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD))
    kernel.CloseHandle.argtypes = (wt.HANDLE,)
    token, kind, size = wt.HANDLE(), wt.DWORD(), wt.DWORD()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ct.byref(token)):  # TOKEN_QUERY
        return False
    try:
        return bool(advapi.GetTokenInformation(token, 18, ct.byref(kind), ct.sizeof(kind), ct.byref(size))  # elevation type
                    and kind.value == 3)  # TokenElevationTypeLimited
    finally:
        kernel.CloseHandle(token)


def volume_root(path):
    buffer = ct.create_unicode_buffer(32768)
    if ct.windll.kernel32.GetVolumePathNameW(ct.c_wchar_p(os.path.abspath(path)), buffer, len(buffer)):
        return buffer.value
    return None


def volume_label(root):
    """Return the volume label of a drive root (e.g. 'Windows'), or '' if none/unreadable."""
    try:
        name_buf = ct.create_unicode_buffer(261)
        if ct.windll.kernel32.GetVolumeInformationW(
            ct.c_wchar_p(root), name_buf, len(name_buf), None, None, None, None, 0
        ):
            return name_buf.value.strip()
    except (AttributeError, OSError):
        pass
    return ''


def _known_folder(folder_guid, fallback):
    try:
        _, _, shell, ole = _win32()
        pointer = ct.c_wchar_p()
        folder_id = guid(folder_guid)
        if shell.SHGetKnownFolderPath(ct.byref(folder_id), 0, None, ct.byref(pointer)) == 0:
            path = pointer.value
            ole.CoTaskMemFree(pointer)
            return path
    except (AttributeError, OSError):
        pass
    return os.path.join(os.path.expanduser('~'), fallback)


def downloads_folder():
    """The user's real Downloads folder, which may have been moved to another drive."""
    return _known_folder('374de290-123f-4565-9164-39c4925e467b', 'Downloads')


def documents_folder():
    """The user's real Documents folder, which may have been moved to another drive."""
    return _known_folder('fdd39ad0-238f-46af-adb4-6c85480369c7', 'Documents')


def _reg_str(hive_name, subkey, name):
    try:
        import winreg
        hive = getattr(winreg, hive_name)
        with winreg.OpenKey(hive, subkey) as key:
            value, _ = winreg.QueryValueEx(key, name)
        # Office and Slack policies often store %USERPROFILE%-style paths, even as plain REG_SZ.
        return os.path.expandvars(value) if isinstance(value, str) else None
    except (ImportError, OSError, ValueError):
        return None


def _decode_text(raw):
    """Text of a small settings file written as UTF-16, UTF-8 or the Windows ANSI code page."""
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16', errors='replace')
    if len(raw) >= 4 and raw[1:2] == b'\x00' and raw[3:4] == b'\x00':
        return raw.decode('utf-16-le', errors='replace')  # UTF-16 without a byte order mark
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('mbcs' if os.name == 'nt' else 'latin-1', errors='replace')


def _ini_path(line):
    """The folder on one line of a WeChat config file, which is either a bare path or key=path."""
    value = line.strip()
    key, sep, rest = value.partition('=')
    if sep and not any(ch in key for ch in ':\\/'):
        value = rest.strip()  # key=path; a bare path may itself contain '='
    value = value.strip().strip('"')
    if value.lower() == 'mydocument:' or not value:
        return ''
    return value if os.path.isabs(value) else ''


def _wechat_download_folders(roaming, docs):
    """Return received-file and video subfolders for WeChat 3.x and 4.0 (never chat databases)."""
    import glob
    custom_bases = []
    ini_paths = []
    if roaming:
        ini_paths.append(os.path.join(roaming, 'Tencent', 'WeChat', 'All Users', 'config', '3ebffe94.ini'))
        ini_paths.extend(glob.glob(os.path.join(roaming, 'Tencent', 'xwechat', 'config', '*.ini')))
    for ini_path in ini_paths:
        try:
            with open(ini_path, 'rb') as stream:
                raw = stream.read(64 * 1024)
        except OSError:
            continue
        for line in _decode_text(raw).replace('\x00', '').splitlines():
            value = _ini_path(line)
            if value:
                custom_bases.append(value)
    containers = []
    for base in [docs, *custom_bases]:
        if not base:
            continue
        if os.path.basename(os.path.normpath(base)).lower() in ('wechat files', 'xwechat_files'):
            containers.append(base)
        else:
            containers.append(os.path.join(base, 'WeChat Files'))
            containers.append(os.path.join(base, 'xwechat_files'))
    skip_accounts = {'all users', 'all_users', 'applet', 'wmpf', 'backup'}
    results = []
    for container in containers:
        try:
            accounts = [entry.path for entry in os.scandir(container) if entry.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for account in accounts:
            if os.path.basename(account).lower() in skip_accounts:
                continue
            for rel in (('FileStorage', 'File'), ('FileStorage', 'Video'),
                        ('msg', 'file'), ('msg', 'video'), ('msg', 'attach')):
                results.append((os.path.join(account, *rel), 'WeChat'))
    return results


def _outlook_download_folders(local):
    results = []
    for ver in ('16.0', '15.0'):
        folder = _reg_str('HKEY_CURRENT_USER', rf'Software\Microsoft\Office\{ver}\Outlook\Security',
                          'OutlookSecureTempFolder')
        if folder:
            results.append((folder, 'Outlook'))
    if local:
        results.append((os.path.join(local, 'Microsoft', 'Windows', 'INetCache', 'Content.Outlook'), 'Outlook'))
    return results


def _teams_download_folders(local, roaming):
    import json
    results = []
    if local:
        prefs = os.path.join(local, 'Packages', 'MSTeams_8wekyb3d8bbwe', 'LocalCache', 'Microsoft', 'MSTeams',
                             'EBWebView', 'Default', 'Preferences')
        try:
            with open(prefs, encoding='utf-8') as stream:
                data = json.load(stream)
            results.extend((folder, 'Teams') for folder in _chromium_download_dirs(data))
        except (OSError, ValueError):
            pass
    if roaming:
        for fname in ('desktop-config.json', 'settings.json'):
            cfg = os.path.join(roaming, 'Microsoft', 'Teams', fname)
            try:
                with open(cfg, encoding='utf-8') as stream:
                    data = json.load(stream)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            nested = data.get('appPreferenceSettings')
            nested = nested if isinstance(nested, dict) else {}
            for candidate in (data.get('downloadPath'), nested.get('downloadPath')):
                if isinstance(candidate, str) and candidate:
                    results.append((candidate, 'Teams'))
    return results


def _slack_download_folders(local, roaming):
    import glob
    import json
    results = []
    json_paths = []
    if roaming:
        json_paths.append(os.path.join(roaming, 'Slack', 'local-settings.json'))
        json_paths.append(os.path.join(roaming, 'Slack', 'storage', 'root-state.json'))
    if local:
        for base in glob.glob(os.path.join(local, 'Packages', 'com.tinyspeck.slackdesktop_*', 'LocalCache', 'Roaming', 'Slack')):
            json_paths.append(os.path.join(base, 'local-settings.json'))
            json_paths.append(os.path.join(base, 'storage', 'root-state.json'))
    for path in json_paths:
        try:
            with open(path, encoding='utf-8') as stream:
                data = json.load(stream)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for container in (data, data.get('defaults'), data.get('settings'), data.get('app')):
            if isinstance(container, dict):
                for key in ('downloadPath', 'DownloadPath'):
                    val = container.get(key)
                    if isinstance(val, str) and val:
                        results.append((val, 'Slack'))
    for hive in ('HKEY_CURRENT_USER', 'HKEY_LOCAL_MACHINE'):
        folder = _reg_str(hive, r'SOFTWARE\Policies\Slack', 'DownloadPath')
        if folder:
            results.append((folder, 'Slack'))
    return results


def _chromium_download_dirs(preferences):
    """Custom download folders in a Chromium or WebView2 Preferences file; nothing if the file is malformed."""
    if not isinstance(preferences, dict):
        return []
    folders = []
    for section in ('download', 'savefile'):
        values = preferences.get(section)
        folder = values.get('default_directory') if isinstance(values, dict) else None
        if isinstance(folder, str) and folder:
            folders.append(folder)
    return folders


def _firefox_string(text):
    """Undo the JavaScript string escaping in prefs.js, keeping non-ASCII folder names intact."""
    import json
    try:
        value = json.loads(f'"{text}"')
    except ValueError:
        return text.replace('\\\\', '\\')
    return value if isinstance(value, str) else ''


def _usable_folder(folder):
    """An absolute local or network folder from a settings file, with %VARIABLES% expanded; '' otherwise."""
    if not isinstance(folder, str):
        return ''
    folder = os.path.expandvars(folder.strip().strip('"'))
    drive, _ = os.path.splitdrive(folder)
    if not folder or not drive or not os.path.isabs(folder):
        return ''  # a relative path would silently resolve against the current folder
    return folder


def _chat_download_subfolders(dl_dir, docs):
    results = []
    if dl_dir:
        results.append((os.path.join(dl_dir, 'LINE'), 'LINE'))
        results.append((os.path.join(dl_dir, 'Telegram Desktop'), 'Telegram'))
    if docs:
        results.append((os.path.join(docs, 'LINE'), 'LINE'))
        results.append((os.path.join(docs, 'LINE Downloads'), 'LINE'))
    return results


def download_folders():
    """(folder, source) for Windows Downloads, custom browser download folders, and messaging/mail file folders."""
    import json
    import re
    dl_dir = downloads_folder()
    docs = documents_folder()
    found = [(dl_dir, t('windows.downloads_label'))]
    local = os.environ.get('LOCALAPPDATA', '')
    roaming = os.environ.get('APPDATA', '')
    chromium = (('Google', 'Chrome'), ('Microsoft', 'Edge'), ('BraveSoftware', 'Brave-Browser'), ('Vivaldi',))
    for parts in chromium:
        user_data = os.path.join(local, *parts, 'User Data')
        try:
            profiles = [entry.path for entry in os.scandir(user_data) if entry.is_dir()]
        except OSError:
            continue
        for profile in profiles:
            try:
                with open(os.path.join(profile, 'Preferences'), encoding='utf-8') as stream:
                    preferences = json.load(stream)
            except (OSError, ValueError):
                continue
            found.extend((folder, parts[-1].replace('-Browser', '')) for folder in _chromium_download_dirs(preferences))
    firefox = os.path.join(roaming, 'Mozilla', 'Firefox', 'Profiles')
    try:
        profiles = [entry.path for entry in os.scandir(firefox) if entry.is_dir()]
    except OSError:
        profiles = []
    for profile in profiles:
        try:
            with open(os.path.join(profile, 'prefs.js'), encoding='utf-8', errors='replace') as stream:
                text = stream.read()
        except OSError:
            continue
        match = re.search(r'user_pref\("browser\.download\.dir",\s*"((?:[^"\\]|\\.)*)"\)', text)
        if match:
            found.append((_firefox_string(match[1]), 'Firefox'))
    # Chat / mail subfolders come before deduplication; exact matches with Windows Downloads collapse cleanly.
    found.extend(_chat_download_subfolders(dl_dir, docs))
    found.extend(_wechat_download_folders(roaming, docs))
    found.extend(_outlook_download_folders(local))
    found.extend(_teams_download_folders(local, roaming))
    found.extend(_slack_download_folders(local, roaming))
    result, seen = [], set()
    for folder, source in found:
        folder = _usable_folder(folder)
        if not folder:
            continue
        key = os.path.normcase(os.path.abspath(folder))
        if key not in seen and os.path.isdir(folder):
            seen.add(key)
            result.append((os.path.abspath(folder), source))
    return result


def allow_foreground():
    """Grant foreground focus permission so Explorer or launched tools open in front of TaroDisk."""
    try:
        _, user, _, _ = _win32()
        user.AllowSetForegroundWindow(0xFFFFFFFF)
    except (AttributeError, OSError):
        pass


def reveal(path, directory=False):
    """Open a folder, or open the folder holding a file with that file selected."""
    allow_foreground()
    if directory:
        if not os.path.isdir(path):
            raise NotADirectoryError(path)
        os.startfile(path, 'explore')
        return
    path = os.path.abspath(path)
    if not os.path.lexists(path):
        raise FileNotFoundError(2, os.strerror(2), path)
    if len(path) <= 3 and path.endswith('\\'):
        reveal(path, directory=True)
        return
    # Ask the shell directly. Passing "/select,<path>" to explorer.exe breaks on paths with spaces:
    # the argument gets quoted as a whole, Explorer ignores it and opens its default folder instead.
    _, _, shell32, ole = _win32()
    item = shell32.ILCreateFromPathW(path)
    if item:
        coinit = None
        try:
            coinit = ole.CoInitialize(None)
            if shell32.SHOpenFolderAndSelectItems(item, 0, None, 0) == 0:
                return
        finally:
            if coinit in (0, 1):
                ole.CoUninitialize()
            shell32.ILFree(item)
    sys_root = os.environ.get('SystemRoot') or os.environ.get('WINDIR') or r'C:\Windows'
    explorer = os.path.join(sys_root, 'explorer.exe')
    subprocess.Popen(f'"{explorer}" /select,"{path.rstrip(os.sep)}"')  # explorer parses its own command line


def method(pointer, index, *types):
    table = ct.cast(pointer, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    return ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *types)(table[index])


def guid(value):
    return (ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le)


def check(code):
    if code < 0:
        raise OSError(t('windows.shell_error', code=code & 0xffffffff))


def on_disk(path):
    """Report stored bytes for compressed and sparse files, logical bytes otherwise."""
    kernel, _, _, _ = _win32()
    high = wt.DWORD()
    abs_path = os.path.abspath(path)
    if abs_path.startswith('\\\\?\\'):
        full_path = abs_path
    elif abs_path.startswith('\\\\'):
        full_path = '\\\\?\\UNC\\' + abs_path[2:]
    else:
        full_path = '\\\\?\\' + abs_path
    ct.set_last_error(0)
    low = kernel.GetCompressedFileSizeW(full_path, ct.byref(high))
    if low == 0xffffffff and ct.get_last_error():
        raise ct.WinError(ct.get_last_error())
    return (high.value << 32) | low


def recycle(path, hwnd):
    """Ask Windows Shell to recycle one file with its native confirmation UI."""
    _, _, shell, ole = _win32()
    check(ole.CoInitializeEx(None, 2))  # COINIT_APARTMENTTHREADED
    operation = ct.c_void_p()
    item = ct.c_void_p()
    try:
        clsid = guid('3ad05575-8857-4850-9277-11b85bdb8e09')
        iid = guid('947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8')
        check(ole.CoCreateInstance(ct.byref(clsid), None, 1, ct.byref(iid), ct.byref(operation)))
        iid_item = guid('43826d1e-e718-42ee-bc55-a1e261c37bfe')
        check(shell.SHCreateItemFromParsingName(ct.c_wchar_p(path), None, ct.byref(iid_item), ct.byref(item)))
        # IFileOperation: SetOwnerWindow, SetOperationFlags, DeleteItem, PerformOperations.
        check(method(operation, 9, wt.HWND)(operation, hwnd))
        flags = 0x00080000 | 0x20000000 | 0x00004000 | 0x00001000
        check(method(operation, 5, wt.DWORD)(operation, flags))
        check(method(operation, 18, ct.c_void_p, ct.c_void_p)(operation, item, None))
        check(method(operation, 21)(operation))
        aborted = wt.BOOL()
        check(method(operation, 22, ct.POINTER(wt.BOOL))(operation, ct.byref(aborted)))
        if aborted.value or os.path.lexists(path):
            raise OSError(t('windows.recycle_cancelled'))
    finally:
        for pointer in (item, operation):
            if pointer:
                method(pointer, 2)(pointer)
        ole.CoUninitialize()

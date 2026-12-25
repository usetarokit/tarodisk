"""Moving many items to the Recycle Bin at once, and how much room a drive's bin has left.

Windows does not refuse when a bin is full: it silently and permanently drops the oldest items to
make room. Callers must check room() first, so a cleanup never pushes out files the user deleted
earlier and may still want back.
"""

import ctypes as ct
import os
from ctypes import wintypes as wt

import windows

BIT_BUCKET = r'Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume'
MARGIN = 0.95  # part of the bin's limit a cleanup may fill
# IFileOperation: RECYCLEONDELETE | ADDUNDORECORD | WANTNUKEWARNING | NO_CONNECTED_ELEMENTS | NOERRORUI
# | NOCONFIRMATION | SILENT. WANTNUKEWARNING still asks before anything would be deleted for good.
FLAGS = 0x00080000 | 0x20000000 | 0x4000 | 0x2000 | 0x0400 | 0x0010 | 0x0004


class _Info(ct.Structure):
    _fields_ = [('cbSize', wt.DWORD), ('i64Size', ct.c_longlong), ('i64NumItems', ct.c_longlong)]


def used(root):
    """Bytes in one drive's bin, or None when Windows will not say."""
    shell = ct.WinDLL('shell32')
    shell.SHQueryRecycleBinW.argtypes = (wt.LPCWSTR, ct.c_void_p)
    shell.SHQueryRecycleBinW.restype = ct.c_long
    info = _Info()
    info.cbSize = ct.sizeof(_Info)
    return info.i64Size if shell.SHQueryRecycleBinW(root, ct.byref(info)) == 0 else None


def capacity(root):
    """The bin's size limit in bytes; 0 when the drive deletes at once, None when unknown."""
    import winreg  # not at the top: mcp_server also starts on Linux, where MCP directories inspect it
    kernel = ct.WinDLL('kernel32')
    name = ct.create_unicode_buffer(64)
    if not kernel.GetVolumeNameForVolumeMountPointW(ct.c_wchar_p(root), name, len(name)):
        return None
    _, brace, rest = name.value.partition('{')
    if not brace:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f'{BIT_BUCKET}\\{{{rest.rstrip(chr(92))}') as key:
            limit = winreg.QueryValueEx(key, 'MaxCapacity')[0]
            try:
                if winreg.QueryValueEx(key, 'NukeOnDelete')[0]:
                    return 0
            except FileNotFoundError:
                pass
        return int(limit) * 1024 * 1024
    except (OSError, ValueError, TypeError):
        return None


def usable(root):
    """False when the drive has no working bin: it is turned off, or its limit cannot be read."""
    return bool(root) and bool(capacity(root)) and used(root) is not None


def room(root):
    """Bytes that fit without pushing older items out. 0 when the limit or the use is unknown."""
    limit, taken = capacity(root), used(root)
    if not limit or taken is None:
        return 0
    return max(0, int(limit * MARGIN) - taken)


def send(paths, hwnd=None):
    """Ask Windows to move every path to the bin. Look at the disk afterwards for what stayed behind:
    items that are in use are left in place without failing the rest."""
    _, _, shell, ole = windows._win32()
    windows.check(ole.CoInitializeEx(None, 2))  # COINIT_APARTMENTTHREADED
    operation = ct.c_void_p()
    items = []
    try:
        windows.check(ole.CoCreateInstance(
            ct.byref(windows.guid('3ad05575-8857-4850-9277-11b85bdb8e09')), None, 1,
            ct.byref(windows.guid('947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8')), ct.byref(operation)))
        windows.check(windows.method(operation, 9, wt.HWND)(operation, hwnd))  # SetOwnerWindow
        windows.check(windows.method(operation, 5, wt.DWORD)(operation, FLAGS))  # SetOperationFlags
        kind = windows.guid('43826d1e-e718-42ee-bc55-a1e261c37bfe')
        for path in paths:
            item = ct.c_void_p()
            if shell.SHCreateItemFromParsingName(os.path.abspath(path), None, ct.byref(kind), ct.byref(item)) < 0:
                continue  # gone, or a path the shell cannot handle; it stays where it is
            items.append(item)
            windows.check(windows.method(operation, 18, ct.c_void_p, ct.c_void_p)(operation, item, None))  # DeleteItem
        if items:
            windows.check(windows.method(operation, 21)(operation))  # PerformOperations
    finally:
        for pointer in (*items, operation):
            if pointer:
                windows.method(pointer, 2)(pointer)  # Release
        ole.CoUninitialize()

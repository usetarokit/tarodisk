"""Putting a cleanup back: receipts of what went to the Recycle Bin, and moving those items out again.

A receipt names the folders a cleanup touched and when it ran, not every file, so its size does not grow
with the number of files. What can still be restored is read from the bin itself: Windows keeps a small
$I file with the original path and deletion time next to the $R item that holds the content.
"""

import ctypes as ct
import json
import os
import struct
import time
from contextlib import suppress
from ctypes import wintypes as wt
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import cleaners
import mcp_helper
import windows
from i18n import t

MAX_RECEIPTS = 50
SLACK = 3.0  # seconds a deletion time may differ from the time the cleanup noted
EPOCH = 116_444_736_000_000_000  # 1970-01-01 as a FILETIME


@dataclass(frozen=True)
class BinItem:
    original: str
    size: int
    deleted: float
    info: str     # the $I file
    content: str  # the $R file or folder


def _receipts_file():
    return mcp_helper.FOLDER / 'receipts.json'


def receipts():
    """Newest first."""
    try:
        data = json.loads(_receipts_file().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [entry for entry in data if isinstance(entry, dict) and {'id', 'start', 'end', 'roots'} <= entry.keys()] \
        if isinstance(data, list) else []


def save_receipt(identifier, start, end, roots, size, admin):
    entry = {'id': identifier, 'start': start, 'end': end, 'bytes': size, 'admin': admin,
             'roots': sorted({mcp_helper.long_path(root) for root in roots})}
    mcp_helper.write_json(_receipts_file(), [entry, *receipts()][:MAX_RECEIPTS])


@cache
def user_sid():
    kernel, advapi = ct.WinDLL('kernel32'), ct.WinDLL('advapi32')
    kernel.GetCurrentProcess.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = (wt.HANDLE,)
    kernel.LocalFree.argtypes = (ct.c_void_p,)
    advapi.OpenProcessToken.argtypes = (wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE))
    advapi.GetTokenInformation.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD))
    advapi.ConvertSidToStringSidW.argtypes = (ct.c_void_p, ct.POINTER(ct.c_void_p))
    token, size, text = wt.HANDLE(), wt.DWORD(), ct.c_void_p()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ct.byref(token)):  # TOKEN_QUERY
        return ''
    try:
        buffer = ct.create_string_buffer(256)
        if not advapi.GetTokenInformation(token, 1, buffer, len(buffer), ct.byref(size)):  # TokenUser
            return ''
        sid = ct.cast(buffer, ct.POINTER(ct.c_void_p))[0]
        if not advapi.ConvertSidToStringSidW(sid, ct.byref(text)):
            return ''
        try:
            return ct.wstring_at(text.value)
        finally:
            kernel.LocalFree(text)
    finally:
        kernel.CloseHandle(token)


def parse_info(data):
    """(original path, size, deletion time) from a $I file, or None when it is not one."""
    if len(data) < 28:
        return None
    version, size, when = struct.unpack_from('<qqq', data)
    if version == 2:
        length = struct.unpack_from('<i', data, 24)[0]
        if not 0 < length <= 32768:
            return None
        raw = data[28:28 + length * 2]
    elif version == 1:
        raw = data[24:24 + 520]
    else:
        return None
    path = raw.decode('utf-16-le', 'surrogatepass').split('\0', 1)[0]
    return (path, size, (when - EPOCH) / 1e7) if os.path.isabs(path) else None


def bin_folders():
    sid = user_sid()
    return [os.path.join(root, '$Recycle.Bin', sid) for root, _ in windows.drives()] if sid else []


def bin_items(folders=None):
    """Everything this account has in the Recycle Bin."""
    found = []
    for folder in bin_folders() if folders is None else folders:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            if not name.upper().startswith('$I'):
                continue
            info, content = os.path.join(folder, name), os.path.join(folder, '$R' + name[2:])
            with suppress(OSError):
                parsed = parse_info(Path(info).read_bytes())
                if parsed and os.path.lexists(cleaners.extended(content)):
                    found.append(BinItem(*parsed, info, content))
    return found


def from_cleanup(receipt, items):
    """The items of one cleanup that are still in the bin."""
    roots = [cleaners.normal(root) for root in receipt['roots']]
    return [item for item in items if receipt['start'] - SLACK <= item.deleted <= receipt['end'] + SLACK
            and any(cleaners.within(cleaners.normal(item.original), root) for root in roots)]


def restore(item):
    """Move one item back to where it was. Never replaces what is there now."""
    target = cleaners.extended(item.original)
    if os.path.lexists(target):
        raise FileExistsError(t('mcp.restore_exists', path=item.original))
    if windows.volume_root(item.content) != windows.volume_root(item.original):
        raise OSError(t('mcp.restore_moved', path=item.original))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    os.rename(cleaners.extended(item.content), target)  # fails rather than replacing when a file appeared meanwhile
    with suppress(OSError):  # a leftover $I file alone is not shown in the bin
        os.unlink(item.info)


def summary(limit):
    """Receipts with what the bin still holds of each."""
    items = bin_items()
    rows = []
    for receipt in receipts()[:limit]:
        left = from_cleanup(receipt, items)
        rows.append({'id': receipt['id'], 'when': time.strftime('%Y-%m-%d %H:%M', time.localtime(receipt['start'])),
                     'folders': receipt['roots'][:20], 'recycled_bytes': receipt.get('bytes', 0),
                     'still_restorable_items': len(left), 'still_restorable_bytes': sum(item.size for item in left)})
    return rows

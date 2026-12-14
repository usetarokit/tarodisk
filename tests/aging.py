"""Make a test file look old to the cleaners, which go by the later of write and creation time."""

import ctypes as ct
import os
from ctypes import wintypes as wt


def age(path, when):
    """Set the creation, access and write times of path to the POSIX time when."""
    os.utime(path, (when, when))
    if os.name != 'nt':
        return
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.restype = wt.HANDLE
    kernel.CreateFileW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE)
    kernel.SetFileTime.argtypes = (wt.HANDLE, ct.c_void_p, ct.c_void_p, ct.c_void_p)
    handle = kernel.CreateFileW(str(path), 0x100, 7, None, 3, 0x02000000, None)  # FILE_WRITE_ATTRIBUTES
    if handle == ct.c_void_p(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        ticks = ct.c_ulonglong(int(when * 10_000_000) + 116444736000000000)
        if not kernel.SetFileTime(handle, ct.byref(ticks), ct.byref(ticks), ct.byref(ticks)):
            raise ct.WinError(ct.get_last_error())
    finally:
        ct.windll.kernel32.CloseHandle(wt.HANDLE(handle))

"""One TaroDisk per data folder. A second launch brings the open window forward and exits.

The first copy owns a named mutex and waits on a named event. A later launch finds the mutex
taken, sets the event, and quits; the first copy then shows its window, even from the tray.

Both names include a hash of the data folder, so test runs with their own LOCALAPPDATA never
meet the copy the user has open. Both objects let a normal process reach an elevated copy:
an administrator copy started from a normal one must still come forward when clicked again.
"""
import ctypes as ct
import hashlib
import os
import sys
import threading
import time
from ctypes import wintypes as wt

ERROR_ALREADY_EXISTS = 183
ERROR_ACCESS_DENIED = 5
WAIT_OBJECT_0 = 0
WAIT_ABANDONED = 0x80
WAIT_TIMEOUT = 0x102
INFINITE = 0xFFFFFFFF
EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000
ASFW_ANY = 0xFFFFFFFF
# Authenticated users (only signal/wait, no WRITE_DAC/WRITE_OWNER/DELETE) and SYSTEM,
# with a medium integrity label so a normal process can signal an elevated one.
_MUTEX_SDDL = 'D:(A;;0x00100001;;;AU)(A;;GA;;;SY)S:(ML;;NW;;;ME)'
_EVENT_SDDL = 'D:(A;;0x00100002;;;AU)(A;;GA;;;SY)S:(ML;;NW;;;ME)'


class _SecurityAttributes(ct.Structure):
    _fields_ = [('nLength', wt.DWORD), ('lpSecurityDescriptor', ct.c_void_p), ('bInheritHandle', wt.BOOL)]


def _kernel32():
    k = ct.WinDLL('kernel32', use_last_error=True)
    k.CreateMutexW.restype = wt.HANDLE
    k.CreateMutexW.argtypes = (ct.c_void_p, wt.BOOL, wt.LPCWSTR)
    k.CreateEventW.restype = wt.HANDLE
    k.CreateEventW.argtypes = (ct.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR)
    k.OpenEventW.restype = wt.HANDLE
    k.OpenEventW.argtypes = (wt.DWORD, wt.BOOL, wt.LPCWSTR)
    k.SetEvent.argtypes = (wt.HANDLE,)
    k.WaitForSingleObject.restype = wt.DWORD
    k.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
    k.ReleaseMutex.argtypes = (wt.HANDLE,)
    k.CloseHandle.argtypes = (wt.HANDLE,)
    k.LocalFree.argtypes = (ct.c_void_p,)
    return k


def names(data_dir):
    normalized = os.path.normcase(os.path.abspath(str(data_dir)))
    key = hashlib.sha256(normalized.encode('utf-8')).hexdigest()[:16]
    base = f'Local\\TaroKit.DiskInspector.{key}'
    return base + '.instance', base + '.show'


def _security(sddl):
    advapi = ct.WinDLL('advapi32', use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = (wt.LPCWSTR, wt.DWORD, ct.POINTER(ct.c_void_p), ct.c_void_p)
    convert.restype = wt.BOOL
    descriptor = ct.c_void_p()
    if not convert(sddl, 1, ct.byref(descriptor), None):
        return None, None
    attributes = _SecurityAttributes(ct.sizeof(_SecurityAttributes), descriptor, False)
    return attributes, descriptor


class Instance:
    """Held by the running copy for its whole life. Call listen() once the window exists."""

    def __init__(self, kernel32, mutex, event):
        self._k = kernel32
        self._mutex = mutex
        self._event = event
        self._thread = None

    def listen(self, on_show):
        if self._event is None:
            return

        def wait():
            while True:
                if self._k.WaitForSingleObject(self._event, INFINITE) != WAIT_OBJECT_0:
                    return
                try:
                    on_show()
                except Exception:
                    import errorlog
                    errorlog.record(*sys.exc_info())
        self._thread = threading.Thread(target=wait, name='single-instance', daemon=True)
        self._thread.start()


def claim(data_dir, *, wait_seconds=0.0):
    """The Instance if this copy may run, None if another copy holds the data folder.

    wait_seconds is for a copy that replaces a closing one (the switch to administrator):
    it waits that long for the old copy to exit instead of calling it to the front.
    Returns an Instance that does nothing when the lock cannot be made at all, so a broken
    lock never stops the app from opening.
    """
    if sys.platform != 'win32':
        return Instance(None, None, None)
    k = _kernel32()
    mutex_name, event_name = names(data_dir)
    mutex_attrs, mutex_desc = _security(_MUTEX_SDDL)
    event_attrs, event_desc = _security(_EVENT_SDDL)
    mutex_ptr = ct.byref(mutex_attrs) if mutex_attrs is not None else None
    event_ptr = ct.byref(event_attrs) if event_attrs is not None else None
    try:
        deadline = time.monotonic() + wait_seconds
        while True:
            mutex = k.CreateMutexW(mutex_ptr, True, mutex_name)
            error = ct.get_last_error()
            if mutex and error != ERROR_ALREADY_EXISTS:
                break
            if mutex and wait_seconds:
                left = max(0, int((deadline - time.monotonic()) * 1000))
                if k.WaitForSingleObject(mutex, left) in (WAIT_OBJECT_0, WAIT_ABANDONED):
                    break
            if mutex:
                k.CloseHandle(mutex)
            elif error != ERROR_ACCESS_DENIED:
                return Instance(None, None, None)  # no lock possible: run anyway
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.2)  # access denied while waiting: poll until the old copy is gone
        event = k.CreateEventW(event_ptr, False, False, event_name)
        if not event:
            return Instance(k, mutex, None)
        return Instance(k, mutex, event)
    finally:
        for desc in (mutex_desc, event_desc):
            if desc:
                k.LocalFree(desc)


def show_existing(data_dir):
    """Ask the running copy to come forward. True when it was asked."""
    if sys.platform != 'win32':
        return False
    k = _kernel32()
    event = k.OpenEventW(EVENT_MODIFY_STATE, False, names(data_dir)[1])
    if not event:
        return False
    try:
        # This launch came from the user, so it may hand the right to take the foreground on.
        ct.windll.user32.AllowSetForegroundWindow(wt.DWORD(ASFW_ANY))
        return bool(k.SetEvent(event))
    finally:
        k.CloseHandle(event)

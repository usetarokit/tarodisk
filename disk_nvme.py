"""Read a physical NVMe device's SMART/Health Information log on Windows."""

import ctypes
import struct
import sys
from ctypes import wintypes

_QUERY_PROPERTY = 0x002D1400  # IOCTL_STORAGE_QUERY_PROPERTY
_DEVICE_PROTOCOL_PROPERTY = 50  # StorageDeviceProtocolSpecificProperty
_NVME = 3  # ProtocolTypeNvme
_LOG_PAGE = 2  # NVMeDataTypeLogPage
_HEALTH_INFO = 2  # NVME_LOG_PAGE_HEALTH_INFO
_RETAIN_ASYNC_EVENT = 1  # ProtocolDataRequestSubValue4
_LOG_SIZE = 512
_PROTOCOL_START = 8  # STORAGE_PROPERTY_QUERY.AdditionalParameters and descriptor's ProtocolSpecificData
_PROTOCOL_SIZE = 40
_DESCRIPTOR = struct.Struct('<12I')
_PERMISSION_ERRORS = {5, 1314}  # ERROR_ACCESS_DENIED, ERROR_PRIVILEGE_NOT_HELD
_UNSUPPORTED_ERRORS = {1, 50, 87, 120}  # ERROR_INVALID_FUNCTION, NOT_SUPPORTED, INVALID_PARAMETER, CALL_NOT_IMPLEMENTED


def _reason(error: int) -> str:
    if error in _PERMISSION_ERRORS:
        return 'permission'
    if error in _UNSUPPORTED_ERRORS:
        return 'unsupported'
    return 'unavailable'


def _kernel():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.DeviceIoControl.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    )
    kernel.DeviceIoControl.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def _decode(response: bytes) -> dict[str, int | str]:
    if len(response) < _DESCRIPTOR.size:
        return {'reason': 'unavailable'}
    version, size, protocol, kind, _, _, offset, length, *_ = _DESCRIPTOR.unpack_from(response)
    start = _PROTOCOL_START + offset
    if (version != _DESCRIPTOR.size or size != _DESCRIPTOR.size
            or protocol != _NVME or kind != _LOG_PAGE
            or offset < _PROTOCOL_SIZE or length < _LOG_SIZE or start + length > len(response)):
        return {'reason': 'unavailable'}

    log = response[start:start + _LOG_SIZE]
    # NVMe lifetime counters occupy 128 bits. Data units are thousands of 512-byte units.
    health = {
        'warning': log[0],
        'used': log[5],
        'writes': int.from_bytes(log[48:64], 'little') * 512_000,
        'hours': int.from_bytes(log[128:144], 'little'),
        'errors': int.from_bytes(log[160:176], 'little'),
    }
    kelvin = int.from_bytes(log[1:3], 'little')
    if 0 < kelvin < 0xFFFF:
        health['temperature'] = kelvin - 273
    return health


def read(number: int) -> dict[str, int | str]:
    """Return health counters for a PhysicalDrive number or a stable failure reason."""
    if sys.platform != 'win32':
        return {'reason': 'unsupported'}
    if type(number) is not int or not 0 <= number <= 0xFFFFFFFF:
        return {'reason': 'unavailable'}
    try:
        kernel = _kernel()
    except OSError:
        return {'reason': 'unavailable'}

    share_read_write = 3
    open_existing = 3
    # Request metadata access only. This handle has no permission to read or write disk sectors.
    handle = kernel.CreateFileW(rf'\\.\PhysicalDrive{number}', 0, share_read_write, None, open_existing, 0, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return {'reason': _reason(ctypes.get_last_error())}
    try:
        buffer = ctypes.create_string_buffer(_DESCRIPTOR.size + _LOG_SIZE)
        _DESCRIPTOR.pack_into(
            buffer, 0, _DEVICE_PROTOCOL_PROPERTY, 0,  # PropertyStandardQuery
            _NVME, _LOG_PAGE, _HEALTH_INFO, 0, _PROTOCOL_SIZE, _LOG_SIZE,
            0, 0, 0, _RETAIN_ASYNC_EVENT,
        )
        size = wintypes.DWORD()
        if not kernel.DeviceIoControl(handle, _QUERY_PROPERTY, buffer, len(buffer),
                                      buffer, len(buffer), ctypes.byref(size), None):
            return {'reason': _reason(ctypes.get_last_error())}
        if size.value > len(buffer):
            return {'reason': 'unavailable'}
        return _decode(buffer.raw[:size.value])
    finally:
        kernel.CloseHandle(handle)

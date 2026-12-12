"""Read SMART attributes from physical disks reported by Windows as ATA or SATA."""

import ctypes as ct
import os
import re
from contextlib import contextmanager
from ctypes import wintypes as wt
from struct import unpack_from


# https://learn.microsoft.com/windows-hardware/drivers/ddi/ntddscsi/ni-ntddscsi-ioctl_ata_pass_through
# https://learn.microsoft.com/windows/win32/api/winioctl/ns-winioctl-storage_device_descriptor
IOCTL_ATA_PASS_THROUGH = 0x04D02C
IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
ATA_BUSES = (3, 11)  # BusTypeAta, BusTypeSata
SMART_BYTES = 512
ATA_FLAGS_DATA_IN = 0x02
SMART_READ_DATA = (0xD0, 1, 0, 0x4F, 0xC2, 0, 0xB0, 0)
BAD_HANDLE = ct.c_void_p(-1).value
MAX_RAW = (1 << 48) - 1

# These are model patterns, not brand prefixes. IDs and raw write units vary by model.
# Samsung 845 DC PRO/EVO, SM863, 860/870 EVO: 177 Current is % P/E cycles remaining.
# 241 counts 512-byte writes. The two consumer EVO families use these fields in
# smartmontools' tested Samsung family and CrystalDiskInfo's Samsung decoder.
# https://download.semiconductor.samsung.com/resources/others/SSD_Application_Note_SMART_final.pdf
# https://s7d2.scene7.com/is/content/SamsungUS/b2b/resource/2016/05/31/b2b_resource_WHP-SSD-SSDSMARTATTRIBUTES-APR16J.pdf
# https://www.smartmontools.org/static/doxygen/drivedb_8h_source.html
# https://github.com/hiyohiyo/CrystalDiskInfo/blob/master/AtaSmart.cpp
SAMSUNG = re.compile(
    r'SAMSUNG SSD 845\s?DC (?:EVO|PRO) \d+GB|'
    r'(?:SAMSUNG )?MZ7KM(?:120|240|480|960|1T9)HA(?:FD|GR|HP|J[MP])-[A-Z0-9]+|'
    r'SAMSUNG SSD (?:860 EVO (?:(?:MSATA|M\.2) )?|870 EVO )(?:(?:250|500)GB|[124]TB)'
)
# Micron TN-FD-22 Rev E, pp. 21 and 24: 202 Raw is % used. 246 counts host logical sectors.
# On the MX500, smartmontools confirmed that 202 Raw matches the ATA endurance statistic.
# Its normalized byte can wrap after 100% used.
# https://device.report/m/2495f535851191273034a114ab2dcfab828b744ebe85b7353fe2baeae51fb880
# https://github.com/smartmontools/smartmontools/issues/510
MICRON = re.compile(r'(?:CRUCIAL )?CT(?:\d+(?:MX100SSD1|MX200SSD[1346]|MX300SSD[14])|'
                    r'(?:250|500|[124]000)MX500SSD[14])')
# Intel 540s: 233 Current is linear from 100 (new) to 1 (rated limit). 241 counts 32 MiB units.
# https://www.intel.com/content/dam/www/public/us/en/documents/product-specifications/ssd-540s-series-spec.pdf
# https://www.intel.co.uk/content/dam/www/public/us/en/documents/product-specifications/ssd-540s-series-m2-spec.pdf
INTEL = re.compile(r'(?:INTEL )?SSDSC[K2]KW(?:120H|180H|240H|360H|480H|010X)6')


class _AtaPassThrough(ct.Structure):
    # ULONG_PTR is pointer-width while ULONG stays 32-bit on Windows.
    _fields_ = [('length', ct.c_uint16), ('flags', ct.c_uint16),
                ('path', ct.c_ubyte), ('target', ct.c_ubyte), ('lun', ct.c_ubyte), ('reserved8', ct.c_ubyte),
                ('transfer_length', ct.c_uint32), ('timeout', ct.c_uint32), ('reserved32', ct.c_uint32),
                ('offset', ct.c_size_t), ('previous', ct.c_ubyte * 8), ('current', ct.c_ubyte * 8)]


class _Unreadable(Exception):
    pass


def _model_name(model):
    return ' '.join(model.upper().replace('_', ' ').split()).removesuffix(' ATA DEVICE')


def _raw(attributes, attribute, width=6):
    record = attributes.get(attribute)
    if record is None or record[1] == b'\xff' * 6:
        return None
    return int.from_bytes(record[1][:width], 'little')


def _attributes(sector):
    # TN-FD-22, pp. 27–28: revision, thirty 12-byte records, and an 8-bit sector checksum.
    if len(sector) != SMART_BYTES or sum(sector) % 256 or sector[:2] in (b'\0\0', b'\xff\xff'):
        raise _Unreadable('unavailable')
    out = {}
    for offset in range(2, 362, 12):
        attribute = sector[offset]
        if attribute == 0:
            continue
        if attribute in out:
            raise _Unreadable('unavailable')
        out[attribute] = (sector[offset + 3], sector[offset + 5:offset + 11])
    return out


def _temperature(attributes, include_190):
    # Conventional 194 and the alternate 190 used by many HDDs and Samsung SATA SSDs.
    # Higher raw bytes can store min/max.
    for attribute in ((194, 190) if include_190 else (194,)):
        value = _raw(attributes, attribute, 1)
        if value is not None and value not in (0, 0xFF):
            signed = value if value < 128 else value - 256
            if -40 <= signed <= 100:
                return signed
    return None


def _ssd_metrics(attributes, model, sector_bytes):
    used = writes = None
    if SAMSUNG.fullmatch(model):
        current = attributes.get(177, (None, None))[0]
        if current is not None and 1 <= current <= 100:
            used = 100 - current
        elif current == 0 and _raw(attributes, 177):
            used = 100
        writes = _raw(attributes, 241)
        sector_bytes = 512
    elif MICRON.fullmatch(model):
        raw = _raw(attributes, 202)
        if raw is not None and raw <= 255:
            used = raw
        writes = _raw(attributes, 246)
    elif INTEL.fullmatch(model):
        current = attributes.get(233, (None, None))[0]
        if current is not None and 1 <= current <= 100:
            used = round((100 - current) * 100 / 99)
        writes = _raw(attributes, 241)
        sector_bytes = 32 * 1024**2
    return used, writes * sector_bytes if writes is not None and sector_bytes else None


def _decode(sector, model, ssd, sector_bytes=None):
    attributes = _attributes(sector)
    # Conventional HDD and modern drive defaults (smartmontools drivedb DEFAULT):
    # 9 low 24 bits for hours, 5 low 16 bits for reallocations, 197/198 48-bit counts.
    # https://github.com/smartmontools/smartmontools/blob/main/drivedb/drivedb.h
    result = {'temperature': _temperature(attributes, not ssd or SAMSUNG.fullmatch(model) is not None),
              'hours': _raw(attributes, 9, 3)}
    if ssd:
        result['used'], result['writes'] = _ssd_metrics(attributes, model, sector_bytes)
    else:
        result.update(reallocated=_raw(attributes, 5, 2), pending=_raw(attributes, 197),
                      uncorrectable=_raw(attributes, 198))
    result = {key: value for key, value in result.items() if value is not None}
    if not result:
        result['reason'] = 'unavailable'
    if ssd and 'used' not in result:
        result['life_reason'] = 'vendor'
    return result


@contextmanager
def _disk_handle(number, access):
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE)
    open_file.restype = wt.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wt.HANDLE,)
    close.restype = wt.BOOL
    ioctl = kernel.DeviceIoControl
    ioctl.argtypes = (wt.HANDLE, wt.DWORD, ct.c_void_p, wt.DWORD, ct.c_void_p, wt.DWORD,
                      ct.POINTER(wt.DWORD), ct.c_void_p)
    ioctl.restype = wt.BOOL
    handle = open_file(rf'\\.\PhysicalDrive{number}', access, 3, None, 3, 0, None)
    if handle in (None, BAD_HANDLE):
        raise ct.WinError(ct.get_last_error())

    def control(code, source, destination):
        returned = wt.DWORD()
        if not ioctl(handle, code, source, ct.sizeof(source), destination, ct.sizeof(destination), ct.byref(returned), None):
            raise ct.WinError(ct.get_last_error())
        return returned.value

    try:
        yield control
    finally:
        close(handle)


def _property(control, property_id, size):
    query = (ct.c_uint32 * 3)(property_id, 0, 0)  # PropertyStandardQuery plus AdditionalParameters.
    data = ct.create_string_buffer(size)
    count = control(IOCTL_STORAGE_QUERY_PROPERTY, query, data)
    return data.raw[:count]


def _require_direct_bus(control):
    data = _property(control, 0, 4096)  # StorageDeviceProperty.
    if len(data) < 36:
        raise _Unreadable('unavailable')
    # STORAGE_DEVICE_DESCRIPTOR BusType follows four string offsets.
    if unpack_from('<I', data, 28)[0] not in ATA_BUSES:
        raise _Unreadable('unsupported')


def _logical_sector_bytes(control):
    # https://learn.microsoft.com/windows/win32/api/winioctl/ns-winioctl-storage_access_alignment_descriptor
    try:
        data = _property(control, 6, 28)  # StorageAccessAlignmentProperty.
    except OSError:
        return None
    if len(data) >= 28:
        size = unpack_from('<I', data, 16)[0]
        if size in (512, 4096):
            return size
    return None


def _smart_sector(control):
    header_size = ct.sizeof(_AtaPassThrough)
    payload_offset = 64
    data = ct.create_string_buffer(payload_offset + SMART_BYTES)
    header = _AtaPassThrough.from_buffer(data)
    header.length = header_size
    header.flags = ATA_FLAGS_DATA_IN
    header.transfer_length = SMART_BYTES
    header.timeout = 3
    header.offset = payload_offset
    header.current[:] = SMART_READ_DATA
    returned = control(IOCTL_ATA_PASS_THROUGH, data, data)
    if returned < header_size:
        raise _Unreadable('unavailable')
    status = header.current[6]
    if status & 0x01 and header.current[0] == 0x04:  # ERR + ABRT: unsupported or disabled.
        raise _Unreadable('unsupported')
    if status & 0xA9 or header.transfer_length != SMART_BYTES:
        raise _Unreadable('unavailable')  # BSY, DF, DRQ or ERR, or a truncated transfer.
    end = header.offset + SMART_BYTES
    if header.offset != payload_offset or not end <= returned <= len(data):
        raise _Unreadable('unavailable')
    return data.raw[header.offset:end]


def read(number: int, model: str, ssd: bool) -> dict:
    """Return known values for this Windows disk number, with reasons for missing data."""
    if os.name != 'nt' or type(number) is not int or not 0 <= number < 0xFFFFFFFF:
        return {'reason': 'unsupported'}
    model = _model_name(model)
    try:
        # Classify the bus before requesting the access required by ATA pass-through.
        with _disk_handle(number, 0) as control:
            _require_direct_bus(control)
        # Windows requires GENERIC_READ | GENERIC_WRITE for this IOCTL. The only ATA
        # command this module sends is SMART READ DATA with the data-in flag.
        with _disk_handle(number, 0xC0000000) as control:
            _require_direct_bus(control)
            data = _smart_sector(control)
            sector_bytes = _logical_sector_bytes(control) if ssd and MICRON.fullmatch(model) else None
        return _decode(data, model, ssd, sector_bytes)
    except _Unreadable as error:
        return {'reason': str(error)}
    except OSError as error:
        code = getattr(error, 'winerror', None)
        if isinstance(error, PermissionError) or code in (5, 1314):
            return {'reason': 'permission'}
        if code in (1, 50):
            return {'reason': 'unsupported'}
        return {'reason': 'unavailable'}

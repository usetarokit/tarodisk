"""Read-only Windows disk inventory and conservative health aggregation."""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any


_TIMEOUT_SECONDS = 8
_MAX_OUTPUT_BYTES = 1_000_000
_VALID_STATUS = {'healthy', 'warning', 'unhealthy', 'unknown'}
_STATUS_RANK = {'unknown': 0, 'healthy': 1, 'warning': 2, 'unhealthy': 3}
_VALID_KIND = {'ssd', 'hdd', 'unknown'}


# Use Get-Disk/Get-Partition's shared DiskNumber to associate physical disks
# with mounted drive letters. Win32_DiskDrive is used only as a model fallback;
# serial numbers and PNP identifiers never leave the PowerShell process.
_POWERSHELL = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$disks = @(Get-Disk -ErrorAction Stop)
$physical = @(Get-CimInstance -ClassName Win32_DiskDrive -ErrorAction SilentlyContinue)
$physicalMedia = @(Get-PhysicalDisk -ErrorAction SilentlyContinue)
$rows = [System.Collections.Generic.List[object]]::new()
foreach ($disk in $disks) {
    $number = [int]$disk.Number
    $wmi = @($physical | Where-Object { [int]$_.Index -eq $number })
    $model = [string]$disk.FriendlyName
    if ($wmi.Count -eq 1 -and [string]$wmi[0].Model) { $model = [string]$wmi[0].Model }
    $kind = 'unknown'
    # DeviceId plus an exact model match avoids guessing across same-model disks.
    $media = @($physicalMedia | Where-Object {
        ([string]$_.DeviceId -eq [string]$number) -and
        ([string]$_.FriendlyName -eq [string]$disk.FriendlyName)
    })
    if ($media.Count -eq 1) {
        switch ([string]$media[0].MediaType) {
            'SSD' { $kind = 'ssd' }
            'HDD' { $kind = 'hdd' }
        }
    }
    $bus = [string]$disk.BusType
    if ($bus -match 'NVMe') { $kind = 'ssd' }
    $roots = @(Get-Partition -DiskNumber $number -ErrorAction SilentlyContinue |
        Where-Object { $_.DriveLetter } |
        ForEach-Object { ([string]$_.DriveLetter).ToUpperInvariant() + ':\' } |
        Sort-Object -Unique)
    $health = [string]$disk.HealthStatus
    $ops = @($disk.OperationalStatus | ForEach-Object { [string]$_ })
    $status = 'unknown'
    if ($health -eq 'Healthy') { $status = 'healthy' }
    elseif ($health -eq 'Warning') { $status = 'warning' }
    elseif ($health -eq 'Unhealthy') { $status = 'unhealthy' }
    elseif ($ops -contains 'Failed' -or $ops -contains 'Lost Communication') { $status = 'unhealthy' }
    elseif ($ops -contains 'Degraded' -or $ops -contains 'Offline') { $status = 'warning' }
    $rows.Add([pscustomobject]@{
        number = $number; model = $model; bus = $bus; kind = $kind
        status = $status; roots = @($roots)
    })
}
[Console]::Out.Write((ConvertTo-Json -InputObject @($rows.ToArray()) -Depth 5 -Compress))
'''


def _powershell() -> str | None:
    if os.name != 'nt':
        return None
    try:
        from cleaners import _system_tool
        executable = _system_tool('powershell')
    except (ImportError, OSError):
        return None
    if not executable or not os.path.isfile(executable):
        return None
    system_root = os.environ.get('SystemRoot') or os.environ.get('WINDIR') or r'C:\Windows'
    trusted_root = os.path.join(system_root, 'System32', 'WindowsPowerShell', 'v1.0')
    try:
        if os.path.commonpath([os.path.normcase(executable), os.path.normcase(trusted_root)]) != os.path.normcase(trusted_root):
            return None
    except ValueError:
        return None
    return executable


def _run_inventory() -> list[dict[str, Any]] | None:
    executable = _powershell()
    if not executable:
        return None
    startupinfo = None
    creationflags = 0
    if os.name == 'nt':
        creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0
    try:
        completed = subprocess.run(
            [executable, '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', _POWERSHELL],
            capture_output=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
            creationflags=creationflags,
            startupinfo=startupinfo,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0 or len(completed.stdout) > _MAX_OUTPUT_BYTES:
        return None
    try:
        payload = completed.stdout.decode('utf-8-sig', errors='strict').strip()
        data = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return None
    return [row for row in data if isinstance(row, dict)]


def _text(value: Any, limit: int = 200) -> str:
    if value is None:
        return ''
    return str(value).strip()[:limit]


def _bus(value: Any) -> str:
    raw = _text(value, 64).strip()
    folded = raw.casefold().replace('_', ' ').replace('-', ' ')
    if 'nvme' in folded:
        return 'NVMe'
    if folded in ('sata', 'ata'):
        return 'SATA'
    if folded == 'usb':
        return 'USB'
    if folded in ('raid', 'spaces', 'storage spaces'):
        return 'RAID'
    if folded in ('fibre channel', 'fibrechannel'):
        return 'Fibre Channel'
    if folded in ('iscsi', 'sas', 'scsi'):
        return folded.upper()
    if folded in ('file backed virtual', 'virtual'):
        return 'Virtual'
    return raw or 'Unknown'


def _drive_root(value: Any) -> str | None:
    root = _text(value, 8).upper()
    if len(root) == 1 and 'A' <= root <= 'Z':
        return root + ':\\'
    if len(root) == 3 and root[0].isalpha() and root[1:] == ':\\':
        return root
    if len(root) == 2 and root[0].isalpha() and root[1] == ':':
        return root + '\\'
    return None


def _status(value: Any) -> str:
    result = _text(value, 24).casefold()
    return result if result in _VALID_STATUS else 'unknown'


def _normalize(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate OS records and drop drive letters whose disk owner is ambiguous."""
    parsed = []
    number_counts: dict[int, int] = {}
    for row in rows:
        number = row.get('number')
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            number = None
        if number is not None:
            number_counts[number] = number_counts.get(number, 0) + 1
        roots_value = row.get('roots', [])
        if isinstance(roots_value, str):
            roots_value = [roots_value]
        roots = sorted({root for item in roots_value if (root := _drive_root(item))}) if isinstance(roots_value, (list, tuple)) else []
        kind = row.get('kind')
        if not isinstance(kind, str) or kind not in _VALID_KIND:
            kind = 'unknown'
        parsed.append({
            'number': number,
            'model': _text(row.get('model')),
            'bus': _bus(row.get('bus')),
            'kind': kind,
            'status': _status(row.get('status')),
            '_roots': roots,
        })

    root_owners: dict[str, set[int]] = {}
    for row in parsed:
        number = row['number']
        if number is None or number_counts.get(number) != 1:
            continue
        for root in row['_roots']:
            root_owners.setdefault(root, set()).add(number)

    result = []
    for row in parsed:
        number = row['number']
        ambiguous_number = number is not None and number_counts.get(number) != 1
        roots = [] if number is None or ambiguous_number else [
            root for root in row['_roots'] if root_owners.get(root) == {number}
        ]
        result.append({
            'number': None if ambiguous_number else number,
            'model': row['model'],
            'bus': row['bus'],
            'kind': row['kind'],
            'roots': roots,
            'status': row['status'],
        })
    return result


def _direct_metrics(record: dict[str, Any]) -> tuple[dict[str, Any], str | None, str | None]:
    """Return (metrics, health status, reason) from direct ATA/NVMe readers."""
    bus = record['bus']
    if bus == 'USB':
        return {}, None, 'usb'
    if bus == 'RAID':
        return {}, None, 'raid'
    number = record['number']
    if number is None:
        return {}, None, 'unavailable'
    try:
        if bus == 'NVMe':
            import disk_nvme
            value = disk_nvme.read(number)
        elif bus == 'SATA' and record['kind'] in ('ssd', 'hdd'):
            import disk_ata
            value = disk_ata.read(number, record['model'], ssd=(record['kind'] == 'ssd'))
        else:
            return {}, None, 'unsupported'
    except PermissionError:
        return {}, None, 'permission'
    except (ImportError, OSError, RuntimeError, TimeoutError):
        return {}, None, 'unavailable'
    except Exception:
        return {}, None, 'unavailable'

    if not isinstance(value, dict):
        return {}, None, 'unavailable'
    metrics = value.get('metrics') if isinstance(value.get('metrics'), dict) else value
    excluded = {'status', 'health', 'reason', 'number', 'model', 'bus', 'kind', 'roots', 'metrics'}
    merged = {key: item for key, item in metrics.items() if key not in excluded}
    direct_status = _status(value.get('status', value.get('health')))
    reason = _text(value.get('reason'), 32).casefold() or None
    if reason not in (None, 'usb', 'raid', 'unsupported', 'permission', 'unavailable'):
        reason = 'unavailable'
    return merged, direct_status if direct_status != 'unknown' else None, reason


def _worst_status(*statuses: str | None) -> str:
    candidates = [_status(status) for status in statuses if status is not None]
    return max(candidates or ['unknown'], key=lambda item: _STATUS_RANK[item])


def collect() -> list[dict[str, Any]]:
    """Return mounted-disk inventory and best available read-only health data.

    Drive letters are kept only when Windows storage maps them to one disk number.
    USB, RAID, and unsupported bus types are never sent to direct SMART readers.
    """
    rows = _run_inventory()
    if rows is None:
        return []
    records = _normalize(rows)
    for record in records:
        metrics, direct_status, reason = _direct_metrics(record)
        record.update(metrics)
        record['status'] = _worst_status(record['status'], direct_status)
        if reason:
            record['reason'] = reason
    return records

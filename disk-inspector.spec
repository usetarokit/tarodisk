# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir build spec for TaroKit Disk Inspector."""

import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH)
SCANNER_EXE = ROOT / 'native' / 'tarodisk-scanner' / 'target' / 'release' / 'tarodisk-scanner.exe'
if not SCANNER_EXE.is_file():
    raise FileNotFoundError(f'Missing native scanner executable: {SCANNER_EXE}')
FRONTEND_INDEX = ROOT / 'frontend' / 'dist' / 'index.html'
if not FRONTEND_INDEX.is_file():
    raise FileNotFoundError(f'Missing built frontend bundle: {FRONTEND_INDEX}')

a = Analysis(
    [str(ROOT / 'app.py')],
    pathex=[str(ROOT)],
    binaries=[(str(SCANNER_EXE), '.')],
    datas=[
        (str(ROOT / 'LICENSE'), '.'),
        (str(Path(sys.base_prefix) / 'LICENSE.txt'), 'licenses/python'),
        (str(ROOT / 'assets'), 'assets'),
        (str(ROOT / 'locales'), 'locales'),
        (str(ROOT / 'skills'), 'skills'),
        (str(ROOT / 'frontend' / 'dist'), 'frontend/dist'),
    ],
    # pywebview loads its native backend and Python.NET bridge dynamically.
    hiddenimports=collect_submodules('webview') + [
        'scanstore', 'mcp_helper', 'mcp_restore', 'mcp_insight', 'mcp_agents', 'mcp_access', 'mcp_connect', 'web_assistant',
        'clr', 'clr_loader', 'pythonnet',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['pytest', 'unittest', 'pydoc', 'doctest'],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='TaroKitDiskInspector',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / 'assets' / 'disk-inspector.ico'),
)

# A console program, because AI programs talk to it over stdin and stdout. It shares _internal with the app.
mcp = Analysis([str(ROOT / 'mcp_server.py')], pathex=[str(ROOT)], excludes=['pytest', 'unittest', 'pydoc', 'doctest'])
mcp_exe = EXE(
    PYZ(mcp.pure),
    mcp.scripts,
    [],
    exclude_binaries=True,
    name='TaroDiskMCP',
    debug=False,
    strip=False,
    upx=False,
    console=True,
    icon=str(ROOT / 'assets' / 'disk-inspector.ico'),
)

coll = COLLECT(
    exe,
    mcp_exe,
    a.binaries,
    a.datas,
    mcp.binaries,
    mcp.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='TaroKitDiskInspector',
)

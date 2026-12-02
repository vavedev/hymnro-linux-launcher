# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['../../hymnro_launcher.py'],
    pathex=[],
    binaries=[],
    datas=[('/home/vavedev/Repositories/HymnRO-on-Linux/run_hymnro.sh', '.'), ('/home/vavedev/Repositories/HymnRO-on-Linux/installer_hymnro_debian.sh', '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='hymnro-linux-launcher',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='hymnro-linux-launcher',
)

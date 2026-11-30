# PyInstaller spec — build with:  pyinstaller build.spec
# Produces dist/zen-control-center — a single double-click-to-run binary.
# Bundles templates/, static/, and scripts/ (the privileged helper + fan
# daemon source) alongside the interpreter.
block_cipher = None

import os as _os
_extra = [(f, '.') for f in ('VERSION', 'BUILD_INFO.json') if _os.path.exists(f)]

a = Analysis(
    ['app.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        ('templates', 'templates'),
        ('static', 'static'),
        ('scripts', 'scripts'),
        ('policy', 'policy'),
        ('assets', 'assets'),
        ('decky-plugin', 'decky-plugin'),
    ] + _extra,
    hiddenimports=["backend.gpu_fdinfo"],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='zen-control-center',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    onefile=True,
)

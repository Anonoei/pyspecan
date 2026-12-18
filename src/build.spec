# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_all

# pysdrlib finds its drivers by listing its package and imports them by name: bundle all of it, its libraries too
datas, binaries, drivers = collect_all('pysdrlib')
datas += [('pyspecan/view/tkGUI/icon.png', 'pyspecan/view/tkGUI')] # the window's icon

options = [
    ("O", None, "OPTION"),
    ("hash_seed=0", None, "OPTION")
]


a = Analysis(['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=['pyspecan.view.tk_gui', 'pyspecan.controller.tk_gui', *drivers],
    hookspath=None,
    hooksconfig={},
    runtime_hooks=None,
    excludes=None,
    noarchive=False,
    optimize=2,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    options,
    name='pyspecan',
    icon='pyspecan.ico',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

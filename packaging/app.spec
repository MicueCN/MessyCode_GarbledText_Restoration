# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

root = Path(SPEC).resolve().parent.parent
source = root / 'src'
resources = root / 'packaging'

a = Analysis(
    [str(source / '乱码修复工具.py')],
    pathex=[str(source)],
    binaries=[], datas=[], hiddenimports=[], hookspath=[], hooksconfig={},
    runtime_hooks=[], excludes=[], noarchive=False, optimize=0,
)
pyz = PYZ(a.pure)
common = dict(exclude_binaries=True, debug=False, bootloader_ignore_signals=False,
              strip=False, upx=False, icon=str(resources / 'app.ico'),
              manifest=str(resources / 'app.manifest'),
              version=str(root / '.build' / 'version_info.txt'))
gui = EXE(pyz, a.scripts, [], name='乱码修复工具', console=False, **common)
cli = EXE(pyz, a.scripts, [], name='乱码修复工具-cli', console=True, **common)
bundle = COLLECT(gui, cli, a.binaries, a.datas, strip=False, upx=False, name='乱码修复工具')

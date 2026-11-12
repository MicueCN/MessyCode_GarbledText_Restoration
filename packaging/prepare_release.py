"""Prepare version resources and third-party notices from the build runtime."""

import importlib.metadata
from pathlib import Path
import re
import shutil
import sys
import tkinter as tk

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from app_config import APP_NAME, VERSION


def main():
    output = ROOT / ".build"
    output.mkdir(exist_ok=True)
    version_tuple = tuple(map(int, VERSION.split("."))) + (0,)
    text = f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers={version_tuple!r}, prodvers={version_tuple!r},
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('080404b0', [
    StringStruct('FileDescription', {APP_NAME!r}),
    StringStruct('FileVersion', {VERSION!r}),
    StringStruct('InternalName', 'MojibakeRepair'),
    StringStruct('OriginalFilename', '乱码修复工具.exe'),
    StringStruct('ProductName', {APP_NAME!r}),
    StringStruct('ProductVersion', {VERSION!r})
  ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])]
)
'''
    (output / "version_info.txt").write_text(text, encoding="utf-8")
    manifest = ROOT / "packaging" / "app.manifest"
    source = manifest.read_text(encoding="utf-8")
    source = re.sub(r'version="\d+\.\d+\.\d+\.\d+"', f'version="{VERSION}.0"', source)
    manifest.write_text(source, encoding="utf-8")

    notices = output / "licenses"
    notices.mkdir(exist_ok=True)
    shutil.copy2(Path(sys.base_prefix) / "LICENSE.txt", notices / "Python-LICENSE.txt")
    distribution = importlib.metadata.distribution("pyinstaller")
    copying = next(distribution.locate_file(path) for path in distribution.files if str(path).endswith("licenses/COPYING.txt"))
    shutil.copy2(copying, notices / "PyInstaller-COPYING.txt")
    window = tk.Tk()
    window.withdraw()
    try:
        for name, path in (("Tcl", window.tk.call("info", "library")), ("Tk", window.tk.call("set", "tk_library"))):
            license_path = Path(str(path)) / "license.terms"
            if not license_path.is_file():
                license_path = ROOT / "packaging" / "licenses" / f"{name}-license.terms"
            shutil.copy2(license_path, notices / f"{name}-license.terms")
    finally:
        window.destroy()
    shutil.copy2(ROOT / "packaging" / "licenses" / "Inno-Setup-LICENSE.txt", notices / "Inno-Setup-LICENSE.txt")
    print(f"Prepared {APP_NAME} {VERSION} resources")


if __name__ == "__main__":
    main()

"""Create portable/source archives with an explicit public file list."""

import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from app_config import APP_NAME, VERSION


def archive_tree(archive, directory, prefix):
    for path in sorted(directory.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            archive.write(path, (Path(prefix) / path.relative_to(directory)).as_posix())


def main():
    output = ROOT / "release" / VERSION
    output.mkdir(parents=True, exist_ok=True)
    portable = output / f"MojibakeRepair-Portable-{VERSION}-x64.zip"
    with zipfile.ZipFile(portable, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive_tree(archive, ROOT / ".build" / "dist" / APP_NAME, APP_NAME)
    source = output / f"MojibakeRepair-Source-{VERSION}.zip"
    with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        prefix = f"MojibakeRepair-{VERSION}"
        for name in ("src", "tests", "packaging", "docs"):
            archive_tree(archive, ROOT / name, f"{prefix}/{name}")
        for name in ("README.md", "build.ps1", "requirements-dev.txt", ".gitignore"):
            archive.write(ROOT / name, f"{prefix}/{name}")
    shutil.copy2(ROOT / "docs" / "发布说明.md", output / "发布说明.md")
    artifacts = []
    for path in sorted(output.iterdir()):
        if path.suffix not in {".exe", ".zip"}:
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        artifacts.append({"file": path.name, "bytes": path.stat().st_size, "sha256": digest})
    (output / "SHA256SUMS.txt").write_text("".join(f"{item['sha256']}  {item['file']}\n" for item in artifacts), encoding="utf-8")
    manifest = {"name": APP_NAME, "version": VERSION, "platform": "Windows 10 2004 / Windows 11",
                "architecture": "x64", "artifacts": artifacts}
    (output / "release-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Release artifacts: {output}")


if __name__ == "__main__":
    main()

"""Release identity and writable per-user application data."""

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "乱码修复工具"
VERSION = "1.7.3"
APP_ID = "MojibakeRepair"


def bundle_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def data_dir():
    override = os.environ.get("MOJIBAKE_REPAIR_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    base = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else Path.home() / "AppData" / "Local"
    return base / APP_ID


def migrate_legacy_logs():
    """Copy an old portable journal only if no newer journal is present."""
    source = bundle_dir() / "temp" / "logs"
    destination = data_dir() / "logs"
    if not (source / "last_operation.json").is_file() or (destination / "last_operation.json").exists():
        return
    destination.mkdir(parents=True, exist_ok=True)
    for path in source.iterdir():
        if path.is_file() and not (destination / path.name).exists():
            # Exclusive creation preserves another instance's newer journal.
            try:
                with (destination / path.name).open("xb") as output, path.open("rb") as original:
                    shutil.copyfileobj(original, output)
            except FileExistsError:
                continue

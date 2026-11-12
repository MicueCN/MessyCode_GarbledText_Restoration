#!/usr/bin/env python3
"""Chinese filename/content mojibake repair utility.

The program uses only the standard library and can be packaged as one
Windows executable with PyInstaller.  Running without arguments opens the
Tkinter preview UI; command-line arguments provide a repeatable batch mode.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import traceback
from datetime import datetime
from pathlib import Path
from typing import Iterable


if not getattr(sys, "frozen", False):
    sys.pycache_prefix = str(Path(__file__).resolve().parent.parent / ".build" / "pycache")

# Detection is shared by the GUI and command line.
from repair_engine import RepairItem, Scanner
from recycle_support import recycle_file, restore_recycled
from app_config import APP_NAME, VERSION, data_dir, migrate_legacy_logs


def app_dir() -> Path:
    return data_dir()


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def stage_utf8(path: Path, text: str) -> Path:
    """Flush the exact preview beside its source before moving the original."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".repair-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        return temporary
    except Exception:
        if temporary and temporary.exists():
            temporary.unlink()
        raise


def save_json(path: Path, value: dict) -> None:
    """Keep an intact undo journal if writing its next state is interrupted."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".operation-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


class OperationLog:
    def __init__(self) -> None:
        self.directory = app_dir() / "logs"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.stamp = now_stamp()
        self.path = self.directory / f"{self.stamp}.log"
        self.state_path = self.directory / "last_operation.json"
        self.operations: list[dict] = []

    def write(self, kind: str, old: str, new: str, pair: str, result: str) -> None:
        line = f"{datetime.now().isoformat(timespec='seconds')} | {kind} | {old} | {new} | {pair} | {result}\n"
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line)

    def record(self, operation: dict) -> None:
        self.operations.append(operation)
        self.save_state()

    def save_state(self) -> None:
        save_json(self.state_path, {"created": self.stamp, "operations": self.operations})


def apply_items(items: Iterable[RepairItem], overwrite: bool = False) -> tuple[int, int, list[str]]:
    success = 0
    failed = 0
    errors: list[str] = []
    selected = [item for item in items if item.selected]
    if not selected:
        return 0, 0, []
    logger = OperationLog()
    # Names first; content always replaces the actual selected source path.
    selected.sort(key=lambda item: 0 if item.kind == "name" else 1)
    renamed: dict[str, str] = {}
    for item in selected:
        old = Path(item.path)
        destination = Path(item.new_path)
        if item.kind == "name":
            try:
                if not old.exists():
                    raise FileNotFoundError(str(old))
                if destination.exists() and destination != old:
                    raise FileExistsError(str(destination))
                original_hash = file_hash(old)
                old.rename(destination)
                renamed[str(old)] = str(destination)
                logger.write("改名", str(old), str(destination), item.pair, "成功")
                logger.record({"kind": "rename", "old": str(old), "new": str(destination), "hash": original_hash})
                success += 1
            except Exception as exc:  # pragma: no cover - filesystem dependent
                failed += 1
                errors.append(f"改名失败 {old}: {exc}")
                logger.write("改名", str(old), str(destination), item.pair, f"失败：{exc}")

    for item in selected:
        if item.kind != "content":
            continue
        old = Path(item.path)
        source = Path(renamed.get(str(old), str(old)))
        temporary = None
        operation = None
        original_recycle = None
        published = False
        try:
            if not source.is_file():
                raise FileNotFoundError(str(source))
            original_hash = file_hash(source)
            if not item.source_hash or original_hash != item.source_hash:
                raise ValueError("源文件在预览后发生变化，请重新检测")
            if item.repaired_text is None:
                raise ValueError("缺少内容修复预览，请重新检测")
            temporary = stage_utf8(source, item.repaired_text)
            repaired_hash = file_hash(temporary)
            # Staging may take time: never recycle bytes changed since preview.
            if file_hash(source) != original_hash:
                raise ValueError("源文件在写入前发生变化，请重新检测")
            original_recycle = recycle_file(source)
            if original_recycle.get("sha256") != original_hash:
                raise ValueError("源文件在回收前发生变化，取消覆盖并恢复原件")
            operation = {
                "kind": "content", "strategy": "recycle_overwrite",
                "source": str(source), "new": str(source),
                "recycle": original_recycle, "original_hash": original_hash,
                "hash": repaired_hash, "status": "pending",
            }
            # Persist the recycle receipt before publishing replacement bytes.
            logger.record(operation)
            if source.exists():
                raise FileExistsError(f"原路径出现新文件，保留该文件：{source}")
            # Windows rename refuses to overwrite a racing third-party file.
            os.rename(temporary, source)
            published = True
            operation["status"] = "applied"
            logger.save_state()
            logger.write("内容覆盖", str(source), str(source), item.pair, "成功；原件已移入回收站")
            success += 1
        except Exception as exc:  # pragma: no cover - filesystem dependent
            failed += 1
            recovery = ""
            if original_recycle is not None:
                try:
                    if published and source.exists():
                        if file_hash(source) != operation["hash"]:
                            raise ValueError("写回文件已被外部修改，保留当前文件；旧原件仍在回收站")
                        operation["failed_result_recycle"] = recycle_file(source)
                    if source.exists():
                        raise FileExistsError("原路径已存在新文件，旧原件仍在回收站")
                    restore_recycled(original_recycle, source)
                    recovery = "；旧原件已从回收站恢复"
                    if operation is not None:
                        operation["undone"] = True
                        operation["status"] = "recovered_after_failure"
                        logger.save_state()
                except Exception as recovery_error:
                    recovery = f"；旧原件保留在回收站，自动恢复失败：{recovery_error}"
            message = f"内容覆盖失败 {source}: {exc}{recovery}"
            errors.append(message)
            logger.write("内容覆盖", str(source), str(source), item.pair, f"失败：{exc}{recovery}")
        finally:
            if temporary and temporary.exists():
                temporary.unlink()
    return success, failed, errors


def rollback() -> tuple[int, int, list[str]]:
    state_path = app_dir() / "logs" / "last_operation.json"
    if not state_path.exists():
        return 0, 1, ["没有可撤销的操作"]
    state = json.loads(state_path.read_text(encoding="utf-8"))
    success = failed = 0
    errors: list[str] = []
    log = OperationLog()
    blocked_content_paths: set[str] = set()
    for operation in reversed(state.get("operations", [])):
        if operation.get("undone"):
            continue
        try:
            target = Path(operation["new"])
            target_key = os.path.normcase(str(target.resolve()))
            if operation["kind"] == "rename" and target_key in blocked_content_paths:
                raise ValueError(f"关联内容尚未成功撤销，保留当前文件名以便重试：{target}")
            if operation.get("strategy") == "recycle_overwrite":
                # An interrupted undo may already have moved/restored files.
                if operation.get("undo_recycle") and target.exists() and file_hash(target) == operation.get("original_hash"):
                    operation["undone"] = True
                    save_json(state_path, state)
                    success += 1
                    continue
                if target.exists():
                    if file_hash(target) != operation.get("hash"):
                        raise ValueError(f"修复后文件已被修改，保留当前文件：{target}")
                    current_recycle = recycle_file(target)
                    operation["undo_recycle"] = current_recycle
                    try:
                        save_json(state_path, state)
                    except Exception:
                        restore_recycled(current_recycle, target)
                        operation.pop("undo_recycle", None)
                        raise
                elif not operation.get("undo_recycle") and operation.get("status") != "pending":
                    raise FileNotFoundError(f"修复结果已不存在：{target}")
                try:
                    restore_recycled(operation["recycle"], target)
                except Exception as exc:
                    if not target.exists() and operation.get("undo_recycle"):
                        try:
                            restore_recycled(operation["undo_recycle"], target)
                            operation.pop("undo_recycle", None)
                            save_json(state_path, state)
                        except Exception as recovery_error:
                            raise OSError(f"原件恢复失败：{exc}；当前修复文件也未能恢复：{recovery_error}；两版本保留在回收站") from exc
                    raise
            else:
                # Compatibility for journals created by versions 1.0–1.2.
                if not target.exists():
                    raise FileNotFoundError(f"修复结果已不存在：{target}")
                if operation.get("hash") and file_hash(target) != operation["hash"]:
                    raise ValueError(f"修复后文件已被修改，保留当前文件：{target}")
            if operation["kind"] == "rename":
                new, old = Path(operation["new"]), Path(operation["old"])
                if old.exists():
                    raise FileExistsError(f"原文件名已被占用：{old}")
                new.rename(old)
            elif operation["kind"] == "content" and operation.get("strategy") != "recycle_overwrite":
                backup = Path(operation.get("backup", "")) if operation.get("backup") else None
                if backup:
                    if not backup.exists():
                        raise FileNotFoundError(f"备份已不存在：{backup}")
                    current_recycle = recycle_file(target)
                    try:
                        shutil.copy2(backup, target)
                    except Exception:
                        if not target.exists():
                            restore_recycled(current_recycle, target)
                        raise
                    operation["undo_recycle"] = current_recycle
                else:
                    operation["undo_recycle"] = recycle_file(target)
            operation["undone"] = True
            save_json(state_path, state)
            success += 1
        except Exception as exc:  # pragma: no cover
            if operation.get("kind") == "content":
                blocked_content_paths.add(os.path.normcase(str(Path(operation["new"]).resolve())))
            failed += 1
            errors.append(str(exc))
    log.write("回滚", str(state_path), "", "", f"成功 {success}，失败 {failed}")
    return success, failed, errors


def print_preview(scanner: Scanner) -> None:
    print(f"扫描目标：{scanner.target}")
    print(f"可修复：{len(scanner.fixable)} 项；部分可恢复：{len(scanner.partial)} 项；无法识别：{len(scanner.unrecognized)} 项")
    for index, item in enumerate(scanner.fixable, 1):
        print(f"  [{index:02d}] {item.kind:7s} {item.path} -> {item.new_path} [{item.pair}]")
    for path, reason in scanner.unrecognized:
        print(f"  [?] {path}    原因：{reason}")
    for item in scanner.partial:
        print(f"  [部分] {item.path} -> {item.suggested_name}    {item.reason}")


def run_cli(args: argparse.Namespace) -> int:
    if args.rollback:
        ok, bad, errors = rollback()
        print(f"回滚完成：成功 {ok}，失败 {bad}")
        for error in errors:
            print(error)
        return 0 if bad == 0 else 1
    root = Path(args.path).expanduser().resolve()
    if not (root.is_file() or root.is_dir()):
        print(f"文件或目录不存在：{root}", file=sys.stderr)
        return 2
    scanner = Scanner(root, recursive=args.recursive, full=args.mode == "full", allow_existing_content=args.overwrite).scan()
    print_preview(scanner)
    report = {
        "version": VERSION, "target": str(scanner.target), "root": str(scanner.root),
        "single_file": scanner.single_file, "recursive": args.recursive,
        "mode": args.mode, "files_scanned": len(scanner.files),
        "fixable": [{key: getattr(item, key) for key in ("kind", "path", "new_path", "pair", "reason")} for item in scanner.fixable],
        "partial": [{key: getattr(item, key) for key in ("path", "prefix", "suggested_name", "reason")} for item in scanner.partial],
        "unrecognized": [{"path": path, "reason": reason} for path, reason in scanner.unrecognized],
        "applied": False,
    }
    if not args.apply:
        print("预览模式：未修改文件。需要执行修复时追加 --apply。")
        if args.report:
            Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    ok, bad, errors = apply_items(scanner.fixable, overwrite=args.overwrite)
    print(f"修复完成：成功 {ok}，失败 {bad}")
    for error in errors:
        print(error)
    if args.report:
        report.update(applied=True, success=ok, failed=bad, errors=errors)
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if bad == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="文件名与文本内容乱码修复工具")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    parser.add_argument("--path", help="待扫描的文件或文件夹")
    parser.add_argument("--mode", choices=("names", "full"), default="full", help="names 仅文件名；full 文件名+文本内容")
    parser.add_argument("--recursive", action="store_true", help="包含子文件夹")
    parser.add_argument("--apply", action="store_true", help="应用修复；默认仅预览")
    parser.add_argument("--overwrite", action="store_true", help=argparse.SUPPRESS)  # legacy alias; content is always replaced after recycling
    parser.add_argument("--rollback", action="store_true", help="撤销最近一次批量操作")
    parser.add_argument("--report", help="将检测/执行结果写入指定 JSON 文件")
    parser.add_argument("--self-check-drop", metavar="PATH", help=argparse.SUPPRESS)
    return parser


def gui() -> None:
    from repair_app import show
    show(apply_items, rollback, app_dir())


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    migrate_legacy_logs()
    if args.self_check_drop:
        from drop_diagnostics import run_self_check
        return run_self_check(Path(args.self_check_drop))
    if args.rollback or args.path:
        return run_cli(args)
    try:
        if getattr(sys, "frozen", False) and os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.FreeConsole()
        gui()
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

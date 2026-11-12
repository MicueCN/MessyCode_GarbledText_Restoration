"""Verify packaged/installed Windows binaries using isolated local fixtures."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import traceback
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "乱码修复工具"
VERSION = "1.6.1"
FIXED_VERSION = (1, 6, 1, 0)


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(directory):
    return {str(path.relative_to(directory)): digest(path)
            for path in sorted(directory.rglob("*")) if path.is_file()}


def pe_header(path):
    data = path.read_bytes()
    require(data[:2] == b"MZ" and len(data) >= 64, f"Missing DOS header: {path}")
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    require(data[pe_offset:pe_offset + 4] == b"PE\0\0", f"Missing PE header: {path}")
    machine = struct.unpack_from("<H", data, pe_offset + 4)[0]
    optional_offset = pe_offset + 24
    magic = struct.unpack_from("<H", data, optional_offset)[0]
    subsystem = struct.unpack_from("<H", data, optional_offset + 68)[0]
    require(machine == 0x8664 and magic == 0x20B, f"Expected AMD64 PE32+: {path}")
    return {"machine": "AMD64", "machine_code": machine, "subsystem": subsystem}


def version_resources(path):
    version = ctypes.WinDLL("version", use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    version.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    version.GetFileVersionInfoW.restype = wintypes.BOOL
    version.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                      ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
    version.VerQueryValueW.restype = wintypes.BOOL
    size = version.GetFileVersionInfoSizeW(str(path), None)
    require(size > 0, f"Missing version resource: {path}")
    data = ctypes.create_string_buffer(size)
    require(version.GetFileVersionInfoW(str(path), 0, size, data), f"Cannot load version resource: {path}")

    def query(key):
        pointer, length = ctypes.c_void_p(), wintypes.UINT()
        require(version.VerQueryValueW(data, key, ctypes.byref(pointer), ctypes.byref(length)),
                f"Missing version property {key}: {path}")
        return pointer, length.value

    pointer, length = query("\\")
    require(length >= 52, f"Truncated fixed version resource: {path}")
    fixed = struct.unpack("<13I", ctypes.string_at(pointer, 52))
    require(fixed[0] == 0xFEEF04BD, f"Invalid fixed version signature: {path}")
    file_version = (fixed[2] >> 16, fixed[2] & 0xFFFF, fixed[3] >> 16, fixed[3] & 0xFFFF)
    product_version = (fixed[4] >> 16, fixed[4] & 0xFFFF, fixed[5] >> 16, fixed[5] & 0xFFFF)
    require(file_version == FIXED_VERSION and product_version == FIXED_VERSION,
            f"Unexpected fixed file/product version: {file_version}/{product_version}")
    pointer, length = query("\\VarFileInfo\\Translation")
    require(length >= 4, f"Missing translated version strings: {path}")
    language, codepage = struct.unpack("<HH", ctypes.string_at(pointer, 4))
    strings = {}
    for name in ("ProductName", "FileDescription", "FileVersion", "ProductVersion"):
        pointer, length = query(f"\\StringFileInfo\\{language:04x}{codepage:04x}\\{name}")
        strings[name] = ctypes.wstring_at(pointer, max(0, length - 1))
    require(strings["ProductName"] == APP_NAME, f"Product name must exclude version: {strings}")
    require(strings["FileVersion"] == VERSION and strings["ProductVersion"] == VERSION,
            f"Unexpected version strings: {strings}")
    return {"fixed_file_version": list(file_version), "fixed_product_version": list(product_version),
            "strings": strings}


def embedded_manifest(path):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    kernel.LoadLibraryExW.restype = ctypes.c_void_p
    kernel.FindResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    kernel.FindResourceW.restype = ctypes.c_void_p
    kernel.SizeofResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel.SizeofResource.restype = wintypes.DWORD
    kernel.LoadResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel.LoadResource.restype = ctypes.c_void_p
    kernel.LockResource.argtypes = [ctypes.c_void_p]
    kernel.LockResource.restype = ctypes.c_void_p
    kernel.FreeLibrary.argtypes = [ctypes.c_void_p]
    kernel.FreeLibrary.restype = wintypes.BOOL
    module = kernel.LoadLibraryExW(str(path), None, 0x00000002)  # Data-only mapping; no code execution.
    require(module, f"Cannot map executable resources: {path}")
    try:
        resource = kernel.FindResourceW(module, ctypes.c_void_p(1), ctypes.c_void_p(24))
        require(resource, f"Missing application manifest: {path}")
        size = kernel.SizeofResource(module, resource)
        loaded = kernel.LoadResource(module, resource)
        pointer = kernel.LockResource(loaded)
        require(pointer and size, f"Cannot read application manifest: {path}")
        document = ET.fromstring(ctypes.string_at(pointer, size).decode("utf-8-sig"))
        dpi = document.find(".//{http://schemas.microsoft.com/SMI/2016/WindowsSettings}dpiAwareness")
        require(dpi is not None and "PerMonitorV2" in (dpi.text or ""),
                f"PerMonitorV2 is missing: {path}")
        identity = document.find("{urn:schemas-microsoft-com:asm.v1}assemblyIdentity")
        require(identity is not None and identity.get("version") == VERSION + ".0",
                f"Manifest release identity is incorrect: {path}")
        return {"dpi_awareness": dpi.text.strip(), "assembly_version": identity.get("version")}
    finally:
        kernel.FreeLibrary(module)


def run_cli(cli, arguments, environment, commands, *, timeout=30):
    result = subprocess.run([str(cli), *map(str, arguments)], cwd=cli.parent,
                            env=environment, capture_output=True, text=True, encoding="utf-8",
                            timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    commands.append({"arguments": list(map(str, arguments)), "returncode": result.returncode,
                     "stdout": result.stdout, "stderr": result.stderr})
    require(result.returncode == 0, f"CLI failed ({result.returncode}): {result.stdout}\n{result.stderr}")
    return result.stdout


def restore_fixture_receipts(data_directory, sample_directory, run_directory):
    """Recover only this run's generated Recycle Bin records into its fixture."""
    state = data_directory / "logs" / "last_operation.json"
    if not state.is_file():
        return []
    sys.path.insert(0, str(ROOT / "src"))
    from recycle_support import restore_recycled

    restored = []
    for operation in json.loads(state.read_text(encoding="utf-8")).get("operations", []):
        for key in ("recycle", "undo_recycle", "failed_result_recycle"):
            receipt = operation.get(key)
            if not isinstance(receipt, dict):
                continue
            original = Path(receipt.get("original_path", "")).resolve()
            require(original.is_relative_to(sample_directory), "Refusing a receipt outside this verification fixture")
            recycled = Path(receipt.get("recycled_path", ""))
            if not recycled.is_file():
                continue
            destination = run_directory / f"recovered-fixture-{len(restored)}.bin"
            restore_recycled(receipt, destination)
            restored.append({"receipt": key, "restored_to": str(destination)})
    return restored


def verify_workflow(cli, run_directory, report):
    samples = run_directory / "samples"
    samples.mkdir()
    data = run_directory / "isolated-app-data"
    environment = os.environ.copy()
    environment.update({"MOJIBAKE_REPAIR_DATA_DIR": str(data), "PYTHONUTF8": "1",
                        "PYTHONIOENCODING": "utf-8"})
    commands = report["commands"] = []
    output = run_cli(cli, ["--version"], environment, commands)
    require(output.strip() == f"{APP_NAME} {VERSION}", f"Unexpected --version output: {output}")

    original_name = "测试文件.txt"
    damaged_name = "测试文件".encode("utf-8").decode("gbk") + ".txt"
    source, repaired = samples / damaged_name, samples / original_name
    text = "空间数据综合处理方法-投影，裁切，拼接，提取\r\n图像配准，数据采集。\r\n"
    source.write_bytes(text.encode("gbk"))
    neighbor = samples / "neighbor.bin"
    neighbor.write_bytes(bytes(range(256)) * 4)
    normal = samples / "正常文件.txt"
    normal.write_text("正常中文内容，无需转换。", encoding="utf-8")
    untouched = {path.name: digest(path) for path in (neighbor, normal)}
    before = snapshot(samples)
    preview_path = run_directory / "preview.json"
    apply_path = run_directory / "applied.json"
    workflow = report["workflow"] = {"fixture": str(samples), "data_directory": str(data),
                                      "before": before, "neighbor_hashes": untouched}
    try:
        run_cli(cli, ["--path", samples, "--mode", "full", "--report", preview_path], environment, commands)
        preview = json.loads(preview_path.read_text(encoding="utf-8"))
        require(preview["version"] == VERSION and not preview["applied"], "Preview release/mode mismatch")
        require(preview["files_scanned"] == 3, "Preview scanned beyond or omitted the isolated fixture")
        require(len(preview["fixable"]) == 2 and {item["kind"] for item in preview["fixable"]} == {"name", "content"},
                f"Expected one filename and one content repair: {preview}")
        require(all(Path(item["path"]) == source and Path(item["new_path"]) == repaired
                    for item in preview["fixable"]), "Preview includes an unexpected source/destination")
        require(not preview["partial"] and not preview["unrecognized"], "Known fixture was not fully recognized")
        require(snapshot(samples) == before, "Read-only preview changed fixture bytes")
        workflow["preview"] = {"passed": True, "repair_kinds": [item["kind"] for item in preview["fixable"]]}

        run_cli(cli, ["--path", samples, "--mode", "full", "--apply", "--report", apply_path], environment, commands)
        applied = json.loads(apply_path.read_text(encoding="utf-8"))
        require(applied["applied"] and applied["success"] == 2 and applied["failed"] == 0,
                f"Packaged repair failed: {applied}")
        require(not source.exists() and repaired.is_file(), "Filename repair did not create the expected Chinese name")
        require(repaired.read_bytes() == text.encode("utf-8"), "Published UTF-8 bytes do not match the fixture text")
        require({path.name: digest(path) for path in (neighbor, normal)} == untouched,
                "Repair changed a neighboring file")
        journal = json.loads((data / "logs" / "last_operation.json").read_text(encoding="utf-8"))
        content = [item for item in journal["operations"] if item["kind"] == "content"]
        require(len(content) == 1 and content[0].get("strategy") == "recycle_overwrite",
                "Content repair did not use the Recycle Bin strategy")
        receipt = content[0]["recycle"]
        require(Path(receipt["recycled_path"]).is_file(), "Original content is missing from its exact Recycle Bin record")
        require(digest(Path(receipt["recycled_path"])) == before[damaged_name], "Recycled original hash mismatch")
        workflow["apply"] = {"passed": True, "success": applied["success"], "failed": applied["failed"],
                               "utf8_sha256": digest(repaired), "original_recycled": True}

        run_cli(cli, ["--rollback"], environment, commands)
        require(snapshot(samples) == before, "Rollback did not restore the exact original names and bytes")
        require({path.name: digest(path) for path in (neighbor, normal)} == untouched,
                "Rollback changed a neighboring file")
        workflow["rollback"] = {"passed": True, "restored_snapshot": snapshot(samples)}
    finally:
        workflow["fixture_recycle_cleanup"] = restore_fixture_receipts(data, samples, run_directory)


def main():
    parser = argparse.ArgumentParser(description="Verify 1.6.1 Windows distribution or installed application")
    parser.add_argument("application_directory", nargs="?", type=Path,
                        default=ROOT / ".build" / "dist" / APP_NAME,
                        help="Directory containing GUI and CLI executables")
    arguments = parser.parse_args()
    verification = ROOT / ".build" / "verification"
    verification.mkdir(parents=True, exist_ok=True)
    report_path = verification / "report.json"
    report = {"passed": False, "version": VERSION,
              "application_directory": str(arguments.application_directory.resolve())}
    try:
        require(os.name == "nt", "Release verification requires Windows")
        directory = arguments.application_directory.resolve()
        binaries = report["binaries"] = {}
        for name, expected_subsystem in ((APP_NAME + ".exe", 2), (APP_NAME + "-cli.exe", 3)):
            path = directory / name
            require(path.is_file(), f"Executable not found: {path}")
            details = pe_header(path)
            require(details["subsystem"] == expected_subsystem,
                    f"Wrong subsystem for {name}: {details['subsystem']}")
            details.update({"version": version_resources(path), "manifest": embedded_manifest(path),
                            "sha256": digest(path)})
            binaries[name] = details
        run_directory = Path(tempfile.mkdtemp(prefix="run-", dir=verification)).resolve()
        verify_workflow(directory / (APP_NAME + "-cli.exe"), run_directory, report)
        report["passed"] = True
    except Exception as error:
        report["error"] = str(error)
        report["traceback"] = traceback.format_exc()
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "report": str(report_path),
                      **({"error": report["error"]} if "error" in report else {})}, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

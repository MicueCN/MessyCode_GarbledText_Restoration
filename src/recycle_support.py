"""Recycle individual files and restore the exact resulting Recycle Bin record.

The Windows Shell performs the recycling.  No backup directory or permanent
delete fallback is used.  Receipts contain only JSON values and may be saved in
the application's operation log.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path
import re
import struct
import uuid


class RecycleError(OSError):
    """Recycling could not be completed and verified safely."""


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _absolute(path: Path) -> Path:
    value = os.path.abspath(os.fspath(path))
    if value.startswith("\\\\"):
        raise RecycleError("网络路径不支持安全回收，原文件未更改")
    return Path(value)


def _local_volume(path: Path) -> Path:
    """Allow only ordinary paths on local fixed NTFS volumes."""
    if os.name != "nt":
        raise RecycleError("回收站操作仅支持 Windows")
    from ctypes import wintypes

    probe = path
    while not probe.exists():
        if probe == probe.parent:
            raise RecycleError("文件所在磁盘不可用")
        probe = probe.parent
    for parent in (probe, *probe.parents):
        attributes = getattr(parent.lstat(), "st_file_attributes", 0)
        if attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
            raise RecycleError("链接或挂载点路径不支持安全回收，原文件未更改")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetVolumePathNameW.restype = wintypes.BOOL
    kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel.GetDriveTypeW.restype = wintypes.UINT
    kernel.GetVolumeInformationW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD,
    ]
    kernel.GetVolumeInformationW.restype = wintypes.BOOL
    volume = ctypes.create_unicode_buffer(32768)
    if not kernel.GetVolumePathNameW(str(probe), volume, len(volume)):
        raise RecycleError("无法确认文件所在磁盘：" + str(ctypes.WinError(ctypes.get_last_error())))
    if kernel.GetDriveTypeW(volume.value) != 3:  # DRIVE_FIXED
        raise RecycleError("仅支持本地固定磁盘的回收站，原文件未更改")
    filesystem = ctypes.create_unicode_buffer(64)
    if not kernel.GetVolumeInformationW(volume.value, None, 0, None, None, None,
                                        filesystem, len(filesystem)):
        raise RecycleError("无法确认磁盘格式，原文件未更改")
    if filesystem.value.upper() != "NTFS":
        raise RecycleError("该磁盘不是 NTFS，无法保证安全回收，原文件未更改")
    return Path(volume.value)


def _metadata_original(metadata: Path) -> tuple[str, int]:
    raw = metadata.read_bytes()
    if len(raw) < 28:
        raise RecycleError("回收站记录不完整")
    version, size = struct.unpack_from("<QQ", raw)
    if version == 2:
        length = struct.unpack_from("<I", raw, 24)[0]
        if not length or length > 32768 or len(raw) < 28 + length * 2:
            raise RecycleError("回收站路径记录不完整")
        text = raw[28:28 + length * 2].decode("utf-16-le").rstrip("\0")
    elif version == 1:
        text = raw[24:].decode("utf-16-le").split("\0", 1)[0]
    else:
        raise RecycleError("不支持的回收站记录版本")
    return text, size


def _record_paths(recycled: Path, volume: Path) -> Path:
    """Require the exact $R/$I pair in a per-user Windows Recycle Bin."""
    try:
        relative = recycled.relative_to(volume)
    except ValueError as exc:
        raise RecycleError("回收站文件不在原磁盘") from exc
    parts = relative.parts
    if (len(parts) != 3 or parts[0].casefold() != "$recycle.bin"
            or not re.fullmatch(r"S-\d+(?:-\d+)+", parts[1], re.I)
            or not parts[2].startswith("$R") or len(parts[2]) <= 2):
        raise RecycleError("无法识别精确的回收站文件")
    metadata = recycled.with_name("$I" + recycled.name[2:])
    for entry in (recycled, metadata):
        if not entry.is_file() or getattr(entry.lstat(), "st_file_attributes", 0) & 0x400:
            raise RecycleError("回收站文件不存在或已被替换")
    return metadata


def _same_path(first: str | Path, second: str | Path) -> bool:
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


if os.name == "nt":
    from ctypes import wintypes

    _HRESULT = ctypes.c_long
    _POINTER = ctypes.c_void_p
    _DWORD = wintypes.DWORD
    _GUID = ctypes.c_ubyte * 16

    def _guid(text: str):
        return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)

    _IID_UNKNOWN = _guid("00000000-0000-0000-C000-000000000046")
    _IID_SINK = _guid("04B0F1A7-9490-44BC-96E1-4296A31252E2")
    _IID_SHELL_ITEM = _guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")
    _IID_FILE_OPERATION = _guid("947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8")
    _CLSID_FILE_OPERATION = _guid("3AD05575-8857-4850-9277-11B85BDB8E09")

    def _method(pointer, index, result, *arguments):
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(_POINTER))).contents
        return ctypes.WINFUNCTYPE(result, _POINTER, *arguments)(table[index])

    def _check(result: int, action: str):
        if result < 0:
            raise RecycleError(f"{action}失败（Windows 0x{result & 0xffffffff:08X}）")

    def _shell_path(item, ole) -> str:
        output = _POINTER()
        _check(_method(item, 5, _HRESULT, _DWORD, ctypes.POINTER(_POINTER))(
            item, 0x80058000, ctypes.byref(output)), "读取回收站文件路径")
        try:
            return ctypes.wstring_at(output)
        finally:
            ole.CoTaskMemFree(output)

    class _Sink:
        """A live COM progress sink, retained until PerformOperations returns."""

        def __init__(self, source: Path, digest: str, ole):
            self.source = source
            self.digest = digest
            self.ole = ole
            self.recycled_path = None
            self.failure = None
            self.delete_result = None
            self.refs = 1
            self.prechecked = False
            signatures = [
                (_HRESULT, ctypes.POINTER(_GUID), ctypes.POINTER(_POINTER)),
                (wintypes.ULONG,), (wintypes.ULONG,),
                (_HRESULT,), (_HRESULT, _HRESULT),
                (_HRESULT, _DWORD, _POINTER, wintypes.LPCWSTR),
                (_HRESULT, _DWORD, _POINTER, wintypes.LPCWSTR, _HRESULT, _POINTER),
                (_HRESULT, _DWORD, _POINTER, _POINTER, wintypes.LPCWSTR),
                (_HRESULT, _DWORD, _POINTER, _POINTER, wintypes.LPCWSTR, _HRESULT, _POINTER),
                (_HRESULT, _DWORD, _POINTER, _POINTER, wintypes.LPCWSTR),
                (_HRESULT, _DWORD, _POINTER, _POINTER, wintypes.LPCWSTR, _HRESULT, _POINTER),
                (_HRESULT, _DWORD, _POINTER),
                (_HRESULT, _DWORD, _POINTER, _HRESULT, _POINTER),
                (_HRESULT, _DWORD, _POINTER, wintypes.LPCWSTR),
                (_HRESULT, _DWORD, _POINTER, wintypes.LPCWSTR, wintypes.LPCWSTR,
                 _DWORD, _HRESULT, _POINTER),
                (_HRESULT, wintypes.UINT, wintypes.UINT),
                (_HRESULT,), (_HRESULT,), (_HRESULT,),
            ]
            methods = {0: self._query, 1: self._add_ref, 2: self._release,
                       11: self._pre_delete, 12: self._post_delete}
            self.callbacks = []
            for index, signature in enumerate(signatures):
                callback = ctypes.WINFUNCTYPE(signature[0], _POINTER, *signature[1:])(
                    methods.get(index, lambda *args: 0))
                self.callbacks.append(callback)
            self.vtable = (_POINTER * len(self.callbacks))(
                *(ctypes.cast(callback, _POINTER) for callback in self.callbacks))
            self.instance = (_POINTER * 1)(ctypes.cast(self.vtable, _POINTER))
            self.pointer = ctypes.cast(self.instance, _POINTER)

        def _query(self, this, iid, output):
            if bytes(iid.contents) in (bytes(_IID_UNKNOWN), bytes(_IID_SINK)):
                output[0] = this
                self._add_ref(this)
                return 0
            output[0] = None
            return -2147467262  # E_NOINTERFACE

        def _add_ref(self, this):
            self.refs += 1
            return self.refs

        def _release(self, this):
            self.refs -= 1
            return self.refs

        def _pre_delete(self, this, flags, item):
            try:
                if not flags & 0x80:  # TSF_DELETE_RECYCLE_IF_POSSIBLE
                    raise RecycleError("Windows 未启用回收，已阻止永久删除")
                if _file_digest(self.source) != self.digest:
                    raise RecycleError("原文件在回收前已变化，请重新扫描")
                self.prechecked = True
                return 0
            except Exception as exc:
                self.failure = exc
                return -2147467260  # E_ABORT: cancels this and subsequent operations

        def _post_delete(self, this, flags, item, result, recycled):
            self.delete_result = result
            try:
                if result >= 0 and recycled:
                    self.recycled_path = _shell_path(recycled, self.ole)
                elif result >= 0:
                    raise RecycleError("Windows 未返回回收站文件，已取消转换")
                return 0
            except Exception as exc:
                self.failure = exc
                return -2147467260


def _shell_recycle(path: Path, digest: str) -> Path:
    """Use IFileOperation; never use SHFileOperation's delete fallback."""
    ole = ctypes.WinDLL("ole32", use_last_error=True)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    ole.CoInitializeEx.argtypes = [_POINTER, _DWORD]
    ole.CoInitializeEx.restype = _HRESULT
    ole.CoUninitialize.argtypes = []
    ole.CoUninitialize.restype = None
    ole.CoTaskMemFree.argtypes = [_POINTER]
    ole.CoTaskMemFree.restype = None
    ole.CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), _POINTER, _DWORD,
                                    ctypes.POINTER(_GUID), ctypes.POINTER(_POINTER)]
    ole.CoCreateInstance.restype = _HRESULT
    shell.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, _POINTER,
                                                 ctypes.POINTER(_GUID), ctypes.POINTER(_POINTER)]
    shell.SHCreateItemFromParsingName.restype = _HRESULT
    _check(ole.CoInitializeEx(None, 2), "初始化回收站")
    operation, item = _POINTER(), _POINTER()
    try:
        _check(ole.CoCreateInstance(ctypes.byref(_CLSID_FILE_OPERATION), None, 1,
                                    ctypes.byref(_IID_FILE_OPERATION), ctypes.byref(operation)),
               "初始化文件操作")
        _check(shell.SHCreateItemFromParsingName(str(path), None,
                                                ctypes.byref(_IID_SHELL_ITEM), ctypes.byref(item)),
               "读取待回收文件")
        # RECYCLEONDELETE is the Windows 8+ recycle request.  The progress sink
        # also vetoes a non-recycle delete and verifies the actual bin result.
        flags = 0x00080000 | 0x00100000 | 0x0004 | 0x0010 | 0x0400 | 0x2000
        _check(_method(operation, 5, _HRESULT, _DWORD)(operation, flags), "设置回收参数")
        sink = _Sink(path, digest, ole)
        _check(_method(operation, 18, _HRESULT, _POINTER, _POINTER)(
            operation, item, sink.pointer), "提交回收文件")
        result = _method(operation, 21, _HRESULT)(operation)
        aborted = wintypes.BOOL()
        aborted_result = _method(operation, 22, _HRESULT, ctypes.POINTER(wintypes.BOOL))(
            operation, ctypes.byref(aborted))
        if sink.failure:
            raise RecycleError(str(sink.failure))
        _check(result, "回收原文件")
        _check(aborted_result, "检查回收结果")
        if aborted or not sink.prechecked or not sink.recycled_path:
            raise RecycleError("文件未能完整移入回收站，已取消转换")
        if sink.delete_result is None:
            raise RecycleError("Windows 未确认回收结果")
        _check(sink.delete_result, "回收原文件")
        return Path(sink.recycled_path)
    finally:
        if item:
            _method(item, 2, wintypes.ULONG)(item)
        if operation:
            _method(operation, 2, wintypes.ULONG)(operation)
        ole.CoUninitialize()


def _recover_snapshot(path: Path, data: bytes, stat) -> None:
    """Emergency recovery only; never replace a concurrently-created file."""
    if path.exists():
        return
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    os.chmod(path, stat.st_mode)


def recycle_file(path: Path) -> dict:
    """Send one original file to the Recycle Bin and return its exact receipt.

    Unsupported locations fail before the Shell runs.  If the Shell fails or
    does not produce a verified bin record, the original is recovered from a
    short-lived in-memory snapshot and an error is raised.
    """
    path = _absolute(path)
    volume = _local_volume(path)
    if not path.is_file():
        raise RecycleError("待回收路径不是普通文件")
    stat = path.stat()
    data = path.read_bytes()
    digest = _digest(data)
    recycled = metadata = None
    try:
        recycled = _absolute(_shell_recycle(path, digest))
        metadata = _record_paths(recycled, volume)
        original, size = _metadata_original(metadata)
        if path.exists() or not _same_path(original, path) or size != len(data):
            raise RecycleError("回收站记录与原文件不匹配")
        if recycled.stat().st_size != len(data) or _file_digest(recycled) != digest:
            raise RecycleError("原文件在回收过程中已变化，已取消转换")
        return {"version": 1, "original_path": str(path),
                "recycled_path": str(recycled), "metadata_path": str(metadata),
                "volume_root": str(volume), "size": len(data), "sha256": digest}
    except Exception as exc:
        try:
            # If another process wrote between our final precheck and the
            # Shell move, restore the actual latest file rather than the older
            # in-memory snapshot.  The callback's exact bin record and its
            # original path must still agree before it can be moved back.
            if recycled is not None and not path.exists() and recycled.is_file():
                try:
                    metadata = _record_paths(recycled, volume)
                    original, _ = _metadata_original(metadata)
                    if _same_path(original, path):
                        os.rename(recycled, path)
                        try:
                            metadata.unlink()
                        except OSError:
                            pass
                except (OSError, ValueError, struct.error):
                    pass
            _recover_snapshot(path, data, stat)
        except Exception as recovery:
            raise RecycleError(f"回收失败且无法恢复原路径：{recovery}；回收错误：{exc}") from recovery
        if isinstance(exc, RecycleError):
            raise
        raise RecycleError(f"回收未完成，原文件已保留：{exc}") from exc


def restore_recycled(receipt: dict, destination: Path) -> None:
    """Restore only the verified receipt; never overwrite an existing file.

    A successful receipt is consumed.  A missing or changed bin record is an
    error, so a later operation cannot restore an unrelated file by accident.
    """
    if not isinstance(receipt, dict) or receipt.get("version") != 1:
        raise RecycleError("无法识别回收记录")
    try:
        original = _absolute(Path(receipt["original_path"]))
        recycled = _absolute(Path(receipt["recycled_path"]))
        metadata = _absolute(Path(receipt["metadata_path"]))
        size, digest = receipt["size"], receipt["sha256"]
        if (not isinstance(size, int) or size < 0 or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError("invalid size/hash")
    except (KeyError, TypeError, ValueError) as exc:
        raise RecycleError("回收记录缺少有效的文件信息") from exc
    destination = _absolute(destination)
    if os.path.lexists(destination):
        raise FileExistsError(f"恢复目标已存在，未覆盖：{destination}")
    volume = _local_volume(recycled)
    if not _same_path(metadata, _record_paths(recycled, volume)):
        raise RecycleError("回收站元数据路径不匹配")
    stored_original, stored_size = _metadata_original(metadata)
    if not _same_path(stored_original, original) or stored_size != size:
        raise RecycleError("回收站记录已变化，不能恢复")
    if recycled.stat().st_size != size or _file_digest(recycled) != digest:
        raise RecycleError("回收站中的文件已变化，不能恢复")
    if not _same_path(_local_volume(destination), volume):
        raise RecycleError("恢复目标必须位于原磁盘")
    # Windows rename refuses existing destinations, including a file created
    # after the check above.  os.replace must never be used here.
    os.rename(recycled, destination)
    try:
        metadata.unlink()
    except OSError:
        # Data has already been restored; an orphaned metadata record must not
        # turn this into a failed restore and make callers overwrite the data.
        pass

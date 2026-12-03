"""Read-only native-drop smoke check for source and PyInstaller executables.

Only this process's own withdrawn Tk window receives messages.  There is no
desktop automation or repair operation. Compact checks also run a read-only
scan. The real Tk mainloop
is essential: root.update()/synchronous SendMessage tests missed the former
Python 3.13 GIL corruption in the native callback.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import faulthandler
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback


def _report(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False), flush=True)


def run_self_check(path: Path, compact: bool = False) -> int:
    """Check real-mainloop drops, optionally scanning in compact mode.

    Neither mode repairs or renames inputs; main mode only selects the path.
    """
    path = Path(path).expanduser().resolve()
    if os.name != "nt" or not path.exists() or not (path.is_file() or path.is_dir()):
        _report({"passed": False, "error": "需要 Windows 和一个已存在的文件或文件夹", "path": str(path), "compact": compact})
        return 2

    # A damaged native/Tcl callback can prevent Tk timers from running.  Bound
    # that failure too, so the packaged diagnostic cannot remain stuck.
    completed = threading.Event()
    def watchdog():
        if not completed.wait(6):
            _report({"passed": False, "error": "Tk 主事件循环超过 6 秒未返回", "path": str(path), "compact": compact})
            os._exit(3)
    threading.Thread(target=watchdog, daemon=True, name="drop-self-check-watchdog").start()

    import tkinter as tk
    from repair_app import RepairApp

    state = {"passed": False, "path": str(path), "compact": compact, "input_kind": "file" if path.is_file() else "directory", "heartbeats": 0, "drops_received": 0}
    sender_errors = []
    sender_finished = threading.Event()
    root = None
    app = None
    finished = False
    try:
        faulthandler.enable()
        with tempfile.TemporaryDirectory(prefix="repair-drop-self-check-") as application_directory:
            root = tk.Tk()
            root.withdraw()
            def reject_write(*args, **kwargs):
                raise AssertionError("拖放自检期间禁止修复或撤销操作")
            app = RepairApp(root, reject_write, reject_write, Path(application_directory))
            if not app.drop_target:
                raise AssertionError("原生拖放接收器未启用")

            target = app.drop_target
            if compact:
                app.enter_compact()
                if app.drop_target is not target or not app.compact_mode:
                    raise AssertionError("小窗口必须复用原生拖放接收器")
                # Exercise the compact canvas and both current native root
                # handles, never the hidden main-view canvas. The controller
                # refreshes hooks after changing the window's style.
                hwnds = list(dict.fromkeys((app.compact_view.drop_zone.winfo_id(),
                                           root.winfo_id(),
                                           target.user32.GetAncestor(root.winfo_id(), 2))))
                if any(hwnd not in target.original for hwnd in hwnds):
                    raise AssertionError("小窗口拖放接收窗口未注册")
            else:
                hwnds = [app.drop_label.winfo_id()]
                hwnds.extend(hwnd for hwnd in target.original if hwnd not in hwnds)
            received = []
            normal_drop_handler = target.on_drop
            def received_drop(paths):
                received.append(tuple(paths))
                normal_drop_handler(paths)
            target.on_drop = received_drop

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostMessageW.restype = wintypes.BOOL
            kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = wintypes.HANDLE
            kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
            kernel32.GlobalUnlock.restype = wintypes.BOOL
            kernel32.GlobalFree.argtypes = [wintypes.HANDLE]
            kernel32.GlobalFree.restype = wintypes.HANDLE

            class DropFiles(ctypes.Structure):
                _fields_ = [("pFiles", wintypes.DWORD), ("pt", wintypes.POINT), ("fNC", wintypes.BOOL), ("fWide", wintypes.BOOL)]

            def sender():
                try:
                    time.sleep(0.12)
                    for hwnd in hwnds:
                        header = DropFiles()
                        header.pFiles = ctypes.sizeof(header)
                        header.fWide = True
                        payload = bytes(header) + (str(path) + "\0\0").encode("utf-16le")
                        handle = kernel32.GlobalAlloc(0x0042, len(payload))
                        if not handle:
                            raise ctypes.WinError(ctypes.get_last_error())
                        address = kernel32.GlobalLock(handle)
                        if not address:
                            kernel32.GlobalFree(handle)
                            raise ctypes.WinError(ctypes.get_last_error())
                        ctypes.memmove(address, payload, len(payload))
                        kernel32.GlobalUnlock(handle)
                        if not user32.PostMessageW(hwnd, 0x0233, handle, 0):
                            kernel32.GlobalFree(handle)
                            raise ctypes.WinError(ctypes.get_last_error())
                        # Ownership transferred to the receiver; DragFinish
                        # releases the HDROP after extracting Unicode paths.
                        time.sleep(0.08)
                except Exception as error:
                    sender_errors.append(str(error))
                finally:
                    sender_finished.set()

            def finish(error=None):
                nonlocal finished
                if finished:
                    return
                finished = True
                state["drops_received"] = len(received)
                state["receivers_checked"] = len(hwnds)
                state["loaded_path"] = app.path_var.get()
                state["busy"] = app.busy
                state["scanner_created"] = app.scanner is not None
                state["scanner_target"] = str(app.scanner.target) if app.scanner is not None else None
                state["target_reused"] = app.drop_target is target
                state["passed"] = error is None
                if error:
                    state["error"] = str(error)
                for identifier in root.tk.call("after", "info"):
                    root.after_cancel(identifier)
                app.close()

            settled_heartbeats = 0
            def heartbeat():
                nonlocal settled_heartbeats
                state["heartbeats"] += 1
                if sender_errors:
                    finish(sender_errors[0])
                    return
                if target.callback_error:
                    finish(target.callback_error)
                    return
                if app.drop_target is not target:
                    finish("拖放接收器实例发生变化")
                    return
                if not compact and (app.busy or app.scanner is not None or app.items):
                    finish("拖入后不应自动检测、创建扫描器或生成修复项")
                    return
                if compact and app.busy:
                    # Every native delivery is recorded even when the UI
                    # preserves an in-flight scan instead of starting again.
                    settled_heartbeats = 0
                    root.after(20, heartbeat)
                    return
                if len(received) == len(hwnds) and sender_finished.is_set():
                    if received != [(str(path),)] * len(hwnds) or app.path_var.get() != str(path):
                        finish("拖入路径未完整保留")
                        return
                    if compact and (app.scanner is None or app.scanner.target != path):
                        finish("小窗口未自动完成所拖入路径的检测")
                        return
                    settled_heartbeats += 1
                    if settled_heartbeats >= 5:
                        finish()
                        return
                root.after(20, heartbeat)

            def callback_exception(kind, value, tb):
                finish("".join(traceback.format_exception(kind, value, tb)))
            root.report_callback_exception = callback_exception
            root.after(20, heartbeat)
            root.after(5000, lambda: finish("5 秒内未完成拖放及检测自检" if compact else "5 秒内未接收到全部拖放事件"))
            threading.Thread(target=sender, daemon=True, name="native-drop-self-check-sender").start()
            root.mainloop()
    except Exception as error:
        state["passed"] = False
        state["error"] = str(error)
        if root is not None:
            try:
                if app is not None:
                    app.close()
                else:
                    root.destroy()
            except Exception:
                pass
    finally:
        completed.set()
    _report(state)
    return 0 if state["passed"] else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        _report({"passed": False, "error": "用法：python drop_diagnostics.py PATH"})
        raise SystemExit(2)
    raise SystemExit(run_self_check(Path(sys.argv[1])))

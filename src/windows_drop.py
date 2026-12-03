"""Native Unicode Explorer folder drops for Tk, without extra DLLs/packages."""

import os
import queue


class WindowsDropTarget:
    def __init__(self, root, widgets, on_drop):
        if os.name != "nt":
            raise OSError("文件夹拖拽仅支持 Windows")
        import ctypes
        from ctypes import wintypes

        self.root = root
        self.on_drop = on_drop
        self.ctypes = ctypes
        self.shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.original = {}
        self.closed = False
        self.callback_error = None
        self.pending = queue.SimpleQueue()

        # LONG_PTR and LRESULT must be pointer sized, including on 64-bit Tk.
        pointer = ctypes.c_void_p
        result = ctypes.c_ssize_t
        self.user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.IsWindow.argtypes = [wintypes.HWND]
        self.user32.IsWindow.restype = wintypes.BOOL
        self.set_proc = getattr(self.user32, "SetWindowLongPtrW", self.user32.SetWindowLongW)
        self.set_proc.argtypes = [wintypes.HWND, ctypes.c_int, pointer]
        self.set_proc.restype = pointer
        self.user32.CallWindowProcW.argtypes = [pointer, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user32.CallWindowProcW.restype = result
        self.shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        self.shell32.DragAcceptFiles.restype = None
        self.shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        self.shell32.DragQueryFileW.restype = wintypes.UINT
        self.shell32.DragFinish.argtypes = [wintypes.HANDLE]
        self.shell32.DragFinish.restype = None

        wndproc_type = ctypes.WINFUNCTYPE(result, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        # Keep the callback alive for as long as any HWND uses it.
        self.callback = wndproc_type(self._window_proc)
        self.refresh(widgets)

    def refresh(self, widgets):
        """Register current root/widget HWNDs after a Tk window-style change.

        Call only from the ordinary Tk thread. Tk may recreate its outer
        window when changing resizability; reuse this target and its callback
        while dropping dead handles and leaving valid hooks untouched.
        """
        if self.closed:
            raise RuntimeError("Cannot refresh a closed WindowsDropTarget")
        try:
            self.root.update_idletasks()
            for hwnd in list(self.original):
                if not self.user32.IsWindow(hwnd):
                    del self.original[hwnd]
            root_hwnd = self.root.winfo_id()
            hwnds = {root_hwnd, self.user32.GetAncestor(root_hwnd, 2)}
            hwnds.update(widget.winfo_id() for widget in widgets)
            callback_pointer = self.ctypes.cast(self.callback, self.ctypes.c_void_p)
            for hwnd in hwnds:
                if not hwnd or hwnd in self.original:
                    continue
                self.ctypes.set_last_error(0)
                old = self.set_proc(hwnd, -4, callback_pointer)
                if not old:
                    raise self.ctypes.WinError(self.ctypes.get_last_error())
                self.original[hwnd] = old
                self.shell32.DragAcceptFiles(hwnd, True)
        except Exception:
            self.close()
            raise

    def _window_proc(self, hwnd, message, wparam, lparam):
        if message == 0x0233:  # WM_DROPFILES, HDROP transferred to this process
            paths = []
            try:
                count = self.shell32.DragQueryFileW(wparam, 0xFFFFFFFF, None, 0)
                for index in range(count):
                    length = self.shell32.DragQueryFileW(wparam, index, None, 0)
                    buffer = self.ctypes.create_unicode_buffer(length + 1)
                    self.shell32.DragQueryFileW(wparam, index, buffer, length + 1)
                    paths.append(buffer.value)
            except Exception as exc:
                # Never let an exception cross the native callback boundary.
                self.callback_error = str(exc)
            finally:
                self.shell32.DragFinish(wparam)
            if paths and not self.closed:
                # This callback runs inside Tcl's native event loop. Calling
                # any Tk API here (even after/after_idle) can corrupt its
                # Python thread state. Only copy data; the ordinary Tk timer
                # consumes it after this native callback has fully returned.
                self.pending.put(tuple(paths))
            return 0
        return self.user32.CallWindowProcW(self.original[hwnd], hwnd, message, wparam, lparam)

    def process_pending(self):
        """Call from a normal Tk event/timer, never from the native WndProc."""
        if self.closed:
            return
        # Keep a burst of messages from monopolizing the UI event loop.
        for _ in range(16):
            try:
                paths = self.pending.get_nowait()
            except queue.Empty:
                break
            self.on_drop(paths)

    def close(self):
        if self.closed:
            return
        self.closed = True
        for hwnd, old in list(self.original.items()):
            if self.user32.IsWindow(hwnd):
                self.shell32.DragAcceptFiles(hwnd, False)
                self.set_proc(hwnd, -4, old)
        self.original.clear()

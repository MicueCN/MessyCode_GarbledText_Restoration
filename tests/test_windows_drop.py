"""Exercise the real Windows HDROP receiver and folder-validation boundary.

These tests create only their own withdrawn Tk window and temporary files;
they do not automate Explorer or touch any user sample directory.
"""

import ctypes
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from windows_drop import WindowsDropTarget


@unittest.skipUnless(os.name == "nt", "Windows shell drop protocol")
class NativeDropTests(unittest.TestCase):
    def setUp(self):
        from ctypes import wintypes

        self.root = tk.Tk()
        self.root.withdraw()
        self.frame = tk.Frame(self.root)
        self.frame.pack()
        self.label = tk.Label(self.frame, text="测试拖放")
        self.label.pack()
        self.received = []
        self.target = WindowsDropTarget(self.root, (self.frame, self.label), self.received.append)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.get_long = getattr(self.user32, "GetWindowLongPtrW", self.user32.GetWindowLongW)
        self.get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        self.get_long.restype = ctypes.c_void_p
        self.user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user32.SendMessageW.restype = ctypes.c_ssize_t
        self.kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        self.kernel32.GlobalAlloc.restype = wintypes.HANDLE
        self.kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
        self.kernel32.GlobalLock.restype = ctypes.c_void_p
        self.kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
        self.kernel32.GlobalUnlock.restype = wintypes.BOOL
        self.kernel32.GlobalSize.argtypes = [wintypes.HANDLE]
        self.kernel32.GlobalSize.restype = ctypes.c_size_t
        self.kernel32.GlobalFree.argtypes = [wintypes.HANDLE]
        self.kernel32.GlobalFree.restype = wintypes.HANDLE

        class DropFiles(ctypes.Structure):
            _fields_ = [("pFiles", wintypes.DWORD), ("pt", wintypes.POINT), ("fNC", wintypes.BOOL), ("fWide", wintypes.BOOL)]

        self.DropFiles = DropFiles

    def tearDown(self):
        self.target.close()
        self.root.destroy()

    def send_drop(self, hwnd, paths, process=True):
        header = self.DropFiles()
        header.pFiles = ctypes.sizeof(header)
        header.fWide = True
        encoded = ("\0".join(paths) + "\0\0").encode("utf-16le")
        payload = bytes(header) + encoded
        handle = self.kernel32.GlobalAlloc(0x0042, len(payload))  # MOVEABLE | ZEROINIT
        self.assertTrue(handle)
        address = self.kernel32.GlobalLock(handle)
        self.assertTrue(address)
        ctypes.memmove(address, payload, len(payload))
        self.kernel32.GlobalUnlock(handle)
        # HDROP ownership transfers to the receiver. DragFinish must free it.
        before = len(self.received)
        self.user32.SendMessageW(hwnd, 0x0233, handle, 0)
        self.assertEqual(self.kernel32.GlobalSize(handle), 0, "HDROP was not released")
        self.assertEqual(len(self.received), before, "native callback called application code synchronously")
        if process:
            self.target.process_pending()
        self.root.update()

    def test_unicode_spaces_braces_are_delivered_without_splitting(self):
        paths = (r"E:\测试 文件夹\{含大括号}\中文😀",)
        self.send_drop(self.label.winfo_id(), paths)
        self.assertEqual(self.received, [paths])
        self.assertIsNone(self.target.callback_error)

    def test_root_and_drop_zone_receive_multiple_paths(self):
        paths = (r"E:\中文 路径\一", r"E:\two {folders}\二")
        for hwnd in tuple(self.target.original):
            self.send_drop(hwnd, paths)
        self.assertEqual(self.received, [paths] * len(self.target.original))
        self.assertIsNone(self.target.callback_error)

    def test_native_callback_only_queues_without_tk_or_application_calls(self):
        paths = (r"E:\中文 空格\{文件}.txt",)
        guarded_root = Mock(spec=tk.Tk)
        guarded_callback = Mock()
        with patch.object(self.target, "root", guarded_root), \
             patch.object(self.target, "on_drop", guarded_callback):
            self.send_drop(self.label.winfo_id(), paths, process=False)
            self.assertEqual(guarded_root.mock_calls, [], "native callback entered a Tk API")
            guarded_callback.assert_not_called()
            self.assertEqual(self.received, [])
            self.assertFalse(self.target.pending.empty())
        self.target.process_pending()
        self.assertEqual(self.received, [paths])
        self.assertTrue(self.target.pending.empty())
        self.assertIsNone(self.target.callback_error)

    def test_accept_flag_and_window_procedure_are_restored(self):
        originals = self.target.original.copy()
        for hwnd, old in originals.items():
            self.assertTrue((self.get_long(hwnd, -20) or 0) & 0x10)  # WS_EX_ACCEPTFILES
            self.assertNotEqual(self.get_long(hwnd, -4), old)
        self.target.close()
        self.target.close()  # idempotent cleanup
        for hwnd, old in originals.items():
            self.assertFalse((self.get_long(hwnd, -20) or 0) & 0x10)
            self.assertEqual(self.get_long(hwnd, -4), old)
        self.root.update()  # ordinary Tk window processing still works

    def test_refresh_registers_recreated_wrapper_without_hooking_twice(self):
        callback = self.target.callback
        stable = {hwnd: old for hwnd, old in self.target.original.items()
                  if hwnd != self.user32.GetAncestor(self.root.winfo_id(), 2)}
        for resizable in (False, True, False):
            self.root.resizable(resizable, resizable)
            self.target.refresh((self.frame, self.label))
            self.assertIs(self.target.callback, callback)
            wrapper = self.user32.GetAncestor(self.root.winfo_id(), 2)
            self.assertIn(wrapper, self.target.original)
            self.assertTrue(all(self.user32.IsWindow(hwnd) for hwnd in self.target.original))
            for hwnd, old in stable.items():
                self.assertEqual(self.target.original[hwnd], old)
            originals = self.target.original.copy()
            self.target.refresh((self.frame, self.label))
            self.assertEqual(self.target.original, originals)
            self.send_drop(wrapper, (r"E:\中文 空格\{文件}.txt",))
        self.assertEqual(len(self.received), 3)
        originals = self.target.original.copy()
        self.target.close()
        for hwnd, old in originals.items():
            self.assertEqual(self.get_long(hwnd, -4), old)
            self.assertFalse((self.get_long(hwnd, -20) or 0) & 0x10)


class FolderValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from repair_app import RepairApp
        except ModuleNotFoundError as exc:
            if exc.name == "repair_engine":
                raise unittest.SkipTest("repair_engine is still being implemented") from exc
            raise
        cls.App = RepairApp

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="folder-drop-")
        self.directory = Path(self.temp.name) / "中文 空格{文件夹}"
        self.directory.mkdir()
        self.file = self.directory / "正常.txt"
        self.file.write_text("正常内容", encoding="utf-8")
        self.app = self.App.__new__(self.App)
        self.app.busy = False
        self.app.path_var = Mock()
        self.app.status_var = Mock()
        self.app.scan = Mock()
        self.sentinel = object()
        self.app.items = [self.sentinel]
        self.app.scanner = self.sentinel

    def tearDown(self):
        self.temp.cleanup()

    def test_one_file_or_directory_only_sets_path_without_starting_scan(self):
        before = {p.relative_to(self.directory): p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        for path in (self.directory, self.file):
            with self.subTest(path=path):
                self.app.path_var.reset_mock()
                self.app.folder_dropped((str(path),))
                self.app.path_var.set.assert_called_once_with(str(path))
                self.app.scan.assert_not_called()
        after = {p.relative_to(self.directory): p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_invalid_or_multiple_paths_do_not_clear_existing_preview(self):
        for paths in ((str(self.directory / "不存在.txt"),), (str(self.directory), str(self.directory)), ()):
            with self.subTest(paths=paths):
                self.app.folder_dropped(paths)
                self.assertEqual(self.app.items, [self.sentinel])
                self.assertIs(self.app.scanner, self.sentinel)
        self.app.path_var.set.assert_not_called()
        self.app.scan.assert_not_called()

    def test_drop_while_busy_preserves_preview(self):
        self.app.busy = True
        self.app.folder_dropped((str(self.directory),))
        self.app.path_var.set.assert_not_called()
        self.app.scan.assert_not_called()
        self.assertEqual(self.app.items, [self.sentinel])


@unittest.skipUnless(os.name == "nt", "Tk Windows workflow")
class ScanWorkflowTests(unittest.TestCase):
    def setUp(self):
        from repair_app import RepairApp

        self.temp = tempfile.TemporaryDirectory(prefix="drop-preview-")
        self.directory = Path(self.temp.name) / "中文 空格{文件夹}"
        self.directory.mkdir()
        (self.directory / "内容.txt").write_bytes("空间数据综合处理方法-投影，裁切，拼接，提取".encode("gbk"))
        self.root = tk.Tk()
        self.root.withdraw()
        self.apply = Mock()
        self.app = RepairApp(self.root, self.apply, Mock(), Path(self.temp.name))

    def tearDown(self):
        # All scheduled work belongs to this test's interpreter.
        for identifier in self.root.tk.call("after", "info"):
            self.root.after_cancel(identifier)
        self.app.close()
        self.temp.cleanup()

    def wait_finished(self):
        deadline = time.monotonic() + 5
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertFalse(self.app.busy, "worker did not finish/settle in the UI")

    def test_folder_drop_waits_for_confirmation_before_background_preview(self):
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.app.folder_dropped((str(self.directory),))
        self.assertEqual(self.app.path_var.get(), str(self.directory))
        self.assertFalse(self.app.busy)
        self.assertIsNone(self.app.scanner)
        self.assertEqual(self.app.items, [])
        self.assertEqual(str(self.app.apply_button.cget("state")), "disabled")
        self.app.scan()
        self.assertTrue(self.app.busy)
        self.assertEqual(str(self.app.apply_button.cget("state")), "disabled")
        self.wait_finished()
        self.assertIsNotNone(self.app.scanner)
        self.assertEqual(len(self.app.scanner.files), 1)
        self.assertEqual(len(self.app.items), 1)
        self.assertEqual(self.app.items[0].kind, "content")
        self.assertEqual(self.app.result_tree.get_children(), ("fix:0",))
        self.assertEqual(str(self.app.apply_button.cget("state")), "normal")
        self.assertIn("预览未修改文件", self.app.status_var.get())
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})
        self.apply.assert_not_called()

    def test_single_file_drop_scans_only_that_file_after_confirmation(self):
        selected = self.directory / "内容.txt"
        neighbor = self.directory / "相邻.txt"
        neighbor.write_bytes("中文内容文件测试".encode("gbk"))
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.app.folder_dropped((str(selected),))
        self.assertEqual(self.app.path_var.get(), str(selected))
        self.assertFalse(self.app.busy)
        self.assertIsNone(self.app.scanner)
        self.assertEqual(self.app.items, [])
        self.app.scan()
        self.wait_finished()
        self.assertTrue(self.app.scanner.single_file)
        self.assertEqual(self.app.scanner.files, [selected])
        self.assertTrue(self.app.items)
        self.assertTrue(all(Path(item.path) == selected for item in self.app.items))
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})
        self.apply.assert_not_called()

    def test_cancelled_worker_restores_controls_without_stale_results(self):
        started = threading.Event()

        class BlockingScanner:
            def __init__(self, *args, **kwargs):
                pass

            def scan(self, progress, cancel):
                started.set()
                if not cancel.wait(3):
                    raise RuntimeError("test scanner did not receive cancellation")
                raise InterruptedError()

        with patch("repair_app.Scanner", BlockingScanner):
            self.app.folder_dropped((str(self.directory),))
            self.app.scan()
            self.assertTrue(started.wait(1))
            self.app.cancel.set()
            self.wait_finished()
        self.assertIsNone(self.app.scanner)
        self.assertEqual(self.app.items, [])
        self.assertEqual(self.app.result_tree.get_children(), ())
        self.assertEqual(str(self.app.scan_button.cget("state")), "normal")
        self.assertEqual(str(self.app.cancel_button.cget("state")), "disabled")
        self.assertEqual(str(self.app.apply_button.cget("state")), "disabled")
        self.assertIn("已取消", self.app.status_var.get())
        self.apply.assert_not_called()

    def partial_preview(self):
        from repair_engine import PartialName, RepairItem

        source = self.directory / "ʵϰ����.txt"
        source.write_bytes("空间数据综合处理方法".encode("gbk"))
        unknown = self.directory / "�.mxd"
        unknown.write_bytes(b"binary-container")
        content = RepairItem("content", str(source), str(source),
                             "gbk->utf-8", repaired_text="空间数据综合处理方法")
        partial = PartialName(str(source), "实习", "实习[乱码部分].txt", "仅存前缀；缺失部分需要手动补全")
        scanner = SimpleNamespace(root=self.directory, recursive=False, files=[source, unknown],
                                  fixable=[content], partial=[partial],
                                  unrecognized=[(str(unknown), "没有可恢复的名称片段")])
        self.app.show_scan(scanner)
        return source, content

    def test_mixed_results_keep_partial_names_and_unrecognized_rows_out_of_apply(self):
        source, content = self.partial_preview()
        self.assertEqual(self.app._result_counts(), (1, 1, 1))
        self.assertEqual(self.app.result_filters, [True, True, True])
        self.assertEqual(self.app.result_tree.get_children(), ("fix:0", "partial:0", "bad:0"))
        self.assertNotIn(self.app.result_tree.set("partial:0", "select"), ("☑", "☐"))
        self.assertNotIn(self.app.result_tree.set("bad:0", "select"), ("☑", "☐"))
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.apply.return_value = (1, 0, [])
        with patch("repair_app.messagebox.askyesno", return_value=True):
            self.app.apply()
        self.apply.assert_called_once_with([content])
        self.assertTrue(all(item.kind != "name" for item in self.apply.call_args.args[0]))
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})
        self.assertTrue(source.exists())

    def test_result_filters_toggle_independently_and_preserve_repair_selection(self):
        _, content = self.partial_preview()
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.app.filter_buttons[1].invoke()
        self.assertEqual(self.app.result_filters, [True, False, True])
        self.assertEqual(self.app.result_tree.get_children(), ("fix:0", "bad:0"))
        self.app.filter_buttons[2].invoke()
        self.assertEqual(self.app.result_filters, [True, False, False])
        self.assertEqual(self.app.result_tree.get_children(), ("fix:0",))
        self.app.filter_buttons[2].invoke()
        self.assertEqual(self.app.result_filters, [True, False, True])
        self.assertEqual(self.app.result_tree.get_children(), ("fix:0", "bad:0"))
        self.app.filter_buttons[0].invoke()
        self.app.filter_buttons[2].invoke()
        self.assertEqual(self.app.result_filters, [False, False, False])
        self.assertEqual(self.app.result_tree.get_children(), ())
        self.assertIn("未选择", self.app.result_empty.title_label.cget("text"))
        self.assertIn("分类", self.app.result_empty.description_label.cget("text"))
        self.assertEqual(self.app._result_counts(), (1, 1, 1))
        self.assertTrue(content.selected)
        self.assertEqual(self.app.apply_button.cget("state"), "normal")
        self.app.filter_buttons[0].invoke()
        self.assertEqual(self.app.result_tree.get_children(), ("fix:0",))
        self.assertEqual(self.app.result_tree.set("fix:0", "select"), "☑")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})
        self.apply.assert_not_called()

    def test_bulk_selection_includes_repair_items_hidden_by_filters(self):
        _, content = self.partial_preview()
        self.app.filter_buttons[0].invoke()
        self.assertNotIn("fix:0", self.app.result_tree.get_children())
        self.app.select_all(False)
        self.assertFalse(content.selected)
        self.assertEqual(self.app.apply_button.cget("state"), "disabled")
        self.app.filter_buttons[0].invoke()
        self.assertEqual(self.app.result_tree.set("fix:0", "select"), "☐")
        self.app.filter_buttons[0].invoke()
        self.app.select_all(True)
        self.assertTrue(content.selected)
        self.assertEqual(self.app.apply_button.cget("state"), "normal")
        self.assertEqual(self.app._result_counts(), (1, 1, 1))
        self.assertNotIn("fix:0", self.app.result_tree.get_children())
        self.app.filter_buttons[0].invoke()
        self.assertEqual(self.app.result_tree.set("fix:0", "select"), "☑")
        self.apply.assert_not_called()

    def test_partial_only_review_cancel_then_accept(self):
        from repair_engine import PartialName
        source = self.directory / "ϰ��1 �ο���.doc"
        source.write_bytes(b"unchanged")
        partial = PartialName(str(source), "习", "习题1 参考答案.doc", "据 Word 首行推测", from_heading=True)
        self.app.show_scan(SimpleNamespace(root=self.directory, recursive=False, files=[source],
                                           fixable=[], partial=[partial], unrecognized=[]))
        self.assertEqual(self.app.apply_button.cget("state"), "normal")
        self.assertEqual(self.app.apply_button.cget("text"), "核对名称")
        with patch("repair_app.simpledialog.askstring", return_value=None):
            self.app.apply_button.invoke()
        self.assertFalse(self.app.items)
        self.assertEqual(self.app.result_tree.selection(), ("partial:0",))
        with patch.object(self.app.result_tree, "identify_row", return_value="partial:0"), \
             patch.object(self.app.result_tree, "identify_column", return_value="#1"):
            self.app.toggle(SimpleNamespace(x=3, y=40))
        self.assertEqual(self.app.apply_button.cget("text"), "确定修复")
        self.assertEqual(self.app.result_tree.set("fix:0", "select"), "☑")
        self.assertEqual(self.app.result_tree.set("fix:0", "new"), partial.suggested_name)
        with patch("repair_app.messagebox.askyesno", return_value=False) as confirm:
            self.app.apply_button.invoke()
        self.assertIn(partial.suggested_name, confirm.call_args.args[1])
        self.apply.assert_not_called()
        self.assertEqual(source.read_bytes(), b"unchanged")

    def test_partial_placeholder_opens_editor_without_scheduling_a_rename(self):
        _, content = self.partial_preview()
        with patch.object(self.app.result_tree, "identify_row", return_value="partial:0"), \
             patch.object(self.app.result_tree, "identify_column", return_value="#1"), \
             patch("repair_app.simpledialog.askstring", return_value=None) as edit:
            self.app.toggle(SimpleNamespace(x=2, y=4))
        edit.assert_called_once()
        self.assertEqual(self.app.items, [content])
        self.assertIn("partial:0", self.app.result_tree.get_children())

    def test_long_results_can_scroll_to_last_column_and_row(self):
        self.partial_preview()
        reason = "说明很长" * 50
        self.app.scanner.unrecognized = [(str(self.directory / f"{i}.doc"), reason) for i in range(45)]
        self.app._refresh_result_counts()
        root = self.app.root
        root.deiconify()
        root.update()
        tree = self.app.result_tree
        self.assertTrue(self.app.result_xscroll.winfo_ismapped())
        self.assertTrue(self.app.result_yscroll.winfo_ismapped())
        self.assertGreaterEqual(tree.column("reason", "width"), self.app._result_font.measure(reason))
        self.assertLess(tree.xview()[1], 1)
        self.assertLess(tree.yview()[1], 1)
        tree.xview_moveto(1)
        tree.yview_moveto(1)
        root.update_idletasks()
        self.assertGreater(tree.xview()[0], 0)
        self.assertTrue(tree.bbox("bad:44", "reason"))
        self.assertEqual(tree.xview()[1], 1)
        self.assertEqual(tree.yview()[1], 1)

    def test_readonly_rows_ignore_mouse_and_keyboard_repair_selection(self):
        _, content = self.partial_preview()
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        event = SimpleNamespace(x=4, y=1)
        for iid in ("bad:0",):
            with self.subTest(row=iid):
                self.app.result_tree.selection_set(iid)
                self.app.toggle_selected(None)
                with patch.object(self.app.result_tree, "identify_row", return_value=iid), \
                     patch.object(self.app.result_tree, "identify_column", return_value="#1"):
                    self.app.toggle(event)
                self.assertTrue(content.selected)
                self.assertEqual(self.app.items, [content])
                self.assertNotIn(self.app.result_tree.set(iid, "select"), ("☑", "☐"))
        with patch.object(self.app.result_tree, "identify_row", return_value="bad:0"), \
             patch.object(self.app.result_tree, "identify_column", return_value="#4"), \
             patch("repair_app.simpledialog.askstring") as edit:
            self.app.edit_name(event)
        edit.assert_not_called()
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})
        self.apply.assert_not_called()

    def test_checkbox_click_preserves_default_tree_row_selection_after_redraw(self):
        _, content = self.partial_preview()
        tree = self.app.result_tree
        # Layout a transparent test window so real Treeview hit testing and
        # class bindings run, without sending any desktop mouse input.
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.update()
        bounds = tree.bbox("fix:0", "select")
        self.assertTrue(bounds, "repair checkbox must remain visible in the result table")
        left, top, width, height = bounds
        x, y = left + width // 2, top + height // 2
        tree.event_generate("<ButtonPress-1>", x=x, y=y, time=1000)
        tree.event_generate("<ButtonRelease-1>", x=x, y=y, time=1010)
        self.root.update()
        self.assertFalse(content.selected)
        self.assertEqual(tree.selection(), ("fix:0",))
        self.assertEqual(tree.set("fix:0", "select"), "☐")

        left, top, width, height = tree.bbox("bad:0", "old")
        x, y = left + width // 2, top + height // 2
        tree.event_generate("<ButtonPress-1>", x=x, y=y, time=2000)
        tree.event_generate("<ButtonRelease-1>", x=x, y=y, time=2010)
        self.root.update()
        self.root.withdraw()
        self.assertEqual(tree.selection(), ("bad:0",))
        self.assertFalse(content.selected)
        self.apply.assert_not_called()

    def test_completion_prompt_reveals_partial_filter_without_hiding_other_categories(self):
        self.partial_preview()
        self.app.filter_buttons[1].invoke()
        self.app.result_tree.selection_set("bad:0")
        with patch("repair_app.simpledialog.askstring") as complete:
            self.app.complete_partial()
        complete.assert_not_called()
        self.assertEqual(self.app.result_filters, [True, True, True])
        self.assertIn("partial:0", self.app.result_tree.get_children())
        self.assertIn("请先选择", self.app.status_var.get())

    def test_completing_partial_names_out_of_order_preserves_remaining_row_ids(self):
        from repair_engine import PartialName

        source, content = self.partial_preview()
        second = self.directory / "另一����.txt"
        second.write_text("正常内容", encoding="utf-8")
        self.app.partial_items.append(PartialName(str(second), "另一", "另一[乱码部分].txt", "缺失部分需要手动补全"))
        self.app._refresh_result_counts()
        self.assertEqual(self.app._result_counts(), (1, 2, 1))
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.app.filter_buttons[0].invoke()
        self.app.filter_buttons[2].invoke()
        self.app.result_tree.selection_set("partial:1")
        with patch("repair_app.simpledialog.askstring", return_value="另一资料.txt"):
            self.app.complete_partial()
        self.assertEqual(self.app.result_filters, [True, True, False])
        self.assertEqual(self.app._completed_partial_ids, {1})
        self.assertEqual(self.app._result_counts(), (2, 1, 1))
        self.assertIn("partial:0", self.app.result_tree.get_children())
        self.assertNotIn("partial:1", self.app.result_tree.get_children())
        self.assertEqual(self.app.result_tree.selection(), ("fix:1",))
        self.assertEqual(self.app.items[1].path, str(second))
        self.app.result_tree.selection_set("partial:0")
        with patch("repair_app.simpledialog.askstring", return_value="实习资料.txt"):
            self.app.complete_partial()
        self.assertEqual(self.app._completed_partial_ids, {0, 1})
        self.assertEqual(self.app._result_counts(), (3, 0, 1))
        self.assertEqual(self.app.items[2].path, str(source))
        self.assertEqual(content.new_path, str(source.with_name("实习资料.txt")))
        self.assertEqual(self.app.result_tree.selection(), ("fix:2",))
        self.assertEqual(self.app.complete_button.cget("state"), "disabled")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})
        self.apply.assert_not_called()

    def test_deselect_all_disables_apply_and_select_all_restores_it(self):
        _, content = self.partial_preview()
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.assertEqual(str(self.app.apply_button.cget("state")), "normal")

        self.app.select_all(False)
        self.assertFalse(content.selected)
        self.assertEqual(str(self.app.apply_button.cget("state")), "disabled")
        with patch("repair_app.messagebox.askyesno") as confirm:
            self.app.apply()
        confirm.assert_not_called()
        self.apply.assert_not_called()

        self.app.select_all(True)
        self.assertTrue(content.selected)
        self.assertEqual(str(self.app.apply_button.cget("state")), "normal")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})

    def test_selection_changes_cannot_reapply_an_executed_preview(self):
        _, content = self.partial_preview()
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.apply.return_value = (1, 0, [])
        with patch("repair_app.messagebox.askyesno", return_value=True) as confirm:
            self.app.apply()
            self.assertEqual(str(self.app.apply_button.cget("state")), "disabled")
            self.app.select_all(False)
            self.app.select_all(True)
            self.app.result_tree.selection_set("fix:0")
            self.app.toggle_selected(None)
            self.assertEqual(str(self.app.apply_button.cget("state")), "disabled")
            self.app.apply()
        confirm.assert_called_once()
        self.apply.assert_called_once_with([content])
        self.assertTrue(content.selected)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})

    def test_changing_scan_options_clears_preview_before_apply(self):
        for variable, value in ((self.app.mode_var, "names"), (self.app.recursive_var, True)):
            with self.subTest(option=str(variable)):
                self.partial_preview()
                self.assertTrue(self.app.items)
                self.assertTrue(self.app.partial_items)
                self.assertIn("bad:0", self.app.result_tree.get_children())
                self.assertEqual(str(self.app.apply_button.cget("state")), "normal")
                before = {p.name: p.read_bytes() for p in self.directory.iterdir()}

                variable.set(value)

                self.assertIsNone(self.app.scanner)
                self.assertEqual(self.app.items, [])
                self.assertEqual(self.app.partial_items, [])
                self.assertEqual(self.app.result_tree.get_children(), ())
                self.assertEqual(self.app._result_counts(), (0, 0, 0))
                self.assertEqual(str(self.app.apply_button.cget("state")), "disabled")
                self.assertEqual(str(self.app.complete_button.cget("state")), "disabled")
                self.app.apply()
                self.apply.assert_not_called()
                self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})

    def test_incomplete_placeholder_is_rejected_without_moving_partial_row(self):
        source, content = self.partial_preview()
        original_output = content.new_path
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.app.result_tree.selection_set("partial:0")
        with patch("repair_app.simpledialog.askstring", return_value="实习[乱码部分].txt"), \
             patch("repair_app.messagebox.showerror") as show_error:
            self.app.complete_partial()
        show_error.assert_called_once()
        self.assertEqual(self.app.items, [content])
        self.assertIn("partial:0", self.app.result_tree.get_children())
        self.assertEqual(self.app._result_counts(), (1, 1, 1))
        self.assertEqual(content.new_path, original_output)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})
        self.apply.assert_not_called()

    def test_valid_manual_completion_updates_preview_and_content_output_only(self):
        source, content = self.partial_preview()
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.app.result_tree.selection_set("partial:0")
        with patch("repair_app.simpledialog.askstring", return_value="实习资料.txt"):
            self.app.complete_partial()
        self.assertEqual(len(self.app.items), 2)
        rename = self.app.items[1]
        self.assertEqual(rename.kind, "name")
        self.assertEqual(rename.path, str(source))
        self.assertEqual(Path(rename.new_path).name, "实习资料.txt")
        self.assertTrue(rename.selected)
        self.assertEqual(Path(content.new_path).name, "实习资料.txt")
        self.assertEqual(self.app.result_tree.set("fix:0", "new"), "实习资料.txt")
        self.assertNotIn("partial:0", self.app.result_tree.get_children())
        self.assertEqual(self.app._result_counts(), (2, 0, 1))
        self.assertEqual(self.app.result_tree.selection(), ("fix:1",))
        self.assertEqual(str(self.app.complete_button.cget("state")), "disabled")
        self.assertEqual(str(self.app.apply_button.cget("state")), "normal")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})
        self.apply.assert_not_called()

    def test_editing_completed_name_keeps_content_on_same_destination(self):
        source, content = self.partial_preview()
        self.app.result_tree.selection_set("partial:0")
        with patch("repair_app.simpledialog.askstring", return_value="实习资料.txt"):
            self.app.complete_partial()
        event = SimpleNamespace(x=4, y=1)
        with patch.object(self.app.result_tree, "identify_row", return_value="fix:1"), \
             patch.object(self.app.result_tree, "identify_column", return_value="#4"), \
             patch("repair_app.simpledialog.askstring", return_value="实习内容.txt"):
            self.app.edit_name(event)
        self.assertEqual(content.new_path, str(source.with_name("实习内容.txt")))
        self.assertEqual(self.app.result_tree.set("fix:0", "new"), "实习内容.txt")
        self.assertTrue(source.exists())
        self.apply.assert_not_called()

    def test_unchecked_rename_previews_content_at_original_path(self):
        source, content = self.partial_preview()
        self.app.result_tree.selection_set("partial:0")
        with patch("repair_app.simpledialog.askstring", return_value="实习资料.txt"):
            self.app.complete_partial()
        self.app.result_tree.selection_set("fix:1")
        self.app.toggle_selected(None)
        self.assertEqual(content.new_path, str(source))
        self.assertEqual(self.app.result_tree.set("fix:0", "new"), source.name)
        self.assertTrue(content.selected)
        self.app.toggle_selected(None)
        self.assertEqual(Path(content.new_path).name, "实习资料.txt")

    def test_changing_path_clears_all_old_results_before_apply(self):
        self.partial_preview()
        self.assertTrue(self.app.items)
        self.assertTrue(self.app.partial_items)
        self.assertIn("bad:0", self.app.result_tree.get_children())
        selected = self.directory / "内容.txt"
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        self.app.folder_dropped((str(selected),))
        self.assertFalse(self.app.busy)
        self.assertIsNone(self.app.scanner)
        self.assertEqual(self.app.items, [])
        self.assertEqual(self.app.partial_items, [])
        self.assertEqual(self.app.result_tree.get_children(), ())
        self.assertEqual(self.app._result_counts(), (0, 0, 0))
        self.assertEqual(str(self.app.apply_button.cget("state")), "disabled")
        self.assertEqual(str(self.app.complete_button.cget("state")), "disabled")
        self.app.apply()
        self.apply.assert_not_called()
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})


if __name__ == "__main__":
    unittest.main(verbosity=2)

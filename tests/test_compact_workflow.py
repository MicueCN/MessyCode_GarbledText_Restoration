"""Compact-window workflows use real Tk and scanners without desktop input.

Shell recycling in the final integration test is confined to a temporary
directory; no user file or real Recycle Bin entry is touched.
"""

import hashlib
import importlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from repair_app import RepairApp
from repair_engine import PartialName, Scanner


@unittest.skipUnless(os.name == "nt", "Tk Windows compact workflow")
class CompactWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="compact-workflow-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.directory = self.base / "待检测"
        self.directory.mkdir()
        self.original_name = "测试文件.txt"
        self.damaged_name = "测试文件".encode("utf-8").decode("gbk") + ".txt"
        self.source = self.directory / self.damaged_name
        self.content = "空间数据综合处理方法-投影，裁切，拼接，提取"
        self.original_bytes = self.content.encode("gbk")
        self.source.write_bytes(self.original_bytes)
        self.root = tk.Tk()
        self.addCleanup(self.destroy_root)
        self.root.withdraw()
        self.apply = Mock(side_effect=lambda selected: (len(selected), 0, []))
        self.undo = Mock(return_value=(0, 0, []))
        self.dialog_patch = patch("repair_app.messagebox")
        self.dialogs = self.dialog_patch.start()
        self.addCleanup(self.dialog_patch.stop)
        self.app = RepairApp(self.root, self.apply, self.undo, self.base)
        self.release_events = []

    def tearDown(self):
        for release in self.release_events:
            release.set()
        if self.root_exists():
            self.wait_until(lambda: not self.app.busy)
            self.app.close()
            self.wait_until(lambda: not self.root_exists())

    def destroy_root(self):
        if self.root_exists():
            for identifier in self.root.tk.call("after", "info"):
                self.root.after_cancel(identifier)
            self.root.destroy()

    def root_exists(self):
        try:
            return bool(self.root.winfo_exists())
        except tk.TclError:
            return False

    def wait_until(self, condition, timeout=5):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.005)
        self.assertTrue(condition(), "background operation did not settle within five seconds")

    def wait_finished(self):
        self.wait_until(lambda: not self.app.busy)
        self.assertEqual(self.app.operation, "idle")

    def snapshot(self):
        return {str(path.relative_to(self.directory)): path.read_bytes()
                for path in self.directory.rglob("*") if path.is_file()}

    def start_compact_scan(self, path=None):
        if not self.app.compact_mode:
            self.app.enter_compact()
        self.app.folder_dropped((str(path or self.directory),))
        self.wait_finished()

    def selected_kinds(self):
        return {item.kind for item in self.app.items if item.selected}

    def set_modes(self, content, names):
        # Enable before disabling so a mode transition never passes through none.
        for key, wanted in (("content", content), ("names", names)):
            if wanted and not getattr(self.app, "compact_" + key):
                self.app.toggle_compact_mode(key)
                self.wait_finished()
        for key, wanted in (("content", content), ("names", names)):
            if not wanted and getattr(self.app, "compact_" + key):
                self.app.toggle_compact_mode(key)
                self.wait_finished()

    def test_drop_scans_automatically_without_writing_and_main_drop_only_loads(self):
        before = self.snapshot()
        self.app.folder_dropped((str(self.directory),))
        self.assertFalse(self.app.busy)
        self.assertIsNone(self.app.scanner)
        self.app.enter_compact()
        self.wait_finished()
        self.app.folder_dropped((str(self.directory),))
        self.wait_finished()
        self.assertIsNotNone(self.app.scanner)
        self.assertEqual(self.selected_kinds(), {"name", "content"})
        self.assertEqual(self.snapshot(), before)
        self.apply.assert_not_called()
        self.assertEqual(self.app.compact_view.confirm_button.cget("state"), "normal")

    def test_three_modes_produce_only_the_requested_items(self):
        self.app.enter_compact()
        self.assertTrue(self.app.compact_content)
        self.assertTrue(self.app.compact_names)
        before = self.snapshot()
        for content, names, kinds in ((True, False, {"content"}),
                                      (False, True, {"name"}),
                                      (True, True, {"content", "name"})):
            with self.subTest(content=content, names=names):
                self.set_modes(content, names)
                self.app.folder_dropped((str(self.directory),))
                self.wait_finished()
                self.assertEqual(self.selected_kinds(), kinds)
                self.assertEqual({item.kind for item in self.app.items}, kinds)
                for item in self.app.items:
                    if item.kind == "content" and not names:
                        self.assertEqual(item.new_path, item.path)
                self.assertEqual(self.snapshot(), before)

    def test_last_active_mode_cannot_be_disabled(self):
        self.app.enter_compact()
        self.app.toggle_compact_mode("names")
        self.app.toggle_compact_mode("content")
        self.assertEqual((self.app.compact_content, self.app.compact_names), (True, False))
        self.app.toggle_compact_mode("names")
        self.app.toggle_compact_mode("content")
        self.app.toggle_compact_mode("names")
        self.assertEqual((self.app.compact_content, self.app.compact_names), (False, True))

    def test_idle_cancel_clears_source_and_returns_to_waiting(self):
        self.start_compact_scan()
        self.app.compact_cancel()
        self.assertEqual(self.app.path_var.get(), "")
        self.assertEqual(self.app.items, [])
        self.assertIsNone(self.app.scanner)
        self.assertFalse(self.app.busy)
        self.assertEqual(self.app.compact_view.confirm_button.cget("state"), "disabled")
        self.assertIn("等待", self.app.compact_view.status_var.get())
        self.assertEqual(self.source.read_bytes(), self.original_bytes)
        self.apply.assert_not_called()

    def test_invalid_drop_disables_previous_confirmation_and_retains_detail(self):
        self.start_compact_scan()
        missing = self.base / "已移走的文件.txt"
        self.app.folder_dropped((str(missing),))
        self.assertEqual(self.app.compact_view.confirm_button.cget("state"), "disabled")
        self.assertEqual(self.app.compact_view.status_var.get(), "无法转换，请返回主界面查看详情")
        self.app.compact_apply()
        self.apply.assert_not_called()
        self.app.return_main()
        self.assertIn(str(missing), self.app.status_var.get())

    def test_maximized_main_becomes_small_and_restores_maximized_state(self):
        self.root.state("zoomed")
        self.root.update_idletasks()
        self.app.enter_compact()
        self.root.update_idletasks()
        self.assertEqual(self.root.state(), "normal")
        self.assertEqual(self.root.minsize(), (self.app.px(250), self.app.px(170)))
        self.app.return_main()
        self.root.update_idletasks()
        self.assertEqual(self.root.state(), "zoomed")

    def test_redrop_same_path_refreshes_changed_file(self):
        self.start_compact_scan()
        old_scanner = self.app.scanner
        old_job = self.app._job_id
        self.source.write_text(self.content, encoding="utf-8")
        self.app.folder_dropped((str(self.directory),))
        self.wait_finished()
        self.assertGreater(self.app._job_id, old_job)
        self.assertIsNot(self.app.scanner, old_scanner)
        self.assertEqual(self.selected_kinds(), {"name"})
        self.apply.assert_not_called()

    def test_mode_change_rescans_the_existing_path(self):
        self.start_compact_scan()
        old_job = self.app._job_id
        self.app.toggle_compact_mode("names")
        self.wait_finished()
        self.assertGreater(self.app._job_id, old_job)
        self.assertEqual(self.selected_kinds(), {"content"})
        self.assertEqual(self.app.path_var.get(), str(self.directory))

    def test_cancel_discards_done_that_is_already_queued(self):
        self.app.enter_compact()
        self.app.folder_dropped((str(self.directory),))
        job = self.app._job_id
        # Intentionally do not run Tk: the worker finishes before poll sees done.
        deadline = time.monotonic() + 5
        done = False
        while time.monotonic() < deadline and not done:
            with self.app.events.mutex:
                done = any(event[:2] == (job, "done") for event in self.app.events.queue)
            if not done:
                time.sleep(0.005)
        self.assertTrue(done, "scanner never queued its completed result")
        self.app.compact_cancel()
        self.wait_finished()
        self.assertEqual(self.app.items, [])
        self.assertIsNone(self.app.scanner)
        self.assertEqual(self.app.path_var.get(), "")
        self.assertEqual(self.app.compact_view.confirm_button.cget("state"), "disabled")
        self.assertEqual(self.source.read_bytes(), self.original_bytes)
        self.apply.assert_not_called()

    def test_stale_scan_events_do_not_replace_current_preview(self):
        self.start_compact_scan()
        current_scanner = self.app.scanner
        current_items = list(self.app.items)
        current_status = self.app.compact_view.status_var.get()
        stale = self.app._job_id - 1
        for event in ((stale, "progress", 999, 999, "STALE_PATH"),
                      (stale, "done", SimpleNamespace(fixable=[])),
                      (stale, "cancelled"), (stale, "error", "STALE_ERROR")):
            self.app.events.put(event)
        self.wait_until(self.app.events.empty)
        self.assertIs(self.app.scanner, current_scanner)
        self.assertEqual(self.app.items, current_items)
        self.assertEqual(self.app.compact_view.status_var.get(), current_status)
        self.assertFalse(self.app.busy)

    def test_back_during_scan_cancels_then_rescans_in_main(self):
        entered = threading.Event()
        cancelled = threading.Event()
        scan_count = []

        class FirstScanBlocks(Scanner):
            def scan(inner, progress=None, cancel=None):
                scan_count.append(inner)
                if len(scan_count) == 1:
                    entered.set()
                    if not cancel.wait(4):
                        raise RuntimeError("back did not cancel the compact scan")
                    cancelled.set()
                    raise InterruptedError()
                return super().scan(progress=progress, cancel=cancel)

        self.app.enter_compact()
        with patch("repair_app.Scanner", FirstScanBlocks):
            self.app.folder_dropped((str(self.directory),))
            self.assertTrue(entered.wait(1))
            self.app.return_main()
            self.wait_until(lambda: not self.app.busy and not self.app.compact_mode)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(len(scan_count), 2)
        self.assertIs(self.app.scanner, scan_count[1])
        self.assertEqual(self.app.path_var.get(), str(self.directory))
        self.assertEqual(self.selected_kinds(), {"name", "content"})
        self.assertEqual(self.source.read_bytes(), self.original_bytes)
        self.apply.assert_not_called()

    def test_apply_has_one_confirmation_and_cannot_be_cancelled_or_repeated(self):
        self.start_compact_scan()
        entered = threading.Event()
        release = threading.Event()
        self.release_events.append(release)
        observed = {}

        def blocking_apply(selected):
            observed["daemon"] = threading.current_thread().daemon
            observed["kinds"] = {item.kind for item in selected}
            entered.set()
            if not release.wait(4):
                raise RuntimeError("test did not release apply worker")
            return len(selected), 0, []

        self.apply.side_effect = blocking_apply
        self.app.compact_view.confirm_button.invoke()
        self.assertTrue(entered.wait(1))
        self.assertTrue(self.app.busy)
        self.assertEqual(self.app.operation, "applying")
        self.assertEqual(self.app.compact_view.cancel_button.cget("state"), "disabled")
        self.assertEqual(self.app.compact_view.back_button.cget("state"), "disabled")
        self.assertEqual(self.app.compact_view.confirm_button.cget("state"), "disabled")
        self.app.compact_apply()
        self.app.compact_cancel()
        self.assertFalse(self.app.cancel.is_set())
        self.apply.assert_called_once()
        self.dialogs.askyesno.assert_not_called()
        self.assertFalse(observed["daemon"])
        self.assertEqual(observed["kinds"], {"content", "name"})
        release.set()
        self.wait_finished()
        self.app.compact_apply()
        self.apply.assert_called_once()

    def test_close_waits_for_active_apply(self):
        self.start_compact_scan()
        entered = threading.Event()
        release = threading.Event()
        self.release_events.append(release)

        def blocking_apply(selected):
            entered.set()
            if not release.wait(4):
                raise RuntimeError("test did not release apply worker")
            return len(selected), 0, []

        self.apply.side_effect = blocking_apply
        self.app.compact_apply()
        self.assertTrue(entered.wait(1))
        self.app.close()
        self.assertTrue(self.root_exists(), "close destroyed Tk before the write worker finished")
        release.set()
        self.wait_until(lambda: not self.root_exists())
        self.apply.assert_called_once()

    def test_failed_apply_hides_reason_until_returning_to_main(self):
        reason = "DETAIL_SENTINEL: destination denied"
        self.apply.side_effect = lambda selected: (0, len(selected), [reason])
        self.start_compact_scan()
        self.app.compact_apply()
        self.wait_finished()
        self.assertNotIn(reason, self.app.compact_view.status_var.get())
        self.assertIn("主界面", self.app.compact_view.status_var.get())
        self.dialogs.showwarning.assert_not_called()
        self.app.return_main()
        self.wait_finished()
        details = " ".join(str(self.app.result_tree.item(row, "values"))
                           for row in self.app.result_tree.get_children()
                           if row.startswith("bad:"))
        self.assertIn(reason, details)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_each_mode_passes_only_its_items_to_apply_callback(self):
        self.app.enter_compact()
        for content, names, kinds in ((True, False, {"content"}),
                                      (False, True, {"name"}),
                                      (True, True, {"content", "name"})):
            with self.subTest(content=content, names=names):
                self.set_modes(content, names)
                self.app.folder_dropped((str(self.directory),))
                self.wait_finished()
                preview = list(self.app.items)
                self.apply.reset_mock()
                self.app.compact_apply()
                self.wait_finished()
                self.apply.assert_called_once()
                selected = self.apply.call_args.args[0]
                self.assertEqual({item.kind for item in selected}, kinds)
                self.assertTrue(all(item.selected for item in selected))
                self.assertTrue(all(item is not original
                                    for item in selected for original in preview),
                                "worker must receive independent preview copies")

    def test_partial_and_unknown_reasons_stay_out_of_compact_copy(self):
        secret_reason = "INTERNAL_DIAGNOSTIC_SENTINEL"
        scanner = SimpleNamespace(root=self.directory, target=self.directory,
                                  single_file=False, recursive=False, files=[self.source],
                                  fixable=[],
                                  partial=[PartialName(str(self.source), "实习", "实习[乱码部分].txt", secret_reason)],
                                  unrecognized=[(str(self.source), secret_reason)])
        scanner.scan = Mock(return_value=scanner)
        self.app.enter_compact()
        with patch("repair_app.Scanner", return_value=scanner):
            self.app.folder_dropped((str(self.directory),))
            self.wait_finished()
        values = [self.app.compact_view.status_var.get()]

        def collect(widget):
            try:
                values.append(str(widget.cget("text")))
            except tk.TclError:
                pass
            if isinstance(widget, tk.Canvas):
                values.extend(widget.itemcget(item, "text") for item in widget.find_all()
                              if widget.type(item) == "text")
            for child in widget.winfo_children():
                collect(child)

        collect(self.app.compact_view)
        self.assertNotIn(secret_reason, " ".join(values))
        self.assertEqual(self.app.compact_view.confirm_button.cget("state"), "disabled")
        self.apply.assert_not_called()

    def test_return_to_main_preserves_main_options_and_new_path_gets_fresh_scan(self):
        self.app.mode_var.set("names")
        self.app.recursive_var.set(True)
        options = (self.app.mode_var.get(), self.app.recursive_var.get())
        self.start_compact_scan()
        self.app.return_main()
        self.wait_finished()
        self.assertFalse(self.app.compact_mode)
        self.assertEqual((self.app.mode_var.get(), self.app.recursive_var.get()), options)
        other = self.base / "另一文件夹"
        other.mkdir()
        other_source = other / "正常名称.txt"
        other_source.write_bytes(self.original_bytes)
        self.app.folder_dropped((str(other),))
        self.assertFalse(self.app.busy)
        self.app.enter_compact()
        self.wait_finished()
        self.assertIsNotNone(self.app.scanner)
        self.assertEqual(self.app.scanner.target, other.resolve())
        self.assertEqual(self.selected_kinds(), {"content"})
        self.assertEqual((self.app.mode_var.get(), self.app.recursive_var.get()), options)

    def test_compact_apply_and_undo_use_real_files_and_isolated_journal(self):
        tool = importlib.import_module("乱码修复工具")
        recycle_root = self.base / "simulated-recycle"
        recycle_root.mkdir()
        serial = []

        def recycle(source):
            source = Path(source)
            data = source.read_bytes()
            target = recycle_root / ("$R" + str(len(serial)))
            metadata = recycle_root / ("$I" + str(len(serial)))
            metadata.write_text(str(source), encoding="utf-8")
            shutil.move(str(source), str(target))
            receipt = {"version": 1, "original_path": str(source),
                       "recycled_path": str(target), "metadata_path": str(metadata),
                       "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            serial.append(receipt)
            return receipt

        def restore(receipt, destination):
            self.assertFalse(Path(destination).exists())
            shutil.move(receipt["recycled_path"], str(destination))
            Path(receipt["metadata_path"]).unlink()

        with patch.dict(os.environ, {"MOJIBAKE_REPAIR_DATA_DIR": str(self.base / "application-data")}), \
                patch.object(tool, "recycle_file", side_effect=recycle), \
                patch.object(tool, "restore_recycled", side_effect=restore):
            self.app.apply_items = tool.apply_items
            self.app.undo = tool.rollback
            self.start_compact_scan(self.source)
            self.app.compact_apply()
            self.wait_finished()
            destination = self.directory / self.original_name
            self.assertFalse(self.source.exists())
            self.assertEqual(self.app.path_var.get(), str(destination))
            self.assertEqual(destination.read_bytes(), self.content.encode("utf-8"))
            self.assertEqual(len(serial), 1)
            self.assertEqual(Path(serial[0]["recycled_path"]).read_bytes(), self.original_bytes)
            self.app.return_main()
            self.wait_finished()
            self.app.rollback()
            self.assertTrue(self.source.exists())
            self.assertFalse(destination.exists())
            self.assertEqual(self.source.read_bytes(), self.original_bytes)
            self.assertTrue((self.base / "application-data" / "logs" / "last_operation.json").exists())


if __name__ == "__main__":
    unittest.main()

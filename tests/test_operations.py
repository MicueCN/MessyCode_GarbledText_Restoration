"""Overwrite content while preserving originals through the recycle API.

Shell recycling is simulated only in this suite's TemporaryDirectory.
The production recycle module has separate native Windows tests.
"""

import hashlib
import importlib
import json
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from repair_engine import RepairItem

tool = importlib.import_module("乱码修复工具")


class OperationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.app_patch = patch.object(tool, "app_dir", return_value=self.root)
        self.app_patch.start()
        self.source = self.root / "原始.txt"
        self.original = "图像配准\r\n数据采集".encode("gbk")
        self.source.write_bytes(self.original)
        self.recycle_root = self.root / "shell-recycle-simulation"
        self.receipts = []
        self.recycle_patch = patch.object(tool, "recycle_file", side_effect=self.fake_recycle)
        self.restore_patch = patch.object(tool, "restore_recycled", side_effect=self.fake_restore)
        self.recycle_mock = self.recycle_patch.start()
        self.restore_mock = self.restore_patch.start()

    def tearDown(self):
        self.restore_patch.stop()
        self.recycle_patch.stop()
        self.app_patch.stop()
        self.temporary.cleanup()

    def fake_recycle(self, path):
        path = Path(path)
        data = path.read_bytes()
        self.recycle_root.mkdir(exist_ok=True)
        serial = len(self.receipts)
        recycled = self.recycle_root / f"$R{serial}"
        metadata = self.recycle_root / f"$I{serial}"
        recycled.write_bytes(data)
        metadata.write_text(str(path), encoding="utf-8")
        receipt = {"version": 1, "original_path": str(path), "recycled_path": str(recycled),
                   "metadata_path": str(metadata), "size": len(data),
                   "sha256": hashlib.sha256(data).hexdigest()}
        path.unlink()
        self.receipts.append(receipt)
        return receipt

    def fake_restore(self, receipt, destination):
        destination = Path(destination)
        if destination.exists():
            raise FileExistsError(str(destination))
        recycled = Path(receipt["recycled_path"])
        data = recycled.read_bytes()
        if hashlib.sha256(data).hexdigest() != receipt["sha256"]:
            raise ValueError("recycled content changed")
        destination.write_bytes(data)
        recycled.unlink()
        Path(receipt["metadata_path"]).unlink()

    @property
    def state_path(self):
        return self.root / "logs" / "last_operation.json"

    def item(self, text="图像配准\r\n数据采集", new_path=None):
        return RepairItem("content", str(self.source), str(new_path or self.source), "gbk -> utf-8",
                          content_encoding="gbk", repaired_text=text,
                          source_hash=hashlib.sha256(self.source.read_bytes()).hexdigest())

    def assert_no_output_copies(self):
        self.assertEqual(list(self.root.glob("*.fixed.*")), [])
        self.assertFalse((self.root / "backup").exists())
        self.assertEqual(list(self.root.glob(".repair-*")), [])

    def test_apply_replaces_exact_preview_and_recycles_original(self):
        item = self.item("这是明确预览的内容\r\n第二行")
        self.assertEqual(tool.apply_items([item])[:2], (1, 0))
        self.assertEqual(self.source.read_bytes(), item.repaired_text.encode("utf-8"))
        self.assertEqual(Path(self.receipts[0]["recycled_path"]).read_bytes(), self.original)
        operation = json.loads(self.state_path.read_text(encoding="utf-8"))["operations"][0]
        self.assertEqual(operation["strategy"], "recycle_overwrite")
        self.assertEqual(operation["recycle"], self.receipts[0])
        self.assertEqual(operation["new"], str(self.source))
        self.assert_no_output_copies()

    def test_stale_preview_does_not_recycle_or_write(self):
        item = self.item()
        self.source.write_bytes(b"edited after scan")
        self.assertEqual(tool.apply_items([item])[:2], (0, 1))
        self.assertEqual(self.source.read_bytes(), b"edited after scan")
        self.recycle_mock.assert_not_called()
        self.assert_no_output_copies()

    def test_changes_during_staging_do_not_recycle_or_write(self):
        item = self.item()
        stage = tool.stage_utf8

        def mutate_during_staging(path, text):
            result = stage(path, text)
            self.source.write_bytes(b"edited while staging")
            return result

        with patch.object(tool, "stage_utf8", side_effect=mutate_during_staging):
            self.assertEqual(tool.apply_items([item])[:2], (0, 1))
        self.assertEqual(self.source.read_bytes(), b"edited while staging")
        self.recycle_mock.assert_not_called()
        self.assert_no_output_copies()

    def test_rename_and_content_replace_combination_undoes_in_reverse(self):
        destination = self.root / "恢复名称.txt"
        rename = RepairItem("name", str(self.source), str(destination), "test")
        content = self.item(new_path=destination)
        self.assertEqual(tool.apply_items([content, rename])[:2], (2, 0))
        self.assertFalse(self.source.exists())
        self.assertEqual(destination.read_bytes(), content.repaired_text.encode("utf-8"))
        self.assertEqual(self.receipts[0]["original_path"], str(destination))
        self.assertEqual(tool.rollback()[:2], (2, 0))
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertFalse(destination.exists())
        self.assertEqual(tool.rollback()[:2], (0, 0))
        self.assert_no_output_copies()

    def test_content_only_selection_preserves_original_name_and_neighbor(self):
        destination = self.root / "恢复名称.txt"
        destination.write_bytes(b"unrelated neighbor")
        rename = RepairItem("name", str(self.source), str(destination), "test", selected=False)
        content = self.item(new_path=destination)
        self.assertEqual(tool.apply_items([rename, content])[:2], (1, 0))
        self.assertEqual(self.source.read_bytes(), content.repaired_text.encode("utf-8"))
        self.assertEqual(destination.read_bytes(), b"unrelated neighbor")
        self.assertEqual(self.receipts[0]["original_path"], str(self.source))
        self.assertEqual(tool.rollback()[:2], (1, 0))
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(destination.read_bytes(), b"unrelated neighbor")
        self.assert_no_output_copies()

    def test_recycle_failure_keeps_original_without_permanent_deletion(self):
        item = self.item()
        self.recycle_mock.side_effect = OSError("recycle unsupported")
        ok, failed, errors = tool.apply_items([item])
        self.assertEqual((ok, failed), (0, 1))
        self.assertIn("recycle unsupported", errors[0])
        self.assertEqual(self.source.read_bytes(), self.original)
        self.restore_mock.assert_not_called()
        self.assert_no_output_copies()

    def test_change_immediately_before_recycle_is_restored_without_overwrite(self):
        item = self.item()

        def mutate_before_recycle(path):
            Path(path).write_bytes(b"last moment user edit")
            return self.fake_recycle(path)

        self.recycle_mock.side_effect = mutate_before_recycle
        ok, failed, errors = tool.apply_items([item])
        self.assertEqual((ok, failed), (0, 1))
        self.assertIn("源文件在回收前发生变化", errors[0])
        self.assertEqual(self.source.read_bytes(), b"last moment user edit")
        self.assert_no_output_copies()

    def test_publish_failure_restores_original_from_recycle(self):
        item = self.item()
        with patch.object(tool.os, "rename", side_effect=OSError("publish failure")):
            ok, failed, errors = tool.apply_items([item])
        self.assertEqual((ok, failed), (0, 1))
        self.assertIn("旧原件已从回收站恢复", errors[0])
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(tool.rollback()[:2], (0, 0))
        self.assert_no_output_copies()

    def test_undo_recycles_repaired_version_and_is_idempotent(self):
        item = self.item()
        self.assertEqual(tool.apply_items([item])[:2], (1, 0))
        self.assertEqual(tool.rollback()[:2], (1, 0))
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(Path(self.receipts[1]["recycled_path"]).read_bytes(), item.repaired_text.encode("utf-8"))
        self.assertEqual(tool.rollback()[:2], (0, 0))
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.recycle_mock.call_count, 2)

    def test_rollback_preserves_user_edited_result(self):
        self.assertEqual(tool.apply_items([self.item()])[:2], (1, 0))
        self.source.write_bytes(b"edited result")
        self.assertEqual(tool.rollback()[:2], (0, 1))
        self.assertEqual(self.source.read_bytes(), b"edited result")
        self.assertEqual(self.recycle_mock.call_count, 1)

    def test_undo_recycle_failure_keeps_repaired_file(self):
        item = self.item()
        tool.apply_items([item])
        self.recycle_mock.side_effect = OSError("cannot recycle current version")
        self.assertEqual(tool.rollback()[:2], (0, 1))
        self.assertEqual(self.source.read_bytes(), item.repaired_text.encode("utf-8"))
        self.restore_mock.assert_not_called()

    def test_undo_restore_failure_restores_current_version_then_allows_retry(self):
        item = self.item()
        tool.apply_items([item])
        original_receipt = self.receipts[0]

        def fail_original_restore(receipt, destination):
            if receipt == original_receipt:
                raise OSError("old original unavailable")
            return self.fake_restore(receipt, destination)

        self.restore_mock.side_effect = fail_original_restore
        self.assertEqual(tool.rollback()[:2], (0, 1))
        self.assertEqual(self.source.read_bytes(), item.repaired_text.encode("utf-8"))
        self.restore_mock.side_effect = self.fake_restore
        self.assertEqual(tool.rollback()[:2], (1, 0))
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_failed_content_undo_blocks_dependent_rename_until_retry(self):
        # Even when bytes happen to be identical, the pending content undo is
        # a dependency: renaming now would lose the path required by its retry.
        text = "已经是中文 UTF-8 内容"
        original = text.encode("utf-8")
        self.source.write_bytes(original)
        destination = self.root / "恢复名称.txt"
        rename = RepairItem("name", str(self.source), str(destination), "manual")
        content = self.item(text, new_path=destination)
        self.assertEqual(tool.apply_items([rename, content])[:2], (2, 0))
        self.recycle_mock.side_effect = OSError("temporary recycle failure")
        ok, failed, errors = tool.rollback()
        self.assertEqual((ok, failed), (0, 2))
        self.assertTrue(any("关联内容尚未成功撤销" in error for error in errors))
        self.assertTrue(destination.exists())
        self.assertFalse(self.source.exists())
        self.assertEqual(destination.read_bytes(), original)
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertTrue(all(not operation.get("undone") for operation in state["operations"]))
        self.recycle_mock.side_effect = self.fake_recycle
        self.assertEqual(tool.rollback()[:2], (2, 0))
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(destination.exists())
        self.assertEqual(tool.rollback()[:2], (0, 0))

    def test_empty_batch_keeps_undo_state(self):
        tool.apply_items([self.item()])
        previous = self.state_path.read_bytes()
        self.assertEqual(tool.apply_items([]), (0, 0, []))
        self.assertEqual(self.state_path.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()

import copy
import ctypes
import hashlib
import json
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import recycle_support
from recycle_support import RecycleError, recycle_file, restore_recycled


@unittest.skipUnless(os.name == "nt", "Windows Recycle Bin integration")
class RecycleSupportTests(unittest.TestCase):
    def setUp(self):
        # Keep every persistent test artifact in the workspace's own temp area.
        temp_root = Path(__file__).resolve().parents[1] / ".build" / "test-temp"
        temp_root.mkdir(parents=True, exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="recycle-test-", dir=temp_root)
        self.root = Path(self.folder.name).resolve()
        self.receipts = []

    def tearDown(self):
        # Receipts belong only to self-created test files.  Consume any record
        # left by an assertion before TemporaryDirectory removes the fixture.
        try:
            for index, receipt in enumerate(self.receipts):
                if Path(receipt["recycled_path"]).exists():
                    restore_recycled(receipt, self.root / f"cleanup-{index}.txt")
        finally:
            self.folder.cleanup()

    def recycle(self, path):
        receipt = recycle_file(path)
        self.receipts.append(receipt)
        return receipt

    def create(self, name="原始文本.txt", data=b"original\x00\xff\r\n"):
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_native_recycle_roundtrip_on_workspace_volume(self):
        data = "实习内容\n原始文本".encode("utf-8") + b"\x00\xff"
        path = self.create(data=data)
        receipt = json.loads(json.dumps(self.recycle(path), ensure_ascii=False))
        self.assertFalse(path.exists())
        self.assertEqual(receipt["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(receipt["size"], len(data))
        self.assertEqual(Path(receipt["recycled_path"]).read_bytes(), data)
        self.assertTrue(Path(receipt["metadata_path"]).is_file())
        self.assertEqual(Path(receipt["volume_root"]), Path(self.root.anchor))

        restore_recycled(receipt, path)

        self.assertEqual(path.read_bytes(), data)
        self.assertFalse(Path(receipt["recycled_path"]).exists())
        self.assertFalse(Path(receipt["metadata_path"]).exists())
        with self.assertRaises(RecycleError):
            restore_recycled(receipt, self.root / "已使用的回收记录.txt")

    def test_identical_original_names_restore_the_exact_receipt(self):
        path = self.create(data=b"first original")
        first = self.recycle(path)
        path.write_bytes(b"second original")
        second = self.recycle(path)
        self.assertNotEqual(first["recycled_path"], second["recycled_path"])

        restore_recycled(second, self.root / "second.txt")
        self.assertEqual((self.root / "second.txt").read_bytes(), b"second original")
        self.assertEqual(Path(first["recycled_path"]).read_bytes(), b"first original")
        restore_recycled(first, path)
        self.assertEqual(path.read_bytes(), b"first original")

    def test_restore_never_overwrites_existing_destination(self):
        path = self.create(data=b"original")
        receipt = self.recycle(path)
        path.write_bytes(b"new content")

        with self.assertRaises(FileExistsError):
            restore_recycled(receipt, path)

        self.assertEqual(path.read_bytes(), b"new content")
        self.assertEqual(Path(receipt["recycled_path"]).read_bytes(), b"original")
        self.assertTrue(Path(receipt["metadata_path"]).exists())

    def test_mismatched_receipt_does_not_touch_recycled_file(self):
        path = self.create(data=b"original")
        receipt = self.recycle(path)
        tampered = copy.deepcopy(receipt)
        tampered["sha256"] = "0" * 64
        with self.assertRaises(RecycleError):
            restore_recycled(tampered, path)
        self.assertFalse(path.exists())
        self.assertEqual(Path(receipt["recycled_path"]).read_bytes(), b"original")

    def test_network_location_is_rejected_before_any_shell_operation(self):
        with patch.object(recycle_support, "_shell_recycle") as shell:
            with self.assertRaises(RecycleError):
                recycle_file(Path(r"\\server\share\original.txt"))
        shell.assert_not_called()

    def test_permanent_delete_result_is_not_silent_and_recovers_original(self):
        data = b"recover from unexpected native failure"
        path = self.create(data=data)
        previous_mtime = path.stat().st_mtime_ns

        def unsupported_delete(source, digest):
            # Simulate a defective Shell extension using only our own fixture.
            source.unlink()
            raise RecycleError("Windows returned no recycled item")

        with patch.object(recycle_support, "_shell_recycle", side_effect=unsupported_delete):
            with self.assertRaisesRegex(RecycleError, "no recycled item"):
                recycle_file(path)

        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(path.stat().st_mtime_ns, previous_mtime)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_progress_sink_vetoes_delete_without_recycle_flag(self):
        path = self.create()
        sink = recycle_support._Sink(path, hashlib.sha256(path.read_bytes()).hexdigest(),
                                     ctypes.WinDLL("ole32"))
        self.assertLess(sink._pre_delete(sink.pointer, 0, None), 0)
        self.assertIsInstance(sink.failure, RecycleError)
        self.assertFalse(sink.prechecked)
        self.assertTrue(path.exists())

    def test_late_write_is_restored_from_exact_bin_item(self):
        path = self.create(data=b"earlier preview")
        latest = b"user edited the file during the shell operation"
        native_recycle = recycle_support._shell_recycle
        records = []

        def late_write(source, digest):
            source.write_bytes(latest)
            recycled = native_recycle(source, hashlib.sha256(latest).hexdigest())
            records.append(recycled)
            return recycled

        with patch.object(recycle_support, "_shell_recycle", side_effect=late_write):
            with self.assertRaises(RecycleError):
                recycle_file(path)

        self.assertEqual(path.read_bytes(), latest)
        self.assertEqual(len(records), 1)
        self.assertFalse(records[0].exists())
        self.assertFalse(records[0].with_name("$I" + records[0].name[2:]).exists())


if __name__ == "__main__":
    unittest.main()

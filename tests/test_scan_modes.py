"""Independent filename/content scan modes retain read-only source boundaries."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from repair_engine import Scanner


class ScanModeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="scan-modes-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.text = "空间数据综合处理方法-投影，裁切，拼接，提取"
        self.damaged_name = "测试文件".encode("utf-8").decode("gbk") + ".txt"

    def put(self, name, data=None):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.text.encode("gbk") if data is None else data)
        return path

    def snapshot(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def test_three_modes_and_legacy_positional_calls_are_read_only(self):
        source = self.put(self.damaged_name)
        destination = source.with_name("测试文件.txt")
        before = self.snapshot()
        cases = (
            ("names", Scanner(source, full=False, scan_names=True), ["name"], destination),
            ("content", Scanner(source, full=True, scan_names=False), ["content"], source),
            ("both", Scanner(source, full=True, scan_names=True), ["name", "content"], destination),
            ("default", Scanner(source), ["name", "content"], destination),
            ("legacy positional", Scanner(source, False, False, True), ["name"], destination),
        )
        for label, scanner, kinds, expected in cases:
            with self.subTest(mode=label):
                scanner.scan()
                self.assertEqual([item.kind for item in scanner.fixable], kinds)
                self.assertEqual({item.path for item in scanner.fixable}, {str(source)})
                self.assertEqual({item.new_path for item in scanner.fixable}, {str(expected)})
                self.assertEqual(scanner.partial, [])
                self.assertEqual(scanner.unrecognized, [])
                for item in scanner.fixable:
                    if item.kind == "content":
                        self.assertEqual(item.repaired_text, self.text)
                self.assertEqual(self.snapshot(), before)

    def test_content_only_does_not_read_name_evidence_or_create_neighbor_candidates(self):
        source = self.put("ʵϰ����.txt")
        self.put("neighbor.txt")
        self.put("nested/another.txt")
        self.put("source.mxd", "实习报告.txt\0".encode("utf-16-le"))
        before = self.snapshot()
        with patch.object(Scanner, "_metadata", side_effect=AssertionError("name evidence read")), \
             patch.object(Scanner, "_name", side_effect=AssertionError("filename analyzed")):
            scanner = Scanner(source, recursive=True, full=True, scan_names=False).scan()
        self.assertEqual(scanner.files, [source])
        self.assertEqual(len(scanner.fixable), 1)
        item = scanner.fixable[0]
        self.assertEqual((item.kind, item.path, item.new_path), ("content", str(source), str(source)))
        self.assertEqual(scanner.metadata_names, {})
        self.assertEqual(scanner.partial, [])
        self.assertEqual(scanner.unrecognized, [])
        self.assertEqual(self.snapshot(), before)

    def test_content_only_suppresses_partial_names_and_name_errors(self):
        partial = self.put("ʵϰ����.txt")
        unknown = self.put("�.txt")
        before = self.snapshot()
        names = Scanner(self.root, full=False).scan()
        self.assertEqual([item.path for item in names.partial], [str(partial)])
        self.assertEqual([path for path, _ in names.unrecognized], [str(unknown)])

        content = Scanner(self.root, full=True, scan_names=False).scan()
        self.assertEqual({item.path for item in content.fixable}, {str(partial), str(unknown)})
        self.assertTrue(all(item.kind == "content" and item.path == item.new_path
                            for item in content.fixable))
        self.assertEqual(content.partial, [])
        self.assertEqual(content.unrecognized, [])
        self.assertEqual(self.snapshot(), before)

    def test_content_only_ignores_name_collisions_and_keeps_original_destinations(self):
        first = self.put(self.damaged_name)
        second = self.put("测试文件".encode("utf-8").decode("latin1") + ".txt")
        neighbor = self.put("测试文件.txt", b"unrelated neighbor")
        before = self.snapshot()
        names = Scanner(self.root, full=False).scan()
        self.assertEqual(names.fixable, [])
        self.assertEqual(len(names.unrecognized), 2)

        content = Scanner(self.root, full=True, scan_names=False).scan()
        self.assertEqual({item.path for item in content.fixable}, {str(first), str(second)})
        self.assertTrue(all(item.kind == "content" and item.path == item.new_path
                            for item in content.fixable))
        self.assertNotIn(str(neighbor), {item.new_path for item in content.fixable})
        self.assertEqual(content.unrecognized, [])
        self.assertEqual(self.snapshot(), before)

    def test_content_only_retains_content_failures(self):
        source = self.put("ʵϰ����.txt", "内容含�丢失字符".encode("utf-8"))
        before = self.snapshot()
        scanner = Scanner(source, scan_names=False).scan()
        self.assertEqual(scanner.fixable, [])
        self.assertEqual(scanner.partial, [])
        self.assertEqual(len(scanner.unrecognized), 1)
        self.assertEqual(scanner.unrecognized[0][0], str(source))
        self.assertIn("文本含 �", scanner.unrecognized[0][1])
        self.assertEqual(self.snapshot(), before)

    def test_both_disabled_returns_no_candidates_and_reads_no_content(self):
        source = self.put(self.damaged_name)
        before = self.snapshot()
        with patch.object(Scanner, "_metadata", side_effect=AssertionError("name evidence read")), \
             patch.object(Scanner, "_name", side_effect=AssertionError("filename analyzed")), \
             patch.object(Scanner, "_content", side_effect=AssertionError("content read")):
            scanner = Scanner(source, full=False, scan_names=False).scan()
        self.assertEqual(scanner.files, [source])
        self.assertEqual(scanner.fixable, [])
        self.assertEqual(scanner.partial, [])
        self.assertEqual(scanner.unrecognized, [])
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()

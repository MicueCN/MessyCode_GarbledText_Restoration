"""Read-only scans and encoding/metadata safety regression tests."""

import codecs
import hashlib
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from repair_engine import MAX_METADATA_BYTES, Scanner, recover_name_prefix, repair_text_candidates


class RepairEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def put(self, name, data=b"binary payload"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def scan(self, **kwargs):
        return Scanner(self.root, recursive=True, **kwargs).scan()

    def snapshot(self):
        return {p.relative_to(self.root): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob("*") if p.is_file()}

    def test_strict_reversible_filename_pairs(self):
        original = "测试文件"
        for actual, wrong in (("utf-8", "gbk"), ("utf-8", "latin1"),
                              ("utf-8", "cp1252"), ("gbk", "latin1")):
            with self.subTest(actual=actual, wrong=wrong):
                damaged = original.encode(actual).decode(wrong)
                source = self.put(f"{actual}_{wrong}/{damaged}.txt", b"ordinary ASCII")
                rows = [item for item in self.scan().fixable if item.path == str(source)]
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0].kind, "name")
                self.assertEqual(Path(rows[0].new_path).name, original + ".txt")

    def test_word_heading_requires_matching_damage_and_preserves_number_spacing(self):
        def document(title):
            header = bytearray(512)
            header[:8] = bytes.fromhex("D0CF11E0A1B11AE1")
            header[30] = 9
            fib = bytearray(2048)
            fib[:4] = bytes.fromhex("ECA5C100")
            body = (title + "\r选择题\r").encode("utf-16-le")
            fib[24:28] = len(fib).to_bytes(4, "little")
            fib[28:32] = (len(fib) + len(body)).to_bytes(4, "little")
            return header + fib + body

        damaged = "ϰ��10 �ο���.doc"
        source = self.put(damaged, document("习题10参考答案"))
        self.put("~$" + damaged, document("习题10参考答案"))
        before = self.snapshot()
        scan = self.scan()
        self.assertFalse(scan.fixable)
        self.assertEqual([i.suggested_name for i in scan.partial], ["习题10 参考答案.doc"])
        self.assertIn("Word 首行", scan.partial[0].reason)
        self.assertIn("推测", scan.partial[0].reason)
        self.assertEqual(self.snapshot(), before)
        for title in ("习题1参考答案", "自测10参考答案", "习题10参考材料"):
            with self.subTest(title=title):
                source.write_bytes(document(title))
                result = Scanner(source, full=False).scan()
                self.assertFalse(result.fixable)
                self.assertFalse(any(i.from_heading for i in result.partial))

    def test_replacement_characters_never_get_wordlist_guesses(self):
        damaged = "实习报告".encode("gbk").decode("utf-8", "replace")
        self.put(damaged + ".txt", "空间数据综合处理方法-投影，裁切，拼接，提取".encode("gbk"))
        scan = self.scan()
        self.assertFalse(any(item.kind == "name" for item in scan.fixable))
        self.assertEqual(len(scan.partial), 1)
        self.assertEqual(scan.partial[0].prefix, "实习")
        self.assertIn("原始字节已丢失", scan.partial[0].reason)
        self.assertTrue(all(value == damaged for value, _, _ in repair_text_candidates(damaged)))

    def test_partial_names_show_only_surviving_prefix_not_guessed_suffix(self):
        original_names = ("实习报告", "实习材料")
        corrupt_names = [name.encode("gbk").decode("utf-8", "replace") for name in original_names]
        self.assertEqual(corrupt_names[0], corrupt_names[1], "Lossy decoding cannot distinguish these originals")
        self.assertEqual(recover_name_prefix(corrupt_names[0] + ".txt"), "实习")
        self.put(corrupt_names[0] + ".txt", b"ASCII")
        before = self.snapshot()
        scan = self.scan()
        self.assertEqual(scan.fixable, [])
        self.assertEqual(scan.unrecognized, [])
        self.assertEqual(len(scan.partial), 1)
        partial = scan.partial[0]
        self.assertEqual(partial.suggested_name, "实习[乱码部分].txt")
        self.assertIn("前缀建议", partial.reason)
        self.assertIn("手动补全", partial.reason)
        self.assertNotIn("报告", partial.suggested_name)
        self.assertNotIn("材料", partial.suggested_name)
        self.assertEqual(before, self.snapshot())
        scan.scan()
        self.assertEqual(len(scan.partial), 1, "Repeated scans must clear the previous partial list")

    def test_prefix_recovery_stops_before_first_lost_character(self):
        self.assertEqual(recover_name_prefix("ʵϰ����.txt"), "实习")
        self.assertEqual(recover_name_prefix("ѧУ����滮ͼ1.tif.aux.xml"), "学校")
        self.assertEqual(recover_name_prefix("实习�报告.txt"), "实习")
        self.assertEqual(recover_name_prefix("实习报告.txt"), "")
        self.assertEqual(recover_name_prefix("�ޱ���.mxd"), "")
        self.assertEqual(recover_name_prefix("ASCII�.txt"), "")

    def test_prefix_decoder_buffers_tail_but_rejects_internal_errors(self):
        surviving = "ʵϰ\u0801"
        raw = surviving.encode("utf-8")
        with self.assertRaises(UnicodeDecodeError):
            raw.decode("gbk", "strict")
        decoder = codecs.getincrementaldecoder("gbk")("strict")
        known = decoder.decode(raw, final=False)
        self.assertEqual(len(decoder.getstate()[0]), 1)
        self.assertEqual(recover_name_prefix(surviving + "�.txt"), known)
        self.assertEqual(recover_name_prefix(surviving + "!�.txt"), "", "Invalid internal bytes must not be silently dropped")

    def test_no_surviving_chinese_prefix_stays_unrecognized(self):
        self.put("�lost.txt", b"ASCII")
        scan = self.scan()
        self.assertEqual(scan.fixable, [])
        self.assertEqual(scan.partial, [])
        self.assertEqual(len(scan.unrecognized), 1)

    def test_metadata_exact_forward_match_restores_all_gis_suffixes(self):
        original = "学校整体规划图1"
        damaged = original.encode("gbk").decode("utf-8", "replace")
        self.put("maps/source.mxd", b"header" + ("\0E:\\project\\" + original + ".tif\0").encode("utf-16-le"))
        extensions = (".tif", ".tfw", ".tif.aux.xml", ".tif.ovr")
        for directory in ("first", "second"):
            for suffix in extensions:
                self.put(f"{directory}/{damaged}{suffix}", b"<PAMDataset/>" if suffix.endswith(".xml") else b"data")
        before = self.snapshot()
        scan = self.scan()
        names = [item for item in scan.fixable if item.kind == "name"]
        self.assertEqual(len(names), 8)
        self.assertEqual(scan.partial, [], "Complete metadata restoration takes precedence over partial suggestions")
        self.assertEqual({Path(item.new_path).name for item in names}, {original + ext for ext in extensions})
        self.assertTrue(all("source.mxd" in item.reason for item in names))
        self.assertEqual(before, self.snapshot(), "Preview must never write source files")

    def test_ambiguous_lossy_metadata_is_left_for_review(self):
        names = ("实习报告", "实习材料")
        damaged = names[0].encode("gbk").decode("utf-8", "replace")
        self.assertEqual(damaged, names[1].encode("gbk").decode("utf-8", "replace"))
        self.put(damaged + ".txt", b"ASCII")
        self.put("references.mxd", ("\0" + ".txt\0".join(names) + ".txt\0").encode("utf-16-le"))
        scan = self.scan()
        self.assertEqual(scan.fixable, [])
        self.assertEqual(len(scan.partial), 1)
        self.assertIn("多个元数据原名", scan.partial[0].reason)

    def test_different_loss_pattern_does_not_match_metadata(self):
        original = "学校整体规划图1"
        damaged = original.encode("gbk").decode("utf-8", "replace").replace("�", "", 1)
        self.put(damaged + ".tif")
        self.put("source.mxd", (original + ".tif\0").encode("utf-16-le"))
        scan = self.scan()
        self.assertEqual(scan.fixable, [])
        self.assertTrue(scan.partial or scan.unrecognized)

    def test_bounded_metadata_read(self):
        original = "学校整体规划图1"
        damaged = original.encode("gbk").decode("utf-8", "replace")
        self.put(damaged + ".tif")
        self.put("source.mxd", b"\0" * MAX_METADATA_BYTES + (original + ".tif\0").encode("utf-16-le"))
        self.assertEqual(self.scan().fixable, [])

    def test_existing_destination_prevents_rename(self):
        original = "测试文件"
        damaged = original.encode("utf-8").decode("gbk")
        self.put(damaged + ".txt", b"ASCII")
        self.put(original + ".txt", b"other content")
        scan = self.scan()
        self.assertEqual(scan.fixable, [])
        self.assertTrue(any("已存在" in reason for _, reason in scan.unrecognized))

    def test_healthy_utf8_and_unicode_text_are_preserved(self):
        healthy = "正常中文，测试文件内容。café résumé"
        samples = {
            "utf8.txt": healthy.encode("utf-8"),
            "utf8_bom.txt": healthy.encode("utf-8-sig"),
            "utf16.txt": healthy.encode("utf-16"),
            "utf32.txt": healthy.encode("utf-32"),
            "data.xml": ('<?xml version="1.0" encoding="UTF-8"?><root>' + healthy + '</root>').encode("utf-8"),
            "bare_utf16.xml": '<?xml version="1.0"?><root>ASCII</root>'.encode("utf-16-le"),
            "projection.prj": b'GEOGCS["WGS_1984"]\0',
            "notes.txt": b"plain ASCII\r\n",
        }
        for name, data in samples.items():
            self.put(name, data)
        before = self.snapshot()
        scan = self.scan()
        self.assertEqual(scan.fixable, [])
        self.assertEqual(scan.unrecognized, [])
        self.assertEqual(before, self.snapshot())

    def test_legacy_text_is_exactly_decoded_and_hashed(self):
        text = "空间数据综合处理方法-投影，裁切，拼接，提取\r\n"
        data = text.encode("gbk")
        self.put("notes.txt", data)
        items = self.scan().fixable
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.repaired_text, text)
        self.assertEqual(item.source_hash, hashlib.sha256(data).hexdigest())
        self.assertEqual(Path(item.new_path).name, "notes.txt")
        self.assertEqual(item.new_path, item.path)
        self.assertEqual(item.reason, "内容修复后覆盖原文件；原件移入回收站")

    def test_declared_legacy_xml_updates_output_encoding(self):
        xml = '<?xml version="1.0" encoding="GBK"?><root>测试内容</root>'
        self.put("data.xml", xml.encode("gbk"))
        item = self.scan().fixable[0]
        self.assertIn('encoding="UTF-8"', item.repaired_text)
        self.assertIn("测试内容", item.repaired_text)

    def test_utf8_mojibake_content_includes_latin1_controls(self):
        original = "测试文件"
        for encoding in ("latin1", "cp1252", "gbk"):
            with self.subTest(encoding=encoding):
                damaged = original.encode("utf-8").decode(encoding)
                self.put(f"{encoding}.txt", damaged.encode("utf-8"))
        items = self.scan().fixable
        self.assertEqual(len(items), 3)
        self.assertTrue(all(item.repaired_text == original for item in items))

    def test_invalid_bom_and_lossy_text_do_not_fallback_to_gbk(self):
        self.put("bad_bom.txt", codecs.BOM_UTF8 + b"\xff\xfe")
        self.put("lost.txt", "测试�内容".encode("utf-8"))
        scan = self.scan()
        self.assertEqual(scan.fixable, [])
        self.assertEqual(len(scan.unrecognized), 2)

    def test_existing_fixed_file_is_not_used_as_the_output(self):
        source = self.put("notes.txt", "测试内容".encode("gbk"))
        previous_output = self.put("notes.fixed.txt", "现有正常中文".encode("utf-8"))
        before = self.snapshot()
        for allow_existing in (False, True):
            with self.subTest(allow_existing_content=allow_existing):
                items = self.scan(allow_existing_content=allow_existing).fixable
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0].path, str(source))
                self.assertEqual(Path(items[0].new_path), source)
                self.assertNotEqual(Path(items[0].new_path), previous_output)
        self.assertEqual(before, self.snapshot())

    def test_cancel_and_progress(self):
        self.put("one.txt", b"ASCII")
        self.put("two.txt", b"ASCII")
        stop = threading.Event()
        seen = []
        def report(done, total, current):
            seen.append((done, total, current))
            if done == 1:
                stop.set()
        with self.assertRaises(InterruptedError):
            Scanner(self.root, recursive=True).scan(progress=report, cancel=stop)
        self.assertTrue(seen)

    def test_single_legacy_text_scans_only_selected_file(self):
        original = "空间数据综合处理方法-投影，裁切，拼接，提取\r\n"
        selected = self.put("中文 空格{文件}/内容.txt", original.encode("gbk"))
        self.put("中文 空格{文件}/旁边内容.txt", "其他需要转换的中文内容".encode("gbk"))
        self.put("中文 空格{文件}/nested/子目录.txt", "其他需要转换的中文内容".encode("gbk"))
        before = self.snapshot()
        scan = Scanner(selected, recursive=True).scan()
        self.assertTrue(scan.single_file)
        self.assertEqual(scan.target, selected.resolve())
        self.assertEqual(scan.root, selected.parent.resolve())
        self.assertEqual(scan.files, [selected.resolve()])
        self.assertEqual(len(scan.fixable), 1)
        item = scan.fixable[0]
        self.assertEqual(item.kind, "content")
        self.assertEqual(item.path, str(selected.resolve()))
        self.assertEqual(Path(item.new_path), selected.resolve())
        self.assertEqual(item.repaired_text, original)
        self.assertEqual(before, self.snapshot(), "Single-file preview must leave all paths and bytes unchanged")

    def test_single_reversible_filename_does_not_add_neighbor_repairs(self):
        original = "测试文件"
        damaged = original.encode("utf-8").decode("gbk")
        selected = self.put(damaged + ".txt", b"ASCII")
        self.put("neighbor/" + damaged + ".txt", b"ASCII")
        scan = Scanner(selected, recursive=True, full=False).scan()
        self.assertEqual(scan.files, [selected.resolve()])
        self.assertEqual(len(scan.fixable), 1)
        self.assertEqual(scan.fixable[0].kind, "name")
        self.assertEqual(Path(scan.fixable[0].new_path).name, original + ".txt")

    def test_rename_and_content_repair_share_one_source_destination(self):
        original_name = "测试文件"
        damaged = original_name.encode("utf-8").decode("gbk")
        original_content = "空间数据综合处理方法-投影，裁切，拼接，提取"
        source = self.put(damaged + ".txt", original_content.encode("gbk"))
        before = self.snapshot()
        for target in (source, self.root):
            with self.subTest(single_file=target.is_file()):
                scan = Scanner(target).scan()
                self.assertEqual(len(scan.fixable), 2)
                self.assertEqual({item.kind for item in scan.fixable}, {"name", "content"})
                expected = str(source.with_name(original_name + ".txt"))
                self.assertEqual({item.new_path for item in scan.fixable}, {expected})
                self.assertEqual({item.path for item in scan.fixable}, {str(source)})
                self.assertEqual(scan.unrecognized, [])
                content = next(item for item in scan.fixable if item.kind == "content")
                self.assertEqual(content.repaired_text, original_content)
        self.assertEqual(before, self.snapshot())

    def test_different_sources_cannot_share_a_repaired_name(self):
        original_name = "测试文件"
        first = self.put(original_name.encode("utf-8").decode("gbk") + ".txt", "测试内容".encode("gbk"))
        second = self.put(original_name.encode("utf-8").decode("latin1") + ".txt", "测试内容".encode("gbk"))
        before = self.snapshot()
        scan = self.scan()
        names = [item for item in scan.fixable if item.kind == "name"]
        self.assertEqual(len(names), 1)
        self.assertTrue(any("重复目标" in reason for _, reason in scan.unrecognized))
        destination_owners = {}
        for item in scan.fixable:
            previous_owner = destination_owners.setdefault(item.new_path, item.path)
            self.assertEqual(previous_owner, item.path, "Cross-source operations must not share a target")
        self.assertEqual({item.path for item in scan.fixable if item.kind == "content"}, {str(first), str(second)})
        self.assertEqual(before, self.snapshot())

    def test_single_gis_sidecar_uses_bounded_sibling_metadata_only_as_evidence(self):
        original = "学校整体规划图1"
        damaged = original.encode("gbk").decode("utf-8", "replace")
        selected = self.put(damaged + ".tif.aux.xml", b"<PAMDataset/>")
        self.put("source.mxd", ("\0E:\\map\\" + original + ".tif\0").encode("utf-16-le"))
        self.put(damaged + ".tif", b"binary raster")
        self.put("neighbor.txt", "测试内容".encode("gbk"))
        before = self.snapshot()
        scan = Scanner(selected).scan()
        self.assertEqual(scan.files, [selected.resolve()])
        self.assertEqual(len(scan.fixable), 1)
        self.assertEqual(Path(scan.fixable[0].new_path).name, original + ".tif.aux.xml")
        self.assertIn("source.mxd", scan.fixable[0].reason)
        self.assertEqual(scan.partial, [])
        self.assertEqual(before, self.snapshot())

    def test_gis_file_and_subdirectory_share_grandparent_original_name_evidence(self):
        original = "学校整体规划图1"
        damaged = original.encode("gbk").decode("utf-8", "replace")
        selected = self.put(f"result/first/{damaged}.tif.aux.xml", b"<PAMDataset/>")
        evidence = self.put("source.mxd", ("\0E:\\project\\result\\first\\" + original + ".tif\0").encode("utf-16-le"))
        self.put("neighbor.txt", "其他中文内容".encode("gbk"))
        before = self.snapshot()
        for target, recursive in ((selected, False), (selected.parent, False), (selected.parent, True), (selected.parent.parent, True)):
            with self.subTest(target=target, recursive=recursive):
                scan = Scanner(target, recursive=recursive).scan()
                self.assertEqual(scan.files, [selected])
                self.assertEqual(len(scan.fixable), 1)
                self.assertEqual(scan.fixable[0].path, str(selected))
                self.assertEqual(Path(scan.fixable[0].new_path).name, original + ".tif.aux.xml")
                self.assertIn(str(evidence), scan.fixable[0].reason)
                self.assertEqual(scan.partial, [])
                self.assertEqual(scan.unrecognized, [])
        self.assertEqual(before, self.snapshot())

    def test_local_and_ancestor_conflicting_originals_require_manual_confirmation(self):
        first, second = "实习报告", "实习材料"
        damaged = first.encode("gbk").decode("utf-8", "replace")
        self.assertEqual(damaged, second.encode("gbk").decode("utf-8", "replace"))
        selected = self.put(f"result/first/{damaged}.txt", b"ASCII")
        self.put("result/first/local.mxd", (first + ".txt\0").encode("utf-16-le"))
        self.put("ancestor.mxd", (second + ".txt\0").encode("utf-16-le"))
        before = self.snapshot()
        scan = Scanner(selected).scan()
        self.assertEqual(scan.files, [selected])
        self.assertEqual(scan.fixable, [])
        self.assertEqual(len(scan.partial), 1)
        self.assertIn("多个元数据原名", scan.partial[0].reason)
        self.assertEqual(before, self.snapshot())

    def test_original_name_context_does_not_recurse_or_search_above_two_ancestors(self):
        original = "学校整体规划图1"
        damaged = original.encode("gbk").decode("utf-8", "replace")
        selected = self.put(f"project/result/first/{damaged}.tif.aux.xml", b"<PAMDataset/>")
        text = (original + ".tif\0").encode("utf-16-le")
        self.put("too-far.mxd", text)
        self.put("project/other/source.mxd", text)
        scan = Scanner(selected).scan()
        self.assertEqual(scan.fixable, [])
        self.assertEqual(len(scan.partial), 1)
        self.assertEqual(scan.files, [selected])

    def test_context_limits_do_not_truncate_selected_metadata_and_allow_cancellation(self):
        self.put("selected/one.xml", b"<PAMDataset/>")
        self.put("selected/two.xml", b"<PAMDataset/>")
        self.put("ancestor-one.mxd", b"ASCII")
        self.put("ancestor-two.mxd", b"ASCII")
        scan = Scanner(self.root / "selected")
        scan._collect(None)
        with patch("repair_engine.MAX_CONTEXT_METADATA_FILES", 1):
            metadata = scan._metadata_candidates(None)
        self.assertTrue(set(scan.files).issubset(metadata))
        self.assertEqual(len(set(metadata) - set(scan.files)), 1)
        with patch("repair_engine.MAX_CONTEXT_DIRECTORY_ENTRIES", 0):
            self.assertEqual(scan._metadata_candidates(None), scan.files)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            scan._metadata_candidates(stop)

    def test_single_metadata_file_can_prove_its_own_original_name(self):
        original = "无标题"
        damaged = original.encode("gbk").decode("utf-8", "replace")
        selected = self.put(damaged + ".mxd", ("\0" + original + ".mxd\0").encode("utf-16-le"))
        scan = Scanner(selected, full=False).scan()
        self.assertEqual(len(scan.fixable), 1)
        self.assertEqual(Path(scan.fixable[0].new_path).name, original + ".mxd")
        self.assertEqual(scan.fixable[0].path, str(selected.resolve()))

    def test_directory_target_keeps_directory_root_semantics(self):
        self.put("normal.txt", b"ASCII")
        scan = Scanner(self.root).scan()
        self.assertFalse(scan.single_file)
        self.assertEqual(scan.target, self.root.resolve())
        self.assertEqual(scan.root, self.root.resolve())
        self.assertEqual(scan.files, [self.root / "normal.txt"])

    def test_nonexistent_single_file_reports_clear_error(self):
        target = self.root / "missing.txt"
        with self.assertRaisesRegex(FileNotFoundError, "文件或文件夹不存在"):
            Scanner(target).scan()

    def test_single_file_retains_cancel_and_progress(self):
        selected = self.put("selected.txt", b"ASCII")
        stop = threading.Event()
        seen = []
        scan = Scanner(selected).scan(progress=lambda *entry: seen.append(entry), cancel=stop)
        self.assertEqual(scan.files, [selected])
        self.assertTrue(seen)
        self.assertEqual(seen[-1][:2], (1, 1))
        stop.set()
        with self.assertRaises(InterruptedError):
            Scanner(selected).scan(cancel=stop)


if __name__ == "__main__":
    unittest.main()

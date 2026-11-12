"""A subprocess boundary catches fatal GIL failures and unresponsive Tk loops."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(os.name == "nt", "Windows HDROP and real Tk mainloop")
class MainloopDropTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="native-mainloop-")
        self.directory = Path(self.temporary.name) / "中文 空格{文件夹}"
        self.directory.mkdir()
        self.file = self.directory / "单个 文件{测试}.txt"
        self.file.write_bytes("拖入后只显示路径，不得自动转换。".encode("gbk"))

    def tearDown(self):
        self.temporary.cleanup()

    def check_path(self, path):
        before = {str(p.relative_to(self.directory)): p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        environment = os.environ.copy()
        environment["PYTHONUTF8"] = "1"
        result = subprocess.run(
            [sys.executable, "-m", "drop_diagnostics", str(path)],
            cwd=Path(__file__).resolve().parents[1] / "src", env=environment,
            capture_output=True, text=True, encoding="utf-8", timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        records = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
        self.assertTrue(records, result.stdout + result.stderr)
        report = records[-1]
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["loaded_path"], str(path.resolve()))
        self.assertGreaterEqual(report["receivers_checked"], 2)
        self.assertEqual(report["drops_received"], report["receivers_checked"])
        self.assertGreaterEqual(report["heartbeats"], 5)
        self.assertFalse(report["busy"])
        self.assertFalse(report["scanner_created"])
        after = {str(p.relative_to(self.directory)): p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_folder_hdrop_inside_real_mainloop_stays_responsive(self):
        self.check_path(self.directory)

    def test_single_file_hdrop_inside_real_mainloop_stays_responsive(self):
        self.check_path(self.file)


if __name__ == "__main__":
    unittest.main(verbosity=2)

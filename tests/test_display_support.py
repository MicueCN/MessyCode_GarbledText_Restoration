"""DPI awareness must be selected before Tk creates its first HWND."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


@unittest.skipUnless(os.name == "nt", "Native Windows DPI rendering")
class DisplaySupportTests(unittest.TestCase):
    def test_native_dpi_and_scaled_controls_in_fresh_process(self):
        script = r'''
import ctypes
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from display_support import enable_native_dpi

enable_native_dpi()
from repair_app import RepairApp
root = tk.Tk()
root.withdraw()
app = RepairApp(root, lambda items: (0, 0, []), lambda: (0, 0, []), Path.cwd())
root.update_idletasks()
user32 = ctypes.windll.user32
user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
awareness = user32.GetAwarenessFromDpiAwarenessContext(user32.GetThreadDpiAwarenessContext())
button = app.apply_button
button._draw()
bounds = [button.bbox(item) for item in button.find_all() if button.type(item) == "text"]
width, height = button.winfo_reqwidth(), button.winfo_reqheight()
assert awareness == 2, awareness
assert height == round(38 * app.scale), (height, app.scale)
assert all(0 <= b[0] < b[2] <= width and 0 <= b[1] < b[3] <= height for b in bounds), bounds
rowheight = int(ttk.Style(root).lookup("Treeview", "rowheight"))
assert rowheight > button._font.metrics("linespace")
print(json.dumps({"awareness": awareness, "scale": app.scale, "screen": [root.winfo_screenwidth(), root.winfo_screenheight()], "button": [width, height], "rowheight": rowheight}))
for identifier in root.tk.call("after", "info"):
    root.after_cancel(identifier)
app.close()
'''
        result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1] / "src",
                                capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout.strip())
        self.assertEqual(report["awareness"], 2)
        self.assertGreaterEqual(report["scale"], 1)

"""Small, dependency-free Fluent-style surfaces for the Tk desktop UI."""

import tkinter as tk
from tkinter import font as tkfont, ttk

from display_support import ui_scale


BACKGROUND = "#F5F7FB"
TEXT = "#26354D"
PRIMARY = "#3978F6"


def _parent_background(parent):
    try:
        return parent.cget("background")
    except tk.TclError:
        style = ttk.Style(parent)
        return style.lookup(parent.cget("style") or parent.winfo_class(), "background") or BACKGROUND


def _rounded_points(left, top, right, bottom, radius):
    """Coordinates for a smoothed polygon with straight middle edges."""
    radius = min(radius, (right - left) / 2, (bottom - top) / 2)
    return (
        left + radius, top, right - radius, top,
        right, top, right, top + radius,
        right, bottom - radius, right, bottom,
        right - radius, bottom, left + radius, bottom,
        left, bottom, left, bottom - radius,
        left, top + radius, left, top,
    )


class RoundedCard(tk.Canvas):
    """A resizable rounded card whose normal Tk content lives in ``body``."""

    def __init__(self, parent, radius=16, inset=12, fill="#FFFFFF", border="#E3E8F1", **options):
        self._scale = ui_scale(parent)
        self._radius = radius
        self._inset = inset
        options.setdefault("background", _parent_background(parent))
        options.setdefault("highlightthickness", 0)
        options.setdefault("borderwidth", 0)
        super().__init__(parent, **options)
        self.body = tk.Frame(self, background=fill, borderwidth=0)
        self._shadow = self.create_polygon(
            0, 0, 1, 0, 1, 1, fill="#EAF0F7", outline="", smooth=True, splinesteps=24,
        )
        self._outline = self.create_polygon(
            0, 0, 1, 0, 1, 1, fill=fill, outline=border, width=self._scale,
            smooth=True, splinesteps=24,
        )
        self._content = self.create_window(inset * self._scale, inset * self._scale, anchor="nw", window=self.body)
        self.bind("<Configure>", self._resize, add="+")

    def _resize(self, event):
        scale = self._scale
        width, height = max(event.width, 18 * scale), max(event.height, 18 * scale)
        self.coords(self._shadow, *_rounded_points(scale, 3 * scale, width - scale, height - scale, self._radius * scale))
        self.coords(self._outline, *_rounded_points(scale, scale, width - scale, height - 3 * scale, self._radius * scale))
        self.itemconfigure(self._content, width=max(1, width - 2 * self._inset * scale),
                           height=max(1, height - 2 * self._inset * scale))


class ResultFilter(tk.Canvas):
    """An independent result filter with a persistent selected appearance."""

    def __init__(self, parent, text, color, tint, symbol, command, width=None):
        self._scale = ui_scale(parent)
        self._text = text
        self._color = color
        self._tint = tint
        self._symbol = symbol
        self._command = command
        self._selected = True
        self._count = 0
        self._hovered = False
        self._focused = False
        self._pressed = False
        self._keyboard_down = False
        self._title_font = tkfont.Font(root=parent, family="Microsoft YaHei UI", size=9)
        self._count_font = tkfont.Font(root=parent, family="Segoe UI", size=20, weight="bold")
        self._unit_font = tkfont.Font(root=parent, family="Microsoft YaHei UI", size=8)
        super().__init__(parent, width=round(160 * self._scale) if width is None else width,
                         height=round(80 * self._scale), background=_parent_background(parent),
                         borderwidth=0, highlightthickness=0, takefocus=True, cursor="hand2")
        self.bind("<Configure>", self._draw)
        self.bind("<Enter>", lambda event: self._interaction(hovered=True))
        self.bind("<Leave>", lambda event: self._interaction(hovered=False))
        self.bind("<FocusIn>", lambda event: self._interaction(focused=True))
        self.bind("<FocusOut>", self._focus_out)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        for key in ("space", "Return"):
            self.bind(f"<KeyPress-{key}>", self._key_press)
            self.bind(f"<KeyRelease-{key}>", self._key_release)
        self.after_idle(self._draw)

    def set_state(self, selected=None, count=None):
        if selected is not None:
            self._selected = bool(selected)
        if count is not None:
            self._count = count
        self._draw()

    def invoke(self):
        if self._command:
            return self._command()

    def _interaction(self, hovered=None, focused=None):
        if hovered is not None:
            self._hovered = hovered
        if focused is not None:
            self._focused = focused
        self._draw()

    def _focus_out(self, event):
        self._focused = self._pressed = self._keyboard_down = False
        self._draw()

    def _press(self, event):
        self.focus_set()
        self._pressed = True
        self._draw()

    def _release(self, event):
        pressed = self._pressed
        self._pressed = False
        self._draw()
        if pressed and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def _key_press(self, event):
        self._keyboard_down = self._pressed = True
        self._draw()
        return "break"

    def _key_release(self, event):
        pressed = self._keyboard_down
        self._keyboard_down = self._pressed = False
        self._draw()
        if pressed:
            self.invoke()
        return "break"

    def _draw(self, event=None):
        if not self.winfo_exists():
            return
        self.delete("all")
        scale = self._scale
        width = self.winfo_width()
        if width <= 1:
            width = int(float(self.cget("width")))
        width /= scale
        height = max(self.winfo_height() / scale, 80)
        selected = self._selected
        color = self._color if selected else "#8C98AB"
        fill = self._tint if selected else "#FFFFFF"
        border = self._color if selected or self._focused else "#CDD7E6" if self._hovered else "#E2E8F0"
        self.create_polygon(*_rounded_points(1, 1, width - 1, height - 1, 12),
                            fill=fill, outline=border, smooth=True, splinesteps=24,
                            width=(1.6 if self._focused or self._pressed else 1) * scale)
        icon_x = 27
        self.create_oval(icon_x - 14, 26, icon_x + 14, 54, fill="", outline=color, width=2 * scale)
        if self._symbol == "✓":
            self.create_line(icon_x - 7, 40, icon_x - 2, 45, icon_x + 8, 35,
                             fill=color, width=2 * scale, capstyle="round", joinstyle="round")
        elif self._symbol == "!":
            self.create_line(icon_x, 32, icon_x, 42, fill=color, width=2.2 * scale, capstyle="round")
            self.create_oval(icon_x - 1, 46, icon_x + 1, 48, fill=color, outline="")
        else:
            self.create_line(icon_x - 5, 35, icon_x + 5, 45, fill=color, width=2 * scale, capstyle="round")
            self.create_line(icon_x - 5, 45, icon_x + 5, 35, fill=color, width=2 * scale, capstyle="round")
        self.create_text(51, 23, text=self._text, anchor="w", font=self._title_font,
                         fill=TEXT if selected else "#8995A8")
        count = str(self._count)
        self.create_text(51, 51, text=count, anchor="w", font=self._count_font,
                         fill="#26354D" if selected else "#96A2B4")
        self.create_text(57 + self._count_font.measure(count) / scale, 55,
                         text="项", anchor="w", font=self._unit_font, fill=color)
        if selected:
            self.create_oval(width - 18, 10, width - 8, 20, fill=self._color, outline="")
            self.create_line(width - 16, 15, width - 13.5, 17.5, width - 10, 13,
                             fill="#FFFFFF", width=1.1 * scale, capstyle="round", joinstyle="round")
        elif self._hovered or self._focused:
            self.create_oval(width - 18, 10, width - 8, 20, fill="", outline="#B9C6D9", width=scale)
        self.scale("all", 0, 0, scale, scale)


class DropZone(tk.Canvas):
    """Clickable, keyboard-accessible file drop surface without child HWNDs."""

    def __init__(self, parent, command):
        self._scale = ui_scale(parent)
        super().__init__(
            parent, height=round(104 * self._scale), background=_parent_background(parent), borderwidth=0,
            highlightthickness=0, takefocus=True, cursor="hand2",
        )
        self.command = command
        self.title = "拖入文件或文件夹到此处"
        self.hint = ""
        self.tone = "ready"
        self._hovered = False
        self._focused = False
        self._title_font = tkfont.Font(self, family="Microsoft YaHei UI", size=11, weight="bold")
        self._hint_font = tkfont.Font(self, family="Microsoft YaHei UI", size=9)
        self.bind("<Configure>", self._draw, add="+")
        self.bind("<Enter>", lambda event: self._interaction(hovered=True))
        self.bind("<Leave>", lambda event: self._interaction(hovered=False))
        self.bind("<FocusIn>", lambda event: self._interaction(focused=True))
        self.bind("<FocusOut>", lambda event: self._interaction(focused=False))
        self.bind("<Button-1>", self._activate)
        self.bind("<Return>", self._activate)
        self.bind("<space>", self._activate)

    def set_status(self, title, hint, tone="ready"):
        self.title = title
        self.hint = hint
        self.tone = tone
        self._draw()

    def _interaction(self, hovered=None, focused=None):
        if hovered is not None:
            self._hovered = hovered
        if focused is not None:
            self._focused = focused
        self._draw()

    def _activate(self, event=None):
        self.focus_set()
        if self.command:
            self.command()
        return "break"

    def _draw(self, event=None):
        self.delete("surface")
        scale = self._scale
        width, height = max(self.winfo_width() / scale, 100), max(self.winfo_height() / scale, 60)
        active = self._hovered or self._focused
        fill = "#F1F6FF" if active else "#F9FBFF"
        edge = PRIMARY if active else "#C5D6FC"
        points = _rounded_points(1, 1, width - 1, height - 1, 16)
        self.create_polygon(*points, fill=fill, outline="", smooth=True, splinesteps=24, tags="surface")
        self.create_line(
            *points, points[0], points[1], fill=edge,
            width=scale, dash=(max(1, round(4 * scale)), max(1, round(3 * scale))),
            smooth=True, splinesteps=24, tags="surface",
        )
        color = "#25865F" if self.tone == "success" else PRIMARY
        icon_fill = "#E8F5EE" if self.tone == "success" else "#EAF1FF"
        available = max(60, width - 132)
        text_width = min(available, max(self._title_font.measure(self.title), self._hint_font.measure(self.hint)) / scale)
        start = (width - (52 + 16 + text_width)) / 2
        middle = height / 2
        self.create_oval(start, middle - 26, start + 52, middle + 26, fill=icon_fill, outline="", tags="surface")
        x, y = start + 12, middle - 10
        self.create_line(x, y + 20, x, y, x + 10, y, x + 14, y + 4, x + 29, y + 4,
                         x + 29, y + 20, x, y + 20, fill=color, width=2 * scale, joinstyle="round", tags="surface")
        self.create_line(x + 1, y + 8, x + 28, y + 8, fill=color, width=2 * scale, tags="surface")
        self.create_text(
            start + 68, middle - 11 if self.hint else middle, anchor="w", text=self.title,
            font=self._title_font, fill=color, width=available * scale, tags="surface",
        )
        if self.hint:
            self.create_text(
                start + 68, middle + 14, anchor="w", text=self.hint,
                font=self._hint_font, fill="#8793A7", width=available * scale, tags="surface",
            )
        # Tk scales the font from its point size; only the coordinates need
        # scaling here. Canvas.scale intentionally leaves font sizes alone.
        self.scale("surface", 0, 0, scale, scale)


class EmptyState(tk.Frame):
    """Compact vector empty-state illustration with replaceable copy."""

    def __init__(self, parent):
        self._scale = ui_scale(parent)
        super().__init__(parent, background="#FFFFFF", borderwidth=0)
        self.illustration = tk.Canvas(
            self, width=round(140 * self._scale), height=round(90 * self._scale), background="#FFFFFF",
            highlightthickness=0, borderwidth=0,
        )
        self.illustration.pack()
        self.title_label = tk.Label(
            self, text="暂无检测结果", background="#FFFFFF", foreground="#687A96",
            font=("Microsoft YaHei UI", 11, "bold"), borderwidth=0, padx=0, pady=0,
        )
        self.title_label.pack(pady=(round(8 * self._scale), round(4 * self._scale)))
        self.description_label = tk.Label(
            self, text="请选择文件或文件夹，然后开始检测", background="#FFFFFF",
            foreground="#97A3B5", font=("Microsoft YaHei UI", 9), borderwidth=0, padx=0, pady=0,
        )
        self.description_label.pack()
        self._draw_illustration()

    def set_message(self, title, description):
        self.title_label.configure(text=title)
        self.description_label.configure(text=description)

    def _draw_illustration(self):
        canvas = self.illustration
        canvas.delete("all")
        canvas.create_oval(20, 77, 124, 87, fill="#F5F7FC", outline="")
        canvas.create_oval(20, 18, 25, 23, fill="#E9EEF8", outline="")
        canvas.create_oval(114, 36, 119, 41, fill="#E1E9F7", outline="")
        canvas.create_line(119, 13, 119, 21, fill="#DBE4F3", width=2)
        canvas.create_line(115, 17, 123, 17, fill="#DBE4F3", width=2)
        # A small pair of sheets sits naturally inside the open tray.
        canvas.create_polygon(44, 23, 75, 13, 88, 55, 57, 65,
                              fill="#EDF2FB", outline="#E4EBF7", width=1)
        canvas.create_line(52, 31, 72, 25, fill="#DCE5F6", width=2)
        canvas.create_line(55, 38, 74, 32, fill="#DCE5F6", width=2)
        canvas.create_polygon(65, 20, 93, 26, 86, 62, 58, 56,
                              fill="#F9FBFF", outline="#DDE6F5", width=1)
        canvas.create_line(70, 31, 86, 34, fill="#DCE5F6", width=2)
        canvas.create_line(68, 38, 84, 41, fill="#DCE5F6", width=2)
        canvas.create_polygon(40, 51, 102, 51, 114, 69, 29, 69,
                              fill="#DCE6F7", outline="")
        canvas.create_polygon(40, 51, 51, 51, 58, 62, 85, 62, 92, 51, 102, 51,
                              106, 58, 94, 71, 48, 71, 36, 58,
                              fill="#E8EEF9", outline="")
        canvas.create_polygon(*_rounded_points(29, 65, 114, 84, 5),
                              fill="#D9E3F5", outline="", smooth=True, splinesteps=18)
        canvas.create_line(62, 73, 81, 73, fill="#F8FAFF", width=3)
        canvas.scale("all", 0, 0, self._scale, self._scale)
        for item in canvas.find_all():
            canvas.itemconfigure(item, width=float(canvas.itemcget(item, "width")) * self._scale)

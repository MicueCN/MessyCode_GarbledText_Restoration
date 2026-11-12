"""Small, dependency-free Fluent-style canvas controls for the Tk desktop UI."""

import tkinter as tk
from tkinter import font as tkfont, ttk

from display_support import ui_scale


class FluentButton(tk.Canvas):
    """A keyboard-accessible button with a compact line icon.

    ``width`` is an optional pixel width; otherwise the label is measured.
    ``configure``/``config`` accept the usual Canvas options as well as
    ``state``, ``text``, ``command``, ``variant`` and ``icon``.
    """

    def __init__(self, parent, text, command, variant="default", state="normal",
                 icon=None, width=None, **kwargs):
        self._text = str(text)
        self._command = command
        self._variant = variant
        self._state = state
        self._icon = icon
        self._fixed_width = width
        self._hovered = False
        self._pressed = False
        self._focused = False
        self._keyboard_down = False
        self._scale = ui_scale(parent)
        self._font = tkfont.Font(root=parent, family="Microsoft YaHei UI", size=10)
        self._height = round(38 * self._scale)
        options = dict(background=self._parent_background(parent), bd=0,
                       highlightthickness=0, height=self._height,
                       takefocus=0 if state == "disabled" else 1,
                       cursor="arrow" if state == "disabled" else "hand2")
        options.update(kwargs)
        tk.Canvas.__init__(self, parent, **options)
        self._set_width()
        self.bind("<Configure>", self._draw)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        self.bind("<KeyPress-space>", self._key_press)
        self.bind("<KeyRelease-space>", self._key_release)
        self.bind("<KeyPress-Return>", self._key_press)
        self.bind("<KeyRelease-Return>", self._key_release)
        self.after_idle(self._draw)

    @staticmethod
    def _parent_background(parent):
        try:
            return parent.cget("background")
        except tk.TclError:
            style = ttk.Style(parent)
            return style.lookup(parent.cget("style") or parent.winfo_class(), "background") or "#F5F7FB"

    def _set_width(self):
        measured = self._font.measure(self._text) + 24 * self._scale
        if self._icon:
            measured += 24 * self._scale
        tk.Canvas.configure(self, width=self._fixed_width if self._fixed_width is not None else round(measured))

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, str):
            return tk.Canvas.configure(self, cnf)
        options = dict(cnf or {})
        options.update(kwargs)
        if not options:
            return tk.Canvas.configure(self)
        resized = False
        for name, attribute in (("text", "_text"), ("command", "_command"),
                                ("variant", "_variant"), ("icon", "_icon")):
            if name in options:
                value = options.pop(name)
                setattr(self, attribute, str(value) if name == "text" else value)
                resized = resized or name in {"text", "icon"}
        if "width" in options:
            self._fixed_width = options.pop("width")
            resized = True
        if "state" in options:
            self._state = options.pop("state")
            if self._state not in {"normal", "disabled"}:
                raise tk.TclError("FluentButton state must be normal or disabled")
            if self._state == "disabled":
                self._pressed = False
                self._keyboard_down = False
                self._hovered = False
            options["takefocus"] = 0 if self._state == "disabled" else 1
            options["cursor"] = "arrow" if self._state == "disabled" else "hand2"
        if options:
            tk.Canvas.configure(self, **options)
        if resized:
            self._set_width()
        self._draw()

    config = configure

    def cget(self, key):
        custom = {"state": self._state, "text": self._text,
                  "command": self._command, "variant": self._variant,
                  "icon": self._icon}
        if key in custom:
            return custom[key]
        return tk.Canvas.cget(self, key)

    def invoke(self):
        if self._state != "disabled" and self._command:
            return self._command()

    def _enter(self, event):
        self._hovered = self._state != "disabled"
        self._draw()

    def _leave(self, event):
        self._hovered = False
        self._draw()

    def _press(self, event):
        if self._state == "disabled":
            return
        self.focus_set()
        self._pressed = True
        self._draw()

    def _release(self, event):
        pressed = self._pressed
        self._pressed = False
        self._draw()
        if pressed and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def _focus_in(self, event):
        self._focused = True
        self._draw()

    def _focus_out(self, event):
        self._focused = False
        self._pressed = False
        self._keyboard_down = False
        self._draw()

    def _key_press(self, event):
        if self._state != "disabled":
            self._keyboard_down = True
            self._pressed = True
            self._draw()
        return "break"

    def _key_release(self, event):
        pressed = self._keyboard_down
        self._keyboard_down = False
        self._pressed = False
        self._draw()
        if pressed:
            self.invoke()
        return "break"

    def _draw(self, event=None):
        if not self.winfo_exists():
            return
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            width = int(float(tk.Canvas.cget(self, "width")))
        height = self.winfo_height()
        if height <= 1:
            height = self._height
        scale = self._scale
        width /= scale
        height /= scale
        primary = self._variant == "primary"
        disabled = self._state == "disabled"
        if disabled:
            fill = "#D7DEEA" if primary else "#F7F9FC"
            foreground = "#FFFFFF" if primary else "#ABB5C6"
            border = "#D7DEEA" if primary else "#E8EDF5"
        elif primary:
            fill = "#285ECE" if self._pressed and (self._hovered or self._keyboard_down) else "#2F6DEB" if self._hovered else "#3978F6"
            foreground, border = "#FFFFFF", fill
        else:
            fill = "#EAF0FC" if self._pressed and (self._hovered or self._keyboard_down) else "#F2F6FF" if self._hovered else "#FFFFFF"
            foreground, border = "#26354D", "#B9CDF8" if self._hovered else "#DCE3EF"
        if self._focused and not disabled:
            border = "#194DB6" if primary else "#3978F6"
        x1, y1, x2, y2, radius = 1, 1, width - 1, height - 1, 6
        points = [x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
                  x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
                  x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1]
        self.create_polygon(points, smooth=True, splinesteps=24, fill=fill,
                            outline=border, width=(2 if self._focused and not disabled else 1) * scale)
        text_width = self._font.measure(self._text) / scale
        content_width = text_width + (24 if self._icon else 0)
        x = (width - content_width) / 2
        if self._icon:
            self._draw_icon(self._icon, x, (height - 16) / 2,
                            foreground if primary or disabled else "#3978F6")
            x += 24
        self.create_text(x, height / 2, text=self._text, font=self._font,
                         fill=foreground, anchor="w")
        # Scale vector coordinates and text anchors, leaving font rasterization
        # to Tk's native DPI support. Canvas.scale does not change stroke widths.
        self.scale("all", 0, 0, scale, scale)

    def _draw_icon(self, icon, x, y, color):
        def line(*points, **extra):
            coords = [value + (x if index % 2 == 0 else y) for index, value in enumerate(points)]
            self.create_line(*coords, fill=color, width=1.55 * self._scale, capstyle="round", joinstyle="round", **extra)

        def rect(left, top, right, bottom):
            self.create_rectangle(x + left, y + top, x + right, y + bottom,
                                  outline=color, width=1.45 * self._scale)

        def oval(left, top, right, bottom):
            self.create_oval(x + left, y + top, x + right, y + bottom,
                             outline=color, width=1.45 * self._scale)

        if icon == "folder":
            line(1, 5, 1, 2.5, 6, 2.5, 8, 5, 15, 5, 15, 13.5, 1, 13.5, 1, 5)
            line(1.5, 6.5, 14.5, 6.5)
        elif icon in {"file", "log"}:
            line(3, 1, 9.5, 1, 13, 4.5, 13, 15, 3, 15, 3, 1)
            line(9, 1.5, 9, 5, 12.5, 5)
            line(5.5, 8, 10.5, 8)
            line(5.5, 11, 10.5, 11)
            if icon == "log":
                line(5.5, 5, 6.5, 5)
        elif icon == "play":
            line(4, 1.5, 13, 8, 4, 14.5, 4, 1.5)
        elif icon == "cancel":
            oval(1, 1, 15, 15)
            line(5.5, 5.5, 10.5, 10.5)
            line(10.5, 5.5, 5.5, 10.5)
        elif icon == "check":
            line(2, 8, 6, 12, 14, 4)
        elif icon == "select":
            rect(1.5, 1.5, 14.5, 14.5)
            line(4, 8, 7, 11, 12, 5)
        elif icon == "clear":
            rect(1.5, 1.5, 14.5, 14.5)
            line(5, 8, 11, 8)
        elif icon == "undo":
            line(5, 3, 1, 6.5, 5, 10)
            line(1.5, 6.5, 9.5, 6.5)
            self.create_arc(x + 5, y + 6.5, x + 15, y + 14.5,
                            start=270, extent=180, outline=color, width=1.55 * self._scale, style="arc")
            line(10, 14.5, 6, 14.5)
        elif icon == "complete":
            self.create_arc(x + 1.5, y + 1.5, x + 14.5, y + 14.5,
                            start=45, extent=290, outline=color, width=1.55 * self._scale, style="arc")
            line(14, 2, 14, 6, 10, 6)
            line(5.5, 8, 10.5, 8)
            line(8, 5.5, 8, 10.5)


"""Compact, keyboard-accessible repair surface for the small window mode."""

import ntpath
import tkinter as tk
from tkinter import font as tkfont

from display_support import pixels, ui_scale
from fluent_views import BACKGROUND, PRIMARY, TEXT, _rounded_points
from fluent_widgets import FluentButton


class _Tooltip:
    """A hover/focus hint that follows mode changes without stealing focus."""

    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self._pending = None
        self._window = None
        self._label = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<FocusIn>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<FocusOut>", self.hide, add="+")
        widget.bind("<ButtonPress-1>", self.hide, add="+")
        widget.bind("<Destroy>", self.hide, add="+")

    def set_text(self, text):
        self.text = text
        if self._label is not None:
            self._label.configure(text=text)

    def _schedule(self, event=None):
        self.hide()
        self._pending = self.widget.after(450, self._show)

    def _show(self):
        self._pending = None
        if not self.widget.winfo_exists() or not self.widget.winfo_viewable():
            return
        window = self._window = tk.Toplevel(self.widget)
        window.withdraw()
        window.overrideredirect(True)
        window.transient(self.widget.winfo_toplevel())
        window.configure(background="#DCE3EF")
        self._label = tk.Label(
            window, text=self.text, font=("Microsoft YaHei UI", 9),
            foreground=TEXT, background="#FFFFFF", padx=8, pady=4,
        )
        self._label.pack(padx=1, pady=1)
        window.update_idletasks()
        x = min(self.widget.winfo_rootx(),
                self.widget.winfo_screenwidth() - window.winfo_reqwidth() - 4)
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        if y + window.winfo_reqheight() > self.widget.winfo_screenheight():
            y = self.widget.winfo_rooty() - window.winfo_reqheight() - 4
        window.geometry(f"+{max(0, x)}+{max(0, y)}")
        window.deiconify()

    def hide(self, event=None):
        if self._pending is not None:
            self.widget.after_cancel(self._pending)
            self._pending = None
        if self._window is not None:
            self._window.destroy()
            self._window = None
            self._label = None


class _CompactButton(FluentButton):
    def __init__(self, parent, text, command, **options):
        super().__init__(parent, text, command, **options)
        self._font.configure(size=9)
        self._height = round(29 * self._scale)
        tk.Canvas.configure(self, height=self._height)
        self._set_width()

    def _draw_icon(self, icon, x, y, color):
        # FluentButton reserves 24 pixels for icon + gap. Icon-only controls
        # need to centre the actual 16-pixel icon, without that trailing gap.
        if not self._text:
            x += 4
        if icon != "name":
            return super()._draw_icon(icon, x, y, color)
        self.create_line(x + 3, y + 14, x + 8, y + 2, x + 13, y + 14,
                         fill=color, width=1.7 * self._scale,
                         capstyle="round", joinstyle="round")
        self.create_line(x + 5, y + 10, x + 11, y + 10,
                         fill=color, width=1.7 * self._scale, capstyle="round")


class _CompactDropZone(tk.Canvas):
    """Single native drop target; its illustration and text are canvas items."""

    def __init__(self, parent, command):
        self._scale = ui_scale(parent)
        self._font = tkfont.Font(parent, family="Microsoft YaHei UI", size=9)
        self._command = command
        self._source = ""
        self._enabled = True
        self._hovered = False
        self._focused = False
        super().__init__(parent, background=BACKGROUND, borderwidth=0,
                         highlightthickness=0, height=round(45 * self._scale),
                         width=1, takefocus=True, cursor="hand2")
        self.bind("<Configure>", self._draw)
        self.bind("<Enter>", lambda event: self._interaction(hovered=True))
        self.bind("<Leave>", lambda event: self._interaction(hovered=False))
        self.bind("<FocusIn>", lambda event: self._interaction(focused=True))
        self.bind("<FocusOut>", lambda event: self._interaction(focused=False))
        self.bind("<Button-1>", self._activate)
        self.bind("<Return>", self._activate)
        self.bind("<space>", self._activate)

    def set_source(self, source):
        self._source = str(source or "")
        self._draw()

    def set_enabled(self, enabled):
        self._enabled = bool(enabled)
        self.configure(takefocus=int(enabled), cursor="hand2" if enabled else "arrow")
        self._draw()

    def _activate(self, event=None):
        if self._enabled:
            self.focus_set()
            self._command()
        return "break"

    def _interaction(self, hovered=None, focused=None):
        if hovered is not None:
            self._hovered = hovered
        if focused is not None:
            self._focused = focused
        self._draw()

    def _elide(self, text, available):
        if self._font.measure(text) <= available:
            return text
        if self._font.measure("…") > available:
            return ""
        left, right = 0, len(text)
        while left < right:
            middle = (left + right + 1) // 2
            if self._font.measure(text[:middle] + "…") <= available:
                left = middle
            else:
                right = middle - 1
        return text[:left] + "…"

    def _draw(self, event=None):
        self.delete("all")
        scale = self._scale
        width = max(self.winfo_width(), 2) / scale
        height = max(self.winfo_height(), round(45 * scale)) / scale
        active = self._enabled and (self._hovered or self._focused)
        edge = PRIMARY if active else "#C5D6FC" if self._enabled else "#E1E6EF"
        color = PRIMARY if self._enabled else "#ABB5C6"
        self.create_polygon(*_rounded_points(1, 1, width - 1, height - 1, 7),
                            smooth=True, splinesteps=24,
                            fill="#F1F6FF" if active else "#F9FBFF",
                            outline=edge, width=(2 if self._focused and self._enabled else 1) * scale)
        x, y = 11, height / 2 - 8
        self.create_line(x, y + 15, x, y, x + 7, y, x + 10, y + 3,
                         x + 21, y + 3, x + 21, y + 15, x, y + 15,
                         fill=color, width=1.5 * scale, joinstyle="round")
        self.create_line(x + 1, y + 6, x + 20, y + 6, fill=color, width=1.5 * scale)
        name = ntpath.basename(self._source.rstrip("/\\")) or self._source
        title = name if self._source else "拖入文件或文件夹"
        title = self._elide(title, max(0, (width - 51) * scale))
        self.create_text(41, height / 2, text=title, anchor="w", font=self._font,
                         fill=TEXT if self._enabled else "#ABB5C6", tags="title")
        self.scale("all", 0, 0, scale, scale)


class CompactView(tk.Frame):
    """250 × 170 logical-pixel view; the controller owns scan/apply state.

    ``set_busy('idle')`` intentionally leaves confirmation disabled. The
    controller enables ``confirm_button`` only after validating its preview.
    Mode buttons report ``'content'`` or ``'names'`` to ``on_toggle``; the
    controller publishes the resulting values with ``set_modes``.
    """

    def __init__(self, parent, on_choose, on_toggle, on_confirm, on_cancel, on_back):
        super().__init__(parent, background=BACKGROUND, borderwidth=0)
        self._scale = ui_scale(self)
        p = lambda value: pixels(self._scale, value)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        top = tk.Frame(self, background=BACKGROUND)
        top.grid(row=0, column=0, sticky="ew", padx=p(8), pady=(p(6), p(4)))
        top.columnconfigure(1, weight=1)
        self.back_button = _CompactButton(top, "返回主界面", on_back)
        self.back_button.grid(row=0, column=0, sticky="w")
        self.content_button = _CompactButton(
            top, "", lambda: on_toggle("content"), icon="log", width=p(31))
        self.content_button.grid(row=0, column=2, padx=(p(4), p(4)))
        self.name_button = _CompactButton(
            top, "", lambda: on_toggle("names"), icon="name", width=p(31))
        self.name_button.grid(row=0, column=3)
        self._content_tooltip = _Tooltip(self.content_button, "")
        self._name_tooltip = _Tooltip(self.name_button, "")

        self.drop_zone = _CompactDropZone(self, on_choose)
        self.drop_zone.grid(row=1, column=0, sticky="ew", padx=p(8))
        self.status_var = tk.StringVar(self, "拖入文件或文件夹后自动检测")
        self._status_label = tk.Label(
            self, textvariable=self.status_var, font=("Microsoft YaHei UI", 9),
            background=BACKGROUND, foreground="#687A96", borderwidth=0,
            padx=0, pady=0, anchor="w", justify="left", wraplength=p(234),
        )
        self._status_label.grid(row=2, column=0, sticky="nsew", padx=p(8), pady=p(3))
        self.bind("<Configure>", self._resize, add="+")
        bottom = tk.Frame(self, background=BACKGROUND)
        bottom.grid(row=3, column=0, sticky="ew", padx=p(8), pady=(0, p(6)))
        bottom.columnconfigure((0, 1), weight=1, uniform="action")
        self.confirm_button = _CompactButton(
            bottom, "确认", on_confirm, variant="primary", state="disabled", width=p(80))
        self.confirm_button.grid(row=0, column=0, sticky="ew", padx=(0, p(3)))
        self.cancel_button = _CompactButton(bottom, "取消", on_cancel, width=p(80))
        self.cancel_button.grid(row=0, column=1, sticky="ew", padx=(p(3), 0))
        self.set_modes(True, True)
        self.set_busy("idle")

    def _resize(self, event):
        self._status_label.configure(wraplength=max(1, event.width - pixels(self._scale, 16)))

    def set_status(self, text, tone="ready"):
        self.status_var.set(str(text))
        colors = {"ready": "#687A96", "busy": PRIMARY, "success": "#25865F",
                  "warning": "#A66B16", "error": "#BD3C3C"}
        self._status_label.configure(foreground=colors.get(tone, colors["ready"]))

    def set_source(self, path):
        self.drop_zone.set_source(path)

    def set_modes(self, content, names):
        for button, tooltip, label, enabled in (
            (self.content_button, self._content_tooltip, "文件内容", content),
            (self.name_button, self._name_tooltip, "文件名", names),
        ):
            button.configure(variant="primary" if enabled else "default")
            tooltip.set_text(f"{label}：{'开启' if enabled else '关闭'}")

    def set_busy(self, state):
        if state not in {"idle", "scanning", "cancelling", "applying"}:
            raise ValueError(f"Unknown compact view state: {state}")
        self._content_tooltip.hide()
        self._name_tooltip.hide()
        modes = "normal" if state == "idle" else "disabled"
        self.content_button.configure(state=modes)
        self.name_button.configure(state=modes)
        self.confirm_button.configure(state="disabled")
        self.cancel_button.configure(state="disabled" if state in {"cancelling", "applying"} else "normal")
        self.back_button.configure(state="disabled" if state == "applying" else "normal")
        self.drop_zone.set_enabled(state == "idle")

    def hide_tooltips(self):
        """Close both hover hints before leaving or destroying compact mode."""
        self._content_tooltip.hide()
        self._name_tooltip.hide()

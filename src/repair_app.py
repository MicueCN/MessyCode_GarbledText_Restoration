"""Tk preview UI; native folder drops and scanning share the same workflow."""

import os
import queue
import threading
from dataclasses import replace
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk

from repair_engine import RepairItem, Scanner
from windows_drop import WindowsDropTarget
from fluent_widgets import FluentButton
from fluent_views import DropZone, EmptyState, RoundedCard
from display_support import enable_native_dpi, pixels, ui_scale
from app_config import APP_NAME
from compact_view import CompactView


class RepairApp:
    def __init__(self, root, apply_items, rollback, application_dir):
        self.root = root
        self.scale = ui_scale(root)
        self.px = lambda value: pixels(self.scale, value)
        self.apply_items = apply_items
        self.undo = rollback
        self.application_dir = application_dir
        self.scanner = None
        self.items = []
        self.partial_items = []
        self.busy = False
        self.operation = "idle"
        self.compact_mode = False
        self.compact_content = True
        self.compact_names = True
        self._job_id = 0
        self._return_after_scan = False
        self._clear_after_cancel = False
        self._close_after_apply = False
        self._closed = False
        self._last_errors = []
        self._compact_geometry = None
        self.preview_applied = False
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.drop_target = None
        self.path_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="full")
        self.recursive_var = tk.BooleanVar(value=False)
        self._scan_options = (self.mode_var.get(), self.recursive_var.get())
        self.status_var = tk.StringVar(value="就绪 · 选择文件或文件夹，开始检测后查看修复预览。")
        root.title(APP_NAME)
        width = min(self.px(1080), max(self.px(960), root.winfo_screenwidth() - self.px(100)))
        height = min(self.px(760), max(self.px(680), root.winfo_screenheight() - self.px(100)))
        root.geometry(f"{width}x{height}+{max(0, (root.winfo_screenwidth() - width) // 2)}+{max(0, (root.winfo_screenheight() - height) // 2 - self.px(20))}")
        root.minsize(min(self.px(1000), width), min(self.px(700), height))
        self._style()
        self._window_icon = tk.PhotoImage(width=32, height=32)
        self._window_icon.put("#3978F6", to=(6, 3, 26, 29))
        self._window_icon.put("#AAC8FF", to=(20, 3, 26, 9))
        self._window_icon.put("#FFFFFF", to=(11, 15, 22, 18))
        self._window_icon.put("#FFFFFF", to=(15, 11, 18, 23))
        root.iconphoto(True, self._window_icon)
        self._build()
        self.compact_view = CompactView(root, self.choose_source, self.toggle_compact_mode,
                                        self.compact_apply, self.compact_cancel, self.return_main)
        self.compact_view.set_modes(self.compact_content, self.compact_names)
        self.path_var.trace_add("write", self.path_changed)
        self.mode_var.trace_add("write", self.options_changed)
        self.recursive_var.trace_add("write", self.options_changed)
        root.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.drop_target = WindowsDropTarget(root, (self.drop_zone, self.compact_view.drop_zone), self.folder_dropped)
        except OSError as exc:
            self.status_var.set(f"拖拽未启用：{exc}。可使用“选择文件夹”。")
        self._poll_id = root.after(75, self.poll)

    def _style(self):
        p = self.px
        self.root.configure(background="#F5F7FB")
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(family="Microsoft YaHei UI", size=11)
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=("Microsoft YaHei UI", 10), background="#F5F7FB", foreground="#26354D")
        style.configure("TFrame", background="#F5F7FB")
        style.configure("TLabel", background="#F5F7FB")
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 22, "bold"), foreground="#1C2B43")
        style.configure("Muted.TLabel", foreground="#8591A5")
        style.configure("TEntry", padding=p((10, 8)), fieldbackground="#FFFFFF", bordercolor="#DCE3EF", lightcolor="#DCE3EF", darkcolor="#DCE3EF", foreground="#26354D", insertcolor="#3978F6")
        style.map("TEntry", bordercolor=[("focus", "#3978F6")], lightcolor=[("focus", "#3978F6")], darkcolor=[("focus", "#3978F6")])
        style.configure("TRadiobutton", padding=p((0, 5)), focuscolor="#F5F7FB", indicatorcolor="#FFFFFF")
        style.configure("TCheckbutton", padding=p((0, 5)), focuscolor="#F5F7FB", indicatorcolor="#FFFFFF")
        for control in ("TRadiobutton", "TCheckbutton"):
            style.configure(control, indicatorbackground="#FFFFFF", indicatorforeground="#3978F6", upperbordercolor="#C7D2E3", lowerbordercolor="#C7D2E3", indicatorsize=p(14), indicatormargin=p((0, 0, 7, 0)))
            style.map(control, indicatorbackground=[("disabled", "#EDF0F5"), ("selected", "#EAF1FF")], indicatorforeground=[("disabled", "#B5BFCE"), ("selected", "#3978F6")], upperbordercolor=[("selected", "#3978F6")], lowerbordercolor=[("selected", "#3978F6")], background=[("active", "#F5F7FB")], foreground=[("disabled", "#A4ADBC")])
        style.configure("Results.TNotebook", background="#FFFFFF", borderwidth=p(0), tabmargins=0, bordercolor="#FFFFFF", lightcolor="#FFFFFF", darkcolor="#FFFFFF")
        style.layout("Results.TNotebook.Tab", [])
        style.configure("Treeview", background="#FFFFFF", fieldbackground="#FFFFFF", borderwidth=p(0), rowheight=p(38), font=("Microsoft YaHei UI", 11), bordercolor="#FFFFFF", lightcolor="#FFFFFF", darkcolor="#FFFFFF")
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Treeview.Heading", background="#F4F7FC", foreground="#65738A", font=("Microsoft YaHei UI", 10), padding=p((10, 10)), relief="flat", borderwidth=p(0))
        style.map("Treeview.Heading", background=[("active", "#EDF2FC")])
        style.map("Treeview", background=[("selected", "#EAF1FF")], foreground=[("selected", "#245FC9")])
        style.configure("Horizontal.TProgressbar", troughcolor="#E9EEF7", background="#3978F6", borderwidth=p(0), thickness=p(3), bordercolor="#E9EEF7", lightcolor="#3978F6", darkcolor="#3978F6")
        style.configure("Vertical.TScrollbar", arrowsize=p(10), width=p(10), background="#D8E0EC", troughcolor="#FAFBFD", borderwidth=p(0))
        style.configure("Horizontal.TScrollbar", arrowsize=p(10), width=p(10), background="#D8E0EC", troughcolor="#FAFBFD", borderwidth=p(0))
        for direction, sticky in (("Vertical", "ns"), ("Horizontal", "we")):
            style.layout(f"{direction}.TScrollbar", [(f"{direction}.Scrollbar.trough", {"sticky": sticky, "children": [(f"{direction}.Scrollbar.thumb", {"expand": True, "sticky": "nswe"})]})])
            style.configure(f"{direction}.TScrollbar", bordercolor="#FAFBFD", lightcolor="#D8E0EC", darkcolor="#D8E0EC", gripcount=0)

    def _build(self):
        p = self.px
        self.main_frame = ttk.Frame(self.root)
        self.main_frame.pack(fill="both", expand=True)
        header = ttk.Frame(self.main_frame, padding=p((24, 15, 24, 8)))
        header.pack(fill="x")
        mark = tk.Canvas(header, width=p(54), height=p(54), bg="#F5F7FB", highlightthickness=p(0))
        mark.pack(side="left", padx=p((0, 14)))
        mark.create_oval(1, 1, 53, 53, fill="#EAF0FF", outline="")
        mark.create_rectangle(18, 13, 35, 40, fill="#3978F6", outline="")
        mark.create_polygon(29, 13, 35, 19, 29, 19, fill="#9CBEFF", outline="")
        mark.create_line(22, 26, 31, 26, fill="white", width=p(2))
        mark.create_line(26.5, 22, 26.5, 31, fill="white", width=p(2))
        mark.scale("all", 0, 0, self.scale, self.scale)
        titles = ttk.Frame(header)
        titles.pack(side="left")
        ttk.Label(titles, text="乱码修复", style="Title.TLabel").pack(anchor="w")
        ttk.Label(titles, text="快速修复文件名或内容中的乱码", style="Muted.TLabel").pack(anchor="w", pady=p((3, 0)))
        self.compact_button = FluentButton(header, text="以小窗口显示", icon="file", command=self.enter_compact)
        self.compact_button.pack(side="right")

        controls = ttk.Frame(self.main_frame, padding=p((26, 0, 24, 4)))
        controls.pack(fill="x")
        ttk.Label(controls, text="检测范围", font=("Microsoft YaHei UI", 10, "bold")).pack(side="left", padx=p((0, 22)))
        self.name_radio = ttk.Radiobutton(controls, text="仅文件名（快速）", variable=self.mode_var, value="names")
        self.name_radio.pack(side="left")
        self.full_radio = ttk.Radiobutton(controls, text="文件名 + 文本内容", variable=self.mode_var, value="full")
        self.full_radio.pack(side="left", padx=p((24, 26)))
        self.recursive_check = ttk.Checkbutton(controls, text="包含子文件夹", variable=self.recursive_var)
        self.recursive_check.pack(side="left")
        self.scope_controls = (self.name_radio, self.full_radio, self.recursive_check)

        self.drop_zone = DropZone(self.main_frame, command=self.choose_source)
        self.drop_zone.configure(height=p(88))
        self.drop_zone.pack(fill="x", padx=p(24), pady=p((2, 10)))
        # Keep both original drop receiver attributes for native-drop diagnostics.
        self.drop_label = self.drop_zone

        top = ttk.Frame(self.main_frame, padding=p((24, 0, 24, 0)))
        top.pack(fill="x")
        top.columnconfigure(0, weight=1)
        path_row = tk.Frame(top, bg="#FFFFFF", highlightbackground="#DCE3EF", highlightthickness=p(1))
        path_row.grid(row=0, column=0, columnspan=4, sticky="ew", pady=p((0, 8)))
        tk.Label(path_row, text="文件路径", bg="#FFFFFF", fg="#8A96AA", font=("Microsoft YaHei UI", 9), padx=p(12)).pack(side="left")
        self.path_entry = ttk.Entry(path_row, textvariable=self.path_var, style="Path.TEntry")
        ttk.Style(self.root).configure("Path.TEntry", background="#FFFFFF", fieldbackground="#FFFFFF", borderwidth=p(0), relief="flat", padding=p((4, 9)))
        ttk.Style(self.root).layout("Path.TEntry", [("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})])
        self.path_entry.pack(fill="x", expand=True, side="left")
        self.path_entry.bind("<Return>", lambda event: self.scan())
        self.path_entry.bind("<FocusIn>", lambda event: path_row.configure(highlightbackground="#3978F6"))
        self.path_entry.bind("<FocusOut>", lambda event: path_row.configure(highlightbackground="#DCE3EF"))
        self.choose_button = FluentButton(top, text="选择文件夹", icon="folder", command=self.choose)
        self.choose_button.grid(row=1, column=0, sticky="w")
        self.file_button = FluentButton(top, text="选择文件", icon="file", command=self.choose_file)
        self.file_button.grid(row=1, column=1, padx=p((10, 0)))
        self.cancel_button = FluentButton(top, text="取消检测", icon="cancel", command=self.cancel.set, state="disabled")
        self.cancel_button.grid(row=1, column=2, padx=p((10, 0)))
        self.scan_button = FluentButton(top, text="开始检测", icon="play", command=self.scan, variant="primary")
        self.scan_button.grid(row=1, column=3, padx=p((10, 0)))

        scan_status = ttk.Frame(self.main_frame, padding=p((25, 4, 25, 5)))
        scan_status.pack(fill="x")
        self.scan_summary = tk.StringVar(value="等待检测")
        ttk.Label(scan_status, textvariable=self.scan_summary, style="Muted.TLabel", font=("Microsoft YaHei UI", 9)).pack(side="right", padx=p((14, 0)))
        progress_track = tk.Frame(scan_status, height=p(3), bg="#E9EEF7")
        progress_track.pack(side="left", fill="x", expand=True, pady=p(7))
        progress_track.pack_propagate(False)
        self.progress = ttk.Progressbar(progress_track, mode="determinate")
        self.progress.place(x=0, y=0, relwidth=1, height=p(3))

        footer = ttk.Frame(self.main_frame, padding=p((24, 9, 24, 10)))
        footer.pack(side="bottom", fill="x")
        actions = ttk.Frame(footer)
        actions.pack(fill="x")
        self.select_button = FluentButton(actions, text="全选", icon="select", command=lambda: self.select_all(True), state="disabled")
        self.select_button.grid(row=0, column=0)
        self.deselect_button = FluentButton(actions, text="全不选", icon="clear", command=lambda: self.select_all(False), state="disabled")
        self.deselect_button.grid(row=0, column=1, padx=p(10))
        self.complete_button = FluentButton(actions, text="补全部分名称", icon="complete", command=self.complete_partial, state="disabled")
        self.complete_button.grid(row=0, column=2)
        actions.columnconfigure(3, weight=1)
        self.undo_button = FluentButton(actions, text="撤销上次修复", icon="undo", command=self.rollback)
        self.undo_button.grid(row=0, column=4)
        self.log_button = FluentButton(actions, text="查看日志", icon="log", command=self.open_logs)
        self.log_button.grid(row=0, column=5, padx=p(10))
        self.apply_button = FluentButton(actions, text="确定修复", icon="check", command=self.apply, state="disabled", variant="primary")
        self.apply_button.grid(row=0, column=6)
        bottom = ttk.Frame(footer, padding=p((0, 7, 0, 0)))
        bottom.pack(fill="x")
        bottom.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(bottom, textvariable=self.status_var, style="Muted.TLabel", font=("Microsoft YaHei UI", 9), anchor="w")
        self.status_label.grid(row=0, column=0, sticky="ew")
        ttk.Label(bottom, text="单击勾选 · 双击编辑名称", style="Muted.TLabel", font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, padx=p((16, 0)))

        self.results_card = RoundedCard(self.main_frame, background="#F5F7FB", highlightthickness=p(0))
        self.results_card.pack(fill="both", expand=True, padx=p(24), pady=p((0, 0)))
        body = self.results_card.body
        tabbar = tk.Frame(body, bg="#FFFFFF")
        tabbar.pack(fill="x", padx=p(4), pady=p((0, 0)))
        self.result_tabs = []
        for index, (title, color, symbol) in enumerate((("可修复", "#249B71", "✓"), ("部分可恢复", "#E89A31", "!"), ("无法识别", "#DF6269", "×"))):
            tab = tk.Frame(tabbar, bg="#FFFFFF", takefocus=True, cursor="hand2", highlightthickness=p(1), highlightbackground="#FFFFFF", highlightcolor="#AAC5FF")
            tab.pack(side="left", padx=p((0, 16)))
            row = tk.Frame(tab, bg="#FFFFFF", padx=p(10), pady=p(9))
            row.pack()
            tk.Label(row, text=symbol, bg="#FFFFFF", fg=color, font=("Segoe UI Symbol", 12, "bold")).pack(side="left", padx=p((0, 7)))
            tk.Label(row, text=title, bg="#FFFFFF", fg="#65738A", font=("Microsoft YaHei UI", 10)).pack(side="left")
            count = tk.Label(row, text="0", bg="#F0F3F8", fg="#8190A5", font=("Segoe UI", 9, "bold"), padx=p(7), pady=p(1))
            count.pack(side="left", padx=p((8, 0)))
            line = tk.Frame(tab, bg="#FFFFFF", height=p(3))
            line.pack(fill="x")
            for widget in (tab, row, *row.winfo_children()):
                widget.bind("<Button-1>", lambda event, selected=index: self.notebook.select(selected))
            tab.bind("<Return>", lambda event, selected=index: self.notebook.select(selected))
            tab.bind("<space>", lambda event, selected=index: self.notebook.select(selected))
            tab.bind("<Right>", lambda event, selected=index: self._navigate_tab((selected + 1) % 3))
            tab.bind("<Left>", lambda event, selected=index: self._navigate_tab((selected - 1) % 3))
            self.result_tabs.append((tab, row, count, line))
        self.selection_var = tk.StringVar(value="尚未检测")
        tk.Label(tabbar, textvariable=self.selection_var, bg="#FFFFFF", fg="#8A96AA", font=("Microsoft YaHei UI", 9), padx=p(12)).pack(side="right")
        tk.Frame(body, bg="#EDF1F7", height=p(1)).pack(fill="x", padx=p(2))
        self.notebook = ttk.Notebook(body, style="Results.TNotebook", takefocus=False)
        self.empty_states = []
        self.fix_tree = self._tree_tab("可修复", False)
        self.partial_tree = self._tree_tab("部分可恢复", True, partial=True)
        self.bad_tree = self._tree_tab("无法识别", True)
        self.notebook.pack(fill="both", expand=True, padx=p(1), pady=p((0, 2)))
        self.notebook.bind("<<NotebookTabChanged>>", self._refresh_tabs)
        self.fix_tree.bind("<Button-1>", self.toggle)
        self.fix_tree.bind("<space>", self.toggle_selected)
        self.fix_tree.bind("<Double-1>", self.edit_name)
        self.partial_tree.bind("<Double-1>", lambda event: self.complete_partial())
        self._refresh_tabs()
        self._refresh_empty_states()
        self.root.bind("<Configure>", self._resize_status, add="+")

    def _resize_status(self, event):
        if event.widget is self.root:
            # Keep long paths from changing the minimum width of the window.
            self.status_label.configure(wraplength=max(self.px(420), event.width - self.px(270)))

    def _navigate_tab(self, index):
        self.notebook.select(index)
        self.result_tabs[index][0].focus_set()
        return "break"

    def _refresh_tabs(self, event=None):
        current = self.notebook.index(self.notebook.select())
        for index, (tab, row, count, line) in enumerate(self.result_tabs):
            active = index == current
            line.configure(bg="#3978F6" if active else "#FFFFFF")
            row.winfo_children()[1].configure(fg="#3978F6" if active else "#65738A")
            count.configure(bg="#EAF1FF" if active else "#F0F3F8", fg="#3978F6" if active else "#8190A5")
        self._refresh_empty_states()

    def _refresh_empty_states(self):
        for index, (tree, empty) in enumerate(zip((self.fix_tree, self.partial_tree, self.bad_tree), self.empty_states)):
            if tree.get_children():
                empty.place_forget()
                continue
            if self.busy:
                title, description = "正在检测文件", "正在分析文件名与文本内容，请稍候…"
            elif self.scanner is None:
                title, description = "暂无检测结果", "请选择文件或文件夹，然后开始检测"
            else:
                title = ("没有待修复项", "没有部分可恢复项", "没有无法识别项")[index]
                description = ("当前检测范围内未发现需要自动修复的项目", "需要手动补全名称的文件将在这里显示", "当前检测范围内没有无法识别的项目")[index]
            empty.set_message(title, description)
            self._position_empty_state(tree, empty)

    def _position_empty_state(self, tree, empty):
        if tree.get_children():
            return
        # Keep the instructions visible when a short window leaves less room
        # for the decorative illustration below the column headings.
        if tree.winfo_height() < self.px(220):
            empty.illustration.pack_forget()
        elif not empty.illustration.winfo_manager():
            empty.illustration.pack(before=empty.title_label)
        header = self.px(40)
        empty.place(relx=0.5, y=header + max(0, tree.winfo_height() - header) // 2,
                    anchor="center", relwidth=0.9)

    def _refresh_result_counts(self):
        counts = [len(tree.get_children()) for tree in (self.fix_tree, self.partial_tree, self.bad_tree)]
        for index, count in enumerate(counts):
            self.result_tabs[index][2].configure(text=str(count))
        self._refresh_empty_states()

    def _refresh_actions(self):
        selected = sum(item.selected for item in self.items)
        available = bool(self.items) and not self.busy and not self.preview_applied
        self.apply_button.configure(state="normal" if available and selected else "disabled")
        self.select_button.configure(state="normal" if available else "disabled")
        self.deselect_button.configure(state="normal" if available else "disabled")
        partial = bool(self.partial_tree.get_children()) and not self.busy and not self.preview_applied
        self.complete_button.configure(state="normal" if partial else "disabled")
        if self.preview_applied:
            text = "操作已完成 · 请重新检测"
        elif self.busy:
            text = "正在修复…" if self.operation == "applying" else "正在检测…"
        elif self.scanner:
            text = f"已勾选 {selected} / {len(self.items)} 项"
        else:
            text = "尚未检测"
        self.selection_var.set(text)
        if hasattr(self, "compact_view"):
            self.compact_view.set_busy(self.operation)
            self.compact_view.confirm_button.configure(state="normal" if available and selected else "disabled")

    def _tree_tab(self, title, readonly, partial=False):
        p = self.px
        frame = tk.Frame(self.notebook, bg="#FFFFFF")
        columns = ("path", "prefix", "suggestion", "reason") if partial else (("path", "reason") if readonly else ("select", "kind", "old", "new", "pair", "reason"))
        tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        headings = {
            "select": ("选择", 50), "kind": ("类型", 76), "old": ("原文件 / 路径", 270),
            "new": ("修复结果", 235), "pair": ("依据 / 编码", 155),
            "path": ("文件（只读）", 490), "reason": ("说明", 280),
            "prefix": ("可恢复前缀（建议）", 160), "suggestion": ("缺失位置提示", 240),
        }
        if partial:
            headings["path"] = ("原文件（只读）", 350)
        for col in columns:
            label, width = headings[col]
            tree.heading(col, text=label)
            tree.column(col, width=p(width), minwidth=p(45), anchor="center" if col in {"select", "kind"} else "w", stretch=col in {"old", "new", "path", "reason"})
        tree.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        xscroll.grid(row=1, column=0, sticky="ew")
        def update_scrollbar(scrollbar, first, last):
            scrollbar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                scrollbar.grid_remove()
            else:
                scrollbar.grid()
        tree.configure(yscrollcommand=lambda first, last: update_scrollbar(yscroll, first, last),
                       xscrollcommand=lambda first, last: update_scrollbar(xscroll, first, last))
        tree.tag_configure("even", background="#FFFFFF")
        tree.tag_configure("odd", background="#F9FBFE")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.notebook.add(frame, text=title)
        empty = EmptyState(tree)
        self.empty_states.append(empty)
        tree.bind("<Configure>", lambda event: self._position_empty_state(tree, empty))
        return tree

    def enter_compact(self):
        if self.busy or self.compact_mode:
            return
        self._main_state = self.root.state()
        if self._main_state == "zoomed":
            self.root.state("normal")
        self.root.update_idletasks()
        self._main_geometry = self.root.geometry()
        self._main_minsize = self.root.minsize()
        self._main_resizable = self.root.resizable()
        self.compact_mode = True
        self.main_frame.pack_forget()
        self.compact_view.pack(fill="both", expand=True)
        # 250 x 170 layout pixels produce a roughly 500 x 400 outer window
        # on the user's 200% display, including the native title bar/borders.
        width, height = self.px(250), self.px(170)
        x = max(0, min(self.root.winfo_x(), self.root.winfo_screenwidth() - width - self.px(12)))
        y = max(0, min(self.root.winfo_y(), self.root.winfo_screenheight() - height - self.px(40)))
        self.root.minsize(width, height)
        self.root.resizable(False, False)
        self.root.geometry(self._compact_geometry or f"{width}x{height}+{x}+{y}")
        self._refresh_drop_target()
        self.compact_view.set_source(self.path_var.get())
        self.clear_preview()
        raw = self.path_var.get().strip()
        if raw and Path(raw).exists():
            self.scan()
        else:
            self.compact_view.set_status("等待拖入")

    def return_main(self):
        if not self.compact_mode or self.operation == "applying":
            return
        if self.busy:
            self._return_after_scan = True
            self.cancel.set()
            self.operation = "cancelling"
            self.compact_view.set_status("正在停止检测…")
            self._refresh_actions()
            return
        self._compact_geometry = self.root.geometry()
        self.compact_view.hide_tooltips()
        self.compact_view.pack_forget()
        self.compact_mode = False
        self.root.minsize(*self._main_minsize)
        self.root.resizable(*self._main_resizable)
        self.root.geometry(self._main_geometry)
        self.main_frame.pack(fill="both", expand=True)
        if self._main_state == "zoomed":
            self.root.state("zoomed")
        self._refresh_drop_target()
        self.clear_preview()
        raw = self.path_var.get().strip()
        if raw and Path(raw).exists():
            self.scan()
        elif self._last_errors:
            self.status_var.set("；".join(self._last_errors))

    def toggle_compact_mode(self, kind):
        if self.busy:
            return
        if kind == "content":
            if not self.compact_names:
                return
            self.compact_content = not self.compact_content
        elif kind == "names":
            if not self.compact_content:
                return
            self.compact_names = not self.compact_names
        else:
            return
        self.compact_view.set_modes(self.compact_content, self.compact_names)
        self.clear_preview()
        if self.path_var.get().strip():
            self.scan()

    def _refresh_drop_target(self):
        if self.drop_target:
            try:
                self.drop_target.refresh((self.drop_zone, self.compact_view.drop_zone))
            except OSError as exc:
                self.drop_target = None
                self._last_errors = [f"拖拽未启用：{exc}。可点击拖放区选择文件。"]
                self.status_var.set(self._last_errors[0])

    def compact_cancel(self):
        if self.operation == "applying":
            return
        if self.busy:
            self._clear_after_cancel = True
            self.cancel.set()
            self.operation = "cancelling"
            self.compact_view.set_status("正在取消…")
            self._refresh_actions()
            return
        self.path_var.set("")
        self.clear_preview()
        self._last_errors = []
        self.compact_view.set_source("")
        self.compact_view.set_status("等待拖入")

    def _set_work_controls(self):
        state = "disabled" if self.busy else "normal"
        for control in (self.choose_button, self.file_button, self.path_entry,
                        self.scan_button, self.undo_button, self.compact_button, *self.scope_controls):
            control.configure(state=state)
        self.cancel_button.configure(state="normal" if self.operation == "scanning" else "disabled")
        self._refresh_actions()

    def _compact_scan_status(self):
        if not self.compact_mode or self.scanner is None:
            return
        count = sum(item.selected for item in self.items)
        other = len(self.partial_items) + len(self.scanner.unrecognized)
        if count:
            text = f"检测成功 · 可转换 {count} 项"
            if other:
                text = f"部分可转换 {count} 项，其余请返回主界面查看详情"
            self.compact_view.set_status(text, "success" if not other else "warning")
        elif other:
            self.compact_view.set_status("无法转换，请返回主界面查看详情", "error")
        else:
            self.compact_view.set_status("检测成功 · 无需转换", "ready")

    def choose_source(self):
        if self.busy:
            return
        menu = tk.Menu(self.root, tearoff=False, bg="#FFFFFF", fg="#26354D", activebackground="#EAF1FF", activeforeground="#3978F6", font=("Microsoft YaHei UI", 10), relief="flat", borderwidth=1)
        menu.add_command(label="选择文件…", command=self.choose_file)
        menu.add_command(label="选择文件夹…", command=self.choose)
        try:
            zone = self.compact_view.drop_zone if self.compact_mode else self.drop_zone
            menu.tk_popup(zone.winfo_rootx() + zone.winfo_width() // 2 - self.px(70), zone.winfo_rooty() + zone.winfo_height())
        finally:
            menu.grab_release()

    def folder_dropped(self, paths):
        if self.busy:
            self.status_var.set("正在检测，请等待完成或点击“取消检测”后再拖入。")
            return
        if len(paths) != 1:
            self.status_var.set("每次请拖入一个文件或文件夹。当前预览保留。")
            if getattr(self, "compact_mode", False):
                self.compact_view.set_status("每次请拖入一个文件或文件夹", "warning")
            return
        path = Path(paths[0])
        if not path.is_file() and not path.is_dir():
            self.status_var.set("拖入的路径不存在或不可读取。当前预览保留。")
            if getattr(self, "compact_mode", False):
                self.path_var.set(str(path))
                self._last_errors = [f"拖入的路径不存在或不可读取：{path}"]
                self.compact_view.set_status("无法转换，请返回主界面查看详情", "error")
            return
        self._last_errors = []
        self.path_var.set(str(path))
        kind = "文件" if path.is_file() else "文件夹"
        self.status_var.set(f"已选择{kind}：{path}。点击“开始检测”后生成预览。")
        if getattr(self, "compact_mode", False):
            self.compact_view.set_source(str(path))
            self.scan()

    def clear_preview(self):
        self.items = []
        self.partial_items = []
        self.scanner = None
        self.preview_applied = False
        for tree in (self.fix_tree, self.partial_tree, self.bad_tree):
            children = tree.get_children()
            if children:
                tree.delete(*children)
        self.notebook.tab(0, text="可修复")
        self.notebook.tab(1, text="部分可恢复")
        self.notebook.tab(2, text="无法识别")
        self.apply_button.configure(state="disabled")
        self.complete_button.configure(state="disabled")
        self.progress.configure(value=0)
        self.scan_summary.set("等待检测")
        self._refresh_result_counts()
        self._refresh_actions()

    def path_changed(self, *args):
        if not self.busy:
            self.clear_preview()
            raw = self.path_var.get().strip().strip('"')
            path = Path(raw) if raw else None
            if path and path.exists():
                kind = "文件" if path.is_file() else "文件夹"
                self.drop_zone.set_status(f"已选择{kind}，可以开始检测", path.name or str(path))
            else:
                self.drop_zone.set_status("拖入文件或文件夹到此处", "支持拖放文件或文件夹，也可点击选择")
            self.status_var.set("路径已更新，点击“开始检测”生成预览。")
            self.compact_view.set_source(raw)

    def options_changed(self, *args):
        options = (self.mode_var.get(), self.recursive_var.get())
        if options == self._scan_options:
            return
        self._scan_options = options
        if not self.busy:
            self.clear_preview()
            self.drop_zone.set_status("检测范围已更新", "点击“开始检测”，查看当前范围的修复预览")
            self.status_var.set("检测范围已更新，请重新检测。")

    def choose(self):
        if self.busy:
            return
        path = filedialog.askdirectory(parent=self.root, title="选择待修复文件夹")
        if path:
            self.folder_dropped((path,))

    def choose_file(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(parent=self.root, title="选择待修复文件")
        if path:
            self.folder_dropped((path,))

    def scan(self):
        if self.busy:
            return
        raw = self.path_var.get().strip().strip('"')
        if not raw or not (Path(raw).is_file() or Path(raw).is_dir()):
            if self.compact_mode:
                self.compact_view.set_status("无法转换，请返回主界面查看详情", "error")
                self._last_errors = [f"路径不存在或不可读取：{raw}"]
            else:
                messagebox.showerror("路径错误", "请选择或拖入有效文件或文件夹。", parent=self.root)
            return
        self.path_var.set(raw)
        self.clear_preview()
        self.busy = True
        self.operation = "scanning"
        self._job_id += 1
        job_id = self._job_id
        self.cancel.clear()
        self._set_work_controls()
        self.status_var.set("正在收集文件与名称引用……")
        self.progress.configure(value=0)
        self.scan_summary.set("正在检测…")
        self.drop_zone.set_status("正在检测文件，请稍候", "正在收集文件与名称引用…", tone="busy")
        if self.compact_mode:
            self.compact_view.set_status("正在检测…")
        self._refresh_empty_states()
        recursive = self.recursive_var.get()
        full = self.compact_content if self.compact_mode else self.mode_var.get() == "full"
        scan_names = self.compact_names if self.compact_mode else True

        def work():
            try:
                scanner = Scanner(Path(raw), recursive=recursive, full=full, scan_names=scan_names)
                scanner.scan(progress=lambda done, total, current: self.events.put((job_id, "progress", done, total, current)), cancel=self.cancel)
                self.events.put((job_id, "done", scanner))
            except InterruptedError:
                self.events.put((job_id, "cancelled"))
            except Exception as exc:
                self.events.put((job_id, "error", str(exc)))
        threading.Thread(target=work, daemon=True, name="folder-scan").start()

    def poll(self):
        if self._closed:
            return
        latest_progress = None
        try:
            if self.drop_target:
                self.drop_target.process_pending()
            for _ in range(128):
                event = self.events.get_nowait()
                job_id, kind, *payload = event
                if job_id != self._job_id:
                    continue
                if kind == "progress":
                    latest_progress = event
                elif kind == "applied":
                    self._finish_apply(*payload)
                    if self._closed:
                        return
                else:
                    self.busy = False
                    self.operation = "idle"
                    # Cancellation wins even if the worker queued its result
                    # immediately before the click reached the Tk event loop.
                    if self.cancel.is_set():
                        kind = "cancelled"
                    if kind == "done":
                        self.show_scan(payload[0])
                        self._compact_scan_status()
                    elif kind == "cancelled":
                        self.status_var.set("检测已取消，未修改任何文件。")
                        self.scan_summary.set("检测已取消")
                        self.drop_zone.set_status("检测已取消", "可以重新开始检测，文件未被修改")
                        if self.compact_mode:
                            self.compact_view.set_status("检测已取消")
                    else:
                        self._last_errors = [f"检测失败：{payload[0]}"]
                        self.status_var.set(self._last_errors[0])
                        self.scan_summary.set("检测失败")
                        self.drop_zone.set_status("检测未完成", "请检查文件路径后重试")
                        if self.compact_mode:
                            self.compact_view.set_status("无法转换，请返回主界面查看详情", "error")
                    self._set_work_controls()
                    self._refresh_empty_states()
                    if self._clear_after_cancel:
                        self._clear_after_cancel = False
                        self.compact_cancel()
                    if self._return_after_scan:
                        self._return_after_scan = False
                        self.return_main()
        except queue.Empty:
            pass
        if latest_progress and self.operation == "scanning" and latest_progress[0] == self._job_id:
            _, _, done, total, current = latest_progress
            self.progress.configure(maximum=max(total, 1), value=done)
            self.scan_summary.set(f"正在检测 {done} / {total}")
            self.status_var.set(f"检测中 {done}/{total}：{current}")
            if self.compact_mode:
                self.compact_view.set_status(f"正在检测 {done} / {total}")
        self._poll_id = self.root.after(75, self.poll)

    def show_scan(self, scanner):
        for error in self._last_errors:
            scanner.unrecognized.append((str(scanner.target), error))
        self._last_errors = []
        self.scanner = scanner
        self.items = scanner.fixable
        self.partial_items = list(getattr(scanner, "partial", []))
        for index, item in enumerate(self.items):
            old = str(Path(item.path).relative_to(scanner.root))
            new = Path(item.new_path).name
            self.fix_tree.insert("", "end", iid=str(index), tags=("odd" if index % 2 else "even",), values=("☑" if item.selected else "☐", "文件名" if item.kind == "name" else "内容", old, new, item.pair, item.reason))
        for index, (path, reason) in enumerate(scanner.unrecognized):
            self.bad_tree.insert("", "end", tags=("odd" if index % 2 else "even",), values=(str(Path(path).relative_to(scanner.root)), reason))
        for index, item in enumerate(self.partial_items):
            self.partial_tree.insert("", "end", iid=str(index), tags=("odd" if index % 2 else "even",), values=(str(Path(item.path).relative_to(scanner.root)), item.prefix, item.suggested_name, item.reason))
        self.notebook.tab(0, text=f"可修复 ({len(self.items)})")
        self.notebook.tab(1, text=f"部分可恢复 ({len(self.partial_items)})")
        self.notebook.tab(2, text=f"无法识别 ({len(scanner.unrecognized)})")
        self.progress.configure(maximum=1, value=1)
        self.apply_button.configure(state="normal" if self.items else "disabled")
        self.complete_button.configure(state="normal" if self.partial_items else "disabled")
        self.scan_summary.set(f"检测完成 · {len(scanner.files)} 个文件")
        self.drop_zone.set_status("检测完成", f"已扫描 {len(scanner.files)} 个文件 · 可修复 {len(self.items)} 项 · 部分可恢复 {len(self.partial_items)} 项 · 无法识别 {len(scanner.unrecognized)} 项", tone="success")
        self._refresh_result_counts()
        self._refresh_actions()
        note = ""
        if not getattr(scanner, "single_file", False) and not scanner.recursive and scanner.root.is_dir() and any(p.is_dir() for p in scanner.root.iterdir()):
            note = " 子目录未扫描；需要时勾选“包含子文件夹”再检测。"
        self.status_var.set(f"已扫描 {len(scanner.files)} 个文件：可修复 {len(self.items)} 项，部分可恢复 {len(self.partial_items)} 项，无法识别 {len(scanner.unrecognized)} 项。预览未修改文件。{note}")

    def complete_partial(self):
        if self.busy or self.preview_applied or not self.partial_items:
            return
        selection = self.partial_tree.selection()
        if not selection:
            self.notebook.select(1)
            self.status_var.set("请先选择“部分可恢复”中的一项，再补全文件名。缺失标记不会自动应用。")
            return
        iid = selection[0]
        partial = self.partial_items[int(iid)]
        name = simpledialog.askstring("手动补全名称", f"前缀建议：{partial.prefix}\n请自行补全缺失部分（保留扩展名）：", initialvalue=partial.suggested_name, parent=self.root)
        if name is None:
            return
        if not name or name in {".", ".."} or name.endswith((".", " ")) or any(c in '<>:"/\\|?*�' or ord(c) < 32 for c in name) or "[乱码部分]" in name:
            messagebox.showerror("名称未补全", "请补全缺失字符，并去掉缺失标记或非法字符。", parent=self.root)
            return
        source = Path(partial.path)
        destination = source.with_name(name)
        if destination == source or destination.exists() or any(item.new_path == str(destination) for item in self.items):
            messagebox.showerror("名称冲突", "该名称已存在或已被其他修复项使用。", parent=self.root)
            return
        index = len(self.items)
        item = RepairItem("name", str(source), str(destination), "手动补全", "用户手动指定缺失字符；确认后原地改名")
        self.items.append(item)
        self.fix_tree.insert("", "end", iid=str(index), values=("☑", "文件名", str(source.relative_to(self.scanner.root)), name, item.pair, item.reason))
        for row, existing in enumerate(self.items):
            if existing.kind == "content" and existing.path == str(source):
                existing.new_path = str(destination)
                self.fix_tree.set(str(row), "new", Path(existing.new_path).name)
        self.partial_tree.delete(iid)
        # Keep ids stable while users complete the remaining independent rows.
        remaining = len(self.partial_tree.get_children())
        self.notebook.tab(0, text=f"可修复 ({len(self.items)})")
        self.notebook.tab(1, text=f"部分可恢复 ({remaining})")
        self.complete_button.configure(state="normal" if remaining else "disabled")
        self.apply_button.configure(state="normal")
        self.notebook.select(0)
        self.fix_tree.selection_set(str(index))
        self.fix_tree.see(str(index))
        self._refresh_result_counts()
        self._refresh_actions()
        self.status_var.set("已将手动补全的名称加入“可修复”预览；点击“确定修复”后才会改动文件。")

    def toggle(self, event):
        if self.busy or self.preview_applied:
            return
        iid = self.fix_tree.identify_row(event.y)
        if iid and self.fix_tree.identify_column(event.x) == "#1":
            item = self.items[int(iid)]
            item.selected = not item.selected
            self.fix_tree.set(iid, "select", "☑" if item.selected else "☐")
            self._refresh_content_destinations()

    def toggle_selected(self, event):
        if self.busy or self.preview_applied:
            return "break"
        for iid in self.fix_tree.selection():
            item = self.items[int(iid)]
            item.selected = not item.selected
            self.fix_tree.set(iid, "select", "☑" if item.selected else "☐")
        self._refresh_content_destinations()
        return "break"

    def select_all(self, selected):
        if self.busy or self.preview_applied:
            return
        for index, item in enumerate(self.items):
            item.selected = selected
            self.fix_tree.set(str(index), "select", "☑" if selected else "☐")
        self._refresh_content_destinations()

    def _refresh_content_destinations(self):
        names = {item.path: item.new_path for item in self.items if item.kind == "name" and item.selected}
        for row, item in enumerate(self.items):
            if item.kind == "content":
                item.new_path = names.get(item.path, item.path)
                self.fix_tree.set(str(row), "new", Path(item.new_path).name)
        self._refresh_actions()

    def edit_name(self, event):
        if self.busy or self.preview_applied:
            return
        iid = self.fix_tree.identify_row(event.y)
        if not iid or self.fix_tree.identify_column(event.x) != "#4":
            return
        item = self.items[int(iid)]
        if item.kind != "name":
            return
        name = simpledialog.askstring("编辑修复结果", "请输入新文件名（包含扩展名）：", initialvalue=Path(item.new_path).name, parent=self.root)
        if name is None:
            return
        if not name or name in {".", ".."} or name.endswith((".", " ")) or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name):
            messagebox.showerror("文件名无效", "请输入不含路径分隔符或非法字符的文件名。", parent=self.root)
            return
        item.new_path = str(Path(item.path).with_name(name))
        item.pair = "手动编辑"
        self.fix_tree.set(iid, "new", name)
        self.fix_tree.set(iid, "pair", item.pair)
        self._refresh_content_destinations()

    def apply(self):
        if self.compact_mode:
            return self.compact_apply()
        selected = [item for item in self.items if item.selected]
        if self.busy or self.preview_applied or not selected:
            return
        if not messagebox.askyesno("确认修复", f"执行已勾选的 {len(selected)} 项修复？\n文件原地改名；文本将覆盖原文件，原件先移入回收站。", parent=self.root):
            return
        ok, bad, errors = self.apply_items(selected)
        self.preview_applied = True
        self._refresh_actions()
        self.drop_zone.set_status("修复操作已完成", f"成功 {ok} 项 · 失败 {bad} 项 · 可重新检测确认结果", tone="success")
        self.status_var.set(f"修复完成：成功 {ok}，失败 {bad}。日志：{self.application_dir / 'logs'}")
        if errors:
            messagebox.showwarning("部分失败", "\n".join(errors[:8]), parent=self.root)

    def compact_apply(self):
        if not self.compact_mode or self.busy or self.preview_applied:
            return
        selected = [replace(item) for item in self.items if item.selected]
        if not selected:
            return
        source_path = self.path_var.get()
        self.busy = True
        self.operation = "applying"
        self._job_id += 1
        job_id = self._job_id
        self.compact_view.hide_tooltips()
        self.compact_view.set_status("正在修复…")
        self._set_work_controls()

        def work():
            try:
                result = self.apply_items(selected)
            except Exception as exc:
                result = (0, len(selected), [str(exc)])
            self.events.put((job_id, "applied", result, selected, source_path))

        # A write must finish before process exit. Only the Tk thread renders
        # results; the worker never reads a Tk variable or calls a widget.
        self._apply_worker = threading.Thread(target=work, daemon=False, name="compact-repair")
        self._apply_worker.start()

    def _finish_apply(self, result, selected, source_path):
        ok, bad, errors = result
        self.busy = False
        self.operation = "idle"
        self.preview_applied = True
        self._last_errors = list(errors)
        if bad and not self._last_errors:
            self._last_errors = [f"本次修复成功 {ok} 项，失败 {bad} 项。请查看日志。"]
        effective_path = source_path
        for item in selected:
            if (item.kind == "name" and item.path == source_path
                    and not Path(source_path).exists() and Path(item.new_path).exists()):
                effective_path = item.new_path
                break
        # Avoid the path trace clearing the operation's finished result.
        if effective_path != self.path_var.get():
            self.busy = True
            self.path_var.set(effective_path)
            self.busy = False
        self.compact_view.set_source(effective_path)
        self.drop_zone.set_status("修复操作已完成", f"成功 {ok} 项 · 失败 {bad} 项 · 可重新检测确认结果", tone="success")
        self.status_var.set(f"修复完成：成功 {ok}，失败 {bad}。日志：{self.application_dir / 'logs'}")
        message = f"修复完成 · 成功 {ok} 项 · 失败 {bad} 项"
        if bad:
            message += "，请返回主界面查看详情"
        self.compact_view.set_status(message, "warning" if bad else "success")
        self._set_work_controls()
        if self._close_after_apply:
            self.close()

    def rollback(self):
        if self.busy:
            return
        ok, bad, errors = self.undo()
        self.preview_applied = True
        self._refresh_actions()
        self.drop_zone.set_status("撤销操作已完成", f"成功 {ok} 项 · 失败 {bad} 项 · 请重新检测查看当前结果")
        self.status_var.set(f"撤销完成：成功 {ok}，失败 {bad}。")
        if errors:
            messagebox.showwarning("撤销结果", "\n".join(errors[:8]), parent=self.root)

    def open_logs(self):
        folder = self.application_dir / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)

    def close(self):
        if self._closed:
            return
        if self.operation == "applying":
            self._close_after_apply = True
            self.compact_view.set_status("正在修复，完成后关闭…")
            return
        self._closed = True
        self.cancel.set()
        self.compact_view.hide_tooltips()
        if getattr(self, "_poll_id", None):
            self.root.after_cancel(self._poll_id)
        if self.drop_target:
            self.drop_target.close()
        self.root.destroy()


def show(apply_items, rollback, application_dir):
    enable_native_dpi()
    root = tk.Tk()
    RepairApp(root, apply_items, rollback, application_dir)
    root.mainloop()

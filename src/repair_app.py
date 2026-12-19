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
from fluent_views import DropZone, EmptyState, ResultFilter, RoundedCard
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
        self._completed_partial_ids = set()
        self.result_filters = [True, True, True]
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
        self.status_var = tk.StringVar(value="")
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
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 18, "bold"), foreground="#1C2B43")
        style.configure("Muted.TLabel", foreground="#8591A5")
        style.configure("TEntry", padding=p((10, 8)), fieldbackground="#FFFFFF", bordercolor="#DCE3EF", lightcolor="#DCE3EF", darkcolor="#DCE3EF", foreground="#26354D", insertcolor="#3978F6")
        style.map("TEntry", bordercolor=[("focus", "#3978F6")], lightcolor=[("focus", "#3978F6")], darkcolor=[("focus", "#3978F6")])
        style.configure("TRadiobutton", padding=p((0, 5)), focuscolor="#F5F7FB", indicatorcolor="#FFFFFF")
        style.configure("TCheckbutton", padding=p((0, 5)), focuscolor="#F5F7FB", indicatorcolor="#FFFFFF")
        for control in ("TRadiobutton", "TCheckbutton"):
            style.configure(control, indicatorbackground="#FFFFFF", indicatorforeground="#3978F6", upperbordercolor="#C7D2E3", lowerbordercolor="#C7D2E3", indicatorsize=p(14), indicatormargin=p((0, 0, 7, 0)))
            style.map(control, indicatorbackground=[("disabled", "#EDF0F5"), ("selected", "#EAF1FF")], indicatorforeground=[("disabled", "#B5BFCE"), ("selected", "#3978F6")], upperbordercolor=[("selected", "#3978F6")], lowerbordercolor=[("selected", "#3978F6")], background=[("active", "#F5F7FB")], foreground=[("disabled", "#A4ADBC")])
        for control in ("TRadiobutton", "TCheckbutton"):
            style.configure(f"Scope.{control}", background="#FFFFFF", focuscolor="#FFFFFF", padding=p((0, 7)))
            style.map(f"Scope.{control}", background=[("active", "#FFFFFF")])
        # Clam's default square indicator draws a cross. Keep ttk's keyboard,
        # focus and variable bindings, replacing only the indicator artwork.
        self._scope_images = self._check_images()
        style.element_create("Scope.indicator", "image", self._scope_images[0],
                             ("disabled", "selected", self._scope_images[3]),
                             ("disabled", self._scope_images[2]),
                             ("selected", self._scope_images[1]), sticky="w")
        style.layout("Scope.TCheckbutton", [
            ("Checkbutton.padding", {"sticky": "nswe", "children": [
                ("Scope.indicator", {"side": "left", "sticky": "w"}),
                ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                    ("Checkbutton.label", {"sticky": "nswe"})]})]})])
        style.configure("Treeview", background="#FFFFFF", fieldbackground="#FFFFFF", borderwidth=p(0), rowheight=p(38), font=("Microsoft YaHei UI", 11), bordercolor="#FFFFFF", lightcolor="#FFFFFF", darkcolor="#FFFFFF")
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Treeview.Heading", background="#F4F7FC", foreground="#65738A", font=("Microsoft YaHei UI", 10), padding=p((10, 10)), relief="flat", borderwidth=p(0))
        style.map("Treeview.Heading", background=[("active", "#EDF2FC")])
        style.map("Treeview", background=[("selected", "#EAF1FF")], foreground=[("selected", "#245FC9")])
        style.configure("Horizontal.TProgressbar", troughcolor="#E9EEF7", background="#3978F6", borderwidth=p(0), thickness=p(3), bordercolor="#E9EEF7", lightcolor="#3978F6", darkcolor="#3978F6")
        # Keep clam's native thumb geometry and hit targets for dragging.
        for axis in ("Vertical", "Horizontal"):
            name = f"{axis}.TScrollbar"
            style.configure(name, arrowsize=p(15), width=p(15), background="#ACBCD1",
                            troughcolor="#EDF2F8", borderwidth=0, gripcount=0)
            style.map(name, background=[("pressed", "#597BAD"), ("active", "#7696C4")])

    def _check_images(self):
        size = self.px(16)
        stroke = max(1, self.px(1))
        images = []
        for disabled in (False, True):
            for checked in (False, True):
                icon = tk.PhotoImage(master=self.root, width=size + self.px(7), height=size)
                edge = "#B6C4DB" if disabled else "#3978F6" if checked else "#B8C5D8"
                fill = edge if checked else "#F1F4F8" if disabled else "#FFFFFF"
                icon.put(edge, to=(0, stroke, size, size - stroke))
                icon.put(edge, to=(stroke, 0, size - stroke, size))
                icon.put(fill, to=(stroke, stroke, size - stroke, size - stroke))
                if checked:
                    # Rasterize the two strokes at the current monitor scale.
                    for x in range(self.px(3), self.px(13) + 1):
                        y = round(self.px(11) - abs(x - self.px(6)))
                        icon.put("#FFFFFF", to=(x, y - stroke, x + 1, y + stroke))
                images.append(icon)
        return images

    def _build(self):
        p = self.px
        self.main_frame = ttk.Frame(self.root)
        self.main_frame.pack(fill="both", expand=True)
        header = ttk.Frame(self.main_frame, padding=p((24, 16, 24, 16)))
        header.pack(fill="x")
        mark = tk.Canvas(header, width=p(44), height=p(44), bg="#F5F7FB", highlightthickness=0)
        mark.pack(side="left", padx=p((0, 12)))
        mark.create_oval(1, 1, 43, 43, fill="#EAF0FF", outline="")
        mark.create_rectangle(14, 9, 31, 36, fill="#3978F6", outline="")
        mark.create_polygon(25, 9, 31, 15, 25, 15, fill="#9CBEFF", outline="")
        mark.create_line(18, 23, 27, 23, fill="white", width=p(2))
        mark.create_line(22.5, 19, 22.5, 28, fill="white", width=p(2))
        mark.scale("all", 0, 0, self.scale, self.scale)
        ttk.Label(header, text="乱码修复", style="Title.TLabel").pack(side="left")
        self.compact_button = FluentButton(header, text="以小窗口显示", icon="file", command=self.enter_compact)
        self.compact_button.pack(side="right")

        workspace = ttk.Frame(self.main_frame)
        workspace.pack(fill="x", padx=p(24))
        workspace.columnconfigure(1, weight=1)
        self.scope_card = RoundedCard(workspace, width=p(218), height=p(242), radius=16, inset=18)
        self.scope_card.grid(row=0, column=0, sticky="nsew", padx=p((0, 14)))
        controls = self.scope_card.body
        tk.Label(controls, text="检测范围", bg="#FFFFFF", fg="#26354D",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=p((2, 12)))
        self.name_radio = ttk.Radiobutton(controls, text="仅文件名（快速）", style="Scope.TRadiobutton",
                                          variable=self.mode_var, value="names")
        self.name_radio.pack(anchor="w")
        self.full_radio = ttk.Radiobutton(controls, text="文件名 + 文本内容", style="Scope.TRadiobutton",
                                          variable=self.mode_var, value="full")
        self.full_radio.pack(anchor="w", pady=p((2, 0)))
        tk.Frame(controls, bg="#EEF1F6", height=p(1)).pack(fill="x", pady=p((14, 10)))
        self.recursive_check = ttk.Checkbutton(controls, text="包含子文件夹", style="Scope.TCheckbutton",
                                               variable=self.recursive_var)
        self.recursive_check.pack(anchor="w")
        self.scope_controls = (self.name_radio, self.full_radio, self.recursive_check)

        work = ttk.Frame(workspace)
        work.grid(row=0, column=1, sticky="nsew")
        self.drop_zone = DropZone(work, command=self.choose_source)
        self.drop_zone.configure(height=p(100))
        self.drop_zone.pack(fill="x")
        # Preserve the native drop receiver used by diagnostics and small mode.
        self.drop_label = self.drop_zone
        path_row = ttk.Frame(work)
        path_row.pack(fill="x", pady=p((12, 12)))
        path_row.columnconfigure(1, weight=1)
        ttk.Label(path_row, text="文件路径", font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, padx=p((0, 10)))
        path_field = RoundedCard(path_row, height=p(38), radius=8, inset=6, border="#DCE3EF")
        path_field.grid(row=0, column=1, sticky="ew")
        style = ttk.Style(self.root)
        style.configure("Path.TEntry", background="#FFFFFF", fieldbackground="#FFFFFF", padding=0)
        style.layout("Path.TEntry", [("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})])
        self.path_entry = ttk.Entry(path_field.body, textvariable=self.path_var, style="Path.TEntry", width=12)
        self.path_entry.pack(fill="both", expand=True, padx=p(5))
        self.path_entry.bind("<Return>", lambda event: self.scan())
        self.choose_button = FluentButton(path_row, text="选择文件夹", icon="folder", command=self.choose)
        self.choose_button.grid(row=0, column=2, padx=p((10, 0)))
        self.file_button = FluentButton(path_row, text="选择文件", icon="file", command=self.choose_file)
        self.file_button.grid(row=0, column=3, padx=p((10, 0)))

        result_controls = ttk.Frame(work)
        result_controls.pack(fill="x")
        result_controls.columnconfigure(0, weight=1)
        filters = ttk.Frame(result_controls)
        filters.grid(row=0, column=0, sticky="ew")
        self.filter_buttons = []
        definitions = (("可修复", "#249B71", "#EDF8F2", "✓"),
                       ("部分可恢复", "#D89328", "#FFF8E9", "!"),
                       ("无法识别", "#DB616C", "#FFF0F1", "×"))
        for index, (title, color, tint, symbol) in enumerate(definitions):
            filters.columnconfigure(index, weight=1, uniform="filters")
            button = ResultFilter(filters, text=title, color=color, tint=tint, symbol=symbol,
                                  command=lambda selected=index: self.toggle_result_filter(selected), width=p(132))
            button.grid(row=0, column=index, sticky="ew", padx=p((0, 8 if index < 2 else 0)))
            self.filter_buttons.append(button)
        self.cancel_button = FluentButton(result_controls, text="取消检测", icon="cancel", command=self.cancel.set, state="disabled")
        self.cancel_button.grid(row=0, column=1, padx=p((12, 8)))
        self.scan_button = FluentButton(result_controls, text="开始检测", icon="play", command=self.scan, variant="primary")
        self.scan_button.grid(row=0, column=2)

        scan_status = ttk.Frame(self.main_frame, padding=p((25, 7, 25, 7)))
        scan_status.pack(fill="x")
        self.scan_summary = tk.StringVar(value="等待检测")
        ttk.Label(scan_status, textvariable=self.scan_summary, style="Muted.TLabel",
                  font=("Microsoft YaHei UI", 9)).pack(side="right", padx=p((14, 0)))
        self.progress = ttk.Progressbar(scan_status, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, pady=p(7))

        footer = ttk.Frame(self.main_frame, padding=p((24, 12, 24, 10)))
        footer.pack(side="bottom", fill="x")
        actions = ttk.Frame(footer)
        actions.pack(fill="x")
        self.select_button = FluentButton(actions, text="全选", icon="select", command=lambda: self.select_all(True), state="disabled")
        self.select_button.grid(row=0, column=0)
        self.deselect_button = FluentButton(actions, text="全不选", icon="clear", command=lambda: self.select_all(False), state="disabled")
        self.deselect_button.grid(row=0, column=1, padx=p(10))
        self.complete_button = FluentButton(actions, text="补全部分名称", icon="complete", command=self._review_next_partial, state="disabled")
        self.complete_button.grid(row=0, column=2)
        actions.columnconfigure(3, weight=1)
        self.undo_button = FluentButton(actions, text="撤销上次修复", icon="undo", command=self.rollback)
        self.undo_button.grid(row=0, column=4)
        self.log_button = FluentButton(actions, text="查看日志", icon="log", command=self.open_logs)
        self.log_button.grid(row=0, column=5, padx=p(10))
        self.apply_button = FluentButton(actions, text="确定修复", icon="check", command=self.apply, state="disabled", variant="primary")
        self.apply_button.grid(row=0, column=6)
        self.status_label = ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel",
                                     font=("Microsoft YaHei UI", 9), anchor="w")
        self.status_label.pack(fill="x", pady=p((8, 0)))

        self.results_card = RoundedCard(self.main_frame, radius=16, inset=10)
        self.results_card.pack(fill="both", expand=True, padx=p(24))
        body = self.results_card.body
        table_header = tk.Frame(body, bg="#FFFFFF")
        table_header.pack(fill="x", padx=p(8), pady=p((2, 10)))
        tk.Label(table_header, text="检测结果", bg="#FFFFFF", fg="#26354D",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
        self.selection_var = tk.StringVar(value="尚未检测")
        tk.Label(table_header, textvariable=self.selection_var, bg="#FFFFFF", fg="#8A96AA",
                 font=("Microsoft YaHei UI", 9)).pack(side="right")
        self.result_tree = self._result_table(body)
        self.result_tree.bind("<Button-1>", self.toggle)
        self.result_tree.bind("<space>", self.toggle_selected)
        self.result_tree.bind("<Double-1>", self.edit_name)
        self.result_tree.bind("<Return>", self._open_partial)
        self._refresh_result_counts()
        self.root.bind("<Configure>", self._resize_status, add="+")

    def _resize_status(self, event):
        if event.widget is self.root:
            self.status_label.configure(wraplength=max(self.px(420), event.width - self.px(60)))

    def toggle_result_filter(self, index):
        self.result_filters[index] = not self.result_filters[index]
        self._refresh_result_counts()

    def _result_counts(self):
        return (len(self.items), len(self.partial_items) - len(self._completed_partial_ids),
                len(self.scanner.unrecognized) if self.scanner else 0)

    def _relative_path(self, path):
        try:
            return str(Path(path).relative_to(self.scanner.root))
        except ValueError:
            return str(path)

    def _render_results(self, focus=None):
        tree = self.result_tree
        previous_selection = tree.selection()
        position = tree.yview()[0]
        children = tree.get_children()
        if children:
            tree.delete(*children)
        rows = []
        if self.result_filters[0]:
            for index, item in enumerate(self.items):
                rows.append((f"fix:{index}", "fix", ("☑" if item.selected else "☐",
                             "文件名" if item.kind == "name" else "内容", self._relative_path(item.path),
                             Path(item.new_path).name, item.pair, item.reason)))
        if self.result_filters[1]:
            for index, item in enumerate(self.partial_items):
                if index not in self._completed_partial_ids:
                    rows.append((f"partial:{index}", "partial", ("☐" if item.from_heading else "补全", "部分可恢复", self._relative_path(item.path),
                                 item.suggested_name, "Word 首行推测" if item.from_heading else item.prefix, item.reason)))
        if self.result_filters[2] and self.scanner:
            for index, (path, reason) in enumerate(self.scanner.unrecognized):
                rows.append((f"bad:{index}", "bad", ("×", "无法识别", self._relative_path(path), "—", "—", reason)))
        self._fit_columns(rows)
        for index, (iid, category, values) in enumerate(rows):
            tree.insert("", "end", iid=iid, tags=("odd" if index % 2 else "even", category), values=values)
        for iid in previous_selection:
            if tree.exists(iid):
                tree.selection_add(iid)
                tree.focus(iid)
        tree.yview_moveto(position)
        if focus and tree.exists(focus):
            tree.selection_set(focus)
            tree.focus(focus)
            tree.see(focus)
        self._refresh_empty_states()
        self._refresh_actions()

    def _refresh_empty_states(self):
        tree, empty = self.result_tree, self.result_empty
        if tree.get_children():
            empty.place_forget()
            return
        if not any(self.result_filters):
            title, description = "未选择结果分类", "点击上方分类卡片，显示对应检测结果"
        elif self.busy:
            title, description = "正在检测文件", "正在分析文件名与文本内容，请稍候…"
        elif self.scanner is None:
            title, description = "暂无检测结果", "请选择文件或文件夹，然后开始检测"
        elif any(self._result_counts()):
            title, description = "当前分类暂无结果", "点击上方其他分类，查看其检测结果"
        else:
            title, description = "没有待处理项", "当前检测范围内未发现需要处理的项目"
        empty.set_message(title, description)
        self._position_empty_state(tree, empty)

    def _position_empty_state(self, tree, empty):
        if tree.get_children():
            return
        if tree.winfo_height() < self.px(220):
            empty.illustration.pack_forget()
        elif not empty.illustration.winfo_manager():
            empty.illustration.pack(before=empty.title_label)
        header = self.px(40)
        empty.place(relx=0.5, y=header + max(0, tree.winfo_height() - header) // 2,
                    anchor="center", relwidth=0.9)

    def _refresh_result_counts(self):
        for index, count in enumerate(self._result_counts()):
            self.filter_buttons[index].set_state(selected=self.result_filters[index], count=count)
        self._render_results()

    def _open_partial(self, event=None):
        selection = self.result_tree.selection()
        if selection and selection[0].startswith("partial:"):
            self.complete_partial()
            return "break"

    def _review_next_partial(self):
        # Show the original name even when reviewing the first available row.
        if self.busy or self.preview_applied or not self._result_counts()[1]:
            return
        if not self.result_filters[1]:
            self.toggle_result_filter(1)
        tree = self.result_tree
        if not tree.selection() or not tree.selection()[0].startswith("partial:"):
            iid = next((row for row in tree.get_children() if row.startswith("partial:")), None)
            if iid is None:
                return
            tree.selection_set(iid)
            tree.focus(iid)
            tree.see(iid)
        self.complete_partial()

    def _refresh_actions(self):
        selected = sum(item.selected for item in self.items)
        available = bool(self.items) and not self.busy and not self.preview_applied
        partial = self._result_counts()[1] > 0 and not self.busy and not self.preview_applied
        review = partial and not self.items and not self.compact_mode
        # A review opens an editable prompt. No file writes until the
        # separate repair action, even when a full suggestion is available.
        self.apply_button.configure(
            text="核对名称" if review else "确定修复",
            command=self._review_next_partial if review else self.apply,
            state="normal" if review or (available and selected) else "disabled",
        )
        self.select_button.configure(state="normal" if available else "disabled")
        self.deselect_button.configure(state="normal" if available else "disabled")
        self.complete_button.configure(text="核对 / 补全名称" if partial else "补全部分名称",
                                       state="normal" if partial else "disabled")
        if self.preview_applied:
            text = "操作已完成 · 请重新检测"
        elif self.busy:
            text = "正在修复…" if self.operation == "applying" else "正在检测…"
        elif self.scanner:
            visible = len(self.result_tree.get_children())
            text = f"显示 {visible} 项 · 已勾选 {selected} / {len(self.items)} 项"
            if partial:
                text += f" · {self._result_counts()[1]} 项待核对"
        else:
            text = "尚未检测"
        self.selection_var.set(text)
        if hasattr(self, "compact_view"):
            self.compact_view.set_busy(self.operation)
            self.compact_view.confirm_button.configure(state="normal" if available and selected else "disabled")

    def _fit_columns(self, rows):
        # A Treeview clips text within each column. Scrolling the viewport
        # alone cannot reveal it, so size each column to its longest value.
        font = self._result_font
        for col, baseline in self._column_widths.items():
            if col in ("select", "kind"):
                continue
            slot = self.result_tree["columns"].index(col)
            values = {str(row[2][slot]) for row in rows}
            required = max((font.measure(value) for value in values), default=0) + self.px(24)
            self.result_tree.column(col, width=max(baseline, required), minwidth=baseline)

    def _result_table(self, parent):
        p = self.px
        frame = tk.Frame(parent, bg="#FFFFFF")
        frame.pack(fill="both", expand=True)
        columns = ("select", "kind", "old", "new", "pair", "reason")
        tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        headings = {"select": ("选择", 48), "kind": ("类型", 96), "old": ("原文件 / 路径", 235),
                    "new": ("修复结果", 210), "pair": ("依据 / 编码", 145), "reason": ("说明", 235)}
        self._column_widths = {key: p(width) for key, (_, width) in headings.items()}
        self._result_font = tkfont.Font(root=parent, font=ttk.Style(parent).lookup("Treeview", "font"))
        for col in columns:
            label, width = headings[col]
            tree.heading(col, text=label)
            tree.column(col, width=p(width), minwidth=p(40), anchor="center" if col in {"select", "kind"} else "w",
                        stretch=False)
        tree.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        xscroll.grid(row=1, column=0, sticky="ew")
        self.result_xscroll = xscroll
        self.result_yscroll = yscroll
        tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        tree.bind("<Shift-MouseWheel>", self._scroll_result_x)
        tree.tag_configure("even", background="#FFFFFF")
        tree.tag_configure("odd", background="#F9FBFE")
        tree.tag_configure("partial", foreground="#A16E22")
        tree.tag_configure("bad", foreground="#BA5360")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.result_empty = EmptyState(tree)
        tree.bind("<Configure>", lambda event: self._position_empty_state(tree, self.result_empty))
        return tree

    def _scroll_result_x(self, event):
        self.result_tree.xview_scroll(-3 if event.delta > 0 else 3, "units")
        return "break"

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
        self._completed_partial_ids.clear()
        self.scanner = None
        self.preview_applied = False
        self.apply_button.configure(state="disabled")
        self.complete_button.configure(state="disabled")
        self.progress.configure(value=0)
        self.result_tree.xview_moveto(0)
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
                self.drop_zone.set_status("拖入文件或文件夹到此处", "")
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
        self._completed_partial_ids.clear()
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
        if self.partial_items:
            note += " 勾选建议名或点击“补全”，核对后再确定修复。"
        self.status_var.set(f"已扫描 {len(scanner.files)} 个文件：可修复 {len(self.items)} 项，部分可恢复 {len(self.partial_items)} 项，无法识别 {len(scanner.unrecognized)} 项。预览未修改文件。{note}")

    def complete_partial(self, accept_suggestion=False):
        if self.busy or self.preview_applied or not self._result_counts()[1]:
            return
        selection = self.result_tree.selection()
        if not selection or not selection[0].startswith("partial:"):
            self.result_filters[1] = True
            self._refresh_result_counts()
            self.status_var.set("请先选择“部分可恢复”中的一项，再补全文件名。缺失标记不会自动应用。")
            return
        iid = selection[0]
        partial_index = int(iid.split(":")[1])
        partial = self.partial_items[partial_index]
        if partial.from_heading:
            title = "核对推测的文件名"
            prompt = ("建议名称来自 Word 正文首行。原文件名已有字符丢失，无法确定唯一原名。\n"
                      "请核对或修改文件名，保留扩展名。确认后加入修复预览。")
        else:
            title = "手动补全名称"
            prompt = f"前缀建议：{partial.prefix}\n请自行补全缺失部分（保留扩展名）："
        prompt = f"原文件：{Path(partial.path).name}\n{prompt}"
        if accept_suggestion and partial.from_heading:
            name = partial.suggested_name
        else:
            name = simpledialog.askstring(title, prompt, initialvalue=partial.suggested_name, parent=self.root)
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
        if partial.from_heading:
            item = RepairItem("name", str(source), str(destination), "人工确认", "已核对 Word 首行推测的名称")
        else:
            item = RepairItem("name", str(source), str(destination), "手动补全", "用户手动指定缺失字符；确认后原地改名")
        self.items.append(item)
        for existing in self.items:
            if existing.kind == "content" and existing.path == str(source):
                existing.new_path = str(destination)
        # A completed row keeps its original model index; filtering never
        # changes the identities of the remaining independent rows.
        self._completed_partial_ids.add(partial_index)
        self.result_filters[0] = True
        self._refresh_result_counts()
        row_id = f"fix:{index}"
        self.result_tree.selection_set(row_id)
        self.result_tree.focus(row_id)
        self.result_tree.see(row_id)
        self.result_tree.xview_moveto(0)
        self.status_var.set(f"已勾选「{name}」，点击“确定修复”后才会改动文件。")

    def toggle(self, event):
        if self.busy or self.preview_applied:
            return
        iid = self.result_tree.identify_row(event.y)
        if iid.startswith("partial:") and self.result_tree.identify_column(event.x) == "#1":
            self.result_tree.selection_set(iid)
            self.complete_partial(accept_suggestion=True)
            return "break"
        if iid.startswith("fix:") and self.result_tree.identify_column(event.x) == "#1":
            item = self.items[int(iid.split(":")[1])]
            item.selected = not item.selected
            self._refresh_content_destinations()

    def toggle_selected(self, event):
        if self.busy or self.preview_applied:
            return "break"
        for iid in self.result_tree.selection():
            if iid.startswith("partial:"):
                self.complete_partial(accept_suggestion=True)
                return "break"
            if iid.startswith("fix:"):
                item = self.items[int(iid.split(":")[1])]
                item.selected = not item.selected
        self._refresh_content_destinations()
        return "break"

    def select_all(self, selected):
        if self.busy or self.preview_applied:
            return
        for item in self.items:
            item.selected = selected
        self._refresh_content_destinations()

    def _refresh_content_destinations(self):
        names = {item.path: item.new_path for item in self.items if item.kind == "name" and item.selected}
        for item in self.items:
            if item.kind == "content":
                item.new_path = names.get(item.path, item.path)
        # Checking an item should keep the user's scroll position and column widths.
        for index, item in enumerate(self.items):
            iid = f"fix:{index}"
            if self.result_tree.exists(iid):
                self.result_tree.set(iid, "select", "☑" if item.selected else "☐")
                self.result_tree.set(iid, "new", Path(item.new_path).name)
                self.result_tree.set(iid, "pair", item.pair)
        self._refresh_actions()

    def edit_name(self, event):
        if self.busy or self.preview_applied:
            return
        iid = self.result_tree.identify_row(event.y)
        if iid.startswith("partial:"):
            self.result_tree.selection_set(iid)
            return self.complete_partial()
        if not iid.startswith("fix:") or self.result_tree.identify_column(event.x) != "#4":
            return
        item = self.items[int(iid.split(":")[1])]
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
        self._refresh_content_destinations()
        self._render_results()

    def apply(self):
        if self.compact_mode:
            return self.compact_apply()
        selected = [item for item in self.items if item.selected]
        if self.busy or self.preview_applied or not selected:
            return
        inferred = [Path(item.new_path).name for item in selected if item.pair == "人工确认"]
        prompt = f"执行已勾选的 {len(selected)} 项修复？"
        if inferred:
            prompt += f"\n其中 {len(inferred)} 个名称来自 Word 首行推测，请核对：\n" + "\n".join(inferred[:6])
            if len(inferred) > 6:
                prompt += f"\n另有 {len(inferred) - 6} 项，请在预览中核对。"
        prompt += "\n文件原地改名；文本将覆盖原文件，原件先移入回收站。"
        if not messagebox.askyesno("确认修复", prompt, parent=self.root):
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

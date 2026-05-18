"""主控机器参数 ``$$`` 独立页：协议表展示与查询。"""

import tkinter as tk
from tkinter import ttk

from core.machine_param_settings import (
    iter_machine_param_spec_rows,
    parse_dollar_settings_from_rx,
)
from ui.ui_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE, text_frame_vertical_scrollbar


class MachineParamsModule:
    def __init__(self, parent, notebook, send_command_async, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.log = log
        self.result_text = None
        self._param_tree = None
        self._param_status_label = None
        self._param_tree_iids: dict[int, str] = {}

    def create_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="机器参数")
        tab.grid_rowconfigure(0, weight=1)
        tab.grid_columnconfigure(0, weight=1)

        outer = ttk.Frame(tab)
        outer.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])
        outer.grid_columnconfigure(0, weight=3)
        outer.grid_columnconfigure(1, weight=2)
        outer.grid_rowconfigure(1, weight=1)

        btn_row = ttk.Frame(outer)
        btn_row.grid(row=0, column=0, columnspan=2, sticky=tk.EW, pady=(0, 8))
        ttk.Button(btn_row, text="查询机器参数 ($$)", command=self._on_query).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(btn_row, text="清空", command=self._clear_result).pack(side=tk.LEFT)

        left = ttk.LabelFrame(outer, text="机器参数 ($$ · 协议表)")
        left.grid(row=1, column=0, sticky=tk.NSEW, padx=(0, 6))
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)

        self._param_status_label = ttk.Label(
            left,
            text="点击「查询机器参数」从固件读取；未查询前数值列为 —",
            font=FONT_UI_SMALL,
            anchor=tk.W,
            wraplength=520,
        )
        self._param_status_label.grid(row=0, column=0, sticky=tk.EW, padx=8, pady=(6, 4))

        pw = ttk.Frame(left)
        pw.grid(row=1, column=0, sticky=tk.NSEW, padx=6, pady=(0, 8))
        pw.grid_rowconfigure(0, weight=1)
        pw.grid_columnconfigure(0, weight=1)
        p_vsb = ttk.Scrollbar(pw, orient=tk.VERTICAL)
        self._param_tree = ttk.Treeview(
            pw,
            columns=("value", "desc"),
            show="tree headings",
            yscrollcommand=p_vsb.set,
        )
        p_vsb.config(command=self._param_tree.yview)
        self._param_tree.grid(row=0, column=0, sticky=tk.NSEW)
        p_vsb.grid(row=0, column=1, sticky=tk.NS)
        self._param_tree.heading("#0", text="参数")
        self._param_tree.column("#0", width=56, anchor=tk.CENTER, stretch=False)
        self._param_tree.heading("value", text="数值")
        self._param_tree.column("value", width=120, anchor=tk.E)
        self._param_tree.heading("desc", text="说明")
        self._param_tree.column("desc", width=360, anchor=tk.W)
        self._init_machine_param_tree()

        right = ttk.LabelFrame(outer, text="协议解析 / 收发")
        right.grid(row=1, column=1, sticky=tk.NSEW)
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)
        rt_outer, self.result_text = text_frame_vertical_scrollbar(
            right, font=FONT_MONO
        )
        rt_outer.grid(row=0, column=0, sticky=tk.NSEW, padx=8, pady=8)

    def _init_machine_param_tree(self) -> None:
        if self._param_tree is None:
            return
        for iid in self._param_tree.get_children():
            self._param_tree.delete(iid)
        self._param_tree_iids.clear()
        for num, desc in iter_machine_param_spec_rows():
            iid = f"p{num}"
            self._param_tree.insert("", tk.END, iid=iid, text=f"${num}", values=("—", desc))
            self._param_tree_iids[num] = iid

    def _reset_machine_param_values(self) -> None:
        if self._param_tree is None:
            return
        for num, iid in self._param_tree_iids.items():
            if not self._param_tree.exists(iid):
                continue
            desc = self._param_tree.item(iid, "values")[1]
            try:
                self._param_tree.item(iid, values=("—", desc))
            except tk.TclError:
                pass
        if self._param_status_label is not None:
            self._param_status_label.config(
                text="点击「查询机器参数」从固件读取；未查询前数值列为 —"
            )

    def schedule_params_update_from_rx(self, rx: bytes) -> None:
        values = parse_dollar_settings_from_rx(rx)

        def apply():
            self._apply_machine_param_values(values)

        try:
            self.parent.root.after(0, apply)
        except tk.TclError:
            pass

    def _apply_machine_param_values(self, values: dict[int, str]) -> None:
        if self._param_tree is None:
            return
        matched = 0
        for num, iid in self._param_tree_iids.items():
            if not self._param_tree.exists(iid):
                continue
            desc = self._param_tree.item(iid, "values")[1]
            if num in values:
                matched += 1
                val = values[num]
            else:
                val = "—"
            try:
                self._param_tree.item(iid, values=(val, desc))
            except tk.TclError:
                pass
        if self._param_status_label is not None:
            if values:
                self._param_status_label.config(
                    text=f"已从固件更新 {matched}/{len(self._param_tree_iids)} 项（协议表共 {len(self._param_tree_iids)} 项）"
                )
            else:
                self._param_status_label.config(
                    text="本批响应中未解析到 $N=值 行，请查看右侧协议解析"
                )

    def _clear_result(self) -> None:
        if self.result_text is not None:
            try:
                self.result_text.delete(1.0, tk.END)
            except tk.TclError:
                pass
        self._reset_machine_param_values()

    def _on_query(self) -> None:
        self.send_command_async("$$")

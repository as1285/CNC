"""
单板测试：直连外设固件；协议见 core.single_board_protocol（CRC-16/MODBUS，与主控无关）。
"""

import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import ttk, scrolledtext, messagebox

from ui.ui_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE

from core.single_board_protocol import (
    FRAME_HEADER,
    POLL_CRC_SEGMENT_LEN,
    POLL_LENGTH_BYTE,
    PollSendPayload,
    build_frame,
    build_poll_send_segment,
    crc16_modbus,
    crc_segment_len_from_length_byte,
    format_single_board_protocol_detail,
    parse_all,
    parse_hex_bytes,
)


def _hex_bytes(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


def _segment_from_hex_box(text: str) -> bytes:
    """从文本框解析出指令段：支持整帧（FE FE…FA）或纯指令段（首字节为长度）。"""
    raw = parse_hex_bytes(text)
    if (
        len(raw) >= 7
        and raw[:2] == FRAME_HEADER
        and raw[-1] == 0xFA
    ):
        lb = raw[2]
        seg_len = crc_segment_len_from_length_byte(lb)
        if seg_len < 1 or 2 + seg_len + 2 + 1 != len(raw):
            raise ValueError("整帧长度与「指令长度」字节不一致")
        return raw[2 : 2 + seg_len]
    if len(raw) == POLL_CRC_SEGMENT_LEN and raw[0] == POLL_LENGTH_BYTE:
        return raw
    raise ValueError(
        f"请输入完整帧（FE FE…FA），或 {POLL_CRC_SEGMENT_LEN} 字节指令段（首字节 0x{POLL_LENGTH_BYTE:02X}）"
    )


class SingleBoardTestModule:
    def __init__(self, main_window):
        self.main = main_window
        self.serial_comm = main_window.serial_comm
        self.log = main_window.log
        self.result_text = None
        self._poll_spinboxes: dict[str, tk.Spinbox] = {}
        self._poll_combos: dict[str, ttk.Combobox] = {}

    def create_tab(self):
        tab = ttk.Frame(self.main.notebook)
        self.main.notebook.add(tab, text="单板测试")

        # 上：可滚动（参数 + 发送）；下：收发结果。避免窗口较矮时底部结果被挤出可视区。
        paned = ttk.PanedWindow(tab, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])

        upper_wrap = ttk.Frame(paned)
        canvas = tk.Canvas(upper_wrap, highlightthickness=0)
        vsb = ttk.Scrollbar(upper_wrap, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas)

        inner.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas_win = canvas.create_window((0, 0), window=inner, anchor=tk.NW)

        def _sync_upper_width(event):
            canvas.itemconfigure(canvas_win, width=max(event.width, 1))

        canvas.bind("<Configure>", _sync_upper_width)

        def _wheel(event):
            if getattr(event, "delta", 0):
                canvas.yview_scroll(int(-event.delta / 120), "units")

        canvas.bind("<MouseWheel>", _wheel)
        canvas.bind("<Button-4>", lambda e: canvas.yview_scroll(-3, "units"))
        canvas.bind("<Button-5>", lambda e: canvas.yview_scroll(3, "units"))

        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        ttk.Label(
            inner,
            text="上方区域可滚动；拖动中间分隔条可增大「收发结果」高度。",
            font=FONT_UI_SMALL,
        ).pack(fill=tk.X, padx=4, pady=(0, 6))

        quick = ttk.LabelFrame(
            inner,
            text=(
                f"轮询组帧（长度字节 0x{POLL_LENGTH_BYTE:02X}=含帧头共33B，"
                f"CRC段 {POLL_CRC_SEGMENT_LEN}B）"
            ),
        )
        quick.pack(fill=tk.X, pady=(0, 6))

        q_row = ttk.Frame(quick)
        q_row.pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(q_row, text="指令长度:").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(
            q_row,
            text=f"0x{POLL_LENGTH_BYTE:02X} / 段{POLL_CRC_SEGMENT_LEN}B",
            width=14,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(q_row, text="设备id(HEX):").pack(side=tk.LEFT, padx=(12, 4))
        self.sb_dev_var = tk.StringVar(value="01")
        ttk.Entry(q_row, textvariable=self.sb_dev_var, width=5).pack(side=tk.LEFT, padx=4)
        ttk.Label(q_row, text="指令CMD(HEX):").pack(side=tk.LEFT, padx=(8, 4))
        self.sb_cmd_var = tk.StringVar(value="01")
        ttk.Entry(q_row, textvariable=self.sb_cmd_var, width=5).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            q_row, text="生成整帧并填入下方", command=self._fill_from_poll_params
        ).pack(side=tk.LEFT, padx=12)
        ttk.Button(
            q_row, text="从下方读回参数", command=self._load_poll_params_from_hex
        ).pack(side=tk.LEFT, padx=4)

        params_wrap = ttk.Frame(quick)
        params_wrap.pack(fill=tk.X, padx=4, pady=(0, 6))
        self._build_poll_fields(params_wrap)

        seg_f = ttk.LabelFrame(inner, text="发送帧")
        seg_f.pack(fill=tk.X, pady=(0, 6))
        self.sb_segment_text = scrolledtext.ScrolledText(
            seg_f,
            height=4,
            font=FONT_MONO,
            wrap=tk.WORD,
            state=tk.NORMAL,
        )
        self.sb_segment_text.pack(fill=tk.X, padx=8, pady=8)
        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(seg_btns, text="生成帧并发送", command=self._send_built_frame).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(seg_btns, text="CRC校验", command=self._crc_check_send_frame).pack(
            side=tk.LEFT, padx=4
        )

        raw_f = ttk.LabelFrame(inner, text="备用发送")
        raw_f.pack(fill=tk.X, pady=(0, 4))
        self.sb_raw_var = tk.StringVar()
        ttk.Entry(raw_f, textvariable=self.sb_raw_var, width=100).pack(
            padx=8, pady=4, fill=tk.X
        )
        raw_btns = ttk.Frame(raw_f)
        raw_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(raw_btns, text="发送原始十六进制", command=self._send_raw_hex).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(
            raw_btns,
            text="解析协议：根据协议文档解析数据",
            command=self._parse_raw_protocol,
        ).pack(side=tk.LEFT, padx=4)

        tk.Frame(inner, height=6).pack()

        reserve_f = ttk.LabelFrame(inner, text="预留部件功能")
        reserve_f.pack(fill=tk.X, pady=(0, 6))
        
        reserve_inner = ttk.Frame(reserve_f)
        reserve_inner.pack(fill=tk.X, padx=8, pady=8)
        
        reserve_row1 = ttk.Frame(reserve_inner)
        reserve_row1.pack(fill=tk.X, pady=4)
        ttk.Label(reserve_row1, text="预留功能1:").pack(side=tk.LEFT, padx=(0, 8))
        reserve1_btn = ttk.Button(reserve_row1, text="预留按钮1", state=tk.DISABLED)
        reserve1_btn.pack(side=tk.LEFT, padx=4)
        ttk.Label(reserve_row1, text="预留功能2:").pack(side=tk.LEFT, padx=(16, 8))
        reserve2_btn = ttk.Button(reserve_row1, text="预留按钮2", state=tk.DISABLED)
        reserve2_btn.pack(side=tk.LEFT, padx=4)
        
        reserve_row2 = ttk.Frame(reserve_inner)
        reserve_row2.pack(fill=tk.X, pady=4)
        ttk.Label(reserve_row2, text="预留功能3:").pack(side=tk.LEFT, padx=(0, 8))
        reserve3_btn = ttk.Button(reserve_row2, text="预留按钮3", state=tk.DISABLED)
        reserve3_btn.pack(side=tk.LEFT, padx=4)
        ttk.Label(reserve_row2, text="预留功能4:").pack(side=tk.LEFT, padx=(16, 8))
        reserve4_btn = ttk.Button(reserve_row2, text="预留按钮4", state=tk.DISABLED)
        reserve4_btn.pack(side=tk.LEFT, padx=4)
        
        reserve_row3 = ttk.Frame(reserve_inner)
        reserve_row3.pack(fill=tk.X, pady=4)
        ttk.Label(reserve_row3, text="预留功能5:").pack(side=tk.LEFT, padx=(0, 8))
        reserve5_btn = ttk.Button(reserve_row3, text="预留按钮5", state=tk.DISABLED)
        reserve5_btn.pack(side=tk.LEFT, padx=4)
        ttk.Label(reserve_row3, text="预留功能6:").pack(side=tk.LEFT, padx=(16, 8))
        reserve6_btn = ttk.Button(reserve_row3, text="预留按钮6", state=tk.DISABLED)
        reserve6_btn.pack(side=tk.LEFT, padx=4)

        tk.Frame(inner, height=6).pack()

        out_f = ttk.LabelFrame(paned, text="收发结果")
        self.result_text = scrolledtext.ScrolledText(
            out_f, height=10, font=FONT_MONO, wrap=tk.WORD
        )
        self.result_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        paned.add(upper_wrap, weight=2)
        paned.add(out_f, weight=1)
        try:
            paned.paneconfigure(upper_wrap, minsize=160)
            paned.paneconfigure(out_f, minsize=180)
        except tk.TclError:
            pass

    def _spin_inline(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        from_: int,
        to: int,
        default: int,
        width: int = 4,
    ):
        f = ttk.Frame(parent)
        f.pack(side=tk.LEFT, padx=(6, 0), pady=2)
        ttk.Label(f, text=label).pack(side=tk.LEFT, padx=(0, 2))
        sp = tk.Spinbox(
            f,
            from_=from_,
            to=to,
            width=width,
            justify=tk.RIGHT,
        )
        sp.delete(0, tk.END)
        sp.insert(0, str(default))
        sp.pack(side=tk.LEFT)
        self._poll_spinboxes[key] = sp
        return sp

    def _spin_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        from_: int,
        to: int,
        default: int,
        label_w: int = 8,
        spin_w: int = 5,
    ):
        f = ttk.Frame(parent)
        f.pack(fill=tk.X, pady=1)
        ttk.Label(f, text=label, width=label_w, anchor=tk.W).pack(side=tk.LEFT)
        sp = tk.Spinbox(
            f,
            from_=from_,
            to=to,
            width=spin_w,
            justify=tk.RIGHT,
        )
        sp.delete(0, tk.END)
        sp.insert(0, str(default))
        sp.pack(side=tk.LEFT, padx=(4, 0))
        self._poll_spinboxes[key] = sp
        return sp

    def _combo_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        pairs: list[tuple[str, int]],
        default_val: int,
        label_w: int = 10,
        combo_w: int = 11,
    ):
        f = ttk.Frame(parent)
        f.pack(fill=tk.X, pady=1)
        ttk.Label(f, text=label, width=label_w, anchor=tk.W).pack(side=tk.LEFT)
        labels = [f"{v} {t}" for t, v in pairs]
        val_to_label = {v: f"{v} {t}" for t, v in pairs}
        cb = ttk.Combobox(
            f, values=labels, state="readonly", width=combo_w
        )
        cb.set(val_to_label.get(default_val, labels[0]))
        cb.pack(side=tk.LEFT, padx=(4, 0), fill=tk.X, expand=True)
        self._poll_combos[key] = cb
        return cb

    def _build_poll_fields(self, parent: ttk.Frame):
        """数据区 28B：前缀14B → 直径4 → 螺距4 → 使用时间2 → 刃数·刃长·柄径·总长 各1B；长度字节0x21=含帧头33B。"""
        top = ttk.Frame(parent)
        top.pack(fill=tk.X, pady=(0, 4))

        g1 = ttk.LabelFrame(top, text="运动 / 门 / 速度")
        g1.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner1 = ttk.Frame(g1)
        inner1.pack(fill=tk.BOTH, padx=6, pady=4)
        self._combo_col(
            inner1,
            "reset",
            "重置舵机零位",
            [("不校准", 0), ("校准", 1)],
            0,
            label_w=12,
        )
        self._combo_col(
            inner1,
            "door",
            "刀库门开关",
            [("关", 0), ("开", 1), ("不控制", 2)],
            2,
            label_w=12,
        )
        self._spin_col(
            inner1,
            "sp_speed",
            "舵机速度(十进制)",
            0,
            65535,
            0,
            label_w=12,
            spin_w=6,
        )

        g2 = ttk.LabelFrame(top, text="灯色")
        g2.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner2 = ttk.Frame(g2)
        inner2.pack(fill=tk.BOTH, padx=6, pady=4)
        ttk.Label(
            inner2,
            text="取值：0不亮 · 1绿 · 2红 · 3蓝 · 4白",
            font=FONT_UI_SMALL,
        ).pack(anchor=tk.W, pady=(0, 4))
        for i in range(1, 6):
            self._spin_col(inner2, f"light{i}", f"灯{i}", 0, 4, 0, label_w=6)

        g3 = ttk.LabelFrame(top, text="RFID / 刀位")
        g3.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner3 = ttk.Frame(g3)
        inner3.pack(fill=tk.BOTH, padx=6, pady=4)
        self._spin_col(inner3, "brightness", "亮度", 0, 255, 0, label_w=10)
        self._spin_col(inner3, "rfid", "设置RFID功率", 0, 20, 0, label_w=12)
        self._spin_col(inner3, "tool_no", "写入刀号", 0, 5, 0, label_w=10)
        self._spin_col(inner3, "tool_class", "刀类", 0, 255, 0, label_w=8)
        self._spin_col(inner3, "angle", "角度", 0, 255, 0, label_w=8)

        g4 = ttk.LabelFrame(top, text="刀具直径 / 螺距")
        g4.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 0), pady=2, anchor=tk.N)
        inner4 = ttk.Frame(g4)
        inner4.pack(fill=tk.BOTH, padx=6, pady=4)
        dcol = ttk.Frame(inner4)
        dcol.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8))
        pcol = ttk.Frame(inner4)
        pcol.pack(side=tk.LEFT, fill=tk.Y)
        for j in range(4):
            self._spin_col(dcol, f"diam{j}", f"直径 B{j}", 0, 255, 0, label_w=8)
        for j in range(4):
            self._spin_col(pcol, f"pitch{j}", f"螺距 B{j}", 0, 255, 0, label_w=8)

        bottom = ttk.Frame(parent)
        bottom.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(bottom, text="使用时间 → 刃数/刃长/柄径/总长（协议顺序）：").pack(
            side=tk.LEFT, padx=(0, 8)
        )
        self._spin_inline(bottom, "usage", "使用时间", 0, 65535, 0, width=6)
        self._spin_inline(bottom, "blade", "刃数", 0, 255, 0, width=4)
        self._spin_inline(bottom, "edge", "刃长", 0, 255, 0, width=4)
        self._spin_inline(bottom, "shank", "柄径", 0, 255, 0, width=4)
        self._spin_inline(bottom, "totlen", "总长", 0, 255, 0, width=4)

    def _get_spin_int(self, key: str) -> int:
        sp = self._poll_spinboxes[key]
        return int(sp.get().strip(), 10)

    def _get_combo_val(self, key: str, mapping: list[tuple[str, int]]) -> int:
        cb = self._poll_combos[key]
        text = cb.get()
        for label, val in mapping:
            if f"{val} {label}" == text:
                return val
        return mapping[0][1]

    def _payload_from_ui(self) -> PollSendPayload:
        reset_map = [("不校准", 0), ("校准", 1)]
        door_map = [("关", 0), ("开", 1), ("不控制", 2)]
        _sp = self._get_spin_int("sp_speed") & 0xFFFF
        return PollSendPayload(
            reset_servo_zero=self._get_combo_val("reset", reset_map),
            door_switch=self._get_combo_val("door", door_map),
            servo_speed_hi=(_sp >> 8) & 0xFF,
            servo_speed_lo=_sp & 0xFF,
            light1=self._get_spin_int("light1"),
            light2=self._get_spin_int("light2"),
            light3=self._get_spin_int("light3"),
            light4=self._get_spin_int("light4"),
            light5=self._get_spin_int("light5"),
            brightness=self._get_spin_int("brightness"),
            rfid_power=self._get_spin_int("rfid"),
            write_tool_no=self._get_spin_int("tool_no"),
            tool_class=self._get_spin_int("tool_class"),
            angle=self._get_spin_int("angle"),
            tool_diameter=tuple(self._get_spin_int(f"diam{j}") for j in range(4)),
            tool_pitch=tuple(self._get_spin_int(f"pitch{j}") for j in range(4)),
            usage_time=self._get_spin_int("usage"),
            blade_count=self._get_spin_int("blade"),
            edge_length=self._get_spin_int("edge"),
            shank_diameter=self._get_spin_int("shank"),
            total_length=self._get_spin_int("totlen"),
        )

    def _set_combo_by_val(self, key: str, mapping: list[tuple[str, int]], val: int):
        cb = self._poll_combos[key]
        for label, v in mapping:
            if v == val:
                cb.set(f"{v} {label}")
                return
        cb.set(f"{mapping[0][1]} {mapping[0][0]}")

    def _apply_payload_to_ui(self, p: PollSendPayload):
        self._set_combo_by_val("reset", [("不校准", 0), ("校准", 1)], p.reset_servo_zero)
        self._set_combo_by_val("door", [("关", 0), ("开", 1), ("不控制", 2)], p.door_switch)
        sp_comb = ((p.servo_speed_hi & 0xFF) << 8) | (p.servo_speed_lo & 0xFF)
        sp = self._poll_spinboxes["sp_speed"]
        sp.delete(0, tk.END)
        sp.insert(0, str(sp_comb))
        for k, v in [
            ("light1", p.light1),
            ("light2", p.light2),
            ("light3", p.light3),
            ("light4", p.light4),
            ("light5", p.light5),
            ("brightness", p.brightness),
            ("rfid", p.rfid_power),
            ("tool_no", p.write_tool_no),
            ("tool_class", p.tool_class),
            ("angle", p.angle),
        ]:
            sp = self._poll_spinboxes[k]
            sp.delete(0, tk.END)
            sp.insert(0, str(v))
        for j in range(4):
            sp = self._poll_spinboxes[f"diam{j}"]
            sp.delete(0, tk.END)
            sp.insert(0, str(p.tool_diameter[j]))
        for j in range(4):
            sp = self._poll_spinboxes[f"pitch{j}"]
            sp.delete(0, tk.END)
            sp.insert(0, str(p.tool_pitch[j]))
        for k, v in [
            ("usage", p.usage_time),
            ("blade", p.blade_count),
            ("edge", p.edge_length),
            ("shank", p.shank_diameter),
            ("totlen", p.total_length),
        ]:
            sp = self._poll_spinboxes[k]
            sp.delete(0, tk.END)
            sp.insert(0, str(v))

    def _build_poll_frame_bytes(self) -> bytes:
        """由当前轮询参数组完整帧（FE FE…FA），与「生成整帧并填入下方」一致。"""
        dev = int(self.sb_dev_var.get().strip(), 16) & 0xFF
        cmd = int(self.sb_cmd_var.get().strip(), 16) & 0xFF
        payload = self._payload_from_ui()
        segment = build_poll_send_segment(dev, cmd, payload)
        return build_frame(segment)

    def _fill_from_poll_params(self):
        try:
            frame = self._build_poll_frame_bytes()
            self.sb_segment_text.delete("1.0", tk.END)
            self.sb_segment_text.insert("1.0", _hex_bytes(frame))
        except Exception as e:
            messagebox.showerror("单板测试", str(e))

    def _load_poll_params_from_hex(self):
        try:
            text = self.sb_segment_text.get("1.0", tk.END).strip()
            segment = _segment_from_hex_box(text)
            if len(segment) != POLL_CRC_SEGMENT_LEN or segment[0] != POLL_LENGTH_BYTE:
                messagebox.showwarning(
                    "单板测试",
                    f"指令段须为 {POLL_CRC_SEGMENT_LEN} 字节且首字节为 0x{POLL_LENGTH_BYTE:02X}。",
                )
                return
            data = segment[3:]
            p = PollSendPayload.from_bytes(data)
            self._apply_payload_to_ui(p)
            self.sb_dev_var.set(f"{segment[1]:02X}")
            self.sb_cmd_var.set(f"{segment[2]:02X}")
        except Exception as e:
            messagebox.showerror("单板测试", str(e))

    def _read_response(self) -> bytes:
        port = self.serial_comm.serial_port
        response = bytearray()
        t0 = time.time()
        while time.time() - t0 < 3.0:
            if port.in_waiting:
                response.extend(port.read(port.in_waiting))
                if b"\xFA" in response:
                    time.sleep(0.08)
                    if port.in_waiting:
                        response.extend(port.read(port.in_waiting))
                    break
            time.sleep(0.01)
        return bytes(response)

    def _append_result(self, text: str):
        if not text:
            return
        now = datetime.now()
        ts = f"{now.strftime('%m-%d %H:%M:%S')}.{now.microsecond // 1000:03d}"
        if "\n" in text:
            first, rest = text.split("\n", 1)
            text_out = f"{ts} {first}\n{rest}"
        else:
            text_out = f"{ts} {text}"

        def ui():
            if self.result_text and self.result_text.winfo_exists():
                self.result_text.insert(tk.END, text_out)
                self.result_text.see(tk.END)

        self.main.root.after(0, ui)
        # 同步到主窗口「日志」页（与收发结果框一致）
        if text.strip():
            self.log(f"[单板测试·收发]\n{text_out.rstrip()}", "INFO")

    def _crc_check_send_frame(self):
        """对「发送帧」框内容做 CRC-16/MODBUS 校验；错误则写回正确 CRC（不含 FE FE 的段参与校验）。"""
        try:
            text = self.sb_segment_text.get("1.0", tk.END).strip()
            if not text:
                messagebox.showwarning("单板测试", "请先输入十六进制。")
                return
            raw = parse_hex_bytes(text)
        except ValueError as e:
            messagebox.showerror("单板测试", f"十六进制格式错误: {e}")
            return

        if len(raw) == POLL_CRC_SEGMENT_LEN and raw[0] == POLL_LENGTH_BYTE:
            try:
                crc_calc = crc16_modbus(raw)
                new_frame = build_frame(raw)
            except ValueError as e:
                messagebox.showerror("单板测试", str(e))
                return
            self.sb_segment_text.delete("1.0", tk.END)
            self.sb_segment_text.insert("1.0", _hex_bytes(new_frame))
            self._append_result(
                f"CRC校验(指令段): MODBUS=0x{crc_calc:04X}，已生成完整帧并填入发送框。\n\n"
            )
            messagebox.showinfo(
                "CRC校验",
                f"已根据指令段生成完整帧（MODBUS CRC=0x{crc_calc:04X}）。",
            )
            return

        if len(raw) < 7 or raw[:2] != FRAME_HEADER or raw[-1] != 0xFA:
            messagebox.showwarning(
                "单板测试",
                f"需要完整帧（FE FE…FA），或 {POLL_CRC_SEGMENT_LEN} 字节指令段（首字节 0x{POLL_LENGTH_BYTE:02X}）。",
            )
            return

        segment = raw[2:-3]
        crc_recv = (raw[-3] << 8) | raw[-2]
        crc_calc = crc16_modbus(segment)
        if crc_calc == crc_recv:
            self._append_result(f"CRC校验: 正确 MODBUS=0x{crc_calc:04X}\n\n")
            messagebox.showinfo("CRC校验", f"MODBUS CRC 正确：0x{crc_calc:04X}")
            return

        hi = (crc_calc >> 8) & 0xFF
        lo = crc_calc & 0xFF
        new_frame = raw[:-3] + bytes([hi, lo, 0xFA])
        self.sb_segment_text.delete("1.0", tk.END)
        self.sb_segment_text.insert("1.0", _hex_bytes(new_frame))
        self._append_result(
            f"CRC校验: 已修正 0x{crc_recv:04X} → 0x{crc_calc:04X}\n\n"
        )
        messagebox.showinfo(
            "CRC校验",
            f"CRC 已更新：收到 0x{crc_recv:04X} → 正确 0x{crc_calc:04X}",
        )

    def _parse_raw_protocol(self):
        try:
            text = self.sb_raw_var.get().strip()
            raw = parse_hex_bytes(text)
            if not raw:
                messagebox.showwarning("单板测试", "请在备用发送框中输入十六进制。")
                return
            self._append_result("—— 解析协议（备用发送框 · 按协议文档）——\n")
            frames = parse_all(raw)
            if not frames:
                self._append_result(
                    "未能解析出完整单板帧。需：FE FE 开头、FA 结尾；"
                    "「指令长度」字节等于从该字节到数据末的总字节数；"
                    "CRC-16/MODBUS（不含 FE FE）正确。\n\n"
                )
                return
            for i, fr in enumerate(frames, 1):
                self._append_result(format_single_board_protocol_detail(fr, i) + "\n\n")
        except ValueError as e:
            messagebox.showerror("单板测试", f"十六进制格式错误: {e}")
        except Exception as e:
            messagebox.showerror("单板测试", str(e))

    def _send_built_frame(self):
        if not self.serial_comm.is_connected():
            messagebox.showerror("错误", "请先连接串口")
            return
        try:
            frame = self._build_poll_frame_bytes()
        except Exception as e:
            messagebox.showerror("单板测试", str(e))
            return
        hex_out = _hex_bytes(frame)
        self.sb_segment_text.delete("1.0", tk.END)
        self.sb_segment_text.insert("1.0", hex_out)

        def work():
            try:
                self.log(f"单板测试发送: {hex_out}")
                self._append_result(f"已生成并发送: {hex_out}\n\n")
                out_frames = parse_all(frame)
                for i, fr in enumerate(out_frames, 1):
                    self._append_result(
                        format_single_board_protocol_detail(fr, i) + "\n\n"
                    )
                if not out_frames:
                    self._append_result(
                        "(发送帧未按单板协议解析出完整帧；请核对 FE FE…FA、"
                        "长度字节与段长、MODBUS CRC。)\n\n"
                    )

                with self.serial_comm.port_lock:
                    self.serial_comm.serial_port.write(frame)
                    resp = self._read_response()
                if not resp:
                    self._append_result("未收到响应\n\n")
                    return

                self._append_result(f"收到: {resp.hex().upper()}\n\n")
                frames = parse_all(resp)
                for i, fr in enumerate(frames, 1):
                    self._append_result(
                        format_single_board_protocol_detail(fr, i) + "\n\n"
                    )
                if not frames:
                    self._append_result(
                        "(未按单板协议解析出完整帧；请核对长度字节是否与段长一致、CRC 为 MODBUS。)\n\n"
                    )
            except Exception as e:
                self.log(f"单板测试发送失败: {e}", "ERROR")
                self.main.root.after(
                    0,
                    lambda err=e: messagebox.showerror("单板测试", str(err)),
                )

        threading.Thread(target=work, daemon=True).start()

    def _send_raw_hex(self):
        if not self.serial_comm.is_connected():
            messagebox.showerror("错误", "请先连接串口")
            return

        def work():
            try:
                raw = parse_hex_bytes(self.sb_raw_var.get())
                if not raw:
                    self.main.root.after(
                        0,
                        lambda: messagebox.showwarning("单板测试", "请输入十六进制。"),
                    )
                    return
                hex_out = " ".join(f"{b:02X}" for b in raw)
                self.log(f"单板测试原始发送: {hex_out}")
                self._append_result(f"已发送(原始): {hex_out}\n\n")
                with self.serial_comm.port_lock:
                    self.serial_comm.serial_port.write(raw)
                    resp = self._read_response()
                if not resp:
                    self._append_result("未收到响应\n\n")
                    return
                self._append_result(f"收到: {resp.hex().upper()}\n\n")
                raw_frames = parse_all(resp)
                for i, fr in enumerate(raw_frames, 1):
                    self._append_result(
                        format_single_board_protocol_detail(fr, i) + "\n\n"
                    )
                if not raw_frames:
                    self._append_result(
                        "(未解析出单板帧，可核对原始十六进制或 MODBUS CRC。)\n\n"
                    )
            except Exception as e:
                self.log(f"单板测试原始发送失败: {e}", "ERROR")
                self.main.root.after(
                    0,
                    lambda err=e: messagebox.showerror("单板测试", str(err)),
                )

        threading.Thread(target=work, daemon=True).start()

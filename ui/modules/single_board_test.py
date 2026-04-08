"""
单板测试：直连外设固件；协议见 core.single_board_protocol（CRC-16/MODBUS，与主控无关）。
"""

import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox

from core.single_board_protocol import (
    FRAME_HEADER,
    POLL_SEND_SEGMENT_LEN,
    PollSendPayload,
    build_frame,
    build_poll_send_segment,
    format_frame_lines,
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
        if lb < 1 or 2 + lb + 2 + 1 != len(raw):
            raise ValueError("整帧长度与「指令长度」字节不一致")
        return raw[2 : 2 + lb]
    if len(raw) == POLL_SEND_SEGMENT_LEN and raw[0] == POLL_SEND_SEGMENT_LEN:
        return raw
    raise ValueError(
        "请输入完整帧（FE FE 开头、FA 结尾），或长度为 0x22 的指令段"
    )


def _frame_from_hex_box(text: bytes) -> bytes:
    """得到待发送的完整帧字节。"""
    if (
        len(text) >= 7
        and text[:2] == FRAME_HEADER
        and text[-1] == 0xFA
    ):
        return text
    if len(text) == POLL_SEND_SEGMENT_LEN and text[0] == POLL_SEND_SEGMENT_LEN:
        return build_frame(text)
    raise ValueError(
        "请输入完整帧（FE FE 开头、FA 结尾），或长度为 0x22 的指令段"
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

        quick = ttk.LabelFrame(tab, text="轮询组帧（固定长度 0x22，参数可选）")
        quick.pack(fill=tk.BOTH, padx=10, pady=5)

        q_row = ttk.Frame(quick)
        q_row.pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(q_row, text="指令长度:").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(q_row, text=f"{POLL_SEND_SEGMENT_LEN:02X} (固定)", width=12).pack(
            side=tk.LEFT, padx=4
        )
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

        scroll_wrap = ttk.Frame(quick)
        scroll_wrap.pack(fill=tk.X, padx=4, pady=(0, 6))
        h_wrap = ttk.Frame(scroll_wrap)
        h_wrap.pack(fill=tk.X)
        canvas = tk.Canvas(h_wrap, height=44, highlightthickness=0)
        hsb = ttk.Scrollbar(h_wrap, orient="horizontal", command=canvas.xview)
        inner = ttk.Frame(canvas)
        inner_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _on_inner_configure(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _on_canvas_configure(event):
            canvas.itemconfigure(inner_id, height=event.height)

        inner.bind("<Configure>", _on_inner_configure)
        canvas.bind("<Configure>", _on_canvas_configure)
        canvas.configure(xscrollcommand=hsb.set)
        canvas.pack(side=tk.TOP, fill=tk.X, expand=True)
        hsb.pack(side=tk.BOTTOM, fill=tk.X)

        self._build_poll_fields(inner)

        seg_f = ttk.LabelFrame(tab, text="发送帧")
        seg_f.pack(fill=tk.BOTH, padx=10, pady=5)
        self.sb_segment_text = scrolledtext.ScrolledText(
            seg_f, height=5, font=("Consolas", 10), wrap=tk.WORD
        )
        self.sb_segment_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(seg_btns, text="发送组帧", command=self._send_built_frame).pack(
            side=tk.LEFT, padx=4
        )

        raw_f = ttk.LabelFrame(tab, text="备用发送")
        raw_f.pack(fill=tk.X, padx=10, pady=5)
        self.sb_raw_var = tk.StringVar()
        ttk.Entry(raw_f, textvariable=self.sb_raw_var, width=100).pack(
            padx=8, pady=4, fill=tk.X
        )
        ttk.Button(raw_f, text="发送原始十六进制", command=self._send_raw_hex).pack(
            padx=8, pady=(0, 8), anchor=tk.W
        )

        out_f = ttk.LabelFrame(tab, text="收发结果")
        out_f.pack(fill=tk.BOTH, expand=True, padx=10, pady=8)
        self.result_text = scrolledtext.ScrolledText(
            out_f, height=12, font=("Consolas", 10), wrap=tk.WORD
        )
        self.result_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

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

    def _combo_inline(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        pairs: list[tuple[str, int]],
        default_val: int,
        combo_width: int = 10,
    ):
        f = ttk.Frame(parent)
        f.pack(side=tk.LEFT, padx=(6, 0), pady=2)
        ttk.Label(f, text=label).pack(side=tk.LEFT, padx=(0, 2))
        labels = [f"{v} {t}" for t, v in pairs]
        val_to_label = {v: f"{v} {t}" for t, v in pairs}
        cb = ttk.Combobox(
            f, values=labels, state="readonly", width=combo_width
        )
        cb.set(val_to_label.get(default_val, labels[0]))
        cb.pack(side=tk.LEFT)
        self._poll_combos[key] = cb
        return cb

    def _build_poll_fields(self, inner: ttk.Frame):
        """单行横向排列；字段较多时使用底部横向滚动条。"""
        self._combo_inline(
            inner,
            "reset",
            "舵零",
            [("不校准", 0), ("校准", 1)],
            0,
        )
        self._combo_inline(
            inner,
            "door",
            "门",
            [("关", 0), ("开", 1), ("不控制", 2)],
            0,
        )
        self._spin_inline(inner, "sp_hi", "速H", 0, 255, 0)
        self._spin_inline(inner, "sp_lo", "速L", 0, 255, 0)
        for i in range(1, 6):
            self._spin_inline(inner, f"light{i}", f"L{i}", 0, 4, 0)
        self._spin_inline(inner, "brightness", "亮", 0, 255, 0)
        self._spin_inline(inner, "rfid", "RFID", 0, 20, 0)
        self._spin_inline(inner, "tool_no", "刀号", 0, 5, 0)
        self._spin_inline(inner, "tool_class", "刀类", 0, 255, 0)
        self._spin_inline(inner, "angle", "角", 0, 255, 0)
        for j in range(6):
            self._spin_inline(inner, f"diam{j}", f"d{j}", 0, 255, 0)
        for j in range(6):
            self._spin_inline(inner, f"pitch{j}", f"p{j}", 0, 255, 0)
        self._spin_inline(inner, "blade", "刃数", 0, 255, 0)
        self._spin_inline(inner, "edge", "刃长", 0, 255, 0)
        self._spin_inline(inner, "shank", "柄径", 0, 255, 0)
        self._spin_inline(inner, "totlen", "总长", 0, 255, 0)
        self._spin_inline(inner, "usage", "时间", 0, 255, 0)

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
        return PollSendPayload(
            reset_servo_zero=self._get_combo_val("reset", reset_map),
            door_switch=self._get_combo_val("door", door_map),
            servo_speed_hi=self._get_spin_int("sp_hi"),
            servo_speed_lo=self._get_spin_int("sp_lo"),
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
            tool_diameter=tuple(self._get_spin_int(f"diam{j}") for j in range(6)),
            tool_pitch=tuple(self._get_spin_int(f"pitch{j}") for j in range(6)),
            blade_count=self._get_spin_int("blade"),
            edge_length=self._get_spin_int("edge"),
            shank_diameter=self._get_spin_int("shank"),
            total_length=self._get_spin_int("totlen"),
            usage_time=self._get_spin_int("usage"),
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
        for k, v in [
            ("sp_hi", p.servo_speed_hi),
            ("sp_lo", p.servo_speed_lo),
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
        for j in range(6):
            sp = self._poll_spinboxes[f"diam{j}"]
            sp.delete(0, tk.END)
            sp.insert(0, str(p.tool_diameter[j]))
        for j in range(6):
            sp = self._poll_spinboxes[f"pitch{j}"]
            sp.delete(0, tk.END)
            sp.insert(0, str(p.tool_pitch[j]))
        for k, v in [
            ("blade", p.blade_count),
            ("edge", p.edge_length),
            ("shank", p.shank_diameter),
            ("totlen", p.total_length),
            ("usage", p.usage_time),
        ]:
            sp = self._poll_spinboxes[k]
            sp.delete(0, tk.END)
            sp.insert(0, str(v))

    def _fill_from_poll_params(self):
        try:
            dev = int(self.sb_dev_var.get().strip(), 16) & 0xFF
            cmd = int(self.sb_cmd_var.get().strip(), 16) & 0xFF
            payload = self._payload_from_ui()
            segment = build_poll_send_segment(dev, cmd, payload)
            frame = build_frame(segment)
            self.sb_segment_text.delete("1.0", tk.END)
            self.sb_segment_text.insert("1.0", _hex_bytes(frame))
        except Exception as e:
            messagebox.showerror("单板测试", str(e))

    def _load_poll_params_from_hex(self):
        try:
            text = self.sb_segment_text.get("1.0", tk.END).strip()
            segment = _segment_from_hex_box(text)
            if len(segment) != POLL_SEND_SEGMENT_LEN or segment[0] != POLL_SEND_SEGMENT_LEN:
                messagebox.showwarning(
                    "单板测试",
                    f"指令段须为 {POLL_SEND_SEGMENT_LEN} 字节且首字节为 {POLL_SEND_SEGMENT_LEN:02X}。",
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
        def ui():
            if self.result_text and self.result_text.winfo_exists():
                self.result_text.insert(tk.END, text)
                self.result_text.see(tk.END)

        self.main.root.after(0, ui)

    def _send_built_frame(self):
        if not self.serial_comm.is_connected():
            messagebox.showerror("错误", "请先连接串口")
            return

        def work():
            try:
                text = self.sb_segment_text.get("1.0", tk.END).strip()
                raw = parse_hex_bytes(text)
                frame = _frame_from_hex_box(raw)
                hex_out = _hex_bytes(frame)
                self.log(f"单板测试发送: {hex_out}")
                self._append_result(f"已发送: {hex_out}\n\n")

                self.serial_comm.serial_port.write(frame)
                resp = self._read_response()
                if not resp:
                    self._append_result("未收到响应\n\n")
                    return

                self._append_result(f"收到: {resp.hex().upper()}\n\n")
                frames = parse_all(resp)
                for i, fr in enumerate(frames, 1):
                    self._append_result(format_frame_lines(fr, i) + "\n\n")
                if not frames:
                    self._append_result(
                        "(未按单板协议解析出完整帧；请核对长度字节是否与段长一致、CRC 为 MODBUS。)\n\n"
                    )
            except Exception as e:
                self.log(f"单板测试发送失败: {e}", "ERROR")
                self.main.root.after(
                    0, lambda: messagebox.showerror("单板测试", str(e))
                )

        threading.Thread(target=work, daemon=True).start()

    def _send_raw_hex(self):
        if not self.serial_comm.is_connected():
            messagebox.showerror("错误", "请先连接串口")
            return

        def work():
            try:
                raw = parse_hex_bytes(self.sb_raw_var.get())
                if len(raw) < 7 or raw[:2] != b"\xFE\xFE" or raw[-1] != 0xFA:
                    self.main.root.after(
                        0,
                        lambda: messagebox.showwarning(
                            "单板测试",
                            "原始帧应以 FE FE 开头、以 FA 结尾；长度须满足 2+指令段+2(CRC)+1。",
                        ),
                    )
                    return
                hex_out = " ".join(f"{b:02X}" for b in raw)
                self.log(f"单板测试原始发送: {hex_out}")
                self._append_result(f"已发送(原始): {hex_out}\n\n")
                self.serial_comm.serial_port.write(raw)
                resp = self._read_response()
                if not resp:
                    self._append_result("未收到响应\n\n")
                    return
                self._append_result(f"收到: {resp.hex().upper()}\n\n")
                raw_frames = parse_all(resp)
                for i, fr in enumerate(raw_frames, 1):
                    self._append_result(format_frame_lines(fr, i) + "\n\n")
                if not raw_frames:
                    self._append_result(
                        "(未解析出单板帧，可核对原始十六进制或 MODBUS CRC。)\n\n"
                    )
            except Exception as e:
                self.log(f"单板测试原始发送失败: {e}", "ERROR")
                self.main.root.after(
                    0, lambda: messagebox.showerror("单板测试", str(e))
                )

        threading.Thread(target=work, daemon=True).start()

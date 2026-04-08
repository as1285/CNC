"""
单板测试：直连外设固件；协议见 core.single_board_protocol（CRC-16/MODBUS，与主控无关）。
"""

import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox

from core.single_board_protocol import (
    POLL_SEND_SEGMENT_LEN,
    build_frame,
    default_poll_send_segment,
    format_frame_lines,
    parse_all,
    parse_hex_bytes,
)


class SingleBoardTestModule:
    def __init__(self, main_window):
        self.main = main_window
        self.serial_comm = main_window.serial_comm
        self.log = main_window.log
        self.result_text = None

    def create_tab(self):
        tab = ttk.Frame(self.main.notebook)
        self.main.notebook.add(tab, text="单板测试")

        hint = (
            "帧格式: FE FE | 指令长度 | 设备id | 指令CMD | 数据… | CRC高位 | CRC低位 | FA\n"
            "• CRC-16/MODBUS，校验范围不含 FE FE（从「指令长度」字节起至数据末字节）。\n"
            "• 指令长度字节 = 从该字节到数据区末尾的总字节数（含自身）。与主控测试 CRC 完全独立。"
        )
        ttk.Label(tab, text=hint, wraplength=920, justify=tk.LEFT).pack(
            anchor=tk.W, padx=10, pady=(8, 4)
        )

        quick = ttk.LabelFrame(tab, text="快捷组帧（自动补零）")
        quick.pack(fill=tk.X, padx=10, pady=5)
        q1 = ttk.Frame(quick)
        q1.pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(q1, text="指令长度(HEX):").pack(side=tk.LEFT, padx=(0, 4))
        self.sb_len_var = tk.StringVar(value=f"{POLL_SEND_SEGMENT_LEN:02X}")
        ttk.Entry(q1, textvariable=self.sb_len_var, width=5).pack(side=tk.LEFT, padx=4)
        ttk.Label(q1, text="设备id:").pack(side=tk.LEFT, padx=(12, 4))
        self.sb_dev_var = tk.StringVar(value="01")
        ttk.Entry(q1, textvariable=self.sb_dev_var, width=5).pack(side=tk.LEFT, padx=4)
        ttk.Label(q1, text="指令CMD:").pack(side=tk.LEFT, padx=(8, 4))
        self.sb_cmd_var = tk.StringVar(value="01")
        ttk.Entry(q1, textvariable=self.sb_cmd_var, width=5).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            q1, text="生成指令段并填入下方", command=self._fill_quick_segment
        ).pack(side=tk.LEFT, padx=12)

        seg_f = ttk.LabelFrame(tab, text="指令段（十六进制，从「指令长度」首字节到数据末；首字节须等于本段总字节数）")
        seg_f.pack(fill=tk.BOTH, padx=10, pady=5)
        self.sb_segment_text = scrolledtext.ScrolledText(
            seg_f, height=5, font=("Consolas", 10), wrap=tk.WORD
        )
        self.sb_segment_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(
            seg_btns, text="填入轮询示例(22 01 01+补零)", command=self._fill_poll_example
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(seg_btns, text="发送组帧", command=self._send_built_frame).pack(
            side=tk.LEFT, padx=4
        )

        raw_f = ttk.LabelFrame(tab, text="原始整帧发送（已含 FE FE … CRC … FA）")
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
            out_f, height=18, font=("Consolas", 10), wrap=tk.WORD
        )
        self.result_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

    def _fill_poll_example(self):
        seg = default_poll_send_segment()
        hx = " ".join(f"{b:02X}" for b in seg)
        self.sb_segment_text.delete("1.0", tk.END)
        self.sb_segment_text.insert("1.0", hx)

    def _fill_quick_segment(self):
        try:
            lb = int(self.sb_len_var.get().strip(), 16) & 0xFF
            dev = int(self.sb_dev_var.get().strip(), 16) & 0xFF
            cmd = int(self.sb_cmd_var.get().strip(), 16) & 0xFF
            if lb < 3:
                messagebox.showwarning("单板测试", "指令长度至少为 3（长度+设备+CMD）")
                return
            pad = lb - 1 - 2
            if pad < 0:
                return
            body = bytes([dev, cmd]) + bytes(pad)
            segment = bytes([lb]) + body
            if len(segment) != lb:
                messagebox.showerror("单板测试", "内部长度错误")
                return
            hx = " ".join(f"{b:02X}" for b in segment)
            self.sb_segment_text.delete("1.0", tk.END)
            self.sb_segment_text.insert("1.0", hx)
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
                segment = parse_hex_bytes(text)
                frame = build_frame(segment)
                hex_out = " ".join(f"{b:02X}" for b in frame)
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

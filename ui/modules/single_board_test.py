"""
单板测试：直连外设固件，使用 core.single_board_protocol 组帧/解析（与主控协议字段顺序不同）。
"""

import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox

from core.single_board_protocol import (
    build_frame,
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
            "协议帧: FE FE | 源/设备地址 | 序号 | 消息类型 | 数据长度 | 载荷 | CRC16 | FA\n"
            "（与主控页的「消息ID+序号+长度」布局不同；CRC 算法与工具内其它模块一致。）"
        )
        ttk.Label(tab, text=hint, wraplength=920, justify=tk.LEFT).pack(
            anchor=tk.W, padx=10, pady=(8, 4)
        )

        build_f = ttk.LabelFrame(tab, text="组帧发送")
        build_f.pack(fill=tk.X, padx=10, pady=5)

        row1 = ttk.Frame(build_f)
        row1.pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(row1, text="源/地址(HEX):").pack(side=tk.LEFT, padx=(0, 4))
        self.sb_source_var = tk.StringVar(value="01")
        ttk.Entry(row1, textvariable=self.sb_source_var, width=6).pack(side=tk.LEFT, padx=4)
        ttk.Label(row1, text="序号(HEX):").pack(side=tk.LEFT, padx=(12, 4))
        self.sb_seq_var = tk.StringVar(value="00")
        ttk.Entry(row1, textvariable=self.sb_seq_var, width=6).pack(side=tk.LEFT, padx=4)
        ttk.Label(row1, text="消息类型(HEX):").pack(side=tk.LEFT, padx=(12, 4))
        self.sb_msg_type_var = tk.StringVar(value="00")
        ttk.Entry(row1, textvariable=self.sb_msg_type_var, width=6).pack(side=tk.LEFT, padx=4)
        self.sb_auto_inc_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row1, text="发送成功后序号+1", variable=self.sb_auto_inc_var
        ).pack(side=tk.LEFT, padx=16)

        row2 = ttk.Frame(build_f)
        row2.pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(row2, text="载荷:").pack(side=tk.LEFT, anchor=tk.N)
        self.sb_payload_ascii_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            row2, text="载荷为 ASCII 文本", variable=self.sb_payload_ascii_var
        ).pack(side=tk.LEFT, padx=8)
        self.sb_payload_var = tk.StringVar()
        ttk.Entry(row2, textvariable=self.sb_payload_var, width=70).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=4
        )
        ttk.Label(
            row2,
            text="（十六进制时用空格分隔，如 24 58）",
            font=("Segoe UI", 8),
        ).pack(side=tk.LEFT)

        row3 = ttk.Frame(build_f)
        row3.pack(fill=tk.X, padx=8, pady=6)
        ttk.Button(row3, text="发送组帧", command=self._send_built_frame).pack(side=tk.LEFT, padx=4)

        raw_f = ttk.LabelFrame(tab, text="原始帧发送（已含完整 FE FE … FA）")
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
            out_f, height=22, font=("Consolas", 10), wrap=tk.WORD
        )
        self.result_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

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
                src = int(self.sb_source_var.get().strip(), 16)
                seq = int(self.sb_seq_var.get().strip(), 16) % 256
                mtype = int(self.sb_msg_type_var.get().strip(), 16) % 256
                if self.sb_payload_ascii_var.get():
                    raw = self.sb_payload_var.get().encode("utf-8", errors="replace")
                else:
                    raw = parse_hex_bytes(self.sb_payload_var.get())
                frame = build_frame(src, seq, mtype, raw)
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
                        "(未按单板协议解析出完整帧，请核对原始字节或协议文档字段顺序。)\n\n"
                    )

                if self.sb_auto_inc_var.get():
                    nxt = (seq + 1) % 256
                    self.main.root.after(
                        0, lambda: self.sb_seq_var.set(f"{nxt:02X}")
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
                if len(raw) < 9 or raw[:2] != b"\xFE\xFE" or raw[-1] != 0xFA:
                    self.main.root.after(
                        0,
                        lambda: messagebox.showwarning(
                            "单板测试", "原始帧应以 FE FE 开头、以 FA 结尾且长度足够。"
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
                        "(未解析出单板帧，可仅核对原始十六进制。)\n\n"
                    )
            except Exception as e:
                self.log(f"单板测试原始发送失败: {e}", "ERROR")
                self.main.root.after(
                    0, lambda: messagebox.showerror("单板测试", str(e))
                )

        threading.Thread(target=work, daemon=True).start()

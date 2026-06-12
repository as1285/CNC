    def _send_dollar_param(self, key: str, var: tk.StringVar) -> None:
        """发送 $key=value 形式的 RFID/刀库参数字符串（如 $43=50）。"""
        v = (var.get() or "").strip()
        if not v:
            return
        self.send_command(f"${key}={v}")
    
    def change_tool(self):
        """换刀"""
        tool_number = self.tool_number_var.get()
        if tool_number:
            self.send_command(f"T{tool_number}")

    def _stop_door_open_close_auto_test(self) -> None:
        """停止开门关门自动测试（后台线程内会尽快退出）。"""
        self._door_auto_stop.set()
        self.log("刀库门自动测试: 已请求停止", "INFO")

    def _start_door_open_close_auto_test(self) -> None:
        """按间隔与次数循环发送 M117 开门、M118 关门（每轮先开后关）。"""
        if self._door_auto_thread is not None and self._door_auto_thread.is_alive():
            self.log("刀库门自动测试已在运行中", "WARNING")
            return
        try:
            interval_ms = int(float((self._door_auto_interval_ms.get() or "1000").strip()))
        except ValueError:
            interval_ms = 1000
        interval_ms = max(50, min(interval_ms, 600_000))
        try:
            n = int(float((self._door_auto_repeat_count.get() or "1").strip()))
        except ValueError:
            n = 1
        n = max(1, min(n, 10_000))
        interval_sec = interval_ms / 1000.0

        self._door_auto_stop.clear()

        def worker() -> None:
            try:
                for i in range(n):
                    if self._door_auto_stop.is_set():
                        self.log(f"刀库门自动测试: 在第 {i + 1}/{n} 轮前已停止", "INFO")
                        break
                    self.log(f"刀库门自动测试: 第 {i + 1}/{n} 轮 — 开门 M117", "INFO")
                    self.send_command("M117")
                    if self._door_auto_stop.wait(interval_sec):
                        break
                    self.log(f"刀库门自动测试: 第 {i + 1}/{n} 轮 — 关门 M118", "INFO")
                    self.send_command("M118")
                    if i < n - 1 and self._door_auto_stop.wait(interval_sec):
                        break
                else:
                    self.log("刀库门自动测试: 全部轮次已完成", "INFO")
            except Exception as e:
                self.log(f"刀库门自动测试异常: {e}", "ERROR")
            finally:
                self._door_auto_stop.set()

        self._door_auto_thread = threading.Thread(
            target=worker, daemon=True, name="DoorOpenCloseAutoTest"
        )
        self._door_auto_thread.start()
        self.log(
            f"刀库门自动测试: 已启动（间隔 {interval_ms} ms，共 {n} 轮，每轮 M117→M118）",
            "INFO",
        )
    
    def _send_feed_override_g1(self, axis: str, sign: int) -> None:
        """进给倍率区：单轴增量直线切削 G91 G1（带 F，受进给倍率影响）。"""
        step = self._feed_ov_step_var.get().strip()
        fv = self._feed_ov_f_var.get().strip()
        if not step or not fv:
            return
        try:
            float(step)
            float(fv)
        except ValueError:
            self.log("增量移动: 步距与 F 须为数字", "WARNING")
            return
        if axis not in ("X", "Y", "Z", "A"):
            return
        coord = f"{axis}{step}" if sign > 0 else f"{axis}-{step}"
        self.send_command(f"G21 G91 G1 {coord} F{fv}")

    def spindle_forward(self):
        """主轴正转"""
        speed = self.spindle_speed_var.get()
        if speed:
            self.send_command(f"M03 S{speed}")
    
    def start_probe(self):
        """开始探测"""
        distance = self.probe_distance_var.get()
        feed = self.probe_feed_var.get()
        if distance and feed:
            self.send_command(f"G38.2 G91 Z-{distance} F{feed}")
    
    def jog_move(self):
        """点动移动（含 A 轴角度，正负均可；速度对应 G 代码 F，等价 $J=G21G91…）"""
        x = self.jog_x_var.get().strip()
        y = self.jog_y_var.get().strip()
        z = self.jog_z_var.get().strip()
        a = self.jog_a_var.get().strip()
        speed = self.motion_jog_speed_var.get().strip()
        if not speed:
            return
        if x == "" or y == "" or z == "" or a == "":
            return
        # 等价于 G91 增量：$J=G21G91X…Y…Z…A…F…（例：A100 F100 → …A100…F100）
        self.send_command(f"$J=G21G91X{x}Y{y}Z{z}A{a}F{speed}")
    
    def jog_stop(self):
        """点动停止"""
        # 发送固定的点动停止指令
        # FE FE 04 00 01 85 D7 1C FA
        # 注意：这里使用chr(0x85)作为命令，send_command会自动处理序列号和CRC
        self.send_command(chr(0x85))

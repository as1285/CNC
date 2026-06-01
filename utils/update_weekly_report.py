"""更新软件部门周报 Excel（按 5.22 模板格式）。"""
from pathlib import Path

import openpyxl

path = Path(__file__).resolve().parents[1] / "软件部门周报-唐冬 -5.22.xlsx"
wb = openpyxl.load_workbook(path)
ws = wb.active

ws["C6"].value = (
    "5/18：机器参数独立页($$ 协议表+解析)，稳定性测试按外设部件拆分主控 M 指令预设\n"
    "5/19：稳定性安全停机(锁定/急停自动停测)、串口断开自动停测；日志页实时日志每50行写入 log/\n"
    "5/20：稳定性 XYZ 轴 G91 移动配置；主控测试实时消息使用实时序号\n"
    "5/21：稳定性测试 Word 报告导出\n"
    "5/22：外设「虎钳」M241/M242/M243 队列 + 0xE4/0xE5/0xE6 实时；主轴页刀柄 M233/M234 与 0xD8/0xD9 右置并列\n"
    "5/22：进给/主轴倍率实时单字节 0xC0–0xD7；新增「实时指令测试」页并移除「导入用例」\n"
    "5/22：副控制器排渣螺杆启停/方向队列与实时左右并列(2行布局)；外设测试结果 PanedWindow 加宽约55%\n"
    "5/22：OTA 自动化仅保留 AB 区反复升级；开发板进入升级模式指令移页面底部；日志实时监控连接后默认开启"
)

ws["C7"].value = (
    "机器信息/参数/外设/稳定性/实时指令测试共用协议解析、队列/实时双序号与 Latin-1 单字节载荷规范\n"
    "稳定性固件场景覆盖刀库门、喷淋、吹渣、排渣等；外设页集中虎钳、刀柄、倍率、副控排渣螺杆等队列/实时对照\n"
    "修复实时 chr(0xE4) 等 UTF-8 误编码、PanedWindow 分隔条算法导致测试结果区过窄等问题\n"
    "新增 utils/e2e_testcase_docx.py、e2e_testcase_xlsx.py，支持全流程核心测试用例导出 Word/Excel"
)

ws["A10"].value = "虎钳实时指令 0xE4/0xE5 组帧"
ws["B10"].value = "chr(0xE4).encode('utf-8') 变为 C3 A4 两字节，设备期望 FE FE 04 … 01 E4"
ws["C10"].value = "已解决"
ws["D10"].value = (
    "实时消息载荷用 Latin-1 或 bytes([0xE4])；send_command 与 serial_communication 统一处理。"
    "外设测试结果区：队列横排挤掉实时列、sashpos 误用 max 致宽屏右侧仅约520px，"
    "已改 LabelFrame 左右分栏 + grid，默认右侧约55%"
)
ws["E10"].value = "否"

ws["B13"].value = (
    "稳定性长测需同时处理：预设命令追加、设备锁定/急停检测、串口断开停测、队列与实时序号分离\n"
    "主控 FE FE：整帧 CRC 通过 ≈ 业务成功；0x04 实时单字节载荷不能用 UTF-8 编码 ≥0x80 的字节\n"
    "外设 UI：横向 pack 一排按钮易挤掉并列区域，复杂对照区宜 LabelFrame 左右分栏 + grid 换行\n"
    "联调时先看「测试结果」完整十六进制帧(载荷长度/CRC)，再改 UI；长测前确认序号与解锁状态"
)

ws["B19"].value = (
    "全流程 E2E 核心用例(不含主控协议帧)在 CNC4.0 串口工具各标签页的现场回归与记录\n"
    "虎钳/排渣螺杆/倍率队列与实时通道对照联调，测试结果 hex 归档\n"
    "RFID 自动写入与稳定性长测并行时的串口锁、task_done/回调时序评估"
)

wb.save(path)
print(f"已更新: {path}")

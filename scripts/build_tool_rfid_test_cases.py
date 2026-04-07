"""生成刀库 RFID 排列组合用例 Excel（5 刀位 × 四类场景 + 顺序双步）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
from utils.crc_utils import calculate_crc


def queue_frame_hex(gcode: str) -> str:
    p = gcode.encode("ascii")
    body = bytes([0xFE, 0xFE, 0x01, 0x00, len(p)]) + p
    crc = calculate_crc(body)
    full = body + crc.to_bytes(2, "big") + b"\xFA"
    return " ".join(f"{b:02X}" for b in full)


def main():
    rows = []

    for n in range(1, 6):
        rows.append(
            {
                "标题": f"刀具RFID-标签与记录一致-刀位{n}",
                "场景分类": "标签与记录一致",
                "刀位": n,
                "协议帧": queue_frame_hex(f"T{n}"),
                "预置条件": f"刀位{n}已装刀；系统记录与 RFID 标签内容一致。",
                "发送说明": "队列 CMD：换刀/指向刀位（读/校验类流程的前置定位，可再配合 $T/$A 做全库校验）。",
                "期望与判据": "应答为一致/无需写标签；无写标签失败重试风暴（可从响应间隔、载荷是否反复出现写失败判断）。",
            }
        )

    for n in range(1, 6):
        rows.append(
            {
                "标题": f"刀具RFID-记录不一致同步-刀位{n}",
                "场景分类": "记录不一致同步",
                "刀位": n,
                "协议帧": queue_frame_hex(f"T{n}"),
                "预置条件": f"刀位{n}：系统记录与真实 RFID 标签不一致（故意预置差异）。",
                "发送说明": "先发定位类 T{n}，再按产品定义发「同步/读标签/写标签」类 CMD（与固件约定一致）。单条用例仅示例 T{n}，其余 CMD 请在同场景下追加行。",
                "期望与判据": "出现写标签/同步执行结果；最终系统记录与标签一致。",
            }
        )

    for n in range(1, 6):
        rows.append(
            {
                "标题": f"刀具RFID-无刀保护-刀位{n}",
                "场景分类": "无刀保护",
                "刀位": n,
                "协议帧": queue_frame_hex("M127"),
                "预置条件": f"刀位{n}无物理刀具（空位）。",
                "发送说明": "队列 CMD：M127（会触发 RFID 读写的典型路径；可按固件改为 M127 Cx Ty 等带参形式并另存用例行）。",
                "期望与判据": "应答为无刀/跳过类状态或明确错误码；不应长时间无响应。",
            }
        )

    for n in range(1, 6):
        rows.append(
            {
                "标题": f"刀具RFID-动作顺序-刀位{n}-步骤1舵机/摆臂",
                "场景分类": "动作顺序",
                "刀位": n,
                "协议帧": queue_frame_hex("M119"),
                "预置条件": f"需定位到刀位{n}的组合流程：先运动类、再读标签。",
                "发送说明": "步骤1：M119 摆臂内摆（可按产品改为 M120 或其它舵机/定位指令）。",
                "期望与判据": "记录本帧响应时间戳；步骤2 见下一用例「步骤2」。运动完成类应答应先于读标签结果。",
            }
        )
        rows.append(
            {
                "标题": f"刀具RFID-动作顺序-刀位{n}-步骤2读标签",
                "场景分类": "动作顺序",
                "刀位": n,
                "协议帧": queue_frame_hex(f"T{n}"),
                "预置条件": f"紧接「步骤1」成功后执行（同一刀位{n}）。",
                "发送说明": "步骤2：T{n} 或读标签类 CMD（与固件一致）。若步骤1用换刀定位，可改为 M127/$T 等。",
                "期望与判据": "串口侧：运动完成类应答早于读标签/数据类结果，无顺序颠倒。",
            }
        )

    # 全库读校验（不区分刀位）
    rows.append(
        {
            "标题": "刀具RFID-标签与记录一致-全刀位读校验-$T",
            "场景分类": "标签与记录一致",
            "刀位": "全库",
            "协议帧": queue_frame_hex("$T"),
            "预置条件": "各刀位记录与标签均一致（5 刀位刀库）。",
            "发送说明": "发 $T 获取刀库信息（读/校验类）。",
            "期望与判据": "一致/无需写标签；无异常重试风暴。",
        }
    )
    rows.append(
        {
            "标题": "刀具RFID-标签与记录一致-全刀位读校验-$A",
            "场景分类": "标签与记录一致",
            "刀位": "全库",
            "协议帧": queue_frame_hex("$A"),
            "预置条件": "各刀位记录与标签均一致。",
            "发送说明": "发 $A 读取全部刀信息。",
            "期望与判据": "应答完整；无写标签重试风暴。",
        }
    )

    out = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "主控固件的测试用例_刀库RFID排列组合.xlsx",
    )
    df = pd.DataFrame(rows)
    df.to_excel(out, index=False)
    print("Wrote:", out, "rows:", len(rows))


if __name__ == "__main__":
    main()

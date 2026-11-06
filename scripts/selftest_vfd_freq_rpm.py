"""离线自测：变频器频率 ↔ 主轴转速换算。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_jst_hxl() -> None:
    """断言 JST/HXL：18000 rpm ↔ 300 Hz，寄存器 30000。"""
    from utils.vfd_freq_rpm import hz_to_register, hz_to_rpm, rpm_to_hz

    assert abs(rpm_to_hz(18000, "jst_hxl") - 300.0) < 1e-9
    assert abs(hz_to_rpm(300, "jst_hxl") - 18000.0) < 1e-9
    assert abs(rpm_to_hz(12000, "jst_hxl") - 200.0) < 1e-9
    assert hz_to_register(300.0) == 30000
    _ok("JST/HXL 18000<->300Hz")


def test_dc_and_clamp() -> None:
    """断言德磁 4 极换算，以及高转速 599 Hz 钳位。"""
    from utils.vfd_freq_rpm import DC_HZ_CLAMP, hz_to_rpm, rpm_to_hz

    assert abs(rpm_to_hz(12000, "dc") - 400.0) < 1e-9
    assert abs(hz_to_rpm(400, "dc") - 12000.0) < 1e-9
    assert abs(rpm_to_hz(17969, "dc") - (17969 / 30.0)) < 1e-9
    assert abs(rpm_to_hz(17970, "dc") - DC_HZ_CLAMP) < 1e-9
    assert abs(rpm_to_hz(18000, "dc") - DC_HZ_CLAMP) < 1e-9
    # 反算不做钳位还原
    assert abs(hz_to_rpm(599.0, "dc") - 17970.0) < 1e-9
    _ok("德磁DC 换算与 599Hz 钳位")


def test_formatters() -> None:
    """断言输出格式。"""
    from utils.vfd_freq_rpm import format_hz, format_rpm

    assert format_hz(300) == "300.00"
    assert format_rpm(18000.0) == "18000"
    assert format_rpm(17970.5) == "17970.50"
    _ok("格式化")


def main() -> int:
    """跑全部断言。"""
    test_jst_hxl()
    test_dc_and_clamp()
    test_formatters()
    print("all passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

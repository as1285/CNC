"""离线自测：产测平台 SN / 结果提交的本地校验。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.lab_platform import (
    lab_base_urls,
    rows_from_payload,
    submit_sn_binding,
    submit_test_result,
)


def _ok(msg: str) -> None:
    print(f"[PASS] {msg}")


def test_urls_and_rows() -> None:
    """断言默认地址可被配置覆盖，记录列表能从 data 里解开。"""
    assert lab_base_urls({})[0].startswith("http://")
    assert lab_base_urls({"lab_base_urls": ["http://10.0.0.8:9/"]}) == (
        "http://10.0.0.8:9",
    )
    rows = rows_from_payload({"data": [{"machine_sn": "A1"}]})
    assert rows == [{"machine_sn": "A1"}]
    _ok("lab urls and rows")


def test_local_validation() -> None:
    """空 SN 在发出请求前就被拒绝。"""
    ok, msg = submit_sn_binding({"machine_sn": "  "})
    assert not ok and "不能为空" in msg
    ok, msg = submit_test_result({"sn": "", "module": "整机", "project": "急停测试", "result": "Pass"})
    assert not ok and "sn不能为空" in msg
    _ok("lab local validation")


def test_ui_wire() -> None:
    """生产测试页不再挂 SN 绑定和结果提交。"""
    src = (ROOT / "ui" / "modules" / "production_test.py").read_text(encoding="utf-8")
    assert "SN绑定" not in src and "填写测试结果" not in src
    _ok("production page has no lab buttons")


def main() -> int:
    test_urls_and_rows()
    test_local_validation()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""离线自测：机器参数默认值表与协议表一致性。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    print(f"[PASS] {msg}")


def test_default_machine_params() -> None:
    from core.machine_param_settings import (
        DEFAULT_MACHINE_PARAM_VALUES,
        MACHINE_PARAM_DOLLAR_DESC,
        iter_default_machine_param_commands,
        iter_machine_param_spec_rows,
    )

    rows = dict(iter_machine_param_spec_rows())
    assert 50 in rows and "A 轴" in rows[50]
    assert 50 in MACHINE_PARAM_DOLLAR_DESC
    # 默认表覆盖协议表全部项
    missing = sorted(set(rows) - set(DEFAULT_MACHINE_PARAM_VALUES))
    assert not missing, missing
    extra = sorted(set(DEFAULT_MACHINE_PARAM_VALUES) - set(rows))
    assert not extra, extra
    assert DEFAULT_MACHINE_PARAM_VALUES[0] == "20"
    assert DEFAULT_MACHINE_PARAM_VALUES[49] == "0"
    assert DEFAULT_MACHINE_PARAM_VALUES[50] == "0"
    assert DEFAULT_MACHINE_PARAM_VALUES[130] == "200.000"
    assert DEFAULT_MACHINE_PARAM_VALUES[210] == "2.000"
    cmds = iter_default_machine_param_commands()
    assert cmds[0] == "$0=20"
    assert "$50=0" in cmds
    assert cmds == sorted(cmds, key=lambda c: int(c.split("=")[0][1:]))
    ui = (ROOT / "ui" / "modules" / "machine_params.py").read_text(encoding="utf-8")
    assert "填入默认值" in ui
    assert "写入全部默认值" in ui
    assert "_on_fill_defaults" in ui
    assert "_on_write_defaults" in ui
    _ok(f"default machine params {len(DEFAULT_MACHINE_PARAM_VALUES)} items + UI")


def main() -> int:
    test_default_machine_params()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

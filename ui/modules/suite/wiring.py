"""测试项名 → 控制器 / Runner 的接线表。

每个工厂收一个 ``WiringContext``，返回遵守调度协议的对象。Runner 和场景模块在工厂里才
导入，打开页面时只建本页要用的项。
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from utils.suite_registry import RFID_ITEM_NAME, SCREEN_SN_ITEM_NAME


@dataclass(frozen=True)
class WiringContext:
    """建控制器要用到的页面资源。"""

    send_sync: Callable
    executor: object
    parent: object
    # tag -> 带 [tag] 前缀的日志回调
    tag_log: Callable[[str], Callable[[str], None]]


# MS 位循环外设项：位号与正反指令对齐外设测试页；(项名, 日志标签, Runner 参数)
# 虎钳 allow_missing_bit：VCS 停在 2/3/6 或缺位时按间隔开环发令，不能空等 0/1。
MS_CYCLE_SPECS: tuple[tuple[str, str, dict], ...] = (
    (
        "主轴刀柄自动测试",
        "主轴刀柄",
        # CM: 0松=M234，1紧=M233。cmd_set_1 必须是把该位置成 1 的指令。
        dict(bit_index=28, cmd_set_1="M233", cmd_set_0="M234", label_1="紧刀", label_0="松刀"),
    ),
    (
        "探针自动测试",
        "探针",
        dict(bit_index=29, cmd_set_1="M122", cmd_set_0="M121", label_1="下移", label_0="上移"),
    ),
    (
        "刀库门自动测试",
        "刀库门",
        dict(
            bit_index=27,
            cmd_set_1="M117",
            cmd_set_0="M118",
            label_1="开门",
            label_0="关门",
            timeout_sec=45.0,
        ),
    ),
    (
        "虎钳自动测试",
        "虎钳",
        dict(
            bit_index=37,
            cmd_set_1="M242",
            cmd_set_0="M241",
            label_1="夹紧",
            label_0="松开",
            interval_ms=3000,
            timeout_sec=30.0,
            settle_values=(0, 1, 6),
            allow_missing_bit=True,
        ),
    ),
)

# 辅助设备步骤序列：风扇 / 吸盘 / 灯光逐个开关（不含喷淋、吹渣、主轴喷气）
AUX_DEVICE_STEPS: tuple[tuple[str, str], ...] = (
    ("空气净化风扇开", "M102"),
    ("空气净化风扇关", "M103"),
    ("真空吸盘开", "M125"),
    ("真空吸盘关", "M126"),
    ("照明灯开", "M138"),
    ("照明灯关", "M139"),
    ("状态灯红色", "M244"),
    ("状态灯蓝色", "M245"),
    ("状态灯绿色", "M246"),
    ("主轴灯光开", "M247"),
    ("主轴灯光关", "M248"),
)

# 返回 PrincipleReport 的回归项：项名 → 日志标签
PRINCIPLE_TAGS: dict[str, str] = {
    "主轴原理回归": "主轴原理",
    "刀库原理回归": "刀库原理",
    "5.3换刀过程互锁": "换刀互锁",
    "对刀原理回归": "对刀原理",
    "第四轴原理回归": "第四轴原理",
    "虎钳原理回归": "虎钳原理",
    "辅助设备原理回归": "辅助原理",
    "排渣螺杆原理回归": "排渣原理",
    "子模块通信丢包率": "丢包率",
}


def principle_functions() -> dict[str, Callable]:
    """回归项 → 执行函数。必须写成普通 import，打包工具才找得到这些模块。"""
    from utils.branch53_regression_auto import run_toolchange_interlock
    from utils.packet_loss_stability_auto import run_packet_loss_stability
    from utils.peripheral_principle_auto import (
        run_aux_principle,
        run_chip_auger_principle,
        run_fourth_axis_principle,
        run_magazine_principle,
        run_tool_setting_principle,
        run_vise_principle,
    )
    from utils.spindle_principle_auto import run_spindle_principle_auto

    return {
        "主轴原理回归": run_spindle_principle_auto,
        "刀库原理回归": run_magazine_principle,
        "5.3换刀过程互锁": run_toolchange_interlock,
        "对刀原理回归": run_tool_setting_principle,
        "第四轴原理回归": run_fourth_axis_principle,
        "虎钳原理回归": run_vise_principle,
        "辅助设备原理回归": run_aux_principle,
        "排渣螺杆原理回归": run_chip_auger_principle,
        "子模块通信丢包率": run_packet_loss_stability,
    }


def _screen_sn(ctx: WiringContext):
    """小屏 SN / 硬件版本。"""
    from ui.modules.suite_runners import _ScreenSnHwRunner

    return _ScreenSnHwRunner(ctx.send_sync, parent=ctx.parent, on_log=ctx.tag_log("小屏SN"))


def _rfid(ctx: WiringContext):
    """RFID 写入读回：core.controllers 状态机，依赖串口 RX 分发 toolData。"""
    from core.controllers import RFIDWriteReadTestController

    ctrl = RFIDWriteReadTestController(ctx.executor)
    ctrl.setParent(ctx.parent)
    ctrl.progress.connect(ctx.tag_log("RFID"))
    return ctrl


def _ms_cycle(tag: str, spec: dict):
    """按 MS 位反向发令的循环项。"""

    def build(ctx: WiringContext):
        """建 Runner。"""
        from ui.modules.suite_runners import _MsBitCycleRunner

        kw = dict(cycles=1, settle_values=(0, 1), parent=ctx.parent, on_log=ctx.tag_log(tag))
        return _MsBitCycleRunner(ctx.send_sync, **{**kw, **spec})

    return build


def _principle(name: str, tag: str):
    """返回 PrincipleReport 的回归项。"""

    def build(ctx: WiringContext):
        """建 Runner。"""
        from ui.modules.suite_runners import _FnReportRunner

        return _FnReportRunner(
            ctx.send_sync,
            run_fn=principle_functions()[name],
            parent=ctx.parent,
            on_log=ctx.tag_log(tag),
            name=name,
        )

    return build


def _spindle_speed(ctx: WiringContext):
    """主轴转速场景。"""
    from ui.modules.suite_runners import _SpindleSpeedRunner

    return _SpindleSpeedRunner(
        ctx.send_sync, base_rpm=3000, parent=ctx.parent, on_log=ctx.tag_log("主轴转速")
    )


def _feed_override(ctx: WiringContext):
    """进给倍率。"""
    from ui.modules.suite_runners import _FeedOverrideRunner
    from utils.feed_override_auto import run_feed_override_auto

    return _FeedOverrideRunner(
        ctx.send_sync,
        run_fn=run_feed_override_auto,
        parent=ctx.parent,
        on_log=ctx.tag_log("进给倍率"),
        name="FeedOverride",
    )


def _tool_change(ctx: WiringContext):
    """反复换刀。"""
    from ui.modules.suite_runners import _ToolChangeCycleRunner

    return _ToolChangeCycleRunner(ctx.send_sync, parent=ctx.parent, on_log=ctx.tag_log("换刀"))


def _fourth_axis(ctx: WiringContext):
    """第四轴往返丢步。"""
    from ui.modules.suite_runners import _FnReportRunner, run_fourth_axis_spot_check

    return _FnReportRunner(
        ctx.send_sync,
        run_fn=run_fourth_axis_spot_check,
        parent=ctx.parent,
        on_log=ctx.tag_log("第四轴"),
        name="FourthAxisSpot",
    )


def _aux_devices(ctx: WiringContext):
    """辅助设备逐个开关。"""
    from ui.modules.suite_runners import _StepListRunner

    return _StepListRunner(
        ctx.send_sync,
        list(AUX_DEVICE_STEPS),
        cycles=1,
        interval_ms=1200,
        parent=ctx.parent,
        on_log=ctx.tag_log("辅助"),
    )


def _chip_auger(ctx: WiringContext):
    """排渣螺杆场景。"""
    from ui.modules.suite_runners import _StepListRunner
    from utils.chip_auger_auto_scenarios import build_chip_auger_steps

    return _StepListRunner(
        ctx.send_sync,
        build_chip_auger_steps("full_suite"),
        cycles=1,
        interval_ms=500,
        parent=ctx.parent,
        on_log=ctx.tag_log("排渣"),
        steps_factory=build_chip_auger_steps,
    )


FACTORIES: dict[str, Callable[[WiringContext], object]] = {
    SCREEN_SN_ITEM_NAME: _screen_sn,
    RFID_ITEM_NAME: _rfid,
    **{name: _ms_cycle(tag, spec) for name, tag, spec in MS_CYCLE_SPECS},
    "主轴转速自动测试": _spindle_speed,
    "进给倍率自动测试": _feed_override,
    "反复换刀自动测试": _tool_change,
    "第四轴往返丢步检查": _fourth_axis,
    "辅助设备自动测试": _aux_devices,
    "排渣螺杆自动测试": _chip_auger,
    **{name: _principle(name, tag) for name, tag in PRINCIPLE_TAGS.items()},
}


def build_controllers(names: Iterable[str], ctx: WiringContext) -> dict[str, object]:
    """为给定测试项建控制器。"""
    return {name: FACTORIES[name](ctx) for name in names}

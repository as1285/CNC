"""加载产测运行时配置（默认参数、限位老化循环）。"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = _ROOT / "config" / "auto_test.json"
TEMPLATE_PATH = _ROOT / "config" / "auto_test.template.json"


def _empty_config() -> dict:
    """返回产测运行时配置的空骨架。"""
    return {
        "default_main_controller_params": [],
        "limit_aging_cycles": {},
        "limit_aging_filenames": {},
    }


def load_config() -> dict:
    """依次尝试正式配置与模板，失败则返回空配置副本。"""
    for path in (CONFIG_PATH, TEMPLATE_PATH):
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            return data
    return deepcopy(_empty_config())


def _axis_map_from_json(data) -> dict[str, list[str]]:
    """把 JSON 轴→行列表规范成大写轴名映射。"""
    if not isinstance(data, dict):
        return {}
    result: dict[str, list[str]] = {}
    for axis, lines in data.items():
        if isinstance(lines, list) and lines:
            result[str(axis).upper()] = [str(line) for line in lines]
    return result


def get_default_main_controller_params(config: dict | None = None) -> tuple[str, ...]:
    """读取默认主控参数元组。"""
    cfg = config or load_config()
    params = cfg.get("default_main_controller_params")
    if isinstance(params, list):
        return tuple(str(item) for item in params)
    return ()


def get_limit_aging_cycles(config: dict | None = None) -> dict[str, list[str]]:
    """读取各轴限位老化循环行。"""
    cfg = config or load_config()
    return _axis_map_from_json(cfg.get("limit_aging_cycles"))


def get_limit_aging_filenames(config: dict | None = None) -> dict[str, str]:
    """读取各轴限位老化默认文件名。"""
    cfg = config or load_config()
    names = cfg.get("limit_aging_filenames")
    if not isinstance(names, dict):
        return {}
    return {str(axis).upper(): str(name) for axis, name in names.items()}


def _refresh_runtime_constants(config: dict | None = None):
    """用当前配置刷新模块级运行时常量。"""
    global DEFAULT_MAIN_CONTROLLER_PARAMS, LIMIT_AGING_CYCLES, LIMIT_AGING_FILENAMES
    cfg = config or load_config()
    DEFAULT_MAIN_CONTROLLER_PARAMS = get_default_main_controller_params(cfg)
    LIMIT_AGING_CYCLES = get_limit_aging_cycles(cfg)
    LIMIT_AGING_FILENAMES = get_limit_aging_filenames(cfg)


DEFAULT_MAIN_CONTROLLER_PARAMS: tuple[str, ...]
LIMIT_AGING_CYCLES: dict[str, list[str]]
LIMIT_AGING_FILENAMES: dict[str, str]
_refresh_runtime_constants()

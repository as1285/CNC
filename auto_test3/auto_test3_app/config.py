from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path
import winreg

BASE_URL = "http://192.168.1.21:8002"


def app_root() -> Path:
    """源码运行取仓库根；打包后取 exe 所在目录（config/hex/logs）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


CONFIG_PATH = app_root() / "config.json"

USER_CONFIG_KEYS = ("ip", "access_code", "theme_color")


def _empty_config() -> dict:
    return {
        "ip": "",
        "access_code": "",
        "theme_color": "",
        "errors": {},
        "alarms": {},
        "default_main_controller_params": [],
        "limit_aging_cycles": {},
        "limit_aging_filenames": {},
    }


def _write_config(config: dict):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps(config, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        config = _empty_config()
        _write_config(config)
        return deepcopy(config)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return deepcopy(_empty_config())
    if not isinstance(data, dict):
        return deepcopy(_empty_config())
    return data



def _code_map_from_json(data) -> dict[int, str]:
    if not isinstance(data, dict):
        return {}
    result: dict[int, str] = {}
    for key, value in data.items():
        try:
            result[int(key)] = str(value)
        except (TypeError, ValueError):
            continue
    return result


def _axis_map_from_json(data) -> dict[str, list[str]]:
    if not isinstance(data, dict):
        return {}
    result: dict[str, list[str]] = {}
    for axis, lines in data.items():
        if isinstance(lines, list) and lines:
            result[str(axis).upper()] = [str(line) for line in lines]
    return result


def save_config(updates: dict):
    config = load_config()
    for key in USER_CONFIG_KEYS:
        if key in updates:
            config[key] = str(updates[key])
    _write_config(config)
    _refresh_runtime_constants(config)


def get_errors(config: dict | None = None) -> dict[int, str]:
    cfg = config or load_config()
    return _code_map_from_json(cfg.get("errors"))


def get_alarms(config: dict | None = None) -> dict[int, str]:
    cfg = config or load_config()
    return _code_map_from_json(cfg.get("alarms"))


def get_default_main_controller_params(config: dict | None = None) -> tuple[str, ...]:
    cfg = config or load_config()
    params = cfg.get("default_main_controller_params")
    if isinstance(params, list):
        return tuple(str(item) for item in params)
    return ()


def get_limit_aging_cycles(config: dict | None = None) -> dict[str, list[str]]:
    cfg = config or load_config()
    return _axis_map_from_json(cfg.get("limit_aging_cycles"))


def get_limit_aging_filenames(config: dict | None = None) -> dict[str, str]:
    cfg = config or load_config()
    names = cfg.get("limit_aging_filenames")
    if not isinstance(names, dict):
        return {}
    return {str(axis).upper(): str(name) for axis, name in names.items()}


def _refresh_runtime_constants(config: dict | None = None):
    global ERROR, ALARM, DEFAULT_MAIN_CONTROLLER_PARAMS
    global LIMIT_AGING_CYCLES, LIMIT_AGING_FILENAMES
    cfg = config or load_config()
    ERROR = get_errors(cfg)
    ALARM = get_alarms(cfg)
    DEFAULT_MAIN_CONTROLLER_PARAMS = get_default_main_controller_params(cfg)
    LIMIT_AGING_CYCLES = get_limit_aging_cycles(cfg)
    LIMIT_AGING_FILENAMES = get_limit_aging_filenames(cfg)


ERROR: dict[int, str]
ALARM: dict[int, str]
DEFAULT_MAIN_CONTROLLER_PARAMS: tuple[str, ...]
LIMIT_AGING_CYCLES: dict[str, list[str]]
LIMIT_AGING_FILENAMES: dict[str, str]
_refresh_runtime_constants()


def list_installed_software():
    uninstall_keys = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    ]

    software_list = []
    for key_path in uninstall_keys:
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path)
            for i in range(winreg.QueryInfoKey(key)[0]):
                try:
                    subkey_name = winreg.EnumKey(key, i)
                    subkey = winreg.OpenKey(key, subkey_name)
                    name, _ = winreg.QueryValueEx(subkey, "DisplayName")
                    software_list.append(name)
                except OSError:
                    pass
        except OSError:
            pass

    return sorted(set(software_list))


def find_software_install_path(software_name: str) -> str:
    uninstall_keys = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    ]

    for key_path in uninstall_keys:
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path)
            for i in range(winreg.QueryInfoKey(key)[0]):
                subkey_name = winreg.EnumKey(key, i)
                try:
                    subkey = winreg.OpenKey(key, subkey_name)
                    display_name, _ = winreg.QueryValueEx(subkey, "DisplayName")
                    if software_name.lower() in display_name.lower():
                        try:
                            install_path, _ = winreg.QueryValueEx(subkey, "InstallLocation")
                            return install_path
                        except FileNotFoundError:
                            pass
                except OSError:
                    pass
        except OSError:
            pass

    return "未找到"

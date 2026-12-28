"""Windows 已安装软件查询（自动烧录找 J-Link 用）。"""

from __future__ import annotations

import winreg


def list_installed_software() -> list[str]:
    """枚举本机卸载表中的已安装软件显示名。"""
    uninstall_keys = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    ]

    software_list: list[str] = []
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
    """按名称模糊查找已安装软件的安装路径。"""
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
                            install_path, _ = winreg.QueryValueEx(
                                subkey, "InstallLocation"
                            )
                            return install_path
                        except FileNotFoundError:
                            pass
                except OSError:
                    pass
        except OSError:
            pass

    return "未找到"

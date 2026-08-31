# -*- coding: utf-8 -*-
"""应用自身更新：对照内网 GitLab Release，下载 zip 后替换整夹并重启。

流程：
1. ``GET {base}/api/v4/projects/{id}/releases`` 取最新 Release（tag 如 v1.1.0）
2. 在 assets.links 里选 ``CNC4TestTool*.zip``（兼容旧的 .exe 链接）
3. 下载到临时目录 → 写 ``apply_update.bat`` → 退出本进程 → bat 覆盖安装目录并重启

仅对打包运行（``sys.frozen``）执行替换；源码运行只提示版本，不下发覆盖。
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from config.config import (
    APP_VERSION,
    GITLAB_BASE_URL,
    GITLAB_PROJECT_ID,
    GITLAB_TOKEN,
)

logger = logging.getLogger(__name__)

CURRENT_VERSION = APP_VERSION
_ASSET_NAME_HINTS = ("cnc4testtool", "cnc4_test_tool")


def normalize_version(tag: str) -> str:
    """去掉 ``v``/``V`` 前缀，返回 ``x.y.z`` 风格字符串。"""
    return (tag or "").strip().lstrip("vV").strip()


def version_tuple(ver: str) -> tuple[int, ...]:
    """把版本号拆成可比较的整数元组；非法段当 0。"""
    parts: list[int] = []
    for chunk in normalize_version(ver).split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) if parts else (0,)


def is_newer_version(latest: str, current: str = CURRENT_VERSION) -> bool:
    """``latest`` 是否严格新于 ``current``。"""
    a = version_tuple(latest)
    b = version_tuple(current)
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return a > b


def encode_project_id(project_id: str | int) -> str:
    """GitLab API 路径段：数字 ID 原样，路径则 URL 编码。"""
    s = str(project_id).strip()
    if s.isdigit():
        return s
    return urllib.parse.quote(s, safe="")


def pick_release_asset_url(release: dict[str, Any]) -> tuple[str | None, str | None]:
    """从 Release 的 assets.links 挑选下载地址。

    优先 ``*CNC4TestTool*.zip``，其次任意 ``.zip``，再退回 ``.exe``。
    返回 ``(url, asset_name)``。
    """
    links = (release.get("assets") or {}).get("links") or []
    if not isinstance(links, list):
        return None, None

    def _score(link: dict[str, Any]) -> tuple[int, str]:
        name = str(link.get("name") or "").lower()
        url = str(link.get("direct_asset_url") or link.get("url") or "")
        hint = 1 if any(h in name for h in _ASSET_NAME_HINTS) else 0
        if name.endswith(".zip") or url.lower().endswith(".zip"):
            return (3 + hint, name)
        if name.endswith(".exe") or url.lower().endswith(".exe"):
            return (1 + hint, name)
        return (0, name)

    ranked = sorted(
        (lnk for lnk in links if isinstance(lnk, dict)),
        key=_score,
        reverse=True,
    )
    for link in ranked:
        score, _ = _score(link)
        if score <= 0:
            continue
        url = str(link.get("direct_asset_url") or link.get("url") or "").strip()
        if url:
            return url, str(link.get("name") or Path(urllib.parse.urlparse(url).path).name)
    return None, None


def install_root() -> Path:
    """打包安装根目录（含 ``CNC4TestTool.exe``）；源码运行返回仓库根。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def is_frozen_app() -> bool:
    """是否为 PyInstaller 打包进程。"""
    return bool(getattr(sys, "frozen", False))


class AutoUpdater:
    """对照 GitLab Release 检查/下载更新。"""

    def __init__(
        self,
        project_id: str | int | None = None,
        token: str | None = None,
        *,
        base_url: str | None = None,
    ):
        self.base_url = (base_url or GITLAB_BASE_URL or "http://192.168.1.10").rstrip("/")
        self.project_id = project_id if project_id not in (None, "") else GITLAB_PROJECT_ID
        self.token = token if token not in (None, "") else GITLAB_TOKEN
        self.latest_version: str | None = None
        self.download_url: str | None = None
        self.asset_name: str | None = None
        self.release_info: dict[str, Any] | None = None

    def _headers(self, *, accept: str = "application/json") -> dict[str, str]:
        headers = {"Accept": accept, "User-Agent": f"CNC4TestTool/{CURRENT_VERSION}"}
        if self.token:
            headers["PRIVATE-TOKEN"] = str(self.token)
        return headers

    def check_update(self) -> bool:
        """拉取最新 Release；成功则填充 ``latest_version`` / ``download_url``。"""
        if not self.project_id:
            logger.info("未配置 GitLab project_id，跳过检查更新")
            return False
        try:
            pid = encode_project_id(self.project_id)
            url = f"{self.base_url}/api/v4/projects/{pid}/releases"
            req = urllib.request.Request(url, headers=self._headers())
            with urllib.request.urlopen(req, timeout=15) as response:
                releases = json.loads(response.read().decode("utf-8"))
            if not releases:
                logger.info("GitLab 上尚无 Release")
                return False
            latest = releases[0]
            self.release_info = latest
            self.latest_version = normalize_version(str(latest.get("tag_name") or ""))
            self.download_url, self.asset_name = pick_release_asset_url(latest)
            if not self.download_url:
                logger.warning("最新 Release 未挂 zip/exe 资产链接")
            return bool(self.latest_version)
        except urllib.error.HTTPError as e:
            hint = ""
            if e.code in (401, 403, 404) and not self.token:
                hint = "（私有项目请在 config.json → update.gitlab_token 填写 PRIVATE-TOKEN）"
            logger.warning("检查更新失败: HTTP %s %s%s", e.code, e.reason, hint)
            return False
        except Exception as e:
            logger.warning("检查更新失败: %s", e)
            return False

    def is_new_version_available(self) -> bool:
        """是否有严格更新的版本。"""
        if not self.latest_version:
            return False
        return is_newer_version(self.latest_version, CURRENT_VERSION)

    def download_update(
        self,
        dest_path: str | Path | None = None,
        progress_callback: Callable[[int], None] | None = None,
    ) -> str | None:
        """下载更新包到 ``dest_path``（默认临时目录），返回本地路径。"""
        if not self.download_url:
            return None
        name = self.asset_name or Path(urllib.parse.urlparse(self.download_url).path).name
        if not name:
            name = f"CNC4TestTool-{self.latest_version or 'update'}.zip"
        out = Path(dest_path) if dest_path else Path(tempfile.gettempdir()) / name
        try:
            req = urllib.request.Request(
                self.download_url,
                headers=self._headers(accept="application/octet-stream"),
            )
            with urllib.request.urlopen(req, timeout=120) as response:
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                out.parent.mkdir(parents=True, exist_ok=True)
                with open(out, "wb") as fh:
                    while True:
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        fh.write(chunk)
                        done += len(chunk)
                        if progress_callback and total > 0:
                            progress_callback(min(100, int(done * 100 / total)))
            if progress_callback:
                progress_callback(100)
            return str(out)
        except Exception as e:
            logger.error("下载更新失败: %s", e)
            try:
                if out.is_file():
                    out.unlink()
            except OSError:
                pass
            return None


def write_apply_script(
    *,
    zip_path: Path,
    install_dir: Path,
    exe_name: str = "CNC4TestTool.exe",
    pid: int | None = None,
) -> Path:
    """生成覆盖安装并重启的 PowerShell 脚本（不依赖打包 exe 当解释器）。"""
    pid = os.getpid() if pid is None else int(pid)
    ps1 = Path(tempfile.gettempdir()) / f"cnc4_apply_update_{pid}.ps1"
    staging = Path(tempfile.gettempdir()) / f"cnc4_update_extract_{pid}"

    def _ps_lit(p: Path | str) -> str:
        return str(p).replace("'", "''")

    content = f"""$ErrorActionPreference = 'Stop'
$pidToWait = {pid}
$zipPath = '{_ps_lit(zip_path)}'
$installDir = '{_ps_lit(install_dir)}'
$staging = '{_ps_lit(staging)}'
$exeName = '{_ps_lit(exe_name)}'
try {{
  $p = Get-Process -Id $pidToWait -ErrorAction SilentlyContinue
  if ($p) {{ Wait-Process -Id $pidToWait -Timeout 180 -ErrorAction SilentlyContinue }}
}} catch {{}}
Start-Sleep -Seconds 1
if (Test-Path -LiteralPath $staging) {{ Remove-Item -LiteralPath $staging -Recurse -Force }}
New-Item -ItemType Directory -Force -Path $staging | Out-Null
Expand-Archive -LiteralPath $zipPath -DestinationPath $staging -Force
$exe = Get-ChildItem -LiteralPath $staging -Filter 'CNC4TestTool.exe' -Recurse -File | Select-Object -First 1
if ($exe) {{ $src = $exe.Directory.FullName }} else {{ $src = $staging }}
Get-ChildItem -LiteralPath $src -Force | ForEach-Object {{
  $dest = Join-Path $installDir $_.Name
  if ($_.PSIsContainer) {{
    if (Test-Path -LiteralPath $dest) {{ Remove-Item -LiteralPath $dest -Recurse -Force }}
    Copy-Item -LiteralPath $_.FullName -Destination $dest -Recurse -Force
  }} else {{
    Copy-Item -LiteralPath $_.FullName -Destination $dest -Force
  }}
}}
$launch = Join-Path $installDir $exeName
if (Test-Path -LiteralPath $launch) {{
  Start-Process -FilePath $launch -WorkingDirectory $installDir
}}
Remove-Item -LiteralPath $zipPath -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
"""
    ps1.write_text(content, encoding="utf-8")
    return ps1


def apply_downloaded_update(download_path: str | Path) -> Path:
    """启动替换脚本并准备退出；返回 ps1 路径。"""
    path = Path(download_path)
    if path.suffix.lower() != ".zip":
        raise ValueError("自动替换仅支持 zip 整夹包；请改发 CNC4TestTool-*.zip")
    install_dir = install_root()
    ps1 = write_apply_script(zip_path=path, install_dir=install_dir)
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ps1),
        ],
        cwd=str(install_dir),
        creationflags=flags,
        close_fds=True,
    )
    return ps1


def _show_update_dialog_on_ui(parent, updater: AutoUpdater) -> None:
    """在 UI 线程弹出发现新版本对话框。"""
    dlg = QDialog(parent)
    dlg.setWindowTitle("检查更新")
    dlg.resize(520, 380)
    dlg.setModal(True)

    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(20, 20, 20, 20)

    title = QLabel("发现新版本")
    title.setStyleSheet("font-size: 14pt; font-weight: bold;")
    layout.addWidget(title)

    layout.addWidget(QLabel(f"当前版本: {CURRENT_VERSION}"))
    latest_lbl = QLabel(f"最新版本: {updater.latest_version}")
    latest_lbl.setStyleSheet("font-weight: bold; color: #b91c1c;")
    layout.addWidget(latest_lbl)
    if updater.asset_name:
        layout.addWidget(QLabel(f"资源: {updater.asset_name}"))

    desc_edit = QTextEdit()
    desc_edit.setReadOnly(True)
    description = (
        (updater.release_info or {}).get("description")
        or (updater.release_info or {}).get("name")
        or "暂无说明"
    )
    desc_edit.setPlainText(str(description))
    layout.addWidget(desc_edit, 1)

    progress_bar = QProgressBar()
    progress_bar.setRange(0, 100)
    layout.addWidget(progress_bar)
    status_lbl = QLabel("")
    layout.addWidget(status_lbl)

    frozen = is_frozen_app()
    if not frozen:
        layout.addWidget(
            QLabel("当前为源码运行：可下载，但不会自动覆盖；请用打包目录启动后再更新。")
        )

    def start_download() -> None:
        if not updater.download_url:
            QMessageBox.warning(dlg, "无下载地址", "Release 未挂 zip 链接，请先在 GitLab 添加资产。")
            return
        status_lbl.setText("正在下载更新...")
        btn_dl.setEnabled(False)

        def work() -> None:
            def on_progress(p: int) -> None:
                run_on_ui = getattr(parent, "run_on_ui", None)
                if callable(run_on_ui):
                    run_on_ui(lambda: progress_bar.setValue(p))
                else:
                    progress_bar.setValue(p)

            path = updater.download_update(progress_callback=on_progress)

            def finish() -> None:
                if not path:
                    status_lbl.setText("下载失败")
                    btn_dl.setEnabled(True)
                    QMessageBox.critical(dlg, "下载失败", "请检查网络或 GitLab Token 后重试。")
                    return
                status_lbl.setText("下载完成")
                if not frozen:
                    QMessageBox.information(
                        dlg,
                        "下载完成",
                        f"已下载到:\n{path}\n\n源码运行不会自动替换，请解压覆盖打包目录。",
                    )
                    dlg.accept()
                    return
                try:
                    apply_downloaded_update(path)
                except Exception as e:
                    QMessageBox.critical(dlg, "无法自动安装", str(e))
                    btn_dl.setEnabled(True)
                    return
                QMessageBox.information(
                    dlg,
                    "即将重启",
                    "已开始安装更新，程序将退出并自动重启。",
                )
                dlg.accept()
                from PySide6.QtCore import QTimer
                from PySide6.QtWidgets import QApplication

                app = QApplication.instance()

                def _quit() -> None:
                    if app is not None:
                        app.quit()
                    elif callable(getattr(parent, "close", None)):
                        parent.close()

                QTimer.singleShot(200, _quit)

            run_on_ui = getattr(parent, "run_on_ui", None)
            if callable(run_on_ui):
                run_on_ui(finish)
            else:
                finish()

        threading.Thread(target=work, daemon=True, name="AppUpdateDownload").start()

    btn_row = QHBoxLayout()
    btn_dl = QPushButton("下载并安装" if frozen else "下载")
    btn_dl.clicked.connect(start_download)
    btn_cancel = QPushButton("稍后")
    btn_cancel.clicked.connect(dlg.reject)
    btn_row.addWidget(btn_dl)
    btn_row.addWidget(btn_cancel)
    layout.addLayout(btn_row)
    dlg.exec()


def resolve_update_settings(
    *,
    project_id: str | int | None = None,
    token: str | None = None,
    base_url: str | None = None,
    config: dict | None = None,
) -> dict[str, Any]:
    """合并代码默认与 ``config.json`` 的 ``update`` 段。"""
    cfg = (config or {}).get("update") if isinstance(config, dict) else None
    cfg = cfg if isinstance(cfg, dict) else {}
    enabled = cfg.get("enabled", True)
    tok = token or cfg.get("gitlab_token") or GITLAB_TOKEN or None
    if isinstance(tok, str) and not tok.strip():
        tok = None
    return {
        "enabled": bool(enabled),
        "base_url": (base_url or cfg.get("gitlab_base_url") or GITLAB_BASE_URL or "").rstrip("/"),
        "project_id": project_id or cfg.get("gitlab_project_id") or GITLAB_PROJECT_ID,
        "token": tok,
    }


def check_and_prompt_update(
    parent,
    project_id: str | int | None = None,
    token: str | None = None,
    *,
    base_url: str | None = None,
    force: bool = False,
    config: dict | None = None,
) -> None:
    """后台检查 GitLab Release；有新版本则弹窗。``force=True`` 时无更新也提示。"""

    settings = resolve_update_settings(
        project_id=project_id, token=token, base_url=base_url, config=config
    )
    if not settings["enabled"] and not force:
        return
    if not settings["project_id"]:
        if force:
            QMessageBox.information(parent, "检查更新", "未配置 GitLab 项目（update.gitlab_project_id）。")
        return

    def check_task() -> None:
        try:
            updater = AutoUpdater(
                settings["project_id"],
                settings["token"],
                base_url=settings["base_url"],
            )
            ok = updater.check_update()

            def show() -> None:
                if ok and updater.is_new_version_available():
                    _show_update_dialog_on_ui(parent, updater)
                elif force:
                    if not ok:
                        QMessageBox.warning(
                            parent,
                            "检查更新",
                            "无法读取 GitLab Release（请确认地址、项目权限或 Token）。",
                        )
                    else:
                        QMessageBox.information(
                            parent,
                            "检查更新",
                            f"当前已是最新版本（{CURRENT_VERSION}）。",
                        )
                elif ok:
                    logger.info("当前已是最新版本: %s", CURRENT_VERSION)
                # 检查失败时 check_update 已打 warning，勿再误报「已是最新」

            run_on_ui = getattr(parent, "run_on_ui", None)
            if callable(run_on_ui):
                run_on_ui(show)
            else:
                show()
        except Exception as e:
            logger.warning("检查更新失败: %s", e)
            if force:

                def err() -> None:
                    QMessageBox.warning(parent, "检查更新", f"检查失败: {e}")

                run_on_ui = getattr(parent, "run_on_ui", None)
                if callable(run_on_ui):
                    run_on_ui(err)

    threading.Thread(target=check_task, daemon=True, name="AppUpdateCheck").start()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="检查 CNC4TestTool GitLab Release")
    parser.add_argument("--project-id", default=GITLAB_PROJECT_ID or "", help="项目 ID 或 path")
    parser.add_argument("--token", default=GITLAB_TOKEN or "", help="PRIVATE-TOKEN")
    parser.add_argument("--base-url", default=GITLAB_BASE_URL, help="GitLab 根地址")
    args = parser.parse_args()

    print(f"当前版本: {CURRENT_VERSION}")
    print(f"GitLab: {args.base_url}  project={args.project_id}")
    updater = AutoUpdater(args.project_id, args.token or None, base_url=args.base_url)
    if updater.check_update():
        print(f"最新版本: {updater.latest_version}")
        print(f"资源: {updater.asset_name} -> {updater.download_url}")
        if updater.is_new_version_available():
            print("有新版本")
        else:
            print("已是最新")
    else:
        print("未读到 Release")

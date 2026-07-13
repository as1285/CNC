import os
import sys
import json
import logging
import tempfile
import threading
import urllib.request
import urllib.error

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from config.config import APP_VERSION, GITLAB_PROJECT_ID, GITLAB_TOKEN

logger = logging.getLogger(__name__)

CURRENT_VERSION = APP_VERSION

GITLAB_API_URL = "https://gitlab.com/api/v4"


class AutoUpdater:
    def __init__(self, project_id, token=None):
        """?? GitLab ??????????????????"""
        self.project_id = project_id
        self.token = token
        self.latest_version = None
        self.download_url = None
        self.release_info = None

    def check_update(self):
        """检查GitLab上的最新版本"""
        try:
            url = f"{GITLAB_API_URL}/projects/{self.project_id}/releases"
            headers = {"Accept": "application/json"}
            if self.token:
                headers["PRIVATE-TOKEN"] = self.token

            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as response:
                releases = json.loads(response.read().decode("utf-8"))

            if releases and len(releases) > 0:
                latest_release = releases[0]
                self.latest_version = latest_release.get("tag_name", "").strip("vV")
                self.release_info = latest_release

                assets = latest_release.get("assets", {})
                links = assets.get("links", [])

                for link in links:
                    name = link.get("name", "").lower()
                    if "cnctesttool" in name and name.endswith(".exe"):
                        self.download_url = link.get("url")
                        break

                return True
        except Exception as e:
            logger.warning(f"检查更新失败: {e}")
        return False

    def is_new_version_available(self):
        """检查是否有新版本"""
        if not self.latest_version:
            return False
        try:
            current_parts = [int(x) for x in CURRENT_VERSION.split(".")]
            latest_parts = [int(x) for x in self.latest_version.split(".")]
            for i in range(len(latest_parts)):
                if i >= len(current_parts):
                    return True
                if latest_parts[i] > current_parts[i]:
                    return True
                elif latest_parts[i] < current_parts[i]:
                    return False
            return False
        except Exception:
            return False

    def download_update(self, parent=None, progress_callback=None):
        """下载更新文件"""
        if not self.download_url:
            return None

        try:
            headers = {"Accept": "application/octet-stream"}
            if self.token:
                headers["PRIVATE-TOKEN"] = self.token

            req = urllib.request.Request(self.download_url, headers=headers)

            temp_dir = tempfile.gettempdir()
            download_path = os.path.join(temp_dir, "CNCTestTool_new.exe")

            def reporthook(block_num, block_size, total_size):
                """? urlretrieve ?????????????????"""
                if progress_callback and total_size > 0:
                    downloaded = block_num * block_size
                    progress = min(100, int(downloaded * 100 / total_size))
                    progress_callback(progress)

            with urllib.request.urlopen(req, timeout=30) as response:
                urllib.request.urlretrieve(self.download_url, download_path, reporthook)

            return download_path
        except Exception as e:
            logger.error(f"下载更新失败: {e}")
            return None

    def show_update_dialog(self, parent):
        """显示更新对话框"""
        dlg = QDialog(parent)
        dlg.setWindowTitle("检查更新")
        dlg.resize(500, 350)
        dlg.setModal(True)

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(20, 20, 20, 20)

        title = QLabel("发现新版本！")
        title.setStyleSheet("font-size: 14pt; font-weight: bold; color: blue;")
        layout.addWidget(title)

        layout.addWidget(QLabel(f"当前版本: {CURRENT_VERSION}"))
        latest_lbl = QLabel(f"最新版本: {self.latest_version}")
        latest_lbl.setStyleSheet("color: red; font-weight: bold;")
        layout.addWidget(latest_lbl)

        desc_edit = QTextEdit()
        desc_edit.setReadOnly(True)
        description = self.release_info.get("description", "暂无说明") if self.release_info else "暂无说明"
        desc_edit.setPlainText(description)
        layout.addWidget(desc_edit, 1)

        progress_bar = QProgressBar()
        progress_bar.setRange(0, 100)
        layout.addWidget(progress_bar)

        status_lbl = QLabel("")
        layout.addWidget(status_lbl)

        result = {"success": False, "download_path": None}

        def start_download():
            """?????????????????"""
            status_lbl.setText("正在下载更新...")
            download_path = self.download_update(
                dlg, lambda p: QTimer.singleShot(0, lambda: progress_bar.setValue(p))
            )
            if download_path:
                status_lbl.setText("下载完成！")
                result["success"] = True
                result["download_path"] = download_path
                QMessageBox.information(
                    dlg,
                    "下载完成",
                    f"更新文件已下载到:\n{download_path}\n\n请手动替换EXE文件后重新运行。",
                )
            else:
                status_lbl.setText("下载失败")
                QMessageBox.critical(dlg, "下载失败", "请手动从GitLab下载更新")
            dlg.accept()

        btn_row = QHBoxLayout()
        btn_dl = QPushButton("下载更新")
        btn_dl.clicked.connect(start_download)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(dlg.reject)
        btn_row.addWidget(btn_dl)
        btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)

        dlg.exec()
        return result


def _show_update_dialog_on_ui(parent, updater: AutoUpdater) -> None:
    """? UI ???????????????????"""
    dlg = QDialog(parent)
    dlg.setWindowTitle("检查更新")
    dlg.resize(500, 350)
    dlg.setModal(True)

    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(20, 20, 20, 20)

    title = QLabel("发现新版本！")
    title.setStyleSheet("font-size: 14pt; font-weight: bold; color: blue;")
    layout.addWidget(title)

    layout.addWidget(QLabel(f"当前版本: {CURRENT_VERSION}"))
    latest_lbl = QLabel(f"最新版本: {updater.latest_version}")
    latest_lbl.setStyleSheet("color: red; font-weight: bold;")
    layout.addWidget(latest_lbl)

    desc_edit = QTextEdit()
    desc_edit.setReadOnly(True)
    description = updater.release_info.get("description", "暂无说明") if updater.release_info else "暂无说明"
    desc_edit.setPlainText(description)
    layout.addWidget(desc_edit, 1)

    progress_bar = QProgressBar()
    progress_bar.setRange(0, 100)
    layout.addWidget(progress_bar)

    status_lbl = QLabel("")
    layout.addWidget(status_lbl)

    def start_download():
        """?????????????????????"""
        status_lbl.setText("正在下载更新...")

        def on_progress(p):
            """???????????"""
            progress_bar.setValue(p)

        download_path = updater.download_update(dlg, on_progress)
        if download_path:
            status_lbl.setText("下载完成！")
            QMessageBox.information(
                dlg,
                "下载完成",
                f"更新文件已下载到:\n{download_path}\n\n请手动替换EXE文件后重新运行。",
            )
        else:
            status_lbl.setText("下载失败")
            QMessageBox.critical(dlg, "下载失败", "请手动从GitLab下载更新")
        dlg.accept()

    btn_row = QHBoxLayout()
    btn_dl = QPushButton("下载更新")
    btn_dl.clicked.connect(start_download)
    btn_cancel = QPushButton("取消")
    btn_cancel.clicked.connect(dlg.reject)
    btn_row.addWidget(btn_dl)
    btn_row.addWidget(btn_cancel)
    layout.addLayout(btn_row)

    dlg.exec()


def check_and_prompt_update(parent, project_id, token=None):
    """检查更新并在后台线程中运行；有新版本时在 UI 线程弹出对话框。"""

    def check_task():
        """???? GitLab ????? UI ???"""
        try:
            updater = AutoUpdater(project_id, token)
            if updater.check_update() and updater.is_new_version_available():

                def show():
                    """? UI ?????????????"""
                    _show_update_dialog_on_ui(parent, updater)

                run_on_ui = getattr(parent, "run_on_ui", None)
                if callable(run_on_ui):
                    run_on_ui(show)
                else:
                    show()
            else:
                logger.info("当前已是最新版本")
        except Exception as e:
            logger.warning(f"检查更新失败: {e}")

    thread = threading.Thread(target=check_task, daemon=True)
    thread.start()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", required=True, help="GitLab项目ID")
    parser.add_argument("--token", help="GitLab私有Token")
    args = parser.parse_args()

    print(f"当前版本: {CURRENT_VERSION}")
    print("检查更新...")

    updater = AutoUpdater(args.project_id, args.token)
    if updater.check_update():
        print(f"最新版本: {updater.latest_version}")
        if updater.is_new_version_available():
            print(f"发现新版本: {updater.latest_version}")
            if updater.download_url:
                print(f"下载链接: {updater.download_url}")
        else:
            print("当前已是最新版本")
    else:
        print("未检测到新版本")

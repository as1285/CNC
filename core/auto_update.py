import os
import sys
import json
import logging
import tempfile
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import urllib.request
import urllib.error

from config.config import APP_VERSION, GITLAB_PROJECT_ID, GITLAB_TOKEN

logger = logging.getLogger(__name__)

CURRENT_VERSION = APP_VERSION

GITLAB_API_URL = "https://gitlab.com/api/v4"

class AutoUpdater:
    def __init__(self, project_id, token=None):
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
                releases = json.loads(response.read().decode('utf-8'))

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
        except:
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
                if progress_callback and total_size > 0:
                    downloaded = block_num * block_size
                    progress = min(100, int(downloaded * 100 / total_size))
                    progress_callback(progress)
            
            with urllib.request.urlopen(req, timeout=30) as response:
                total_size = int(response.headers.get('Content-Length', 0))
                urllib.request.urlretrieve(self.download_url, download_path, reporthook)
            
            return download_path
        except Exception as e:
            logger.error(f"下载更新失败: {e}")
            return None

    def show_update_dialog(self, parent):
        """显示更新对话框"""
        dialog = tk.Toplevel(parent)
        dialog.title("检查更新")
        dialog.geometry("500x350")
        dialog.transient(parent)
        dialog.grab_set()

        main_frame = ttk.Frame(dialog, padding=20)
        main_frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(main_frame, text="发现新版本！", font=("Arial", 14, "bold"), foreground="blue").pack(pady=10)

        version_frame = ttk.Frame(main_frame)
        version_frame.pack(pady=10)
        ttk.Label(version_frame, text=f"当前版本: {CURRENT_VERSION}").pack()
        ttk.Label(version_frame, text=f"最新版本: {self.latest_version}", foreground="red", font=("Arial", 10, "bold")).pack()

        desc_frame = ttk.LabelFrame(main_frame, text="更新说明")
        desc_frame.pack(fill=tk.BOTH, expand=True, pady=10)

        desc_inner = ttk.Frame(desc_frame)
        desc_inner.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        desc_text = tk.Text(desc_inner, height=6, wrap=tk.WORD)
        desc_vsb = ttk.Scrollbar(desc_inner, orient=tk.VERTICAL, command=desc_text.yview)
        desc_text.configure(yscrollcommand=desc_vsb.set)
        desc_vsb.pack(side=tk.RIGHT, fill=tk.Y)
        desc_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        description = self.release_info.get("description", "暂无说明") if self.release_info else "暂无说明"
        desc_text.insert(1.0, description)
        desc_text.config(state=tk.DISABLED)

        progress_var = tk.DoubleVar(value=0)
        progress_bar = ttk.Progressbar(main_frame, variable=progress_var, maximum=100)
        progress_bar.pack(fill=tk.X, pady=10)

        status_var = tk.StringVar(value="")
        ttk.Label(main_frame, textvariable=status_var).pack()

        result = {"success": False, "download_path": None}

        def start_download():
            status_var.set("正在下载更新...")
            download_path = self.download_update(dialog, lambda p: dialog.after(0, lambda: progress_var.set(p)))
            if download_path:
                status_var.set("下载完成！")
                result["success"] = True
                result["download_path"] = download_path
                messagebox.showinfo("下载完成", f"更新文件已下载到:\n{download_path}\n\n请手动替换EXE文件后重新运行。")
            else:
                status_var.set("下载失败")
                messagebox.showerror("下载失败", "请手动从GitLab下载更新")
            dialog.destroy()

        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(pady=10)
        ttk.Button(btn_frame, text="下载更新", command=start_download).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="取消", command=dialog.destroy).pack(side=tk.LEFT, padx=5)

        dialog.wait_window()
        return result


def check_and_prompt_update(parent, project_id, token=None):
    """检查更新并在后台线程中运行"""
    def check_task():
        try:
            updater = AutoUpdater(project_id, token)
            if updater.check_update() and updater.is_new_version_available():
                dialog = tk.Toplevel(parent)
                dialog.title("检查更新")
                dialog.geometry("500x350")
                dialog.transient(parent)
                dialog.grab_set()

                main_frame = ttk.Frame(dialog, padding=20)
                main_frame.pack(fill=tk.BOTH, expand=True)

                ttk.Label(main_frame, text="发现新版本！", font=("Arial", 14, "bold"), foreground="blue").pack(pady=10)

                version_frame = ttk.Frame(main_frame)
                version_frame.pack(pady=10)
                ttk.Label(version_frame, text=f"当前版本: {CURRENT_VERSION}").pack()
                ttk.Label(version_frame, text=f"最新版本: {updater.latest_version}", foreground="red", font=("Arial", 10, "bold")).pack()

                desc_frame = ttk.LabelFrame(main_frame, text="更新说明")
                desc_frame.pack(fill=tk.BOTH, expand=True, pady=10)

                desc_inner = ttk.Frame(desc_frame)
                desc_inner.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
                desc_text = tk.Text(desc_inner, height=6, wrap=tk.WORD)
                desc_vsb = ttk.Scrollbar(desc_inner, orient=tk.VERTICAL, command=desc_text.yview)
                desc_text.configure(yscrollcommand=desc_vsb.set)
                desc_vsb.pack(side=tk.RIGHT, fill=tk.Y)
                desc_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

                description = updater.release_info.get("description", "暂无说明") if updater.release_info else "暂无说明"
                desc_text.insert(1.0, description)
                desc_text.config(state=tk.DISABLED)

                progress_var = tk.DoubleVar(value=0)
                progress_bar = ttk.Progressbar(main_frame, variable=progress_var, maximum=100)
                progress_bar.pack(fill=tk.X, pady=10)

                status_var = tk.StringVar(value="")
                ttk.Label(main_frame, textvariable=status_var).pack()

                def start_download():
                    status_var.set("正在下载更新...")
                    download_path = updater.download_update(dialog, lambda p: dialog.after(0, lambda: progress_var.set(p)))
                    if download_path:
                        status_var.set("下载完成！")
                        messagebox.showinfo("下载完成", f"更新文件已下载到:\n{download_path}\n\n请手动替换EXE文件后重新运行。")
                    else:
                        status_var.set("下载失败")
                        messagebox.showerror("下载失败", "请手动从GitLab下载更新")
                    dialog.destroy()

                btn_frame = ttk.Frame(main_frame)
                btn_frame.pack(pady=10)
                ttk.Button(btn_frame, text="下载更新", command=start_download).pack(side=tk.LEFT, padx=5)
                ttk.Button(btn_frame, text="取消", command=dialog.destroy).pack(side=tk.LEFT, padx=5)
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

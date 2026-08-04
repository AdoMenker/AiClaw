# app_bridge.py
import os
import shutil
import mimetypes
import json
from datetime import datetime
from typing import List, Dict, Any, Optional

from shared import get_logger, tools
from shared.protocol import TStatus
from core.skill_manager import get_skill_manager
from shared.tools import get_project_root
from shared.file_system import FileSystem

logger = get_logger("app_bridge")


class AppBridge:
    def __init__(self):
        self._storage = {}
        self._inject_script = None
        self._window = None
        # 初始化基于工作区的文件系统实例
        self.fs = FileSystem(self.getWorkspace())
        logger.info("AppBridgeInited")

    def set_window(self, window):
        self._window = window

    # ==================== 旧版方法（保持原始返回格式，不做任何改动） ====================
    def closeWindow(self):
        if self._window:
            logger.info("前端请求关闭窗口")
            self._window.destroy()
            return {"success": True}
        return {"success": False, "error": "窗口未就绪"}

    def activateWindow(self):
        if self._window:
            self._window.activate()

    def setAppStorage(self, key, value):
        self._storage[key] = value
        return {"success": True}

    def getAppStorage(self, key):
        return self._storage.get(key)

    def getAllStorage(self):
        return self._storage

    def injectScript(self, script):
        self._inject_script = script
        logger.info(f'注册了一个全局回调{script}')
        return {"success": True}

    def clearInject(self):
        self._inject_script = None
        logger.info('注销了一个全局回调')
        return {"success": True}

    def evaluate_js(self, js_code: str):
        """执行 JavaScript 代码（用于推送）"""
        logger.info(js_code)
        if self._window:
            try:
                self._window.evaluate_js(js_code)
            except Exception as e:
                logger.error(f"执行 JS 失败: {e}")
        else:
            logger.warning("窗口未就绪，无法执行 JS")

    def onWindowLoaded(self, window):
        logger.info('onWindowLoaded')
        if self._inject_script:
            try:
                window.evaluate_js(self._inject_script)
            except Exception as e:
                print(f"执行 onReady 脚本失败: {e}")
        else:
            logger.info('no _ready_callback')

    def getWorkspace(self):
        return os.environ.get('WORKSPACE', os.getcwd())

    def readFile(self, relative_path):
        """读取工作区文件，成功返回内容字符串，失败抛出异常"""
        try:
            return self.fs.read_text(relative_path)
        except Exception as e:
            raise Exception(f"读取失败: {e}")

    def writeFile(self, relative_path, content):
        """写入工作区文件，成功返回{'success': True}，失败抛出异常"""
        try:
            self.fs.write_text(relative_path, content)
            return {"success": True}
        except Exception as e:
            raise Exception(f"写入失败: {e}")

    def takeScreenshot(self, save_path=None):
        import pyautogui
        if not save_path:
            workspace = self.getWorkspace()
            timestamp = __import__('time').strftime("%Y%m%d_%H%M%S")
            save_path = os.path.join(workspace, f"screenshot_{timestamp}.png")
        img = pyautogui.screenshot()
        img.save(save_path)
        return {"success": True, "path": save_path}

    def log(self, app_name: str, level: str, *args) -> dict:
        """
        前端日志记录接口，写入项目目录下的 apps/{app_name}/debug.log。
        用法：window.pywebview.api.log('home', 'info', 'message', data)
        """
        level_upper = level.upper() if isinstance(level, str) else 'INFO'
        level_lower = level.lower() if isinstance(level, str) else 'info'

        try:
            messages = []
            for arg in args:
                if isinstance(arg, (dict, list, tuple)):
                    messages.append(json.dumps(arg, ensure_ascii=False, default=str))
                else:
                    messages.append(str(arg))
            msg = ' '.join(messages)
        except Exception:
            msg = '<日志参数序列化失败>'

        log_func = getattr(logger, level_lower, logger.info)
        log_func(f"[{app_name}] {msg}")

        # 写入项目目录下的 apps/{app_name}/debug.log
        try:
            project_root = get_project_root()
            if project_root and app_name:
                log_dir = os.path.join(project_root, "apps", app_name)
                os.makedirs(log_dir, exist_ok=True)
                log_path = os.path.join(log_dir, "debug.log")
                timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
                line = f"[{timestamp}] [{level_upper}] {msg}\n"
                with open(log_path, 'a', encoding='utf-8') as f:
                    f.write(line)
        except Exception as e:
            logger.error(f"写入前端 debug.log 失败: {e}")

        return TStatus.ok().to_dict()

    # ==================== 文件管理器方法（统一使用 TStatus） ====================
    def listDirectory(self, relative_path: str = "") -> dict:
        """列出工作区指定目录内容，返回 TStatus 格式"""
        try:
            items = self.fs.list_dir(relative_path, show_hidden=False)
            return TStatus.ok(data=items).to_dict()
        except Exception as e:
            return TStatus.fail(str(e)).to_dict()

    def deleteFile(self, relative_path: str) -> dict:
        """
        删除文件或目录（支持递归删除非空目录），委托给 FileSystem.delete。
        返回 TStatus 格式。
        """
        try:
            self.fs.delete(relative_path)
            return TStatus.ok().to_dict()
        except Exception as e:
            return TStatus.fail(str(e)).to_dict()

    def createDirectory(self, relative_path: str) -> dict:
        """创建目录（自动创建父目录），返回 TStatus 格式"""
        try:
            self.fs.mkdir(relative_path, exist_ok=True)
            return TStatus.ok().to_dict()
        except Exception as e:
            return TStatus.fail(str(e)).to_dict()

    def moveFile(self, source_rel: str, target_rel: str) -> dict:
        """移动文件或目录（支持跨设备），返回 TStatus 格式"""
        try:
            self.fs.move(source_rel, target_rel)
            return TStatus.ok().to_dict()
        except Exception as e:
            return TStatus.fail(str(e)).to_dict()

    def getFileInfo(self, relative_path: str) -> dict:
        """获取文件/目录详细信息，返回 TStatus 格式"""
        try:
            info = self.fs.get_info(relative_path)
            return TStatus.ok(data=info).to_dict()
        except Exception as e:
            return TStatus.fail(str(e)).to_dict()

    def pickFileForImport(self, target_subdir: str = "") -> dict:
        """
        弹出文件选择框，将选定文件复制到工作区的目标子目录（默认根目录），
        返回文件相对路径等信息（TStatus 格式）。
        """
        try:
            import tkinter as tk
            from tkinter import filedialog
        except ImportError:
            return TStatus.fail("tkinter 不可用，无法弹出文件选择框").to_dict()

        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        file_path = filedialog.askopenfilename(title="选择文件", parent=root)
        root.destroy()

        if not file_path:
            return TStatus.fail("未选择文件").to_dict()

        # 确保目标子目录存在
        try:
            self.fs.mkdir(target_subdir, exist_ok=True)
        except Exception as e:
            return TStatus.fail(f"创建目标目录失败: {e}").to_dict()

        # 构造目标绝对路径并处理重名
        original_name = os.path.basename(file_path)
        base, ext = os.path.splitext(original_name)
        dst_rel = os.path.join(target_subdir, original_name).replace('\\', '/')
        counter = 1
        while self.fs.exists(dst_rel):
            new_name = f"{base}_{counter}{ext}"
            dst_rel = os.path.join(target_subdir, new_name).replace('\\', '/')
            counter += 1

        # 复制外部文件到目标（外部源绝对路径 → 工作区相对路径）
        dst_abs = self.fs.abspath(dst_rel)
        try:
            shutil.copy2(file_path, dst_abs)
        except Exception as e:
            return TStatus.fail(f"复制文件失败: {e}").to_dict()

        # 返回相对路径信息
        data = {
            "file_path": dst_rel,
            "file_name": os.path.basename(dst_rel),
            "original_path": file_path
        }
        return TStatus.ok(data=data).to_dict()

    def selectFileForTask(self) -> dict:
        """
        弹出文件选择对话框，智能处理路径：
        - 若所选文件已在工作区内 → 直接返回相对路径，copied=False
        - 若所选文件在工作区外 → 自动复制到 file_cache/，返回相对路径，copied=True
        返回 TStatus 格式。
        """
        workspace = self.getWorkspace()
        if not workspace:
            return TStatus.fail("工作区未设置").to_dict()

        try:
            import tkinter as tk
            from tkinter import filedialog
        except ImportError:
            return TStatus.fail("tkinter 不可用，无法弹出文件选择框").to_dict()

        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        file_abs = filedialog.askopenfilename(
            title="选择文件",
            initialdir=os.path.abspath(workspace)
        )
        root.destroy()

        if not file_abs:
            return TStatus.fail("未选择文件").to_dict()

        # 标准化路径
        try:
            workspace_abs = os.path.abspath(workspace)
            file_abs_norm = os.path.abspath(file_abs)
        except Exception as e:
            return TStatus.fail(f"路径解析失败: {e}").to_dict()

        # 如果已在工作区内，直接返回相对路径
        if file_abs_norm.startswith(workspace_abs):
            rel_path = os.path.relpath(file_abs_norm, workspace_abs).replace('\\', '/')
            return TStatus.ok(data={
                "file_path": rel_path,
                "file_name": os.path.basename(file_abs_norm),
                "copied": False
            }).to_dict()

        # 工作区外 → 复制到 file_cache
        try:
            cache_dir = "file_cache"
            self.fs.mkdir(cache_dir, exist_ok=True)
        except Exception as e:
            return TStatus.fail(f"创建 file_cache 失败: {e}").to_dict()

        original_name = os.path.basename(file_abs_norm)
        base, ext = os.path.splitext(original_name)
        dst_rel = os.path.join(cache_dir, original_name).replace('\\', '/')
        counter = 1
        while self.fs.exists(dst_rel):
            new_name = f"{base}_{counter}{ext}"
            dst_rel = os.path.join(cache_dir, new_name).replace('\\', '/')
            counter += 1

        dst_abs = self.fs.abspath(dst_rel)
        try:
            shutil.copy2(file_abs_norm, dst_abs)
        except Exception as e:
            return TStatus.fail(f"复制文件失败: {e}").to_dict()

        return TStatus.ok(data={
            "file_path": dst_rel,
            "file_name": os.path.basename(dst_rel),
            "copied": True
        }).to_dict()
#!/usr/bin/env python3
"""
WebView2 独立进程（无 Flask 版）
- 主线程运行 WebView2 窗口
- 后台线程处理事件注入（pywebview 保证线程安全）
- 支持从外部文件注入脚本
- 窗口关闭时通知主进程清理（直接 HTTP 调用主进程）
- 支持通过 --cdp-port 指定调试端口
- 支持通过 --app-config 传递应用级配置（窗口尺寸等）
- 启动就绪通过 stdout 输出 __WORKER_READY__ 通知主进程
"""

import os
import sys
import json
import time
import threading
import argparse
import requests
import webview
from app_bridge import AppBridge
from shared import get_logger, config

if sys.platform == 'win32':
    import ctypes

logger = get_logger("webview2_worker")
main_port = config.get('http.port', 18888)

# 可跨函数访问的上下文（仅限必要全局）
_ctx = {
    "instance_id": None,
    "workspace": None,
    "user_root": None,
    "cdp_port": None,
    "user_data_dir": None,
    "bridge": None,
}

def start_webview2(start_url: str, inject_script: str = None, debug: bool = False,
                   app_config: dict = None):
    """
    启动 WebView2 窗口
    """
    app_config = app_config or {}
    window_cfg = app_config.get("window", {})
    width = window_cfg.get("width", 1024)
    height = window_cfg.get("height", 768)
    resizable = window_cfg.get("resizable", True)
    on_top = window_cfg.get("on_top", True)

    # --- 限制窗口尺寸不超过屏幕分辨率 ---
    if sys.platform == 'win32':
        try:
            user32 = ctypes.windll.user32
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rect = RECT()
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                screen_w = rect.right - rect.left
                screen_h = rect.bottom - rect.top
                if width > screen_w:
                    logger.info(f"窗口宽度 {width} 超过屏幕宽度 {screen_w}，已限制")
                    width = screen_w
                if height > screen_h:
                    logger.info(f"窗口高度 {height} 超过屏幕高度 {screen_h}，已限制")
                    height = screen_h
        except Exception as e:
            logger.warning(f"获取屏幕分辨率失败，使用默认尺寸: {e}")
    logger.info(app_config)
    # 创建桥接实例
    bridge = AppBridge()
    _ctx["bridge"] = bridge
    window = webview.create_window(
        title=f"实例：{_ctx['instance_id']}",
        url=start_url or "about:blank",
        width=width,
        height=height,
        resizable=resizable,
        text_select=True,
        focus=True,
        on_top=on_top,
        js_api=bridge,
    )

    bridge.set_window(window)

    # 窗口关闭事件（直接通知主进程，保留原有逻辑）
    def on_closed():
        logger.info("WebView2 window closed, cleaning up")
        try:
            requests.post(f"http://127.0.0.1:{main_port}/task/stop",
                          json={"instance_id": _ctx["instance_id"]}, timeout=2)
        except Exception:
            pass
        os._exit(0)

    window.events.closed += on_closed

    # 页面加载完成事件（保留原有注入和标题更新）
    script_injected = False
    api_ready_sent = False

    def on_loaded():
        nonlocal script_injected, api_ready_sent
        
        # 注入外部脚本（仅首次执行）
        if not script_injected and inject_script and os.path.exists(inject_script):
            try:
                with open(inject_script, 'r', encoding='utf-8') as f:
                    js_content = f.read().replace('{{INSTANCE_ID}}', _ctx["instance_id"])
                window.evaluate_js(js_content)
                logger.info(f"Injected script from {inject_script}")
                script_injected = True
            except Exception as e:
                logger.error(f"Injection failed: {e}")

        # 触发 AppBridge 的 ready 回调
        if bridge:
            bridge.onWindowLoaded(window)

        # 更新窗口标题为页面标题
        try:
            title = window.evaluate_js('document.title')
            if title:
                window.set_title(title)
        except Exception as e:
            logger.warning(f"设置窗口标题失败: {e}")

        # 通知前端 API 就绪
        if not api_ready_sent:
            window.evaluate_js("window.onJsApiReady && window.onJsApiReady(window.pywebview.api)")
            api_ready_sent = True

        

    window.events.loaded += on_loaded
    def send_ready():
        print("__WORKER_READY__", flush=True)
    window.events.shown += send_ready
    # 兜底：如果 shown 也没触发，1 秒后强制发送
    #threading.Timer(1.0, send_ready).start()
    # 启动 WebView2 主循环
    try:
        webview.start(gui='edgechromium', http_server=False, private_mode=False,
                      storage_path=_ctx["user_data_dir"], debug=debug)
    except Exception as e:
        logger.error(f"WebView2 启动失败: {e}")
        raise
    finally:
        os._exit(0)


def setup_cdp_and_cache(user_root: str, instance_id: str, cdp_port: int = 0):
    """配置 CDP 端口和 WebView2 缓存目录（原样保留）"""
    cache_dir = os.path.abspath(os.path.join(user_root, "web_caches"))
    os.makedirs(cache_dir, exist_ok=True)
    os.environ['WEBVIEW2_CACHE_FOLDER'] = cache_dir
    
    if cdp_port > 0:
        user_data_dir = os.path.join(cache_dir, f"user_data_{instance_id}")
        os.makedirs(user_data_dir, exist_ok=True)
        os.environ['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = f'--remote-debugging-port={cdp_port}'
        logger.info(f"启用 CDP 端口 {cdp_port}")
        return user_data_dir
    else:
        user_data_dir = os.path.join(cache_dir, "user_data")
        os.makedirs(user_data_dir, exist_ok=True)
        os.environ['WEBVIEW2_USER_DATA_FOLDER'] = user_data_dir
        logger.info("未启用 CDP")
        return user_data_dir


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--instance-id', required=True)
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--user-root', required=True)
    parser.add_argument('--cdp-port', type=int, default=0)
    parser.add_argument('--inject-script', help='注入脚本文件路径')
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('--start-url')
    parser.add_argument('--app-config', type=str, help='应用配置 JSON')

    args = parser.parse_args()

    app_config = {}
    if args.app_config:
        try:
            app_config = json.loads(args.app_config)
        except json.JSONDecodeError:
            logger.warning("app-config JSON 解析失败，使用默认配置")

    _ctx["instance_id"] = args.instance_id
    _ctx["workspace"] = args.workspace
    _ctx["user_root"] = args.user_root
    _ctx["cdp_port"] = args.cdp_port if args.cdp_port > 0 else None
    _ctx["user_data_dir"] = setup_cdp_and_cache(args.user_root, args.instance_id, args.cdp_port)

    # 直接启动 WebView2（无需 Flask 线程）
    start_webview2(
        start_url=args.start_url,
        inject_script=args.inject_script,
        debug=args.debug,
        app_config=app_config
    )


if __name__ == "__main__":
    main()
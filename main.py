#!/usr/bin/env python3
"""
独立微信机器人 - 扫码登录 + 主动拉取消息
重构版本：使用 wxbot_client, wxcdn_client, message_handler, message_history
保留 HTTP 服务、TaskManager、UI 应用等既有功能
"""

import time
import threading
import webbrowser
import qrcode
import logging
import os

import http_service
from shared import config,get_logger,set_log_level
from core.task_manager import TaskManager
from core.scheduler_manager import get_scheduler_manager
from core.notification_router import get_notification_router
# 新模块导入
from wechat.wxbot_client import WeixinBotClient
from wechat.wxcdn_client import WeixinCDNClient
from wechat.message_handler import MessageHandler
from wechat.notification import WechatNotificationSender
from core.web_notification import WebNotificationSender

# ========== 配置常量 ==========
API_BASE_URL = "https://ilinkai.weixin.qq.com"
CDN_BASE_URL = "https://novac2c.cdn.weixin.qq.com/c2c"
CREDENTIALS_FILE = "wechat_credentials.txt"

logger = get_logger("wechat_bot")

# 全局 TaskManager 实例（供其他模块调用，如需要）
taskMgr = None

# 全局客户端实例（在登录后赋值，供消息轮询等使用）
bot_client = None
cdn_client = None
message_handler = None
get_updates_buf = ""


# ---------- 消息轮询线程 ----------
def message_poller():
    global get_updates_buf, bot_client, message_handler
    print("[DEBUG] 消息轮询线程已启动")
    while True:
        try:
            resp = bot_client.get_updates(get_updates_buf)
            if resp is None:
                print("[DEBUG] get_updates 返回 None")
                time.sleep(1)
                continue
            is_success = ('msgs' in resp) or (resp.get('ret') == 0)
            if is_success:
                new_buf = resp.get("get_updates_buf")
                if new_buf:
                    get_updates_buf = new_buf
                msgs = resp.get("msgs", [])
                for msg in msgs:
                    print(f"[DEBUG] 收到消息: {msg.get('msg_id')}")
                    reply=message_handler.process_message(msg=msg)
                    if reply:
                        bot_client.send_text("wechat", reply, msg.get("context_token"))
            else:
                time.sleep(5)
        except Exception as e:
            print(f"[DEBUG] 消息轮询异常: {e}")
            import traceback
            traceback.print_exc()
            time.sleep(5)


# ---------- 主函数 ----------
def main():
    global bot_client, cdn_client, message_handler, taskMgr, get_updates_buf

    # 初始化日志
    level = getattr(logging, config.get("log_level", "INFO").upper(), logging.INFO)
    set_log_level(level)
    logger.info("机器人启动")

    # 1. 启动 HTTP 服务（必须最早，以便 Web 登录窗口可以访问接口）
    http_service.start_service()

    # 2. 创建任务管理器（未登录状态，允许启动 login 应用）
    taskMgr = TaskManager()
    logger.info("TaskManager 已创建（未登录状态）")

    # 3. 准备静态目录和二维码保存路径
    static_dir = config.get("static_dir", "./static")
    os.makedirs(static_dir, exist_ok=True)
    qrcode_path = os.path.join(static_dir, "qrcode.png")

    # 标志位：确保只启动一次 login 应用
    login_app_launched = False

    # ---------- 嵌套的二维码显示回调 ----------
    def display_qrcode(img_content: str):
        nonlocal login_app_launched
        #print(img_content)
        # 1. 根据 img_content 类型生成二维码图片并保存到静态目录
        try:
            if img_content.startswith("http://") or img_content.startswith("https://"):
                # URL 作为二维码数据，生成二维码图片
                qr = qrcode.QRCode(box_size=4)
                qr.add_data(img_content)
                qr.make(fit=True)
                img = qr.make_image(fill_color="black", back_color="white")
                img.save(qrcode_path)
                print(f"✅ 二维码已根据 URL 生成并保存到: {qrcode_path}")
            else:
                # base64 图片数据
                import base64
                img_data = base64.b64decode(img_content)
                with open(qrcode_path, "wb") as f:
                    f.write(img_data)
                print(f"✅ 二维码已保存到: {qrcode_path}")
        except Exception as e:
            print(f"❌ 保存二维码失败: {e}")

        # 2. 启动 Web 登录窗口（仅一次）
        if taskMgr and not login_app_launched:
            try:
                taskMgr.launch_app('login')
                login_app_launched = True
                print("✅ 已打开 Web 登录窗口，请在浏览器中扫码")
            except Exception as e:
                print(f"⚠️ 启动 Web 登录窗口失败: {e}，将使用终端二维码")

        # 3. 终端二维码输出（备选）
        if img_content.startswith("http://") or img_content.startswith("https://"):
            print(f"二维码链接: {img_content}")
            try:
                qr = qrcode.QRCode(box_size=2)
                qr.add_data(img_content)
                qr.print_ascii(invert=True)
            except Exception as e:
                print(f"终端二维码生成失败: {e}")
        else:
            try:
                
                img_data = base64.b64decode(img_content)
                temp_path = "qrcode_temp.png"
                with open(temp_path, "wb") as f:
                    f.write(img_data)
                webbrowser.open(temp_path)
                print(f"✅ 二维码图片已打开: {temp_path}")
            except Exception as e:
                print(f"❌ 二维码生成失败: {e}")

    # 4. 初始化微信客户端并登录
    bot_client = WeixinBotClient(api_base_url=API_BASE_URL)
    if not bot_client.login(credentials_file=CREDENTIALS_FILE, on_qr_callback=display_qrcode):
        print("❌ 登录失败，退出")
        return

    # 登录成功后的处理
    print(f"当前 API baseurl: {bot_client.api_base_url}")
    print(f"当前 bot_token 前10位: {bot_client.token[:10]}...")
    print(f"当前微信用户ID: {bot_client.user_id}")

    # 5. 初始化 CDN 客户端
    cdn_client = WeixinCDNClient(cdn_base_url=CDN_BASE_URL)

    # 6. 初始化消息处理器（需要 bot_client 和 cdn_client）
    message_handler = MessageHandler(cdn_client=cdn_client)
    router = get_notification_router()
    router.bind("wechat", WechatNotificationSender(bot_client))
    router.bind("app:home", WebNotificationSender("home"))
    # 启动计划任务调度器（依赖登录状态）
    scheduler_mgr = get_scheduler_manager()
    scheduler_mgr.start()
    logger.info("计划任务调度器已启动")
    # 7. 启动主控面板 home 应用（此时 TaskManager 已检测到登录状态）
    time.sleep(1)  # 等待 HTTP 完全就绪
    if not bot_client.user_id:
        print("❌ 用户ID无效，请删除 wechat_credentials.txt 后重新扫码登录")
        return

    try:
        taskMgr.launch_app('home')
        print("✅ 已启动主控面板")
    except Exception as e:
        print(f"⚠️ 启动 home 应用失败: {e}")

    # 8. 启动消息轮询线程
    poller = threading.Thread(target=message_poller, daemon=True)
    poller.start()
    print("🎉 微信机器人已启动，正在等待消息...")

    # 主线程保持运行
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n👋 退出")


if __name__ == "__main__":
    main()
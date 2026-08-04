#!/usr/bin/env python3
"""
统一 HTTP 服务
- 微信消息发送代理
- 自然语言命令处理
- 消息历史查询
"""

import os
import threading
import time
from flask import Flask, request, jsonify
from shared import config, get_logger
from flask_cors import CORS
from shared.protocol import Message
from core.command_processor import CommandProcessor
from core.context import get_robot_context
from core.session_context import get_session_context
from core.message_history import get_message_history
from core.app_manager import app_manager
from core.notification_router import get_notification_router
from core.ws_server import start_ws_server,broadcast_sync

# 蓝图导入
from blueprints.public import public_bp
from blueprints.app_backend import app_backend_bp
from blueprints.app_manager import app_manager_bp
from blueprints.execution import execution_bp
from blueprints.wechat import wechat_bp
from blueprints.knowledge import knowledge_bp
from blueprints.history_api import history_bp 
from blueprints.skills_api import skills_bp
from blueprints.agent_api import agent_bp
from blueprints.workflow_api import workflow_bp
from blueprints.data_api import data_bp
from blueprints.admin_api import admin_bp
from core.task_manager import get_task_manager
from werkzeug.utils import secure_filename
from blueprints.token_api import token_bp
from blueprints.issues_api import issues_bp


logger = get_logger("http_service")
cmd_processor = CommandProcessor()

app = Flask(__name__)
CORS(app)

# 注册蓝图
app.register_blueprint(public_bp)
app.register_blueprint(app_backend_bp)   # /api/fn
app.register_blueprint(app_manager_bp)   # /api/apps
app.register_blueprint(execution_bp)#注册执行器蓝图
app.register_blueprint(wechat_bp)   # 注册微信发送蓝图
app.register_blueprint(knowledge_bp)   # 注册知识库蓝图
app.register_blueprint(history_bp)
app.register_blueprint(skills_bp)
app.register_blueprint(agent_bp)
app.register_blueprint(workflow_bp)
app.register_blueprint(data_bp)
app.register_blueprint(token_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(issues_bp)
# ========== 自然语言命令与历史 ==========

@app.route('/api/command', methods=['POST'])
def handle_command():
    ctx = get_robot_context()
    if not ctx.is_logged_in():
        return jsonify({'error': '机器人未登录，请先扫码登录'}), 401
    #统一初始化
    scene='app:home'
    text=''
    attachments=[]
    topic_key=''
    # 处理 multipart/form-data（Web 端文件上传）
    if request.files:
        file = request.files.get('file')
        text = request.form.get('text', '')
        scene = request.form.get('scene', 'app:home')        # 建议默认 app:home
        topic_key = request.form.get('topic_key', '')
        if file and file.filename:
            file_cache_dir = ctx.workspace.path("file_cache")
            os.makedirs(file_cache_dir, exist_ok=True)
            timestamp = int(time.time())
            safe_name = secure_filename(file.filename)
            unique_name = f"{timestamp}_{safe_name}"
            file_path = os.path.join(file_cache_dir, unique_name)
            file.save(file_path)

            # 构造标准附件项
            attachments.append({
                "path": file_path,
                "name": file.filename,
                "type": "file"          # 暂无其他类型，统一为 file
            })
    else:
        # JSON 请求
        data = request.get_json()
        if not data:
            return jsonify({'error': '无效的请求体'}), 400

        text = data.get('text', '')
        scene = data.get('scene', 'app:home')
        topic_key = data.get('topic_key')
        # 新协议优先：attachments 数组
        attachments = data.get('attachments', [])
        
    #Web发来的人类消息无context_token，消息体只有content和attachments
    msg = ctx.createMsg(type="chat",scene=scene)
    msg.buildMsgBody(content=text,attachments=attachments)
    # ✅ 支持外部指定 topic_key（主题已绑定智能体，无需传 agent_key）
    if topic_key:
        msg.topic_key = topic_key

    # 调用新的统一入口
    dictRet=cmd_processor.process_msg(msg)
    if dictRet:
        print(dictRet)
    return jsonify(dictRet)
#工作区发起:单一文件+技能
@app.route('/api/execute_on_file', methods=['POST'])
def execute_skill_on_file():
    """
    对工作区内的文件执行指定技能
    请求体：{"file_path": "相对路径", "skill_name": "技能名", "params": {...}}
    返回：{"success": true, "job_id": "..."}
    """
    ctx = get_robot_context()
    if not ctx.is_logged_in():
        return jsonify({"success": False, "error": "未登录"}), 401

    data = request.get_json()
    if not data:
        return jsonify({"success": False, "error": "请求体为空"}), 400

    file_path = data.get('file_path')
    skill_name = data.get('skill_name')
    skill_params = data.get('params', {})

    if not file_path or not skill_name:
        return jsonify({"success": False, "error": "缺少 file_path 或 skill_name"}), 400

    skill_params['file_path'] = file_path   # 直接透传前端构建好的相对路径
    logger.info(file_path)
    try:
        tm = get_task_manager()
        if tm is None:
            return jsonify({"success": False, "error": "任务管理器未就绪"}), 503
        msg = ctx.createMsg(type="file",scene="app:home")
        msg.buildMsgBody(content=f"文件管理器对{file_path}执行技能{skill_name}")
        msg.topic_key='system_messages'
        msg.agent_key='agent_broker'
        ret = tm.call_skill(
            action=skill_name,
            params=skill_params,
            msg=msg
        )
        sc = get_session_context()
        sc.recv_message(msg)
        return jsonify(ret)
    except Exception as e:
        logger.error(f"提交文件技能作业失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/history', methods=['GET'])
def get_history():
    ctx = get_robot_context()
    if not ctx.is_logged_in():
        return jsonify({'error': '机器人未登录'}), 401
    history = get_message_history()
    
    limit = request.args.get('limit', default=20, type=int)
    offset = request.args.get('offset', default=0, type=int)
    topic_key = request.args.get('topic_key')

    if topic_key:
        # 按主题获取
        msgs = history.get_messages_by_topic(topic_key, limit=limit)
        total = len(msgs)  # 若需精确总数可单独查询
    else:
        msgs, total = history.get_paginated_with_total(limit=limit, offset=offset)
    
    return jsonify({
        "success": True,
        "messages": msgs,
        "total": total,
        "limit": limit,
        "offset": offset
    })
@app.route('/api/send', methods=['POST'])
def send_to_topic():
    ctx = get_robot_context()
    if not ctx.is_logged_in():
        return jsonify({'error': '机器人未登录，请先扫码登录'}), 401
    data = request.get_json()
    text = data.get('text', '')
    scene = data.get('scene', 'app:home')        # 建议默认 app:home
    topic_key = data.get('topic_key', '')
    nti=get_notification_router()
    nti.send_text(recipient=ctx.user_id,message=text,scene=scene,context_token=topic_key)
    return jsonify({
        "success": True   
    })
@app.route('/api/send_app_msg', methods=['POST'])
def send_to_app():
    ctx = get_robot_context()
    if not ctx.is_logged_in():
        return jsonify({'error': '机器人未登录，请先扫码登录'}), 401
    data = request.get_json()
    print(f'send_to_app:{data}')
    event_type = data.get('event_type', '')
    app_name = data.get('app_name', 'home')        # home暂时不区分应用
    body=data.get('body',{})
    broadcast_sync(event_type=event_type,data=body)
    return jsonify({
        "success": True   
    })
# ========== 服务启动 ==========
def start_service():
    app_manager.scan_all_apps()   # ✅ 启动时扫描应用 API
    """启动 HTTP 服务（后台线程）"""
    port = config.get('http.port', 18888)
    def run():
        import logging
        log = logging.getLogger('werkzeug')
        log.setLevel(logging.ERROR)
        app.run(host='127.0.0.1', port=port, threaded=True)

    threading.Thread(target=run, daemon=True).start()
    logger.info(f"HTTP 服务已启动，端口 {port}")

    # === 新增：启动 WebSocket 服务 ===
    ws_port = config.get('ws.port', 8765)  # 在 config.json 中新增 ws.port 字段
    threading.Thread(target=start_ws_server, args=(ws_port,), daemon=True).start()
    logger.info(f"WebSocket 服务已启动，端口 {ws_port}")
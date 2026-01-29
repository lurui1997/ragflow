#
#  Copyright 2024 The InfiniFlow Authors. All Rights Reserved.
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
#
"""
企业微信机器人服务 - 接入 RAGFlow

支持两种模式:
1. 应用消息模式: 创建企业微信自建应用，支持双向通信
2. 群机器人 Webhook 模式: 通过 Webhook 发送消息到群聊

使用方法:
1. 在企业微信管理后台创建自建应用
2. 配置接收消息的 URL 为本服务地址
3. 获取 CorpID, AgentID, Secret, Token, EncodingAESKey
4. 配置环境变量或修改下方配置
5. 运行本服务: python wecom_svr.py
"""

import os
import logging
import hashlib
import time
import threading
import xml.etree.ElementTree as ET
from typing import Optional
from flask import Flask, request, jsonify
import requests

# 尝试导入加解密模块
try:
    from wecom_crypto import WXBizMsgCrypt, WXBizMsgCryptError
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False

# ============ 配置区域 ============
# RAGFlow 配置
RAGFLOW_API_URL = os.getenv('RAGFLOW_API_URL', 'http://localhost/v1/api')
RAGFLOW_API_KEY = os.getenv('RAGFLOW_API_KEY', 'ragflow-xxxxxxxxxxxxxxxxxxxxxxxxxxxxx')

# 企业微信配置
WECOM_CORP_ID = os.getenv('WECOM_CORP_ID', 'your_corp_id')  # 企业ID
WECOM_AGENT_ID = os.getenv('WECOM_AGENT_ID', '1000001')  # 应用ID
WECOM_SECRET = os.getenv('WECOM_SECRET', 'your_secret')  # 应用Secret
WECOM_TOKEN = os.getenv('WECOM_TOKEN', 'your_token')  # 用于验证消息签名
WECOM_ENCODING_AES_KEY = os.getenv('WECOM_ENCODING_AES_KEY', '')  # 消息加解密密钥（可选）

# 群机器人 Webhook URL（可选，用于发送群消息）
WECOM_WEBHOOK_URL = os.getenv('WECOM_WEBHOOK_URL', '')

# 服务配置
SERVICE_HOST = os.getenv('WECOM_SERVICE_HOST', '0.0.0.0')
SERVICE_PORT = int(os.getenv('WECOM_SERVICE_PORT', '8080'))
# ============ 配置区域结束 ============

# 设置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger('wecom_svr')

app = Flask(__name__)

# 存储会话ID映射 {user_id: conversation_id}
conversations = {}

# 缓存 access_token
access_token_cache = {
    'token': None,
    'expires_at': 0
}

# 初始化加解密器（如果配置了 EncodingAESKey）
wx_crypt = None
if CRYPTO_AVAILABLE and WECOM_ENCODING_AES_KEY:
    try:
        wx_crypt = WXBizMsgCrypt(WECOM_TOKEN, WECOM_ENCODING_AES_KEY, WECOM_CORP_ID)
        logger.info("WXBizMsgCrypt initialized successfully")
    except Exception as e:
        logger.warning(f"Failed to initialize WXBizMsgCrypt: {e}")
        wx_crypt = None


def get_access_token() -> Optional[str]:
    """
    获取企业微信 access_token
    access_token 有效期为 7200 秒，需要缓存
    """
    current_time = time.time()

    # 检查缓存
    if access_token_cache['token'] and current_time < access_token_cache['expires_at']:
        return access_token_cache['token']

    url = f"https://qyapi.weixin.qq.com/cgi-bin/gettoken?corpid={WECOM_CORP_ID}&corpsecret={WECOM_SECRET}"

    try:
        response = requests.get(url, timeout=10)
        data = response.json()

        if data.get('errcode') == 0:
            access_token_cache['token'] = data['access_token']
            access_token_cache['expires_at'] = current_time + data['expires_in'] - 300  # 提前5分钟过期
            logger.info("Successfully obtained access_token")
            return data['access_token']
        else:
            logger.error(f"Failed to get access_token: {data}")
            return None
    except Exception as e:
        logger.exception(f"Exception when getting access_token: {e}")
        return None


def verify_signature(signature: str, timestamp: str, nonce: str) -> bool:
    """
    验证企业微信消息签名
    """
    params = [WECOM_TOKEN, timestamp, nonce]
    params.sort()
    sha1 = hashlib.sha1()
    sha1.update(''.join(params).encode('utf-8'))
    calculated_signature = sha1.hexdigest()
    return calculated_signature == signature


def parse_xml_message(xml_data: str) -> dict:
    """
    解析企业微信 XML 消息
    """
    root = ET.fromstring(xml_data)
    msg = {}
    for child in root:
        msg[child.tag] = child.text
    return msg


def get_ragflow_reply(user_input: str, user_id: str) -> str:
    """
    调用 RAGFlow API 获取回复
    """
    headers = {
        "Authorization": f"Bearer {RAGFLOW_API_KEY}",
        "Content-Type": "application/json"
    }

    # 获取或创建会话
    conversation_id = conversations.get(user_id)

    if not conversation_id:
        # 创建新会话
        url = f"{RAGFLOW_API_URL}/new_conversation"
        params = {"user_id": user_id}

        try:
            response = requests.get(url, headers=headers, params=params, timeout=30)
            if response.status_code == 200:
                data = response.json()
                if data.get("code") == 0:
                    conversation_id = data["data"]["id"]
                    conversations[user_id] = conversation_id
                    logger.info(f"Created new conversation for user {user_id}: {conversation_id}")
                else:
                    logger.error(f"Failed to create conversation: {data.get('message')}")
                    return f"抱歉，无法创建会话: {data.get('message')}"
            else:
                logger.error(f"HTTP error when creating conversation: {response.status_code}")
                return f"抱歉，无法连接到 RAGFlow API，HTTP 状态码: {response.status_code}"
        except Exception as e:
            logger.exception(f"Exception when creating conversation: {e}")
            return f"抱歉，发生内部错误: {str(e)}"

    # 发送消息获取回复
    url = f"{RAGFLOW_API_URL}/completion"
    payload = {
        "conversation_id": conversation_id,
        "messages": [{"role": "user", "content": user_input}],
        "quote": False,
        "stream": False
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=60)
        if response.status_code == 200:
            data = response.json()
            if data.get("code") == 0:
                answer = data["data"]["answer"]
                logger.info(f"Got reply for user {user_id}")
                return answer
            else:
                logger.error(f"Failed to get answer: {data.get('message')}")
                return f"抱歉，无法获取回复: {data.get('message')}"
        else:
            logger.error(f"HTTP error when getting answer: {response.status_code}")
            return f"抱歉，无法连接到 RAGFlow API，HTTP 状态码: {response.status_code}"
    except Exception as e:
        logger.exception(f"Exception when getting answer: {e}")
        return f"抱歉，发生内部错误: {str(e)}"


def send_wecom_message(user_id: str, content: str, msg_type: str = "text") -> bool:
    """
    发送企业微信应用消息

    Args:
        user_id: 接收消息的用户ID，可以是 UserID 或 @all
        content: 消息内容
        msg_type: 消息类型，支持 text, markdown
    """
    access_token = get_access_token()
    if not access_token:
        logger.error("Cannot send message: no access_token")
        return False

    url = f"https://qyapi.weixin.qq.com/cgi-bin/message/send?access_token={access_token}"

    if msg_type == "text":
        payload = {
            "touser": user_id,
            "msgtype": "text",
            "agentid": int(WECOM_AGENT_ID),
            "text": {"content": content},
            "safe": 0
        }
    elif msg_type == "markdown":
        payload = {
            "touser": user_id,
            "msgtype": "markdown",
            "agentid": int(WECOM_AGENT_ID),
            "markdown": {"content": content}
        }
    else:
        logger.error(f"Unsupported message type: {msg_type}")
        return False

    try:
        response = requests.post(url, json=payload, timeout=10)
        data = response.json()

        if data.get('errcode') == 0:
            logger.info(f"Successfully sent message to {user_id}")
            return True
        else:
            logger.error(f"Failed to send message: {data}")
            return False
    except Exception as e:
        logger.exception(f"Exception when sending message: {e}")
        return False


def send_webhook_message(content: str, msg_type: str = "text", mentioned_list: list = None) -> bool:
    """
    通过群机器人 Webhook 发送消息

    Args:
        content: 消息内容
        msg_type: 消息类型，支持 text, markdown
        mentioned_list: @的用户列表，如 ["wangqing", "@all"]
    """
    if not WECOM_WEBHOOK_URL:
        logger.error("WECOM_WEBHOOK_URL not configured")
        return False

    if msg_type == "text":
        payload = {
            "msgtype": "text",
            "text": {
                "content": content,
                "mentioned_list": mentioned_list or []
            }
        }
    elif msg_type == "markdown":
        payload = {
            "msgtype": "markdown",
            "markdown": {"content": content}
        }
    else:
        logger.error(f"Unsupported message type: {msg_type}")
        return False

    try:
        response = requests.post(WECOM_WEBHOOK_URL, json=payload, timeout=10)
        data = response.json()

        if data.get('errcode') == 0:
            logger.info("Successfully sent webhook message")
            return True
        else:
            logger.error(f"Failed to send webhook message: {data}")
            return False
    except Exception as e:
        logger.exception(f"Exception when sending webhook message: {e}")
        return False


@app.route('/wecom/callback', methods=['GET', 'POST'])
def wecom_callback():
    """
    企业微信消息回调接口

    GET 请求: 验证 URL 有效性
    POST 请求: 接收消息
    """
    # 获取签名参数
    msg_signature = request.args.get('msg_signature', '')
    timestamp = request.args.get('timestamp', '')
    nonce = request.args.get('nonce', '')

    if request.method == 'GET':
        # URL 验证
        echostr = request.args.get('echostr', '')

        # 如果启用了加密，使用加解密器验证
        if wx_crypt:
            ret, decrypted_echostr = wx_crypt.verify_url(msg_signature, timestamp, nonce, echostr)
            if ret == 0:
                logger.info("URL verification successful (encrypted mode)")
                return decrypted_echostr
            else:
                logger.error(f"URL verification failed: error code {ret}")
                return "Verification failed", 403
        else:
            # 简单签名验证
            if verify_signature(msg_signature, timestamp, nonce):
                logger.info("URL verification successful")
                return echostr
            else:
                logger.error("URL verification failed")
                return "Verification failed", 403

    elif request.method == 'POST':
        # 接收消息
        try:
            xml_data = request.data.decode('utf-8')
            logger.debug(f"Received XML: {xml_data}")

            # 解析消息（如果启用加密，先解密）
            if wx_crypt:
                ret, decrypted_xml = wx_crypt.decrypt_msg(msg_signature, timestamp, nonce, xml_data)
                if ret != 0:
                    logger.error(f"Failed to decrypt message: error code {ret}")
                    return "Decrypt failed", 400
                msg = parse_xml_message(decrypted_xml)
            else:
                msg = parse_xml_message(xml_data)

            msg_type = msg.get('MsgType', '')
            from_user = msg.get('FromUserName', '')
            content = msg.get('Content', '')

            logger.info(f"Received message from {from_user}: {content[:50] if content else '(empty)'}...")

            if msg_type == 'text' and content:
                # 使用线程异步处理，避免超时
                def async_reply():
                    reply = get_ragflow_reply(content, from_user)
                    send_wecom_message(from_user, reply)

                thread = threading.Thread(target=async_reply)
                thread.start()

            # 返回空响应（或者 success）
            return "success"

        except Exception as e:
            logger.exception(f"Error processing message: {e}")
            return "error", 500


@app.route('/wecom/send', methods=['POST'])
def send_message_api():
    """
    主动发送消息的 API 接口

    请求体:
    {
        "user_id": "用户ID或@all",
        "content": "消息内容",
        "msg_type": "text或markdown"
    }
    """
    try:
        data = request.json
        user_id = data.get('user_id', '@all')
        content = data.get('content', '')
        msg_type = data.get('msg_type', 'text')

        if not content:
            return jsonify({"code": 400, "message": "content is required"}), 400

        success = send_wecom_message(user_id, content, msg_type)

        if success:
            return jsonify({"code": 0, "message": "success"})
        else:
            return jsonify({"code": 500, "message": "failed to send message"}), 500

    except Exception as e:
        logger.exception(f"Error in send_message_api: {e}")
        return jsonify({"code": 500, "message": str(e)}), 500


@app.route('/wecom/webhook', methods=['POST'])
def webhook_api():
    """
    通过群机器人 Webhook 发送消息的 API 接口

    请求体:
    {
        "content": "消息内容",
        "msg_type": "text或markdown",
        "mentioned_list": ["user1", "@all"]
    }
    """
    try:
        data = request.json
        content = data.get('content', '')
        msg_type = data.get('msg_type', 'text')
        mentioned_list = data.get('mentioned_list', [])

        if not content:
            return jsonify({"code": 400, "message": "content is required"}), 400

        success = send_webhook_message(content, msg_type, mentioned_list)

        if success:
            return jsonify({"code": 0, "message": "success"})
        else:
            return jsonify({"code": 500, "message": "failed to send webhook message"}), 500

    except Exception as e:
        logger.exception(f"Error in webhook_api: {e}")
        return jsonify({"code": 500, "message": str(e)}), 500


@app.route('/wecom/chat', methods=['POST'])
def chat_api():
    """
    聊天 API 接口 - 直接调用 RAGFlow 并返回结果
    可用于测试或其他集成场景

    请求体:
    {
        "user_id": "用户标识",
        "message": "用户消息"
    }
    """
    try:
        data = request.json
        user_id = data.get('user_id', 'default_user')
        message = data.get('message', '')

        if not message:
            return jsonify({"code": 400, "message": "message is required"}), 400

        reply = get_ragflow_reply(message, user_id)

        return jsonify({
            "code": 0,
            "message": "success",
            "data": {"reply": reply}
        })

    except Exception as e:
        logger.exception(f"Error in chat_api: {e}")
        return jsonify({"code": 500, "message": str(e)}), 500


@app.route('/wecom/reset', methods=['POST'])
def reset_conversation():
    """
    重置用户会话

    请求体:
    {
        "user_id": "用户ID"
    }
    """
    try:
        data = request.json
        user_id = data.get('user_id', '')

        if not user_id:
            return jsonify({"code": 400, "message": "user_id is required"}), 400

        if user_id in conversations:
            del conversations[user_id]
            logger.info(f"Reset conversation for user {user_id}")
            return jsonify({"code": 0, "message": "success"})
        else:
            return jsonify({"code": 404, "message": "conversation not found"}), 404

    except Exception as e:
        logger.exception(f"Error in reset_conversation: {e}")
        return jsonify({"code": 500, "message": str(e)}), 500


@app.route('/health', methods=['GET'])
def health_check():
    """健康检查接口"""
    return jsonify({
        "status": "healthy",
        "service": "wecom_svr",
        "crypto_enabled": wx_crypt is not None,
        "active_conversations": len(conversations)
    })


if __name__ == '__main__':
    logger.info(f"Starting WeCom Bot Service on {SERVICE_HOST}:{SERVICE_PORT}")
    logger.info(f"RAGFlow API URL: {RAGFLOW_API_URL}")
    logger.info(f"WeCom Corp ID: {WECOM_CORP_ID}")
    logger.info(f"WeCom Agent ID: {WECOM_AGENT_ID}")

    app.run(
        host=SERVICE_HOST,
        port=SERVICE_PORT,
        debug=os.getenv('DEBUG', 'false').lower() == 'true'
    )

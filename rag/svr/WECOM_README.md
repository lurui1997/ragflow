# 企业微信机器人接入 RAGFlow 指南

本文档介绍如何将 RAGFlow 接入企业微信，实现智能问答机器人功能。

## 支持的接入方式

### 方式一：企业微信自建应用（推荐）

适用于需要双向通信、支持私聊和群聊的场景。

**优点：**
- 支持接收用户消息并自动回复
- 支持私聊和群聊
- 可以主动推送消息
- 支持消息加密

**配置步骤：**

1. **登录企业微信管理后台**
   - 访问 https://work.weixin.qq.com/wework_admin/loginpage_wx
   - 使用管理员账号登录

2. **创建自建应用**
   - 进入「应用管理」->「自建」->「创建应用」
   - 填写应用名称、Logo、可见范围等信息
   - 记录下 `AgentId` 和 `Secret`

3. **获取企业 ID**
   - 进入「我的企业」->「企业信息」
   - 记录下 `企业ID (CorpID)`

4. **配置接收消息**
   - 在应用详情页，找到「接收消息」->「设置 API 接收」
   - 填写回调 URL: `http://your-server:8080/wecom/callback`
   - 自定义 Token（用于签名验证）
   - （可选）启用消息加密并记录 EncodingAESKey
   - 点击保存，企业微信会验证 URL 是否有效

5. **配置环境变量**
   ```bash
   cp wecom_config.example.env wecom_config.env
   # 编辑 wecom_config.env，填入上述获取的配置
   ```

6. **启动服务**
   ```bash
   # 加载环境变量
   export $(cat wecom_config.env | xargs)

   # 启动服务
   python wecom_svr.py
   ```

### 方式二：群机器人 Webhook

适用于只需要向群聊发送消息的场景（单向通信）。

**优点：**
- 配置简单
- 不需要服务器
- 适合定时推送、告警通知等场景

**配置步骤：**

1. **创建群机器人**
   - 在企业微信群聊中，点击右上角「...」->「添加群机器人」
   - 创建机器人，记录下 Webhook URL

2. **使用 Webhook 发送消息**
   ```python
   import requests

   webhook_url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx"

   # 发送文本消息
   requests.post(webhook_url, json={
       "msgtype": "text",
       "text": {"content": "Hello from RAGFlow!"}
   })

   # 发送 Markdown 消息
   requests.post(webhook_url, json={
       "msgtype": "markdown",
       "markdown": {"content": "# 标题\n> 引用内容"}
   })
   ```

## API 接口说明

### 1. 消息回调接口

```
GET/POST /wecom/callback
```

企业微信消息回调接口，自动接收并处理用户消息。

### 2. 主动发送消息

```
POST /wecom/send
Content-Type: application/json

{
    "user_id": "用户ID或@all",
    "content": "消息内容",
    "msg_type": "text"  // 或 "markdown"
}
```

### 3. 群机器人 Webhook

```
POST /wecom/webhook
Content-Type: application/json

{
    "content": "消息内容",
    "msg_type": "text",  // 或 "markdown"
    "mentioned_list": ["user1", "@all"]  // 可选，@用户
}
```

### 4. 聊天测试接口

```
POST /wecom/chat
Content-Type: application/json

{
    "user_id": "test_user",
    "message": "你好，请介绍一下 RAGFlow"
}

Response:
{
    "code": 0,
    "message": "success",
    "data": {
        "reply": "RAGFlow 是一个..."
    }
}
```

### 5. 健康检查

```
GET /health

Response: {"status": "healthy", "service": "wecom_svr"}
```

## Docker 部署

```dockerfile
FROM python:3.10-slim

WORKDIR /app

COPY wecom_svr.py .
COPY requirements.txt .

RUN pip install -r requirements.txt

EXPOSE 8080

CMD ["python", "wecom_svr.py"]
```

```yaml
# docker-compose.yml
version: '3'
services:
  wecom-bot:
    build: .
    ports:
      - "8080:8080"
    env_file:
      - wecom_config.env
    restart: unless-stopped
```

## 常见问题

### Q: 企业微信验证 URL 失败怎么办？

A: 请检查：
1. 服务器是否可以从公网访问
2. 端口是否正确开放
3. Token 配置是否与企业微信后台一致
4. 服务是否正常运行

### Q: 如何启用消息加密？

A: 如果需要消息加密：
1. 安装 `pycryptodome` 库
2. 在企业微信后台配置 EncodingAESKey
3. 设置环境变量 `WECOM_ENCODING_AES_KEY`
4. 修改代码实现消息加解密（参考企业微信官方示例）

### Q: 回复消息超时怎么办？

A: 企业微信要求 5 秒内响应。本服务采用异步发送方式，先返回空响应，再通过应用消息发送回复，不会超时。

### Q: 如何支持多轮对话？

A: 服务已自动维护每个用户的 `conversation_id`，支持多轮对话。如需清除会话历史，可以重启服务或调用相关 API。

## 参考链接

- [企业微信开发文档](https://developer.work.weixin.qq.com/document/)
- [接收消息与事件](https://developer.work.weixin.qq.com/document/path/90238)
- [发送应用消息](https://developer.work.weixin.qq.com/document/path/90236)
- [群机器人配置说明](https://developer.work.weixin.qq.com/document/path/91770)

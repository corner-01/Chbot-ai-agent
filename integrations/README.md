# 接入 chbot

MCP 和飞书共用已启动的 chbot 服务。单独运行适配器时，在仓库根目录激活虚拟环境并安装依赖。

```sh
python -m pip install -r requirements-agent.txt
```

## MCP

在项目的 `.env` 中设置 `CHBOT_API_BASE_URL=http://127.0.0.1:8000`。如果服务设置了 `CHBOT_API_KEY`，客户端环境必须使用相同的值。

将 MCP 客户端的工作目录设为仓库根目录，启动命令设为虚拟环境的 Python，参数为 `["-m", "integrations.mcp_server"]`。服务使用标准输入输出传递消息。

| 工具 | 用途 |
| --- | --- |
| `list_skills` | 返回当前许可的文本技能，过滤图片专用技能 |
| `invoke_skill` | 传入 `skill` 和任务需要的 `query`，可选 `session_id` |
| `retrieve` | 使用当前知识库检索并返回来源和预览 |
| `service_status` | 查询主服务就绪状态 |
| `submit_feedback` | 对指定的 API 请求提交用户评价 |

例如先调用 `list_skills`，再用下面的参数调用 `invoke_skill`。仅在同一用户的连续对话中复用 `session_id`。反馈请传聊天返回的 `request_id`。

```json
{"skill":"knowledge-qa","query":"如何查看条目详情？","session_id":"demo-1"}
```

读取操作最多尝试两次，执行技能和提交反馈均只尝试一次。默认 HTTP 超时为 30 秒，连接超时 3 秒。较慢的本地模型可通过 `CHBOT_TOOL_TIMEOUT` 调整。桥接层不提供管理员工具，也不加载模型。若使用远程 API，请在可信网络内配置 HTTPS 并使用独立会话。

```sh
python -m scripts.check_mcp
```

上面的自检自动启动一个临时本地服务，用真实 MCP 客户端验证 5 个工具、API 密钥、来源、无答案、反馈与运行时策略。不会连接你的业务知识库。详见[接口约定](../docs/API.md)。

## 飞书长连接

1. 在飞书应用中启用机器人、收发消息权限和长连接，订阅 `im.message.receive_v1`。按需要设置测试人员或群组。
2. 在项目 `.env` 中填写 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`。默认 `FEISHU_BACKEND=rag`，`CHBOT_API_URL=http://127.0.0.1:8000/chat`。如需鉴权，同时设置 `CHBOT_API_KEY`。
3. 先运行本地自检。配置完成后检查连接，再启动机器人。

```sh
python -m integrations.feishu_bot --self-test
python -m integrations.feishu_bot --check
python -m integrations.feishu_bot
```

默认只响应群内提及机器人的消息。使用 `FEISHU_ALLOWED_CHAT_IDS` 限制允许的会话，多个 ID 用逗号分开。群聊上下文按群组和发件人隔离。

设置 `FEISHU_BACKEND=ollama` 可将消息直接发送给 `FEISHU_OLLAMA_API_URL` 指向的模型。该模式跳过 chbot 的工作流、知识检索和记忆管理。

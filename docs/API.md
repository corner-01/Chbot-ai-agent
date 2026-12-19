# chbot HTTP 接口

按[快速开始](../README.md)完成安装，运行 `python main.py`。默认页面位于 [本机 8000 端口](http://127.0.0.1:8000)，交互文档位于 [`/docs`](http://127.0.0.1:8000/docs)。构建网页后 `GET /v1` 返回服务信息。仅使用后端且未构建前端时，`GET /` 返回服务信息。

## 网页接口

内置网页通过同源的 `/api/` 访问服务。每个请求都发送 `X-Chbot-Client: web`，如有 `Origin`，其协议、主机和端口必须与服务一致。登录成功后浏览器自动携带限定在 `/api` 的 HttpOnly、SameSite=Strict Cookie。以 HTTPS 访问时还会设置 Secure。会话 30 天后过期。更换网页口令会使旧会话失效。

| 请求 | 作用 |
| --- | --- |
| `POST /api/bootstrap` | 提交 `{}` 或带 `password` 的 JSON，获取功能、推荐问题和当前工作区对话列表 |
| `POST /api/chat` | 表单 `query`、可选 `thread_id` 和 `image`。新建对话时省略 ID，从流的 `meta.session_id` 获取新 ID |
| `GET /api/threads/{id}` | 读取本工作区对话和评价 |
| `PATCH /api/threads/{id}` | 提交含 `title` 的 JSON，标题最长 80 字符 |
| `DELETE /api/threads/{id}` | 删除对话和关联评价，尝试清理会话缓存。返回 `short_term_cleared` |
| `POST /api/feedback` | 提交 `request_id`、`rating` 和可选 `comment`。只处理本工作区已完成的回答 |
| `GET /api/skills` | 工作区可用的技能目录，不含指令正文与私有路径 |
| `POST /api/knowledge` | 检索资料，本地模式通过请求体字段 q 查询，空查询最多返回 100 条 |
| `GET /api/memory` | 查看长期摘要和偏好 |
| `PUT /api/memory/preferences` | 同时设置 `language` 与 `style`。空字符串清除对应偏好 |
| `DELETE /api/memory/{slot}` | 按返回的摘要 `id` 删除一条长期记忆 |
| `GET /api/status` | 查看检索、模型、记忆后端和会话配置 |

网页口令和程序接口密钥相互独立。默认仅限本机开发。只配置 `CHBOT_API_KEY` 时，内置网页拒绝建立会话。只配置 `CHBOT_WEB_PASSWORD` 时，受保护的程序接口返回 403。网页的 `web_` 请求号由服务生成，程序接口不接受该前缀来更新网页反馈。网关应保留原始 Host 和协议。

## 程序接口

| 方法和路径 | 兼容路径 | 说明 |
|---|---|---|
| `GET /v1/skills` | | 可用技能的名称、标题、描述及处理器 |
| `POST /v1/chat` | `/chat` | 文本问题或明确的偏好设置 |
| `POST /v1/chat/stream` | `/stream`、`/v1/stream` | 同一工作流的 SSE 输出 |
| `POST /v1/chat/image` | | multipart 图片诊断 |
| `POST /v1/retrieve` | `/retrieve` | 仅检索，返回排名、来源、预览和检索分数 |
| `POST /v1/feedback` | `/feedback` | 根据原对话的 `request_id` 提交或更新评价 |
| `GET /v1/feedback/stats`、`GET /v1/feedback/export` | | 统计及审核导出。导出默认关闭，包含原始问答，需要服务密钥和独立审核密钥 |
| `GET /v1/metrics` | `/metrics` | 请求量、失败量、延迟、人工处理提示、记忆降级次数、技能调用和错误码计数 |
| `GET /health/live` | | 进程存活检查 |
| `GET /health/ready` | | 检查模型、检索和记忆后端。可降级的记忆故障不阻断服务 |

配置 `CHBOT_API_KEY` 后，除根路径、健康检查和文档外，上表接口使用 `X-API-Key`。公网部署还需 HTTPS、身份验证、授权、限流与请求体限制。导出还要求服务端设置与 `CHBOT_API_KEY` 不同的 `CHBOT_FEEDBACK_EXPORT_KEY`，请求同时传入 `X-API-Key` 与 `X-Feedback-Export-Key`。请只将后者交给审核人员，禁止传给浏览器、技能或 MCP 客户端。默认不启用外部网页与天气查询，确需启用时设置 `CHBOT_ENABLE_WEB_TOOLS=true`。

## 选择技能

`POST /v1/chat` 和 `POST /v1/chat/stream` 接受相同的 JSON。省略 `skill` 即可自动路由。也可把 `/技能名` 放在 `query` 开头。两种写法同时提供时，名称必须一致。

```json
{"skill":"knowledge-qa","query":"如何查看条目详情？","session_id":"example-1"}
```

回答中的 `data.skill` 和 `data.skill_title` 表示已激活的技能。没有激活时可能为空。流式客户端从 `done` 事件读取它们。`request_id` 对应一轮请求，`session_id` 关联多轮对话。

| 返回码 | 客户端应如何处理 |
| --- | --- |
| `REQUEST_BLOCKED` | 命中敏感请求或禁用短语。程序接口不保存该请求，网页用占位符替换原问题 |
| `SAFETY`、`HUMAN_REQUIRED` | 暂停自动处理，由接入方安排人工核查 |
| `SKILL_BLOCKED`、`TOOL_DENIED` | 受策略或可用能力限制，请勿自动改用其他技能重试 |
| `SKILL_UNAVAILABLE`、`SKILL_INPUT` | 刷新技能目录或核对输入 |
| `POLICY_UNAVAILABLE` | 管理员检查策略路径和 YAML，修复前停止执行 |
| `NO_EVIDENCE`、`IMAGE_UNVERIFIED` | 请求补充匹配的手册、内部标识或清晰图片 |

聊天拒答仍是一次正常完成的 HTTP 请求，客户端检查 `data.handoff` 和 `data.error_code`。直接检索遭策略拦截时返回 HTTP 403。管理员通过独立密钥调用 `POST /v1/skills/reload` 和 `PUT / DELETE /v1/skills/{name}`，完整操作见[技能指南](SKILLS.md)。

## 文本问答和反馈

```powershell
$base = "http://127.0.0.1:8000"
$headers = @{}
if ($env:CHBOT_API_KEY) { $headers["X-API-Key"] = $env:CHBOT_API_KEY }
$body = @{ query = "以后请用中文回答"; session_id = "demo-01" } | ConvertTo-Json
$result = Invoke-RestMethod -Method Post -Uri "$base/v1/chat" -Headers $headers -Body $body -ContentType "application/json; charset=utf-8"
$result.data.response

$feedback = @{ request_id = $result.request_id; rating = "up" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$base/v1/feedback" -Headers $headers -Body $feedback -ContentType "application/json"
```

PowerShell 客户端示例从当前终端环境变量读取 API Key。服务端可从项目的 `.env` 读取。每次请求可传新的 `X-Request-ID`，最多 128 个英文字母、数字或 `_.:@-`。未提供或格式不合法时服务生成新 ID，并在响应头返回。不要把会话号用作每轮请求 ID。并发使用同一个 ID 或重复使用已记录的问答 ID 会收到 HTTP 409。

- `query` 最长 8,000 字符，指定无参数的时钟或清单技能时可省略问题。可省略 `session_id`，后续追问沿用响应中的值。受信网关的 `X-User-ID` 用法见[三层记忆](LANGGRAPH_MEMORY.md)。
- `data.response` 是正文，`data.sources` 是去重的 URL 数组，`data.citations` 保留可用的文件、行、章节、页码和 URL。缺失的元数据不会自动编造。旧索引需要从带位置字段的原始资料更新才能提供这些信息。
- `data.handoff` 表示需要人工处理。可根据 `error_code` 区分 `SAFETY`、`HUMAN_REQUIRED`、`NO_EVIDENCE`、`IMAGE_UNVERIFIED`、`RETRIEVER_UNAVAILABLE`、`VISION_UNAVAILABLE`、`MEMORY_UNAVAILABLE`、`TOOL_TIMEOUT`、`TOOL_DENIED` 和 `TOOL_UNAVAILABLE`。
- `/v1/retrieve` 的正文只接受 `query` 和可选的 `include_content`，返回 `data.retrieval_debug`。每条可以包含 `dense_rank`、`bm25_rank`、`bm25_score`、`rrf_score`、`exact_match`、`keyword_boost`、`hybrid_score`、`reranker_score` 和父块恢复标志。`retrieval_mode=bm25-fallback` 表示向量查询临时失败。
- `debug=true`、检索的 `include_content=true` 需要 `CHBOT_ENABLE_DEBUG=true`。对话的 `evaluate=true` 需要 `CHBOT_ENABLE_EVALUATION=true`，可选 `ground_truth`。
- 反馈使用 `rating=up` 或 `down`，可选 `categories`、`comment`、`expected_answer`。设置 `CHBOT_FEEDBACK_ENABLED=false` 后，程序接口不再记录新问答，提交反馈返回 503。网页仍会保存对话以支持历史回放，评价入口会隐藏。反馈导出按 `request_id` 关联评分、原始问答、技能、来源、耗时与拒答原因，旧数据可能缺少部分字段。负面评价可在本地[审核并导出回归题](../evaluation/README.md#把已确认的反馈加入回归集)。

## 流式对话

```powershell
curl.exe -N -X POST "http://127.0.0.1:8000/v1/chat/stream" -H "Content-Type: application/json" -H "X-API-Key: $env:CHBOT_API_KEY" --data-raw '{"query":"现在几点","session_id":"demo-01"}'
```

SSE 使用 UTF-8 的 `text/event-stream`。每个事件都含同一 `request_id`。首个 `meta` 含会话号。等待期间默认每 10 秒发送 `heartbeat`。按顺序拼接 `delta` 事件中的 `delta` 字段即为正文。标准问答和工具结果可能只有一段。随后是 `sources` 和 `done`。流内失败时以 `error` 结束，不再发送 `done`。鉴权和参数错误在开始推流前返回常规 HTTP 错误。反向代理应关闭响应缓冲。

## 图片诊断

先按[视觉服务说明](../services/vision/README.md)启动独立视觉服务，在主服务设置 `CHBOT_VISION_ENABLED=true` 并重启。关闭时网页和程序接口都拒绝图片请求。启用后主服务向配置的 `VISION_API_BASE_URL` 发送图片。两端如需鉴权，应配置相同的 `VISION_API_KEY`。

```powershell
curl.exe -X POST "http://127.0.0.1:8000/v1/chat/image" -H "X-API-Key: $env:CHBOT_API_KEY" -F "image=@device.png" -F "question=图中告警是什么意思？" -F "session_id=demo-01"
```

默认限制 10 MiB。视觉服务的 `POST /v1/evidence` 只提取证据，避免占用主服务推理槽时回调主服务。直接调用视觉服务的 `/v1/diagnose` 仍可完成独立诊断。

## MCP 客户端接入

单独安装 MCP 依赖。下面的自检使用临时目录、独立的本机示例服务和标准输入输出，无需现有服务或业务数据。

```sh
python -m pip install -r requirements-agent.txt
python -m scripts.check_mcp
```

启动上述文本服务后，将 MCP 客户端的工作目录设为仓库根目录，命令设为虚拟环境的 Python 绝对路径，参数为 `["-m", "integrations.mcp_server"]`。也可在终端运行 `python -m integrations.mcp_server`，进程会等待标准输入中的 MCP 消息。服务使用 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)，无需再加载一份模型。

| 工具 | 参数 | 行为 |
|---|---|---|
| `list_skills` | 无 | 返回可调用的文本技能 |
| `invoke_skill` | `skill`、可选 `query` 与 `session_id` | 通过问答接口调用已安装的技能 |
| `retrieve` | `query` | 调用本地检索接口，返回排名、预览和证据来源 |
| `service_status` | 无 | 读取就绪检查 |
| `submit_feedback` | `request_id`、`rating`、可选 `comment` | 提交用户明确给出的反馈 |

桥接进程读取 `CHBOT_API_BASE_URL` 和 `CHBOT_API_KEY`。HTTP 超时由 `CHBOT_TOOL_TIMEOUT` 控制，默认 30 秒，连接超时 3 秒。读取操作遇到超时、连接错误或服务暂时不可用最多重试一次。技能调用和反馈只发送一次。业务拒答请检查 `data.handoff` 与 `data.error_code`。桥接失败时顶层返回 `status=error`、`error_code` 和 `handoff=true`，不会暴露底层连接信息。

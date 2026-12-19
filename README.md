# chbot

可自行配置的开源全栈知识问答框架。默认知识库为空，不预设机构、角色、行业、手册或问答。未设置 `CHBOT_SYSTEM_PROMPT` 时不会向对话模型发送系统消息。

![chbot](docs/images/desktop.png)

## 框架组成

- React 与 FastAPI 通过 SSE 传输回答片段、引用和请求状态。
- LangGraph 编排输入检查、技能选择、上下文恢复、检索、工具执行与拒答。
- Hybrid RAG 支持 Milvus、BM25、加权 RRF、可选 BGE 重排、标识过滤与父块恢复。
- LangGraph State、Redis TTL 和 SQLite 分别承载当前任务、短期会话和有证据的长期摘要。
- SKILL.md 注册表按需读取技能。鉴权、黑名单和工具授权独立于模型提示。
- 可选 OCR、视觉模型与 MCP 适配层。使用独立环境进行评测。

## 快速开始

```sh
git clone https://github.com/corner-01/Chbot-ai-agent.git
cd Chbot-ai-agent
```

### 使用 Docker Compose

```sh
docker compose up --build
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。Compose 会启动网页、FastAPI 和 Redis。SQLite 数据保存在命名卷中。运行 `docker compose down` 可停止服务并保留该卷。

### 从源码运行

准备 Python 3.11–3.13 和 Node.js 22.12+。在项目根目录创建并激活虚拟环境。

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
```

安装依赖，构建网页并启动服务。Windows 若限制 PowerShell 脚本，可将下方的 `npm` 换成 `npm.cmd`，将 `python` 换成 `.\.venv\Scripts\python.exe`，直接使用虚拟环境。

```sh
python -m pip install -r requirements-web.txt
npm --prefix web ci
npm --prefix web run build
python main.py
```

网页地址同上。源码启动默认在进程内保留短期会话，连接 Redis 的方法见下文。安装完成后，本地检索可以离线运行，无需模型、API 密钥或 GPU。

## 从空白项目开始

复制 `.env.example` 为 `.env`。默认本地模式不加载任何资料。源码运行时，按需设置 `CHBOT_LOCAL_KNOWLEDGE=./knowledge_data`，放入自己的 Markdown、TXT 或 JSON 文件并重启。Compose 已将此目录只读挂载。空库查询会返回 `NO_EVIDENCE`。

生产模式下配置 `CHBOT_MODE=production`、`KNOWLEDGE_FILE`、向量索引和模型。`CHBOT_SYSTEM_PROMPT` 可留空。`CHBOT_MEMORY_TOPICS` 为可选的逗号分隔主题，默认没有业务词表。业务技能放在 `local_skills/`。内置模块仅提供通用工具和检索适配。

[技能扩展](docs/SKILLS.md) · [接口](docs/API.md) · [记忆](docs/LANGGRAPH_MEMORY.md) · [评测](evaluation/README.md) · [隐私边界](docs/PRIVACY.md) · [部署](deployment/api-service/README.md)

仅在可信环境中运行。公开服务前设置 `CHBOT_WEB_PASSWORD` 和 `CHBOT_API_KEY`，并配置身份验证和 HTTPS。请勿提交业务数据与凭据。

## 许可证

[MIT](LICENSE)

# chbot

chbot 是一个可在本地运行的开源全栈知识问答框架。你可以克隆仓库，在网页上提问，跟着代码看 LangGraph 如何选择检索或调用技能，以及 FastAPI 如何把回答和引用传回网页。

**第一次运行无需填写 `.env`，也不需要 API 密钥或模型。** 安装依赖后就能打开网页、使用本地工具、查看对话历史。仓库不包含业务资料、预设身份、模型权重或服务凭据。知识库初始为空，想用自己的资料回答问题时再接入即可。

[快速开始](#快速开始) · [网页选择模型与上传资料](#网页选择模型与上传资料) · [接入第一份资料](#接入第一份资料) · [按需配置](#按需配置) · [源码导读](#源码导读)

![chbot 网页初始界面](docs/images/desktop.png)

## 快速开始

在终端执行以下命令，进入项目根目录后选择一种启动方式。

```sh
git clone https://github.com/corner-01/Chbot-ai-agent.git
cd Chbot-ai-agent
```

### 方式一 · Docker Compose

安装带 Compose 的 Docker 后运行以下命令。无需在宿主机单独安装 Python、Node.js 或 Redis。

```sh
docker compose up --build
```

Compose 会启动网页、FastAPI 和 Redis。SQLite 数据保存在命名卷中。运行 `docker compose down` 可停止服务并保留该卷。

### 方式二 · 从源码运行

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

源码启动默认用进程内存保存短期会话，SQLite 会自动创建。首次安装需要下载依赖，安装完成后本地模式可以离线使用。

### 确认启动成功

打开 [本机网页](http://127.0.0.1:8000)，也可以查看 [API 文档](http://127.0.0.1:8000/docs)。

| 在对话框输入 | 预期结果 |
| --- | --- |
| `/calculator 120 * 20%` | 返回计算结果 `24.0` |
| `/current-time` | 返回服务所在机器的当前时间 |
| 如何启动本地服务？ | 空库时提示资料不足，API 返回 `NO_EVIDENCE`。按下一节接入资料后可看到回答和出处 |

## 网页选择模型与上传资料

按上面的任一方式启动后，打开 [chbot](http://127.0.0.1:8000)。默认本地模式可直接在网页配置，无需安装 Milvus 或嵌入模型。

1. 进入侧栏「知识库」，点击「上传资料」。可先建立一个 UTF-8 文件 `guide.md`，写入「月光图书馆每周五下午三点开放，欢迎到访。」上传成功后马上可以搜索，无需重启。
2. 点击侧栏底部「设置」，在「回答模型」选择下表中的一种方式。
3. 回到对话，问「月光图书馆开放时间是什么？」并展开参考资料核对 `guide.md`。可以在原对话中切换模型，下一次提问生效。

| 回答方式 | 操作 |
| --- | --- |
| 本地摘录 | 默认启用。直接返回命中的原文或标准答案，无需密钥。选择「使用本地摘录」可断开已配置的模型。 |
| Ollama | 先在后端可访问的 Ollama 服务中下载模型，例如 `ollama pull qwen2.5:7b`。刷新列表并选中模型。源码版默认连接 `http://127.0.0.1:11434`，Compose 默认访问 `http://host.docker.internal:11434`。连接失败时检查 `OLLAMA_BASE_URL` 和容器访问权限。 |
| 云端 API | 选择 OpenAI 兼容服务地址，填写模型 ID 和 API Key，确认资料允许外发。部署者可在 `.env` 的 `CHBOT_WEB_API_BASES` 中配置逗号分隔的可信 HTTPS 地址，填空可关闭云端选项。地址须为接口根路径，程序会追加 `/chat/completions`。 |

「测试连接」只发送固定短句，不改变现有配置。「测试并启用」会再次验证，成功后才切换。测试可能计费。知识问答先在本机检索，资料不足时拒答。命中可直返的标准答案时跳过生成，其他情况下由所选模型根据证据组织回答。启用云端后，问题、命中片段、偏好及相关指令可能发送给所选服务。

- 网页上传支持 UTF-8 的 Markdown、TXT 和[问答 JSON](deployment/api-service/README.md#二导入资料)。每份至少 10 个有效字符，单份最多 128 KiB，每个工作区最多 12 份且合计不超过 256 KiB。同名文件需先删除或改名。
- 已上传的文本存入本机 SQLite，按浏览器工作区隔离。上传后只检索工作区资料，删完后恢复部署者配置的默认资料。删除资料不会删除历史对话。清除 Cookie 会失去对原工作区的访问权限。
- 模型选择和密钥仅保存在服务进程内存中，重启后恢复本地摘录。最多保留 64 个已连接工作区。请使用本机或可信 HTTPS 访问，勿上传无权分享的资料。网页配置仅影响当前工作区，不改变其他浏览器或 `/v1` 调用。生产模式下模型和索引仍由部署者统一管理。

## 接入第一份资料

也可以通过目录配置默认资料。未启用网页模型时，本地模式用 BM25 和词频向量检索资料，直接返回命中的原文或标准答案，无需大模型、API 密钥、GPU 或向量数据库。

1. 在项目根目录的 `knowledge_data/` 中新建 UTF-8 文件 `start.md`。目录不存在时先创建它。可以用下面的内容练习。

   ```markdown
   # 本地启动

   安装依赖并构建网页后，在项目根目录运行 `python main.py` 启动服务。
   ```

2. 根据启动方式接入目录并重启服务。修改资料后也需要重启，以便重新建立本地索引。

   | 启动方式 | 操作 |
   | --- | --- |
   | Docker Compose | 已只读挂载 `./knowledge_data/`。在项目根目录执行 `docker compose restart app` |
   | 从源码运行 | 若没有 `.env`，把 [`.env.example`](.env.example) 复制为 `.env`。将其中的 `CHBOT_LOCAL_KNOWLEDGE=` 改为 `CHBOT_LOCAL_KNOWLEDGE=./knowledge_data`，停止原服务后重新执行 `python main.py` |

3. 在「知识库」中搜索「本地启动」，或重新提问「如何启动本地服务？」。回答中应出现 `python main.py`，展开「参考资料」可看到 `start.md`。

本地模式支持 Markdown、TXT 和[指定格式的 JSON 问答](deployment/api-service/README.md#二导入资料)。如果仍然提示资料不足，检查文件是否有正文、`.env` 是否放在项目根目录，以及资料目录是否指向**文件夹**。

## 按需配置

下表列出的功能都可以按需启用。源码运行时将要改的设置写入项目根目录的 `.env`，保留其他默认值即可。修改环境变量后重启服务。

| 想实现的功能 | 需要自己准备的内容 |
| --- | --- |
| 更换知识库 | 准备已获授权的文档。本地模式设置 `CHBOT_LOCAL_KNOWLEDGE`，生产模式设置 `KNOWLEDGE_FILE` |
| 自定义身份和回答规则 | `CHBOT_SYSTEM_PROMPT` 默认为空，留空时不发送系统消息。它仅在调用对话模型时生效，本地摘录和工具结果不会被改写 |
| 使用向量检索与模型生成 | 按[生产部署指南](deployment/api-service/README.md)设置 `CHBOT_MODE=production`，准备 Milvus 或 Milvus Lite、本地嵌入模型和对话模型。启用 BGE 重排还需本地重排模型 |
| 添加技能和限制权限 | 在 `local_skills/<技能名>/SKILL.md` 编写技能，按需设置技能黑名单、工具权限与拒答规则。见[技能指南](docs/SKILLS.md) |
| 跨进程保留短期会话 | Compose 已包含 Redis。源码版可自行启动 Redis，设置 `CHBOT_REDIS_ENABLED=true` 和 `CHBOT_REDIS_URL`。`CHBOT_MEMORY_TOPICS` 是可选的主题词表 |
| 分析图片 | 单独部署 [OCR 和视觉模型服务](services/vision/README.md)，在主服务设置 `CHBOT_VISION_ENABLED=true` 和 `VISION_API_BASE_URL`。启用鉴权时，两端配置相同的 `VISION_API_KEY` |
| 连接 MCP 客户端 | 执行 `python -m pip install -r requirements-agent.txt`。设置 `CHBOT_API_BASE_URL`，如已启用鉴权再填 `CHBOT_API_KEY`。见 [MCP 接入说明](integrations/README.md) |

配置生产模式时，先按[部署指南](deployment/api-service/README.md#一准备环境)设置 `EMBEDDING_MODEL_PATH` 和向量库连接。再根据 `CHBOT_PROVIDER` 选择一组配置。

- `ollama` 使用 `OLLAMA_BASE_URL` 和 `OLLAMA_MODEL`，先在目标服务上准备好同名模型。
- `openai` 使用 `CHBOT_OPENAI_BASE_URL`、`CHBOT_OPENAI_MODEL` 和 `CHBOT_OPENAI_API_KEY`，由你选用的兼容服务提供。模型服务的密钥与保护 chbot 自身接口的 `CHBOT_API_KEY` 分开配置。

根目录的 [`compose.yaml`](compose.yaml) 启动本地模式，只传入其中列出的环境变量。要切换到生产模式，请按部署指南准备完整依赖和服务。仅修改 `.env` 中的 `CHBOT_MODE` 不会改变该 Compose 文件的配置。

**保护自己的数据。** 将密钥保存在本机 `.env`，私有资料、技能和运行数据分别放在 `knowledge_data/`、`local_skills/` 和 `data/`。这些路径已由 Git 忽略。使用远程模型前确认资料允许外发。对外开放前请设置独立的 `CHBOT_WEB_PASSWORD` 和 `CHBOT_API_KEY`，并配置 HTTPS 与访问控制。详见[数据边界](docs/PRIVACY.md)。

## 源码导读

建议从一条提问开始，按下面的顺序跟读。

1. [React 对话页](web/src/Conversation.tsx) 发出请求，[FastAPI 接口](app/service_api.py) 通过 SSE 返回进度、回答片段和来源。
2. [LangGraph 工作流](app/agent.py) 检查输入、恢复上下文，再选择检索或工具。阅读[技能注册表](app/skills.py)可了解动态发现和按需加载。
3. [混合检索](rag/hybrid_search.py) 使用加权 RRF 合并召回结果，支持精确匹配、重排、子块召回与父块恢复。[回答模块](app/answers.py) 负责整理证据和引用。
4. [三层记忆](docs/LANGGRAPH_MEMORY.md) 说明 State、Redis 和 SQLite 如何分工。[评测指南](evaluation/README.md) 介绍如何在本机生成合成测试输入，验证检索和回答。

[HTTP 接口](docs/API.md) · [贡献与测试](CONTRIBUTING.md) · [MIT 许可证](LICENSE)

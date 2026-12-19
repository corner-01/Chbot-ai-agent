# 部署 chbot 与自有知识库

[根目录的 Compose](../../compose.yaml) 启动本地资料与 Redis。接入自有资料时，在主机上安装完整依赖并运行下列命令。使用单个 Uvicorn worker 可以共享模型，保证同一进程内的会话顺序。

## 一、准备环境

使用 Python 3.11–3.13、Node.js 22.12+，在仓库根目录创建并激活虚拟环境。准备 Milvus 服务或本地 Lite 数据目录，以及所选模型服务。可选用 Redis 保留跨进程会话。

```sh
python -m pip install -r requirements.txt
npm --prefix web ci
npm --prefix web run build
```

复制 [`.env.example`](../../.env.example) 为 `.env`。只在本机文件中填写凭据，已存在的系统环境变量优先。下列设置沿用默认目录。

```dotenv
CHBOT_MODE=production
CHBOT_API_HOST=127.0.0.1
CHBOT_API_PORT=8000
CHBOT_REDIS_ENABLED=true
CHBOT_REDIS_URL=redis://127.0.0.1:6379/0
KNOWLEDGE_FILE=./knowledge_data
MILVUS_URI=http://127.0.0.1:19530
MILVUS_COLLECTION=chbot_knowledge_v1
EMBEDDING_MODEL_PATH=./models/embedding
RERANKER_ENABLED=false
CHBOT_PROVIDER=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen2.5:7b
```

- 在 `EMBEDDING_MODEL_PATH` 放入本地可加载的 Sentence Transformers 模型。默认优先用 CUDA，也可以指定 `EMBEDDING_DEVICE=cpu`。启用重排时设置 `RERANKER_ENABLED=true` 并将 `RERANKER_MODEL_PATH` 指向本地交叉编码器。
- 使用 Ollama 时，提前准备与 `OLLAMA_MODEL` 同名的模型。使用 OpenAI 兼容接口时，设置 `CHBOT_PROVIDER=openai`、`CHBOT_OPENAI_BASE_URL`、`CHBOT_OPENAI_MODEL` 和 `CHBOT_OPENAI_API_KEY`。需模型整理的问题和检索证据会发送到该端点，请先确认资料授权。
- 按需设置 `MILVUS_TOKEN`、`MILVUS_DB_NAME`。不同资料集和不同嵌入模型请使用独立的集合名。

### 单机验证

安装 `requirements-lite.txt` 可使用嵌入式 Milvus Lite。它适合单进程试用。验证流程时，先执行 `python -m evaluation.synthetic` 在本地生成合成记录和测试问题，再在独立测试实例中使用以下设置。

```dotenv
CHBOT_MODE=production
CHBOT_REDIS_ENABLED=false
KNOWLEDGE_FILE=./data/synthetic/knowledge
MILVUS_LITE_PATH=./data/milvus/chbot-public.db
MILVUS_COLLECTION=chbot_public
EMBEDDING_MODEL_PATH=./models/embedding
EMBEDDING_DEVICE=cpu
RERANKER_ENABLED=true
RERANKER_MODEL_PATH=./models/bge-reranker-v2-m3
```

`MILVUS_LITE_PATH` 必须以 `.db` 结尾。设置后，索引使用该路径，不传服务端令牌和数据库名称。`MILVUS_URI` 保持服务端 URI 格式。切回独立 Milvus 时清空 `MILVUS_LITE_PATH`。不要让多个进程同时持有同一 Lite 目录。

如需复现合成回归测试，向量模型可使用 [bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5)，重排模型可使用 [bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-reranker-v2-m3)。在已安装完整依赖的虚拟环境中按需下载。请先确认模型授权和磁盘空间。

```sh
python -m pip install -r requirements-lite.txt
hf download BAAI/bge-small-zh-v1.5 --local-dir models/embedding --include "*.json" "*.txt" "1_Pooling/*" "model.safetensors"
hf download BAAI/bge-reranker-v2-m3 --local-dir models/bge-reranker-v2-m3 --include "*.json" "*.model" "model.safetensors"
```

仅运行 [本地检索和标准回答测试](../../evaluation/README.md) 无需聊天模型。启动生产 API 仍需准备可用的模型提供方，以处理资料整理、翻译及自定义知识技能。

## 二、导入资料

在 `knowledge_data/` 下放入获准使用的资料。加载器会递归读取 UTF-8 Markdown 和 TXT、XLSX 首个工作表的各行，以及单条或数组形式的 JSON 问答。Markdown 标题会形成独立章节。按一条问答或一个章节建立父块，再按 `RAG_CHUNK_SIZE` 与 `RAG_CHUNK_OVERLAP` 生成子块。JSON 至少包含 `output` 及 `instruction` 或 `input` 中的一项。可选的 `chapter`、`page`、`url` 用于标记出处。

```json
[
  {
    "instruction": "在何处查看条目信息？",
    "input": "",
    "output": "在目录中选择条目即可查看详情。",
    "chapter": "目录说明",
    "page": 1
  }
]
```

先检查 Milvus 是否可达，再启动服务。目标集合尚不存在时，服务会根据资料建索引。已有集合默认复用。

```sh
python -m scripts.rebuild_milvus_index --check
python main.py
```

资料或向量维度变化时，优先选择新集合并重启，验证后再处理旧集合。命令 `python -m scripts.rebuild_milvus_index --yes` 会**删除配置中的目标集合并重建**，执行前请确认备份和集合名。

## 三、验证与运维

- 打开 [就绪探针](http://127.0.0.1:8000/health/ready) 检查 `retrieval_backend`、`provider` 和 `memory`。用已知问题验证答案、引用及同一会话的追问。Redis 故障时短期记忆降级，可通过探针单独确认。
- [网页](http://127.0.0.1:8000/) 与 API 使用同一域名。若根路径只返回服务信息，请先构建前端，再重启 Python 服务。
- 后台运行可参考 [systemd 示例](chbot-api.service.example)。将账号、目录和 Python 路径改为实际部署值。服务账号需要读取模型和资料，并写入 `data/` 与缓存目录。
- 通过 `CHBOT_MAX_CONCURRENCY` 设置不同会话的并行上限。若实例内存有限，从 1 开始。开启图片功能前先部署[视觉服务](../../services/vision/README.md)。

### 技能与故障处理

- 自定义技能放在 `CHBOT_SKILLS_DIR`，重启后需要保持的禁用项请写入环境变量或单独的策略文件。管理员接口默认关闭。配置和示例见[技能指南](../../docs/SKILLS.md)。
- 初始索引成功后，如果 Milvus 查询临时失败，已有本地资料时可使用 BM25 继续检索。这些结果标注 `bm25-fallback`，不会缓存成正常向量结果。重排模型缺失时降级为融合排序。初始建库失败需先修复知识库配置。
- 调整查询参数后，用独立测试数据核对 `Recall@1`、`MRR`、无答案准确率和误例。校准 `RAG_RERANK_MIN_SCORE` 时同时检查正例被误拒的比例。

## 四、访问与留存

设置互不相同的 `CHBOT_WEB_PASSWORD` 和 `CHBOT_API_KEY`。网页口令只控制入口，同浏览器使用独立访客 Cookie。多人部署应在网关补充身份认证、请求限流、上传大小限制和 HTTPS，限制管理接口、文档及探针的访问。反向代理需保留原始 Host，正确传递协议，仅信任指定代理，并关闭 SSE 响应缓冲。详细约束见[接口文档](../../docs/API.md)。

`CHBOT_MEMORY_DB_PATH` 保存长期偏好和摘要。`CHBOT_FEEDBACK_DB_PATH` 保存网页历史和反馈，包含完整问答。请按数据保存期限分别备份与清理，并限制文件访问权限。模型、原始资料、环境配置和数据库不应放入静态资源目录。

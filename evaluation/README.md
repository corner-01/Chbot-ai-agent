# 检索与回答评测

[合成样例生成器](synthetic.py) 用五个虚构编号和六类界面字段生成 30 条模拟记录，再从同一组模板构造不同的提问。它不读取已有文档、会话或反馈。仓库不含项目数据、题集文件或实际业务指标。

| 文件 | 数量 | 核对内容 |
| --- | ---: | --- |
| `retrieval.json` | 80 | 60 条指定文件和行号，20 条要求无结果，包括未收录型号、错误配对、未覆盖主题和域外问题 |
| `answers.json` | 60 | 改写提问、参考答案、必要事实及应引用的手册记录 |

## 不下载模型即可复现

在仓库根目录运行。脚本在独立临时目录生成样例，无需手动准备数据。轻量评测使用与示例版相同的 BM25 和词频余弦排名，经过混合引擎和真实 LangGraph 问答流程。

```sh
python -m pip install -r requirements-test.txt
python -m evaluation.public_benchmark --out evaluation/results/local.json
```

## 使用 Milvus Lite 与本地 BGE

```sh
python -m pip install -r requirements-lite.txt
python -m evaluation.public_benchmark --backend lite --rerank --out evaluation/results/bge.json
```

示例配置使用 [BAAI/bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5) 和 [BAAI/bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-reranker-v2-m3)。将完整模型目录分别放在 `models/embedding`、`models/bge-reranker-v2-m3`，也可以在**当前终端**设置 `EMBEDDING_MODEL_PATH` 和 `RERANKER_MODEL_PATH`。去掉 `--rerank` 可对照只使用混合召回的结果。指定 `--rerank` 后，如模型未运行或命中没有重排分数，脚本会报错，避免把降级结果当成重排成绩。

合成评测不加载项目 `.env`，每次在子进程使用独立的临时 Milvus Lite 目录和 SQLite 库。禁用 Redis 和外部检索，每个回答问题使用不同的会话。`--out` 会覆盖同名的本地报告，报告中保留每个问题的命中行号、重排分数、回答、缺失事实和错误码。生成的结果默认不提交到 Git。

### 读懂分数

- **Recall@1、Recall@2** 分母是 60 条有答案的检索问题，分子为前 1 条或前 2 条内命中指定来源的数量。
- **MRR** 为这些问题首个正确排名倒数的平均值。未命中记 0。
- **无答案准确率** 单独计算 20 条负例中返回空列表的比例。服务异常不计为成功拒答。
- **回答通过数** 要求未转人工、首条引用命中目标记录，并且答案正文包含全部必要事实。使用手册中的标准答案，无需生成模型。这只能检查检索、路由和回答内容的基本一致性，不能据此推断语义质量、幻觉率或线上准确率。

合成题检查已知流程是否发生回归。模板间存在相关性，不能用来估算生产效果。评估泛化能力请在授权环境中使用独立留出集，并记录模型版本、参数和测试条件。

## 可选的语义评估

`--ragas` 使用本机 `127.0.0.1:11434` 的 Ollama 裁判，模型名由终端的 `OLLAMA_MODEL` 指定，默认 `qwen2.5:7b`。脚本显式传入裁判模型和本地嵌入模型。没有配置时会停止，避免调用其他模型服务。

```sh
python -m evaluation.public_benchmark --backend lite --rerank --ragas --out evaluation/results/ragas.json
```

- **Faithfulness** 检查回答中的陈述能否从检索证据得到支持。
- **Answer Relevancy** 评估回答与提问的相关程度。
- **Context Recall** 检查检索资料覆盖了多少参考回答所需的信息。

每个指标都记录有效评分数量。裁判生成失败的条目需要复查，不计入均分。标准问答与证据源相同，忠实度会受此影响。

## 在已启动的服务上做对照

仅测试独立 HTTP 服务时，先执行以下命令一次。默认生成到 Git 忽略的 `data/synthetic/`，已存在的目录不会被覆盖。

```sh
python -m evaluation.synthetic
```

请用单独的测试实例，设置 `KNOWLEDGE_FILE=./data/synthetic/knowledge`、全新的 Milvus 集合或独立 Lite 路径。生成对照需要临时启用 `CHBOT_ENABLE_DEBUG=true` 才能取回全文。仅在隔离的环境启用它。服务端配置密钥时，评测进程也需要相同的 `CHBOT_API_KEY`。请确认目标 `--api` 或 `--retrieve-api` 是你信任的 chbot 地址。

```sh
python -m evaluation.retrieval_benchmark --cases data/synthetic/retrieval.json
python -m evaluation.run_answer_ab --cases data/synthetic/answers.json --output evaluation/results/generations.jsonl
python -m evaluation.score_answer_ab --input evaluation/results/generations.jsonl --output evaluation/results/summary.json
```

对照组和实验组使用相同的 Ollama 模型和提示模板，后者加入检索证据。评分脚本对候选回答进行盲评，统计正确性、完整性、相关性、幻觉判定、解析失败与语义通过率。裁判返回格式无效时，报告标记为 `INCOMPLETE`，命令返回非零状态。只有两组评分都有效的样本参与语义对比，耗时仍按全部样本统计。不同实验请指定不同的输出文件，避免复用断点续跑的旧答案。对关键故障和异常分歧仍需人工复核。

## 排查检索偏差

先用 `POST /v1/retrieve` 查看 `dense_rank` 和 `bm25_rank`。每路排名从 1 开始，按 `weight / (RAG_RRF_K + rank)` 累加，重复子块在同一列表内只投一次票。融合分乘以 `1 + keyword_boost` 后进入候选重排。型号和故障码约束、低分过滤和父块恢复会影响最终结果。

例如 `ITEM-A1 E.020` 与 `ITEM-A2 E.20` 必须分开。符号归一化保留前导零。过长父块只恢复匹配位置附近的窗口。`parent_restored`、`parent_section_extracted`、`parent_windowed` 表明恢复范围。查看误例时先核对证据，再决定是否调权或补充资料。

## 把已确认的反馈加入回归集

反馈导出默认关闭。按[审核权限说明](../docs/API.md)配置两把独立密钥后，可通过 `GET /v1/feedback/export` 查看需要核对的负面评价，结合 `request_id`、引用和手册原文排查。原始反馈可能含有敏感信息，只在受信环境中审核。下面的命令需要本地反馈数据库的读写权限。

审核者自行写一条去标识的问题、参考答案和目标来源，保存为 `data/feedback/case.json`。行号是可选的 1 起始正整数，来源是相对资料目录的文件名。

```json
{
  "query": "在哪里查看条目信息？",
  "reference": "在目录中选择条目即可查看详情。",
  "expected_source": "handbook.json",
  "expected_row": 11
}
```

```sh
python -m scripts.review_feedback approve REQUEST_ID --case data/feedback/case.json
python -m scripts.review_feedback export --out data/feedback/reviewed.json
python -m evaluation.run_answer_ab --cases data/feedback/reviewed.json --output evaluation/results/reviewed.jsonl
```

将 `REQUEST_ID` 替换成对应的负面评价编号。无需进入评测的条目可执行 `python -m scripts.review_feedback dismiss REQUEST_ID`。导出只包含已审核题目和根据题目内容生成的名称，不自动复制原对话、评论、身份或原始编号。程序不会自动修改生产知识库。请确认人工编写的材料已经去除敏感信息。

改票会撤销原审核，删除网页对话也会连带删除审核记录。已导出的独立文件需另行管理。导出命令不会覆盖同名文件。

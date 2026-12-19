# 参与 chbot

可以通过 [Issues](https://github.com/corner-01/Chbot-ai-agent/issues) 报告问题或讨论改动。请提供操作系统、运行模式、复现步骤和预期结果。截图和请求示例请使用虚构的占位信息，移除密钥、私有地址、对话内容和个人资料。

## 开发环境

按 [README](README.md) 创建并激活虚拟环境。在仓库根目录安装开发依赖。

```sh
python -m pip install -r requirements-test.txt
npm --prefix web ci
```

分别在两个终端启动 `python main.py` 和 `npm --prefix web run dev`。打开 Vite 输出的本地地址，`/api/` 请求将代理到本机 8000 端口。要测试由 FastAPI 提供静态资源的版本，执行 `npm --prefix web run build` 并重启 Python 服务。

| 目录 | 内容 |
| --- | --- |
| `web/src/` | React 页面、客户端接口及 SSE 解析 |
| `app/` | FastAPI 路由、LangGraph 工作流、模型适配、会话和反馈 |
| `skills/`、`app/skills.py` | 内置技能及注册表。私有扩展放进 `local_skills/` |
| `memory/` | Redis 短期窗口、SQLite 长期记忆 |
| `rag/` | 资料加载、标识提取、混合检索和重排 |
| `integrations/`、`services/vision/` | MCP、飞书和独立视觉服务 |
| `tests/`、`web/e2e/` | Python 测试和浏览器交互测试 |
| `evaluation/` | 合成样例生成器、检索与生成对照脚本 |

## 验证改动

在没有生产凭据的本地环境运行。`requirements-test.txt` 可运行常规测试。安装 `requirements.txt` 后还会运行本地向量模型和 Excel 读取的集成测试。

```sh
python -X utf8 -m unittest discover -s tests
python -X utf8 -m scripts.check_memory
python -X utf8 -m scripts.check_mcp
python -X utf8 -m evaluation.public_benchmark
npm --prefix web run format:check
npm --prefix web test
npm --prefix web run build
```

修改技能时检查 `SKILL.md` 的命名、自动匹配、权限拒绝和资源刷新，同时测试网页、REST 与 MCP 调用。涉及检索和重排的改动可按[评测说明](evaluation/README.md)执行完整 Milvus Lite 验证。

首次运行浏览器测试时安装 Chromium。测试会在 `127.0.0.1:18247` 启动独立示例服务，使用临时数据库。默认查找仓库内的 `.venv`，可通过 `CHBOT_TEST_PYTHON` 指定解释器。

```sh
cd web
npx playwright install chromium
npm run test:e2e
```

本机已有 Microsoft Edge 时，可跳过 Chromium 安装，在 PowerShell 中先执行 `$env:CHBOT_TEST_CHANNEL = "msedge"`。需要重新生成文档截图时，设置 `CHBOT_SCREENSHOTS=1` 再运行浏览器测试。

## 提交

- 一个改动聚焦一个目标，修复问题时尽量补充能够复现问题的测试。
- 配置或接口变化时同步更新示例和文档。更新 npm 依赖时一并提交 `web/package-lock.json`。
- 提交前执行 `git diff --check` 和 `git status --short`。保留示例数据，排除真实凭据、模型、私有知识库、运行数据库、日志及生成的评测结果。
- 在拉取请求里说明改动原因、验证步骤和未覆盖的环境。前端改动可附桌面与手机截图。

提交的代码应可按本项目的 [MIT 许可证](LICENSE) 分发。

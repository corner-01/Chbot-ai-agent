# chbot 图片证据服务

图片诊断由独立进程处理。PaddleOCR 提取型号、告警码、数值和单位。Ollama 视觉模型分析画面和设备状态。融合层核对证据，在型号冲突、关键信息不清晰或图片与设备无关时阻止自动检索。

## 证据边界

- 默认识别资料、逆变器、监控界面和相关图纸。若只限定来源，在视觉服务的 `.env` 中设置 `VISION_ALLOWED_BRANDS`，用英文逗号分隔。启用后，OCR 必须能核对一个允许的品牌，名称只部分相同不会通过。
- 数值来自 OCR。提取会保留负数、前导零的告警码以及 `A`、`Ah`、`mW`、`MW` 等单位的区别。视觉模型说明设备状态和可见结构，不能覆盖读数。
- 图片域外、识别到多个型号或故障码、用户描述与图中文字冲突、视觉状态包含 OCR 无法支持的读数等情况会停止检索。返回的 `retrieval_allowed` 和 `conflicts` 可供客户端判断。主服务还会检查手册能否支持型号和故障码。
- [PaddleOCR](https://www.paddleocr.ai/latest/en/version3.x/installation.html) 与 [Ollama 视觉模型](https://ollama.com/library/qwen3-vl:2b-instruct) 在本地运行。默认模型需要先下载，部署时请遵守各模型的使用条款。

## 启动

在仓库根目录创建单独的 Python 3.11 虚拟环境，避免 OCR 和文本模型的依赖冲突。将本目录的 [`.env.example`](.env.example) 复制为 `services/vision/.env`。在 Ollama 中准备与 `VISION_MODEL` 一致的视觉模型。首次使用 PaddleOCR 可能需要下载检测和识别模型。

```powershell
ollama pull qwen3-vl:2b-instruct
py -3.11 -m venv services\vision\.venv
.\services\vision\.venv\Scripts\python.exe -m pip install -r services\vision\requirements.txt
.\scripts\start_vision.ps1
```

也可以在激活视觉环境后，从仓库根目录执行以下命令。

```sh
python -m uvicorn services.vision.app:app --host 127.0.0.1 --port 8011 --workers 1
```

检查 [就绪状态](http://127.0.0.1:8011/health/ready) 和 [交互文档](http://127.0.0.1:8011/docs)。

## 连接网页与主服务

- 在主服务根目录的 `.env` 中设置 `CHBOT_VISION_ENABLED=true` 和 `VISION_API_BASE_URL=http://127.0.0.1:8011`，重新启动主服务。两端如需鉴权，填写相同的 `VISION_API_KEY`。
- 网页通过 `/api/chat` 提交图片。LangGraph 只调用 `POST /v1/evidence` 提取证据，再由主服务完成检索。直接调用 `POST /v1/diagnose` 进行独立诊断时，视觉服务会使用 `CHBOT_API_BASE_URL` 和 `CHBOT_API_KEY` 访问主服务。
- 默认上限为 10 MiB。上传文件及预处理临时文件在请求结束后清理。网页历史保留问题、回答、来源和是否附图的标记。上传前请遮挡不必要的个人信息、二维码和序列号。

[请求与响应格式](API.md)

## 用虚构界面验证

在视觉服务的虚拟环境中，从项目根目录运行。第一条命令创建临时的设备界面并验证 OCR，首次启动会获取公开的检测和识别模型。第二条命令需要已启用图片功能的示例版 chbot、独立视觉服务和本地视觉模型。它会发起两次测试问答，请在测试工作区运行。若启用了主服务鉴权，先在当前终端设置 `CHBOT_API_KEY`。

```sh
python -m scripts.check_vision
python -m scripts.check_vision --api http://127.0.0.1:8000
```

测试使用无品牌的虚构屏幕，请保持 `VISION_ALLOWED_BRANDS` 为空。Windows 机器上的原生推理库有时无法打开带中文的文件路径。服务会尝试系统短路径。如果磁盘禁用了短路径，请将 `PADDLE_PDX_CACHE_HOME` 指向只含英文和数字的目录。

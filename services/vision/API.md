# Vision API

创建 `POST http://127.0.0.1:8011/v1/diagnose` 请求，Body 使用 `multipart/form-data`：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `image` | File | 是 | 待分析图片 |
| `question` | Text | 是 | 用户问题 |
| `session_id` | Text | 否 | 会话标识 |
| `debug` | Text | 否 | 默认 `false` |

若配置了 `VISION_API_KEY`，请求头还需提供 `X-API-Key`。支持的格式与大小限制以
`services/vision/app.py` 中的运行配置为准。公开仓库不附带真实图片和接口响应。

产品不在支持范围时返回 `out_of_domain`。OCR 与视觉模型对厂商、型号或告警的识别存在冲突时返回 `unverified`。这两种情况下 `retrieval_allowed` 都为 `false`，独立诊断不会调用文本服务。

## 仅提取证据

`POST /v1/evidence` 接受相同的 `image`、`question` 和可选 `session_id`。响应的 `data.fusion` 包含识别结果、冲突、检索许可和候选检索问题。这个接口不会回调文本服务，也不返回完整 OCR 或原图。LangGraph 的图片节点只调用该接口，避免单并发服务发生循环等待。原有的 `POST /v1/diagnose` 继续用于独立诊断。

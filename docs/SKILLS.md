# 技能注册与加载

在 `local_skills/<name>/SKILL.md` 中使用 YAML 文件头声明 `name` 和 `description`。目录与名称保持一致。`metadata.chbot-handler` 指定允许的处理器，`metadata.chbot-title` 控制显示标题。正文只在激活时加载。可通过工具授权、黑名单和管理员接口控制可用范围。

![技能入口](images/skills.png)

`chbot-handler` 支持 `knowledge`（默认）、`guide`、`image`、`calculator`、`time`、`search` 和 `weather`。`knowledge` 先查证据，生产模式调用模型时才传入所选技能的说明和参考资料。本地模式摘录已接入的资料，不解释自由文本指令。`guide` 只返回指定的公开资料。其他处理器由服务端代码实现。chbot 不执行包内脚本，不安装依赖，不提供在线上传代码接口。只允许可信维护者写入技能目录。使用远程模型时，相关指令和参考资料可能被发送到该模型。

## 禁用技能、工具或短语

环境变量适合固定配置，修改后重启进程。

```dotenv
CHBOT_SKILL_BLACKLIST=web-search,weather
CHBOT_SKILL_TOOLS=retrieve,vision,calculator,time
CHBOT_TOOL_BLACKLIST=calculator
CHBOT_BLOCKED_PHRASES=内部样例代号
CHBOT_SKILL_POLICY=./local_skills/policy.local.yaml
```

如果设置了 `CHBOT_SKILL_POLICY`，先按[策略样例](skill-policy.example.yaml)创建文件。这里的规则与环境变量取并集，修改文件后下一次请求生效。建议先写入临时文件再原子替换。路径不存在、格式错误、工具名未知或超过 16 KiB 时会暂停技能执行，返回 `POLICY_UNAVAILABLE`。短语匹配会统一全半角与大小写、去掉空白及标点。规则只覆盖已定义的模式。仍须在网关和数据层实施访问控制。

## 运维接口

读取目录用 `GET /v1/skills`，遵守普通 API 的鉴权。网页使用当前工作区的 `GET /api/skills`。两者仅公开可用技能的名称、标题、描述和处理器。

管理接口默认关闭。配置独立的 `CHBOT_SKILL_ADMIN_KEY` 后，在受信管理端发送 `X-Skill-Admin-Key`。请使用独立强随机值，并在网关限制访问。浏览器应用与 MCP 均不接收该密钥。

| 方法与路径 | 效果 |
| --- | --- |
| `POST /v1/skills/reload` | 重新解析清单并清空加载缓存，返回 `enabled`、`loaded` 和错误代码 |
| `DELETE /v1/skills/{name}` | 在当前进程停用技能并卸载缓存，保留磁盘文件 |
| `PUT /v1/skills/{name}` | 扫描并重新注册已安装的技能，仍受黑名单约束 |

```powershell
$base = "http://127.0.0.1:8000/v1/skills"
$admin = @{ "X-Skill-Admin-Key" = $env:CHBOT_SKILL_ADMIN_KEY }
Invoke-RestMethod -Method Post -Uri "$base/reload" -Headers $admin
Invoke-RestMethod -Method Delete -Uri "$base/shift-notes" -Headers $admin
Invoke-RestMethod -Method Put -Uri "$base/shift-notes" -Headers $admin
```

进程内停用在服务重启后失效。多实例部署和持久禁用请用一致的策略文件或环境变量。管理员只管理本机已安装的技能，响应中不包含正文、私有路径或附件。

[HTTP 协议与错误码](API.md) · [MCP 集成](../integrations/README.md) · [注册表实现](../app/skills.py)

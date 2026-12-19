# 三层记忆

每轮创建新的 LangGraph State。短期历史由 Redis 按会话隔离，TTL 和条数上限可配置。不可用时降级为进程内窗口。

SQLite 仅保存有证据且通过置信度门控的结构化摘要和用户确认的偏好。读取时按相关性、时间和置信度排序，重复记录合并。可选主题通过 CHBOT_MEMORY_TOPICS 自行指定。

网页历史和反馈独立存储。删除会话与删除长期摘要是两项操作。Redis 的 TTL 不影响本地持久记录。

运行 `python -m scripts.check_memory` 可在临时环境验证三层路径。

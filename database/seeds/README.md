# database/seeds

初始化种子数据（生产可选）。

建议种子：
- `agent_configs`：默认 Agent 人设（专业/简洁/有耐心/主动/不夸大，§40）与 System Prompt（§39）
- `users`：默认用户（如 阿勇）与语言/时区
- `memories`：若干初始用户偏好（演示长期记忆）

当前后端在首次启动时由 `init_db()` 自动建表；种子可通过 `apps/api` 下的管理脚本或 Alembic `data` 命令写入。

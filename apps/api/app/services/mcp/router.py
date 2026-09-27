"""
MCP Router（对应规范 §15 / §18 / §29 / §31 / §32）。

职责：
- 统一工具注册与分发
- 权限分级（Level 1 无需确认 / Level 2 需确认 / Level 3 必须明确确认）
- 白名单式最小权限，Agent 不直接获得系统 shell
- 记录每次工具调用作为操作审计（§32）

工具注册：各 tools/*.py 暴露 TOOLS 列表，启动时统一注册。
V2 预留（§17）：docker_exec / nas_* / ssh / comfyui / vidu_video / image_generation
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.config import settings


@dataclass
class Tool:
    name: str
    description: str
    level: int = 1  # 1 低 / 2 中 / 3 高
    parameters: dict = field(default_factory=dict)
    handler: Callable[[dict, Any], Awaitable[dict]] = lambda args, ctx: {}


@dataclass
class CallContext:
    user_id: int = 1
    session_id: int | None = None
    task_id: int | None = None


class MCPRouter:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._audit: list[dict] = []

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def register_many(self, tools: list[Tool]) -> None:
        for t in tools:
            self.register(t)

    @property
    def tools_spec(self) -> list[dict]:
        """给 LLM 用的工具描述（OpenAI tools 格式）。"""
        return [
            {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
                "level": t.level,
            }
            for t in self._tools.values()
        ]

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    async def call(self, name: str, args: dict, ctx: CallContext | None = None,
                   confirmed: bool = False) -> dict:
        ctx = ctx or CallContext()
        tool = self._tools.get(name)
        if not tool:
            return {"error": f"未知工具：{name}", "status": "failed"}

        # 权限分级（§29）
        if tool.level >= 2 and not confirmed and not settings.mcp_auto_approve:
            return {
                "status": "needs_confirmation",
                "tool": name,
                "level": tool.level,
                "message": f"工具 {name} 属于 Level {tool.level}，需要用户确认后执行。",
            }

        started = time.time()
        try:
            result = await tool.handler(args, ctx)
            status = "failed" if result.get("error") else "success"
        except Exception as e:  # noqa: BLE001
            result = {"error": str(e)}
            status = "failed"

        duration = round(time.time() - started, 3)
        record = {
            "user_id": ctx.user_id,
            "task_id": ctx.task_id,
            "tool": name,
            "level": tool.level,
            "arguments": args,
            "result": result,
            "status": status,
            "duration": duration,
            "ts": time.strftime("%H:%M:%S"),
        }
        self._audit.append(record)
        return {"status": status, "result": result, "audit": record}

    @property
    def audit_log(self) -> list[dict]:
        return self._audit


# ---- 全局单例 + 注册所有 V1 工具 ----
router = MCPRouter()

from app.services.mcp.tools.calculator import TOOLS as _calc  # noqa: E402
from app.services.mcp.tools.fs_tools import TOOLS as _fs  # noqa: E402
from app.services.mcp.tools.web_tools import TOOLS as _web  # noqa: E402
from app.services.mcp.tools.github_tools import TOOLS as _gh  # noqa: E402
from app.services.mcp.tools.image_tools import TOOLS as _img  # noqa: E402
from app.services.mcp.tools.avatar_tools import TOOLS as _avatar  # noqa: E402
from app.services.mcp.tools.reminder_tools import TOOLS as _remind  # noqa: E402

router.register_many(_calc + _fs + _web + _gh + _img + _avatar + _remind)


def tool_catalog() -> list[dict]:
    """按能力分组返回工具目录，供前端「工具面板」渲染。"""
    groups = {
        "file": {"label": "电脑文件", "hint": "读取/搜索/写入/整理本机文件"},
        "web": {"label": "联网搜索", "hint": "联网检索与网页正文提取"},
        "dev": {"label": "开发相关", "hint": "GitHub 代码检索"},
        "media": {"label": "图像理解", "hint": "图片内容分析"},
        "calc": {"label": "计算", "hint": "表达式计算"},
        "life": {"label": "生活助理", "hint": "定时提醒，到点主动开口"},
        "avatar": {"label": "形象控制", "hint": "换装/换场景/转身/镜头"},
    }
    prefix_map = {
        "file_": "file",
        "web_": "web",
        "github_": "dev",
        "image_": "media",
        "calculator": "calc",
        "reminder_": "life",
        "avatar_": "avatar",
    }
    out: dict[str, dict] = {k: {**v, "tools": []} for k, v in groups.items()}
    for t in router._tools.values():  # noqa: SLF001
        key = next((v for p, v in prefix_map.items() if t.name.startswith(p)), "file")
        out[key]["tools"].append({
            "name": t.name,
            "description": t.description,
            "level": t.level,
        })
    return [v for v in out.values() if v["tools"]]

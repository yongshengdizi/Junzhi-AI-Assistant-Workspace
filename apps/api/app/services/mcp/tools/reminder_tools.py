"""定时提醒工具（MCP）。

用户说「5 分钟后提醒我喝水」「每天早上 8 点提醒我打卡」时，
LLM 调 reminder_set 落库；到点由 services/reminders.py 的调度器主动推送，
她会开口说出提醒内容（不需要用户再发任何消息）。

时间参数三选一：
  in_minutes —— 多少分钟后（最常用；也支持小数，如 0.5 = 30 秒）
  in_seconds —— 多少秒后（短延时/测试用）
  at         —— "HH:MM" 时刻；配合 daily=true 表示每天这个时候，
               否则指今天（已过点则顺延到明天）
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from app.services import reminders
from app.services.mcp.router import Tool

_HHMM = re.compile(r"^(\d{1,2})[:：](\d{1,2})$")


def _resolve_run_at(args: dict) -> tuple[datetime | None, str | None]:
    """把工具参数换算成触发时刻。返回 (run_at, error)。"""
    now = datetime.now()
    if args.get("in_seconds") is not None:
        try:
            sec = float(args["in_seconds"])
        except (TypeError, ValueError):
            return None, "in_seconds 必须是数字"
        if sec <= 0 or sec > 86400 * 30:
            return None, "in_seconds 超出合理范围（0 ~ 30 天）"
        return now + timedelta(seconds=sec), None
    if args.get("in_minutes") is not None:
        try:
            mins = float(args["in_minutes"])
        except (TypeError, ValueError):
            return None, "in_minutes 必须是数字"
        if mins <= 0 or mins > 43200:
            return None, "in_minutes 超出合理范围（0 ~ 30 天）"
        return now + timedelta(minutes=mins), None
    at = str(args.get("at") or "").strip()
    if at:
        m = _HHMM.match(at)
        if not m:
            return None, "at 格式应为 HH:MM，例如 08:30"
        hh, mm = int(m.group(1)), int(m.group(2))
        if hh > 23 or mm > 59:
            return None, "at 不是合法时刻"
        run = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if run <= now:
            run += timedelta(days=1)
        return run, None
    return None, "需要 in_minutes / in_seconds / at 之一来指定提醒时间"


async def _set(args: dict, ctx: Any) -> dict:
    content = str(args.get("content") or "").strip()
    if not content:
        return {"error": "缺少提醒内容 content"}
    if len(content) > 200:
        return {"error": "提醒内容太长（限 200 字）"}
    daily = bool(args.get("daily"))
    run_at, err = _resolve_run_at(args)
    if err:
        return {"error": err}
    r = reminders.create_reminder(content, run_at, "daily" if daily else "once")
    return {
        "ok": True,
        "id": r.id,
        "content": r.content,
        "kind": r.kind,
        "run_at": r.run_at.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "到点她会主动开口提醒，无需用户再发消息；"
        + ("每天都这个点提醒。" if daily else "一次性提醒，触发后自动失效。"),
    }


async def _list(args: dict, ctx: Any) -> dict:
    rows = reminders.list_reminders(enabled_only=True)
    return {
        "ok": True,
        "count": len(rows),
        "reminders": [
            {
                "id": r.id,
                "content": r.content,
                "kind": r.kind,
                "run_at": r.run_at.strftime("%Y-%m-%d %H:%M:%S"),
            }
            for r in rows
        ],
    }


async def _cancel(args: dict, ctx: Any) -> dict:
    if args.get("all"):
        n = reminders.cancel_all()
        return {"ok": True, "cancelled": n, "note": "已取消全部进行中的提醒"}
    try:
        rid = int(args.get("id"))
    except (TypeError, ValueError):
        return {"error": "需要提醒 id（可先 reminder_list 查看），或 all=true 取消全部"}
    ok = reminders.cancel_reminder(rid)
    if not ok:
        return {"error": f"提醒 #{rid} 不存在或已失效"}
    return {"ok": True, "cancelled": 1, "id": rid}


TOOLS = [
    Tool(
        name="reminder_set",
        description=(
            "设置定时提醒：到点时君芷会主动开口说出提醒内容（不需要用户再发消息）。"
            "当用户说「X 分钟后/ X 点时/每天 X 点提醒我……」时使用。"
            "时间三选一：in_minutes（多少分钟后）、in_seconds（多少秒后）、"
            "at（HH:MM 时刻，daily=true 表示每天）。content 为提醒内容。"
        ),
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "提醒内容，如「喝水」「开会」"},
                "in_minutes": {"type": "number", "description": "多少分钟后提醒"},
                "in_seconds": {"type": "number", "description": "多少秒后提醒（短延时）"},
                "at": {"type": "string", "description": "HH:MM 时刻，如 08:30"},
                "daily": {"type": "boolean", "description": "true=每天该时刻重复提醒"},
            },
            "required": ["content"],
        },
        handler=_set,
    ),
    Tool(
        name="reminder_list",
        description="列出所有进行中的定时提醒（id / 内容 / 触发时刻 / 是否每日重复）。",
        level=1,
        parameters={"type": "object", "properties": {}},
        handler=_list,
    ),
    Tool(
        name="reminder_cancel",
        description="取消定时提醒：按 id 取消单个（先 reminder_list 查 id），或 all=true 取消全部。",
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "要取消的提醒 id"},
                "all": {"type": "boolean", "description": "true=取消全部提醒"},
            },
        },
        handler=_cancel,
    ),
]

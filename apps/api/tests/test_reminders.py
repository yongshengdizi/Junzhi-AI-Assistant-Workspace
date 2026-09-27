"""定时提醒：落库 → 到点触发 → 通道投递 → 离线补发，全链路单测。

不依赖 LLM / WebSocket：通道用假的 async 回调代替，验证调度器的核心语义。
项目未装 pytest-asyncio，异步调用统一用 asyncio.run（与其他测试文件一致）。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest

from app.services import reminders
from app.services.mcp.router import router


@pytest.fixture(autouse=True)
def _clean():
    reminders.cancel_all()
    yield
    reminders.cancel_all()


# ---------------------------------------------------------------- 工具层
def test_set_in_minutes():
    res = asyncio.run(router.call("reminder_set", {"content": "喝水", "in_minutes": 5}))
    assert res["status"] == "success"
    r = res["result"]
    assert r["ok"] and r["kind"] == "once" and r["content"] == "喝水"


def test_set_at_daily_rolls_to_future():
    res = asyncio.run(router.call("reminder_set", {"content": "打卡", "at": "08:00", "daily": True}))
    r = res["result"]
    assert r["ok"] and r["kind"] == "daily"
    run_at = datetime.strptime(r["run_at"], "%Y-%m-%d %H:%M:%S")
    assert run_at > datetime.now()  # 无论 08:00 是否已过，都必须落在未来


def test_set_requires_time_and_content():
    r1 = asyncio.run(router.call("reminder_set", {"content": ""}))
    assert r1["result"].get("error")
    r2 = asyncio.run(router.call("reminder_set", {"content": "x"}))
    assert "in_minutes" in r2["result"]["error"]
    r3 = asyncio.run(router.call("reminder_set", {"content": "x", "at": "25:99"}))
    assert r3["result"].get("error")


def test_list_and_cancel():
    asyncio.run(router.call("reminder_set", {"content": "a", "in_minutes": 10}))
    asyncio.run(router.call("reminder_set", {"content": "b", "in_minutes": 20}))
    lst = asyncio.run(router.call("reminder_list", {}))["result"]
    assert lst["count"] >= 2
    rid = lst["reminders"][0]["id"]
    ok = asyncio.run(router.call("reminder_cancel", {"id": rid}))["result"]
    assert ok["ok"]
    gone = asyncio.run(router.call("reminder_cancel", {"id": rid}))["result"]
    assert gone.get("error")  # 重复取消应报错而不是装作成功


# ---------------------------------------------------------------- 调度与投递
def test_fire_due_delivers_and_disables_once():
    reminders.create_reminder("到点了", datetime.now() - timedelta(seconds=1), "once")
    got: list[tuple[str, int]] = []

    async def cb(content: str, rid: int) -> bool:
        got.append((content, rid))
        return True

    token = reminders.add_channel(cb)
    try:
        n = asyncio.run(reminders.fire_due())
    finally:
        reminders.remove_channel(token)
    assert n == 1 and got and got[0][0] == "到点了"
    # once 触发后应停用，不再重复触发
    assert asyncio.run(reminders.fire_due()) == 0


def test_daily_rolls_to_tomorrow():
    reminders.create_reminder("每天", datetime.now() - timedelta(seconds=1), "daily")
    assert asyncio.run(reminders.fire_due()) == 1
    rows = [r for r in reminders.list_reminders() if r.content == "每天"]
    assert rows and rows[0].enabled and rows[0].run_at > datetime.now()


def test_offline_pending_then_catchup():
    """到点时无人在线 → pending_delivery；新连接 deliver_pending 补发。"""
    r = reminders.create_reminder("离线提醒", datetime.now() - timedelta(seconds=1), "once")
    assert asyncio.run(reminders.fire_due()) == 1  # 无通道，投递失败
    rows = [x for x in reminders.list_reminders(enabled_only=False) if x.id == r.id]
    assert rows[0].pending_delivery

    got: list[str] = []

    async def cb(content: str, rid: int) -> bool:
        got.append(content)
        return True

    n = asyncio.run(reminders.deliver_pending(cb))
    assert n >= 1 and "离线提醒" in got
    rows = [x for x in reminders.list_reminders(enabled_only=False) if x.id == r.id]
    assert not rows[0].pending_delivery

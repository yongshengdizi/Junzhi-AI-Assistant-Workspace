"""分级授权与二次确认流程测试（生产默认 MCP_AUTO_APPROVE=false）。"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings
from app.services.agent import AgentOrchestrator
from app.services.mcp.router import router


def _with_manual_approve():
    class _Ctx:
        def __enter__(self):
            self.old = settings.mcp_auto_approve
            settings.mcp_auto_approve = False
            return self

        def __exit__(self, *a):
            settings.mcp_auto_approve = self.old
            return False

    return _Ctx()


def test_level_1_no_confirm_needed():
    with _with_manual_approve():
        r = asyncio.run(router.call("file_list", {"path": ""}))
        assert r["status"] != "needs_confirmation"


def test_level_2_requires_confirm():
    with _with_manual_approve():
        r = asyncio.run(router.call("file_write", {"path": "confirm_test.txt", "content": "x"}))
        assert r["status"] == "needs_confirmation"
        assert r["level"] == 2


def test_level_3_requires_confirm():
    with _with_manual_approve():
        r = asyncio.run(router.call("file_trash", {"paths": ["whatever.txt"]}))
        assert r["status"] == "needs_confirmation"
        assert r["level"] == 3


def test_agent_emits_confirm_event_and_does_not_claim_success():
    """高风险指令应推送 confirm 事件，且回复不能宣称已完成。"""
    events: list[dict] = []

    async def on_event(payload: dict):
        events.append(payload)

    with _with_manual_approve():
        agent = AgentOrchestrator()
        res = asyncio.run(agent.run("在桌面新建一个 confirm_demo.txt，内容为测试", on_event=on_event))

    confirms = [e for e in events if e.get("type") == "confirm"]
    assert confirms, f"未推送 confirm 事件，实际事件：{[e.get('type') for e in events]}"
    assert confirms[0]["level"] == 2
    assert res.pending_confirms

    # 不应出现"已完成/已写入"这类造成错觉的表述
    assert "已写入" not in res.reply
    assert "需要你确认" in res.reply


def test_agent_confirmed_executes():
    """带 confirmed=True 时应真正执行。"""
    events: list[dict] = []

    async def on_event(payload: dict):
        events.append(payload)

    target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_data", "confirmed_ok.txt")
    if os.path.exists(target):
        os.remove(target)

    with _with_manual_approve():
        agent = AgentOrchestrator()
        res = asyncio.run(
            agent.run("在 test_data 新建 confirmed_ok.txt，内容为已确认", confirmed=True, on_event=on_event)
        )

    # mock 模型可能选择 file_write；无论走哪个工具，都不应再出现待确认
    assert not res.pending_confirms
    if os.path.exists(target):
        os.remove(target)

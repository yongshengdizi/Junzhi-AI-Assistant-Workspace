"""会话续接测试。

回归背景：前端会带着 session_id 继续对话，这条路径曾因
`__import__("app.models").Session` 写法错误而抛 AttributeError，
导致浏览器端 WebSocket 请求全部失败（而"不传 session_id"的测试却通过）。
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.agent import AgentOrchestrator


def test_continue_existing_session():
    agent = AgentOrchestrator()
    first = asyncio.run(agent.run("你好，我叫阿勇"))
    assert first.session_id is not None

    # 关键路径：带着已有 session_id 继续对话
    second = asyncio.run(agent.run("帮我计算 1+1", session_id=first.session_id))
    assert second.state == "DONE"
    assert second.session_id == first.session_id
    assert second.reply
    assert "计算" in second.reply or "=" in second.reply


def test_unknown_session_id_falls_back():
    """传入不存在的 session_id 时应自动新建会话，而不是报错。"""
    agent = AgentOrchestrator()
    res = asyncio.run(agent.run("你好", session_id=987654321))
    assert res.state == "DONE"
    assert res.session_id is not None
    assert res.session_id != 987654321


def test_history_survives_across_turns():
    """续接会话时历史应被保留，且不重复写入同一条用户指令。"""
    from app.services.memory import MemoryService

    agent = AgentOrchestrator()
    r1 = asyncio.run(agent.run("记住我喜欢喝咖啡"))
    sid = r1.session_id

    asyncio.run(agent.run("帮我计算 2*3", session_id=sid))
    # 模拟"用户确认后重发"：resend=True 表示历史里已有这条指令
    asyncio.run(agent.run("帮我计算 2*3", session_id=sid, resend=True))

    mem = MemoryService()
    history = mem.get_history(sid)
    user_msgs = [m.content for m in history if m.role == "user"]
    mem.close()

    assert "记住我喜欢喝咖啡" in user_msgs
    # 同一条指令重发不应在历史里留下重复记录
    assert user_msgs.count("帮我计算 2*3") == 1, f"出现重复历史：{user_msgs}"

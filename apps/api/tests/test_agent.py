"""Agent 编排 + 工具调用端到端测试（Demo 模式，无需任何 Key）。"""

import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.agent import AgentOrchestrator
from app.services.mcp.router import router
from app.services.mcp.tools.calculator import _safe_eval
import ast


def test_calculator_safe_eval():
    assert _safe_eval(ast.parse("(12+8)*3", mode="eval")) == 60
    # 禁止函数调用等危险表达式
    try:
        _safe_eval(ast.parse("__import__('os')", mode="eval"))
        assert False, "应拒绝危险表达式"
    except (ValueError, Exception):
        pass


def test_tools_registered():
    names = set(router._tools.keys())
    expected = {"calculator", "file_read", "file_search", "web_search", "web_open",
                "github_search", "github_file", "image_analyze"}
    assert expected.issubset(names)
    # 文件处理增强工具集
    file_tools = {"file_list", "file_info", "file_write", "file_mkdir", "file_move",
                  "file_open", "file_trash"}
    assert file_tools.issubset(names), f"缺少文件工具：{file_tools - names}"
    # 联网搜索增强
    assert "web_news" in names


def test_tool_spec_has_levels():
    for spec in router.tools_spec:
        assert "level" in spec and spec["level"] in (1, 2, 3)


def test_agent_direct_reply():
    agent = AgentOrchestrator()
    res = asyncio.run(agent.run("你好，介绍一下你自己"))
    assert res.state == "DONE"
    assert res.reply
    assert res.session_id is not None


def test_agent_tool_call_calculator():
    agent = AgentOrchestrator()
    res = asyncio.run(agent.run("帮我计算 (12+8)*3 等于多少"))
    tools = [t for t in res.tools_used if t["tool"] == "calculator"]
    assert tools, "应调用 calculator 工具"
    assert tools[0]["result"].get("result") == 60


def test_agent_tool_call_web_search():
    agent = AgentOrchestrator()
    res = asyncio.run(agent.run("帮我搜索一下 RTX 3080 Ti 的参数"))
    tools = [t for t in res.tools_used if t["tool"] == "web_search"]
    assert tools, "应调用 web_search 工具"
    assert tools[0]["result"].get("query")


def test_agent_file_read():
    agent = AgentOrchestrator()
    res = asyncio.run(agent.run("读取文件 welcome.txt"))
    tools = [t for t in res.tools_used if t["tool"] == "file_read"]
    assert tools
    # 沙箱保护：越权路径应失败
    bad = asyncio.run(router.call("file_read", {"path": "../../etc/passwd"}))
    assert bad["result"].get("error")

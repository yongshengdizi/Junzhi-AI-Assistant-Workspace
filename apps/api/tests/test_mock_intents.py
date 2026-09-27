"""Mock 意图识别测试：零 Key 环境下也要能演示全部工具能力。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.llm import _detect_mock_plan


def _plan(text: str):
    res = _detect_mock_plan(text)
    assert res.tool_calls, f"未识别出工具调用：{text}"
    tc = res.tool_calls[0]
    return tc.name, tc.arguments


def test_intent_calculator():
    name, args = _plan("帮我计算 (12+8)*3 等于多少")
    assert name == "calculator"
    assert args["expression"] == "(12+8)*3"


def test_intent_web_search():
    name, args = _plan("帮我搜索一下 AI Agent 最新进展")
    assert name in ("web_search", "web_news")
    assert args.get("query")


def test_intent_web_open():
    name, args = _plan("打开 https://www.python.org 看看内容")
    assert name == "web_open"
    assert args["url"].startswith("https://")


def test_intent_file_list():
    name, args = _plan("列出我桌面上的文件")
    assert name == "file_list"
    assert args["path"]


def test_intent_file_list_default():
    name, args = _plan("看看目录里有什么文件")
    assert name == "file_list"


def test_intent_file_read():
    name, args = _plan("读取文件 welcome.txt")
    assert name == "file_read"
    assert args["path"] == "welcome.txt"


def test_intent_file_search():
    name, args = _plan("在文档里找一下 report 文件")
    assert name in ("file_search", "file_list")
    if name == "file_search":
        assert args.get("keyword") is not None


def test_intent_file_write():
    name, args = _plan("在桌面新建一个 note.txt，内容为你好世界")
    assert name == "file_write"
    assert args["path"].endswith("note.txt")
    assert "你好世界" in args["content"]


def test_intent_mkdir():
    name, args = _plan("在桌面新建一个文件夹 我的项目")
    assert name in ("file_mkdir", "file_write")
    if name == "file_mkdir":
        assert args.get("path")


def test_intent_move():
    name, args = _plan("把桌面/report.txt 重命名为 桌面/报告.txt")
    assert name == "file_move"
    assert args["src"] and args["dst"]


def test_intent_trash():
    name, args = _plan("删除桌面/temp.txt")
    assert name == "file_trash"
    assert args["paths"]


def test_intent_github():
    name, args = _plan("github 上找个开源的 RAG 项目")
    assert name == "github_search"


def test_intent_default_reply():
    res = _detect_mock_plan("你好呀")
    assert not res.tool_calls
    assert res.content

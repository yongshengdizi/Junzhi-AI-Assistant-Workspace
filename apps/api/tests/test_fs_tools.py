"""文件系统工具测试：功能正确性 + 安全边界（白名单/黑名单/盘符根）。"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.mcp.router import router
from app.services.mcp.tools import fs_tools

_TEST_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_data")


def _call(name: str, args: dict) -> dict:
    return asyncio.run(router.call(name, args, confirmed=True))["result"]


# ---------------------------------------------------------------- 基础功能


def test_file_list_returns_entries():
    r = _call("file_list", {"path": _TEST_DATA})
    assert "error" not in r
    names = [i["name"] for i in r["items"]]
    assert "welcome.txt" in names
    assert r["count"] >= 1


def test_file_read_text():
    r = _call("file_read", {"path": os.path.join(_TEST_DATA, "welcome.txt")})
    assert "君芷" in r["content"]
    assert r["format"] == "text"


def test_file_search_by_name():
    r = _call("file_search", {"keyword": "welcome", "path": _TEST_DATA})
    assert r["count"] >= 1
    assert any("welcome" in x["name"] for x in r["results"])


def test_file_search_by_content():
    r = _call("file_search", {"keyword": "关键词内容检索", "path": _TEST_DATA, "content": True})
    assert r["count"] >= 1
    assert any(x.get("match") == "content" for x in r["results"])


def test_file_info():
    r = _call("file_info", {"path": os.path.join(_TEST_DATA, "welcome.txt")})
    assert r["type"] == "file"
    assert r["name"] == "welcome.txt"


# ---------------------------------------------------------------- 写入链路


def test_file_write_and_move_and_mkdir():
    d = os.path.join(_TEST_DATA, "sub_dir")
    r = _call("file_mkdir", {"path": d})
    assert r.get("created") or r.get("note")

    f = os.path.join(_TEST_DATA, "written_by_agent.txt")
    r = _call("file_write", {"path": f, "content": "君芷写入的测试内容"})
    assert r.get("bytes_written", 0) > 0
    assert os.path.isfile(f)

    # 追加
    _call("file_write", {"path": f, "content": "\n第二行", "append": True})
    with open(f, encoding="utf-8") as fh:
        assert "第二行" in fh.read()

    # 重命名
    new_f = os.path.join(_TEST_DATA, "renamed.txt")
    r = _call("file_move", {"src": f, "dst": new_f})
    assert r.get("operation") == "rename"
    assert os.path.isfile(new_f) and not os.path.exists(f)

    # 清理（回收站）
    _call("file_trash", {"paths": [new_f, d]})


def test_recycle_bin_delete():
    f = os.path.join(_TEST_DATA, "to_delete.txt")
    _call("file_write", {"path": f, "content": "待删除"})
    r = _call("file_trash", {"paths": [f]})
    assert r["trashed"] == 1
    assert r["recoverable"] is True
    assert not os.path.exists(f)


def test_trash_batch_limit():
    r = _call("file_trash", {"paths": [f"x{i}.txt" for i in range(11)]})
    assert "error" in r
    assert "10" in r["error"]


# ---------------------------------------------------------------- 安全边界


def test_reject_outside_whitelist():
    r = _call("file_read", {"path": "../../../Windows/System32/drivers/etc/hosts"})
    assert "error" in r


def test_reject_system_directory():
    r = _call("file_read", {"path": "C:/Windows/System32/drivers/etc/hosts"})
    assert "error" in r
    assert "系统目录" in r["error"] or "越权" in r["error"]


def test_reject_drive_root():
    r = _call("file_list", {"path": "C:/"})
    assert "error" in r


def test_reject_delete_whitelist_root():
    r = _call("file_trash", {"paths": [_TEST_DATA]})
    assert r["trashed"] == 0
    assert any("根目录" in str(x.get("error", "")) for x in r["results"])


def test_resolve_path_helpers():
    # 相对路径解析到白名单首目录
    p, err = fs_tools.resolve_path("welcome.txt")
    assert err is None and p.endswith("welcome.txt")
    # 空路径 + default_root
    p, err = fs_tools.resolve_path("", default_root=True)
    assert err is None and p == fs_tools.settings.fs_roots[0]

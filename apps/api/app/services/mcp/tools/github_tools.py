"""GitHub 工具（github_search / github_file，对应 §16 / P1）。

使用 GitHub 公开 REST API；配置了 GITHUB_TOKEN 可提高速率上限，否则走未认证配额。
"""

from __future__ import annotations

import httpx

from app.config import settings
from app.services.mcp.router import Tool

_HEADERS = {"Accept": "application/vnd.github+json"}
if settings.github_token:
    _HEADERS["Authorization"] = f"Bearer {settings.github_token}"


async def run_github_search(args: dict, ctx) -> dict:
    query = str(args.get("query", "")).strip()
    if not query:
        return {"error": "缺少 query 参数"}
    try:
        async with httpx.AsyncClient(timeout=15, headers=_HEADERS) as client:
            resp = await client.get("https://api.github.com/search/repositories", params={"q": query, "per_page": 5})
            resp.raise_for_status()
            data = resp.json()
        items = [
            {"name": it["full_name"], "url": it["html_url"], "stars": it.get("stargazers_count", 0),
             "description": it.get("description", "")}
            for it in data.get("items", [])[:5]
        ]
        return {"query": query, "count": len(items), "repositories": items}
    except Exception as e:  # noqa: BLE001
        return {"error": f"GitHub 搜索失败：{e}"}


async def run_github_file(args: dict, ctx) -> dict:
    repo = str(args.get("repo", "")).strip()
    path = str(args.get("path", "")).strip()
    if not repo or not path:
        return {"error": "缺少 repo 或 path 参数"}
    try:
        async with httpx.AsyncClient(timeout=15, headers=_HEADERS) as client:
            resp = await client.get(f"https://api.github.com/repos/{repo}/contents/{path}")
            resp.raise_for_status()
            data = resp.json()
        import base64

        content = base64.b64decode(data.get("content", "")).decode("utf-8", errors="ignore")
        return {"repo": repo, "path": path, "size": data.get("size", 0), "content": content[:20000]}
    except Exception as e:  # noqa: BLE001
        return {"error": f"读取 GitHub 文件失败：{e}"}


TOOLS = [
    Tool(
        name="github_search",
        description="在 GitHub 搜索仓库。",
        level=1,
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string", "description": "搜索关键词"}},
            "required": ["query"],
        },
        handler=run_github_search,
    ),
    Tool(
        name="github_file",
        description="读取 GitHub 仓库中的文件内容。",
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "仓库名，如 owner/repo"},
                "path": {"type": "string", "description": "文件路径，如 README.md"},
            },
            "required": ["repo", "path"],
        },
        handler=run_github_file,
    ),
]

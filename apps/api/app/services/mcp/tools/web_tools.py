"""联网搜索工具（web_search / web_open / web_news，对应 §16 / §19）。

## 设计

- **多引擎容错**：DuckDuckGo Lite -> Bing -> DuckDuckGo HTML，依次尝试，任一成功即返回
- **结果去重**：按 URL 归一化 + 标题去重，避免同一结果重复出现
- **正文摘要**：可选抓取前 N 条结果的正文摘要，供 LLM 做二次归纳
- **失败兜底**：全部引擎失败时返回结构化提示（不伪造搜索结果）

均为 Level 1 只读工具，无需确认（§29）。
"""

from __future__ import annotations

import asyncio
import html as html_lib
import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from app.services.mcp.router import Tool

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
_TIMEOUT = 15.0


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text or "")
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _b64_decode_padded(s: str) -> str:
    """base64 解码（自动补齐 padding，避免 Invalid base64-encoded string）。"""
    import base64
    try:
        pad = "=" * ((4 - len(s) % 4) % 4)
        return base64.urlsafe_b64decode(s + pad).decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return ""


def _unwrap(url: str) -> str:
    """还原 DDG/Bing 的跳转链接为真实 URL。"""
    if not url:
        return url
    if url.startswith("//"):
        url = "https:" + url
    parsed = urlparse(url)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        if "uddg" in qs:
            return unquote(qs["uddg"][0])
    if "bing.com" in parsed.netloc and parsed.path.startswith("/ck/a"):
        qs = parse_qs(parsed.query)
        u = (qs.get("u") or [""])[0]
        if u.startswith("a1"):
            real = _b64_decode_padded(u[2:])
            if real.startswith("http"):
                return real
    return url


def _parse_anchors(html: str, class_name: str) -> list[dict]:
    """从 HTML 中提取带指定 class 的 <a> 结果（兼容属性顺序与单双引号）。"""
    items: list[dict] = []
    for m in re.finditer(r"<a\s([^>]+)>(.*?)</a>", html, re.S | re.I):
        attrs, raw_title = m.group(1), m.group(2)
        if class_name not in attrs:
            continue
        hm = re.search(r"""href=["']([^"']+)["']""", attrs)
        if not hm:
            continue
        title = _clean(raw_title)
        url = _unwrap(hm.group(1))
        if title and url.startswith("http"):
            items.append({"title": title, "url": url, "snippet": ""})
    return items


def _parse_snippets(html: str) -> list[str]:
    """提取结果摘要（兼容单双引号）。"""
    out = [
        _clean(m.group(1))
        for m in re.finditer(r"""class=["']result-snippet["'][^>]*>(.*?)</(?:td|a|div)>""", html, re.S | re.I)
    ]
    if not out:
        out = [
            _clean(m.group(1))
            for m in re.finditer(r"""result__snippet["'][^>]*>(.*?)</a>""", html, re.S | re.I)
        ]
    return out


def _dedupe(items: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for it in items:
        url = (it.get("url") or "").strip()
        if not url:
            continue
        key = re.sub(r"^https?://(www\.)?", "", url).rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


# --------------------------------------------------------------------------
# 各引擎解析
# --------------------------------------------------------------------------


async def _search_ddg_lite(client: httpx.AsyncClient, query: str, limit: int) -> list[dict]:
    """DuckDuckGo Lite —— 无 JS、结构稳定，中文可用性最好，作为首选引擎。"""
    resp = await client.post("https://lite.duckduckgo.com/lite/", data={"q": query})
    resp.raise_for_status()
    html = resp.text
    items = _parse_anchors(html, "result-link")[:limit]
    for i, sn in enumerate(_parse_snippets(html)[: len(items)]):
        if sn:
            items[i]["snippet"] = sn
    return items


async def _search_ddg_html(client: httpx.AsyncClient, query: str, limit: int) -> list[dict]:
    resp = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
    resp.raise_for_status()
    html = resp.text
    items = _parse_anchors(html, "result__a")[:limit]
    for i, sn in enumerate(_parse_snippets(html)[: len(items)]):
        if sn:
            items[i]["snippet"] = sn
    return items


async def _search_bing(client: httpx.AsyncClient, query: str, limit: int) -> list[dict]:
    """Bing —— 对无 Cookie 请求常返回非结果页，故必须校验结构后才采信。"""
    resp = await client.get(
        "https://www.bing.com/search",
        params={"q": query, "count": str(max(limit, 10)), "setlang": "zh-Hans"},
    )
    resp.raise_for_status()
    html = resp.text
    # 结构性校验：没有 b_algo 结果块说明返回的不是搜索结果页，直接放弃
    if "b_algo" not in html:
        return []
    items: list[dict] = []
    for m in re.finditer(
        r'<li class="b_algo"(.*?)</li>', html, re.S | re.I
    ):
        block = m.group(1)
        hm = re.search(r"""<h2[^>]*>\s*<a[^>]+href=["']([^"']+)["'][^>]*>(.*?)</a>""", block, re.S | re.I)
        if not hm:
            continue
        url, title = _unwrap(hm.group(1)), _clean(hm.group(2))
        sm = re.search(r"<p[^>]*>(.*?)</p>", block, re.S | re.I)
        snippet = _clean(sm.group(1)) if sm else ""
        if title and url.startswith("http"):
            items.append({"title": title, "url": url, "snippet": snippet})
        if len(items) >= limit:
            break
    return items


async def _search_baidu(client: httpx.AsyncClient, query: str, limit: int) -> list[dict]:
    """百度 —— 常触发安全验证，检测到验证页直接放弃。"""
    resp = await client.get("https://www.baidu.com/s", params={"wd": query, "rn": str(max(limit, 10))})
    resp.raise_for_status()
    html = resp.text
    if "安全验证" in html or "wappass" in html or len(html) < 3000:
        return []
    items: list[dict] = []
    for m in re.finditer(
        r"""<h3[^>]*class=["'][^"']*\bt\b[^"']*["'][^>]*>\s*<a[^>]+href=["']([^"']+)["'][^>]*>(.*?)</a>""",
        html, re.S | re.I,
    ):
        url, title = _unwrap(m.group(1)), _clean(m.group(2))
        if title and url.startswith("http"):
            items.append({"title": title, "url": url, "snippet": ""})
        if len(items) >= limit:
            break
    return items


_ENGINES = {
    "ddg": _search_ddg_lite,
    "ddg_html": _search_ddg_html,
    "bing": _search_bing,
    "baidu": _search_baidu,
}
# DDG 实测稳定可用，优先；Bing/百度作为补充（结构校验不通过会自动跳过）
_AUTO_ORDER = ["ddg", "ddg_html", "bing", "baidu"]


async def _fetch_summary(client: httpx.AsyncClient, url: str, max_chars: int = 700) -> str:
    try:
        resp = await client.get(url, timeout=12, follow_redirects=True)
        resp.raise_for_status()
        text = re.sub(r"<script[\s\S]*?</script>", " ", resp.text, flags=re.I)
        text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = html_lib.unescape(text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:max_chars]
    except Exception:  # noqa: BLE001
        return ""


async def run_web_search(args: dict, ctx) -> dict:
    query = str(args.get("query", "")).strip()
    if not query:
        return {"error": "缺少 query 参数"}

    engine = str(args.get("engine", "auto") or "auto").lower()
    limit = max(1, min(int(args.get("max_results", 8) or 8), 20))
    want_summary = bool(args.get("fetch_summary", False))
    summary_count = max(0, min(int(args.get("summary_count", 3) or 0), 5))

    order = _AUTO_ORDER if engine in ("auto", "") else [engine]
    tried: list[str] = []
    items: list[dict] = []
    used = ""

    async with httpx.AsyncClient(timeout=_TIMEOUT, headers=_HEADERS, follow_redirects=True) as client:
        for name in order:
            fn = _ENGINES.get(name)
            if not fn:
                continue
            tried.append(name)
            try:
                got = await fn(client, query, limit)
                if got:
                    items, used = got, name
                    break
            except Exception:  # noqa: BLE001
                continue

        items = _dedupe(items)[:limit]

        if items and want_summary and summary_count:
            targets = items[:summary_count]
            summaries = await asyncio.gather(
                *[_fetch_summary(client, it["url"]) for it in targets],
                return_exceptions=True,
            )
            for it, s in zip(targets, summaries):
                if isinstance(s, str) and s:
                    it["summary"] = s

    if not items:
        return {
            "query": query,
            "engine": used or (tried[-1] if tried else ""),
            "tried": tried,
            "count": 0,
            "results": [],
            "note": "所有搜索引擎均未返回结果（可能是网络受限或关键词无匹配），未伪造结果。",
        }

    return {
        "query": query,
        "engine": used,
        "tried": tried,
        "count": len(items),
        "results": items,
    }


async def run_web_news(args: dict, ctx) -> dict:
    """时效性新闻检索。"""
    query = str(args.get("query", "")).strip()
    if not query:
        return {"error": "缺少 query 参数"}
    limit = max(1, min(int(args.get("max_results", 8) or 8), 20))

    async with httpx.AsyncClient(timeout=_TIMEOUT, headers=_HEADERS, follow_redirects=True) as client:
        try:
            resp = await client.get(
                "https://html.duckduckgo.com/html/",
                params={"q": query, "df": "m"},  # 近一个月
            )
            resp.raise_for_status()
            html = resp.text
            items: list[dict] = []
            for m in re.finditer(r'result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S | re.I):
                url, title = _unwrap(m.group(1)), _clean(m.group(2))
                if title and url.startswith("http"):
                    items.append({"title": title, "url": url, "snippet": ""})
                if len(items) >= limit:
                    break
            snippets = [
                _clean(m.group(1))
                for m in re.finditer(r'result__snippet"[^>]*>(.*?)</a>', html, re.S | re.I)
            ]
            for i, sn in enumerate(snippets[: len(items)]):
                items[i]["snippet"] = sn
            items = _dedupe(items)[:limit]
            if items:
                return {"query": query, "window": "近一个月", "count": len(items), "results": items}
        except Exception:  # noqa: BLE001
            pass

    return {
        "query": query,
        "window": "近一个月",
        "count": 0,
        "results": [],
        "note": "未获取到时效结果（网络受限或无匹配）。",
    }


async def run_web_open(args: dict, ctx) -> dict:
    url = str(args.get("url", "")).strip()
    if not url:
        return {"error": "缺少 url 参数"}
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        async with httpx.AsyncClient(timeout=20, headers=_HEADERS, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            raw = resp.text
            title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
            title = _clean(title_m.group(1)) if title_m else ""
            text = re.sub(r"<script[\s\S]*?</script>", " ", raw, flags=re.I)
            text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
            text = re.sub(r"<(br|/p|/div|/li|/h\d)[^>]*>", "\n", text, flags=re.I)
            text = re.sub(r"<[^>]+>", " ", text)
            text = html_lib.unescape(text)
            text = re.sub(r"[ \t]+", " ", text)
            text = re.sub(r"\n\s*\n+", "\n", text).strip()
        return {"url": url, "title": title, "length": len(text), "text": text[:8000]}
    except Exception as e:  # noqa: BLE001
        return {"error": f"抓取失败：{e}"}


TOOLS = [
    Tool(
        name="web_search",
        description="联网搜索，返回相关结果的标题、链接与摘要。多引擎容错，可选用 fetch_summary 抓取正文摘要。",
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词"},
                "engine": {"type": "string", "description": "指定引擎 auto/ddg/bing/baidu，默认 auto"},
                "max_results": {"type": "integer", "description": "返回条数，默认 8"},
                "fetch_summary": {"type": "boolean", "description": "是否抓取结果正文摘要，默认 false"},
                "summary_count": {"type": "integer", "description": "抓取摘要的条数，默认 3"},
            },
            "required": ["query"],
        },
        handler=run_web_search,
    ),
    Tool(
        name="web_news",
        description="检索近期的时效性资讯/新闻。",
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "关键词"},
                "max_results": {"type": "integer", "description": "返回条数，默认 8"},
            },
            "required": ["query"],
        },
        handler=run_web_news,
    ),
    Tool(
        name="web_open",
        description="抓取并提取网页正文文本，用于深入阅读某个搜索结果。",
        level=1,
        parameters={
            "type": "object",
            "properties": {"url": {"type": "string", "description": "目标网页 URL"}},
            "required": ["url"],
        },
        handler=run_web_open,
    ),
]

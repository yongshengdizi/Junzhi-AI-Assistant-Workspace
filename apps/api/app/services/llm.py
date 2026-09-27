"""
LLM Provider（可插拔，对应规范 §9）。

- mock：本地启发式，零依赖即可演示完整 Agent 工具调用链路
- openai：OpenAI 兼容端点（OpenAI / DeepSeek / Qwen / 自建网关均可）
- 支持主备故障转移（§35）：primary -> secondary -> fallback

统一返回结构 LLMResult：
  content: str
  tool_calls: list[ToolCall]   # OpenAI 风格 {name, arguments}
  finish_reason: str
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import settings
from app.services import usage


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResult:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"


# ---------------------------------------------------------------------------
# 统一消息结构：{"role": "system|user|assistant|tool", "content": str}
# tool 消息额外带 tool_name
# ---------------------------------------------------------------------------


_FILE_EXT = (
    r"txt|md|markdown|docx?|xlsx?|csv|tsv|pdf|json|log|py|js|ts|tsx|html?|xml|yaml|yml|"
    r"ini|cfg|toml|sql|png|jpe?g|gif|webp|zip|rar|7z|mp4|mp3"
)
_DIR_ALIAS_PAT = r"桌面|文档|下载|desktop|documents|downloads|沙箱"


def _extract_target(text: str) -> str:
    """从自然语言中提取文件/目录目标（引号 > 文件名 > 目录别名）。"""
    # 1) 引号包裹最可靠
    m = re.search(r"[「『\"“']([^」』\"”']{1,200})[」』\"”']", text)
    if m:
        return m.group(1).strip()

    # 2) 带扩展名的文件名，要求前置边界（空格/标点），避免把指令词吞进路径
    m = re.search(
        rf"(?:^|[\s「『\"“'：:，,、（(])([^\s/\\，,。；;、]+\.(?:{_FILE_EXT}))", text, re.I
    )
    if m:
        return m.group(1).strip()

    # 3) 剥离指令词后再找（处理「读取文件welcome.txt」这类无空格写法）
    stripped = re.sub(r"(读取|读一下|读读|查看|看看|打开|文件内容|内容)", " ", text)
    m = re.search(rf"([^\s/\\，,。；;、]+\.(?:{_FILE_EXT}))", stripped, re.I)
    if m:
        return m.group(1).strip()

    # 4) 目录别名（可带子路径）
    m = re.search(rf"({_DIR_ALIAS_PAT})((?:[/\\][^，。,\s]*)?)", text, re.I)
    if m:
        return (m.group(1) + (m.group(2) or "")).strip()
    return ""


def _extract_keyword(text: str) -> str:
    """提取搜索关键词。"""
    m = re.search(r"[「『\"“']([^」』\"”']{1,80})[」』\"”']", text)
    if m:
        return m.group(1).strip()
    cleaned = re.sub(rf"({_DIR_ALIAS_PAT})((?:[/\\][^，。,\s]*)?)", "", text)
    cleaned = re.sub(
        r"^(请|帮我|麻烦|我想|我要|在我的|在|从|把|将|给我|一下)+", "", cleaned
    )
    cleaned = re.sub(r"(里面|里边|中|里)(找|查找|搜索|搜|找出|找一下)?", "", cleaned)
    cleaned = re.sub(r"(文件|文档|文件夹|目录)", " ", cleaned)
    cleaned = re.sub(r"(找一下|找出|查找|搜索|搜一下|找|查一下|查查|搜)", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" 的了？?。.，,")
    return cleaned


def _detect_mock_plan(message: str) -> LLMResult:
    """mock 模式下，用启发式规则模拟「意图识别 + 工具选择」。

    覆盖：计算 / 联网搜索 / 时效资讯 / 网页阅读 / 文件读取 / 列目录 /
    文件搜索 / 写入 / 建目录 / 移动重命名 / 回收站删除 / 系统打开 / GitHub。
    """
    text = message.strip()

    def _tc(name: str, args: dict) -> LLMResult:
        return LLMResult(content="", tool_calls=[ToolCall(name=name, arguments=args)],
                         finish_reason="tool_calls")

    # ---------- 计算 ----------
    if re.search(r"计算|算一下|算算|calc|evaluate", text, re.I) and re.search(r"[\d\+\-\*/\(\)]", text):
        expr = re.sub(r"[^0-9\+\-\*/\(\)\.\s]", "", text).strip()
        if expr:
            return _tc("calculator", {"expression": expr})

    # ---------- 删除（Level 3，需确认）----------
    if re.search(r"删除|删掉|移除|清理掉|清掉|移到回收站|丢到回收站", text):
        target = _extract_target(text)
        if target:
            return _tc("file_trash", {"paths": [target]})

    # ---------- 新建文件夹（须先于写文件判断）----------
    if re.search(r"(新建|创建|建立|建个|建一个)\s*(一个)?\s*(文件夹|目录|文件夹夹)", text):
        base = _extract_target(text)
        # 「新建文件夹 我的项目」——把文件夹名拼到目录别名之后
        nm = re.search(r"(?:文件夹|目录)\s*[:：]?\s*([\w\u4e00-\u9fff\-]{1,40})", text)
        name = nm.group(1).strip() if nm else ""
        if name and base and not base.endswith(name):
            base = f"{base}/{name}" if base else name
        target = base or name
        if target:
            return _tc("file_mkdir", {"path": target})

    # ---------- 写入文件 ----------
    if re.search(
        rf"(写入|保存到|存到|存成|做个文件|新建文件|创建文件|生成文件|"
        rf"新建一个?\s*\S+\.(?:{_FILE_EXT})|创建一个?\s*\S+\.(?:{_FILE_EXT})|生成一个?\s*\S+\.(?:{_FILE_EXT}))",
        text, re.I,
    ):
        target = _extract_target(text)
        cm = re.search(r"(?:内容为|内容是|内容[:：]|写入|写上)\s*[:：]?\s*(.+)$", text)
        content = cm.group(1).strip() if cm else "（由君芷写入的示例内容）"
        if target:
            return _tc("file_write", {"path": target, "content": content})

    # ---------- 移动 / 重命名 ----------
    m = re.search(r"(?:把|将)\s*(.+?)\s*(?:移动|挪动|移到|移动)(?:到|至)\s*(.+)", text)
    if m:
        src, dst = _extract_target(m.group(1)), _extract_target(m.group(2))
        if src and dst:
            return _tc("file_move", {"src": src, "dst": dst})
    m = re.search(r"(?:把|将)\s*(.+?)\s*(?:重命名为|改名为|改名成|改名)\s*(.+)", text)
    if m:
        src, dst = _extract_target(m.group(1)), _extract_target(m.group(2))
        if src and dst:
            return _tc("file_move", {"src": src, "dst": dst})

    # ---------- 打开网页 ----------
    um = re.search(r"(https?://[^\s，。]+|www\.[^\s，。]+)", text)
    if um and re.search(r"打开|访问|看看|阅读|爬取|抓取", text):
        return _tc("web_open", {"url": um.group(1)})

    # ---------- 读文件（先于搜索，避免被"搜索"截走）----------
    if re.search(r"读取|读一下|读读|查看.*内容|看看.*内容|文件内容|打开.*\.", text):
        target = _extract_target(text)
        if target:
            return _tc("file_read", {"path": target})

    # ---------- 列目录 ----------
    if re.search(r"列出|列一下|有哪些|有什么|目录内容|文件列表|文件夹里|里面是什么|桌面上", text):
        target = _extract_target(text)
        if target or re.search(_DIR_ALIAS_PAT, text, re.I) or re.search(r"目录|文件夹", text):
            return _tc("file_list", {"path": target})

    # ---------- 文件搜索 ----------
    if re.search(r"(找一下|找出|查找|搜索|搜一下|找|查)", text) and re.search(r"(文件|文档|文件夹|目录)", text):
        return _tc("file_search", {
            "keyword": _extract_keyword(text),
            "path": _extract_target(text),
            "content": bool(re.search(r"内容|包含|含有", text)),
        })

    # ---------- GitHub ----------
    if re.search(r"github|仓库|开源项目|repo", text, re.I):
        kw = _extract_keyword(text) or text
        return _tc("github_search", {"query": kw, "type": "repositories"})

    # ---------- 时效资讯 ----------
    if re.search(r"最新|新闻|动态|进展|近期|最近", text) and re.search(r"搜索|查|找|了解|看看|资讯", text):
        return _tc("web_news", {"query": _extract_keyword(text) or text})

    # ---------- 联网搜索 ----------
    if re.search(r"搜索|搜一下|搜|查一下|查查|search|google|百度|资料|是什么|怎么样|介绍一下|什么是", text, re.I):
        query = _extract_keyword(text) or text
        return _tc("web_search", {"query": query, "fetch_summary": True, "summary_count": 3})

    # ---------- 默认直接回答 ----------
    return LLMResult(
        content=(
            f"（本地演示模式）我理解你的需求是：「{text}」。\n\n"
            "当前未配置真实大模型 Key，由本地规则引擎响应。你可以直接试这些指令：\n"
            "· 帮我搜索一下 AI Agent 最新进展\n"
            "· 列出我桌面上的文件\n"
            "· 读取文件 welcome.txt\n"
            "· 在桌面新建一个 note.txt，内容为你好\n\n"
            "配置 LLM_PROVIDER / LLM_API_KEY 后即可切换为真实大模型，理解力会显著提升。"
        ),
        finish_reason="stop",
    )


def _fmt_tool_result(name: str, result: dict) -> str:
    """把工具结果渲染成人类可读文本，避免直接把原始 JSON 丢给用户。"""
    if not isinstance(result, dict):
        return str(result)
    if result.get("error"):
        return f"❌ 执行失败：{result['error']}"
    if result.get("status") == "needs_confirmation":
        return f"⚠️ 需要你确认后执行：{result.get('message', '')}"

    if name == "web_search" or name == "web_news":
        items = result.get("results", [])
        if not items:
            return result.get("note", "未找到相关结果。")
        lines = [f"🔍 找到 {len(items)} 条相关结果（引擎：{result.get('engine', 'auto')}）：", ""]
        for i, it in enumerate(items[:6], 1):
            lines.append(f"{i}. {it.get('title', '')}")
            lines.append(f"   {it.get('url', '')}")
            sn = (it.get("snippet") or it.get("summary") or "").strip()
            if sn:
                lines.append(f"   {sn[:150]}")
        return "\n".join(lines)

    if name == "file_list":
        items = result.get("items", [])
        lines = [f"📁 {result.get('path', '')}",
                 f"共 {result.get('count', 0)} 项（{result.get('dir_count', 0)} 个目录 / {result.get('file_count', 0)} 个文件）", ""]
        for it in items[:30]:
            icon = "📁" if it.get("type") == "dir" else "📄"
            lines.append(f"{icon} {it.get('name', '')}   {it.get('size', '')}   {it.get('modified', '')}")
        if len(items) > 30:
            lines.append(f"… 其余 {len(items) - 30} 项已省略")
        return "\n".join(lines)

    if name == "file_read":
        fmt = result.get("format")
        head = f"📄 {result.get('path', '')}（{result.get('size', '')}，格式：{fmt}）"
        body = result.get("content", "")
        if fmt == "table":
            body = f"列：{', '.join(result.get('columns', []))}｜共 {result.get('rows', 0)} 行\n\n{body}"
        elif fmt == "xlsx":
            body = "\n\n".join(f"工作表「{s['name']}」({s['dims']})\n{s['preview']}" for s in result.get("sheets", []))
        return f"{head}\n\n{body[:3000]}"

    if name == "file_search":
        items = result.get("results", [])
        if not items:
            return f"没有找到匹配「{result.get('keyword', '')}」的文件。"
        lines = [f"🔎 找到 {len(items)} 个匹配项：", ""]
        for it in items[:30]:
            tag = {"filename": "文件名匹配", "content": "内容匹配", "listed": "列出"}.get(it.get("match"), "")
            lines.append(f"• {it.get('name', '')}  [{tag}]  {it.get('modified', '')}")
            if it.get("snippet"):
                lines.append(f"    {it['snippet'][:120]}")
        return "\n".join(lines)

    if name == "file_write":
        return f"✅ 已{'追加' if result.get('operation') == 'append' else '写入'}：{result.get('path', '')}（{result.get('size', '')}）"
    if name == "file_mkdir":
        return f"✅ 已创建目录：{result.get('path', '')}"
    if name == "file_move":
        return f"✅ 已{'重命名' if result.get('operation') == 'rename' else '移动'}：{result.get('src', '')} → {result.get('dst', '')}"
    if name == "file_trash":
        ok = result.get("trashed", 0)
        lines = [f"🗑️ 已移入回收站 {ok} 项（可从回收站还原）："]
        for r in result.get("results", []):
            lines.append(f"• {'✅' if r.get('ok') else '❌'} {r.get('path', '')} {r.get('error', '')}")
        return "\n".join(lines)
    if name == "file_open":
        return f"✅ 已用系统默认程序打开：{result.get('path', '')}"
    if name == "calculator":
        return f"🧮 {result.get('expression', '')} = {result.get('result', '')}"
    if name == "web_open":
        return f"📖 {result.get('title') or result.get('url', '')}\n\n{(result.get('text') or '')[:2500]}"

    return json.dumps(result, ensure_ascii=False, indent=2)[:2500]


def _mock_synthesize(messages: list[dict]) -> LLMResult:
    """工具执行完后，mock 生成人类可读的结果总结。"""
    tool_name, tool_result = "", {}
    for m in reversed(messages):
        if m.get("role") == "tool":
            tool_name = m.get("name", "")
            try:
                tool_result = json.loads(m.get("content", "{}"))
            except (json.JSONDecodeError, TypeError):
                tool_result = {"content": m.get("content", "")}
            break

    body = _fmt_tool_result(tool_name, tool_result)
    return LLMResult(
        content=(
            f"{body}\n\n"
            "———\n"
            "（本地演示模式：以上为工具真实执行结果，由规则引擎整理。"
            "接入真实 LLM 后，这里会是模型基于同一批结果生成的深度分析与建议。）"
        ),
        finish_reason="stop",
    )


class LLMProvider:
    """LLM 统一接口：mock / OpenAI 兼容（含 OmniRoute 网关）。

    一个实例绑定「一个模型档位（profile）」：
    - profile=None → 用全局默认档
    - profile={id,name,base_url,model,api_key,proxy,...} → 用该档位（场景分配的结果）
    """

    def __init__(
        self,
        profile: dict[str, Any] | None = None,
        provider: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
    ) -> None:
        if profile is not None:
            self.profile: dict[str, Any] = dict(profile)
            self.provider = "openai"
            self.api_key = str(profile.get("api_key") or settings.ai_api_key or "")
            self.base_url = str(profile.get("base_url") or settings.ai_base_url or "")
            self.model = str(profile.get("model") or settings.ai_model or "")
            self.proxy = str(profile.get("proxy") or "")
            self.user_agent = str(profile.get("user_agent") or "")
        else:
            self.profile = {}
            self.provider = provider or settings.llm_provider
            self.api_key = api_key if api_key is not None else settings.llm_api_key
            self.base_url = base_url or settings.llm_base_url
            self.model = model or settings.llm_model
            self.proxy = settings.ai_proxy
            self.user_agent = settings.ai_user_agent

        # 上一次调用的真实元信息（真实上游服务商 / 耗时 / token），供记账使用
        self.last_meta: dict[str, Any] = {}

    async def chat(
        self, messages: list[dict], tools: list[dict] | None = None, scenario: str = "chat"
    ) -> LLMResult:
        # mock 模式：完全本地，零依赖
        if self.provider == "mock":
            self.last_meta = {"provider": "", "model": "mock", "latency_ms": 0}
            if messages and messages[-1].get("role") == "tool":
                return _mock_synthesize(messages)
            last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
            return _detect_mock_plan(last_user)

        return await self._openai_chat(messages, tools)

    async def _openai_chat(self, messages: list[dict], tools: list[dict] | None) -> LLMResult:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": settings.ai_temperature,
        }
        if settings.ai_max_tokens:
            payload["max_tokens"] = settings.ai_max_tokens
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                    },
                }
                for t in tools
            ]
            payload["tool_choice"] = "auto"

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self.user_agent:
            headers["User-Agent"] = self.user_agent

        # 超时硬下限 120s：网关会为「排队中」的上游占住连接，
        # 调用方传的小值会把排队误判成故障（这是踩过的坑，必须在收口处兜住）。
        timeout = max(float(settings.ai_timeout or 120), 120.0)
        client_kwargs: dict[str, Any] = {"timeout": timeout}
        # 同机网关必须不配代理，配了会绕远甚至连不通
        if self.proxy:
            client_kwargs["proxy"] = self.proxy

        t0 = time.monotonic()
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(
                f"{self.base_url.rstrip('/')}/chat/completions", json=payload, headers=headers
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            if resp.status_code >= 400:
                # 把网关返回的错误体带出来，否则只看到 4xx 无从排查
                body = resp.text[:300]
                raise RuntimeError(f"HTTP {resp.status_code}: {body}")
            data = resp.json()

        # 网关会回填真实上游与决策，记下来才能证明「确实过了网关」
        self.last_meta = {
            "provider": resp.headers.get("x-omniroute-provider", ""),
            "decision": resp.headers.get("x-omniroute-decision", ""),
            "model": data.get("model") or self.model,
            "latency_ms": latency_ms,
            "prompt_tokens": int((data.get("usage") or {}).get("prompt_tokens") or 0),
            "completion_tokens": int((data.get("usage") or {}).get("completion_tokens") or 0),
            "profile_id": str(self.profile.get("id") or ""),
        }

        choice = data["choices"][0]
        msg = choice.get("message", {})
        content = msg.get("content", "") or ""
        tool_calls: list[ToolCall] = []
        for tc in msg.get("tool_calls", []) or []:
            fn = tc.get("function", {})
            try:
                args = json.loads(fn.get("arguments", "{}") or "{}")
            except json.JSONDecodeError:
                args = {}
            tool_calls.append(ToolCall(name=fn.get("name", ""), arguments=args))
        return LLMResult(
            content=content,
            tool_calls=tool_calls,
            finish_reason=choice.get("finish_reason", "stop"),
        )


class LLMManager:
    """按「功能（场景）」选择模型，并按回退链做故障转移。

    调用约定：`chat(messages, tools, scenario="intent")`
        - scenario 决定用哪一档模型（settings.scenario_chain 解析）
        - 链上全部失败 → 退回本地 mock，保证链路永不中断（且记账标记 fallback_used）
    """

    def __init__(self, scenario: str | None = None) -> None:
        self.scenario = scenario or "chat"
        self.fallback = LLMProvider(provider="mock")

    async def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        scenario: str | None = None,
    ) -> LLMResult:
        scen = scenario or self.scenario

        if not settings.llm_enabled:
            res = await self.fallback.chat(messages, tools, scenario=scen)
            usage.record(scenario=scen, model="mock", provider="", ok=True, fallback_used=True)
            return res

        chain = settings.scenario_chain(scen)
        last_err = ""
        for idx, prof in enumerate(chain):
            provider = LLMProvider(profile=prof)
            try:
                res = await provider.chat(messages, tools, scenario=scen)
                meta = provider.last_meta or {}
                usage.record(
                    scenario=scen,
                    model=str(meta.get("model") or prof.get("model") or ""),
                    provider=str(meta.get("provider") or ""),
                    profile_id=str(prof.get("id") or ""),
                    ok=True,
                    latency_ms=int(meta.get("latency_ms") or 0),
                    prompt_tokens=int(meta.get("prompt_tokens") or 0),
                    completion_tokens=int(meta.get("completion_tokens") or 0),
                    fallback_used=idx > 0,
                )
                return res
            except Exception as e:  # noqa: BLE001
                last_err = f"{type(e).__name__}: {e}"
                usage.record(
                    scenario=scen,
                    model=str(prof.get("model") or ""),
                    profile_id=str(prof.get("id") or ""),
                    ok=False,
                    error=last_err,
                    fallback_used=idx > 0,
                )

        # 全链失败 → 本地兜底，并在回复里显式说明，避免用户以为模型正常
        res = await self.fallback.chat(messages, tools, scenario=scen)
        usage.record(scenario=scen, model="mock", ok=True, fallback_used=True,
                     error=f"全部模型不可用，已降级：{last_err}")
        res.content = (
            res.content
            + "\n\n———\n⚠️ 本次未走通模型网关，已降级为本地规则引擎。"
              f"最近一次错误：{last_err[:200]}"
        )
        return res


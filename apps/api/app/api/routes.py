"""REST 路由：chat / vidu session / memory / tools / health / 语音。"""

from __future__ import annotations

import json
import logging
import time

import httpx
from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session as DBSession

from app.config import SCENARIOS, _MASK, settings
from app.db import get_db
from app.models import ViduSession as ViduSessionModel
from app.schemas import (
    ChatRequest,
    ChatResponse,
    HealthResponse,
    MemoryItem,
    ViduSessionRequest,
    ViduSessionResponse,
)
from app.services import settings_store, usage
from app.services.agent import AgentOrchestrator
from app.services.asr import asr_service
from app.services.llm import LLMProvider
from app.services.mcp.router import router as mcp_router, tool_catalog
from app.services.mcp.tools import fs_tools
from app.services.memory import MemoryService
from app.services.tts import tts_service
from app.services.vidu import ViduService

logger = logging.getLogger("junzhi.routes")

api = APIRouter(prefix="/api")
_vidu = ViduService()


@api.get("/usage/summary")
def usage_summary(limit: int = 200):
    """按场景聚合的调用记账：用来验证「场景-模型分配」是否真的生效。"""
    return usage.summary(limit=limit)


# ---------------------------- 配置中心（设置入口） ----------------------------


@api.get("/scenarios")
def list_scenarios():
    """功能场景清单 + 当前分配到的模型（含是否专属配置）。"""
    return {
        "scenarios": settings.scenario_overview(),
        "presets": {sid: meta["default"] for sid, meta in SCENARIOS.items()},
    }


@api.post("/settings/unlock")
def settings_unlock(payload: dict | None = None):
    """设置中心二级密码校验。未设密码时 gate=false 直通。"""
    pw = settings.ui_settings_password or ""
    if not pw:
        return {"ok": True, "gate": False}
    return {"ok": (payload or {}).get("password", "") == pw, "gate": True}


@api.post("/settings/ai-probe")
async def settings_ai_probe(payload: dict | None = None):
    """真实探测模型网关：发一次最小请求，返回真实上游与耗时。

    为什么不做「只测连通性」？因为 /v1/models 返回 200 不代表能推理
    （档位可能被上游 503）。必须真调一次才知道这一档能不能用。
    """
    body = payload or {}
    prof = {
        "id": "__probe__",
        "base_url": body.get("base_url") or settings.ai_base_url,
        "api_key": body.get("api_key") or settings.ai_api_key,
        "model": body.get("model") or settings.ai_model,
        "proxy": body.get("proxy") or settings.ai_proxy,
    }
    if isinstance(prof["api_key"], str) and prof["api_key"].startswith(_MASK):
        prof["api_key"] = settings.ai_api_key  # 前端回传脱敏值 → 用库里真值

    provider = LLMProvider(profile=prof)
    t0 = time.monotonic()
    try:
        res = await provider.chat(
            [{"role": "user", "content": body.get("prompt") or "只回复两个字：可用"}],
            scenario="chat",
        )
        meta = provider.last_meta or {}
        return {
            "ok": True,
            "model": meta.get("model") or prof["model"],
            "provider": meta.get("provider", ""),
            "decision": meta.get("decision", ""),
            "latency_ms": int(meta.get("latency_ms") or (time.monotonic() - t0) * 1000),
            "sample": (res.content or "")[:200],
        }
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "model": prof["model"],
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "error": f"{type(e).__name__}: {str(e)[:400]}",
        }


@api.get("/ai/models/fetch")
async def ai_models_fetch(base_url: str | None = None, api_key: str | None = None):
    """从网关拉取可用模型清单（含 auto/* 虚拟档位）。"""
    url = (base_url or settings.ai_base_url).rstrip("/")
    key = api_key or settings.ai_api_key
    if isinstance(key, str) and key.startswith(_MASK):
        key = settings.ai_api_key
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(f"{url}/models", headers={"Authorization": f"Bearer {key}"})
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}", "models": [], "auto": []}

    ids = sorted(str(m.get("id", "")) for m in (data.get("data") or []) if m.get("id"))
    return {
        "ok": True,
        "count": len(ids),
        "auto": [i for i in ids if i.startswith("auto/")],
        "models": ids[:2000],
    }


@api.get("/settings")
def get_settings():
    """当前生效的运行时设置（密钥脱敏）。"""
    return settings_store.current()


@api.put("/settings")
async def put_settings(payload: dict):
    """保存运行时设置：落库 + 免重启热更新。

    密钥类字段若收到脱敏占位符（****开头）视为「未修改」，保留原值不覆盖。
    """
    return settings_store.save(payload or {})


@api.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        # demo_mode 表示「当前是否在跑本地兜底」，而非单个开关：
        # 显式开了演示模式，或网关不可用时，都算演示模式。
        demo_mode=settings.enable_demo_mode or not settings.llm_enabled,
        vidu_enabled=settings.vidu_enabled,
        llm_provider=settings.llm_provider,
        vision_enabled=settings.vision_runtime_enabled,
        speech_provider=tts_service.provider,
        asr_provider=asr_service.provider,
        realtime_enabled=settings.realtime_enabled,
        tts_voice=settings.tts_voice,
    )


@api.get("/tools")
def list_tools():
    return {"tools": mcp_router.tools_spec, "catalog": tool_catalog()}


# ============================================================================
# 实时数字人 · 语音链路
#
# 分工：
#   /tts/voices   音色清单（设置中心下拉 + 试听）
#   /tts          文本 → 分段语音（含逐字口型时间轴），给「点一下念一遍」用
#   /tts/audio    音频文件（浏览器 <audio> 直接播，走 HTTP 而不是 WS base64）
#   /tts/probe    真合成一次并回报真实耗时，用来验证「这条链路到底通不通」
#   /asr          录音上传 → 文本（网关/本地模型；浏览器识别则不走这里）
#   /speech/status 当前语音链路解析结果（谁在干活、为什么降级）
# ============================================================================


@api.get("/tts/voices")
async def tts_voices(refresh: bool = False):
    """可用音色清单。edge 分支会联网取全量中文音色，失败回退内置表。"""
    data = await tts_service.list_voices(refresh=refresh)
    data["current"] = settings.tts_voice
    data["active_provider"] = tts_service.provider
    return data


@api.post("/tts")
async def tts_speak(payload: dict | None = None):
    """把一段文本合成为可播放的分段语音。

    返回里带 `marks`（逐词时间轴 + 逐字口型帧），前端据此做真口型同步与卡拉OK字幕。
    """
    body = payload or {}
    text = (body.get("text") or "").strip()
    if not text:
        return JSONResponse({"ok": False, "reason": "text 不能为空"}, status_code=400)
    return await tts_service.speak(
        text,
        voice=body.get("voice") or None,
        rate=body.get("rate") or None,
        pitch=body.get("pitch") or None,
        volume=body.get("volume") or None,
    )


@api.post("/tts/probe")
async def tts_probe(payload: dict | None = None):
    """真实合成一次，回报耗时 / 字节数 / 口型帧数 —— 这是「通了」的唯一硬证据。"""
    body = payload or {}
    return await tts_service.probe(
        text=(body.get("text") or "").strip() or "你好，我是君芷。语音链路自检通过。",
        **({} if not body.get("voice") else {"voice": body["voice"]}),
    )


@api.get("/tts/audio/{key}")
def tts_audio(key: str):
    """按缓存键取音频。key 只允许十六进制，天然免疫路径穿越。"""
    path = tts_service.path_for(key)
    if not path:
        return JSONResponse({"ok": False, "error": "音频不存在或已过期"}, status_code=404)
    return FileResponse(path, media_type="audio/mpeg", filename=f"{key}.mp3")


@api.get("/tts/cache")
def tts_cache_stats():
    return tts_service.cache_stats()


@api.post("/tts/cache/clear")
def tts_cache_clear():
    return {"removed": tts_service.clear_cache()}


@api.post("/asr")
async def asr_transcribe(file: UploadFile = File(...), language: str = Form(default="")):
    """录音 → 文本。provider=browser 时后端不参与，会明确返回原因而非静默失败。"""
    audio = await file.read()
    result = await asr_service.transcribe(
        audio, filename=file.filename or "speech.webm", language=language or None
    )
    return result.to_dict()


@api.get("/speech/status")
def speech_status():
    """语音链路自检信息：谁在干活、为什么降级、能力边界在哪。"""
    provider = tts_service.provider
    return {
        "tts": {
            "configured": settings.tts_provider,
            "active": provider,
            "voice": settings.tts_voice,
            "rate": settings.tts_rate,
            "pitch": settings.tts_pitch,
            "volume": settings.tts_volume,
            "concurrency": settings.tts_concurrency,
            "cache": settings.tts_cache,
            "degraded": provider != settings.tts_provider,
            "note": {
                "edge": "本地调用 Edge 神经语音：零成本、中文自然、带逐词时间轴（真口型的来源）",
                "gateway": "走统一网关 /v1/audio/speech，需网关侧已配置语音模型凭证",
                "browser": "浏览器 SpeechSynthesis：无网络也能出声，但音质机械且无逐词时间轴",
                "mock": "已关闭语音合成",
            }.get(provider, ""),
        },
        "asr": asr_service.status(),
        "realtime": {
            "enabled": settings.realtime_enabled,
            "autospeak": settings.realtime_autospeak,
            "lipsync": settings.realtime_lipsync,
            "lipsync_gain": settings.realtime_lipsync_gain,
            "bargein": settings.realtime_bargein,
            "vad_threshold": settings.realtime_vad_threshold,
            "vad_silence_ms": settings.realtime_vad_silence_ms,
            "max_record_ms": settings.realtime_max_record_ms,
            "speak_rewrite": settings.realtime_speak_rewrite,
        },
        "cache": tts_service.cache_stats(),
    }


# ---------------------------- 文件浏览器（只读） ----------------------------


@api.get("/fs/roots")
def fs_roots():
    """返回当前可访问的目录白名单与安全开关，供前端文件面板展示。"""
    return {
        "roots": settings.fs_roots,
        "allow_write": settings.fs_allow_write,
        "trash_only": settings.fs_trash_only,
        "max_entries": settings.fs_max_entries,
    }


@api.get("/fs/list")
async def fs_list(path: str | None = None, recursive: bool = False, depth: int = 2, limit: int = 300):
    """浏览电脑目录（只读，与 file_list 工具同源，受同一套白名单约束）。"""
    result = await fs_tools.run_file_list(
        {"path": path or "", "recursive": recursive, "depth": depth, "limit": limit}, None
    )
    return result


@api.get("/fs/read")
async def fs_read(path: str, max_bytes: int | None = None):
    """读取文件内容（只读）。"""
    return await fs_tools.run_file_read({"path": path, "max_bytes": max_bytes}, None)


@api.get("/fs/search")
async def fs_search(keyword: str = "", path: str | None = None, content: bool = False, limit: int = 50):
    """按文件名/内容搜索（只读）。"""
    return await fs_tools.run_file_search(
        {"keyword": keyword, "path": path or "", "content": content, "limit": limit}, None
    )


@api.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, db: DBSession = Depends(get_db)):
    agent = AgentOrchestrator()
    result = await agent.run(
        user_message=req.message,
        session_id=req.session_id,
        mode=req.mode,
        confirmed=req.confirm_tools,
    )
    return ChatResponse(
        session_id=result.session_id,
        reply=result.reply,
        tools_used=result.tools_used,
        state=result.state,
    )


@api.post("/vidu/session", response_model=ViduSessionResponse)
async def create_vidu_session(req: ViduSessionRequest, db: DBSession = Depends(get_db)):
    # 创建一个业务会话（关联 Vidu）
    mem = MemoryService(db)
    biz = mem.create_session(user_id=req.user_id)

    vs = await _vidu.create_session(character=req.character, voice=req.voice, background=req.background)
    rec = ViduSessionModel(
        session_id=biz.id,
        vidu_session_id=vs.session_id,
        rtc_info=json.dumps(vs.rtc) if vs.rtc else None,
        ws_url=vs.ws_url,
        status="created" if not vs.demo else "demo",
    )
    db.add(rec)
    db.commit()
    return ViduSessionResponse(
        session_id=biz.id,
        vidu_session_id=vs.session_id,
        demo=vs.demo,
        rtc=vs.rtc,
        ws_url=vs.ws_url,
        message=vs.message,
    )


@api.post("/vidu/end")
async def end_vidu_session(vidu_session_id: str | None = None):
    await _vidu.end_session(vidu_session_id or "")
    return {"status": "ok"}


@api.get("/memory")
def get_memory(user_id: int = 1, category: str | None = None):
    mem = MemoryService()
    rows = mem.get_memories(user_id, category)
    mem.close()
    return {"memories": [{"category": m.category, "key": m.key, "value": m.value} for m in rows]}


@api.post("/memory")
def save_memory(item: MemoryItem, user_id: int = 1):
    mem = MemoryService()
    mem.ensure_user(user_id)
    mem.save_memory(user_id, item.category, item.key, item.value)
    mem.close()
    return {"status": "ok"}


@api.get("/history/{session_id}")
def get_history(session_id: int, limit: int = 50):
    mem = MemoryService()
    rows = mem.get_history(session_id, limit)
    mem.close()
    return {"session_id": session_id, "messages": [{"role": m.role, "content": m.content} for m in rows]}

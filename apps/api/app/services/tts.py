"""
实时语音合成（TTS）Provider 层 —— 让数字人「有真声音，且嘴跟着声动」。

设计要点：
1. **可插拔**：edge / gateway / browser / mock 四种 Provider，缺 Key、缺依赖、缺网络时逐级降级，
   任何一环失败都不会让功能变成「点了没反应」——而是明确告诉用户降级到了哪一层。
2. **带时间轴**：合成时一并取回逐词时间轴（edge-tts 的 WordBoundary），
   配合 viseme.py 产出「哪一刻该张多大嘴」的口型帧，这是数字人真口型的唯一可靠来源。
3. **带缓存**：磁盘缓存按 (provider|voice|rate|pitch|volume|text) 取 SHA1。
   同一句话第二次说是瞬间出音（0ms 合成），这在反复演示时体验差别巨大。
4. **分段**：长回复按标点切成短句，逐句并发合成、先完成先播，
   这样首句出声时间 ≈ 单句合成耗时，而不是整段回复的合成耗时。

⚠️ 关于网关 TTS：OmniRoute 暴露了 OpenAI 兼容的 /v1/audio/speech，
   但本机实例的 speech 注册表没有配置任何 provider 凭证（实测返回
   `No credentials for provider: openai`）。因此 gateway 分支保留但不作默认，
   等用户在网关上配好语音模型后可直接切换，无需改代码。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field, asdict
from typing import Any

import httpx

from app.config import settings
from app.services import viseme as viseme_mod

logger = logging.getLogger("junzhi.tts")

# ---------------------------------------------------------------------------
# 音色清单（edge-tts 的中文音色；id 直接就是 edge 的 ShortName）
# 说明：港/台音色按中国香港、中国台湾地区表述标注，不做国别化处理。
# ---------------------------------------------------------------------------
EDGE_VOICES: list[dict] = [
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓 · 温婉女声", "locale": "zh-CN", "gender": "female", "tags": ["温婉", "通用"]},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊 · 活泼女声", "locale": "zh-CN", "gender": "female", "tags": ["活泼", "年轻"]},
    {"id": "zh-CN-YunxiNeural", "name": "云希 · 阳光男声", "locale": "zh-CN", "gender": "male", "tags": ["阳光"]},
    {"id": "zh-CN-YunyangNeural", "name": "云扬 · 专业男声", "locale": "zh-CN", "gender": "male", "tags": ["专业", "播报"]},
    {"id": "zh-CN-YunjianNeural", "name": "云健 · 沉稳男声", "locale": "zh-CN", "gender": "male", "tags": ["沉稳"]},
    {"id": "zh-CN-YunxiaNeural", "name": "云夏 · 少年音", "locale": "zh-CN", "gender": "male", "tags": ["少年"]},
    {"id": "zh-CN-liaoning-XiaobeiNeural", "name": "晓北 · 东北女声", "locale": "zh-CN", "gender": "female", "tags": ["方言"]},
    {"id": "zh-CN-shaanxi-XiaoniNeural", "name": "晓妮 · 陕西女声", "locale": "zh-CN", "gender": "female", "tags": ["方言"]},
    {"id": "zh-HK-HiuMaanNeural", "name": "曉曼 · 粤语女声", "locale": "zh-HK", "gender": "female", "tags": ["粤语", "中国香港"]},
    {"id": "zh-HK-WanLungNeural", "name": "雲龍 · 粤语男声", "locale": "zh-HK", "gender": "male", "tags": ["粤语", "中国香港"]},
    {"id": "zh-TW-HsiaoChenNeural", "name": "曉臻 · 国语女声", "locale": "zh-TW", "gender": "female", "tags": ["中国台湾"]},
    {"id": "zh-TW-YunJheNeural", "name": "雲哲 · 国语男声", "locale": "zh-TW", "gender": "male", "tags": ["中国台湾"]},
]

DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"

# 切句：先按强标点断，过长再按弱标点断
_STRONG = "。！？!?；;…\n"
_WEAK = "，,、：:"


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------
@dataclass
class SpeechSegment:
    index: int
    text: str
    key: str                      # 缓存键，也是 /api/tts/audio/{key} 的路径参数
    provider: str
    voice: str
    mime: str = "audio/mpeg"
    duration_ms: int = 0
    marks: list[dict] = field(default_factory=list)   # 逐词时间轴 + 口型帧
    cached: bool = False
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# 切句
# ---------------------------------------------------------------------------
def split_sentences(text: str, max_len: int = 48, min_len: int = 6) -> list[str]:
    """把回复切成适合「逐句出声」的短句。

    两个约束的取舍：
    - 太长 → 首句出声慢（要等整句合成完），失去实时感
    - 太短 → 句间停顿多，听起来一顿一顿
    48 字是中文里大约 8~10 秒语音，实测是实时感与连贯性的平衡点。
    """
    text = (text or "").strip()
    if not text:
        return []

    # 去掉 markdown 装饰（数字人念不出来这些东西）
    text = re.sub(r"```[\s\S]*?```", "，代码块略，", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)   # 链接保留文字
    text = re.sub(r"^[#>\-\*\s]+", "", text, flags=re.M)
    text = re.sub(r"\*\*([^*]*)\*\*", r"\1", text)
    text = re.sub(r"[ \t]+", " ", text)

    # 一级：按强标点断句（标点跟随前句）
    rough: list[str] = []
    buf = ""
    for ch in text:
        buf += ch
        if ch in _STRONG:
            if buf.strip():
                rough.append(buf.strip())
            buf = ""
    if buf.strip():
        rough.append(buf.strip())

    # 二级：过长的句子再按弱标点切
    out: list[str] = []
    for s in rough:
        while len(s) > max_len:
            cut = -1
            for i in range(min(len(s) - 1, max_len), 0, -1):
                if s[i] in _WEAK:
                    cut = i + 1
                    break
            if cut <= 0:
                cut = max_len
            out.append(s[:cut].strip())
            s = s[cut:].strip()
        if s:
            out.append(s)

    # 三级：把过短的碎片并回上一句，避免「嗯。」这种独立成句造成停顿密集
    merged: list[str] = []
    for s in out:
        if merged and len(s) < min_len:
            merged[-1] = merged[-1] + s
        else:
            merged.append(s)
    return [s for s in merged if s.strip()]


# ---------------------------------------------------------------------------
# TTS 服务
# ---------------------------------------------------------------------------
class TTSService:
    """统一 TTS 出口。所有分支都保证返回可播放的音频，或明确说明为什么没有。"""

    def __init__(self) -> None:
        self._cache_mem: dict[str, SpeechSegment] = {}

    # ---------------- 基础路径 ----------------
    @property
    def cache_dir(self) -> str:
        d = os.path.join(settings.file_root, "tts_cache")
        os.makedirs(d, exist_ok=True)
        return d

    def path_for(self, key: str) -> str | None:
        """key 只允许十六进制，避免路径穿越。"""
        if not re.fullmatch(r"[0-9a-f]{8,64}", key or ""):
            return None
        p = os.path.join(self.cache_dir, f"{key}.mp3")
        return p if os.path.isfile(p) else None

    def meta_for(self, key: str) -> dict | None:
        p = self.path_for(key)
        if not p:
            return None
        mp = os.path.join(self.cache_dir, f"{key}.json")
        if os.path.isfile(mp):
            try:
                with open(mp, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, json.JSONDecodeError):
                return None
        return None

    @staticmethod
    def _cache_key(text: str, voice: str, rate: str, pitch: str, volume: str, provider: str) -> str:
        raw = f"{provider}|{voice}|{rate}|{pitch}|{volume}|{text}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]

    # ---------------- 音色 ----------------
    async def list_voices(self, refresh: bool = False) -> dict:
        """返回可用音色。edge 分支会尝试联网取全量清单，失败则用内置表。"""
        provider = self.provider
        if provider != "edge":
            return {
                "provider": provider,
                "voices": [{"id": "default", "name": "默认音色", "locale": "zh-CN",
                            "gender": "female", "tags": []}],
                "source": "static",
            }
        try:
            import edge_tts

            raw = await asyncio.wait_for(edge_tts.list_voices(), timeout=12)
            voices = []
            for v in raw:
                short = v.get("ShortName", "")
                if not short.startswith("zh-"):
                    continue
                voices.append({
                    "id": short,
                    "name": f"{short.split('-')[-1].replace('Neural', '')} · {v.get('Locale', '')}",
                    "locale": v.get("Locale", ""),
                    "gender": (v.get("Gender", "") or "").lower(),
                    "tags": (v.get("VoiceTag") or {}).get("VoicePersonalities", []) or [],
                })
            if voices:
                # 用内置中文名覆盖同名项，界面更可读
                by_id = {x["id"]: x for x in voices}
                for preset in EDGE_VOICES:
                    by_id[preset["id"]] = preset
                ordered = [by_id[k] for k in
                           [p["id"] for p in EDGE_VOICES if p["id"] in by_id] +
                           [k for k in by_id if k not in {p["id"] for p in EDGE_VOICES}]]
                return {"provider": "edge", "voices": ordered, "source": "live",
                        "count": len(ordered)}
        except Exception as e:  # noqa: BLE001
            logger.warning("拉取 edge 音色失败，使用内置清单：%s", e)
        return {"provider": "edge", "voices": EDGE_VOICES, "source": "builtin"}

    # ---------------- Provider 判定 ----------------
    @property
    def provider(self) -> str:
        p = (settings.tts_provider or "edge").strip().lower()
        if p == "edge":
            try:
                import edge_tts  # noqa: F401

                return "edge"
            except ImportError:
                logger.warning("未安装 edge-tts，TTS 降级为 browser")
                return "browser"
        if p == "gateway":
            if settings.llm_enabled and settings.tts_api_key:
                return "gateway"
            logger.warning("gateway TTS 未配置密钥，降级为 edge")
            try:
                import edge_tts  # noqa: F401

                return "edge"
            except ImportError:
                return "browser"
        if p in ("browser", "mock"):
            return p
        return "edge"

    # ---------------- 合成 ----------------
    async def synthesize(
        self,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
        volume: str | None = None,
        index: int = 0,
        with_viseme: bool = True,
    ) -> SpeechSegment:
        text = (text or "").strip()
        voice = voice or settings.tts_voice or DEFAULT_VOICE
        rate = rate or settings.tts_rate or "+0%"
        pitch = pitch or settings.tts_pitch or "+0Hz"
        volume = volume or settings.tts_volume or "+0%"
        provider = self.provider
        key = self._cache_key(text, voice, rate, pitch, volume, provider)

        if not text:
            return SpeechSegment(index=index, text="", key=key, provider=provider,
                                 voice=voice, duration_ms=0, marks=[], error="空文本")

        # browser 分支不产生音频，交给前端用 SpeechSynthesis 朗读
        if provider == "browser":
            marks = self._build_marks_estimate(text, with_viseme) if with_viseme else []
            return SpeechSegment(index=index, text=text, key=key, provider="browser",
                                 voice=voice, mime="text/plain",
                                 duration_ms=marks[-1]["offset_ms"] + marks[-1]["duration_ms"] if marks else 0,
                                 marks=marks)
        if provider == "mock":
            return SpeechSegment(index=index, text=text, key=key, provider="mock",
                                 voice=voice, mime="text/plain", duration_ms=0, marks=[],
                                 error="mock provider")

        # 缓存命中
        cached_path = self.path_for(key)
        if cached_path and settings.tts_cache:
            meta = self.meta_for(key) or {}
            seg = SpeechSegment(
                index=index, text=text, key=key, provider=provider, voice=voice,
                mime="audio/mpeg",
                duration_ms=int(meta.get("duration_ms") or 0),
                marks=meta.get("marks") or (self._build_marks_estimate(text, with_viseme) if with_viseme else []),
                cached=True,
            )
            self._cache_mem[key] = seg
            return seg

        try:
            if provider == "edge":
                return await self._edge_with_retry(index, text, key, voice, rate, pitch, volume, with_viseme)
            return await self._gateway_synthesize(index, text, key, voice, rate, volume, with_viseme)
        except Exception as e:  # noqa: BLE001
            logger.warning("TTS 合成失败（provider=%s）：%s", provider, e)
            # 合成失败 → 退化为前端本地朗读，功能不断
            marks = self._build_marks_estimate(text, with_viseme) if with_viseme else []
            return SpeechSegment(index=index, text=text, key=key, provider="browser",
                                 voice=voice, mime="text/plain",
                                 duration_ms=marks[-1]["offset_ms"] + marks[-1]["duration_ms"] if marks else 0,
                                 marks=marks, error=f"{type(e).__name__}: {e}")

    async def _edge_with_retry(self, index, text, key, voice, rate, pitch, volume, with_viseme) -> SpeechSegment:
        """edge 走的是 wss://speech.platform.bing.com，连接超时是**常态而非异常**。

        实测同一台机器同一账号，首块延迟在 1.6s ~ 15s 之间抖动，偶发直接连接超时。
        所以这里必须重试，而不是把一次抖动当成「语音服务坏了」直接降级到机械音。
        每次重试都会换一个新连接（edge-tts 内部按 ConnectionId 建链），成功率显著提升。
        """
        attempts = max(1, settings.tts_retry + 1)
        last: Exception | None = None
        for i in range(attempts):
            try:
                return await self._edge_synthesize(index, text, key, voice, rate, pitch,
                                                   volume, with_viseme)
            except Exception as e:  # noqa: BLE001
                last = e
                logger.warning("edge TTS 第 %d/%d 次失败：%s: %s", i + 1, attempts,
                               type(e).__name__, str(e)[:120])
                if i + 1 < attempts:
                    await asyncio.sleep(0.4 * (i + 1))
        raise RuntimeError(f"edge TTS 重试 {attempts} 次仍失败：{last}")

    async def _edge_synthesize(self, index, text, key, voice, rate, pitch, volume, with_viseme) -> SpeechSegment:
        import edge_tts

        proxy = settings.tts_proxy or None
        # boundary=WordBoundary：这是拿到「真口型时间轴」的关键参数，
        # 默认值是 SentenceBoundary，只能给到句级时间，做不出逐字口型。
        comm = edge_tts.Communicate(
            text, voice, rate=rate, pitch=pitch, volume=volume,
            boundary="WordBoundary",
            proxy=proxy,
            connect_timeout=settings.tts_connect_timeout,
            receive_timeout=settings.tts_receive_timeout,
        )
        audio = bytearray()
        marks: list[dict] = []
        async for chunk in comm.stream():
            t = chunk.get("type")
            if t == "audio":
                audio.extend(chunk["data"])
            elif t in ("WordBoundary", "SentenceBoundary"):
                word = chunk.get("text") or ""
                off_ms = int(chunk.get("offset", 0) / 10000)      # 100ns → ms
                dur_ms = int(chunk.get("duration", 0) / 10000)
                item: dict[str, Any] = {"text": word, "offset_ms": off_ms, "duration_ms": dur_ms}
                if with_viseme:
                    item["frames"] = viseme_mod.assign_timeline(word, off_ms, dur_ms)
                marks.append(item)

        if not audio:
            raise RuntimeError("edge-tts 未返回音频")

        if not marks and with_viseme:
            marks = self._build_marks_estimate(text, True)

        # 总时长：以最后一个时间轴的终点为准（比解析 MP3 帧更省事且足够用）
        duration = (marks[-1]["offset_ms"] + marks[-1]["duration_ms"]) if marks else 0
        if duration <= 0:
            duration = int(len(audio) / 24)      # 24kbps 经验回退

        path = os.path.join(self.cache_dir, f"{key}.mp3")
        with open(path, "wb") as f:
            f.write(bytes(audio))
        meta = {"text": text, "voice": voice, "rate": rate, "pitch": pitch,
                "volume": volume, "provider": "edge", "duration_ms": duration, "marks": marks}
        with open(os.path.join(self.cache_dir, f"{key}.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
        if not settings.tts_cache:
            try:
                os.remove(path)
                os.remove(os.path.join(self.cache_dir, f"{key}.json"))
            except OSError:
                pass

        logger.info("TTS 合成完成：%d 字 / %d 字节 / %dms / %d 个口型词",
                    len(text), len(audio), duration, len(marks))
        seg = SpeechSegment(index=index, text=text, key=key, provider="edge", voice=voice,
                            mime="audio/mpeg", duration_ms=duration, marks=marks)
        self._cache_mem[key] = seg
        return seg

    async def _gateway_synthesize(self, index, text, key, voice, rate, volume, with_viseme) -> SpeechSegment:
        payload = {"model": settings.tts_model_gateway, "input": text, "voice": voice,
                   "response_format": "mp3", "speed": 1.0}
        headers = {"Authorization": f"Bearer {settings.tts_api_key}",
                   "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=settings.ai_timeout) as client:
            r = await client.post(f"{settings.ai_base_url}/audio/speech", json=payload, headers=headers)
            if r.status_code >= 400:
                raise RuntimeError(f"网关 TTS 返回 {r.status_code}: {r.text[:160]}")
            audio = r.content
        if not audio:
            raise RuntimeError("网关 TTS 返回空音频")
        marks = self._build_marks_estimate(text, with_viseme) if with_viseme else []
        duration = marks[-1]["offset_ms"] + marks[-1]["duration_ms"] if marks else int(len(audio) / 24)
        with open(os.path.join(self.cache_dir, f"{key}.mp3"), "wb") as f:
            f.write(audio)
        with open(os.path.join(self.cache_dir, f"{key}.json"), "w", encoding="utf-8") as f:
            json.dump({"text": text, "voice": voice, "provider": "gateway",
                       "duration_ms": duration, "marks": marks}, f, ensure_ascii=False)
        return SpeechSegment(index=index, text=text, key=key, provider="gateway", voice=voice,
                             mime="audio/mpeg", duration_ms=duration, marks=marks)

    # ---------------- 无时间轴时的估算（网关/浏览器分支用） ----------------
    @staticmethod
    def _build_marks_estimate(text: str, with_viseme: bool) -> list[dict]:
        """没有真实时间轴时按「中文 5.5 字/秒」估算，保证口型仍能动，但精度较低。

        这类标记的 frame 会被打上 estimated=True，前端可据此降低口型幅度，
        避免"看起来在瞎动"。
        """
        chars_per_sec = 5.5
        words = [w for w in re.split(r"(\s+)", text) if w]
        if not words:
            return []
        total = max(len(re.sub(r"\s", "", text)), 1)
        # 以 4 字为一段做伪词，粒度接近中文词长
        chunks: list[str] = []
        buf = ""
        for ch in text:
            buf += ch
            if len(buf) >= 4 or ch in "，。！？；：、,.!?;:":
                chunks.append(buf)
                buf = ""
        if buf:
            chunks.append(buf)

        marks: list[dict] = []
        t = 0.0
        for c in chunks:
            n = max(len(re.sub(r"\s", "", c)), 1)
            dur = int(n / chars_per_sec * 1000)
            item: dict[str, Any] = {"text": c, "offset_ms": int(t), "duration_ms": dur,
                                    "estimated": True}
            if with_viseme:
                item["frames"] = viseme_mod.assign_timeline(c, int(t), dur)
            marks.append(item)
            t += dur
        logger.debug("使用估算时间轴：%d 字 → %d 段 / %dms", total, len(marks), int(t))
        return marks

    # ---------------- 并发流水线 ----------------
    async def synthesize_many(
        self,
        segments: list[str],
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
        volume: str | None = None,
        on_ready=None,
    ) -> list[SpeechSegment]:
        """并发合成多段，**谁先完成谁先回调**（这是首句快速出声的关键）。

        on_ready: async (segment) -> None，用于「合成好一句就立刻推给前端播」。
        """
        sem = asyncio.Semaphore(max(1, settings.tts_concurrency))
        results: dict[int, SpeechSegment] = {}

        async def one(i: int, txt: str):
            async with sem:
                seg = await self.synthesize(txt, voice=voice, rate=rate, pitch=pitch,
                                            volume=volume, index=i)
            results[i] = seg
            if on_ready:
                try:
                    await on_ready(seg)
                except Exception as e:  # noqa: BLE001
                    logger.warning("语音推送回调失败：%s", e)
            return seg

        await asyncio.gather(*(one(i, t) for i, t in enumerate(segments)))
        return [results[i] for i in sorted(results)]

    async def speak(self, text: str, **kw) -> dict:
        """一次性把整段话合成好（给 REST 接口 / 自检用）。"""
        segs = split_sentences(text)
        if not segs:
            return {"ok": False, "reason": "空文本", "segments": []}
        out = await self.synthesize_many(segs, **kw)
        total = sum(s.duration_ms for s in out)
        return {
            "ok": all(not s.error for s in out),
            "provider": self.provider,
            "voice": out[0].voice if out else "",
            "segments": [s.to_dict() for s in out],
            "total_duration_ms": total,
            "audio_url": f"/api/tts/audio/{out[0].key}" if out and out[0].mime == "audio/mpeg" else None,
        }

    # ---------------- 自检（设置中心「测试语音」按钮用） ----------------
    async def probe(self, text: str = "你好，我是君芷。语音链路自检通过。") -> dict:
        t0 = time.time()
        try:
            seg = await self.synthesize(text, index=0)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "provider": self.provider,
                    "error": f"{type(e).__name__}: {e}", "latency_ms": int((time.time() - t0) * 1000)}
        size = 0
        p = self.path_for(seg.key)
        if p:
            try:
                size = os.path.getsize(p)
            except OSError:
                size = 0
        return {
            "ok": bool(seg.mime == "audio/mpeg" and not seg.error),
            "provider": seg.provider,
            "voice": seg.voice,
            "text": seg.text,
            "duration_ms": seg.duration_ms,
            "bytes": size,
            "marks": len(seg.marks),
            "viseme_frames": sum(len(m.get("frames") or []) for m in seg.marks),
            "cached": seg.cached,
            "audio_url": f"/api/tts/audio/{seg.key}" if seg.mime == "audio/mpeg" else None,
            "latency_ms": int((time.time() - t0) * 1000),
            "error": seg.error,
        }

    # ---------------- 缓存维护 ----------------
    def cache_stats(self) -> dict:
        d = self.cache_dir
        files = [f for f in os.listdir(d) if f.endswith(".mp3")]
        size = 0
        for f in files:
            try:
                size += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
        return {"files": len(files), "bytes": size, "dir": d}

    def clear_cache(self) -> int:
        d = self.cache_dir
        n = 0
        for f in os.listdir(d):
            if f.endswith((".mp3", ".json")):
                try:
                    os.remove(os.path.join(d, f))
                    n += 1
                except OSError:
                    pass
        self._cache_mem.clear()
        return n


tts_service = TTSService()

"""
语音识别（ASR）Provider 层 —— 数字人「听得见」的那一半。

四种 Provider，按「离麦克风远近」排：
  local   本地模型（faster-whisper），离线、无网也能用，需 pip install faster-whisper
  gateway 统一网关的 OpenAI 兼容 /v1/audio/transcriptions（本机 OmniRoute 实测
          注册表里没有可用的 provider 凭证，故非默认）
  browser 浏览器内置 Web Speech API，零依赖，但依赖 Chrome 能连上识别服务
  mock    永远失败，用于明确关闭该能力

⚠️ 设计取舍：**不猜**。任一 Provider 不可用时返回 ok=False + 原因，
   前端据此提示「语音识别不可用，请改用文字输入」，而不是静默无响应。
"""

from __future__ import annotations

import io
import logging
import time
from dataclasses import dataclass

import httpx

from app.config import settings

logger = logging.getLogger("junzhi.asr")


@dataclass
class ASRResult:
    ok: bool
    text: str = ""
    provider: str = ""
    language: str = "zh"
    duration_ms: int = 0
    latency_ms: int = 0
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok, "text": self.text, "provider": self.provider,
            "language": self.language, "duration_ms": self.duration_ms,
            "latency_ms": self.latency_ms, "error": self.error,
        }


class ASRService:
    def __init__(self) -> None:
        self._local_model = None
        self._local_failed = False

    # ------------------------------------------------------------------
    @property
    def provider(self) -> str:
        p = (settings.asr_provider or "browser").strip().lower()
        if p == "local":
            try:
                import faster_whisper  # noqa: F401

                return "local"
            except ImportError:
                logger.warning("未安装 faster-whisper，ASR 降级为 browser")
                return "browser"
        if p == "gateway":
            return "gateway" if settings.llm_enabled else "browser"
        return p if p in ("browser", "mock") else "browser"

    # ------------------------------------------------------------------
    def status(self) -> dict:
        """给设置中心显示「这条链路到底能不能用」。"""
        p = self.provider
        info: dict = {"provider": p, "endpoint": None, "model": None, "note": ""}
        if p == "gateway":
            info["endpoint"] = f"{settings.ai_base_url}/audio/transcriptions"
            info["model"] = settings.asr_model
            info["note"] = "依赖网关侧已配置语音识别模型凭证"
        elif p == "local":
            info["model"] = settings.asr_local_model
            info["note"] = "本地模型，离线可用；首次使用会下载模型权重"
        elif p == "browser":
            info["note"] = "使用浏览器内置识别（Chrome / Edge），无需后端参与"
        elif p == "mock":
            info["note"] = "已显式关闭语音识别"
        return info

    # ------------------------------------------------------------------
    async def transcribe(self, audio: bytes, filename: str = "speech.webm",
                         language: str | None = None) -> ASRResult:
        t0 = time.time()
        lang = language or settings.asr_language or "zh"
        provider = self.provider

        if not audio:
            return ASRResult(ok=False, provider=provider, error="音频为空",
                             latency_ms=int((time.time() - t0) * 1000))

        if provider == "mock":
            return ASRResult(ok=False, provider="mock", error="已关闭语音识别",
                             latency_ms=int((time.time() - t0) * 1000))

        if provider == "gateway":
            try:
                r = await self._gateway(audio, filename, lang)
                r.latency_ms = int((time.time() - t0) * 1000)
                return r
            except Exception as e:  # noqa: BLE001
                logger.warning("网关 ASR 失败：%s", e)
                return ASRResult(ok=False, provider="gateway", error=f"{type(e).__name__}: {e}",
                                 latency_ms=int((time.time() - t0) * 1000))

        if provider == "local":
            try:
                r = await self._local(audio, lang)
                r.latency_ms = int((time.time() - t0) * 1000)
                return r
            except Exception as e:  # noqa: BLE001
                logger.warning("本地 ASR 失败：%s", e)
                return ASRResult(ok=False, provider="local", error=f"{type(e).__name__}: {e}",
                                 latency_ms=int((time.time() - t0) * 1000))

        # browser：后端不参与识别，返回指令让前端本地处理
        return ASRResult(ok=False, provider="browser",
                         error="识别由前端浏览器完成，后端不处理该请求",
                         latency_ms=int((time.time() - t0) * 1000))

    # ------------------------------------------------------------------
    async def _gateway(self, audio: bytes, filename: str, lang: str) -> ASRResult:
        data = {"model": settings.asr_model, "language": lang, "response_format": "json"}
        files = {"file": (filename, audio, "application/octet-stream")}
        headers = {"Authorization": f"Bearer {settings.ai_api_key}"}
        async with httpx.AsyncClient(timeout=settings.ai_timeout) as client:
            r = await client.post(f"{settings.ai_base_url}/audio/transcriptions",
                                  data=data, files=files, headers=headers)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        payload = r.json()
        text = (payload.get("text") if isinstance(payload, dict) else "") or ""
        return ASRResult(ok=bool(text.strip()), text=text.strip(), provider="gateway", language=lang)

    async def _local(self, audio: bytes, lang: str) -> ASRResult:
        import asyncio

        def run() -> str:
            from faster_whisper import WhisperModel

            if self._local_model is None:
                self._local_model = WhisperModel(
                    settings.asr_local_model, device="cpu", compute_type="int8"
                )
            model = self._local_model
            segs, _info = model.transcribe(
                io.BytesIO(audio),
                language=lang if lang != "auto" else None,
                vad_filter=True,
                beam_size=1,
            )
            return "".join(s.text for s in segs).strip()

        text = await asyncio.get_running_loop().run_in_executor(None, run)
        return ASRResult(ok=bool(text), text=text, provider="local", language=lang)


asr_service = ASRService()

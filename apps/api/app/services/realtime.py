"""
实时数字人 · 播报编排（Speech Pipeline）。

职责单一：**把一段文字变成一串可以「边合成边播」的语音事件**，并且随时可被打断。

为什么要单独一层，而不塞进 agent.py？
    因为「打断」是并发的：用户在她说话时插话，必须能立刻掐掉正在进行的合成与播放。
    这要求播报是一个**独立可取消的任务**，而 agent 主流程仍然同步返回结果。
    两层分开后，agent 只负责「产出文本」，本层只负责「把文本变成声音」，职责不混。

事件协议（后端 → 前端）：
    {type:"speech_plan",    utterance_id, provider, voice, rewrite, segments:[{index,text}], total}
    {type:"speech_segment", utterance_id, index, text, audio_url, mime, duration_ms, marks, provider, cached}
    {type:"speech_end",     utterance_id, reason:"done"|"interrupted"|"error", played}
    {type:"speech_state",   busy, utterance_id}      # 供通话 UI 显示「她在说话」

⚠️ speech_end 的 reason 语义（务必分清，前端曾因此踩坑）：
    "done"        = **音频已全部推送到 socket**，不代表前端已经播完 ——
                    前端可能才播到第 1 段。前端收到 done 后**不得**掐断播放队列，
                    应由前端播放队列自然耗尽来判定「真的说完了」。
    "interrupted" = 播报被主动打断，前端应立即停声并清队列（只有这个才该掐断）。
    "error"       = 合成/推送出错，前端应停声并提示。

关键实现细节：
    **严格按序推送**。并发合成会让第 3 句先于第 1 句完成，若直接推给前端，播放顺序就乱了。
    这里用「待发送指针」把结果缓冲住，只把从指针开始连续就绪的片段依次推出去 ——
    既拿到了并发的速度，又保证了播放顺序。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Awaitable, Callable

from app.config import settings
from app.services.tts import tts_service

logger = logging.getLogger("junzhi.realtime")

Emit = Callable[[dict], Awaitable[None]]


class SpeechPipeline:
    """一个 WebSocket 连接对应一个实例。"""

    def __init__(self, emit: Emit) -> None:
        self._emit = emit
        self._task: asyncio.Task | None = None
        self._utterance: str = ""
        self._played: list[int] = []
        self._rewrite_pending: str = ""

    # ------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return bool(self._task and not self._task.done())

    @property
    def utterance_id(self) -> str:
        return self._utterance

    # ------------------------------------------------------------------
    async def speak(
        self,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
        volume: str | None = None,
        rewrite: str | None = None,
    ) -> dict:
        """发起一次播报。立即返回，实际推送在后台任务里进行。

        若上一次播报还没结束，先掐掉它 —— 避免两段语音叠着说。
        """
        text = (text or "").strip()
        if not text:
            return {"ok": False, "reason": "空文本"}
        if not settings.realtime_enabled:
            return {"ok": False, "reason": "实时语音已在设置中关闭"}

        await self.stop("interrupted", silent=True)

        self._utterance = uuid.uuid4().hex[:12]
        self._played = []
        self._task = asyncio.create_task(
            self._run(self._utterance, text, rewrite, voice, rate, pitch, volume),
            name=f"speech-{self._utterance}",
        )
        return {"ok": True, "utterance_id": self._utterance}

    # ------------------------------------------------------------------
    async def _run(self, uid: str, text: str, rewrite: str | None,
                   voice: str | None, rate: str | None,
                   pitch: str | None, volume: str | None) -> None:
        try:
            prepared = (rewrite or text).strip()
            segments = _split_for_speech(prepared)
            if not segments:
                await self._emit({"type": "speech_end", "utterance_id": uid,
                                  "reason": "empty", "played": 0})
                return

            provider = tts_service.provider
            await self._emit({
                "type": "speech_plan",
                "utterance_id": uid,
                "provider": provider,
                "voice": voice or settings.tts_voice,
                "rewrite": (rewrite or "").strip(),
                "text": prepared,
                "segments": [{"index": i, "text": s} for i, s in enumerate(segments)],
                "total": len(segments),
                "lipsync": settings.realtime_lipsync,
                "gain": settings.realtime_lipsync_gain,
            })
            await self._emit({"type": "speech_state", "busy": True, "utterance_id": uid})

            ready: dict[int, Any] = {}
            next_to_send = 0

            async def flush() -> None:
                """把从 next_to_send 起连续就绪的片段依次推出（保证播放顺序）。"""
                nonlocal next_to_send
                while next_to_send in ready:
                    seg = ready.pop(next_to_send)
                    await self._emit({
                        "type": "speech_segment",
                        "utterance_id": uid,
                        "index": seg.index,
                        "text": seg.text,
                        "audio_url": (f"/api/tts/audio/{seg.key}"
                                      if seg.mime == "audio/mpeg" else None),
                        "mime": seg.mime,
                        "duration_ms": seg.duration_ms,
                        "marks": seg.marks,
                        "provider": seg.provider,
                        "voice": seg.voice,
                        "cached": seg.cached,
                        "error": seg.error,
                        "last": seg.index == len(segments) - 1,
                    })
                    self._played.append(seg.index)
                    next_to_send += 1

            async def on_ready(seg) -> None:
                ready[seg.index] = seg
                await flush()

            await tts_service.synthesize_many(
                segments, voice=voice, rate=rate, pitch=pitch, volume=volume,
                on_ready=on_ready,
            )
            await flush()

            await self._emit({"type": "speech_end", "utterance_id": uid,
                              "reason": "done", "played": len(self._played)})
        except asyncio.CancelledError:
            await self._safe_emit({"type": "speech_end", "utterance_id": uid,
                                   "reason": "interrupted", "played": len(self._played)})
            raise
        except Exception as e:  # noqa: BLE001
            logger.exception("播报失败：%s", e)
            await self._safe_emit({"type": "speech_end", "utterance_id": uid,
                                   "reason": "error", "played": len(self._played),
                                   "message": str(e)})
        finally:
            await self._safe_emit({"type": "speech_state", "busy": False,
                                   "utterance_id": uid})

    # ------------------------------------------------------------------
    async def stop(self, reason: str = "interrupted", silent: bool = False) -> None:
        """打断当前播报。silent=True 时不推送 speech_end（用于「换一段新的」场景）。

        注意这里**不再**在 `_task` 已完成时直接 return：
        播报的 `_task` 在「音频推完」时就结束了，但前端可能还在播。
        用户此时按打断，仍应收到一份「已打断」的回执（否则协议不对称、
        前端状态回不到聆听态）。所以取消动作按需执行，回执始终发送。
        """
        task = self._task
        self._task = None
        if task and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=2.5)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):  # noqa: BLE001
                pass
            logger.info("播报已打断：utterance=%s reason=%s played=%d",
                        self._utterance, reason, len(self._played))
        if not silent and self._utterance:
            await self._safe_emit({"type": "speech_end", "utterance_id": self._utterance,
                                   "reason": reason, "played": len(self._played)})
            await self._safe_emit({"type": "speech_state", "busy": False,
                                   "utterance_id": self._utterance})

    async def _safe_emit(self, payload: dict) -> None:
        try:
            await self._emit(payload)
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
def _split_for_speech(text: str) -> list[str]:
    """切句策略由 TTS 层统一，这里只是转调，便于以后单点调整。"""
    from app.services.tts import split_sentences

    return split_sentences(text)


REALTIME_HELP = {
    "cta": "开启实时通话后，数字人会常听麦克风：你说话 → 自动断句 → 自动回复 → 自动朗读，"
           "你随时可以插话打断她。",
}

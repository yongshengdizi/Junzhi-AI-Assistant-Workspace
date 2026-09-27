"""WebSocket 实时通道（对应规范 §12 / §26 / §6.3 / §41）。

前端通过 /ws 发送用户消息，后端把 Agent 状态机事件 + 最终回复 + **实时语音流**推回：
  {type:"state", state, action}        # 用户可理解的执行状态（思考中/搜索中/...）
  {type:"tool", name, state, result}   # 工具调用进度
  {type:"confirm", name, level, ...}   # 高风险操作需用户确认
  {type:"message", role, content}      # 最终回复
  {type:"speech_plan"}                 # 语音播报计划（分段）
  {type:"speech_segment", audio_url}   # 逐段音频 + 逐字口型时间轴
  {type:"speech_end"}                  # 播报结束 / 被打断
  {type:"speech_state", busy}          # 是否正在出声
数字人区域据此驱动 Avatar 动作与口型（§41）。

⚠️ 关键结构：**接收循环与业务任务分离**。
早期版本直接在接收循环里 await agent.run()，导致「她说话时用户插话」这件事在协议上不可能实现 ——
因为连接根本没在读消息，前端发来的 interrupt 只能排队等回复生成完。
现在 agent 跑在独立 task 里，接收循环始终在线，interrupt / speak 才能被即时处理。
多任务并发写同一个 socket 会串帧，所以所有 send 都过同一把锁。
"""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.config import settings
from app.services import reminders
from app.services.agent import AgentOrchestrator
from app.services.realtime import SpeechPipeline
from app.services.tts import tts_service

logger = logging.getLogger("junzhi.ws")

ws = APIRouter()
_agent = AgentOrchestrator()


@ws.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    logger.info("WebSocket 已连接：%s", websocket.client)

    send_lock = asyncio.Lock()

    async def emit(payload: dict) -> None:
        """统一出口。加锁避免 agent 任务与播报任务同时写导致帧交错。"""
        async with send_lock:
            await websocket.send_json(payload)

    pipeline = SpeechPipeline(emit)
    agent_task: asyncio.Task | None = None

    # ---------------- 定时提醒：到点主动开口 ----------------
    # 调度器（应用级后台任务）触发后调这个回调：
    # 先发 reminder 事件（前端出气泡），再走同一条播报管线开口说 ——
    # 口型/表情与普通回答完全一致，因为用的就是同一条链路。
    async def on_reminder(content: str, rid: int) -> bool:
        try:
            await emit({"type": "reminder", "id": rid, "content": content})
            res = await pipeline.speak(f"时间到啦，提醒你：{content}")
            if not res.get("ok"):
                # 实时语音在设置里被关闭时，至少气泡已送达，也算送达
                logger.info("提醒 #%d 已出气泡但未出声：%s", rid, res.get("reason"))
            return True
        except Exception:  # noqa: BLE001
            return False

    channel_token = reminders.add_channel(on_reminder)
    # 补发「离线期间到点」的提醒（24h 窗口内）
    try:
        missed = await reminders.deliver_pending(on_reminder)
        if missed:
            logger.info("补发 %d 条离线期间到点的提醒", missed)
    except Exception as e:  # noqa: BLE001
        logger.warning("补发离线提醒失败：%s", e)

    async def stop_agent(reason: str = "interrupted") -> None:
        nonlocal agent_task
        if agent_task and not agent_task.done():
            agent_task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(agent_task), timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):  # noqa: BLE001
                pass
            logger.info("Agent 任务已打断：%s", reason)
        agent_task = None

    async def run_agent(payload: dict) -> None:
        """在独立任务里跑一轮对话，跑完按设置自动朗读。"""
        try:
            result = await _agent.run(
                user_message=payload.get("content", ""),
                session_id=payload.get("session_id"),
                mode=payload.get("mode", "text"),
                confirmed=payload.get("confirmed", False),
                resend=payload.get("resend", False),
                on_event=emit,
            )
            # 回复后自动朗读（实时数字人的核心体验）
            should_speak = payload.get("speak")
            if should_speak is None:
                should_speak = settings.realtime_autospeak and settings.realtime_enabled
            if should_speak and result.reply.strip():
                rewrite = None
                if settings.realtime_speak_rewrite:
                    rewrite = await _rewrite_for_speech(result.reply)
                await pipeline.speak(result.reply, rewrite=rewrite)
        except asyncio.CancelledError:
            logger.info("对话任务被取消")
            raise
        except Exception as e:  # noqa: BLE001
            logger.exception("处理消息失败：%s", e)
            try:
                await emit({"type": "error", "message": f"处理失败：{e}"})
            except Exception:  # noqa: BLE001
                logger.exception("回传错误信息失败，连接可能已断开")

    async def _rewrite_for_speech(text: str) -> str | None:
        """可选的「播报稿口语化」。失败时返回 None，绝不因此让播报中断。"""
        try:
            from app.services.llm import LLMManager

            llm = LLMManager()
            prompt = (
                "把下面这段回复改写成适合「语音朗读」的口语稿。"
                "要求：去掉 Markdown、列表符号、URL 与括号注释；"
                "保留全部关键信息与数字；不要添加任何新内容；只输出改写后的正文。\n\n"
                f"{text}"
            )
            res = await llm.chat([{"role": "user", "content": prompt}], tools=None, scenario="speech")
            out = (res.content or "").strip()
            return out or None
        except Exception as e:  # noqa: BLE001
            logger.warning("播报稿改写失败，改用原文：%s", e)
            return None

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await emit({"type": "error", "message": "JSON 解析失败"})
                continue

            mtype = data.get("type")

            if mtype == "ping":
                await emit({"type": "pong"})
                continue

            # ---------------- 打断 ----------------
            if mtype in ("interrupt", "stop_speech"):
                # 掐掉正在说的，也掐掉正在想的 —— 用户插话意味着上一轮已经作废
                await pipeline.stop("interrupted")
                if mtype == "interrupt":
                    await stop_agent("user_interrupt")
                    await emit({"type": "state", "state": "LISTENING", "action": "listening"})
                continue

            # ---------------- 只朗读（不调 Agent）----------------
            if mtype == "speak":
                res = await pipeline.speak(
                    data.get("content", ""),
                    voice=data.get("voice"),
                    rate=data.get("rate"),
                    pitch=data.get("pitch"),
                    volume=data.get("volume"),
                )
                if not res.get("ok"):
                    await emit({"type": "speech_end", "utterance_id": "",
                                "reason": "rejected", "message": res.get("reason", "")})
                continue

            # ---------------- 语音自检 ----------------
            if mtype == "probe_speech":
                await pipeline.stop("interrupted", silent=True)
                info = await tts_service.probe(data.get("content") or "你好，我是君芷。语音链路自检通过。")
                await emit({"type": "speech_probe", **info})
                continue

            if mtype != "message":
                continue

            # ---------------- 对话 ----------------
            content = (data.get("content") or "").strip()
            if not content:
                continue
            # 新指令到达：先停下正在进行的播报与上一轮，避免抢话与状态错乱
            await pipeline.stop("interrupted", silent=True)
            await stop_agent("superseded")
            agent_task = asyncio.create_task(run_agent(data), name="junzhi-agent")

    except WebSocketDisconnect:
        logger.info("WebSocket 已断开：%s", websocket.client)
    except Exception as e:  # noqa: BLE001
        logger.exception("WebSocket 异常终止：%s", e)
    finally:
        reminders.remove_channel(channel_token)
        await stop_agent("connection_closed")
        await pipeline.stop("connection_closed", silent=True)

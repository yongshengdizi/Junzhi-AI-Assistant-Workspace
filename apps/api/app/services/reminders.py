"""定时提醒：到点把「提醒内容」主动推给在线客户端（她会开口说话）。

架构：
    ┌─ reminder_set（MCP 工具，LLM 调用）──→ reminders 表
    └─ scheduler_loop（lifespan 后台任务，每 5s 扫一次）
            │ 到点：once → 停用；daily → 顺延一天
            ▼
        broadcast → 每个在线 WebSocket 连接注册的 channel 回调
            │（ws.py 里回调 = 发 reminder 事件 + 走 SpeechPipeline 开口说）
            ▼
        无人在线 → pending_delivery=True，下次连接时补发

为什么调度器不放 ws.py：提醒必须在「用户没发任何消息」时也能触发，
而 ws.py 的代码只活在连接存续期；调度器挂在应用 lifespan 上，与连接无关。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Awaitable, Callable

from app.db import SessionLocal
from app.models import Reminder

logger = logging.getLogger("junzhi.reminders")

# channel 回调签名：async (content, reminder_id) -> bool（True=成功送达）
Channel = Callable[[str, int], Awaitable[bool]]

_channels: dict[int, Channel] = {}
_next_token = 1

SCAN_SECONDS = 5
# 补发窗口：离线期间到点的提醒，超过 24 小时就不再补（避免一打开就被旧提醒轰炸）
CATCHUP_WINDOW = timedelta(hours=24)


def add_channel(cb: Channel) -> int:
    global _next_token
    token = _next_token
    _next_token += 1
    _channels[token] = cb
    return token


def remove_channel(token: int) -> None:
    _channels.pop(token, None)


# ---------------------------------------------------------------- CRUD（供工具层调用）
def create_reminder(content: str, run_at: datetime, kind: str = "once") -> Reminder:
    db = SessionLocal()
    try:
        r = Reminder(content=content.strip(), run_at=run_at, kind=kind, enabled=True)
        db.add(r)
        db.commit()
        db.refresh(r)
        return r
    finally:
        db.close()


def list_reminders(enabled_only: bool = True) -> list[Reminder]:
    db = SessionLocal()
    try:
        q = db.query(Reminder).order_by(Reminder.run_at)
        if enabled_only:
            q = q.filter(Reminder.enabled.is_(True))
        return q.all()
    finally:
        db.close()


def cancel_reminder(rid: int) -> bool:
    db = SessionLocal()
    try:
        r = db.get(Reminder, rid)
        if not r or not r.enabled:
            return False
        r.enabled = False
        db.commit()
        return True
    finally:
        db.close()


def cancel_all() -> int:
    db = SessionLocal()
    try:
        n = db.query(Reminder).filter(Reminder.enabled.is_(True)).update({"enabled": False})
        db.commit()
        return n
    finally:
        db.close()


# ---------------------------------------------------------------- 触发与投递
async def _broadcast(content: str, rid: int) -> int:
    """推给所有在线通道，返回成功送达的连接数。"""
    delivered = 0
    for cb in list(_channels.values()):
        try:
            if await cb(content, rid):
                delivered += 1
        except Exception as e:  # noqa: BLE001
            logger.warning("提醒推送失败（连接可能已断开）：%s", e)
    return delivered


async def fire_due(now: datetime | None = None) -> int:
    """触发所有到点提醒。返回触发的条数（调度循环与测试共用）。"""
    now = now or datetime.now()
    db = SessionLocal()
    fired: list[Reminder] = []
    try:
        rows = (
            db.query(Reminder)
            .filter(Reminder.enabled.is_(True), Reminder.run_at <= now)
            .all()
        )
        for r in rows:
            r.last_fired_at = now
            if r.kind == "daily":
                # 顺延到明天同一时刻（错过几天就补到未来为止，不在当天连发）
                while r.run_at <= now:
                    r.run_at += timedelta(days=1)
                r.pending_delivery = True
            else:
                r.enabled = False
                r.pending_delivery = True
            fired.append(Reminder(id=r.id, content=r.content, kind=r.kind,
                                  run_at=r.run_at, enabled=r.enabled,
                                  pending_delivery=True))
        db.commit()
    finally:
        db.close()

    for r in fired:
        n = await _broadcast(r.content, r.id)
        if n:
            _mark_delivered(r.id)
        else:
            logger.info("提醒 #%d 到点但无客户端在线，待补发：%s", r.id, r.content)
    return len(fired)


def _mark_delivered(rid: int) -> None:
    db = SessionLocal()
    try:
        r = db.get(Reminder, rid)
        if r:
            r.pending_delivery = False
            db.commit()
    finally:
        db.close()


async def deliver_pending(cb: Channel) -> int:
    """新连接建立时，补发「离线期间到点且未送达」的提醒（24h 窗口内）。"""
    cutoff = datetime.now() - CATCHUP_WINDOW
    db = SessionLocal()
    try:
        rows = (
            db.query(Reminder)
            .filter(Reminder.pending_delivery.is_(True), Reminder.last_fired_at >= cutoff)
            .order_by(Reminder.last_fired_at)
            .all()
        )
        items = [(r.id, r.content) for r in rows]
    finally:
        db.close()

    delivered = 0
    for rid, content in items:
        try:
            if await cb(content, rid):
                _mark_delivered(rid)
                delivered += 1
        except Exception as e:  # noqa: BLE001
            logger.warning("补发提醒 #%d 失败：%s", rid, e)
            break  # 连接都断了，剩下的别再试
    return delivered


# ---------------------------------------------------------------- 调度循环
async def scheduler_loop() -> None:
    """应用级后台任务：每 SCAN_SECONDS 秒扫一次到点提醒。"""
    logger.info("提醒调度器已启动（每 %ds 扫描）", SCAN_SECONDS)
    while True:
        try:
            n = await fire_due()
            if n:
                logger.info("触发 %d 条到点提醒", n)
        except Exception as e:  # noqa: BLE001
            logger.exception("提醒调度扫描失败：%s", e)
        await asyncio.sleep(SCAN_SECONDS)

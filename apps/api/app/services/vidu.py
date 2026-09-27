"""
Vidu S2 接入层（对应规范 §12 / §13 / §25 / §26）。

设计要点：
- 前端绝不直接调 Vidu API（§14），统一经后端 ViduService
- Session Manager 负责：创建 Session -> 获取 RTC -> 建立 WebSocket -> 控制 Avatar -> 结束
- 没有 Key 时进入 Demo 模式，返回占位会话，保证本地可跑
- 真实 API 调用结构已按官方 S2 Avatar 形态写好，但**端点细节需以官方最新文档为准**
  （本实现标记为 TODO，未经验证前默认走 Demo 兜底，避免伪造调用）
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import settings

MAX_RETRY = 3  # 规范 §34：最多自动重试 3 次


@dataclass
class ViduSession:
    session_id: str | None = None
    rtc: dict[str, Any] | None = None
    ws_url: str | None = None
    demo: bool = False
    message: str = ""


class ViduService:
    def __init__(self) -> None:
        self.host = settings.vidu_host
        self.api_key = settings.vidu_api_key
        self.model = settings.vidu_model

    async def create_session(self, character: str = "default", voice: str = "default",
                             background: str = "default", reference_image: str | None = None) -> ViduSession:
        if not settings.vidu_enabled:
            return ViduSession(
                demo=True,
                message=(
                    "Demo 模式：未配置 VIDU_API_KEY，数字人区域显示占位动画。"
                    "配置后自动切换为真实 Vidu S2 实时数字人。"
                ),
            )

        last_err: Exception | None = None
        for attempt in range(1, MAX_RETRY + 1):
            try:
                return await self._create_real_session(character, voice, background, reference_image)
            except Exception as e:  # noqa: BLE001
                last_err = e
                await asyncio.sleep(min(attempt, 2))
        # 重试耗尽仍失败，降级到 Demo，保证不中断主流程
        return ViduSession(demo=True, message=f"Vidu 创建失败（已重试 {MAX_RETRY} 次）：{last_err}")

    async def _create_real_session(self, character: str, voice: str, background: str,
                                   reference_image: str | None) -> ViduSession:
        """
        真实 Vidu S2 Avatar Session 创建。

        ⚠️ TODO（需官方文档核验）：以下 payload / 端点为按 S2 Avatar 公开形态推断，
        正式上线前请以 https://docs.vidu.com 最新 API 为准。当前默认不进入此分支。
        """
        payload: dict[str, Any] = {
            "model": self.model,  # 官方最新模型选项：vidu-s2
            "image": reference_image or "",  # 角色参考图
            "voice": voice,
            "background": background,
        }
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=30) as client:
            # 实际端点请按官方文档替换
            resp = await client.post(f"{self.host}/api/v2/avatar/sessions", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        return ViduSession(
            session_id=data.get("id") or data.get("session_id"),
            rtc=data.get("rtc"),
            ws_url=data.get("ws_url"),
        )

    async def end_session(self, vidu_session_id: str) -> None:
        if settings.vidu_enabled and vidu_session_id:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    await client.delete(
                        f"{self.host}/api/v2/avatar/sessions/{vidu_session_id}",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                    )
            except Exception:
                # 清理失败不阻塞主流程
                pass

    async def control_avatar(self, vidu_session_id: str, action: str, prompt: str | None = None) -> dict:
        """控制 Avatar 表情/动作/切换 Prompt（§13）。Demo 模式返回占位。"""
        if not settings.vidu_enabled or not vidu_session_id:
            return {"demo": True, "action": action, "applied": False}
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{self.host}/api/v2/avatar/sessions/{vidu_session_id}/control",
                json={"action": action, "prompt": prompt},
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
            resp.raise_for_status()
            return resp.json()

"""Pydantic 请求/响应 Schema。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    session_id: int | None = None
    message: str
    mode: str = "text"  # text | voice | image | file
    image_path: str | None = None
    file_path: str | None = None
    confirm_tools: bool = False  # 高风险工具二次确认


class ChatResponse(BaseModel):
    session_id: int
    reply: str
    tools_used: list[dict[str, Any]] = Field(default_factory=list)
    state: str = "DONE"


class ViduSessionRequest(BaseModel):
    user_id: int = 1
    character: str = "default"
    voice: str = "default"
    background: str = "default"


class ViduSessionResponse(BaseModel):
    session_id: int | None = None
    vidu_session_id: str | None = None
    demo: bool = False
    rtc: dict[str, Any] | None = None
    ws_url: str | None = None
    message: str = ""


class ToolCallRecord(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    status: str = "success"
    level: int = 1


class MemoryItem(BaseModel):
    category: str = "preference"
    key: str
    value: str


class HealthResponse(BaseModel):
    status: str = "ok"
    demo_mode: bool = False
    vidu_enabled: bool = False
    llm_provider: str = "mock"
    vision_enabled: bool = False
    # ---- 实时数字人链路 ----
    speech_provider: str = "browser"
    asr_provider: str = "browser"
    realtime_enabled: bool = True
    tts_voice: str = ""

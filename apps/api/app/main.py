"""FastAPI 应用入口（对应规范 §22 后端）。"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import routes, ws
from app.config import settings
from app.db import init_db

# 统一日志配置：确保 WebSocket / Agent / 工具层的异常都能被看到（而不是被静默吞掉）
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
logger = logging.getLogger("junzhi.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ---- 启动 ----
    os.makedirs(settings.file_root, exist_ok=True)
    init_db()
    # 建表后再回灌运行时设置：让「设置中心保存过的配置」重启后依然生效
    from app.services import settings_store

    settings_store.load_all()
    logger.info(
        "模型网关：enabled=%s base_url=%s 模型库=%d 个 场景分配=%d 个",
        settings.llm_enabled,
        settings.ai_base_url,
        len(settings.ai_models or []),
        len(settings.scenario_models or {}),
    )
    # 定时提醒调度器：与 WebSocket 连接无关的应用级后台任务，
    # 这样「用户没发消息时到点」也能主动推送。
    import asyncio

    from app.services import reminders

    reminder_task = asyncio.create_task(reminders.scheduler_loop(), name="junzhi-reminders")
    yield
    # ---- 关闭 ----
    reminder_task.cancel()


app = FastAPI(
    title="君芷 AI 助手工作台",
    version="2.1.0",
    description="实时 AI Agent 工作台：数字人表现层 + Agent 决策层 + MCP 工具层 + Memory 数据层",
    lifespan=lifespan,
)

# 允许前端（Vite 开发服务器 / Nginx）跨域
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(routes.api)
app.include_router(ws.ws)


@app.get("/")
def root():
    return {
        "service": "君芷 AI 助手工作台 API",
        "version": "2.1.0",
        "docs": "/docs",
        "websocket": "/ws",
        "demo_mode": settings.enable_demo_mode,
        "model_gateway": {
            "enabled": settings.llm_enabled,
            "base_url": settings.ai_base_url,
            "default_model": settings.ai_model,
            "registry_size": len(settings.ai_models or []),
            "scenario_assignment": settings.scenario_models,
        },
    }

"""
Vision Provider（对应规范 §10）。

负责：图片识别 / 摄像头理解 / OCR / 物体识别 / 商品识别 / 截图分析。
统一接口 VisionProvider，支持 mock / gateway（复用统一模型网关的 vision 场景） / openai 兼容。

关键设计：默认走「场景 vision」的模型分配。
也就是说，在设置中心把「图像理解」指到哪个模型，这里就用哪个模型，
不需要单独再配一套 VISION_* 变量（也支持显式覆盖，供需要独立端点的场景使用）。
"""

from __future__ import annotations

import base64
import time
from typing import Any

import httpx

from app.config import settings
from app.services import usage


class VisionProvider:
    def __init__(self) -> None:
        self.provider = settings.vision_provider
        if self.provider == "gateway":
            prof = settings.resolve_scenario("vision")
            self.profile_id = str(prof.get("id") or "")
            self.api_key = str(prof.get("api_key") or settings.ai_api_key or "")
            self.base_url = str(prof.get("base_url") or settings.ai_base_url or "")
            self.model = settings.vision_model or str(prof.get("model") or "")
        else:
            self.profile_id = "__inline__"
            self.api_key = settings.vision_api_key
            self.base_url = settings.vision_base_url or "https://api.openai.com/v1"
            self.model = settings.vision_model

    async def analyze(self, image_path: str | None = None, image_url: str | None = None,
                      prompt: str = "请描述这张图片。") -> str:
        if not settings.vision_runtime_enabled:
            return (
                "（本地演示模式·Mock Vision）已接收到图像输入。\n"
                "在「设置 → 模型接入」启用模型网关后，这里会输出真实视觉理解结果"
                "（物体识别 / OCR / 商品识别等）。"
            )

        # 真实多模态调用（OpenAI 兼容）
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        if image_url:
            content.append({"type": "image_url", "image_url": {"url": image_url}})
        elif image_path:
            with open(image_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode()
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

        payload = {"model": self.model, "messages": [{"role": "user", "content": content}]}
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

        timeout = max(float(settings.ai_timeout or 120), 120.0)
        client_kwargs: dict[str, Any] = {"timeout": timeout}
        if settings.ai_proxy:
            client_kwargs["proxy"] = settings.ai_proxy

        t0 = time.monotonic()
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(
                f"{self.base_url.rstrip('/')}/chat/completions", json=payload, headers=headers
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            if resp.status_code >= 400:
                usage.record(scenario="vision", model=self.model, profile_id=self.profile_id,
                             ok=False, latency_ms=latency_ms, error=resp.text[:300])
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()

        usage.record(
            scenario="vision",
            model=str(data.get("model") or self.model),
            provider=resp.headers.get("x-omniroute-provider", ""),
            profile_id=self.profile_id,
            ok=True,
            latency_ms=latency_ms,
        )
        return data["choices"][0]["message"]["content"]

"""图像分析工具（image_analyze，对应 §16 / §10）。

调用 VisionProvider 完成图片/摄像头画面理解；Demo 模式返回占位。
"""

from __future__ import annotations

from app.services.mcp.router import Tool
from app.services.vision import VisionProvider

_vision = VisionProvider()


async def run_image_analyze(args: dict, ctx) -> dict:
    image_path = args.get("image_path")
    image_url = args.get("image_url")
    prompt = str(args.get("prompt", "请描述这张图片并提取关键信息。"))
    try:
        result = await _vision.analyze(image_path=image_path, image_url=image_url, prompt=prompt)
        return {"image_path": image_path, "image_url": image_url, "analysis": result}
    except Exception as e:  # noqa: BLE001
        return {"error": f"图像分析失败：{e}"}


TOOLS = [
    Tool(
        name="image_analyze",
        description="分析图片/截图/摄像头画面（物体识别/OCR/商品识别）。",
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "image_path": {"type": "string", "description": "本地图片路径"},
                "image_url": {"type": "string", "description": "图片 URL"},
                "prompt": {"type": "string", "description": "分析指令"},
            },
        },
        handler=run_image_analyze,
    ),
]

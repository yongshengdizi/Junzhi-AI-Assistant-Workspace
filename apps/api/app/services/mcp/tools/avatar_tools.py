"""
数字人形象控制工具。

── 与「前端本地解析」的分工（重要）──────────────────────────────
前端 `lib/avatarIntent.ts` 负责**常见说法的即时落地**：她说「转个圈」，
画面在下一帧就该动，不该等一轮 LLM 往返 + TTS；形象控制也不该消耗 token。

本工具负责另一半：**语义理解后的主动控制**，例如
  「既然一会儿要开会，帮我换身正式点的」
这类说法靠关键词命中不了，但 LLM 能理解，于是由它来调用本工具。

两者是幂等的：前端已经执行的切换，这里再回传一次不会产生副作用。

── 谁真正执行 ────────────────────────────────────────────────
执行者是**前端** —— 它是唯一持有形象状态（当前服装/场景/镜头）的地方。
本工具不碰任何后端状态，只把 LLM 的意图结构化成 (action, target) 回传，
前端在 tool 事件里消费它。
"""

from __future__ import annotations

from typing import Any

from app.services.mcp.router import Tool

_ACTIONS = ("outfit", "scene", "turn", "camera", "reset")

_ACTION_HINT = {
    "outfit": "换服装",
    "scene": "切换场景",
    "turn": "原地转身",
    "camera": "镜头推近/拉远",
    "reset": "恢复默认形象",
}


async def _avatar_control(args: dict, ctx: Any) -> dict:
    action = str(args.get("action") or "").strip().lower()
    target = str(args.get("target") or "").strip()

    if action not in _ACTIONS:
        return {
            "error": f"action 必须是 {' / '.join(_ACTIONS)} 之一，收到 {action!r}",
            "hint": "outfit=换服装、scene=切场景、turn=转身、camera=镜头、reset=恢复默认",
        }

    if action in ("outfit", "scene") and not target:
        return {"error": f"action={action} 时必须提供 target", "hint": "例如 target=白衬衫 / 卧房"}

    if action == "camera" and target.lower() not in ("closeup", "full"):
        # 容错：LLM 可能填中文
        t = target or ""
        if any(k in t for k in ("全景", "全身", "拉远", "远")):
            target = "full"
        elif any(k in t for k in ("特写", "半身", "拉近", "近")):
            target = "closeup"
        else:
            return {"error": "camera 的 target 必须是 closeup（特写）或 full（全景）"}

    label = _ACTION_HINT[action]
    note = f"已把「{label}」的意图回传给前端" + (f"（目标：{target}）" if target else "")
    return {
        "ok": True,
        "action": action,
        "target": target,
        "applied_on": "frontend",
        "note": note,
    }


TOOLS = [
    Tool(
        name="avatar_control",
        description=(
            "控制数字人君芷的外形与镜头：换服装、切换她所处的场景、让她原地转身、推拉镜头、恢复默认形象。"
            "当用户希望**改变数字人的形象或所处环境**时使用，例如「换件白衬衫」「到卧房去」「转个圈」「拉远一点」。"
            "注意：常见说法前端已能即时响应，本工具主要用于你需要理解语义才能判断的情况。"
            "可用 target 举例 —— 服装：日常 / 白衬衫；场景：星夜 / 卧房 / 书房 / 樱庭 / 晨雾 / 摄影棚。"
            "实际可用清单以前端形象清单为准，传入无法识别的名称时前端会保持原样。"
        ),
        level=1,
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": list(_ACTIONS),
                    "description": (
                        "要做的动作：outfit=换服装；scene=切换所处场景；"
                        "turn=原地转过身；camera=镜头推近/拉远；reset=恢复默认形象"
                    ),
                },
                "target": {
                    "type": "string",
                    "description": (
                        "动作的目标。action=outfit 时填服装名（如 白衬衫）；"
                        "action=scene 时填场景名（如 卧房）；"
                        "action=camera 时填 closeup（特写）或 full（全景）；"
                        "action=turn / reset 时可留空"
                    ),
                },
            },
            "required": ["action"],
        },
        handler=_avatar_control,
    )
]

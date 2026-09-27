"""
Agent Orchestrator（对应规范 §8 / §39 / §41）。

- 状态机：IDLE -> LISTENING -> UNDERSTANDING -> PLANNING -> TOOL_CALLING
          -> PROCESSING -> RESPONDING -> DONE；异常 ERROR -> RECOVERY -> RESPONDING
- 意图识别 + 工具选择 + 结果整合 + 回复生成（由 LLM Provider 完成）
- 通过 on_event 回调把「用户可理解的执行状态」推给前端（§6.3），不暴露内部推理
- 数字人动作映射（§41）：把 Agent 状态翻译成 Avatar 动作提示
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.config import settings
from app.models import Session as SessionModel
from app.services.llm import LLMManager
from app.services.mcp.router import CallContext, router
from app.services.memory import MemoryService

SYSTEM_PROMPT = """你不是聊天机器人。

你是一个可以理解用户需求、调用工具、分析数据、执行任务，并通过 Vidu 数字人进行实时表达的 AI 助手。

在执行任务之前：
1. 判断用户意图
2. 判断是否需要工具
3. 选择最合适的工具
4. 执行工具
5. 验证结果
6. 用自然语言总结
7. 通过 Vidu 进行表达

不要虚构工具执行结果。没有执行工具时，不得声称任务已经完成。
回复使用简体中文，简洁、专业、有耐心、主动、不夸大。
"""

# Agent 状态 -> 数字人动作（§41）
# 表情语义：君芷形象的情绪/动作映射
ACTION_MAP = {
    "IDLE": "idle",
    "LISTENING": "listening",
    "UNDERSTANDING": "thinking",
    "PLANNING": "thinking",
    "TOOL_CALLING": "searching",
    "PROCESSING": "working",
    "RESPONDING": "speaking",
    "DONE": "happy",
    "ERROR": "error",
    "RECOVERY": "warning",
}

StateEvent = Callable[[dict], Awaitable[None]]


@dataclass
class RunResult:
    reply: str
    state: str = "DONE"
    tools_used: list[dict[str, Any]] = field(default_factory=list)
    session_id: int | None = None
    pending_confirms: list[dict[str, Any]] = field(default_factory=list)


# 高风险操作的中文说明（用于确认提示，让用户明白自己正在授权什么）
_CONFIRM_HINT = {
    "file_trash": "删除文件（会移入回收站，可在回收站还原）",
    "file_write": "写入或覆盖文件",
    "file_mkdir": "新建目录",
    "file_move": "移动或重命名文件",
    "file_open": "用系统默认程序打开文件",
}


# 工具名前缀 -> 总结阶段的功能场景
# 目的：让「读文件后的分析」和「搜网页后的归纳」可以用不同模型，而不是一律走同一个。
_TOOL_SCENARIO: tuple[tuple[str, str], ...] = (
    ("file_", "file"),
    ("web_", "web"),
    ("github_", "web"),
)


def _synth_scenario(tools_used: list[dict[str, Any]]) -> str:
    """根据本轮实际执行过的工具，决定结果总结该用哪个功能场景。"""
    names = [str(t.get("tool") or "") for t in tools_used]
    for prefix, scen in _TOOL_SCENARIO:
        if any(n.startswith(prefix) for n in names):
            return scen
    return "chat"


def _confirm_prompt(pending: list[dict[str, Any]]) -> str:
    lines = ["这个操作会改动你的电脑，需要你确认后我才会执行：", ""]
    for p in pending:
        hint = _CONFIRM_HINT.get(p["tool"], p["tool"])
        args = p.get("arguments") or {}
        detail = "、".join(
            f"{k}={v}" for k, v in args.items() if k not in ("content",) and v not in (None, "")
        )
        lines.append(f"· {hint}")
        if detail:
            lines.append(f"　参数：{detail}")
    lines += ["", "确认后我会立即执行；删除的文件会进回收站，随时可以还原。"]
    return "\n".join(lines)


class AgentOrchestrator:
    def __init__(self) -> None:
        self.llm = LLMManager()
        self.memory = MemoryService()

    async def _emit(self, on_event: StateEvent | None, **payload) -> None:
        if on_event:
            await on_event(payload)

    async def run(
        self,
        user_message: str,
        session_id: int | None = None,
        user_id: int = 1,
        mode: str = "text",
        confirmed: bool = False,
        resend: bool = False,
        on_event: StateEvent | None = None,
    ) -> RunResult:
        """执行一轮对话。

        Args:
            confirmed: 用户已授权执行高风险工具。
            resend: 本条消息是"用户确认后重发"的同一条指令，不再重复写入历史。
        """
        # 会话与历史
        if session_id is None:
            sess = self.memory.create_session(user_id)
            session_id = sess.id
        else:
            sess = self.memory.db.get(SessionModel, session_id)
            if not sess:
                sess = self.memory.create_session(user_id)
                session_id = sess.id

        history = self.memory.get_history(session_id)
        # 确认后重发：回溯找到同一条用户指令，复用其之前的历史，避免重复落库与重复喂给模型
        resend_idx: int | None = None
        if resend:
            for i in range(len(history) - 1, -1, -1):
                if history[i].role == "user" and history[i].content == user_message:
                    resend_idx = i
                    break

        if resend_idx is not None:
            prior = history[:resend_idx]
        else:
            self.memory.append_message(session_id, "user", user_message, content_type=mode)
            history = self.memory.get_history(session_id)
            prior = history[:-1]

        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        for m in prior:
            messages.append({"role": m.role, "content": m.content})
        messages.append({"role": "user", "content": user_message})

        real_provider = settings.llm_enabled
        tools_used: list[dict[str, Any]] = []
        pending_confirms: list[dict[str, Any]] = []
        reply = ""
        state = "DONE"

        try:
            if mode == "voice":
                await self._emit(on_event, type="state", state="LISTENING", action=ACTION_MAP["LISTENING"])
            await self._emit(on_event, type="state", state="UNDERSTANDING", action=ACTION_MAP["UNDERSTANDING"])
            await self._emit(on_event, type="state", state="PLANNING", action=ACTION_MAP["PLANNING"])

            # 功能①：意图识别（带工具清单，让模型决定调哪个工具）
            res = await self.llm.chat(messages, tools=router.tools_spec, scenario="intent")

            if res.tool_calls:
                # 真实 Provider 需要把 assistant 的 tool_calls 回传
                if real_provider:
                    messages.append({
                        "role": "assistant",
                        "content": res.content or "",
                        "tool_calls": [
                            {"id": f"call_{i}", "type": "function",
                             "function": {"name": tc.name, "arguments": json.dumps(tc.arguments, ensure_ascii=False)}}
                            for i, tc in enumerate(res.tool_calls)
                        ],
                    })

                for i, tc in enumerate(res.tool_calls):
                    await self._emit(on_event, type="tool", name=tc.name, state="calling",
                                     action=ACTION_MAP["TOOL_CALLING"])
                    call = await router.call(
                        tc.name, tc.arguments,
                        ctx=CallContext(user_id=user_id, session_id=session_id),
                        confirmed=confirmed,
                    )
                    if call.get("status") == "needs_confirmation":
                        lvl = call.get("level", 2)
                        pending_confirms.append({"tool": tc.name, "level": lvl,
                                                 "arguments": tc.arguments,
                                                 "message": call.get("message", "")})
                        tools_used.append({"tool": tc.name, "status": "needs_confirmation",
                                           "level": lvl, "message": call.get("message")})
                        await self._emit(on_event, type="tool", name=tc.name, state="pending",
                                         status="needs_confirmation", level=lvl)
                        # 把确认请求推给前端（前端据此弹出确认框）
                        await self._emit(
                            on_event, type="confirm", name=tc.name, level=lvl,
                            message=call.get("message", ""), arguments=tc.arguments,
                        )
                        messages.append({"role": "tool", "name": tc.name,
                                         "content": json.dumps({"note": call.get("message")}, ensure_ascii=False)})
                        continue

                    result = call.get("result", {})
                    status = call.get("status", "success")
                    tools_used.append({"tool": tc.name, "status": status, "result": result})
                    self.memory.save_tool_call(tc.name, tc.arguments, result, status)

                    await self._emit(on_event, type="tool", name=tc.name, state="done",
                                     status=status, result=result)
                    tool_msg = {"role": "tool", "name": tc.name,
                                "content": json.dumps(result, ensure_ascii=False)}
                    if real_provider:
                        tool_msg["tool_call_id"] = f"call_{i}"
                    messages.append(tool_msg)

                if pending_confirms:
                    # 有高风险操作待确认时，不继续生成"已完成"式回复，避免造成错觉
                    reply = _confirm_prompt(pending_confirms)
                else:
                    await self._emit(on_event, type="state", state="PROCESSING", action=ACTION_MAP["PROCESSING"])
                    # 功能②：结果总结 —— 按「刚跑过哪类工具」分流到对应场景，
                    # 这样「文件理解」和「资料整理」可以用不同的模型，而不是一锅端。
                    final = await self.llm.chat(
                        messages, tools=None, scenario=_synth_scenario(tools_used)
                    )
                    reply = final.content
            else:
                reply = res.content

            await self._emit(on_event, type="state", state="RESPONDING", action=ACTION_MAP["RESPONDING"])
            self.memory.append_message(session_id, "assistant", reply)
            await self._emit(on_event, type="message", role="assistant", content=reply,
                             session_id=session_id)
            await self._emit(on_event, type="state", state="DONE", action=ACTION_MAP["DONE"])
            state = "DONE"

        except Exception as e:  # noqa: BLE001
            state = "ERROR"
            await self._emit(on_event, type="state", state="ERROR", action=ACTION_MAP["ERROR"], error=str(e))
            await self._emit(on_event, type="state", state="RECOVERY", action="warning")
            reply = f"处理时出现异常，已进入恢复流程：{e}"
            self.memory.append_message(session_id, "assistant", reply)
            await self._emit(on_event, type="message", role="assistant", content=reply)
            await self._emit(on_event, type="state", state="DONE", action=ACTION_MAP["DONE"])

        return RunResult(
            reply=reply,
            state=state,
            tools_used=tools_used,
            session_id=session_id,
            pending_confirms=pending_confirms,
        )

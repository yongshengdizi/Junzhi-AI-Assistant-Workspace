"""模型调用记账（Usage 层）。

为什么单独一层？
    把「谁在什么功能上调了哪个模型、走了哪个真实上游、耗时多少、有没有降级」
    与业务代码解耦。这样「场景-模型分配是否真的生效」不需要靠日志猜，
    直接查 ai_usage_log 就能给出量化答案。

写库失败绝不影响主流程（记账是旁路）。
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import UsageLog

logger = logging.getLogger("junzhi.usage")


def record(
    *,
    scenario: str,
    model: str = "",
    provider: str = "",
    profile_id: str = "",
    ok: bool = True,
    latency_ms: int = 0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    fallback_used: bool = False,
    error: str = "",
) -> None:
    """记一条调用流水。任何异常都吞掉，避免记账反过来打断对话。"""
    try:
        with SessionLocal() as db:
            db.add(UsageLog(
                scenario=scenario or "chat",
                model=model or "",
                provider=provider or "",
                profile_id=profile_id or "",
                ok=bool(ok),
                latency_ms=int(latency_ms or 0),
                prompt_tokens=int(prompt_tokens or 0),
                completion_tokens=int(completion_tokens or 0),
                fallback_used=bool(fallback_used),
                error=(error or "")[:500],
            ))
            db.commit()
    except Exception as e:  # noqa: BLE001
        logger.debug("写入调用记账失败（已忽略）：%s", e)


def summary(limit: int = 200) -> dict:
    """按场景聚合最近调用情况，供设置中心展示。"""
    try:
        with SessionLocal() as db:
            rows = db.execute(
                select(UsageLog).order_by(UsageLog.id.desc()).limit(limit)
            ).scalars().all()

            total = db.execute(select(func.count(UsageLog.id))).scalar() or 0
    except Exception as e:  # noqa: BLE001
        logger.debug("读取调用记账失败：%s", e)
        return {"total": 0, "by_scenario": [], "recent": []}

    agg: dict[str, dict] = {}
    for r in rows:
        a = agg.setdefault(r.scenario, {
            "scenario": r.scenario, "calls": 0, "ok": 0, "ms_sum": 0,
            "prompt_tokens": 0, "completion_tokens": 0, "models": {}, "providers": {},
        })
        a["calls"] += 1
        a["ok"] += 1 if r.ok else 0
        a["ms_sum"] += r.latency_ms or 0
        a["prompt_tokens"] += r.prompt_tokens or 0
        a["completion_tokens"] += r.completion_tokens or 0
        if r.model:
            a["models"][r.model] = a["models"].get(r.model, 0) + 1
        if r.provider:
            a["providers"][r.provider] = a["providers"].get(r.provider, 0) + 1

    by_scenario = []
    for a in agg.values():
        calls = a["calls"] or 1
        by_scenario.append({
            "scenario": a["scenario"],
            "calls": a["calls"],
            "ok": a["ok"],
            "avg_ms": round(a["ms_sum"] / calls),
            "prompt_tokens": a["prompt_tokens"],
            "completion_tokens": a["completion_tokens"],
            "model": max(a["models"], key=a["models"].get) if a["models"] else "",
            "provider": max(a["providers"], key=a["providers"].get) if a["providers"] else "",
        })
    by_scenario.sort(key=lambda x: -x["calls"])

    return {
        "total": total,
        "by_scenario": by_scenario,
        "recent": [
            {
                "scenario": r.scenario, "model": r.model, "provider": r.provider,
                "ok": r.ok, "latency_ms": r.latency_ms, "fallback_used": r.fallback_used,
                "ts": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows[:30]
        ],
    }

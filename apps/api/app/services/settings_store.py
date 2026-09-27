"""运行时设置的落库与热加载（设置中心的后端承载）。

为什么需要这一层？
    纯 .env 方案改配置必须重启，体验差；纯内存方案重启就丢。
    因此落库到 app_settings（JSON 字符串），启动时回灌、保存时热更新，两者兼得。

安全约定：
    - 只有 config.RUNTIME_KEYS 白名单内的键可写，杜绝前端越权改内部字段
    - 密钥类字段（SECRET_KEYS）GET 时脱敏；PUT 收到脱敏占位符（****开头）视为「未修改」，
      保留库里原值，避免前端把 ****xxxx 原样写回覆盖真实密钥
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import select

from app.config import (
    RUNTIME_KEYS,
    SECRET_KEYS,
    _MASK,
    apply_overrides,
    runtime_dict,
    settings,
)
from app.db import SessionLocal
from app.models import AppSetting

logger = logging.getLogger("junzhi.settings")


def load_all() -> list[str]:
    """启动时把落库设置回灌到内存 settings，返回生效的键名。"""
    try:
        with SessionLocal() as db:
            rows = db.execute(select(AppSetting)).scalars().all()
            raw = {r.key: r.value for r in rows}
    except Exception as e:  # noqa: BLE001
        logger.warning("读取运行时设置失败（可能首次启动尚未建表）：%s", e)
        return []

    applied = apply_overrides(raw)
    settings._loaded_from_db = True  # type: ignore[attr-defined]
    if applied:
        logger.info("已从数据库加载 %d 项运行时设置：%s", len(applied), ", ".join(applied))
    return applied


def _merge_models_secrets(new_models: list) -> list:
    """模型库里被脱敏的 api_key 用库中原值补回，避免 ****abcd 覆盖真 Key。"""
    old_by_id = {m.get("id"): m for m in (settings.ai_models or []) if isinstance(m, dict)}
    merged: list = []
    for item in new_models:
        if not isinstance(item, dict):
            continue
        item = dict(item)
        key = str(item.get("api_key") or "")
        if key.startswith(_MASK):
            item["api_key"] = (old_by_id.get(item.get("id")) or {}).get("api_key", "")
        merged.append(item)
    return merged


def save(payload: dict) -> dict:
    """写入运行时设置：落库 + 立即热更新到内存。

    返回 {updated: [...], settings: {...}}，其中 settings 为脱敏后的最新全量。
    """
    changed: dict[str, Any] = {}
    for k in RUNTIME_KEYS:
        if k not in payload:
            continue
        v = payload[k]
        # 单值密钥：未修改则跳过
        if k in SECRET_KEYS and isinstance(v, str) and v.startswith(_MASK):
            continue
        if k == "ai_models" and isinstance(v, list):
            v = _merge_models_secrets(v)
        changed[k] = v

    if changed:
        with SessionLocal() as db:
            for k, v in changed.items():
                blob = json.dumps(v, ensure_ascii=False)
                row = db.get(AppSetting, k)
                if row is None:
                    db.add(AppSetting(key=k, value=blob))
                else:
                    row.value = blob
            db.commit()
        apply_overrides(changed)
        logger.info("运行时设置已更新：%s", ", ".join(changed))

    return {"ok": True, "updated": list(changed.keys()), "settings": runtime_dict()}


def current() -> dict:
    """当前生效设置（脱敏）。"""
    return runtime_dict()

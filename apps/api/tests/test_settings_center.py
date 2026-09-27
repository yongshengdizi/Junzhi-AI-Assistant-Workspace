"""配置中心（设置入口）与「按功能分配模型」的测试。

覆盖：
  - 场景注册表与全局默认档的解析（含回退链、悬空引用兜底）
  - 运行时设置的读写、白名单约束、密钥脱敏与「脱敏值不覆盖真值」
  - 落库 + 回灌（模拟重启后仍生效）
  - REST 接口契约（GET/PUT /api/settings、/api/scenarios）
"""

from __future__ import annotations

import importlib
import json

import pytest
from fastapi.testclient import TestClient

from app.config import (
    RUNTIME_KEYS,
    SCENARIOS,
    apply_overrides,
    mask_secret,
    runtime_dict,
    settings,
)
from app.db import SessionLocal
from app.models import AppSetting


@pytest.fixture(autouse=True)
def _clean_settings_rows():
    """每个用例前后都清掉落库设置，避免用例互相污染。"""
    def _clear():
        with SessionLocal() as db:
            for row in db.query(AppSetting).all():
                db.delete(row)
            db.commit()
    _clear()
    yield
    _clear()


@pytest.fixture
def snapshot():
    """保存/还原 settings 上的可覆盖字段，避免用例把全局状态改脏。"""
    saved = {k: getattr(settings, k, None) for k in RUNTIME_KEYS}
    yield
    for k, v in saved.items():
        setattr(settings, k, v)


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app)


GW = "http://127.0.0.1:20128/v1"

MODELS = [
    {"id": "gw", "name": "默认档", "base_url": GW, "model": "auto/best-chat", "api_key": "sk-abcdef123456"},
    {"id": "gw-reason", "name": "推理档", "base_url": GW, "model": "auto/best-reasoning", "api_key": ""},
]


# ---------------------------------------------------------------- 场景解析

def test_scenarios_registry_is_complete():
    """每个场景都必须有展示名/描述/推荐档，前端靠这些渲染配置面板。"""
    for sid, meta in SCENARIOS.items():
        assert meta["name"] and meta["desc"] and meta["default"], sid


def test_unassigned_scenario_falls_back_to_active_profile(snapshot):
    """未指派的功能必须自动落到全局默认档，而不是报错或空模型。"""
    settings.ai_models = MODELS
    settings.ai_active = "gw"
    settings.scenario_models = {}

    prof = settings.resolve_scenario("chat")
    assert prof["model"] == "auto/best-chat"
    assert prof["id"] == "gw"


def test_assigned_scenario_uses_dedicated_model(snapshot):
    """指派后该功能走专用档 —— 这就是「按功能分配」的核心断言。"""
    settings.ai_models = MODELS
    settings.ai_active = "gw"
    settings.scenario_models = {"file": "gw-reason"}

    assert settings.resolve_scenario("file")["model"] == "auto/best-reasoning"
    # 未指派的仍走默认档，互不影响
    assert settings.resolve_scenario("chat")["model"] == "auto/best-chat"


def test_scenario_chain_appends_default_as_fallback(snapshot):
    """专档不可用时，链尾必须自动补全局默认档。"""
    settings.ai_models = MODELS
    settings.ai_active = "gw"
    settings.scenario_models = {"file": "gw-reason"}

    chain = settings.scenario_chain("file")
    assert [c["model"] for c in chain] == ["auto/best-reasoning", "auto/best-chat"]


def test_multi_id_assignment_produces_multi_model_chain(snapshot):
    """逗号分隔多 id → 回退链长度 > 1，且元素都是被指派的档位。"""
    settings.ai_models = MODELS
    settings.ai_active = "gw"
    settings.scenario_models = {"web": "gw,gw-reason"}

    chain = settings.scenario_chain("web")
    assert len(chain) >= 2
    assert {c["id"] for c in chain[:2]} == {"gw", "gw-reason"}


def test_dangling_assignment_is_reported_and_safely_falls_back(snapshot):
    """指派了不存在的档位：必须标记 dangling，且实际兜底到默认档（不能崩）。"""
    settings.ai_models = MODELS
    settings.ai_active = "gw"
    settings.scenario_models = {"vision": "已经删掉的档位"}

    row = next(r for r in settings.scenario_overview() if r["id"] == "vision")
    assert row["dangling"] is True
    assert row["dedicated"] is False
    assert row["resolved_model"] == "auto/best-chat"  # 兜底
    assert settings.resolve_scenario("vision")["model"] == "auto/best-chat"


def test_empty_model_registry_still_resolves(snapshot):
    """模型库为空时（只用内联单模型配置）也必须解析出可用档位。"""
    settings.ai_models = []
    settings.ai_active = ""
    settings.ai_enabled = True
    settings.ai_base_url = GW
    settings.ai_model = "auto/best-chat"

    assert settings.resolve_scenario("chat")["model"] == "auto/best-chat"
    assert settings.llm_enabled is True


def test_llm_disabled_when_gateway_off(snapshot):
    """未启用网关时 llm_enabled 必须为假，从而走本地兜底而不是空转。"""
    settings.ai_enabled = False
    assert settings.llm_enabled is False


# ---------------------------------------------------------------- 脱敏与覆盖

def test_mask_secret_keeps_only_tail():
    assert mask_secret("") == ""
    assert mask_secret("abcd") == "****"
    assert mask_secret("sk-1234567890").endswith("7890")
    assert mask_secret("sk-1234567890").startswith("****")


def test_runtime_dict_masks_secrets(snapshot):
    settings.ai_api_key = "sk-verysecret9999"
    settings.ai_models = MODELS
    d = runtime_dict()

    assert d["ai_api_key"].startswith("****")
    assert "verysecret" not in json.dumps(d)
    # 模型库里的 key 同样脱敏
    assert d["ai_models"][0]["api_key"].startswith("****")
    assert all("abcdef123456" not in m["api_key"] for m in d["ai_models"])


def test_runtime_dict_reports_derived_state(snapshot):
    """派生信息是前端渲染「是否已启用」的唯一依据，必须有。"""
    settings.ai_enabled = True
    settings.ai_base_url = GW
    settings.ai_models = MODELS
    settings.ai_active = "gw"

    r = runtime_dict()["_resolved"]
    assert r["llm_enabled"] is True
    assert r["model_count"] == 2
    assert r["active_model"] == "auto/best-chat"
    assert r["password_gate"] is False


def test_apply_overrides_only_touches_whitelist(snapshot):
    """白名单外的键不能生效，防止前端越权改内部字段。"""
    settings.__dict__["_loaded_from_db"] = False
    applied = apply_overrides({"ai_model": "auto/x", "database_url": "sqlite:///evil.db"})

    assert "ai_model" in applied
    assert settings.ai_model == "auto/x"
    assert "database_url" not in applied
    assert not settings.database_url.endswith("evil.db")


def test_apply_overrides_coerces_types(snapshot):
    """DB 里存的是 JSON 字符串，必须按声明类型还原。"""
    apply_overrides({"ai_timeout": '"300"', "ai_models": json.dumps(MODELS), "web_search_count": "12"})
    assert settings.ai_timeout == 300
    assert len(settings.ai_models) == 2
    assert settings.web_search_count == 12


# ---------------------------------------------------------------- 落库与回灌

def test_save_persists_and_hot_applies(client, snapshot):
    """保存 = 落库 + 立即热更新，二者缺一都不算成功。"""
    r = client.put("/api/settings", json={"ai_timeout": 240, "web_search_count": 17})
    assert r.status_code == 200
    body = r.json()
    assert set(body["updated"]) == {"ai_timeout", "web_search_count"}

    # 热更新
    assert settings.ai_timeout == 240
    assert settings.web_search_count == 17
    # 落库
    with SessionLocal() as db:
        keys = {row.key for row in db.query(AppSetting).all()}
    assert {"ai_timeout", "web_search_count"} <= keys


def test_masked_secret_is_not_written_back(client, snapshot):
    """前端回传 ****xxxx 表示未修改，绝不能覆盖成真值之外的垃圾。"""
    settings.ai_api_key = "sk-realsecret0001"
    client.put("/api/settings", json={"ai_api_key": "sk-realsecret0001"})

    r = client.put("/api/settings", json={"ai_api_key": "****0001"})
    assert "ai_api_key" not in r.json()["updated"]
    assert settings.ai_api_key == "sk-realsecret0001"


def test_masked_model_keys_are_restored(client, snapshot):
    """模型库里的脱敏 key 要能按 id 还原出真值，否则保存一次就丢密钥。"""
    settings.ai_models = MODELS
    client.put("/api/settings", json={"ai_models": MODELS})

    masked = [
        {"id": "gw", "name": "默认档", "base_url": GW, "model": "auto/best-chat", "api_key": "****3456"},
        {"id": "gw-reason", "name": "推理档", "base_url": GW, "model": "auto/best-reasoning", "api_key": ""},
    ]
    client.put("/api/settings", json={"ai_models": masked})
    assert settings.ai_models[0]["api_key"] == "sk-abcdef123456"


def test_saved_settings_survive_restart(client, snapshot):
    """落库回灌：模拟重启后 load_all()，落库值必须压过 env 初始值。"""
    from app.services import settings_store

    client.put("/api/settings", json={"ai_timeout": 333})
    settings.ai_timeout = 120  # 假装进程重启，回到 env 初始值

    applied = settings_store.load_all()
    assert "ai_timeout" in applied
    assert settings.ai_timeout == 333


# ---------------------------------------------------------------- REST 契约

def test_get_settings_contract(client):
    r = client.get("/api/settings")
    assert r.status_code == 200
    d = r.json()
    for key in ("ai_enabled", "ai_base_url", "ai_api_key", "ai_models", "scenario_models", "_resolved"):
        assert key in d, key


def test_scenarios_endpoint_returns_all_features(client):
    d = client.get("/api/scenarios").json()
    ids = {s["id"] for s in d["scenarios"]}
    assert ids == set(SCENARIOS.keys())
    for s in d["scenarios"]:
        assert "resolved_model" in s and "dangling" in s


def test_unlock_passthrough_when_no_password(client, snapshot):
    settings.ui_settings_password = ""
    assert client.post("/api/settings/unlock", json={"password": "x"}).json() == {"ok": True, "gate": False}


def test_unlock_requires_correct_password(client, snapshot):
    settings.ui_settings_password = "s3cret"
    assert client.post("/api/settings/unlock", json={"password": "nope"}).json()["ok"] is False
    assert client.post("/api/settings/unlock", json={"password": "s3cret"}).json()["ok"] is True


def test_probe_reports_error_without_killing_service(client, snapshot):
    """探测失败必须返回结构化错误，而不是抛异常把接口打挂。"""
    settings.ai_base_url = "http://127.0.0.1:9/v1"  # 必然连不上
    settings.ai_api_key = "sk-test"
    settings.ai_timeout = 120

    d = client.post("/api/settings/ai-probe", json={}).json()
    assert d["ok"] is False
    assert d.get("error")


def test_usage_summary_endpoint_shape(client):
    d = client.get("/api/usage/summary").json()
    assert "total" in d and "by_scenario" in d and "recent" in d

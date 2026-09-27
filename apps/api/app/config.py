"""
全局配置（Pydantic-free，纯 os.environ 读取，零额外依赖）

设计原则（对应规范 §9 / §14 / §25）：
- 所有 Key 只存在于后端环境变量或运行态设置，绝不出现在前端
- LLM / Vision / ASR / TTS 全部「可插拔」，不写死模型
- 模型统一经 OmniRoute 统一网关接入（OpenAI 兼容），按「功能（场景）」分配
- 没有 Key 时自动进入 Demo 兜底模式，保证本地可跑通

配置分层（优先级从低到高）：
    代码默认值  →  .env 环境变量  →  app_settings 表中落库的运行时设置
启动时由 services/settings_store.py 把落库值经 apply_overrides() 覆盖上来，免重启热更新。
"""

from __future__ import annotations

import json
import os
import threading
from typing import Optional

_TRUE = {"1", "true", "yes", "on", "y"}

# ---------------------------------------------------------------------------
# .env 加载
#
# 注意：uvicorn[standard] 会带上 python-dotenv，但它只提供库、不会自动读文件。
# 不显式 load_dotenv 的话，.env 里的配置全是摆设（本项目曾长期如此）。
# override=False：真实环境变量优先级高于 .env，便于 CI / Docker 覆盖。
# ---------------------------------------------------------------------------
try:
    from dotenv import load_dotenv

    _HERE = os.path.dirname(os.path.abspath(__file__))  # .../apps/api/app
    for _cand in (
        os.path.join(_HERE, "..", ".env"),                 # apps/api/.env  ← 主配置
        os.path.join(_HERE, "..", "..", "..", ".env"),     # 仓库根 .env（可覆盖前者）
    ):
        _p = os.path.normpath(_cand)
        if os.path.isfile(_p):
            load_dotenv(_p, override=False)
except ImportError:  # pragma: no cover - 无 python-dotenv 时退化为纯环境变量
    pass


def _as_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in _TRUE


def _as_int(value: Optional[str], default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _json_list(value: str) -> list:
    """解析 JSON 数组环境变量；解析失败返回空列表（不抛异常，保证服务能起）。"""
    if not value:
        return []
    try:
        data = json.loads(value)
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _json_dict(value: str) -> dict:
    if not value:
        return {}
    try:
        data = json.loads(value)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def _split_paths(value: str) -> list[str]:
    """按 ; 或 | 分隔路径（Windows 盘符含 : 故不用 : 分隔）。"""
    if not value:
        return []
    parts: list[str] = []
    for chunk in value.replace("|", ";").split(";"):
        chunk = chunk.strip()
        if chunk:
            parts.append(os.path.expanduser(chunk))
    return parts


# ---------------------------------------------------------------------------
# 功能场景注册表
#
# 「按功能进行分配」的落地：每个场景 = 系统里一个真实的模型调用点。
# 场景 id 会被写进调用记账，因此场景分配是否生效是可查证的，不是装饰。
# ---------------------------------------------------------------------------
SCENARIOS: dict[str, dict[str, str]] = {
    "intent": {
        "name": "意图识别",
        "desc": "判断你要做什么、该调用哪个工具；无需工具时也由它直接应答",
        "default": "auto/best-chat",
    },
    "chat": {
        "name": "对话回复",
        "desc": "工具执行后整理成回复（未命中文件/联网类工具时走这里）",
        "default": "auto/best-chat",
    },
    "file": {
        "name": "文件理解",
        "desc": "分析文档 / 表格 / 代码等文件内容（读过文件后的归纳）",
        "default": "auto/best-reasoning",
    },
    "web": {
        "name": "资料整理",
        "desc": "联网搜索 / GitHub 结果的归纳与要点提炼",
        "default": "auto/best-chat",
    },
    "vision": {
        "name": "图像理解",
        "desc": "看图、识图、图片内容描述",
        "default": "auto/best-vision",
    },
    "speech": {
        "name": "播报稿处理",
        "desc": "把书面回复改写成适合朗读的口语播报稿（数字人朗读前处理，可关闭）",
        "default": "auto/cheap",
    },
}

# 轮循计数器：{scenario: int}，线程安全（逗号分隔多模型时按轮循选主）
_RR: dict[str, int] = {}
_RR_LOCK = threading.Lock()


class Settings:
    """集中配置。所有敏感字段均从环境变量读取，可被运行态设置覆盖。"""

    def __init__(self) -> None:
        self.app_env: str = os.getenv("APP_ENV", "development")

        # ---- 数据库 / 缓存 ----
        # 默认 SQLite，零依赖即可跑；生产可在 .env 切换为 postgresql://
        self.database_url: str = os.getenv("DATABASE_URL", "sqlite:///./vidu.db")
        self.redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")

        # ---- 统一模型网关（OmniRoute，OpenAI 兼容）----
        self.ai_enabled: bool = _as_bool(os.getenv("AI_ENABLED"), False)
        self.ai_base_url: str = os.getenv("AI_BASE_URL", "http://127.0.0.1:20128/v1")
        self.ai_api_key: str = os.getenv("AI_API_KEY", "")
        self.ai_model: str = os.getenv("AI_MODEL", "auto/best-chat")
        # 模型库：[{id,name,base_url,model,api_key,proxy,user_agent,tags,priority}]
        self.ai_models: list = _json_list(os.getenv("AI_MODELS", ""))
        self.ai_active: str = os.getenv("AI_ACTIVE", "")
        # 场景 → 模型库 id；"a,b" 表示回退链（轮循选主），"a" 表示固定指派
        self.scenario_models: dict = _json_dict(os.getenv("SCENARIO_MODELS", ""))
        # 超时按规范硬下限 120s：上游会排队，过短会把「排队中」误判为故障
        self.ai_timeout: int = _as_int(os.getenv("AI_TIMEOUT"), 120)
        # 同机网关必须留空；配了本机代理会绕远
        self.ai_proxy: str = os.getenv("AI_PROXY", "")
        self.ai_user_agent: str = os.getenv("AI_USER_AGENT", "")
        self.ai_temperature: float = float(os.getenv("AI_TEMPERATURE", "0.3") or 0.3)
        self.ai_max_tokens: int = _as_int(os.getenv("AI_MAX_TOKENS"), 2048)

        # 兼容旧配置名：若只填了 LLM_API_KEY 而没开 AI_ENABLED，自动视为启用
        _legacy_key = os.getenv("LLM_API_KEY", "")
        if not self.ai_enabled and _legacy_key and os.getenv("AI_ENABLED") is None:
            self.ai_enabled = True
        if not self.ai_api_key:
            self.ai_api_key = _legacy_key
        if not os.getenv("AI_BASE_URL") and os.getenv("LLM_BASE_URL"):
            self.ai_base_url = os.getenv("LLM_BASE_URL", self.ai_base_url)
        if not os.getenv("AI_MODEL") and os.getenv("LLM_MODEL"):
            self.ai_model = os.getenv("LLM_MODEL", self.ai_model)

        # ---- Vidu S2 ----
        self.vidu_enabled_flag: bool = _as_bool(os.getenv("VIDU_ENABLED"), False)
        self.vidu_api_key: str = os.getenv("VIDU_API_KEY", "")
        self.vidu_region: str = os.getenv("VIDU_REGION", "global")  # global | china
        self.vidu_api_host_override: str = os.getenv("VIDU_API_HOST", "")
        self.vidu_model: str = os.getenv("VIDU_MODEL", "vidu-s2")

        # ---- Vision（默认复用网关；只有显式配置才走独立端点）----
        self.vision_provider: str = os.getenv("VISION_PROVIDER", "gateway")  # gateway | mock | openai
        self.vision_api_key: str = os.getenv("VISION_API_KEY", "")
        self.vision_base_url: str = os.getenv("VISION_BASE_URL", "")
        self.vision_model: str = os.getenv("VISION_MODEL", "")  # 留空则用场景 vision 的分配

        # ==================================================================
        # 实时数字人 · 语音链路
        # ==================================================================
        # ---- TTS（说）----
        # edge = 本地调 Edge 神经语音（零成本、中文自然、带逐词时间轴）← 默认
        # gateway = 走统一网关的 OpenAI 兼容 /v1/audio/speech
        # browser = 浏览器 SpeechSynthesis（无网络也能响，但音质机械）
        self.tts_provider: str = os.getenv("TTS_PROVIDER", "edge")
        self.tts_api_key: str = os.getenv("TTS_API_KEY", "")
        self.tts_voice: str = os.getenv("TTS_VOICE", "zh-CN-XiaoxiaoNeural")
        self.tts_rate: str = os.getenv("TTS_RATE", "+0%")
        self.tts_pitch: str = os.getenv("TTS_PITCH", "+0Hz")
        self.tts_volume: str = os.getenv("TTS_VOLUME", "+0%")
        # 网关分支使用的语音模型名（provider/model 格式，以网关 speech 注册表为准）
        self.tts_model_gateway: str = os.getenv("TTS_MODEL_GATEWAY", "openai/tts-1")
        # 并发合成数：太低首句慢，太高会被语音服务限流。3 是实测的平衡点
        self.tts_concurrency: int = _as_int(os.getenv("TTS_CONCURRENCY"), 3)
        # 磁盘缓存：同一句话第二次说直接出音（0ms 合成）
        self.tts_cache: bool = _as_bool(os.getenv("TTS_CACHE"), True)
        # 代理：edge 走 wss://speech.platform.bing.com，国内直连会抖动甚至超时。
        # 留空 = 直连（aiohttp 仍会读 HTTPS_PROXY 环境变量）；填 http://127.0.0.1:7890 之类可显著提速。
        self.tts_proxy: str = os.getenv("TTS_PROXY", "")
        # 连接 / 接收超时：超时设小 + 重试，比设大然后卡住体验更好
        self.tts_connect_timeout: int = _as_int(os.getenv("TTS_CONNECT_TIMEOUT"), 8)
        self.tts_receive_timeout: int = _as_int(os.getenv("TTS_RECEIVE_TIMEOUT"), 25)
        # 失败重试次数（不含首次）
        self.tts_retry: int = _as_int(os.getenv("TTS_RETRY"), 2)

        # ---- ASR（听）----
        self.asr_provider: str = os.getenv("ASR_PROVIDER", "browser")  # local|gateway|browser|mock
        self.asr_api_key: str = os.getenv("ASR_API_KEY", "")
        self.asr_model: str = os.getenv("ASR_MODEL", "openai/whisper-1")
        self.asr_language: str = os.getenv("ASR_LANGUAGE", "zh")
        self.asr_local_model: str = os.getenv("ASR_LOCAL_MODEL", "small")

        # ---- 实时通话行为 ----
        # 总开关：关掉后数字人只做「被动朗读」，不主动接麦克风
        self.realtime_enabled: bool = _as_bool(os.getenv("REALTIME_ENABLED"), True)
        # 回复后自动朗读
        self.realtime_autospeak: bool = _as_bool(os.getenv("REALTIME_AUTOSPEAK"), True)
        # 音频驱动口型
        self.realtime_lipsync: bool = _as_bool(os.getenv("REALTIME_LIPSYNC"), True)
        # 口型幅度增益（0.4~2.0，越大嘴动越夸张）
        self.realtime_lipsync_gain: float = float(os.getenv("REALTIME_LIPSYNC_GAIN", "1") or 1)
        # 出声时检测到用户说话就打断（barge-in）
        self.realtime_bargein: bool = _as_bool(os.getenv("REALTIME_BARGEIN"), True)
        # VAD 阈值（0~1，麦克风能量高于它算「在说话」）
        self.realtime_vad_threshold: float = float(os.getenv("REALTIME_VAD_THRESHOLD", "0.16") or 0.16)
        # 静音多久算说完（毫秒）
        self.realtime_vad_silence_ms: int = _as_int(os.getenv("REALTIME_VAD_SILENCE_MS"), 1100)
        # 单句录音上限（毫秒），防止环境噪音让录音永不结束
        self.realtime_max_record_ms: int = _as_int(os.getenv("REALTIME_MAX_RECORD_MS"), 15000)
        # 朗读前是否先把回复改写成口语播报稿（多一次模型调用，故默认关）
        self.realtime_speak_rewrite: bool = _as_bool(os.getenv("REALTIME_SPEAK_REWRITE"), False)

        # ---- 外部工具 ----
        self.github_token: str = os.getenv("GITHUB_TOKEN", "")
        self.web_search_engine: str = os.getenv("WEB_SEARCH_ENGINE", "auto")  # auto|ddg|bing|baidu
        self.web_search_count: int = _as_int(os.getenv("WEB_SEARCH_COUNT"), 8)
        self.web_search_summary: bool = _as_bool(os.getenv("WEB_SEARCH_SUMMARY"), True)

        # ---- 数字人（前端表现的默认值，由设置中心统一下发）----
        self.avatar_default_outfit: str = os.getenv("AVATAR_DEFAULT_OUTFIT", "daily")
        self.avatar_default_scene: str = os.getenv("AVATAR_DEFAULT_SCENE", "studio")
        self.avatar_default_voice: str = os.getenv("AVATAR_DEFAULT_VOICE", "female-sweet")
        self.avatar_motion: bool = _as_bool(os.getenv("AVATAR_MOTION"), True)

        # ---- 安全 ----
        self.jwt_secret: str = os.getenv("JWT_SECRET", "change-me-in-production")
        # 默认 false：Level 2/3 高风险工具必须经用户确认后才执行（成品安全基线）
        self.mcp_auto_approve: bool = _as_bool(os.getenv("MCP_AUTO_APPROVE"), False)
        # 文件类工具的沙箱根目录，防止越权读系统文件
        self.file_root: str = os.getenv("FILE_ROOT", os.path.join(os.getcwd(), "data"))
        # 设置中心二级密码（留空 = 不启用密码门）
        self.ui_settings_password: str = os.getenv("UI_SETTINGS_PASSWORD", "")

        # ---- 文件系统工具（处理电脑文件）----
        # 可访问的工作目录白名单，多个用 ; 或 | 分隔；留空则用默认沙箱 + 桌面/文档/下载
        self.fs_workdirs: list[str] = _split_paths(os.getenv("FS_WORKDIRS", ""))
        # 是否允许写入/移动等改动型操作（仍受 Level 2 确认约束）
        self.fs_allow_write: bool = _as_bool(os.getenv("FS_ALLOW_WRITE"), True)
        # 是否禁止永久删除（只允许回收站删除）
        self.fs_trash_only: bool = _as_bool(os.getenv("FS_TRASH_ONLY"), True)
        # 单次读取最大字节数
        self.fs_max_read_bytes: int = _as_int(os.getenv("FS_MAX_READ_BYTES"), 200000)
        # 单次列目录/搜索最大条数
        self.fs_max_entries: int = _as_int(os.getenv("FS_MAX_ENTRIES"), 300)

        # ---- Demo 兜底 ----
        # 任意关键 Key 缺失或显式开启时，缺失的链路走本地 mock
        self.enable_demo_mode: bool = _as_bool(os.getenv("ENABLE_DEMO_MODE"), False)

        # ---- 运行态标记（不参与设置中心读写）----
        self._loaded_from_db: bool = False

    # ------------------------------------------------------------------
    # 文件系统
    # ------------------------------------------------------------------
    @property
    def fs_roots(self) -> list[str]:
        """文件工具可访问的根目录（白名单）。

        未显式配置 FS_WORKDIRS 时，默认开放「沙箱 data + 用户主目录下常见工作目录」，
        保证开箱即可处理电脑文件；系统目录始终被黑名单硬拦截。
        """
        roots: list[str] = []
        if self.fs_workdirs:
            roots.extend(self.fs_workdirs)
        else:
            roots.append(self.file_root)
            home = os.path.expanduser("~")
            for name in ("Desktop", "Documents", "Downloads"):
                candidate = os.path.join(home, name)
                if os.path.isdir(candidate):
                    roots.append(candidate)

        # 去重 + 规范化为绝对路径
        seen: set[str] = set()
        out: list[str] = []
        for r in roots:
            try:
                real = os.path.realpath(os.path.abspath(r))
            except OSError:
                continue
            if real not in seen:
                seen.add(real)
                out.append(real)
        return out

    # ------------------------------------------------------------------
    # Vidu
    # ------------------------------------------------------------------
    @property
    def vidu_host(self) -> str:
        if self.vidu_api_host_override:
            return self.vidu_api_host_override
        return (
            "https://api.vidu.cn"
            if self.vidu_region == "china"
            else "https://api.vidu.com"
        )

    @property
    def vidu_runtime_enabled(self) -> bool:
        return self.vidu_enabled_flag and bool(self.vidu_api_key)

    # 兼容旧命名（调用方历史上用 vidu_enabled 表示「真实可用」）
    @property
    def vidu_enabled(self) -> bool:
        return self.vidu_runtime_enabled

    # ------------------------------------------------------------------
    # 兼容层：旧代码使用 llm_* 命名，统一映射到网关配置
    # ------------------------------------------------------------------
    @property
    def llm_provider(self) -> str:
        return "openai" if self.llm_enabled else "mock"

    @property
    def llm_api_key(self) -> str:
        return self.ai_api_key

    @property
    def llm_base_url(self) -> str:
        return self.ai_base_url

    @property
    def llm_model(self) -> str:
        return self.ai_model

    @property
    def llm_enabled(self) -> bool:
        return bool(self.ai_enabled and self.ai_base_url)

    @property
    def vision_enabled(self) -> bool:
        return self.vision_runtime_enabled

    @property
    def vision_runtime_enabled(self) -> bool:
        """Vision 是否走真实模型：网关可用即算可用（图像走同一网关）。"""
        if self.vision_provider == "mock":
            return False
        if self.vision_provider == "gateway":
            return self.llm_enabled
        return bool(self.vision_api_key)

    # ------------------------------------------------------------------
    # 场景 → 模型 解析（「按功能分配」的收口）
    # ------------------------------------------------------------------
    def _find_profile(self, mid: str) -> dict | None:
        for m in (self.ai_models or []):
            if isinstance(m, dict) and m.get("id") == mid:
                return dict(m)
        return None

    def _active_profile(self) -> dict:
        """全局默认档：ai_active 指向的模型库条目，否则用内联的单模型配置。"""
        prof = self._find_profile(self.ai_active) if self.ai_active else None
        if prof:
            return prof
        return {
            "id": "__inline__",
            "name": "默认接入",
            "base_url": self.ai_base_url,
            "model": self.ai_model,
            "api_key": self.ai_api_key,
            "proxy": self.ai_proxy,
            "user_agent": self.ai_user_agent,
            "tags": ["inline"],
        }

    def scenario_chain(self, scenario: str) -> list[dict]:
        """返回该功能的模型回退链（按顺序尝试）。

        - `scenario_models` 配 "a,b" → 按轮循从 a 或 b 起，链尾自动补全局默认档
        - 配 "a" 或未配 → 单档
        - 无论怎么配，兜底都保证链非空，服务不会因配置缺失而中断
        """
        chain: list[dict] = []
        sid = str((self.scenario_models or {}).get(scenario) or "").strip()
        if sid:
            ids = [x.strip() for x in sid.split(",") if x.strip()]
            for mid in ids:
                prof = self._find_profile(mid)
                if prof:
                    prof.setdefault("scenario", scenario)
                    chain.append(prof)
            # 多档时轮循选主，实现负载分摊
            if len(chain) > 1:
                with _RR_LOCK:
                    off = _RR.get(scenario, 0) % len(chain)
                    _RR[scenario] = _RR.get(scenario, 0) + 1
                chain = chain[off:] + chain[:off]

        # 链尾补全局默认档（且避免与链内重复）
        default = self._active_profile()
        default = dict(default)
        default["scenario"] = scenario if sid else "primary"
        keys = {(c.get("id"), c.get("model")) for c in chain}
        if (default.get("id"), default.get("model")) not in keys:
            chain.append(default)
        return chain

    def resolve_scenario(self, scenario: str) -> dict:
        """返回该功能当前应使用的主模型配置（含 scenario 字段供记账）。"""
        chain = self.scenario_chain(scenario)
        prof = dict(chain[0]) if chain else self._active_profile()
        prof.setdefault("scenario", scenario)
        return prof

    def scenario_overview(self) -> list[dict]:
        """供设置中心渲染：每个功能 + 当前分配 + 是否命中专用配置。

        `dangling` 用于暴露「场景指向了一个已不存在的模型库档位」这种情况 ——
        此时运行时会静默兜底到全局默认档，用户如果只看表单会以为配置生效了。
        """
        known_ids = {str(m.get("id")) for m in (self.ai_models or []) if isinstance(m, dict)}
        out = []
        for sid, meta in SCENARIOS.items():
            assigned = str((self.scenario_models or {}).get(sid) or "").strip()
            prof = self.resolve_scenario(sid)
            ids = [x.strip() for x in assigned.split(",") if x.strip()]
            out.append({
                "id": sid,
                "name": meta["name"],
                "desc": meta["desc"],
                "default": meta["default"],
                "assigned": assigned,
                "resolved_model": prof.get("model", ""),
                "resolved_from": prof.get("name") or prof.get("id", ""),
                "dedicated": bool(assigned) and bool(ids) and ids[0] in known_ids,
                # 引用了不存在的档位 → 实际会走全局默认档
                "dangling": bool(assigned) and any(i not in known_ids for i in ids),
            })
        return out


# ============ 运行时可覆盖键（白名单） ============
# 值是默认值类型，用于 apply_overrides 强类型转换；DB 中统一存 JSON 字符串。
RUNTIME_KEYS = {
    # ---- 模型网关接入 ----
    "ai_enabled": bool, "ai_base_url": str, "ai_api_key": str, "ai_model": str,
    "ai_models": list, "ai_active": str, "scenario_models": dict,
    "ai_timeout": int, "ai_proxy": str, "ai_user_agent": str,
    "ai_temperature": float, "ai_max_tokens": int,
    # ---- 工具与能力开关 ----
    "web_search_engine": str, "web_search_count": int, "web_search_summary": bool,
    "github_token": str,
    # ---- 文件安全 ----
    "mcp_auto_approve": bool, "fs_workdirs": list, "fs_allow_write": bool,
    "fs_trash_only": bool, "fs_max_read_bytes": int, "fs_max_entries": int,
    # ---- 数字人默认值 ----
    "avatar_default_outfit": str, "avatar_default_scene": str,
    "avatar_default_voice": str, "avatar_motion": bool,
    # ---- 实时数字人 · 语音链路（改完即时生效，无需重启）----
    "tts_provider": str, "tts_api_key": str, "tts_voice": str,
    "tts_rate": str, "tts_pitch": str, "tts_volume": str,
    "tts_model_gateway": str, "tts_concurrency": int, "tts_cache": bool,
    "tts_proxy": str, "tts_connect_timeout": int, "tts_receive_timeout": int, "tts_retry": int,
    "asr_provider": str, "asr_api_key": str, "asr_model": str,
    "asr_language": str, "asr_local_model": str,
    "realtime_enabled": bool, "realtime_autospeak": bool, "realtime_lipsync": bool,
    "realtime_lipsync_gain": float, "realtime_bargein": bool,
    "realtime_vad_threshold": float, "realtime_vad_silence_ms": int,
    "realtime_max_record_ms": int, "realtime_speak_rewrite": bool,
    # ---- 其他 ----
    "enable_demo_mode": bool, "vidu_enabled_flag": bool,
    "ui_settings_password": str,
}

# 密钥类键：GET 时脱敏，PUT 时若收到脱敏占位符则保留原值不覆盖
SECRET_KEYS = {"ai_api_key", "github_token", "ui_settings_password", "vidu_api_key",
               "tts_api_key", "asr_api_key"}
_MASK = "****"


def apply_overrides(raw: dict) -> list[str]:
    """
    用运行时设置覆盖 env 初始值。raw 形如 {key: json_str | 原生值}。
    仅处理白名单内的键，保证配置面可控、不污染内部字段。
    返回实际生效的键名列表。
    """
    applied: list[str] = []
    for k, typ in RUNTIME_KEYS.items():
        if k not in raw:
            continue
        v = raw[k]
        # DB 里存的是 JSON 字符串，尝试解一层
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except Exception:
                pass  # 解不开就当原始字符串（如 api_key 明文）
        if v is None:
            continue
        try:
            if typ is bool:
                v = bool(v)
            elif typ is int:
                v = int(v)
            elif typ is float:
                v = float(v)
            elif typ is list and isinstance(v, str):
                v = _split_paths(v) if k == "fs_workdirs" else _json_list(v)
            elif typ is dict and isinstance(v, str):
                v = _json_dict(v)
        except (TypeError, ValueError):
            continue
        setattr(settings, k, v)
        applied.append(k)
    return applied


def mask_secret(val) -> str:
    """脱敏：仅显示末 4 位。"""
    s = "" if val is None else str(val)
    if not s:
        return ""
    return _MASK + s[-4:] if len(s) > 4 else _MASK


def _mask_profile(p: dict) -> dict:
    """多模型列表中的单个模型配置：api_key 脱敏。"""
    p = dict(p or {})
    if p.get("api_key"):
        p["api_key"] = mask_secret(p["api_key"])
    return p


def runtime_dict() -> dict:
    """当前生效的运行时设置（密钥脱敏），供前端设置页渲染。"""
    out: dict = {}
    for k in RUNTIME_KEYS:
        v = getattr(settings, k, None)
        if k in SECRET_KEYS:
            v = mask_secret(v) if v else ""
        if k == "ai_models":
            v = [_mask_profile(x) for x in (v or [])]
        out[k] = v
    # 附加只读派生信息，前端一次拿全
    out["_resolved"] = {
        "llm_enabled": settings.llm_enabled,
        "active_model": settings.resolve_scenario("chat").get("model", ""),
        "model_count": len(settings.ai_models or []),
        # 是否启用了设置中心密码门（密码本身不下发，只下发「有没有」）
        "password_gate": bool(settings.ui_settings_password),
    }
    return out


settings = Settings()

// 共享类型定义（与后端 schemas 对齐）

export type AgentState =
  | "IDLE"
  | "LISTENING"
  | "UNDERSTANDING"
  | "PLANNING"
  | "TOOL_CALLING"
  | "PROCESSING"
  | "RESPONDING"
  | "DONE"
  | "ERROR"
  | "RECOVERY";

export type AvatarAction =
  | "idle"
  | "greeting"
  | "listening"
  | "thinking"
  | "searching"
  | "working"
  | "completed"
  | "speaking"
  | "happy"
  | "confused"
  | "warning"
  | "error";

export interface ChatMessage {
  role: "user" | "assistant" | "system";
  content: string;
  /** 该条回复附带的工具调用结果（用于渲染来源卡片等） */
  sources?: SearchResult[];
  toolsUsed?: ToolCallView[];
}

export interface ToolCallView {
  tool: string;
  status: string;
  level?: number;
  result?: any;
  arguments?: Record<string, any>;
}

/** 联网搜索结果 */
export interface SearchResult {
  title: string;
  url: string;
  snippet?: string;
  summary?: string;
}

/** 待确认的高风险工具调用 */
export interface PendingConfirm {
  tool: string;
  level: number;
  message: string;
  arguments?: Record<string, any>;
  /** 触发确认的原始用户指令 */
  originalInput: string;
}

export interface WsEvent {
  type:
    | "state"
    | "tool"
    | "message"
    | "error"
    | "confirm"
    | "speech_plan"
    | "speech_segment"
    | "speech_end"
    | "speech_state"
    | "speech_probe"
    | "reminder"
    | "pong";
  state?: AgentState;
  action?: AvatarAction;
  name?: string;
  status?: string;
  level?: number;
  result?: any;
  role?: string;
  content?: string;
  error?: string;
  message?: string;
  arguments?: Record<string, any>;
  // ---- 语音链路 ----
  utterance_id?: string;
  index?: number;
  text?: string;
  audio_url?: string | null;
  mime?: string;
  duration_ms?: number;
  marks?: SpeechMark[];
  provider?: string;
  voice?: string;
  cached?: boolean;
  /** 是否为本轮播报的最后一段 */
  last?: boolean;
  reason?: string;
  played?: number;
  busy?: boolean;
  lipsync?: boolean;
  gain?: number;
  total?: number;
  segments?: { index: number; text: string }[];
  /** 自检结果（speech_probe） */
  ok?: boolean;
  bytes?: number;
  viseme_frames?: number;
  latency_ms?: number;
}

// ---------------------------------------------------------------- 实时语音

/** 一个字的发音口型（后端按韵母算好的） */
export interface VisemeFrame {
  char: string;
  pinyin?: string;
  final?: string;
  /** 开口度 0~1 */
  open: number;
  /** 展唇度 0~1（i / e 类） */
  wide: number;
  /** 圆唇度 0~1（u / o / ü 类） */
  round: number;
  /** false = 标点/空白，此时应闭嘴 */
  is_speech: boolean;
  offset_ms: number;
  duration_ms: number;
}

/** 一个词的发音时间轴（来自 edge-tts 的真实 WordBoundary） */
export interface SpeechMark {
  text: string;
  offset_ms: number;
  duration_ms: number;
  /** true = 时间轴是估算的（网关/浏览器分支拿不到真实时间轴） */
  estimated?: boolean;
  frames?: VisemeFrame[];
}

/** 一句待播报的语音 */
export interface SpeechSegment {
  utteranceId: string;
  index: number;
  text: string;
  audioUrl: string | null;
  mime: string;
  durationMs: number;
  marks: SpeechMark[];
  provider: string;
  voice?: string;
  cached?: boolean;
  error?: string | null;
  last?: boolean;
}

/** 当前口型状态（每帧采样一次） */
export interface MouthState {
  open: number;
  wide: number;
  round: number;
  /** 实时音频能量 0~1 */
  energy: number;
  /** 是否正在出声 */
  active: boolean;
}

/** 音色 */
export interface VoiceInfo {
  id: string;
  name: string;
  locale: string;
  gender: string;
  tags: string[];
}

/** 语音链路自检信息 */
export interface SpeechStatus {
  tts: {
    configured: string;
    active: string;
    voice: string;
    rate: string;
    pitch: string;
    volume: string;
    concurrency: number;
    cache: boolean;
    degraded: boolean;
    note: string;
  };
  asr: { provider: string; endpoint: string | null; model: string | null; note: string };
  realtime: {
    enabled: boolean;
    autospeak: boolean;
    lipsync: boolean;
    lipsync_gain: number;
    bargein: boolean;
    vad_threshold: number;
    vad_silence_ms: number;
    max_record_ms: number;
    speak_rewrite: boolean;
  };
  cache: { files: number; bytes: number; dir: string };
}

/** 语音自检结果 */
export interface SpeechProbeResult {
  ok: boolean;
  provider: string;
  voice: string;
  text: string;
  duration_ms: number;
  bytes: number;
  marks: number;
  viseme_frames: number;
  cached: boolean;
  audio_url: string | null;
  latency_ms: number;
  error?: string | null;
}


/** 文件系统条目 */
export interface FileEntry {
  name: string;
  path: string;
  type: "file" | "dir";
  ext?: string;
  size?: string;
  size_bytes?: number;
  modified?: string;
  match?: string;
  snippet?: string;
}

export interface FileListResult {
  path?: string;
  count?: number;
  dir_count?: number;
  file_count?: number;
  truncated?: boolean;
  items?: FileEntry[];
  error?: string;
  allowed_roots?: string[];
}

export interface FsRoots {
  roots: string[];
  allow_write: boolean;
  trash_only: boolean;
  max_entries: number;
}

/** 工具目录（按能力分组） */
export interface ToolGroup {
  label: string;
  hint: string;
  tools: { name: string; description: string; level: number }[];
}

// ---------------------------------------------------------------- 配置中心

/** 模型库中的一个档位 */
export interface ModelProfile {
  id: string;
  name: string;
  base_url: string;
  model: string;
  /** 后端返回时为脱敏值（****xxxx）；原样回传表示「未修改」 */
  api_key?: string;
  proxy?: string;
  user_agent?: string;
  tags?: string[];
  priority?: number;
}

/** 一个功能场景及其当前分配 */
export interface ScenarioRow {
  id: string;
  name: string;
  desc: string;
  /** 该功能的推荐默认档 */
  default: string;
  /** 用户在设置中心指派的模型库 id（空 = 走全局默认档） */
  assigned: string;
  /** 解析后实际会用的模型名 */
  resolved_model: string;
  /** 解析来源（模型库条目名） */
  resolved_from: string;
  /** 是否被单独指派（false = 与全局默认档一致） */
  dedicated: boolean;
  /** 指派了已不存在的模型库档位 → 实际会走全局默认档 */
  dangling: boolean;
}

/** 运行时设置全量（密钥已脱敏） */
export interface SystemSettings {
  // 模型接入
  ai_enabled: boolean;
  ai_base_url: string;
  ai_api_key: string;
  ai_model: string;
  ai_models: ModelProfile[];
  ai_active: string;
  scenario_models: Record<string, string>;
  ai_timeout: number;
  ai_proxy: string;
  ai_user_agent: string;
  ai_temperature: number;
  ai_max_tokens: number;
  // 工具与能力
  web_search_engine: string;
  web_search_count: number;
  web_search_summary: boolean;
  github_token: string;
  // 文件安全
  mcp_auto_approve: boolean;
  fs_workdirs: string[];
  fs_allow_write: boolean;
  fs_trash_only: boolean;
  fs_max_read_bytes: number;
  fs_max_entries: number;
  // 数字人
  avatar_default_outfit: string;
  avatar_default_scene: string;
  avatar_default_voice: string;
  avatar_motion: boolean;
  // 实时数字人 · 语音链路
  tts_provider: string;
  tts_api_key: string;
  tts_voice: string;
  tts_rate: string;
  tts_pitch: string;
  tts_volume: string;
  tts_model_gateway: string;
  tts_concurrency: number;
  tts_cache: boolean;
  tts_proxy: string;
  tts_connect_timeout: number;
  tts_receive_timeout: number;
  tts_retry: number;
  asr_provider: string;
  asr_api_key: string;
  asr_model: string;
  asr_language: string;
  asr_local_model: string;
  realtime_enabled: boolean;
  realtime_autospeak: boolean;
  realtime_lipsync: boolean;
  realtime_lipsync_gain: number;
  realtime_bargein: boolean;
  realtime_vad_threshold: number;
  realtime_vad_silence_ms: number;
  realtime_max_record_ms: number;
  realtime_speak_rewrite: boolean;
  // 其他
  enable_demo_mode: boolean;
  vidu_enabled_flag: boolean;
  ui_settings_password: string;
  /** 只读派生信息 */
  _resolved?: {
    llm_enabled: boolean;
    active_model: string;
    model_count: number;
    /** 是否启用了设置中心密码门 */
    password_gate: boolean;
  };
}

/** 网关连通性实测结果 */
export interface ProbeResult {
  ok: boolean;
  model: string;
  provider?: string;
  decision?: string;
  latency_ms: number;
  sample?: string;
  error?: string;
}

/** 按场景聚合的调用记账 */
export interface UsageRow {
  scenario: string;
  calls: number;
  ok: number;
  avg_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  model: string;
  provider: string;
}

export interface UsageSummary {
  total: number;
  by_scenario: UsageRow[];
  recent: {
    scenario: string;
    model: string;
    provider: string;
    ok: boolean;
    latency_ms: number;
    fallback_used: boolean;
    ts: string;
  }[];
}

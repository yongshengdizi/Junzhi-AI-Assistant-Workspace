// 后端通信封装：REST（chat/health/vidu/fs/tools） + WebSocket（实时状态）

import type {
  FileListResult,
  FsRoots,
  ProbeResult,
  ScenarioRow,
  SpeechProbeResult,
  SpeechStatus,
  SystemSettings,
  ToolGroup,
  UsageSummary,
  VoiceInfo,
} from "./types";

const API_BASE = import.meta.env.VITE_API_BASE || "";

async function getJSON<T>(path: string): Promise<T> {
  const r = await fetch(`${API_BASE}${path}`);
  return r.json() as Promise<T>;
}

export async function health() {
  return getJSON<{ demo_mode: boolean; vidu_enabled: boolean; llm_provider: string; vision_enabled: boolean }>(
    "/api/health"
  );
}

export async function chat(message: string, sessionId?: number, mode = "text", confirmTools = false) {
  const r = await fetch(`${API_BASE}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message,
      session_id: sessionId,
      mode,
      confirm_tools: confirmTools,
    }),
  });
  return r.json();
}

export async function createViduSession(user_id = 1, character = "default") {
  const r = await fetch(`${API_BASE}/api/vidu/session`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id, character }),
  });
  return r.json();
}

// ---------------------------------------------------------------- 文件系统（只读）

export async function fsRoots() {
  return getJSON<FsRoots>("/api/fs/roots");
}

export async function fsList(path?: string, recursive = false, depth = 2, limit = 300) {
  const qs = new URLSearchParams();
  if (path) qs.set("path", path);
  if (recursive) qs.set("recursive", "true");
  qs.set("depth", String(depth));
  qs.set("limit", String(limit));
  return getJSON<FileListResult>(`/api/fs/list?${qs.toString()}`);
}

export async function fsRead(path: string) {
  const qs = new URLSearchParams({ path });
  return getJSON<any>(`/api/fs/read?${qs.toString()}`);
}

export async function fsSearch(keyword: string, path?: string, content = false, limit = 50) {
  const qs = new URLSearchParams({ keyword, content: String(content), limit: String(limit) });
  if (path) qs.set("path", path);
  return getJSON<any>(`/api/fs/search?${qs.toString()}`);
}

// ---------------------------------------------------------------- 工具目录

export async function toolsCatalog() {
  const r = await getJSON<{ tools: any[]; catalog: ToolGroup[] }>("/api/tools");
  return r;
}

// ---------------------------------------------------------------- 配置中心

export async function getSettings() {
  return getJSON<SystemSettings>("/api/settings");
}

export async function saveSettings(patch: Partial<SystemSettings>) {
  const r = await fetch(`${API_BASE}/api/settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  return r.json() as Promise<{ ok: boolean; updated: string[]; settings: SystemSettings }>;
}

export async function unlockSettings(password: string) {
  const r = await fetch(`${API_BASE}/api/settings/unlock`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
  return r.json() as Promise<{ ok: boolean; gate: boolean }>;
}

/** 真实探测模型网关（发一次最小请求，返回真实上游与耗时） */
export async function probeGateway(body: { base_url?: string; model?: string; api_key?: string } = {}) {
  const r = await fetch(`${API_BASE}/api/settings/ai-probe`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json() as Promise<ProbeResult>;
}

/** 从网关拉取可用模型清单 */
export async function fetchGatewayModels(baseUrl?: string) {
  const qs = new URLSearchParams();
  if (baseUrl) qs.set("base_url", baseUrl);
  return getJSON<{ ok: boolean; count?: number; auto?: string[]; models?: string[]; error?: string }>(
    `/api/ai/models/fetch?${qs.toString()}`
  );
}

export async function getScenarios() {
  return getJSON<{ scenarios: ScenarioRow[]; presets: Record<string, string> }>("/api/scenarios");
}

export async function getUsage() {
  return getJSON<UsageSummary>("/api/usage/summary");
}

// ---------------------------------------------------------------- 实时语音

/** 绝对地址（<audio src> 需要绝对 URL，因为可能是直连后端 8077） */
export function audioUrl(path: string) {
  if (!path) return "";
  if (/^https?:/.test(path)) return path;
  return `${API_BASE}${path}`;
}

/** 可用音色清单（edge 分支为联网拉取的真实清单） */
export async function ttsVoices() {
  return getJSON<{ provider: string; voices: VoiceInfo[]; source: string; current: string }>(
    "/api/tts/voices"
  );
}

/** 合成一段文本为分段语音（含逐字口型时间轴） */
export async function ttsSpeak(body: {
  text: string;
  voice?: string;
  rate?: string;
  pitch?: string;
  volume?: string;
}) {
  const r = await fetch(`${API_BASE}/api/tts`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json();
}

/** 真实合成一次并回报耗时/字节/口型帧 —— 判断「这条链路到底通不通」的硬证据 */
export async function ttsProbe(body: { text?: string; voice?: string } = {}) {
  const r = await fetch(`${API_BASE}/api/tts/probe`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json() as Promise<SpeechProbeResult>;
}

/** 语音链路自检信息 */
export async function speechStatus() {
  return getJSON<SpeechStatus>("/api/speech/status");
}

/** 录音 → 文本（后端 ASR；浏览器内置识别则不走这里） */
export async function asrTranscribe(blob: Blob, language = "zh") {
  const fd = new FormData();
  fd.append("file", blob, "speech.webm");
  fd.append("language", language);
  const r = await fetch(`${API_BASE}/api/asr`, { method: "POST", body: fd });
  return r.json() as Promise<{
    ok: boolean;
    text: string;
    provider: string;
    latency_ms: number;
    error?: string | null;
  }>;
}

// ---------------------------------------------------------------- WebSocket

/**
 * WebSocket 实时通道。
 *
 * 地址解析策略：
 * - 若配置了 VITE_WS_BASE（开发环境在 .env.development 指向后端 8077），直接连后端；
 *   开发时 vite 的 ws 代理在部分版本下会握手中断，直连最稳。
 * - 否则用同源地址（生产由 Nginx 反代 /ws）。
 *
 * 具备断线自动重连与发送队列：网络抖动或后端重启后可自动恢复，消息不丢。
 */
export class AgentSocket {
  private ws: WebSocket | null = null;
  private queue: string[] = [];
  private retry = 0;
  private timer: number | null = null;
  private closedByUser = false;

  onEvent: (e: any) => void = () => {};
  onStatus: (s: "open" | "closed") => void = () => {};

  private url(): string {
    const base = (import.meta.env.VITE_WS_BASE as string | undefined) || "";
    if (base) return `${base.replace(/\/$/, "")}/ws`;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    return `${proto}://${location.host}/ws`;
  }

  connect() {
    this.closedByUser = false;
    this.ws = new WebSocket(this.url());

    this.ws.onopen = () => {
      this.retry = 0;
      this.onStatus("open");
      this.queue.forEach((m) => this.ws?.send(m));
      this.queue = [];
    };

    this.ws.onclose = () => {
      this.onStatus("closed");
      if (!this.closedByUser) this.scheduleReconnect();
    };

    this.ws.onerror = () => {
      this.onStatus("closed");
    };

    this.ws.onmessage = (ev) => {
      try {
        this.onEvent(JSON.parse(ev.data));
      } catch {
        /* ignore */
      }
    };
  }

  /** 指数退避重连，最大 8 秒 */
  private scheduleReconnect() {
    if (this.timer !== null) return;
    const delay = Math.min(800 * 2 ** this.retry, 8000);
    this.retry += 1;
    this.timer = window.setTimeout(() => {
      this.timer = null;
      this.connect();
    }, delay);
  }

  send(
    content: string,
    sessionId?: number,
    mode = "text",
    confirmed = false,
    resend = false,
    speak?: boolean
  ) {
    const payload = JSON.stringify({
      type: "message",
      content,
      session_id: sessionId,
      mode,
      confirmed,
      resend,
      // 显式指定本轮是否朗读；不传则由后端按「回复自动朗读」设置决定
      ...(speak === undefined ? {} : { speak }),
    });
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      this.queue.push(payload);
      if (!this.timer) this.scheduleReconnect();
      return;
    }
    this.ws.send(payload);
  }

  /** 发送任意协议消息（语音/打断等） */
  json(payload: Record<string, unknown>) {
    const raw = JSON.stringify(payload);
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      // 打断类消息过期即无意义，不入队；其余消息排队等重连
      if (payload.type === "interrupt" || payload.type === "stop_speech") return;
      this.queue.push(raw);
      if (!this.timer) this.scheduleReconnect();
      return;
    }
    this.ws.send(raw);
  }

  /** 打断：掐掉正在说的和正在想的，回到聆听态 */
  interrupt() {
    this.json({ type: "interrupt" });
  }

  /** 只朗读，不走 Agent */
  speak(content: string, voice?: string) {
    this.json({ type: "speak", content, ...(voice ? { voice } : {}) });
  }

  stopSpeech() {
    this.json({ type: "stop_speech" });
  }

  /** 语音链路自检（后端真合成一次） */
  probeSpeech(content?: string) {
    this.json({ type: "probe_speech", ...(content ? { content } : {}) });
  }

  get ready() {
    return this.ws?.readyState === WebSocket.OPEN;
  }

  close() {
    this.closedByUser = true;
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.ws?.close();
  }
}

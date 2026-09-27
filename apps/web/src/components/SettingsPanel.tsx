import { useCallback, useEffect, useMemo, useState } from "react";
import {
  audioUrl,
  fetchGatewayModels,
  getScenarios,
  getSettings,
  getUsage,
  probeGateway,
  saveSettings,
  speechStatus,
  ttsProbe,
  ttsSpeak,
  ttsVoices,
  unlockSettings,
} from "../api";
import { OUTFITS, SCENES } from "../lib/avatarAssets";
import type {
  ModelProfile,
  ProbeResult,
  ScenarioRow,
  SpeechProbeResult,
  SpeechStatus,
  SystemSettings,
  UsageSummary,
  VoiceInfo,
} from "../types";

interface Props {
  open: boolean;
  onClose: () => void;
  /** 保存成功后回调，供外层同步数字人默认值等实时表现 */
  onApplied?: (s: SystemSettings) => void;
}

type TabId = "model" | "registry" | "assign" | "ability" | "security" | "avatar" | "status";

const TABS: { id: TabId; label: string; hint: string }[] = [
  { id: "model", label: "模型接入", hint: "网关地址 / 密钥 / 默认档" },
  { id: "registry", label: "模型库", hint: "登记可分配的模型档位" },
  { id: "assign", label: "功能分配", hint: "按功能指定模型" },
  { id: "ability", label: "能力开关", hint: "搜索 / 外部工具" },
  { id: "security", label: "文件与安全", hint: "访问范围 / 授权策略" },
  { id: "avatar", label: "数字人", hint: "默认形象与动作" },
  { id: "status", label: "运行状态", hint: "调用记账与生效情况" },
];

const VOICES = [
  { id: "female-sweet", name: "甜美女声" },
  { id: "female-calm", name: "温柔女声" },
  { id: "male-magnetic", name: "磁性男声" },
  { id: "male-youth", name: "青年男声" },
];

/** 各 TTS 引擎的能力与代价（直接摆在界面上，省得用户自己猜为什么音质变了） */
const SPEECH_PROVIDER_HINT: Record<string, string> = {
  edge: "免费、中文自然，并且能拿到逐词时间轴 —— 数字人真口型就靠它。缺点是依赖 Edge 语音服务可达。",
  gateway: "走统一网关，能力强弱取决于网关侧配了哪个语音模型；需要一个可用的语音凭证。",
  browser: "完全不联网也能出声，但音色机械、语速僵硬，且拿不到时间轴（口型只能估算）。",
  mock: "彻底关闭语音；文字交互不受影响。",
};

/** 从 "+20%" / "-10%" / "0%" 里取出数字 */
function parsePct(v: string): number {
  const n = Number(String(v || "").replace(/[^0-9.+-]/g, ""));
  return Number.isFinite(n) ? n : 0;
}
/** 从 "+2Hz" 里取出数字 */
function parseHz(v: string): number {
  const n = Number(String(v || "").replace(/[^0-9.+-]/g, ""));
  return Number.isFinite(n) ? n : 0;
}

// ---------------------------------------------------------------- 基础控件

function Row({
  label,
  hint,
  children,
  wide,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
  wide?: boolean;
}) {
  return (
    <div className={`flex ${wide ? "flex-col gap-1.5" : "items-center gap-3"} py-2`}>
      <div className={wide ? "" : "w-40 shrink-0"}>
        <div className="text-[12px] text-white/80">{label}</div>
        {hint && <div className="text-[10px] text-white/40 mt-0.5 leading-snug">{hint}</div>}
      </div>
      <div className="flex-1 min-w-0">{children}</div>
    </div>
  );
}

function TextInput({
  value,
  onChange,
  placeholder,
  mono,
  type = "text",
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  mono?: boolean;
  type?: string;
}) {
  return (
    <input
      type={type}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      className={`w-full bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-[12px] text-white/90 outline-none focus:border-glow/60 placeholder:text-white/25 ${
        mono ? "font-mono" : ""
      }`}
    />
  );
}

function NumInput({
  value,
  onChange,
  min,
  max,
  step = 1,
}: {
  value: number;
  onChange: (v: number) => void;
  min?: number;
  max?: number;
  step?: number;
}) {
  return (
    <input
      type="number"
      value={value}
      min={min}
      max={max}
      step={step}
      onChange={(e) => onChange(Number(e.target.value))}
      className="w-32 bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-[12px] text-white/90 outline-none focus:border-glow/60"
    />
  );
}

function Switch({ value, onChange }: { value: boolean; onChange: (v: boolean) => void }) {
  return (
    <button
      type="button"
      onClick={() => onChange(!value)}
      className={`relative w-11 h-6 rounded-full transition ${value ? "bg-glow/70" : "bg-white/15"}`}
    >
      <span
        className={`absolute top-0.5 w-5 h-5 rounded-full bg-white transition-all ${
          value ? "left-[22px]" : "left-0.5"
        }`}
      />
    </button>
  );
}

function Select({
  value,
  onChange,
  options,
  placeholder,
}: {
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string }[];
  placeholder?: string;
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="w-full bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-[12px] text-white/90 outline-none focus:border-glow/60"
    >
      {placeholder !== undefined && <option value="">{placeholder}</option>}
      {options.map((o) => (
        <option key={o.value} value={o.value} className="bg-[#141821]">
          {o.label}
        </option>
      ))}
    </select>
  );
}

function Card({ children }: { children: React.ReactNode }) {
  return <div className="rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2">{children}</div>;
}

function Range({
  value,
  onChange,
  min,
  max,
  step = 1,
  format,
}: {
  value: number;
  onChange: (v: number) => void;
  min: number;
  max: number;
  step?: number;
  format?: (v: number) => string;
}) {
  return (
    <div className="flex items-center gap-3">
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="flex-1 accent-white/70 h-1.5"
      />
      <span className="w-14 text-right text-[11.5px] font-mono text-white/75">
        {format ? format(value) : value}
      </span>
    </div>
  );
}

function Btn({
  onClick,
  disabled,
  children,
  small,
  tone = "plain",
  title,
}: {
  onClick: () => void;
  disabled?: boolean;
  children: React.ReactNode;
  small?: boolean;
  tone?: "plain" | "ok" | "primary";
  title?: string;
}) {
  const cls =
    tone === "ok"
      ? "bg-emerald-500/25 hover:bg-emerald-500/40 text-emerald-100"
      : tone === "primary"
      ? "bg-glow text-white hover:brightness-110 shadow-glow"
      : "bg-white/10 hover:bg-white/20 text-white/80";
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title}
      className={`${small ? "px-2 py-1 text-[11px]" : "px-3 py-1.5 text-[12px]"} rounded-lg transition-colors disabled:opacity-50 ${cls}`}
    >
      {children}
    </button>
  );
}

/** 一行简短的「实测结果」，用于把自检结论摆在用户眼前 */
function InlineResult({ ok, lines }: { ok: boolean; lines: string[] }) {
  return (
    <div
      className={`rounded-lg border px-2.5 py-2 text-[11px] leading-relaxed ${
        ok
          ? "border-emerald-400/30 bg-emerald-400/[0.07] text-emerald-100/90"
          : "border-rose-400/30 bg-rose-400/[0.07] text-rose-100/90"
      }`}
    >
      <div className="flex items-center gap-1.5 mb-1">
        <span className={`w-1.5 h-1.5 rounded-full ${ok ? "bg-emerald-300" : "bg-rose-300"}`} />
        <span className="font-medium">{ok ? "自检通过" : "自检未通过"}</span>
      </div>
      {lines.map((l, i) => (
        <div key={i} className="text-white/70 font-mono break-all">
          {l}
        </div>
      ))}
    </div>
  );
}

function SectionTitle({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="mb-2 mt-4 first:mt-0">
      <div className="text-[12.5px] text-white/85 font-medium">{title}</div>
      {hint && <div className="text-[10.5px] text-white/40 mt-0.5 leading-relaxed">{hint}</div>}
    </div>
  );
}

// ---------------------------------------------------------------- 主组件

export default function SettingsPanel({ open, onClose, onApplied }: Props) {
  const [tab, setTab] = useState<TabId>("model");
  const [s, setS] = useState<SystemSettings | null>(null);
  const [scenarios, setScenarios] = useState<ScenarioRow[]>([]);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [dirty, setDirty] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<{ ok: boolean; text: string } | null>(null);
  const [probe, setProbe] = useState<ProbeResult | null>(null);
  const [probing, setProbing] = useState(false);
  const [gatewayModels, setGatewayModels] = useState<string[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);
  // 二级密码门
  const [locked, setLocked] = useState(false);
  const [pw, setPw] = useState("");
  const [unlocked, setUnlocked] = useState(false);
  // 实时数字人
  const [voiceOptions, setVoiceOptions] = useState<VoiceInfo[]>([]);
  const [voicesSource, setVoicesSource] = useState("");
  const [speechInfo, setSpeechInfo] = useState<SpeechStatus | null>(null);
  const [speechProbe, setSpeechProbe] = useState<SpeechProbeResult | null>(null);
  const [probingSpeech, setProbingSpeech] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [previewMsg, setPreviewMsg] = useState("");

  const reload = useCallback(async () => {
    const [st, sc, us] = await Promise.all([
      getSettings().catch(() => null),
      getScenarios().catch(() => ({ scenarios: [] as ScenarioRow[], presets: {} })),
      getUsage().catch(() => null),
    ]);
    if (st) {
      setS(st);
      // 有密码门且尚未通过 → 先锁住
      setLocked(!!st._resolved?.password_gate);
    }
    setScenarios(sc.scenarios || []);
    setUsage(us);
    setDirty(new Set());
  }, []);

  useEffect(() => {
    if (!open) return;
    setProbe(null);
    setSpeechProbe(null);
    setPreviewMsg("");
    setPw("");
    setUnlocked(false);
    reload();
    // 语音音色与链路状态只在打开面板时拉一次（音色清单来自 voice 服务，不必每次切页都请求）
    ttsVoices()
      .then((r) => {
        setVoiceOptions(r.voices || []);
        setVoicesSource(r.source || "");
      })
      .catch(() => setVoiceOptions([]));
    speechStatus()
      .then((r) => setSpeechInfo(r))
      .catch(() => setSpeechInfo(null));
  }, [open, reload]);

  const patch = useCallback((key: keyof SystemSettings, value: any) => {
    setS((prev) => (prev ? { ...prev, [key]: value } : prev));
    setDirty((d) => new Set(d).add(key as string));
  }, []);

  const flash = (ok: boolean, text: string) => {
    setToast({ ok, text });
    window.setTimeout(() => setToast(null), 3200);
  };

  /** 试听：用「表单里当前的值」合成一小句并直接放出来。
   *
   * 关键点：这里**不读后端已保存的配置**，而是把表单里改了一半的语速/音调原样发过去 ——
   * 用户调完滑块就能立刻听出区别，不用先保存再听，这是调音色时最影响效率的细节。
   */
  const previewVoice = async () => {
    if (!s || previewing) return;
    setPreviewing(true);
    setPreviewMsg("");
    try {
      const r = await ttsSpeak({
        text: "你好，我是君芷，很高兴见到你。",
        voice: s.tts_voice,
        rate: s.tts_rate,
        pitch: s.tts_pitch,
        volume: s.tts_volume,
      });
      const seg = r?.segments?.[0];
      if (!seg) {
        setPreviewMsg("合成失败：后端未返回音频");
        return;
      }
      if (seg.mime !== "audio/mpeg" || !r.audio_url) {
        // 后端降级到浏览器朗读：这里如实说明，而不是"点了没反应"
        setPreviewMsg(
          `当前引擎（${r.provider}）没有返回音频文件，已降级为浏览器朗读。${
            seg.error ? `原因：${seg.error}` : ""
          }`
        );
        const u = new SpeechSynthesisUtterance(seg.text);
        u.lang = "zh-CN";
        speechSynthesis.speak(u);
        return;
      }
      const a = new Audio(audioUrl(r.audio_url));
      await a.play();
      setPreviewMsg(
        `试听：${r.provider} / ${seg.voice} · ${seg.duration_ms}ms 音频` +
          (seg.cached ? " · 命中缓存" : "")
      );
    } catch (e: any) {
      setPreviewMsg(`试听失败：${e?.message || e}`);
    } finally {
      setPreviewing(false);
    }
  };

  /** 语音链路自检：真合成一次，把耗时/字节/口型帧数摆出来 */
  const probeSpeech = async () => {
    if (probingSpeech) return;
    setProbingSpeech(true);
    setSpeechProbe(null);
    try {
      const r = await ttsProbe({ voice: s?.tts_voice });
      setSpeechProbe(r);
    } catch (e: any) {
      setSpeechProbe({
        ok: false,
        provider: "—",
        voice: s?.tts_voice || "",
        text: "",
        duration_ms: 0,
        bytes: 0,
        marks: 0,
        viseme_frames: 0,
        cached: false,
        audio_url: null,
        latency_ms: 0,
        error: `请求失败：${e?.message || e}`,
      });
    } finally {
      setProbingSpeech(false);
      speechStatus().then(setSpeechInfo).catch(() => {});
    }
  };

  const doSave = async () => {
    if (!s || dirty.size === 0) return;
    setSaving(true);
    try {
      const payload: Record<string, any> = {};
      dirty.forEach((k) => {
        payload[k] = (s as any)[k];
      });
      const r = await saveSettings(payload as Partial<SystemSettings>);
      if (r.settings) setS(r.settings);
      setDirty(new Set());
      onApplied?.(r.settings);
      flash(true, `已保存并热更新：${r.updated.join("、") || "无"}`);
      reload();
    } catch (e: any) {
      flash(false, `保存失败：${e?.message || e}`);
    } finally {
      setSaving(false);
    }
  };

  const doProbe = async () => {
    if (!s) return;
    setProbing(true);
    setProbe(null);
    try {
      const r = await probeGateway({ base_url: s.ai_base_url, model: s.ai_model, api_key: s.ai_api_key });
      setProbe(r);
    } catch (e: any) {
      setProbe({ ok: false, model: s.ai_model, latency_ms: 0, error: String(e?.message || e) });
    } finally {
      setProbing(false);
    }
  };

  const doFetchModels = async () => {
    if (!s) return;
    setLoadingModels(true);
    try {
      const r = await fetchGatewayModels(s.ai_base_url);
      if (r.ok) {
        setGatewayModels(r.auto || r.models || []);
        flash(true, `已拉取 ${r.count} 个模型（其中自动档 ${(r.auto || []).length} 个）`);
      } else {
        flash(false, `拉取失败：${r.error}`);
      }
    } finally {
      setLoadingModels(false);
    }
  };

  /** 模型库编辑（增 / 改 / 删） */
  const setModels = (next: ModelProfile[]) => patch("ai_models", next);

  const updateModel = (idx: number, key: keyof ModelProfile, value: any) => {
    if (!s) return;
    const next = s.ai_models.map((m, i) => (i === idx ? { ...m, [key]: value } : m));
    setModels(next);
  };

  const addModel = () => {
    if (!s) return;
    const id = `model-${Date.now().toString(36).slice(-4)}`;
    setModels([
      ...s.ai_models,
      {
        id,
        name: "新模型档位",
        base_url: s.ai_base_url,
        model: s.ai_model,
        api_key: s.ai_api_key,
        proxy: "",
        user_agent: "",
        tags: [],
        priority: s.ai_models.length + 1,
      },
    ]);
  };

  const removeModel = (idx: number) => {
    if (!s) return;
    const dropped = s.ai_models[idx]?.id;
    setModels(s.ai_models.filter((_, i) => i !== idx));
    // 同步清理指向已删档位的场景分配，避免留下悬空引用
    if (dropped && s.scenario_models) {
      const sm = { ...s.scenario_models };
      let touched = false;
      for (const k of Object.keys(sm)) {
        if (sm[k] === dropped) {
          delete sm[k];
          touched = true;
        }
      }
      if (touched) patch("scenario_models", sm);
    }
  };

  const setScenario = (sid: string, mid: string) => {
    if (!s) return;
    const sm = { ...(s.scenario_models || {}) };
    if (!mid) delete sm[sid];
    else sm[sid] = mid;
    patch("scenario_models", sm);
  };

  const modelOptions = useMemo(
    () => (s?.ai_models || []).map((m) => ({ value: m.id, label: `${m.name}（${m.model}）` })),
    [s]
  );

  if (!open) return null;

  // ---- 二级密码门 ----
  if (locked && !unlocked) {
    return (
      <Shell onClose={onClose} title="设置已锁定" subtitle="请输入设置中心密码">
        <div className="max-w-sm mx-auto mt-10 space-y-3">
          <TextInput type="password" value={pw} onChange={setPw} placeholder="设置中心密码" />
          <div className="flex gap-2">
            <button
              onClick={async () => {
                const r = await unlockSettings(pw);
                if (r.ok) setUnlocked(true);
                else flash(false, "密码错误");
              }}
              className="flex-1 py-2 rounded-lg bg-glow/60 hover:bg-glow/80 text-[12px] text-white"
            >
              解锁
            </button>
            <button onClick={onClose} className="px-4 py-2 rounded-lg bg-white/10 hover:bg-white/20 text-[12px] text-white/80">
              取消
            </button>
          </div>
          {toast && <div className="text-[11px] text-rose-300">{toast.text}</div>}
        </div>
      </Shell>
    );
  }

  const dirtyN = dirty.size;

  return (
    <Shell
      onClose={onClose}
      title="系统设置"
      subtitle={
        s?._resolved?.llm_enabled
          ? `模型网关已启用 · 默认档 ${s._resolved.active_model} · 模型库 ${s._resolved.model_count} 个`
          : "当前为本地演示模式（未启用模型网关），功能仍可用但理解力有限"
      }
      footer={
        <div className="flex items-center justify-between w-full">
          <div className="text-[11px] text-white/45">
            {toast ? (
              <span className={toast.ok ? "text-emerald-300" : "text-rose-300"}>{toast.text}</span>
            ) : dirtyN > 0 ? (
              `有 ${dirtyN} 项未保存的修改`
            ) : (
              "改动保存后立即生效，无需重启服务"
            )}
          </div>
          <div className="flex gap-2">
            <button
              onClick={reload}
              disabled={saving}
              className="px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-[12px] text-white/80 disabled:opacity-50"
            >
              放弃修改
            </button>
            <button
              onClick={doSave}
              disabled={saving || dirtyN === 0}
              className="px-4 py-1.5 rounded-lg bg-glow/70 hover:bg-glow text-[12px] text-white disabled:opacity-40"
            >
              {saving ? "保存中…" : "保存并生效"}
            </button>
          </div>
        </div>
      }
    >
      <div className="flex h-full min-h-0">
        {/* 左侧导航 */}
        <nav className="w-36 shrink-0 border-r border-white/10 py-3 px-2 space-y-0.5">
          {TABS.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={`w-full text-left px-2.5 py-2 rounded-lg transition ${
                tab === t.id ? "bg-glow/30 text-white" : "text-white/60 hover:bg-white/[0.07]"
              }`}
            >
              <div className="text-[12px]">{t.label}</div>
              <div className="text-[10px] text-white/35 mt-0.5 leading-tight">{t.hint}</div>
            </button>
          ))}
        </nav>

        {/* 右侧内容 */}
        <div className="flex-1 min-w-0 overflow-y-auto scroll-thin px-5 py-4">
          {!s && <div className="text-[12px] text-white/40">加载中…</div>}

          {/* ============ 模型接入 ============ */}
          {s && tab === "model" && (
            <div>
              <SectionTitle
                title="统一模型网关"
                hint="本项目所有 AI 能力（对话、搜索归纳、文件理解、图像）统一走这里。改完点「测试连接」可实测是否真的能推理。"
              />
              <Card>
                <Row label="启用模型网关" hint="关闭后回退到本地规则引擎">
                  <Switch value={s.ai_enabled} onChange={(v) => patch("ai_enabled", v)} />
                </Row>
                <Row label="网关地址" hint="宿主进程用 127.0.0.1；容器内用 host.docker.internal">
                  <TextInput mono value={s.ai_base_url} onChange={(v) => patch("ai_base_url", v)} />
                </Row>
                <Row label="API Key" hint="保存在本机 .env / 数据库，不会下发到前端（此处显示末 4 位）">
                  <TextInput mono type="password" value={s.ai_api_key} onChange={(v) => patch("ai_api_key", v)} />
                </Row>
                <Row label="全局默认档" hint="未单独指派的功能都用这一档；建议用 auto/* 虚拟模型以保留上游自动转移">
                  <TextInput mono value={s.ai_model} onChange={(v) => patch("ai_model", v)} />
                </Row>
                <Row label="超时（秒）" hint="下限 120s：网关会为排队中的上游占住连接，过短会误判为故障">
                  <NumInput value={s.ai_timeout} onChange={(v) => patch("ai_timeout", v)} min={120} step={10} />
                </Row>
                <Row label="代理" hint="同机网关必须留空，配了会绕远">
                  <TextInput mono value={s.ai_proxy} onChange={(v) => patch("ai_proxy", v)} placeholder="留空即可" />
                </Row>
                <Row label="温度 / 最大输出" hint="温度越低越稳定；最大输出用于控制成本">
                  <div className="flex items-center gap-2">
                    <NumInput value={s.ai_temperature} onChange={(v) => patch("ai_temperature", v)} step={0.1} />
                    <NumInput value={s.ai_max_tokens} onChange={(v) => patch("ai_max_tokens", v)} step={256} />
                  </div>
                </Row>
                <Row label="默认档来源" hint="决定「未在模型库里登记的场景」用哪个档">
                  <Select
                    value={s.ai_active}
                    onChange={(v) => patch("ai_active", v)}
                    options={modelOptions}
                    placeholder="（使用上面的全局默认档）"
                  />
                </Row>
              </Card>

              <div className="flex items-center gap-2 mt-3">
                <button
                  onClick={doProbe}
                  disabled={probing}
                  className="px-3 py-1.5 rounded-lg bg-emerald-500/25 hover:bg-emerald-500/40 text-[12px] text-emerald-100 disabled:opacity-50"
                >
                  {probing ? "测试中…" : "测试连接"}
                </button>
                <button
                  onClick={doFetchModels}
                  disabled={loadingModels}
                  className="px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-[12px] text-white/80 disabled:opacity-50"
                >
                  {loadingModels ? "拉取中…" : "从网关拉取模型清单"}
                </button>
              </div>

              {probe && (
                <div
                  className={`mt-3 rounded-xl border px-4 py-3 text-[11.5px] leading-relaxed ${
                    probe.ok
                      ? "border-emerald-400/25 bg-emerald-500/10 text-emerald-100"
                      : "border-rose-400/25 bg-rose-500/10 text-rose-100"
                  }`}
                >
                  {probe.ok ? (
                    <>
                      <div className="font-medium">✓ 网关可用</div>
                      <div className="mt-1 text-white/70">
                        模型 <span className="font-mono">{probe.model}</span> · 真实上游{" "}
                        <span className="font-mono">{probe.provider || "（未回传，可能是非 OmniRoute 端点）"}</span> ·{" "}
                        {probe.latency_ms}ms
                      </div>
                      {probe.sample && (
                        <div className="mt-1 text-white/50">模型回复：{probe.sample}</div>
                      )}
                    </>
                  ) : (
                    <>
                      <div className="font-medium">✕ 网关不可用</div>
                      <div className="mt-1 text-white/70 break-all">{probe.error}</div>
                    </>
                  )}
                </div>
              )}

              {gatewayModels.length > 0 && (
                <div className="mt-3">
                  <div className="text-[11px] text-white/50 mb-1.5">
                    网关可用模型（点击自动档填入「全局默认档」）：
                  </div>
                  <div className="flex flex-wrap gap-1.5 max-h-32 overflow-y-auto scroll-thin">
                    {gatewayModels.slice(0, 60).map((m) => (
                      <button
                        key={m}
                        onClick={() => patch("ai_model", m)}
                        className={`text-[10.5px] font-mono px-2 py-1 rounded-md border transition ${
                          s.ai_model === m
                            ? "border-glow/60 bg-glow/25 text-white"
                            : "border-white/10 bg-white/[0.04] text-white/60 hover:bg-white/10"
                        }`}
                      >
                        {m}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* ============ 模型库 ============ */}
          {s && tab === "registry" && (
            <div>
              <SectionTitle
                title="模型库"
                hint="登记可被「功能分配」指派的档位。同一个网关可以按档位拆成多条（如推理档 / 视觉档 / 经济档），从而让不同功能用不同模型。"
              />
              <div className="space-y-2">
                {s.ai_models.map((m, i) => (
                  <div key={m.id} className="rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3">
                    <div className="flex items-center gap-2 mb-2">
                      <span className="text-[10.5px] font-mono text-white/45">{m.id}</span>
                      {s.ai_active === m.id && (
                        <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-glow/30 text-white/85">全局默认</span>
                      )}
                      <button
                        onClick={() => removeModel(i)}
                        className="ml-auto text-[11px] text-rose-300/80 hover:text-rose-200"
                      >
                        删除
                      </button>
                    </div>
                    <div className="grid grid-cols-2 gap-x-3">
                      <Row label="名称">
                        <TextInput value={m.name} onChange={(v) => updateModel(i, "name", v)} />
                      </Row>
                      <Row label="模型名">
                        <TextInput mono value={m.model} onChange={(v) => updateModel(i, "model", v)} />
                      </Row>
                      <Row label="网关地址">
                        <TextInput mono value={m.base_url} onChange={(v) => updateModel(i, "base_url", v)} />
                      </Row>
                      <Row label="API Key">
                        <TextInput
                          mono
                          type="password"
                          value={m.api_key || ""}
                          onChange={(v) => updateModel(i, "api_key", v)}
                          placeholder="留空则用全局 Key"
                        />
                      </Row>
                    </div>
                  </div>
                ))}
                <button
                  onClick={addModel}
                  className="w-full py-2 rounded-xl border border-dashed border-white/20 text-[12px] text-white/60 hover:bg-white/[0.05]"
                >
                  ＋ 新增模型档位
                </button>
              </div>
            </div>
          )}

          {/* ============ 功能分配 ============ */}
          {s && tab === "assign" && (
            <div>
              <SectionTitle
                title="按功能分配模型"
                hint="左边是系统的每个功能（真实的模型调用点），右边选它用哪一档。留空 = 跟随全局默认档。分配后可在「运行状态」看到每个功能实际打到了哪个模型。"
              />
              <div className="space-y-2">
                {scenarios.map((sc) => {
                  const dangling = sc.dangling;
                  return (
                    <div
                      key={sc.id}
                      className={`rounded-xl border px-4 py-3 ${
                        dangling ? "border-amber-400/40 bg-amber-500/[0.06]" : "border-white/10 bg-white/[0.03]"
                      }`}
                    >
                      <div className="flex items-center gap-2">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className="text-[12.5px] text-white/90">{sc.name}</span>
                            <span className="text-[10px] font-mono text-white/35">{sc.id}</span>
                            {dangling ? (
                              <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-amber-500/25 text-amber-100">
                                指派已失效
                              </span>
                            ) : sc.dedicated ? (
                              <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-glow/30 text-white/85">已指派</span>
                            ) : (
                              <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-white/10 text-white/50">
                                跟随默认
                              </span>
                            )}
                          </div>
                          <div className="text-[10.5px] text-white/40 mt-0.5">{sc.desc}</div>
                        </div>
                        <div className="w-64 shrink-0">
                          <Select
                            value={s.scenario_models?.[sc.id] || ""}
                            onChange={(v) => setScenario(sc.id, v)}
                            options={modelOptions}
                            placeholder="（跟随全局默认档）"
                          />
                        </div>
                      </div>
                      <div className="mt-1.5 text-[10.5px] text-white/45">
                        实际生效：<span className="font-mono text-white/70">{sc.resolved_model}</span>
                        {sc.resolved_from && <span className="text-white/35"> ← {sc.resolved_from}</span>}
                        <span className="text-white/30"> · 推荐 {sc.default}</span>
                        {dangling && (
                          <span className="text-amber-200/90">
                            {" "}
                            · 指派 id「{sc.assigned}」在模型库里已不存在，已自动兜底到全局默认档
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="mt-3 rounded-xl border border-white/10 bg-white/[0.02] px-4 py-3 text-[11px] text-white/50 leading-relaxed">
                <div className="text-white/70 mb-1">使用说明</div>
                · <b className="text-white/70 font-normal">留空</b>=跟随全局默认档；选择了档位则该功能走专用模型。
                <br />· 想给一个功能配多个兜底模型时，在「模型库」登记多条，然后在模型名的输入框里写成
                <span className="font-mono text-white/70"> id1,id2 </span>
                （逗号分隔，运行时会按轮循选主）。
                <br />· 任何功能在专用档不可用时都会自动兜底到全局默认档，所以配置缺失不会让服务中断。
              </div>
            </div>
          )}

          {/* ============ 能力开关 ============ */}
          {s && tab === "ability" && (
            <div>
              <SectionTitle title="联网搜索" hint="内置多引擎，无需任何 Key；auto 会按可用性自动降级" />
              <Card>
                <Row label="搜索引擎" hint="auto 优先 DuckDuckGo，失败自动切换">
                  <Select
                    value={s.web_search_engine}
                    onChange={(v) => patch("web_search_engine", v)}
                    options={[
                      { value: "auto", label: "自动（推荐）" },
                      { value: "ddg", label: "DuckDuckGo" },
                      { value: "bing", label: "Bing" },
                      { value: "baidu", label: "百度" },
                    ]}
                  />
                </Row>
                <Row label="返回条数">
                  <NumInput value={s.web_search_count} onChange={(v) => patch("web_search_count", v)} min={1} max={30} />
                </Row>
                <Row label="抓取正文摘要" hint="开启后会额外抓取前几条网页正文，用于生成更准确的归纳">
                  <Switch value={s.web_search_summary} onChange={(v) => patch("web_search_summary", v)} />
                </Row>
              </Card>

              <SectionTitle title="外部工具" />
              <Card>
                <Row label="GitHub Token" hint="可选，仅用于提高检索限额">
                  <TextInput mono type="password" value={s.github_token} onChange={(v) => patch("github_token", v)} />
                </Row>
              </Card>

              <SectionTitle title="运行模式" />
              <Card>
                <Row
                  label="本地演示模式"
                  hint="开启后即使配了网关也走本地规则引擎；关闭则优先真实模型，失败自动降级"
                >
                  <Switch value={s.enable_demo_mode} onChange={(v) => patch("enable_demo_mode", v)} />
                </Row>
              </Card>
            </div>
          )}

          {/* ============ 文件与安全 ============ */}
          {s && tab === "security" && (
            <div>
              <SectionTitle
                title="授权策略"
                hint="这三项直接决定君芷动你电脑时的分寸，默认值即推荐的安全基线"
              />
              <Card>
                <Row
                  label="跳过二次确认"
                  hint="⚠️ 开启后写入/移动/删除将不再询问你。生产环境请保持关闭"
                >
                  <Switch value={s.mcp_auto_approve} onChange={(v) => patch("mcp_auto_approve", v)} />
                </Row>
                <Row label="允许写入" hint="关闭后只能读，不能改任何文件">
                  <Switch value={s.fs_allow_write} onChange={(v) => patch("fs_allow_write", v)} />
                </Row>
                <Row label="删除只进回收站" hint="强烈建议保持开启；关闭后删除将不可还原">
                  <Switch value={s.fs_trash_only} onChange={(v) => patch("fs_trash_only", v)} />
                </Row>
              </Card>

              <SectionTitle
                title="访问范围"
                hint="留空 = 仅沙箱 data 目录 + 系统检测到的 桌面/文档/下载。系统目录与磁盘根目录始终不可访问。"
              />
              <Card>
                <Row label="目录白名单" wide hint="每行一个目录；支持 ; 或换行分隔">
                  <textarea
                    value={(s.fs_workdirs || []).join("\n")}
                    onChange={(e) =>
                      patch(
                        "fs_workdirs",
                        e.target.value
                          .split(/[\n;]/)
                          .map((x) => x.trim())
                          .filter(Boolean)
                      )
                    }
                    rows={3}
                    placeholder={"D:\\工作\nE:\\项目"}
                    className="w-full bg-white/5 border border-white/10 rounded-lg px-2.5 py-2 text-[12px] font-mono text-white/90 outline-none focus:border-glow/60 placeholder:text-white/25 resize-y"
                  />
                </Row>
                <Row label="单次读取上限（字节）">
                  <NumInput
                    value={s.fs_max_read_bytes}
                    onChange={(v) => patch("fs_max_read_bytes", v)}
                    step={10000}
                  />
                </Row>
                <Row label="单次列目录上限（条）">
                  <NumInput value={s.fs_max_entries} onChange={(v) => patch("fs_max_entries", v)} step={50} />
                </Row>
              </Card>

              <SectionTitle title="设置中心密码" hint="留空 = 不启用密码门；设置后进入本页需先输入密码" />
              <Card>
                <Row label="密码">
                  <TextInput
                    type="password"
                    value={s.ui_settings_password}
                    onChange={(v) => patch("ui_settings_password", v)}
                    placeholder="留空 = 不锁定"
                  />
                </Row>
              </Card>
            </div>
          )}

          {/* ============ 数字人 ============ */}
          {s && tab === "avatar" && (
            <div>
              <SectionTitle
                title="她怎么说话（实时语音合成）"
                hint="这一段决定数字人有没有「真声音」和她说话时嘴动不动。全部零成本，无需任何 API Key。"
              />
              <Card>
                <Row label="语音引擎" hint={SPEECH_PROVIDER_HINT[s.tts_provider] || ""}>
                  <Select
                    value={s.tts_provider}
                    onChange={(v) => patch("tts_provider", v)}
                    options={[
                      { value: "edge", label: "Edge 神经语音（推荐 · 免费 · 带逐词时间轴）" },
                      { value: "gateway", label: "统一网关 /v1/audio/speech（需网关配好语音模型）" },
                      { value: "browser", label: "浏览器内置朗读（无网络也能响，音质机械）" },
                      { value: "mock", label: "关闭语音合成" },
                    ]}
                  />
                </Row>
                <Row label="当前生效引擎">
                  <span className="text-[11.5px] text-white/75">
                    {speechInfo?.tts.active || s.tts_provider}
                    {speechInfo?.tts.degraded && (
                      <span className="ml-2 text-amber-300">
                        （已从「{speechInfo.tts.configured}」降级）
                      </span>
                    )}
                  </span>
                </Row>
                <Row label="音色" hint={`清单来源：${
                  voicesSource === "live" ? "联网拉取的真实音色" : voicesSource === "builtin" ? "内置清单（联网失败时的兜底）" : "加载中…"
                }`}>
                  <div className="flex items-center gap-2">
                    <div className="flex-1 min-w-0">
                      <Select
                        value={s.tts_voice}
                        onChange={(v) => patch("tts_voice", v)}
                        options={(voiceOptions.length
                          ? voiceOptions
                          : [{ id: s.tts_voice, name: s.tts_voice, locale: "", gender: "", tags: [] }]
                        ).map((v) => ({
                          value: v.id,
                          label: `${v.name}${v.locale ? ` · ${v.locale}` : ""}`,
                        }))}
                      />
                    </div>
                    <Btn onClick={previewVoice} disabled={previewing} small>
                      {previewing ? "合成中…" : "试听"}
                    </Btn>
                  </div>
                </Row>
                {previewMsg && (
                  <div className="text-[10.5px] text-white/45 mb-1">{previewMsg}</div>
                )}
                <Row label="语速" hint="edge 语法：+20% 更快、-10% 更慢">
                  <Range
                    value={parsePct(s.tts_rate)}
                    onChange={(v) => patch("tts_rate", `${v >= 0 ? "+" : ""}${v}%`)}
                    min={-50}
                    max={80}
                    step={5}
                    format={(v) => `${v > 0 ? "+" : ""}${v}%`}
                  />
                </Row>
                <Row label="音调">
                  <Range
                    value={parseHz(s.tts_pitch)}
                    onChange={(v) => patch("tts_pitch", `${v >= 0 ? "+" : ""}${v}Hz`)}
                    min={-20}
                    max={20}
                    step={2}
                    format={(v) => `${v > 0 ? "+" : ""}${v}Hz`}
                  />
                </Row>
                <Row label="音量">
                  <Range
                    value={parsePct(s.tts_volume)}
                    onChange={(v) => patch("tts_volume", `${v >= 0 ? "+" : ""}${v}%`)}
                    min={-50}
                    max={50}
                    step={5}
                    format={(v) => `${v > 0 ? "+" : ""}${v}%`}
                  />
                </Row>
                <Row label="并发合成数" hint="太低首句慢；太高容易被语音服务限流。3 是实测平衡点">
                  <NumInput value={s.tts_concurrency} onChange={(v) => patch("tts_concurrency", v)} min={1} max={8} />
                </Row>
                <Row label="合成缓存" hint="同一句话第二次说直接出音（0ms 合成），反复演示时差别很大">
                  <Switch value={s.tts_cache} onChange={(v) => patch("tts_cache", v)} />
                </Row>
                <Row
                  label="语音代理"
                  hint="edge 走 wss://speech.platform.bing.com，国内直连会抖动甚至超时。填本机代理可显著提速"
                >
                  <TextInput
                    value={s.tts_proxy}
                    onChange={(v) => patch("tts_proxy", v)}
                    placeholder="留空 = 直连；例如 http://127.0.0.1:7890"
                    mono
                  />
                </Row>
                <Row label="连接超时 / 接收超时 / 重试">
                  <div className="flex items-center gap-2">
                    <NumInput value={s.tts_connect_timeout} onChange={(v) => patch("tts_connect_timeout", v)} min={3} max={60} />
                    <NumInput value={s.tts_receive_timeout} onChange={(v) => patch("tts_receive_timeout", v)} min={5} max={120} />
                    <NumInput value={s.tts_retry} onChange={(v) => patch("tts_retry", v)} min={0} max={6} />
                  </div>
                </Row>
              </Card>

              <SectionTitle
                title="语音链路自检"
                hint="会真的合成一段话并回报耗时、字节数与口型帧数 —— 这是判断「到底通没通」的唯一硬证据"
              />
              <Card>
                <div className="flex items-center gap-2 py-2">
                  <Btn onClick={probeSpeech} disabled={probingSpeech}>
                    {probingSpeech ? "正在真实合成…" : "测试语音链路"}
                  </Btn>
                  {speechInfo && (
                    <span className="text-[10.5px] text-white/40">
                      已缓存 {speechInfo.cache.files} 段 / {(speechInfo.cache.bytes / 1024).toFixed(0)} KB
                    </span>
                  )}
                </div>
                {speechProbe && (
                  <div className="pb-2">
                    <InlineResult
                      ok={!!speechProbe.ok}
                      lines={[
                        `引擎=${speechProbe.provider} 音色=${speechProbe.voice}`,
                        `耗时=${speechProbe.latency_ms}ms 音频=${speechProbe.bytes}B 时长=${speechProbe.duration_ms}ms`,
                        `逐词时间轴=${speechProbe.marks} 段 · 逐字口型帧=${speechProbe.viseme_frames} 帧`,
                        speechProbe.cached ? "（命中缓存）" : "",
                        speechProbe.error ? `错误：${speechProbe.error}` : "",
                      ].filter(Boolean)}
                    />
                  </div>
                )}
              </Card>

              <SectionTitle title="她怎么听（语音识别）" hint="实时通话靠它把你的话转成文字" />
              <Card>
                <Row label="识别引擎" hint={s.asr_provider === "browser" ? "零依赖；但依赖能连上浏览器厂商的识别服务" : ""}>
                  <Select
                    value={s.asr_provider}
                    onChange={(v) => patch("asr_provider", v)}
                    options={[
                      { value: "browser", label: "浏览器内置识别（推荐 · 零依赖）" },
                      { value: "local", label: "本地模型 faster-whisper（离线，需另行 pip 安装）" },
                      { value: "gateway", label: "统一网关 /v1/audio/transcriptions" },
                      { value: "mock", label: "关闭语音识别" },
                    ]}
                  />
                </Row>
                <Row label="识别语言">
                  <TextInput value={s.asr_language} onChange={(v) => patch("asr_language", v)} placeholder="zh" />
                </Row>
                {s.asr_provider === "gateway" && (
                  <Row label="网关识别模型" hint="provider/model 格式，以网关的 transcription 注册表为准">
                    <TextInput value={s.asr_model} onChange={(v) => patch("asr_model", v)} mono />
                  </Row>
                )}
                {s.asr_provider === "local" && (
                  <Row label="本地模型规格" hint="tiny / base / small / medium；越大越准也越慢">
                    <TextInput value={s.asr_local_model} onChange={(v) => patch("asr_local_model", v)} mono />
                  </Row>
                )}
                <Row label="当前生效">
                  <span className="text-[11.5px] text-white/75">
                    {speechInfo?.asr.provider || s.asr_provider}
                    {speechInfo?.asr.note ? ` · ${speechInfo.asr.note}` : ""}
                  </span>
                </Row>
              </Card>

              <SectionTitle
                title="实时通话行为"
                hint="开启后数字人常听麦克风：你说话 → 自动断句 → 自动回复 → 自动朗读；插话可直接打断她"
              />
              <Card>
                <Row label="启用实时数字人" hint="总开关；关闭后只保留文字交互">
                  <Switch value={s.realtime_enabled} onChange={(v) => patch("realtime_enabled", v)} />
                </Row>
                <Row label="回复后自动朗读">
                  <Switch value={s.realtime_autospeak} onChange={(v) => patch("realtime_autospeak", v)} />
                </Row>
                <Row label="音频驱动口型" hint="关闭后只剩静态立绘（低配设备的省电选项）">
                  <Switch value={s.realtime_lipsync} onChange={(v) => patch("realtime_lipsync", v)} />
                </Row>
                <Row label="口型幅度" hint="张嘴的夸张程度，1.0 为贴合原图">
                  <Range
                    value={s.realtime_lipsync_gain}
                    onChange={(v) => patch("realtime_lipsync_gain", v)}
                    min={0.4}
                    max={2}
                    step={0.05}
                    format={(v) => `${v.toFixed(2)}×`}
                  />
                </Row>
                <Row label="允许插话打断" hint="她说的时候你开口，会立刻停下来听你">
                  <Switch value={s.realtime_bargein} onChange={(v) => patch("realtime_bargein", v)} />
                </Row>
                <Row label="麦克风灵敏度阈值" hint="环境嘈杂就调高；调太低会被风扇声触发">
                  <Range
                    value={s.realtime_vad_threshold}
                    onChange={(v) => patch("realtime_vad_threshold", v)}
                    min={0.04}
                    max={0.5}
                    step={0.01}
                    format={(v) => v.toFixed(2)}
                  />
                </Row>
                <Row label="静音判定时长" hint="停下多久算说完一句">
                  <Range
                    value={s.realtime_vad_silence_ms}
                    onChange={(v) => patch("realtime_vad_silence_ms", v)}
                    min={400}
                    max={3000}
                    step={100}
                    format={(v) => `${(v / 1000).toFixed(1)}s`}
                  />
                </Row>
                <Row label="单句录音上限" hint="防止环境噪音让一次录音永远不结束">
                  <Range
                    value={s.realtime_max_record_ms}
                    onChange={(v) => patch("realtime_max_record_ms", v)}
                    min={5000}
                    max={40000}
                    step={1000}
                    format={(v) => `${(v / 1000).toFixed(0)}s`}
                  />
                </Row>
                <Row
                  label="朗读前改写为口语稿"
                  hint="会多一次模型调用（占用「播报稿处理」功能的模型），换来更自然的朗读；默认关闭"
                >
                  <Switch
                    value={s.realtime_speak_rewrite}
                    onChange={(v) => patch("realtime_speak_rewrite", v)}
                  />
                </Row>
              </Card>

              <SectionTitle title="外形与动作" hint="作为系统默认值下发；用户在工作台仍可临时切换" />
              <Card>
                <Row label="默认服装">
                  <Select
                    value={s.avatar_default_outfit}
                    onChange={(v) => patch("avatar_default_outfit", v)}
                    options={OUTFITS.map((o) => ({
                      value: o.id,
                      label: o.ready ? o.name : `${o.name}（素材待补充）`,
                    }))}
                  />
                </Row>
                <Row label="默认场景">
                  <Select
                    value={s.avatar_default_scene}
                    onChange={(v) => patch("avatar_default_scene", v)}
                    options={SCENES.map((sc) => ({ value: sc.id, label: sc.name }))}
                  />
                </Row>
                <Row label="动态效果" hint="视差 / 呼吸 / 眨眼 / 口型的总开关，关闭可降低低配设备的 GPU 占用">
                  <Switch value={s.avatar_motion} onChange={(v) => patch("avatar_motion", v)} />
                </Row>
              </Card>

              <SectionTitle
                title="Vidu S2 实时数字人（付费，可选）"
                hint="本地引擎（上面这一整套）零成本即可用。若日后要上真正的视频级数字人，这里开启并填 Key 即可切换到 Vidu"
              />
              <Card>
                <Row label="启用 Vidu 实时数字人">
                  <Switch value={s.vidu_enabled_flag} onChange={(v) => patch("vidu_enabled_flag", v)} />
                </Row>
              </Card>
            </div>
          )}

          {/* ============ 运行状态 ============ */}
          {s && tab === "status" && (
            <div>
              <SectionTitle
                title="配置生效情况"
                hint="这里的每一项都是后端当前内存里真实生效的值，不是表单回显"
              />
              <Card>
                <Row label="模型网关">
                  <span className={s._resolved?.llm_enabled ? "text-emerald-300 text-[12px]" : "text-amber-300 text-[12px]"}>
                    {s._resolved?.llm_enabled ? "已启用" : "未启用（本地演示模式）"}
                  </span>
                </Row>
                <Row label="默认档实际模型">
                  <span className="font-mono text-[12px] text-white/80">{s._resolved?.active_model || "—"}</span>
                </Row>
                <Row label="模型库档位数">
                  <span className="text-[12px] text-white/80">{s._resolved?.model_count ?? 0}</span>
                </Row>
                <Row label="已指派功能数">
                  <span className="text-[12px] text-white/80">
                    {Object.keys(s.scenario_models || {}).length} / {scenarios.length}
                  </span>
                </Row>
              </Card>

              <SectionTitle
                title="调用记账（按功能）"
                hint="这是「功能分配是否真的生效」的硬证据：可以看到每个功能实际调用的是哪个模型、走的哪个真实上游"
              />
              <div className="rounded-xl border border-white/10 overflow-hidden">
                <table className="w-full text-[11.5px]">
                  <thead className="bg-white/[0.05] text-white/55">
                    <tr>
                      <th className="text-left px-3 py-2 font-normal">功能</th>
                      <th className="text-left px-3 py-2 font-normal">实际模型</th>
                      <th className="text-left px-3 py-2 font-normal">真实上游</th>
                      <th className="text-right px-3 py-2 font-normal">次数</th>
                      <th className="text-right px-3 py-2 font-normal">平均耗时</th>
                      <th className="text-right px-3 py-2 font-normal">Token</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(usage?.by_scenario || []).map((u) => {
                      const meta = scenarios.find((x) => x.id === u.scenario);
                      return (
                        <tr key={u.scenario} className="border-t border-white/[0.07]">
                          <td className="px-3 py-2">
                            <span className="text-white/85">{meta?.name || u.scenario}</span>
                            <span className="text-white/30 font-mono ml-1.5">{u.scenario}</span>
                          </td>
                          <td className="px-3 py-2 font-mono text-white/70">{u.model || "—"}</td>
                          <td className="px-3 py-2 font-mono text-white/70">{u.provider || "—"}</td>
                          <td className="px-3 py-2 text-right text-white/70">{u.calls}</td>
                          <td className="px-3 py-2 text-right text-white/70">{u.avg_ms}ms</td>
                          <td className="px-3 py-2 text-right text-white/50">
                            {u.prompt_tokens + u.completion_tokens}
                          </td>
                        </tr>
                      );
                    })}
                    {(usage?.by_scenario || []).length === 0 && (
                      <tr>
                        <td colSpan={6} className="px-3 py-4 text-center text-white/35">
                          暂无调用记录 —— 去工作台问一句话，这里就会出现该功能实际用的模型
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>

              {(usage?.recent || []).length > 0 && (
                <>
                  <SectionTitle title="最近调用" />
                  <div className="space-y-1">
                    {(usage?.recent || []).slice(0, 12).map((r, i) => (
                      <div
                        key={i}
                        className="flex items-center gap-2 text-[11px] px-3 py-1.5 rounded-lg bg-white/[0.03]"
                      >
                        <span className={r.ok ? "text-emerald-400" : "text-rose-400"}>{r.ok ? "●" : "●"}</span>
                        <span className="font-mono text-white/45 w-20">{r.scenario}</span>
                        <span className="font-mono text-white/70 flex-1 truncate">{r.model || "mock"}</span>
                        <span className="font-mono text-white/45">{r.provider || "本地"}</span>
                        <span className="text-white/40">{r.latency_ms}ms</span>
                        {r.fallback_used && (
                          <span className="text-[10px] px-1.5 rounded bg-amber-500/25 text-amber-100">降级</span>
                        )}
                      </div>
                    ))}
                  </div>
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </Shell>
  );
}

// ---------------------------------------------------------------- 外壳

function Shell({
  title,
  subtitle,
  children,
  footer,
  onClose,
}: {
  title: string;
  subtitle?: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
  onClose: () => void;
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 backdrop-blur-sm p-4"
      onClick={onClose}
    >
      <div
        className="fade-up glass rounded-2xl w-full max-w-4xl h-[86vh] overflow-hidden flex flex-col shadow-glass"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-5 py-3 border-b border-white/10 shrink-0">
          <div className="min-w-0">
            <div className="text-white/90 font-medium">{title}</div>
            {subtitle && <div className="text-[11px] text-white/45 mt-0.5 truncate">{subtitle}</div>}
          </div>
          <button onClick={onClose} className="text-white/50 hover:text-white/90 text-xl leading-none px-2">
            ✕
          </button>
        </div>

        <div className="flex-1 min-h-0">{children}</div>

        <div className="px-5 py-3 border-t border-white/10 shrink-0 flex items-center">{footer}</div>
      </div>
    </div>
  );
}

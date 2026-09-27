/**
 * 实时语音总线（SpeechBus）—— 数字人「说话」这一半的引擎。
 *
 * 它同时干三件事，因为这三件事必须共享同一个时钟才能对齐：
 *
 *   1. **播放**：按顺序播后端推来的语音分段，段与段之间预取，尽量不留缝。
 *   2. **分析**：用 Web Audio 的 AnalyserNode 对**正在播出的声音**做实时频谱/能量分析。
 *   3. **口型**：把「后端算好的逐字口型时间轴」和「实时音频能量」合成一个嘴部姿态。
 *
 * 为什么口型要两个来源相乘，而不是只用其中一个？
 *   - 只用音频能量 → 嘴会开合，但**形状是错的**（说「鱼」和说「啊」看起来一样）。
 *   - 只用文字时间轴 → 形状对，但**节奏是死的**（音量起伏、停顿、语气都没了）。
 *   两者相乘：形状来自"正在念哪个字"，幅度来自"实际有多响"。这才是真口型。
 *
 * 时间轴来源（重要）：
 *   provider=edge 时，后端给了 edge-tts 的真实 WordBoundary（逐词毫秒级），
 *   再由后端按韵母拆成逐字帧 —— 所以这里的 frames 是**真实数据**，不是估算。
 *   其它 provider 拿不到时间轴，后端会给出 estimated=true 的估算帧，此时会
 *   自动降低口型幅度，避免"看起来很假地乱动"。
 *
 * 线程模型：React 组件在 rAF 里调 sample()，直接写 DOM。
 * 不经过 setState，所以 60fps 下也不会触发重渲染。
 */

import type { MouthState, SpeechMark, SpeechSegment, VisemeFrame } from "../types";

interface FlatFrame extends VisemeFrame {
  t0: number;
  t1: number;
}

export interface SpeechBusEvents {
  /** 开始播一段新语音 */
  onSegment?: (seg: SpeechSegment) => void;
  /** 当前念到的字发生变化（用于字幕/卡拉OK） */
  onWord?: (char: string, text: string) => void;
  /** 出声状态变化 */
  onBusy?: (busy: boolean) => void;
  /** 播报全部结束 */
  onEnd?: () => void;
}

const IDLE: MouthState = { open: 0, wide: 0, round: 0, energy: 0, active: false };

export class SpeechBus {
  // ---- 音频图 ----
  private ctx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private gain: GainNode | null = null;
  private el: HTMLAudioElement | null = null;
  private timeBuf: Uint8Array | null = null;
  private freqBuf: Uint8Array | null = null;

  // ---- 播放队列 ----
  private queue: SpeechSegment[] = [];
  private current: SpeechSegment | null = null;
  private currentFrames: FlatFrame[] = [];
  private currentStart = 0; // performance.now()，浏览器 TTS 分支用
  private playing = false;
  private stopped = false;

  // ---- 平滑 ----
  private smooth: MouthState = { ...IDLE };
  private lastChar = "";

  // ---- 外部输入（麦克风电平，用于"聆听"时的口型反馈） ----
  micLevel = 0;
  micActive = false;

  // ---- 音量 ----
  volume = 1;
  muted = false;
  /** 口型增益（来自设置中心） */
  gainScale = 1;
  /** 口型总开关 */
  enabled = true;

  events: SpeechBusEvents = {};

  // ==================================================================
  // 初始化（必须在用户手势里调用一次，否则 AudioContext 会被浏览器挂起）
  // ==================================================================
  async init(): Promise<void> {
    if (this.ctx) {
      if (this.ctx.state === "suspended") await this.ctx.resume().catch(() => {});
      return;
    }
    const AC: typeof AudioContext =
      (window as any).AudioContext || (window as any).webkitAudioContext;
    if (!AC) return;

    const ctx = new AC();
    const el = new Audio();
    el.preload = "auto";
    // 同一元素只能被 createMediaElementSource 包装一次，所以全程复用它
    let source: MediaElementAudioSourceNode;
    try {
      source = ctx.createMediaElementSource(el);
    } catch {
      return;
    }
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    analyser.smoothingTimeConstant = 0.55;
    const gain = ctx.createGain();
    gain.gain.value = this.muted ? 0 : this.volume;

    source.connect(analyser);
    analyser.connect(gain);
    gain.connect(ctx.destination);

    this.ctx = ctx;
    this.el = el;
    this.analyser = analyser;
    this.gain = gain;
    this.timeBuf = new Uint8Array(analyser.fftSize);
    this.freqBuf = new Uint8Array(analyser.frequencyBinCount);
    if (ctx.state === "suspended") await ctx.resume().catch(() => {});
  }

  get ready() {
    return !!this.el;
  }

  setVolume(v: number, muted: boolean) {
    this.volume = v;
    this.muted = muted;
    if (this.gain && this.ctx) {
      this.gain.gain.setTargetAtTime(muted ? 0 : v, this.ctx.currentTime, 0.02);
    }
  }

  // ==================================================================
  // 队列
  // ==================================================================
  get busy() {
    return this.playing || this.queue.length > 0;
  }

  /** 收到一段语音（后端的 speech_segment 事件） */
  push(seg: SpeechSegment): void {
    if (!seg || !seg.text) return;
    // 去重：同一次播报的同一段只入队一次
    if (this.queue.some((s) => s.utteranceId === seg.utteranceId && s.index === seg.index)) return;
    if (this.current && this.current.utteranceId === seg.utteranceId && this.current.index === seg.index) return;

    this.queue.push(seg);
    this.queue.sort((a, b) =>
      a.utteranceId === b.utteranceId ? a.index - b.index : 0
    );
    this.prefetchNext();
    if (!this.playing) void this.playNext();
  }

  /** 预取下一段，让段间切换几乎无感（浏览器会缓存同 URL 的请求） */
  private prefetchNext(): void {
    const nxt = this.queue.find((s) => s.mime === "audio/mpeg" && s.audioUrl);
    if (!nxt?.audioUrl) return;
    try {
      const a = new Audio();
      a.preload = "auto";
      a.src = nxt.audioUrl;
    } catch {
      /* 预取失败不影响播放 */
    }
  }

  /** 打断：立刻停声并清空队列 */
  stop(): void {
    this.queue = [];
    this.stopped = true;
    try {
      this.el?.pause();
      if (this.el) this.el.currentTime = 0;
    } catch {
      /* ignore */
    }
    try {
      window.speechSynthesis?.cancel();
    } catch {
      /* ignore */
    }
    if (this.playing) {
      this.playing = false;
      this.events.onBusy?.(false);
    }
    this.current = null;
    this.currentFrames = [];
    this.smooth = { ...IDLE };
  }

  /** 重置 stopped 标志（下一次 push 前调用） */
  resumeAccepting(): void {
    this.stopped = false;
  }

  // ==================================================================
  // 播放
  // ==================================================================
  private async playNext(): Promise<void> {
    if (this.stopped) return;
    const seg = this.queue.shift();
    if (!seg) {
      this.playing = false;
      this.current = null;
      this.currentFrames = [];
      this.events.onBusy?.(false);
      this.events.onEnd?.();
      return;
    }

    this.current = seg;
    this.currentFrames = flatten(seg.marks);
    this.playing = true;
    this.events.onSegment?.(seg);
    this.events.onBusy?.(true);

    if (seg.mime === "audio/mpeg" && seg.audioUrl && this.el) {
      const el = this.el;
      el.onended = null;
      el.onerror = null;
      el.src = seg.audioUrl;
      el.playbackRate = 1;
      el.onended = () => {
        if (this.current !== seg) return;
        void this.playNext();
      };
      el.onerror = () => {
        // 单段音频取不到不应让整条播报卡死，跳过继续
        if (this.current !== seg) return;
        void this.playNext();
      };
      this.currentStart = performance.now();
      try {
        await this.init();
        await el.play();
      } catch {
        // 自动播放被拦截：等用户手势后由 App 重试；这里直接跳过，避免队列卡住
        void this.playNext();
      }
      return;
    }

    // ---- 浏览器本地朗读分支（没拿到音频，或 provider=browser）----
    this.currentStart = performance.now();
    const synth = window.speechSynthesis;
    const dur = Math.max(seg.durationMs || 0, 600);
    if (!synth) {
      window.setTimeout(() => {
        if (this.current === seg) void this.playNext();
      }, dur);
      return;
    }
    try {
      synth.cancel();
      const u = new SpeechSynthesisUtterance(seg.text.replace(/[#*`>]/g, ""));
      u.lang = "zh-CN";
      const zh = synth.getVoices().find((v) => v.lang?.toLowerCase().startsWith("zh"));
      if (zh) u.voice = zh;
      u.onend = () => {
        if (this.current === seg) void this.playNext();
      };
      u.onerror = () => {
        if (this.current === seg) void this.playNext();
      };
      synth.speak(u);
      // 兜底超时：speechSynthesis 的 onend 在部分环境下不触发
      window.setTimeout(() => {
        if (this.current === seg) void this.playNext();
      }, dur + 2500);
    } catch {
      void this.playNext();
    }
  }

  // ==================================================================
  // 实时采样（每帧一次，直接写 DOM）
  // ==================================================================
  private analyse(): { energy: number; bright: number } {
    const a = this.analyser;
    if (!a || !this.timeBuf || !this.freqBuf) return { energy: 0, bright: 0.5 };
    a.getByteTimeDomainData(this.timeBuf as any);
    let sum = 0;
    for (let i = 0; i < this.timeBuf.length; i++) {
      const v = (this.timeBuf[i] - 128) / 128;
      sum += v * v;
    }
    const rms = Math.sqrt(sum / this.timeBuf.length);
    // 语音的归一化 RMS 大致落在 0.01~0.18，映射到 0~1
    const energy = Math.max(0, Math.min(1, (rms - 0.006) / 0.12));

    a.getByteFrequencyData(this.freqBuf as any);
    const n = this.freqBuf.length;
    let lo = 0;
    let hi = 0;
    const third = Math.floor(n / 3);
    for (let i = 0; i < third; i++) lo += this.freqBuf[i];
    for (let i = 2 * third; i < n; i++) hi += this.freqBuf[i];
    const bright = hi + lo > 0 ? hi / (hi + lo) : 0.5;
    return { energy, bright };
  }

  /** 当前时间（毫秒，相对本段起点） */
  private elapsedMs(): number {
    if (this.current?.mime === "audio/mpeg" && this.el) {
      const t = this.el.currentTime;
      if (Number.isFinite(t) && t > 0) return t * 1000;
    }
    return performance.now() - this.currentStart;
  }

  private frameAt(tMs: number): FlatFrame | null {
    const fs = this.currentFrames;
    if (!fs.length) return null;
    let lo = 0;
    let hi = fs.length - 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const f = fs[mid];
      if (tMs < f.t0) hi = mid - 1;
      else if (tMs >= f.t1) lo = mid + 1;
      else return f;
    }
    // 落在间隙里（停顿）：取最近的后一帧的"闭嘴"含义，返回 null
    return null;
  }

  /**
   * 取当前嘴部姿态。**每帧调用**，内部做指数平滑。
   * 三种情形：她在说话 / 她在听（麦克风电平） / 静默。
   */
  sample(): MouthState {
    if (!this.enabled) {
      this.smooth = { ...IDLE };
      return this.smooth;
    }

    let target: MouthState;

    if (this.playing && this.current) {
      const t = this.elapsedMs();
      const f = this.frameAt(t);
      const { energy } = this.analyse();
      const est = this.current.marks[0]?.estimated;
      // 估算时间轴时压低幅度：形状不可信就不要演得太夸张
      const quality = est ? 0.62 : 1;
      if (f && f.is_speech) {
        // 形状来自"正在念哪个字"，幅度来自"实际有多响"
        const amp = Math.max(0.18, Math.min(1.25, 0.34 + energy * 1.25));
        target = {
          open: clamp01(f.open * amp * this.gainScale * quality),
          wide: clamp01(f.wide * (0.55 + energy * 0.55) * quality),
          round: clamp01(f.round * (0.6 + energy * 0.4) * quality),
          energy,
          active: true,
        };
      } else {
        // 停顿/标点：留一点自然的下颌微动，完全归零会显得像图片
        target = {
          open: clamp01(energy * 0.16 * this.gainScale),
          wide: 0,
          round: 0,
          energy,
          active: true,
        };
      }
    } else if (this.micActive) {
      // 聆听：轻微开合，给用户"她在听"的反馈
      target = {
        open: clamp01(this.micLevel * 0.3),
        wide: 0.08,
        round: 0,
        energy: this.micLevel,
        active: false,
      };
    } else {
      target = { ...IDLE };
    }

    // 起音快、收声慢：说话时嘴要跟得上，停下来要柔和，否则会抖
    const rate = target.open > this.smooth.open ? 0.55 : 0.3;
    this.smooth = {
      open: this.smooth.open + (target.open - this.smooth.open) * rate,
      wide: this.smooth.wide + (target.wide - this.smooth.wide) * 0.25,
      round: this.smooth.round + (target.round - this.smooth.round) * 0.25,
      energy: this.smooth.energy + (target.energy - this.smooth.energy) * 0.4,
      active: target.active,
    };

    // 字幕：当前念到的字变化时通知（低频事件，可以走 React）
    const cur = this.frameAt(this.elapsedMs());
    if (cur && cur.char !== this.lastChar) {
      this.lastChar = cur.char;
      if (this.current) this.events.onWord?.(cur.char, this.current.text);
    }

    return this.smooth;
  }
}

// ---------------------------------------------------------------------------
function flatten(marks: SpeechMark[]): FlatFrame[] {
  const out: FlatFrame[] = [];
  for (const m of marks) {
    for (const f of m.frames || []) {
      out.push({ ...f, t0: f.offset_ms, t1: f.offset_ms + Math.max(f.duration_ms, 1) });
    }
  }
  out.sort((a, b) => a.t0 - b.t0);
  return out;
}

function clamp01(v: number): number {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

/** 全局单例：全应用共享同一套音频管线与时钟 */
export const speechBus = new SpeechBus();

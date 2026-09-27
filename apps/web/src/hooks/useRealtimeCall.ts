/**
 * 实时通话（用麦克风和她对话）。
 *
 * 它解决的核心问题是**「不用手」**：开启后常听麦克风，你说话 → 自动断句 → 自动发问 →
 * 她的回复自动朗读；她说话时你插嘴会立刻把她打断（barge-in）。
 *
 * ── 为什么要有「回声自激」这一节 ──────────────────────────────
 * 扬声器放出来的声音会被麦克风收回去。如果不处理，她会"听到自己说话"，
 * 于是不停自我打断，通话根本没法用。这里的做法是：
 *   · 她出声期间 **关闭语音识别**（从源头断掉自激）
 *   · 但保留麦克风能量监测，且判定阈值抬高到 `vad * 2`，并要求持续 ~220ms
 *     —— 只有当"真的有人在说话"这种持续、高于环境的能量出现时才触发打断。
 *   · getUserMedia 打开 echoCancellation / noiseSuppression / autoGainControl，
 *     让浏览器先把扬声器的声音从麦克风信号里尽量消掉（第一道防线）。
 *
 * ── 识别通道 ──────────────────────────────────────────────
 * 优先用浏览器内置识别（连续识别 + 中间结果，延迟最低、零后端成本）；
 * 不可用或报错时退回「MediaRecorder 录音 → POST /api/asr」。
 * 两条路都不可用时明确报错，而不是静默无反应。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { asrTranscribe } from "../api";
import { speechBus } from "../lib/speech";

export type CallPhase = "off" | "listening" | "hearing" | "thinking" | "speaking";

export interface RealtimeOptions {
  /** VAD 阈值（0~1） */
  vadThreshold: number;
  /** 静音多久算说完 */
  silenceMs: number;
  /** 单句录音上限 */
  maxRecordMs: number;
  /** 是否允许插话打断 */
  bargein: boolean;
  /** 麦克风哑音 */
  muted: boolean;
  /** 用户说完一句后回调（已去空白） */
  onUtterance: (text: string) => void;
  /** 检测到插话打断 */
  onBargeIn?: () => void;
}

export interface RealtimeCall {
  active: boolean;
  phase: CallPhase;
  level: number;
  interim: string;
  error: string | null;
  engine: "web-speech" | "recorder" | "none";
  start: () => Promise<void>;
  stop: () => void;
  interrupt: () => void;
}

const PREROLL_MS = 250; // 说话判定前的确认窗口，滤掉瞬时爆音
const BARGE_MS = 220; // 插话判定的确认窗口

export function useRealtimeCall(opts: RealtimeOptions): RealtimeCall {
  const [active, setActive] = useState(false);
  const [phase, setPhase] = useState<CallPhase>("off");
  const [level, setLevel] = useState(0);
  const [interim, setInterim] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [engine, setEngine] = useState<"web-speech" | "recorder" | "none">("none");

  const optsRef = useRef(opts);
  optsRef.current = opts;

  const streamRef = useRef<MediaStream | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const bufRef = useRef<Uint8Array | null>(null);
  const rafRef = useRef(0);
  const recogRef = useRef<any>(null);
  const recRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const lastVoiceAt = useRef(0);
  const voiceSince = useRef(0);
  const bargeSince = useRef(0);
  const phaseRef = useRef<CallPhase>("off");
  const mutedRef = useRef(opts.muted);
  const activeRef = useRef(false);
  const interimRef = useRef("");

  useEffect(() => {
    mutedRef.current = opts.muted;
    if (streamRef.current) {
      streamRef.current.getAudioTracks().forEach((t) => (t.enabled = !opts.muted));
    }
  }, [opts.muted]);

  const setPhaseBoth = useCallback((p: CallPhase) => {
    phaseRef.current = p;
    setPhase(p);
  }, []);

  // ------------------------------------------------------------------
  // 语音识别（浏览器内置）
  // ------------------------------------------------------------------
  const startRecog = useCallback(() => {
    const SR = (window as any).webkitSpeechRecognition || (window as any).SpeechRecognition;
    if (!SR) return false;
    if (recogRef.current) return true;
    const r = new SR();
    r.lang = "zh-CN";
    r.continuous = true;
    r.interimResults = true;
    r.onresult = (ev: any) => {
      let finalText = "";
      let inter = "";
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const res = ev.results[i];
        if (res.isFinal) finalText += res[0].transcript;
        else inter += res[0].transcript;
      }
      if (inter) {
        interimRef.current = inter;
        setInterim(inter);
      }
      if (finalText.trim()) {
        interimRef.current = "";
        setInterim("");
        lastVoiceAt.current = performance.now();
        optsRef.current.onUtterance(finalText.replace(/\s+/g, "").trim());
      }
    };
    r.onerror = (ev: any) => {
      // no-speech / aborted 是正常现象（静音或主动 stop），不当作故障
      const err = ev?.error || "";
      if (err === "no-speech" || err === "aborted") return;
      if (err === "not-allowed" || err === "service-not-allowed") {
        setError("浏览器拒绝麦克风或识别服务；请检查权限，或改用「录音识别」通道");
      } else if (err === "network") {
        setError("浏览器识别服务不可达（网络受限）。可在设置里把 ASR 切到本地或网关通道。");
      }
      // 自动重启，保持连续识别
      recogRef.current = null;
      if (activeRef.current && !speechBus.busy) {
        window.setTimeout(() => {
          if (activeRef.current && !speechBus.busy) startRecog();
        }, 400);
      }
    };
    r.onend = () => {
      recogRef.current = null;
      // Chrome 的连续识别会在静默一段时间后自行结束，这里负责接上
      if (activeRef.current && !speechBus.busy) {
        window.setTimeout(() => {
          if (activeRef.current && !speechBus.busy && !recogRef.current) startRecog();
        }, 300);
      }
    };
    try {
      r.start();
      recogRef.current = r;
      setEngine("web-speech");
      return true;
    } catch {
      return false;
    }
  }, []);

  const stopRecog = useCallback(() => {
    const r = recogRef.current;
    recogRef.current = null;
    try {
      r?.stop();
    } catch {
      /* ignore */
    }
  }, []);

  // ------------------------------------------------------------------
  // 录音识别通道（浏览器识别不可用时的后备）
  // ------------------------------------------------------------------
  const beginRecorder = useCallback(() => {
    const stream = streamRef.current;
    if (!stream || recRef.current) return;
    try {
      const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : "";
      const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      chunksRef.current = [];
      rec.ondataavailable = (e) => e.data.size && chunksRef.current.push(e.data);
      rec.onstop = async () => {
        const blob = new Blob(chunksRef.current, { type: rec.mimeType || "audio/webm" });
        recRef.current = null;
        if (blob.size < 2000) return; // 太短，基本是噪音
        const r = await asrTranscribe(blob, "zh").catch(() => null);
        if (!r) {
          setError("后端语音识别请求失败");
          return;
        }
        if (!r.ok) {
          setError(r.error || "语音识别未返回内容");
          return;
        }
        setError(null);
        const t = r.text.replace(/\s+/g, "").trim();
        if (t) optsRef.current.onUtterance(t);
      };
      rec.start();
      recRef.current = rec;
      setEngine("recorder");
    } catch (e: any) {
      setError(`无法启动录音：${e?.message || e}`);
    }
  }, []);

  const endRecorder = useCallback(() => {
    const rec = recRef.current;
    if (rec && rec.state !== "inactive") rec.stop();
  }, []);

  // ------------------------------------------------------------------
  // 主循环：能量分析 → 断句 / 打断
  // ------------------------------------------------------------------
  const loop = useCallback(() => {
    const analyser = analyserRef.current;
    const buf = bufRef.current;
    if (!analyser || !buf) return;
    analyser.getByteTimeDomainData(buf as any);
    let sum = 0;
    for (let i = 0; i < buf.length; i++) {
      const v = (buf[i] - 128) / 128;
      sum += v * v;
    }
    const rms = Math.sqrt(sum / buf.length);
    const lv = Math.max(0, Math.min(1, (rms - 0.006) / 0.12));

    speechBus.micLevel = lv;
    speechBus.micActive = activeRef.current && !speechBus.busy;
    if (activeRef.current) setLevel(lv);

    const o = optsRef.current;
    const now = performance.now();
    const sheSpeaking = speechBus.busy;

    if (sheSpeaking) {
      // ---- 她说话时：只做插话检测（阈值抬高 + 需要持续）----
      if (o.bargein && !mutedRef.current && lv > o.vadThreshold * 2) {
        if (!bargeSince.current) bargeSince.current = now;
        else if (now - bargeSince.current > BARGE_MS) {
          bargeSince.current = 0;
          speechBus.stop();
          optsRef.current.onBargeIn?.();
        }
      } else {
        bargeSince.current = 0;
      }
      setPhaseBoth("speaking");
      rafRef.current = requestAnimationFrame(loop);
      return;
    }
    bargeSince.current = 0;

    if (mutedRef.current) {
      setPhaseBoth("listening");
      rafRef.current = requestAnimationFrame(loop);
      return;
    }

    // ---- 空闲：常规 VAD 断句 ----
    const speaking = lv > o.vadThreshold;
    if (speaking) {
      if (!voiceSince.current) voiceSince.current = now;
      lastVoiceAt.current = now;
      if (now - voiceSince.current > PREROLL_MS && phaseRef.current !== "hearing") {
        setPhaseBoth("hearing");
        // 浏览器识别通道自带端点检测，不需要我们录音；后备通道才需要
        if (!recogRef.current) beginRecorder();
      }
    } else {
      voiceSince.current = 0;
      if (phaseRef.current === "hearing" && now - lastVoiceAt.current > o.silenceMs) {
        setPhaseBoth("listening");
        endRecorder();
        interimRef.current = "";
        setInterim("");
      }
    }
    // 录音超时保护：环境噪音会让录音永远不会自然结束
    if (recRef.current && voiceSince.current && now - voiceSince.current > o.maxRecordMs) {
      endRecorder();
      setPhaseBoth("listening");
    }

    rafRef.current = requestAnimationFrame(loop);
  }, [beginRecorder, endRecorder, setPhaseBoth]);

  // ------------------------------------------------------------------
  const start = useCallback(async () => {
    if (activeRef.current) return;
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      streamRef.current = stream;
      stream.getAudioTracks().forEach((t) => (t.enabled = !mutedRef.current));

      const AC: typeof AudioContext =
        (window as any).AudioContext || (window as any).webkitAudioContext;
      const ctx = new AC();
      await ctx.resume().catch(() => {});
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      analyser.smoothingTimeConstant = 0.4;
      src.connect(analyser);
      ctxRef.current = ctx;
      analyserRef.current = analyser;
      bufRef.current = new Uint8Array(analyser.fftSize);

      activeRef.current = true;
      setActive(true);
      setPhaseBoth("listening");

      // 语音播放管线也要初始化（口型需要），同一手势内完成最稳
      await speechBus.init();

      if (!startRecog()) {
        setEngine("recorder");
        setError("浏览器内置识别不可用，已切到「录音 → 后端识别」通道");
      }
      rafRef.current = requestAnimationFrame(loop);
    } catch (e: any) {
      setError(`无法打开麦克风：${e?.name || e?.message || e}`);
      setActive(false);
      activeRef.current = false;
    }
  }, [loop, setPhaseBoth, startRecog]);

  const stop = useCallback(() => {
    activeRef.current = false;
    cancelAnimationFrame(rafRef.current);
    rafRef.current = 0;
    stopRecog();
    endRecorder();
    try {
      ctxRef.current?.close();
    } catch {
      /* ignore */
    }
    ctxRef.current = null;
    analyserRef.current = null;
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    speechBus.micActive = false;
    speechBus.micLevel = 0;
    interimRef.current = "";
    setInterim("");
    setLevel(0);
    setActive(false);
    setPhaseBoth("off");
  }, [endRecorder, setPhaseBoth, stopRecog]);

  const interrupt = useCallback(() => {
    speechBus.stop();
    lastVoiceAt.current = performance.now();
    if (activeRef.current) setPhaseBoth("listening");
  }, [setPhaseBoth]);

  useEffect(() => () => stop(), [stop]);

  return { active, phase, level, interim, error, engine, start, stop, interrupt };
}

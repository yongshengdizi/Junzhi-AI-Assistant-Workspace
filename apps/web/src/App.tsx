import { useCallback, useEffect, useRef, useState } from "react";
import AvatarPanel from "./components/AvatarPanel";
import AgentPanel from "./components/AgentPanel";
import FilePanel from "./components/FilePanel";
import Toolbar from "./components/Toolbar";
import WardrobePanel from "./components/WardrobePanel";
import ConfirmDialog from "./components/ConfirmDialog";
import ToolsModal from "./components/ToolsModal";
import SettingsPanel from "./components/SettingsPanel";
import { AgentSocket, audioUrl, createViduSession, getSettings, health, saveSettings, ttsVoices } from "./api";
import { speechBus } from "./lib/speech";
import { AvatarPlan, parseAvatarIntent } from "./lib/avatarIntent";
import { useRealtimeCall } from "./hooks/useRealtimeCall";
import {
  AgentState,
  AvatarAction,
  ChatMessage,
  PendingConfirm,
  SearchResult,
  SpeechSegment,
  SystemSettings,
  ToolCallView,
  VoiceInfo,
  WsEvent,
} from "./types";

/** 实时通话的默认参数（后端未返回设置时使用） */
const RT_DEFAULTS = {
  enabled: true,
  autospeak: true,
  lipsync: true,
  lipsync_gain: 1,
  bargein: true,
  vad_threshold: 0.16,
  vad_silence_ms: 1100,
  max_record_ms: 15000,
};

export default function App() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [state, setState] = useState<AgentState>("IDLE");
  const [action, setAction] = useState<AvatarAction>("greeting");
  const [tools, setTools] = useState<ToolCallView[]>([]);
  const [text, setText] = useState("");
  const [sessionId, setSessionId] = useState<number | undefined>();
  const [demo, setDemo] = useState(true);
  const [recording, setRecording] = useState(false);
  const [connected, setConnected] = useState(false);

  const [outfitId, setOutfitId] = useState("daily");
  const [sceneId, setSceneId] = useState("default");
  const [voiceId, setVoiceId] = useState("zh-CN-XiaoxiaoNeural");
  const [voiceList, setVoiceList] = useState<VoiceInfo[]>([]);
  const [muted, setMuted] = useState(false);
  const [cameraOn, setCameraOn] = useState(false);

  // 镜头与转身：既能被 UI 按钮驱动，也能被自然语言指令驱动（「拉远一点」「转个圈」）
  // 默认全景：视频通话式布局要「看到完整的她站在场景里」；
  // 特写（带口型）可随时说「拉近一点」或点 🔍 切换。
  const [viewMode, setViewMode] = useState<"closeup" | "full">("full");
  const [turnSeq, setTurnSeq] = useState(0);
  const [turnTimes, setTurnTimes] = useState(1);

  const [wardrobeOpen, setWardrobeOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [showFiles, setShowFiles] = useState(true);
  const [pending, setPending] = useState<PendingConfirm | null>(null);
  // 设置中心下发的系统设置（数字人默认值 + 实时语音参数）
  const [sys, setSys] = useState<SystemSettings | null>(null);
  // 正在念的内容（由后端逐词时间轴驱动）
  const [spoken, setSpoken] = useState<{ char: string; text: string }>({ char: "", text: "" });

  const socket = useRef<AgentSocket | null>(null);
  const recog = useRef<any>(null);
  // 本次消息收集到的搜索结果，用于挂到回复上
  const collectedSources = useRef<SearchResult[]>([]);
  // 正在等待用户确认的原始指令（确认后原样重发）
  const pendingInput = useRef<{ content: string; mode: string } | null>(null);
  // 最近一次收到的 utterance_id，用于过滤过期语音
  const liveUtterance = useRef<string>("");
  // 后端已说「音频全部送达」，但前端还可能在播 —— 等队列播空再收尾
  const pendingDone = useRef(false);

  const rt = sys
    ? {
        enabled: sys.realtime_enabled ?? RT_DEFAULTS.enabled,
        autospeak: sys.realtime_autospeak ?? RT_DEFAULTS.autospeak,
        lipsync: sys.realtime_lipsync ?? RT_DEFAULTS.lipsync,
        lipsync_gain: sys.realtime_lipsync_gain ?? RT_DEFAULTS.lipsync_gain,
        bargein: sys.realtime_bargein ?? RT_DEFAULTS.bargein,
        vad_threshold: sys.realtime_vad_threshold ?? RT_DEFAULTS.vad_threshold,
        vad_silence_ms: sys.realtime_vad_silence_ms ?? RT_DEFAULTS.vad_silence_ms,
        max_record_ms: sys.realtime_max_record_ms ?? RT_DEFAULTS.max_record_ms,
      }
    : RT_DEFAULTS;

  // ---------------------------------------------------------------- 形象指令
  /**
   * 执行解析出的形象指令。
   *
   * 为什么在前端本地落地、而不是等后端 LLM：
   *  她说「转个圈」，画面应当在下一帧就动；等一轮 LLM 往返 + TTS 才动就太迟了，
   *  而且形象控制不该消耗 token、也不该因为模型抽风而失效。
   *  后端仍会收到这条消息（好让君芷用语音回应「好呀」）；
   *  后端若也调用 avatar_control，效果与这里幂等，不会互相打架。
   */
  // 最近一次由「本地解析」落地的形象指令时间戳。
  // 用途：给后端回传的 avatar_control 去重 —— 同一句话会走两条通道
  //（前端即时落地 + 后端 LLM 调工具回传），不拦的话她会转两圈、换两次。
  // 只拦「本地刚刚已处理过」的情况；本地解析覆盖不到的说法仍可由后端触发。
  const lastLocalAvatarAt = useRef(0);

  const applyAvatarPlan = useCallback((plan: AvatarPlan) => {
    lastLocalAvatarAt.current = Date.now();
    if (plan.reset) {
      setOutfitId("daily");
      setSceneId("default");
      setViewMode("full"); // 与初始镜头一致：复位 = 回到「她站在房间里」的默认出镜
    }
    if (plan.outfitId) setOutfitId(plan.outfitId);
    // 换场景时一并切全景：半身立绘是不透明的、且铺满舞台，会把场景整个盖住，
    // 只有全身入镜才看得见「她所在的房间」（这是实测发现的问题）。
    if (plan.sceneId) {
      setSceneId(plan.sceneId);
      setViewMode("full");
    }
    if (plan.camera) setViewMode(plan.camera);
    if (plan.turns) {
      setTurnTimes(plan.turns);
      setTurnSeq((n) => n + 1); // 用序号触发 —— 连说两次才可能连转两次
      // ⚠️ 必须同步 App 侧的镜头状态。转身要在全景里才看得见，
      // 舞台内部会自行切全景；若这里不同步，App 的 viewMode 会停留在 closeup，
      // 之后用户说「拉近一点」时 setViewMode("closeup") 值没变、React 不重渲染，
      // 舞台就一直卡在全景 —— 这个 bug 是实测出来的。
      setViewMode("full");
    }
    if (plan.missing.length) {
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: `（${plan.missing.join("、")}还没有素材，先保留当前形象）` },
      ]);
    }
  }, []);

  /** 换场景的统一入口。场景切换总是伴随切到全景 —— 否则场景会被半身立绘盖住，
   *  「人物就出现在卧房」这件事根本看不见。 */
  const changeScene = useCallback((id: string) => {
    setSceneId(id);
    setViewMode("full");
  }, []);

  // ---------------------------------------------------------------- 发送
  const send = useCallback(
    (
      content: string,
      mode = "text",
      opts: { silent?: boolean; confirmed?: boolean; resend?: boolean } = {}
    ) => {
      const c = content.trim();
      if (!c) return;
      if (!opts.silent) {
        setMessages((prev) => [...prev, { role: "user", content: c }]);
      }
      // 形象指令在本地立即落地（不等后端），后端只负责用语音回应
      const plan = parseAvatarIntent(c);
      if (plan) applyAvatarPlan(plan);
      setTools([]);
      collectedSources.current = [];
      setState("UNDERSTANDING");
      setAction("thinking");
      pendingInput.current = { content: c, mode };
      socket.current?.send(c, sessionId, mode, opts.confirmed ?? false, opts.resend ?? false);
      setText("");
    },
    [sessionId, applyAvatarPlan]
  );

  // ---------------------------------------------------------------- 实时通话
  const call = useRealtimeCall({
    vadThreshold: rt.vad_threshold,
    silenceMs: rt.vad_silence_ms,
    maxRecordMs: rt.max_record_ms,
    bargein: rt.bargein,
    muted,
    onUtterance: (t) => {
      if (!rt.enabled) return;
      send(t, "voice");
    },
    onBargeIn: () => {
      // 她正在说话时检测到插话：先掐掉本地播放，再让后端停止合成
      socket.current?.interrupt();
      setAction("listening");
      setState("LISTENING");
    },
  });

  // ---------------------------------------------------------------- 事件
  const handleEvent = useCallback(
    (e: WsEvent) => {
      switch (e.type) {
        case "state":
          if (e.state) setState(e.state);
          if (e.action) setAction(e.action);
          break;

        case "tool":
          // 后端也能主动控制形象（用于「换身正式点的」这类需要理解语义、关键词命中不了的说法）。
          // 后端只回传意图 (action, target)，真正执行仍在前端 —— 而且刻意复用**同一个**解析器，
          // 避免前后端各维护一份「服装名 → 服装 id」的映射（那种重复迟早会对不上）。
          if (e.name === "avatar_control" && e.result?.action) {
            // 同一句话若刚刚已由本地解析落地，就忽略后端这次回传（否则会重复执行）
            if (Date.now() - lastLocalAvatarAt.current > 5000) {
              const r = e.result as { action?: string; target?: string };
              const utter =
                r.action === "outfit"
                  ? `换${r.target ?? ""}`
                  : r.action === "scene"
                  ? `去${r.target ?? ""}`
                  : r.action === "turn"
                  ? "转个圈"
                  : r.action === "camera"
                  ? r.target === "full"
                    ? "拉远一点"
                    : "拉近一点"
                  : r.action === "reset"
                  ? "变回原样"
                  : "";
              const p = utter ? parseAvatarIntent(utter) : null;
              if (p) applyAvatarPlan(p);
            }
          }
          if (e.name && e.status && e.result?.results) {
            collectedSources.current = [
              ...collectedSources.current,
              ...(e.result.results as SearchResult[]),
            ].slice(0, 10);
          }
          if (e.name) {
            setTools((prev) => {
              const next = [...prev];
              const idx = next.findIndex((t) => t.tool === e.name && t.status !== "success");
              const item: ToolCallView = {
                tool: e.name!,
                status: e.status || "running",
                result: e.result,
                level: e.level,
              };
              if (idx >= 0) next[idx] = item;
              else next.push(item);
              return next;
            });
          }
          break;

        case "confirm":
          if (e.name) {
            setPending({
              tool: e.name,
              level: e.level ?? 2,
              message: e.message || "",
              arguments: e.arguments,
              originalInput: pendingInput.current?.content || "",
            });
            setAction("warning");
          }
          break;

        case "message":
          if (e.role === "assistant" && e.content) {
            const sources = collectedSources.current;
            collectedSources.current = [];
            setMessages((prev) => [...prev, { role: "assistant", content: e.content!, sources }]);
            setTools([]);
            // 语音由后端的 speech_* 事件驱动；这里不本地朗读，避免双重出声
          }
          break;

        // ---------------- 定时提醒（后端到点主动推） ----------------
        case "reminder":
          if (e.content) {
            setMessages((prev) => [...prev, { role: "assistant", content: `⏰ ${e.content}` }]);
            // 语音播报由后端紧接着的 speech_* 事件驱动，这里先把状态与表情切到「说话」
            setAction("speaking");
            setState("RESPONDING");
          }
          break;

        // ---------------- 实时语音 ----------------
        case "speech_plan":
          liveUtterance.current = e.utterance_id || "";
          speechBus.resumeAccepting();
          setAction("speaking");
          setState("RESPONDING");
          setSpoken({ char: "", text: "" });
          break;

        case "speech_segment":
          if (!e.utterance_id || e.utterance_id === liveUtterance.current) {
            speechBus.push({
              utteranceId: e.utterance_id || "u",
              index: e.index ?? 0,
              text: e.text || "",
              audioUrl: e.audio_url ? audioUrl(e.audio_url) : null,
              mime: e.mime || "audio/mpeg",
              durationMs: e.duration_ms || 0,
              marks: e.marks || [],
              provider: e.provider || "",
              voice: e.voice,
              cached: e.cached,
              error: e.error ?? null,
              last: !!e.last,
            } as SpeechSegment);
          }
          break;

        case "speech_end":
          if (!e.utterance_id || e.utterance_id === liveUtterance.current) {
            if (e.reason === "interrupted") {
              // 真打断：立刻停声并清队列，回到聆听态
              pendingDone.current = false;
              speechBus.stop();
              setAction("listening");
            } else if (e.reason === "error" || e.reason === "rejected") {
              pendingDone.current = false;
              speechBus.stop();
              setAction("error");
            } else {
              // ⚠️ reason=done 的语义是「音频已全部送达 socket」，**不是**「已播完」。
              // 后端把音频推完就发 done，此时前端可能才播到第 1 段 ——
              // 所以这里绝对不能调 stop()，否则会把还没播的内容直接掐断。
              // 真正的「说完了」由 speechBus 队列播空 → onBusy(false) 决定。
              pendingDone.current = speechBus.busy;
              if (!pendingDone.current) {
                setAction("happy");
                window.setTimeout(
                  () => setAction((a) => (a === "happy" ? "idle" : a)),
                  1800
                );
              }
            }
          }
          break;

        case "speech_state":
          if (e.busy) setAction("speaking");
          break;

        case "error":
          setAction("error");
          if (e.message) {
            setMessages((prev) => [...prev, { role: "assistant", content: `⚠️ ${e.message}` }]);
          }
          break;
      }
    },
    []
  );

  // ---------------------------------------------------------------- 初始化
  useEffect(() => {
    const s = new AgentSocket();
    s.onEvent = handleEvent;
    s.onStatus = (st) => setConnected(st === "open");
    s.connect();
    socket.current = s;

    health().then((h) => setDemo(h.demo_mode)).catch(() => {});
    createViduSession(1, "君芷")
      .then((r) => setSessionId(r.session_id))
      .catch(() => {});
    getSettings().then((st) => applySystemDefaults(st)).catch(() => {});
    ttsVoices()
      .then((r) => setVoiceList(r.voices || []))
      .catch(() => {});

    // 首次用户手势里初始化音频管线：浏览器的自动播放策略要求必须有手势，
    // 否则 AudioContext 会停在 suspended，她的声音出不来（这是最常见的"没声音"原因）。
    const unlock = () => {
      void speechBus.init();
    };
    window.addEventListener("pointerdown", unlock, { once: true });
    window.addEventListener("keydown", unlock, { once: true });

    const idleTimer = setTimeout(() => setAction("idle"), 3500);
    return () => {
      s.close();
      clearTimeout(idleTimer);
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("keydown", unlock);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 语音播放总线的事件 → 驱动舞台表情与字幕
  useEffect(() => {
    speechBus.events.onWord = (char, txt) => setSpoken({ char, text: txt });
    speechBus.events.onBusy = (busy) => {
      if (busy) {
        setAction("speaking");
      } else if (pendingDone.current) {
        // 后端早已说完（sent done），现在队列也播空了 —— 这才是真正「说完了」的时刻
        pendingDone.current = false;
        setAction("happy");
        window.setTimeout(() => setAction((a) => (a === "happy" ? "idle" : a)), 1800);
      }
    };
    return () => {
      speechBus.events.onWord = undefined;
      speechBus.events.onBusy = undefined;
    };
  }, []);

  // 音量 / 静音 / 口型增益同步到播放总线
  useEffect(() => {
    speechBus.setVolume(1, muted);
  }, [muted]);
  useEffect(() => {
    speechBus.gainScale = rt.lipsync_gain;
    speechBus.enabled = rt.lipsync && (sys?.avatar_motion ?? true);
  }, [rt.lipsync_gain, rt.lipsync, sys?.avatar_motion]);

  /** 把「系统设置」里的数字人默认值下发到工作台表现层。
   *
   * 首次加载与「保存并生效」都会调用 —— 设置面板里刚改完就能立刻看到效果。
   */
  function applySystemDefaults(st: SystemSettings) {
    setSys(st);
    if (st.avatar_default_outfit) setOutfitId(st.avatar_default_outfit);
    if (st.avatar_default_scene) setSceneId(st.avatar_default_scene);
    if (st.tts_voice) setVoiceId(st.tts_voice);
  }

  /** 切换音色：本机立即生效，同时写回系统设置（下次打开还是它） */
  function changeVoice(id: string) {
    setVoiceId(id);
    if (!id) return;
    saveSettings({ tts_voice: id } as Partial<SystemSettings>).catch(() => {});
  }

  /** 用户点了「允许执行」：带 confirmed 标记重发原指令 */
  function allowConfirm() {
    const p = pending;
    setPending(null);
    if (!p) return;
    const src = p.originalInput || pendingInput.current?.content || "";
    if (!src) return;
    send(src, pendingInput.current?.mode || "text", {
      silent: true,
      confirmed: true,
      resend: true,
    });
  }

  function denyConfirm() {
    setPending(null);
    setAction("idle");
    setMessages((prev) => [
      ...prev,
      { role: "assistant", content: "好的，已取消该操作。你可以换一种方式告诉我，或者修改要操作的路径。" },
    ]);
  }

  // 单次语音输入（浏览器本地 ASR，点一次说一句）
  function toggleVoice() {
    const SR = (window as any).webkitSpeechRecognition || (window as any).SpeechRecognition;
    if (!SR) {
      alert("当前浏览器不支持语音识别，建议使用 Chrome 或 Edge。");
      return;
    }
    if (recording) {
      recog.current?.stop();
      setRecording(false);
      setAction("idle");
      return;
    }
    void speechBus.init();
    const r = new SR();
    r.lang = "zh-CN";
    r.interimResults = false;
    r.onresult = (ev: any) => {
      setRecording(false);
      send(ev.results[0][0].transcript, "voice");
    };
    r.onend = () => {
      setRecording(false);
      setAction("idle");
    };
    r.onerror = () => {
      setRecording(false);
      setAction("confused");
    };
    recog.current = r;
    r.start();
    setRecording(true);
    setAction("listening");
  }

  function pickImage() {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.accept = "image/*";
    inp.onchange = () => {
      if (inp.files?.[0]) {
        send(`我上传了一张图片：${inp.files[0].name}，请帮我分析这张图的内容。`, "image");
      }
    };
    inp.click();
  }

  function pickFile() {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.onchange = () => {
      if (inp.files?.[0]) {
        send(`我上传了一个文件：${inp.files[0].name}，请帮我看看它的内容。`, "file");
      }
    };
    inp.click();
  }

  const asrNote = !rt.enabled
    ? "实时语音已在设置中关闭（设置 → 数字人 → 实时通话）"
    : call.engine === "web-speech"
    ? "识别通道：浏览器内置；她出声时会自动关闭识别以避免自我打断"
    : undefined;

  return (
    <div className="h-full flex flex-col p-3 gap-2.5">
      {/* 顶栏 */}
      <header className="flex items-center justify-between px-4 py-2 glass rounded-2xl shadow-glass shrink-0">
        <div className="flex items-center gap-2.5">
          <div className="w-6 h-6 rounded-md overflow-hidden border border-white/20">
            <img src="/avatar/junzhi.jpg" alt="" className="w-full h-full object-cover object-top" />
          </div>
          <div className="font-semibold tracking-wide text-[15px]">
            君芷 <span className="text-white/40 text-[11px] font-normal">AI 助手工作台</span>
          </div>
        </div>
        <div className="flex items-center gap-3 text-[11px] text-white/55">
          <span className="flex items-center gap-1.5">
            <span
              className={`w-1.5 h-1.5 rounded-full ${connected ? "bg-emerald-400" : "bg-rose-400"}`}
            />
            {connected ? "已连接" : "连接中"}
          </span>
          <span className="text-white/30">|</span>
          <span className={`${demo ? "text-amber-300/80" : "text-emerald-300/80"}`}>
            {demo ? "本地演示模式" : "实时模式"}
          </span>
          <button
            onClick={() => setShowFiles((v) => !v)}
            className="px-2 py-0.5 rounded-full bg-white/8 hover:bg-white/15 transition-colors"
            title="显示/隐藏文件面板"
          >
            {showFiles ? "隐藏文件" : "文件面板"}
          </button>
          <button
            onClick={() => setWardrobeOpen(true)}
            className="px-2 py-0.5 rounded-full bg-white/8 hover:bg-white/15 transition-colors"
          >
            衣橱
          </button>
          <button
            onClick={() => setSettingsOpen(true)}
            className="px-2 py-0.5 rounded-full bg-white/8 hover:bg-white/15 transition-colors"
            title="系统设置：模型接入 / 功能分配 / 实时数字人 / 安全策略"
          >
            ⚙ 设置
          </button>
        </div>
      </header>

      {/* 主体 */}
      <div
        className="flex-1 grid gap-2.5 min-h-0"
        style={{
          // 数字人面板固定占 2/5 宽（视频通话式布局，人是主体）；
          // fr 比例即 2:2:1 / 2:3，minmax 只是窄屏兜底
          gridTemplateColumns: showFiles
            ? "minmax(380px,2fr) minmax(340px,2fr) minmax(240px,1fr)"
            : "minmax(380px,2fr) minmax(340px,3fr)",
        }}
      >
        <AvatarPanel
          outfitId={outfitId}
          sceneId={sceneId}
          action={action}
          voiceId={voiceId}
          voiceList={voiceList}
          demo={demo}
          muted={muted}
          cameraOn={cameraOn}
          onOutfit={setOutfitId}
          onScene={changeScene}
          onVoice={changeVoice}
          onToggleMute={() => setMuted((m) => !m)}
          onToggleCamera={() => setCameraOn((c) => !c)}
          onFullscreen={() => document.documentElement.requestFullscreen?.()}
          onOpenWardrobe={() => setWardrobeOpen(true)}
          motion={sys?.avatar_motion ?? true}
          lipsync={rt.lipsync}
          view={viewMode}
          turnSeq={turnSeq}
          turnTimes={turnTimes}
          onTurn={() => {
            setTurnTimes(1);
            setTurnSeq((n) => n + 1);
            setViewMode("full"); // 与 applyAvatarPlan 同理：舞台与 App 的镜头状态必须一致
          }}
          onView={setViewMode}
          call={call}
          spokenChar={spoken.char}
          spokenText={spoken.text}
          asrNote={asrNote}
        />

        <AgentPanel state={state} messages={messages} tools={tools} />

        {showFiles && <FilePanel />}
      </div>

      {/* 工具栏 */}
      <Toolbar
        onVoice={toggleVoice}
        onCamera={() => setCameraOn((c) => !c)}
        onImage={pickImage}
        onFile={pickFile}
        onTools={() => setToolsOpen(true)}
        onSettings={() => setSettingsOpen(true)}
        recording={recording}
      />

      {/* 输入框 */}
      <div className="glass rounded-2xl p-2 flex items-center gap-2 shadow-glass shrink-0">
        <button
          onClick={() => (call.active ? call.interrupt() : void call.start())}
          className={`shrink-0 px-3 py-2 rounded-xl text-[12px] transition-all ${
            call.active
              ? "bg-rose-500/80 text-white hover:bg-rose-500"
              : "bg-white/8 text-white/75 hover:bg-white/16"
          }`}
          title={call.active ? "打断并回到聆听" : "开启实时通话：全程免手，自动断句与回复"}
        >
          {call.active ? "● 通话中" : "☎ 实时通话"}
        </button>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && !e.shiftKey && send(text)}
          placeholder="告诉君芷你需要什么…（Enter 发送，可用 ☎ 实时通话 / 🎤 语音 / 🖼 图片 / 📎 文件）"
          className="flex-1 bg-transparent outline-none px-3 py-2 text-[13px] placeholder:text-white/30"
        />
        <button
          onClick={() => send(text)}
          disabled={!text.trim()}
          className="px-5 py-2 rounded-xl bg-glow text-white font-medium shadow-glow hover:brightness-110 disabled:opacity-40 disabled:shadow-none transition-all"
        >
          发送
        </button>
      </div>

      <WardrobePanel
        open={wardrobeOpen}
        outfitId={outfitId}
        sceneId={sceneId}
        onOutfit={setOutfitId}
        onScene={changeScene}
        onClose={() => setWardrobeOpen(false)}
      />

      <ConfirmDialog pending={pending} onAllow={allowConfirm} onDeny={denyConfirm} />
      <ToolsModal open={toolsOpen} onClose={() => setToolsOpen(false)} />
      <SettingsPanel
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        onApplied={applySystemDefaults}
      />
    </div>
  );
}

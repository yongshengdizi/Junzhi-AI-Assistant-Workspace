import { AvatarAction, VoiceInfo } from "../types";
import type { RealtimeCall } from "../hooks/useRealtimeCall";
import AvatarStage from "./AvatarStage";
import RealtimeBar from "./RealtimeBar";
import { SCENES, getOutfit, getScene } from "../lib/avatarAssets";
import { getActionMeta } from "../lib/actionMeta";

interface Props {
  outfitId: string;
  sceneId: string;
  action: AvatarAction;
  /** 当前 TTS 音色 id（真实音色，来自后端 /api/tts/voices） */
  voiceId: string;
  voiceList: VoiceInfo[];
  demo: boolean;
  muted: boolean;
  cameraOn: boolean;
  onOutfit: (id: string) => void;
  onScene: (id: string) => void;
  onVoice: (id: string) => void;
  onToggleMute: () => void;
  onToggleCamera: () => void;
  onFullscreen: () => void;
  onOpenWardrobe: () => void;
  /** 动态效果开关（设置中心统一下发） */
  motion?: boolean;
  /** 口型开关（设置中心统一下发） */
  lipsync?: boolean;
  /** 实时通话控制器 */
  call: RealtimeCall;
  /** 正在念的字 / 整句（后端逐词时间轴驱动） */
  spokenChar?: string;
  spokenText?: string;
  asrNote?: string;
  /** 镜头：特写（半身）/ 全景（全身） */
  view?: "closeup" | "full";
  /** 转圈触发序号，每 +1 转一次 */
  turnSeq?: number;
  /** 本次转几圈 */
  turnTimes?: number;
  onTurnDone?: () => void;
  /** 手动触发一次转身（等价于说「转个圈」） */
  onTurn?: () => void;
  onView?: (v: "closeup" | "full") => void;
}

/**
 * 数字人面板 —— 视频通话式布局。
 *
 * 设计取舍（按实际使用反馈定的）：
 *  - 舞台铺满整个面板：人是唯一主体，不是一堆模块里的一个。
 *    名牌、衣橱、通话控制全部做成**浮在画面上的半透明层**，
 *    像视频通话那样，不抢人物的戏。
 *  - 控制条平时隐藏，鼠标移入面板（或键盘聚焦）才浮现 ——
 *    大多数时候看到的就只有「她」。
 *  - 服装快捷缩略图条从这里移除：换装走「衣橱」面板，或直接跟她说
 *    「换件白衬衫」—— 这里不再堆模块。
 *  - 面板整体占工作台 2/5 宽（见 App.tsx 的 grid 定义），
 *    全景全身 + 场景是她的「默认出镜方式」。
 */
export default function AvatarPanel(props: Props) {
  const outfit = getOutfit(props.outfitId);
  const scene = getScene(props.sceneId);
  const meta = getActionMeta(props.action);

  const ctlBtn =
    "px-2.5 py-1.5 rounded-lg bg-slate-950/60 backdrop-blur-md border border-white/10 " +
    "text-white/80 hover:bg-white/15 transition-colors text-[11px]";
  const ctlSel =
    "bg-slate-950/60 backdrop-blur-md border border-white/10 rounded-lg px-1.5 py-1.5 " +
    "text-white/85 outline-none text-[11px] max-w-[88px]";

  return (
    <div
      data-avatar-panel
      className="group relative h-full rounded-2xl overflow-hidden border border-white/10 shadow-glass bg-slate-950"
    >
      {/* 舞台铺满整个面板 —— 人是主体 */}
      <div className="absolute inset-0 flex flex-col">
        <AvatarStage
          outfit={outfit}
          scene={scene}
          action={props.action}
          demo={props.demo}
          motion={props.motion}
          lipsync={props.lipsync}
          view={props.view}
          turnSeq={props.turnSeq}
          turnTimes={props.turnTimes}
          onTurnDone={props.onTurnDone}
        />
      </div>

      {/* 顶部：名牌（常驻，视频通话式）+ 衣橱（悬停浮现） */}
      <div className="absolute top-3 left-3 right-3 flex items-start justify-between pointer-events-none">
        <div className="pointer-events-auto flex items-center gap-2 pl-1 pr-2 py-1 rounded-full bg-slate-950/55 backdrop-blur-md border border-white/10">
          <div className="w-6 h-6 rounded-full overflow-hidden border border-white/20 shrink-0">
            <img src="/avatar/junzhi.jpg" alt="君芷" className="w-full h-full object-cover object-top" />
          </div>
          <span className="text-[12px] font-medium text-white/90 leading-none">君芷</span>
          <span
            className="text-[10px] px-1.5 py-0.5 rounded-full flex items-center gap-1 transition-colors duration-500"
            style={{ backgroundColor: `${meta.color}28`, color: "#fff" }}
          >
            <span>{meta.emoji}</span>
            {meta.label}
          </span>
        </div>
        <button
          onClick={props.onOpenWardrobe}
          title="打开衣橱（也可以直接跟她说「换件白衬衫」）"
          className="pointer-events-auto opacity-0 group-hover:opacity-100 focus:opacity-100 transition-opacity duration-300 px-2.5 py-1.5 rounded-full bg-slate-950/60 backdrop-blur-md border border-white/10 text-[11px] text-white/75 hover:bg-white/15"
        >
          👗 衣橱
        </button>
      </div>

      {/* 底部：通话条常驻（麦克风/字幕）；控制条悬停浮现 */}
      <div className="absolute inset-x-3 bottom-11 flex flex-col gap-2">
        <div className="rounded-xl bg-slate-950/60 backdrop-blur-md border border-white/10">
          <RealtimeBar
            call={props.call}
            spokenChar={props.spokenChar}
            spokenText={props.spokenText}
            asrNote={props.asrNote}
          />
        </div>
        <div className="flex flex-wrap items-center justify-center gap-1.5 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity duration-300">
          <button
            onClick={props.onTurn}
            className={ctlBtn}
            title="让君芷原地转一圈（等价于对她说「转个圈」）"
          >
            🔄 转圈
          </button>
          <button
            onClick={() => props.onView?.(props.view === "full" ? "closeup" : "full")}
            className={ctlBtn}
            title="在特写与全景之间切换镜头（口型只在特写生效）"
          >
            {props.view === "full" ? "🔍 特写" : "🎬 全景"}
          </button>
          <select
            value={props.sceneId}
            onChange={(e) => props.onScene(e.target.value)}
            className={ctlSel}
            title="场景"
          >
            {SCENES.map((s) => (
              <option key={s.id} value={s.id} className="bg-slate-900">
                {s.name}
              </option>
            ))}
          </select>
          <select
            value={props.voiceId}
            onChange={(e) => props.onVoice(e.target.value)}
            className={ctlSel}
            title="真实 TTS 音色，改动会保存到系统设置"
          >
            {props.voiceList.length === 0 && (
              <option value={props.voiceId} className="bg-slate-900">
                {props.voiceId || "默认"}
              </option>
            )}
            {props.voiceList.map((v) => (
              <option key={v.id} value={v.id} className="bg-slate-900">
                {v.name}
              </option>
            ))}
          </select>
          <button
            onClick={props.onToggleMute}
            className={ctlBtn}
            title={props.muted ? "取消静音" : "静音"}
          >
            {props.muted ? "🔇" : "🔊"}
          </button>
          <button
            onClick={props.onToggleCamera}
            className={ctlBtn}
            title="摄像头"
          >
            {props.cameraOn ? "📷 开" : "📷"}
          </button>
          <button
            onClick={props.onFullscreen}
            className={ctlBtn}
            title="全屏"
          >
            ⛶
          </button>
        </div>
      </div>
    </div>
  );
}

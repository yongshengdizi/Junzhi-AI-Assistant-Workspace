import { useEffect, useRef, useState } from "react";
import { AvatarAction } from "../types";
import { MouthCalib, Outfit, Scene, mouthOf } from "../lib/avatarAssets";
import { speechBus } from "../lib/speech";

interface Props {
  outfit: Outfit;
  scene: Scene;
  action: AvatarAction;
  demo: boolean;
  /** 动态效果总开关（来自设置中心）。关闭后在低配设备上可显著降低 GPU 占用 */
  motion?: boolean;
  /** 口型总开关（来自设置中心） */
  lipsync?: boolean;
  /** 镜头：特写（半身立绘）/ 全景（全身立绘）。缺省特写 */
  view?: "closeup" | "full";
  /** 转圈触发序号：每 +1 触发一次转身。用序号而不是布尔量，才能连点连转 */
  turnSeq?: number;
  /** 本次要转几圈 */
  turnTimes?: number;
  /** 一次转身播完的回调 */
  onTurnDone?: () => void;
}

/**
 * 数字人舞台（本地动态引擎，零成本、无外部依赖）。
 *
 * 动态来源：
 *  1. 3D 视差   —— 立绘随鼠标做 yaw/pitch 转动，产生"她在看着你"的临场感
 *  2. 呼吸律动   —— 持续缩放 + 上下浮动，让静态立绘"活"过来
 *  3. 情绪姿态   —— 思考前倾、开心抬头、出错后撤、聆听侧耳
 *  4. **真口型**  —— 见下方「嘴部三层结构」，由实际播出的声音驱动
 *  5. 随机眨眼   —— 眼位柔和遮罩脉冲
 *  6. **镜头推拉** —— 特写用半身立绘，全景用全身立绘（见「两套素材」）
 *  7. **转身**   —— 全景 + 真实多角度立绘逐帧切换（见「转身怎么做的」）
 *
 * ── 嘴部三层结构（这是"实时数字人"的核心）────────────────────────
 * 静态立绘本身是死的，所以要靠**把嘴部区域切开再错位**来做出张嘴：
 *
 *    ① 底图          原样不动
 *    ② 口腔暗区      一条从唇线向下垂的深色椭圆，高度 ∝ 开口度
 *    ③ 上唇层        底图的副本，只保留唇线以上那一条（clip-path）
 *    ④ 下唇层        底图的副本，只保留唇线以下那一条，整体向下平移 ∝ 开口度
 *
 * ④ 移开后，② 就露出来了 —— 露出的高度正好等于 ④ 下移的距离，
 * 所以「嘴张多大」与「能看到多深的口腔」永远是同一个数，不会脱节。
 * ③ 盖在 ② 上面，保证上唇始终在口腔之前，不会穿帮。
 *
 * ⚠️ 嘴部坐标（MOUTH）是**绑死在具体立绘构图上的**，所以它跟着服装走：
 *    每套服装在 avatarAssets.ts 里自带自己的标定（缺省用 DEFAULT_MOUTH）。
 *    换立绘必须重新标定，且**只能用像素法**（见 avatarAssets.ts 的说明）。
 *
 * ── 两套素材（为什么特写与全景用不同的图）──────────────────────
 *  - 特写（closeup）：用半身立绘（outfit.img）。脸大、细节足，口型三层挂在这里。
 *  - 全景（full）  ：用全身立绘（outfit.views.front）。只有全身图才谈得上"全景"。
 *  两者是同一角色的不同取景，切换时靠 opacity 交叉淡化，
 *  视觉上正好读作"镜头拉远/推近"。
 *
 * ── 转身怎么做的（为什么不用 3D 旋转）──────────────────────────
 * 立绘是平面图，真去 rotateY 会变成"一张纸在转"，且转到 90° 会退化成一条线。
 * 这里用 outfit.views 的**三个真实角度**（正/侧/背）逐帧切换：
 *     0°~45° / 315°~360° → 正面
 *     45°~135°           → 侧面
 *     135°~225°          → 背面
 *     225°~315°          → 侧面（水平镜像，代表转过身来的另一半）
 * 切换点落在转动最快处，再加一点运动模糊，观感上就是她在原地转身。
 * 若该服装没有 views（素材未备），则退化为用正面图做小幅 3D 摆动。
 *
 * ── 布局约定（改图必读）────────────────────────────────────────
 * 立绘按「宽度铺满 + 顶部对齐」渲染，底部溢出由容器裁掉。
 * 因此所有百分比定位都相对**图片自身坐标系**，换图后只需重新标定 MOUTH 一组常量。
 * 三层共用同一套定位样式，保证任何容器尺寸下都严格对齐。
 */

const MAX_YAW = 7;
const MAX_PITCH = 4.5;
/** 一圈的时长（毫秒）；转多圈按倍数放大 */
const TURN_MS = 1900;
/** 全景时人物在舞台高度上留的余量比例 */
const FULL_FILL = 0.98;

/** 三层共用的定位样式：绝对定位铺满，宽铺满、高自适应 —— 保证与底图完全重合 */
const LAYER: React.CSSProperties = {
  position: "absolute",
  left: 0,
  top: 0,
  width: "100%",
  height: "auto",
};

/**
 * 立绘左右边缘羽化 —— 单层、只做水平方向。
 *
 * 半身立绘是不透明的矩形且宽度铺满舞台，会像一块板子把场景整个盖住，
 * 换到「卧房」时除了标签文字，一点房间都看不到。左右羽化后能透出场景氛围。
 *
 * ⚠️ 两条实测约束：
 *  1. **不要**用「水平 + 垂直两层 mask 配 mask-composite: intersect」：
 *     该组合在部分 Chrome 上不生效，两层会退化成并集 —— 而第二层在大部分区域
 *     是不透明的，于是整体等于完全没有羽化（实测截图看不出任何变化）。
 *  2. 垂直方向也不能羽化：人物身体一直延伸到画面底部，底部羽化会把她切掉。
 */
const EDGE_MASK =
  "linear-gradient(to right, rgba(0,0,0,0) 0%, #000 13%, #000 87%, rgba(0,0,0,0) 100%)";

/** 把百分比上下界转成 clip-path: inset() 的四个值 */
function insetTopBottom(y0: number, y1: number): string {
  return `inset(${(y0 * 100).toFixed(3)}% 0 ${((1 - y1) * 100).toFixed(3)}% 0)`;
}

/** 由转身角度决定用哪一帧：0=正 1=侧 2=背 3=侧(镜像) */
function frameIndexOf(theta: number): number {
  const a = ((theta % 360) + 360) % 360;
  if (a < 45 || a >= 315) return 0;
  if (a < 135) return 1;
  if (a < 225) return 2;
  return 3;
}

export default function AvatarStage({
  outfit,
  scene,
  action,
  demo,
  motion = true,
  lipsync = true,
  view = "closeup",
  turnSeq = 0,
  turnTimes = 1,
  onTurnDone,
}: Props) {
  const stageRef = useRef<HTMLDivElement>(null);
  const charRef = useRef<HTMLDivElement>(null);
  const zoomRef = useRef<HTMLDivElement>(null);
  const lowerRef = useRef<HTMLImageElement>(null);
  const cavityRef = useRef<HTMLSpanElement>(null);
  const target = useRef({ yaw: 0, pitch: 0, x: 0, y: 0 });
  const cur = useRef({ yaw: 0, pitch: 0, x: 0, y: 0 });
  const [imgSrc, setImgSrc] = useState(outfit.img);
  const [blink, setBlink] = useState(false);

  // ---- 镜头模式：特写 / 全景（转圈期间强制全景） ----
  const [zoomMode, setZoomMode] = useState<"closeup" | "full">(view);
  const [turning, setTurning] = useState(false);
  const [turnFrame, setTurnFrame] = useState(0);
  // 说话推近：全景里她一开口，镜头自动推到带口型的半身特写（说完延时拉回）。
  // 为什么这么做：口型三层结构只挂在半身立绘上，全景全身图的脸只有几十像素，
  // 做不了真实嘴形 —— 「回答时表情与嘴形如真人」必须借电影镜头语言来实现：
  // 她说话 = 镜头推近到她脸上；说完了 = 拉回全景，继续看她在场景里的全身。
  const [speakZoom, setSpeakZoom] = useState(false);

  // ---- 场景背景图：双层交叉淡化，避免切换时闪白 ----
  const [bgPair, setBgPair] = useState<{ cur?: string; prev?: string }>({ cur: scene.bgImage });
  useEffect(() => {
    setBgPair((p) => (p.cur === scene.bgImage ? p : { cur: scene.bgImage, prev: p.cur }));
  }, [scene.bgImage]);

  // 口型坐标随服装变化；rAF 闭包会过期，所以用 ref 持有最新值
  const mouthRef = useRef<MouthCalib>(mouthOf(outfit));
  useEffect(() => {
    mouthRef.current = mouthOf(outfit);
  }, [outfit]);
  const MOUTH = mouthRef.current;

  const views = outfit.views;

  // 立绘宽高比（用于把"全景"算准：宽度铺满后图片有多高）
  const [imgRatio, setImgRatio] = useState(0.469);
  const [fullRatio, setFullRatio] = useState(0);
  useEffect(() => {
    const im = new Image();
    im.onload = () => setImgRatio(im.naturalWidth / im.naturalHeight || 0.469);
    im.src = outfit.img;
  }, [outfit.img]);
  useEffect(() => {
    const src = views?.front ?? outfit.img;
    const im = new Image();
    im.onload = () => setFullRatio(im.naturalWidth / im.naturalHeight || 0.469);
    im.src = src;
  }, [views, outfit.img]);

  // 预加载三视图，避免切帧时白屏
  useEffect(() => {
    if (!views) return;
    [views.front, views.side, views.back].forEach((s) => {
      const im = new Image();
      im.src = s;
    });
  }, [views]);

  const turn = useRef({ active: false, t0: 0, times: 1 });
  const frameRef = useRef(0);

  const isListening = action === "listening";
  const isSpeaking = action === "speaking";
  const isThinking = action === "thinking" || action === "searching" || action === "working";
  const isHappy = action === "completed" || action === "happy";
  const isNeg = action === "error" || action === "confused" || action === "warning";

  // 口型开关同步到总线（motion 关掉时也一并停掉口型，否则低配设备依然在跑 Web Audio 分析）
  useEffect(() => {
    speechBus.enabled = lipsync && motion;
  }, [lipsync, motion]);

  useEffect(() => {
    setImgSrc(outfit.img);
  }, [outfit.img]);

  useEffect(() => {
    setZoomMode(view);
  }, [view]);

  // ---- 说话推近：全景 + 开口 → 推近到特写；闭嘴 1.4s 后拉回 ----
  // 1.4s 的保持是为了盖住句子之间的自然停顿，避免每句话之间镜头来回拉。
  // 转身期间不推近：转圈必须保持全景才看得见全身。
  useEffect(() => {
    if (isSpeaking && zoomMode === "full" && !turning) {
      setSpeakZoom(true);
      return;
    }
    if (!isSpeaking && speakZoom) {
      const t = window.setTimeout(() => setSpeakZoom(false), 1400);
      return () => window.clearTimeout(t);
    }
  }, [isSpeaking, zoomMode, turning, speakZoom]);

  // ---- 触发转身：自动切到全景，让全身入镜 ----
  useEffect(() => {
    if (!turnSeq) return;
    turn.current = { active: true, t0: performance.now(), times: Math.max(1, Math.min(5, turnTimes || 1)) };
    frameRef.current = 0;
    setTurnFrame(0);
    setTurning(true);
    setZoomMode("full");
  }, [turnSeq, turnTimes]);

  // ---- 鼠标视差 ----
  useEffect(() => {
    if (!motion) {
      target.current = { yaw: 0, pitch: 0, x: 0, y: 0 };
      const el = charRef.current;
      if (el) el.style.transform = "none";
      return;
    }
    const onMove = (e: MouseEvent) => {
      const el = stageRef.current;
      if (!el) return;
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const cx = Math.max(-1, Math.min(1, (e.clientX - (r.left + r.width / 2)) / (r.width / 2)));
      const cy = Math.max(-1, Math.min(1, (e.clientY - (r.top + r.height / 2)) / (r.height / 2)));
      target.current.yaw = cx * MAX_YAW;
      target.current.pitch = -cy * MAX_PITCH;
      target.current.x = cx * 8;
      target.current.y = cy * 5;
    };
    window.addEventListener("mousemove", onMove);
    return () => window.removeEventListener("mousemove", onMove);
  }, [motion]);

  // ---- rAF 主循环：视差插值 + 镜头缩放 + 转身推进 + 口型驱动 ----
  useEffect(() => {
    let raf = 0;
    const zoomState = { k: 1, ty: 0 };
    const loop = () => {
      // ① 视差
      const c = cur.current;
      const t = target.current;
      if (motion) {
        c.yaw += (t.yaw - c.yaw) * 0.06;
        c.pitch += (t.pitch - c.pitch) * 0.06;
        c.x += (t.x - c.x) * 0.06;
        c.y += (t.y - c.y) * 0.06;
        const el = charRef.current;
        if (el) {
          el.style.transform =
            `translate3d(${c.x.toFixed(2)}px, ${c.y.toFixed(2)}px, 0) ` +
            `rotateY(${c.yaw.toFixed(2)}deg) rotateX(${c.pitch.toFixed(2)}deg)`;
        }
      }

      // ② 转身推进（角度 → 帧）
      const st = turn.current;
      if (st.active) {
        const el = performance.now() - st.t0;
        const dur = TURN_MS * st.times;
        const p = Math.min(1, el / dur);
        // easeInOut：起步加速、收尾减速，像真的转身而不是匀速转盘
        const e = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
        const fi = frameIndexOf(e * 360 * st.times);
        if (fi !== frameRef.current) {
          frameRef.current = fi;
          setTurnFrame(fi);
        }
        if (p >= 1) {
          st.active = false;
          frameRef.current = 0;
          setTurnFrame(0);
          setTurning(false);
          onTurnDone?.();
        }
      }

      // ③ 镜头缩放：全景时把立绘整体缩小到能看见全身
      const zEl = zoomRef.current;
      const stage = stageRef.current;
      if (zEl && stage) {
        const sw = stage.clientWidth || 1;
        const sh = stage.clientHeight || 1;
        const showFull = (zoomMode === "full" || turning) && !speakZoom;
        let targetK = 1;
        if (showFull) {
          // 宽度铺满时图片显示高度 = sw / ratio；要让它装进舞台高度就乘这个系数
          const ratio = fullRatio || imgRatio;
          targetK = Math.min(1, (sh * FULL_FILL * ratio) / sw);
        }
        const k = zoomState.k + (targetK - zoomState.k) * 0.14;
        // 全景且缩完还不到舞台高时，竖直居中
        const imgH = (sw / (fullRatio || imgRatio)) * k;
        const targetTy = showFull && imgH < sh ? (sh - imgH) / 2 : 0;
        const ty = zoomState.ty + (targetTy - zoomState.ty) * 0.14;
        zoomState.k = k;
        zoomState.ty = ty;
        zEl.style.transform = `translateY(${ty.toFixed(2)}px) scale(${k.toFixed(4)})`;
      }

      // ④ 口型：直接写 DOM，不走 setState —— 说话时每帧都要更新，走 React 会掉帧
      const MOUTHC = mouthRef.current;
      const m = speechBus.sample();
      const lower = lowerRef.current;
      if (lower) {
        const dropPct = m.open * MOUTHC.maxDrop * 100;
        lower.style.transform = dropPct > 0.01 ? `translateY(${dropPct.toFixed(3)}%)` : "";
      }
      const cavity = cavityRef.current;
      if (cavity) {
        const hPct = (m.open * MOUTHC.maxDrop + MOUTHC.cavitySlack * m.open) * 100;
        // 宽度随展唇/圆唇变化，同时按嘴部中心重新居中 —— 否则宽度一变就歪向一侧
        const wFrac = MOUTHC.cavityW * (1 + m.wide * 0.3 - m.round * 0.34);
        const center = (MOUTHC.x0 + MOUTHC.x1) / 2;
        const op = Math.min(1, m.open * 1.35);
        cavity.style.height = `${hPct.toFixed(3)}%`;
        cavity.style.left = `${((center - wFrac / 2) * 100).toFixed(3)}%`;
        cavity.style.width = `${(wFrac * 100).toFixed(3)}%`;
        cavity.style.opacity = op.toFixed(3);
        cavity.style.borderRadius = `${(38 + m.wide * 26 - m.round * 10).toFixed(0)}%`;
        cavity.style.filter = `blur(${(m.open * 1.6 + 0.4).toFixed(2)}px)`;
      }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [motion, zoomMode, turning, speakZoom, fullRatio, imgRatio, onTurnDone]);

  // ---- 随机眨眼 ----
  useEffect(() => {
    if (!motion) {
      setBlink(false);
      return;
    }
    let alive = true;
    let timer: number;
    const schedule = () => {
      timer = window.setTimeout(() => {
        if (!alive) return;
        setBlink(true);
        window.setTimeout(() => alive && setBlink(false), 150);
        schedule();
      }, 2400 + Math.random() * 3600);
    };
    schedule();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [motion]);

  const posture = isThinking
    ? motion
      ? "avatar-posture-think"
      : ""
    : isHappy
    ? motion
      ? "avatar-posture-happy"
      : ""
    : isNeg
    ? motion
      ? "avatar-posture-neg"
      : ""
    : isListening
    ? motion
      ? "avatar-posture-listen"
      : ""
    : motion
    ? "avatar-posture-idle"
    : "";

  const imgFilter = isHappy
    ? "saturate(1.08) brightness(1.05)"
    : isNeg
    ? "saturate(0.85) brightness(0.94)"
    : "saturate(1.02)";

  const breath = motion ? (isSpeaking ? "avatar-breath-fast" : "avatar-breath") : "";

  const showFull = (zoomMode === "full" || turning) && !speakZoom;
  // 转身帧 → 图片：0 正 / 1 侧 / 2 背 / 3 侧（镜像）
  const turnSrc = !views
    ? outfit.img
    : turnFrame === 2
    ? views.back
    : turnFrame === 1 || turnFrame === 3
    ? views.side
    : views.front;
  const turnMirror = turnFrame === 3;
  // 转身中给一点运动模糊，掩盖「只有 4 个离散角度」的事实
  const turnBlur = turning ? 1.1 : 0;

  return (
    <div
      ref={stageRef}
      className="relative flex-1 rounded-xl overflow-hidden"
      style={{ background: scene.bg, perspective: "900px" }}
    >
      {/* 场景背景图：真实房间照（下层的 CSS 渐变是加载兜底） */}
      {bgPair.prev && (
        <img
          src={bgPair.prev}
          alt=""
          aria-hidden
          className="absolute inset-0 w-full h-full object-cover pointer-events-none"
          style={{ opacity: 0, transition: "opacity 600ms ease" }}
        />
      )}
      {bgPair.cur && (
        <img
          src={bgPair.cur}
          alt=""
          aria-hidden
          className="absolute inset-0 w-full h-full object-cover pointer-events-none"
          style={{ opacity: 0.92, transition: "opacity 600ms ease" }}
        />
      )}

      {/* 环境光晕 */}
      <div
        className="absolute inset-0 transition-all duration-1000"
        style={{
          background:
            `radial-gradient(60% 45% at 50% 58%, ${outfit.accent}30, transparent 70%),` +
            `radial-gradient(45% 40% at 50% 18%, ${scene.accent}20, transparent 70%)`,
          mixBlendMode: scene.bgImage ? "screen" : "normal",
          opacity: scene.bgImage ? 0.55 : 1,
        }}
      />

      {/* 聆听声波 */}
      {isListening && (
        <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
          <span className="absolute w-52 h-52 rounded-full border border-cyan-300/25 animate-ping" />
          <span className="absolute w-40 h-40 rounded-full border border-cyan-300/30 animate-ping" style={{ animationDelay: "0.25s" }} />
          <span className="absolute w-28 h-28 rounded-full border border-cyan-300/40 animate-ping" style={{ animationDelay: "0.5s" }} />
        </div>
      )}

      {/* 思考粒子 */}
      {isThinking && (
        <div className="absolute top-5 right-5 flex gap-1.5 animate-pulse pointer-events-none">
          <span className="w-2 h-2 rounded-full bg-violet-300/70" />
          <span className="w-2.5 h-2.5 rounded-full bg-violet-300/50" />
          <span className="w-3 h-3 rounded-full bg-violet-300/30" />
        </div>
      )}

      {/* 立绘：视差层(rAF) -> 姿态层(CSS) -> 镜头层(rAF) -> 呼吸层(CSS) */}
      <div
        ref={charRef}
        className="absolute inset-0 will-change-transform"
        style={{ transformStyle: "preserve-3d" }}
      >
        <div className={`relative w-full h-full ${posture}`} style={{ transformStyle: "preserve-3d" }}>
          {/* 镜头层：全景/转身时整体缩放（transform-origin 顶部居中） */}
          <div
            ref={zoomRef}
            className="relative w-full will-change-transform"
            style={{ transformOrigin: "top center" }}
          >
            {/* 呼吸层：必须是「所有图层」的共同父级。
                ⚠️ 呼吸动画不能只挂底图：只挂底图时底图会随呼吸浮动/缩放（最大约 1.3%），
                而口腔暗区与上下唇层纹丝不动 —— 暗区相对嘴唇漂移，张嘴时露错位。 */}
            <div className={`relative w-full ${breath}`}>
              {/* ① 底图（半身立绘；同时负责撑起容器高度） */}
              <img
                src={imgSrc}
                alt="君芷"
                draggable={false}
                onError={() => setImgSrc("/avatar/junzhi.jpg")}
                className="block w-full h-auto select-none transition-[filter] duration-700"
                style={{
                  filter: imgFilter,
                  opacity: showFull ? 0 : 1,
                  transition: "opacity 340ms ease, filter 700ms",
                  maskImage: EDGE_MASK,
                  WebkitMaskImage: EDGE_MASK,
                }}
              />

              {/* ② 口腔暗区：只在唇线以下展开，高度与下唇下移量联动 */}
              <span
                ref={cavityRef}
                aria-hidden
                className="pointer-events-none"
                style={{
                  ...LAYER,
                  top: `${(MOUTH.lip * 100).toFixed(3)}%`,
                  left: `${(((MOUTH.x0 + MOUTH.x1) / 2 - MOUTH.cavityW / 2) * 100).toFixed(3)}%`,
                  width: `${(MOUTH.cavityW * 100).toFixed(3)}%`,
                  height: "0%",
                  opacity: 0,
                  background:
                    "radial-gradient(ellipse at 50% 12%, #4a1d22 0%, #2b1013 55%, rgba(43,16,19,0) 100%)",
                  boxShadow: "inset 0 -1px 2px rgba(255,190,190,0.28)",
                }}
              />

              {/* ③ 上唇层：唇线以上一段，保持不动（盖住口腔上沿，防止穿帮） */}
              <img
                src={imgSrc}
                alt=""
                aria-hidden
                draggable={false}
                className="pointer-events-none select-none"
                style={{
                  ...LAYER,
                  clipPath: insetTopBottom(MOUTH.lip - 0.03, MOUTH.lip + 0.002),
                  filter: imgFilter,
                  opacity: showFull ? 0 : 1,
                  transition: "opacity 340ms ease, filter 700ms",
                  maskImage: EDGE_MASK,
                  WebkitMaskImage: EDGE_MASK,
                }}
              />

              {/* ④ 下唇层：唇线以下，整体下移 → 露出 ② 的口腔 */}
              <img
                ref={lowerRef}
                src={imgSrc}
                alt=""
                aria-hidden
                draggable={false}
                className="pointer-events-none select-none will-change-transform"
                style={{
                  ...LAYER,
                  clipPath: insetTopBottom(MOUTH.lip, MOUTH.y1),
                  filter: imgFilter,
                  opacity: showFull ? 0 : 1,
                  transition: "opacity 340ms ease, filter 700ms",
                  // 接缝羽化：上沿渐隐，避免下唇移动时出现一条硬边。
                  // 这里**不加**边缘羽化 —— 它与接缝羽化需要 composite 叠加，而 composite
                  // 不可靠（见 EDGE_MASK 注释）。该层只是中部一条 1% 高的窄带，
                  // 左右端不羽化最多露出一小段原图背景，肉眼几乎不可辨。
                  maskImage: `linear-gradient(to bottom, transparent ${(MOUTH.lip * 100).toFixed(3)}%, #000 ${((MOUTH.lip + MOUTH.feather) * 100).toFixed(3)}%, #000 100%)`,
                  WebkitMaskImage: `linear-gradient(to bottom, transparent ${(MOUTH.lip * 100).toFixed(3)}%, #000 ${((MOUTH.lip + MOUTH.feather) * 100).toFixed(3)}%, #000 100%)`,
                }}
              />

              {/* 全景/转身层：全身立绘。转身时按角度切帧 */}
              <img
                src={turnSrc}
                alt=""
                aria-hidden
                draggable={false}
                onError={(e) => {
                  (e.currentTarget as HTMLImageElement).src = outfit.img;
                }}
                className="absolute left-0 top-0 w-full h-auto pointer-events-none select-none"
                style={{
                  opacity: showFull ? 1 : 0,
                  transition: turning ? "opacity 120ms ease" : "opacity 340ms ease",
                  transform: turnMirror ? "scaleX(-1)" : "none",
                  filter: `${imgFilter}${turnBlur ? ` blur(${turnBlur}px)` : ""}`,
                }}
              />

              {/* 眨眼：眼位柔和遮罩（只对半身特写有意义，参数保守，避免穿帮） */}
              <span
                className="absolute rounded-[50%] pointer-events-none transition-opacity duration-150"
                style={{
                  left: "45%", top: "17.6%", width: "12%", height: "3.4%",
                  opacity: blink && !showFull ? 0.42 : 0,
                  background: "linear-gradient(180deg, rgba(255,228,208,0.95), rgba(216,170,148,0.55))",
                  filter: "blur(6px)",
                }}
              />
              <span
                className="absolute rounded-[50%] pointer-events-none transition-opacity duration-150"
                style={{
                  left: "61%", top: "17.6%", width: "12%", height: "3.4%",
                  opacity: blink && !showFull ? 0.42 : 0,
                  background: "linear-gradient(180deg, rgba(255,228,208,0.95), rgba(216,170,148,0.55))",
                  filter: "blur(6px)",
                }}
              />
            </div>
          </div>
        </div>
      </div>

      {/* 说话声波（位置抬高，避开面板上浮动的通话条） */}
      {isSpeaking && (
        <div className="absolute bottom-44 left-0 right-0 flex justify-center items-end gap-1 h-8 pointer-events-none">
          {[0.45, 0.8, 0.6, 0.95, 0.5, 0.75, 0.4].map((h, i) => (
            <span
              key={i}
              className="w-1.5 rounded-full bg-rose-300/80"
              style={{ height: `${h * 100}%`, animation: `avatar-eq 0.55s ease-in-out ${i * 0.07}s infinite alternate` }}
            />
          ))}
        </div>
      )}

      {/* 上下渐隐，让立绘融入场景并保证文字可读 */}
      <div className="absolute inset-x-0 top-0 h-16 bg-gradient-to-b from-slate-950/55 to-transparent pointer-events-none" />
      <div className="absolute inset-x-0 bottom-0 h-28 bg-gradient-to-t from-slate-950/85 to-transparent pointer-events-none" />

      {/* 状态标签 */}
      <div className="absolute bottom-3 left-0 right-0 text-center">
        <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-slate-900/65 backdrop-blur-sm border border-white/10">
          <span className="w-1.5 h-1.5 rounded-full" style={{ backgroundColor: outfit.accent }} />
          <span className="text-[11px] text-white/75">
            君芷 · {outfit.name} · {scene.name}
            {showFull ? " · 全景" : ""}
            {turning ? " · 转身中" : ""}
            {demo ? " · Demo 模式" : " · Live"}
          </span>
        </div>
      </div>
    </div>
  );
}

import { useEffect, useRef } from "react";
import type { CallPhase, RealtimeCall } from "../hooks/useRealtimeCall";

interface Props {
  call: RealtimeCall;
  /** 当前正在念的字（后端逐词时间轴驱动） */
  spokenChar?: string;
  /** 正在朗读的文本 */
  spokenText?: string;
  asrNote?: string;
}

const PHASE_META: Record<CallPhase, { label: string; color: string; hint: string }> = {
  off: { label: "未接通", color: "bg-white/30", hint: "点击「接通」后可以直接说话" },
  listening: { label: "聆听中", color: "bg-cyan-300", hint: "说吧，我会自动断句" },
  hearing: { label: "在听你说", color: "bg-emerald-300", hint: "说完停一下我就发出去" },
  thinking: { label: "思考中", color: "bg-violet-300", hint: "正在处理你的请求" },
  speaking: { label: "说话中", color: "bg-rose-300", hint: "插话可以直接打断我" },
};

/**
 * 实时通话条。
 *
 * 电平条用 rAF 直接改 DOM：麦克风电平是每帧都在变的值，
 * 走 React state 会让整个通话条每秒重渲染 60 次，白白掉帧。
 */
export default function RealtimeBar({ call, spokenChar, spokenText, asrNote }: Props) {
  const barsRef = useRef<HTMLDivElement>(null);
  const levelRef = useRef(0);

  useEffect(() => {
    let raf = 0;
    const tick = () => {
      levelRef.current += (call.level - levelRef.current) * 0.35;
      const el = barsRef.current;
      if (el) {
        const kids = el.children;
        const base = Math.max(levelRef.current, call.active ? 0.035 : 0);
        for (let i = 0; i < kids.length; i++) {
          // 中间高、两侧低，看起来更像真实电频表
          const shape = 0.42 + 0.58 * Math.sin(((i + 1) / (kids.length + 1)) * Math.PI);
          const jitter = 0.82 + 0.18 * Math.abs(Math.sin(performance.now() / 210 + i));
          const h = Math.min(1, base * shape * jitter * 2.6);
          (kids[i] as HTMLElement).style.height = `${Math.max(8, h * 100).toFixed(1)}%`;
        }
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [call.level, call.active]);

  const meta = PHASE_META[call.phase];

  return (
    <div className="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5">
      <div className="flex items-center gap-2.5">
        {/* 接通 / 挂断 */}
        <button
          onClick={() => (call.active ? call.stop() : void call.start())}
          className={`shrink-0 w-9 h-9 rounded-full grid place-items-center transition-all ${
            call.active
              ? "bg-rose-500/85 hover:bg-rose-500 shadow-[0_0_14px_rgba(244,63,94,.45)]"
              : "bg-glow hover:brightness-110 shadow-glow"
          }`}
          title={call.active ? "挂断实时通话" : "接通：常听麦克风，自动断句与回复"}
        >
          {call.active ? (
            <span className="block w-3 h-3 rounded-[2px] bg-white" />
          ) : (
            <svg viewBox="0 0 24 24" className="w-4.5 h-4.5 fill-white" style={{ width: 18, height: 18 }}>
              <path d="M6.6 10.8a15.1 15.1 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.25c1.1.36 2.3.56 3.5.56a1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.5a1 1 0 0 1 1 1c0 1.2.2 2.4.56 3.5a1 1 0 0 1-.25 1l-2.21 2.3Z" />
            </svg>
          )}
        </button>

        {/* 状态 + 电平 */}
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span
              className={`w-1.5 h-1.5 rounded-full ${meta.color} ${
                call.active && call.phase !== "off" ? "animate-pulse" : ""
              }`}
            />
            <span className="text-[11.5px] text-white/85">{meta.label}</span>
            <span className="text-[10px] text-white/35 truncate">{meta.hint}</span>
          </div>
          <div ref={barsRef} className="mt-1.5 flex items-end gap-[2px] h-4">
            {Array.from({ length: 22 }).map((_, i) => (
              <span
                key={i}
                className="flex-1 rounded-full bg-cyan-200/45"
                style={{ height: "8%" }}
              />
            ))}
          </div>
        </div>

        {/* 静音 / 打断 */}
        {call.active && (
          <div className="shrink-0 flex items-center gap-1.5">
            <button
              onClick={call.interrupt}
              className="px-2 py-1 rounded-lg bg-white/8 hover:bg-white/16 text-[10.5px] text-white/75 transition-colors"
              title="打断她，回到聆听"
            >
              打断
            </button>
          </div>
        )}
      </div>

      {/* 正在识别的话 */}
      {call.interim && (
        <div className="mt-2 text-[11.5px] text-emerald-200/85 truncate">
          <span className="text-white/35">听到：</span>
          {call.interim}
        </div>
      )}

      {/* 她正在念的内容 */}
      {(spokenText || spokenChar) && (
        <div className="mt-2 text-[11.5px] text-white/70 leading-relaxed">
          <span className="text-white/35">君芷：</span>
          <span>{spokenText}</span>
          {spokenChar && (
            <span className="ml-1 px-1 rounded bg-rose-400/25 text-rose-100">{spokenChar}</span>
          )}
        </div>
      )}

      {call.error && (
        <div className="mt-2 text-[10.5px] text-amber-200/80 leading-relaxed">{call.error}</div>
      )}
      {!call.error && asrNote && (
        <div className="mt-2 text-[10.5px] text-white/35 leading-relaxed">{asrNote}</div>
      )}
    </div>
  );
}

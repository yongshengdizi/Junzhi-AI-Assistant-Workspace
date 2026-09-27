import type { PendingConfirm } from "../types";

interface Props {
  pending: PendingConfirm | null;
  onAllow: () => void;
  onDeny: () => void;
}

const TOOL_LABEL: Record<string, string> = {
  file_write: "写入文件",
  file_mkdir: "新建目录",
  file_move: "移动 / 重命名",
  file_open: "用系统程序打开",
  file_trash: "移入回收站（删除）",
};

const LEVEL_INFO: Record<number, { title: string; desc: string; tone: string }> = {
  2: {
    title: "需要你确认",
    desc: "此操作会修改你电脑上的内容。请核对路径无误后再允许执行。",
    tone: "amber",
  },
  3: {
    title: "高风险操作",
    desc: "此操作会删除文件。删除的文件会移入系统回收站，你仍可在回收站还原。",
    tone: "rose",
  },
};

/** 高风险工具执行前的二次确认（对应后端 Level 2 / Level 3 权限分级） */
export default function ConfirmDialog({ pending, onAllow, onDeny }: Props) {
  if (!pending) return null;
  const info = LEVEL_INFO[pending.level] ?? LEVEL_INFO[2];
  const tone = info.tone === "rose"
    ? { bg: "bg-rose-500/10", border: "border-rose-400/30", text: "text-rose-200", btn: "bg-rose-500 hover:bg-rose-400" }
    : { bg: "bg-amber-500/10", border: "border-amber-400/30", text: "text-amber-200", btn: "bg-amber-500 hover:bg-amber-400" };

  const args = pending.arguments || {};

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
      <div className="fade-up glass rounded-2xl w-full max-w-md overflow-hidden shadow-glass">
        <div className={`px-4 py-3 ${tone.bg} border-b ${tone.border}`}>
          <div className={`text-sm font-medium ${tone.text} flex items-center gap-2`}>
            <span>{pending.level >= 3 ? "⚠️" : "🔐"}</span>
            {info.title}
          </div>
        </div>

        <div className="p-4 space-y-3">
          <div>
            <div className="text-[11px] text-white/40 mb-1">即将执行</div>
            <div className="text-[13px] text-white/90">
              {TOOL_LABEL[pending.tool] || pending.tool}
              <span className="ml-2 text-[10px] px-1.5 py-0.5 rounded-full bg-white/10 text-white/50">
                Level {pending.level}
              </span>
            </div>
          </div>

          <div>
            <div className="text-[11px] text-white/40 mb-1">操作参数</div>
            <div className="rounded-lg bg-black/35 border border-white/10 p-2.5 space-y-1">
              {Object.entries(args).length === 0 && (
                <div className="text-[11px] text-white/40">（无参数）</div>
              )}
              {Object.entries(args).map(([k, v]) => (
                <div key={k} className="flex gap-2 text-[11px] leading-relaxed">
                  <span className="text-white/40 shrink-0 min-w-[52px]">{k}</span>
                  <span className="text-white/80 break-all font-mono">
                    {Array.isArray(v) ? v.join("、") : String(v)}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="text-[11px] text-white/45 leading-relaxed">{info.desc}</div>
        </div>

        <div className="flex gap-2 px-4 py-3 border-t border-white/10">
          <button
            onClick={onDeny}
            className="flex-1 py-2 rounded-xl bg-white/8 hover:bg-white/15 text-white/75 text-[13px] transition-colors"
          >
            取消
          </button>
          <button
            onClick={onAllow}
            className={`flex-1 py-2 rounded-xl ${tone.btn} text-white text-[13px] font-medium transition-colors`}
          >
            允许执行
          </button>
        </div>
      </div>
    </div>
  );
}

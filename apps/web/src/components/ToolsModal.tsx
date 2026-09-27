import { useEffect, useState } from "react";
import { toolsCatalog } from "../api";
import type { ToolGroup } from "../types";

interface Props {
  open: boolean;
  onClose: () => void;
}

const LEVEL_STYLE: Record<number, { text: string; cls: string }> = {
  1: { text: "只读", cls: "bg-emerald-500/15 text-emerald-300" },
  2: { text: "需确认", cls: "bg-amber-500/15 text-amber-300" },
  3: { text: "高风险", cls: "bg-rose-500/15 text-rose-300" },
};

/** 工具能力面板：让用户清楚君芷能做什么、哪些操作需要确认 */
export default function ToolsModal({ open, onClose }: Props) {
  const [groups, setGroups] = useState<ToolGroup[]>([]);

  useEffect(() => {
    if (!open) return;
    toolsCatalog()
      .then((r) => setGroups(r.catalog || []))
      .catch(() => {});
  }, [open]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div
        className="fade-up glass rounded-2xl w-full max-w-2xl max-h-[84vh] overflow-hidden flex flex-col shadow-glass"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-5 py-3 border-b border-white/10">
          <div>
            <div className="text-white/90 font-medium">君芷的能力</div>
            <div className="text-[11px] text-white/45 mt-0.5">
              共 {groups.reduce((n, g) => n + g.tools.length, 0)} 项工具 · 按风险等级分级授权
            </div>
          </div>
          <button onClick={onClose} className="text-white/50 hover:text-white/90 text-xl leading-none px-2">
            ✕
          </button>
        </div>

        <div className="overflow-y-auto scroll-thin p-5 space-y-5">
          {groups.map((g) => (
            <section key={g.label}>
              <div className="flex items-baseline gap-2 mb-2">
                <h3 className="text-[13px] text-white/85">{g.label}</h3>
                <span className="text-[11px] text-white/40">{g.hint}</span>
              </div>
              <div className="space-y-1.5">
                {g.tools.map((t) => {
                  const lv = LEVEL_STYLE[t.level] || LEVEL_STYLE[1];
                  return (
                    <div key={t.name} className="rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2">
                      <div className="flex items-center gap-2">
                        <span className="text-[12px] text-white/85 font-mono">{t.name}</span>
                        <span className={`text-[10px] px-1.5 py-0.5 rounded-full ${lv.cls}`}>{lv.text}</span>
                      </div>
                      <div className="text-[11px] text-white/45 mt-0.5 leading-relaxed">{t.description}</div>
                    </div>
                  );
                })}
              </div>
            </section>
          ))}
          {groups.length === 0 && <div className="text-[12px] text-white/40">加载中…</div>}
        </div>

        <div className="px-5 py-3 border-t border-white/10 text-[11px] text-white/40 leading-relaxed">
          只读操作（浏览、读取、搜索）随时可用；写入、移动、打开外部程序需要你确认；删除会先征得同意并移入回收站。
          系统目录与磁盘根目录始终不可访问。
        </div>
      </div>
    </div>
  );
}

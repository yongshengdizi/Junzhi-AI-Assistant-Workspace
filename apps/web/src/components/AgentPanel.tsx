import { useEffect, useRef, useState } from "react";
import { AgentState, ChatMessage, ToolCallView } from "../types";
import { STATE_LABEL, STATE_ORDER } from "../lib/actionMeta";

interface Props {
  state: AgentState;
  messages: ChatMessage[];
  tools: ToolCallView[];
}

const TOOL_LABEL: Record<string, string> = {
  calculator: "计算",
  web_search: "联网搜索",
  web_news: "资讯检索",
  web_open: "网页阅读",
  file_list: "列目录",
  file_read: "读文件",
  file_info: "文件信息",
  file_search: "文件搜索",
  file_write: "写入文件",
  file_mkdir: "新建目录",
  file_move: "移动/重命名",
  file_open: "打开文件",
  file_trash: "移入回收站",
  github_search: "GitHub 检索",
  github_file: "GitHub 文件",
  image_analyze: "图像分析",
};

function toolSummary(t: ToolCallView): string {
  const r = t.result;
  if (!r || typeof r !== "object") return "";
  if (r.error) return String(r.error).slice(0, 60);
  switch (t.tool) {
    case "web_search":
    case "web_news":
      return `找到 ${r.count ?? 0} 条结果`;
    case "file_list":
      return `${r.count ?? 0} 项（${r.dir_count ?? 0} 目录 / ${r.file_count ?? 0} 文件）`;
    case "file_search":
      return `${r.count ?? 0} 个匹配`;
    case "file_read":
      return `${r.size ?? ""} ${r.format ?? ""}`.trim();
    case "calculator":
      return `= ${r.result}`;
    case "file_write":
      return `已写入 ${r.size ?? ""}`;
    case "file_move":
      return `${r.operation === "rename" ? "已重命名" : "已移动"}`;
    case "file_trash":
      return `已删除 ${r.trashed ?? 0} 项`;
    default:
      return "";
  }
}

export default function AgentPanel({ state, messages, tools }: Props) {
  const activeIdx = STATE_ORDER.indexOf(state);
  const boxRef = useRef<HTMLDivElement>(null);
  const [showSources, setShowSources] = useState<Record<number, boolean>>({});

  // 新消息自动滚到底部
  useEffect(() => {
    const el = boxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, tools, state]);

  const running = state !== "IDLE" && state !== "DONE" && state !== "ERROR";

  return (
    <div className="glass rounded-2xl p-3.5 flex flex-col h-full shadow-glass min-h-0">
      {/* 头部 */}
      <div className="flex items-center justify-between mb-2.5">
        <div className="flex items-center gap-2">
          <span className="text-sm text-white/80">Agent 工作台</span>
          {running && (
            <span className="flex gap-1">
              <span className="w-1 h-1 rounded-full bg-glow animate-bounce" style={{ animationDelay: "0ms" }} />
              <span className="w-1 h-1 rounded-full bg-glow animate-bounce" style={{ animationDelay: "120ms" }} />
              <span className="w-1 h-1 rounded-full bg-glow animate-bounce" style={{ animationDelay: "240ms" }} />
            </span>
          )}
        </div>
        <span
          className={`text-[11px] px-2 py-0.5 rounded-full transition-colors ${
            state === "ERROR"
              ? "bg-rose-500/20 text-rose-300"
              : state === "DONE"
              ? "bg-emerald-500/15 text-emerald-300"
              : "bg-glow/20 text-glow"
          }`}
        >
          {STATE_LABEL[state] || state}
        </span>
      </div>

      {/* 状态机 */}
      <div className="flex items-center gap-0.5 mb-2.5 flex-wrap">
        {STATE_ORDER.map((s, i) => {
          const done = activeIdx >= 0 && i <= activeIdx;
          const current = i === activeIdx;
          return (
            <div key={s} className="flex items-center">
              <span
                className={`text-[10px] px-1.5 py-[3px] rounded-full transition-colors ${
                  current
                    ? "bg-glow text-white shadow-glow"
                    : done
                    ? "bg-white/15 text-white/65"
                    : "bg-white/[0.04] text-white/25"
                }`}
              >
                {STATE_LABEL[s]}
              </span>
              {i < STATE_ORDER.length - 1 && <span className="mx-0.5 text-white/15 text-[10px]">›</span>}
            </div>
          );
        })}
      </div>

      {/* 工具调用 */}
      {tools.length > 0 && (
        <div className="mb-2.5 space-y-1">
          {tools.map((t, i) => (
            <div key={i} className="text-[11px] glass rounded-lg px-2.5 py-1.5 flex items-center gap-2">
              <span
                className={
                  t.status === "success"
                    ? "text-emerald-400"
                    : t.status === "needs_confirmation"
                    ? "text-amber-400"
                    : "text-rose-400"
                }
              >
                {t.status === "success" ? "✓" : t.status === "needs_confirmation" ? "⏸" : "✕"}
              </span>
              <span className="text-white/80">{TOOL_LABEL[t.tool] || t.tool}</span>
              {typeof t.level === "number" && t.level > 1 && (
                <span className="text-[9px] px-1 py-[1px] rounded bg-white/10 text-white/40">L{t.level}</span>
              )}
              <span className="text-white/40 ml-auto truncate max-w-[55%]">{toolSummary(t)}</span>
            </div>
          ))}
        </div>
      )}

      {/* 对话 */}
      <div ref={boxRef} className="flex-1 overflow-y-auto scroll-thin space-y-2.5 pr-1 min-h-0">
        {messages.length === 0 && (
          <div className="text-white/35 text-[13px] mt-8 px-2">
            <div className="text-white/55 mb-3">你好，我是君芷 👋 我可以帮你：</div>
            <ul className="space-y-1.5">
              <li>🔍 <span className="text-white/55">联网查资料</span> —— 「帮我搜索一下 AI Agent 最新进展」</li>
              <li>📁 <span className="text-white/55">整理电脑文件</span> —— 「列出我桌面上的文件」</li>
              <li>📄 <span className="text-white/55">读取文档内容</span> —— 「读取文件 welcome.txt」</li>
              <li>✍️ <span className="text-white/55">写文件</span> —— 「在桌面新建 note.txt，内容为你好」</li>
              <li>🎤 <span className="text-white/55">语音对话</span> —— 点底部麦克风说话</li>
            </ul>
          </div>
        )}

        {messages.map((m, i) => (
          <div key={i} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
            <div className={`max-w-[86%] fade-up ${m.role === "user" ? "" : "w-full"}`}>
              <div
                className={`rounded-2xl px-3 py-2 text-[13px] whitespace-pre-wrap break-words ${
                  m.role === "user"
                    ? "bg-glow/30 text-white inline-block"
                    : "bg-white/[0.07] text-white/85"
                }`}
              >
                {m.content}
              </div>

              {/* 搜索结果来源 */}
              {m.sources && m.sources.length > 0 && (
                <div className="mt-1.5">
                  <button
                    onClick={() => setShowSources((p) => ({ ...p, [i]: !p[i] }))}
                    className="text-[11px] text-white/45 hover:text-white/80 transition-colors"
                  >
                    🔗 {m.sources.length} 条来源 {showSources[i] ? "▾" : "▸"}
                  </button>
                  {showSources[i] && (
                    <div className="mt-1 space-y-1">
                      {m.sources.map((s, j) => (
                        <a
                          key={j}
                          href={s.url}
                          target="_blank"
                          rel="noreferrer"
                          className="block glass rounded-lg px-2.5 py-1.5 hover:bg-white/10 transition-colors"
                        >
                          <div className="text-[11px] text-white/85 truncate">{s.title}</div>
                          <div className="text-[10px] text-glow/70 truncate">{s.url}</div>
                          {s.snippet && (
                            <div className="text-[10px] text-white/40 line-clamp-2 mt-0.5">{s.snippet}</div>
                          )}
                        </a>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

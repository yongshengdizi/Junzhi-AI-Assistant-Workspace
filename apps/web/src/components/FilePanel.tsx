import { useEffect, useState } from "react";
import { fsList, fsRead, fsRoots, fsSearch } from "../api";
import type { FileEntry, FsRoots } from "../types";

const FILE_ICON: Record<string, string> = {
  ".txt": "📄", ".md": "📝", ".json": "🧾", ".csv": "📊", ".tsv": "📊",
  ".xlsx": "📊", ".xlsm": "📊", ".docx": "📘", ".pdf": "📕",
  ".png": "🖼️", ".jpg": "🖼️", ".jpeg": "🖼️", ".gif": "🖼️", ".webp": "🖼️",
  ".zip": "🗜️", ".rar": "🗜️", ".7z": "🗜️", ".mp4": "🎬", ".mp3": "🎵",
  ".py": "🐍", ".js": "📜", ".ts": "📜", ".tsx": "📜", ".html": "🌐",
};

function iconFor(e: FileEntry) {
  if (e.type === "dir") return "📁";
  return FILE_ICON[e.ext || ""] || "📄";
}

/** 文件管理面板：浏览 / 搜索 / 预览电脑文件（只读；改动类操作走对话并要求确认） */
export default function FilePanel() {
  const [roots, setRoots] = useState<FsRoots | null>(null);
  const [cwd, setCwd] = useState<string>("");
  const [entries, setEntries] = useState<FileEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string>("");
  const [keyword, setKeyword] = useState("");
  const [searchHits, setSearchHits] = useState<FileEntry[] | null>(null);
  const [preview, setPreview] = useState<any>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  async function load(path?: string) {
    setLoading(true);
    setErr("");
    try {
      const r = await fsList(path);
      if (r.error) {
        setErr(r.error);
        setEntries([]);
      } else {
        setCwd(r.path || "");
        setEntries(r.items || []);
      }
    } catch (e: any) {
      setErr(String(e?.message || e));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    fsRoots().then(setRoots).catch(() => {});
    load();
  }, []);

  async function openEntry(e: FileEntry) {
    if (e.type === "dir") {
      setSearchHits(null);
      setPreview(null);
      load(e.path);
    } else {
      setPreviewLoading(true);
      setPreview({ name: e.name, path: e.path, loading: true });
      try {
        const r = await fsRead(e.path);
        setPreview(r);
      } catch (ex: any) {
        setPreview({ error: String(ex?.message || ex) });
      } finally {
        setPreviewLoading(false);
      }
    }
  }

  async function doSearch() {
    if (!keyword.trim()) {
      setSearchHits(null);
      return;
    }
    setLoading(true);
    try {
      const r = await fsSearch(keyword.trim(), cwd || undefined, true);
      setSearchHits(r.results || []);
      if (r.error) setErr(r.error);
    } finally {
      setLoading(false);
    }
  }

  // 面包屑：以当前可访问根目录为界
  const activeRoot = roots?.roots.find((r) => cwd.toLowerCase().startsWith(r.toLowerCase())) || "";
  const sep = cwd.includes("\\") ? "\\" : "/";
  const rel = activeRoot ? cwd.slice(activeRoot.length).replace(/^[\\/]/, "") : "";
  const crumbs = rel ? rel.split(/[\\/]/).filter(Boolean) : [];
  const shown = searchHits ?? entries;

  return (
    <div className="glass rounded-2xl flex flex-col h-full shadow-glass overflow-hidden">
      {/* 头部 */}
      <div className="px-3.5 py-2.5 border-b border-white/10">
        <div className="flex items-center justify-between mb-2">
          <div className="flex items-center gap-2">
            <span className="text-sm text-white/85">电脑文件</span>
            <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-white/10 text-white/50">只读浏览</span>
          </div>
          <div className="flex items-center gap-2 text-[11px]">
            <span className="text-white/35">{entries.length} 项</span>
            <button onClick={() => load(cwd)} className="text-white/50 hover:text-white/90 transition-colors">
              ⟳
            </button>
          </div>
        </div>

        {/* 可访问目录 */}
        {roots && (
          <div className="flex flex-wrap gap-1 mb-2">
            {roots.roots.map((r) => (
              <button
                key={r}
                onClick={() => {
                  setSearchHits(null);
                  load(r);
                }}
                className={`text-[10px] px-2 py-0.5 rounded-full border transition-colors truncate max-w-[45%] ${
                  cwd.toLowerCase().startsWith(r.toLowerCase())
                    ? "border-white/40 bg-white/10 text-white/85"
                    : "border-white/10 text-white/45 hover:text-white/80"
                }`}
                title={r}
              >
                {r.split(/[\\/]/).filter(Boolean).pop()}
              </button>
            ))}
          </div>
        )}

        {/* 搜索 */}
        <div className="flex gap-1.5">
          <input
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && doSearch()}
            placeholder="搜索文件名或内容…"
            className="flex-1 bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-[12px] outline-none focus:border-white/30 placeholder:text-white/25"
          />
          <button
            onClick={doSearch}
            className="px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-[12px] text-white/80 transition-colors"
          >
            搜索
          </button>
          {searchHits && (
            <button
              onClick={() => {
                setSearchHits(null);
                setKeyword("");
              }}
              className="px-2 py-1.5 rounded-lg text-[12px] text-white/45 hover:text-white/80 transition-colors"
            >
              清除
            </button>
          )}
        </div>

        {/* 面包屑 */}
        {!searchHits && (
          <div className="flex items-center gap-1 mt-2 text-[11px] text-white/45 overflow-x-auto scroll-thin whitespace-nowrap">
            {cwd && (
              <button
                onClick={() => {
                  const parent = cwd.slice(0, cwd.lastIndexOf(sep)) || activeRoot;
                  load(parent.length >= (activeRoot?.length ?? 0) ? parent : activeRoot);
                }}
                className="hover:text-white/85 transition-colors shrink-0"
                title="返回上级"
              >
                ⬆
              </button>
            )}
            {crumbs.map((c, i) => {
              const target = activeRoot + sep + crumbs.slice(0, i + 1).join(sep);
              return (
                <span key={target} className="flex items-center gap-1 shrink-0">
                  <button onClick={() => load(target)} className="hover:text-white/85 transition-colors">
                    {c}
                  </button>
                  {i < crumbs.length - 1 && <span className="text-white/25">›</span>}
                </span>
              );
            })}
          </div>
        )}
      </div>

      {/* 列表 */}
      <div className="flex-1 overflow-y-auto scroll-thin">
        {err && <div className="px-3.5 py-3 text-[12px] text-rose-300/90">{err}</div>}
        {loading && <div className="px-3.5 py-3 text-[12px] text-white/40">加载中…</div>}
        {!loading && !err && shown.length === 0 && (
          <div className="px-3.5 py-6 text-center text-[12px] text-white/35">
            {searchHits ? "没有匹配的文件" : "此目录为空"}
          </div>
        )}
        {!loading &&
          shown.map((e) => (
            <button
              key={e.path}
              onClick={() => openEntry(e)}
              className="w-full flex items-center gap-2.5 px-3.5 py-1.5 hover:bg-white/[0.06] transition-colors text-left"
            >
              <span className="text-[15px] shrink-0">{iconFor(e)}</span>
              <span className="flex-1 min-w-0">
                <span className="block text-[12px] text-white/85 truncate">{e.name}</span>
                {e.snippet && (
                  <span className="block text-[10px] text-emerald-300/70 truncate">{e.snippet}</span>
                )}
              </span>
              <span className="text-[10px] text-white/35 shrink-0">{e.type === "dir" ? "" : e.size}</span>
            </button>
          ))}
      </div>

      {/* 预览 */}
      {preview && (
        <div className="border-t border-white/10 max-h-[42%] flex flex-col">
          <div className="flex items-center justify-between px-3.5 py-2">
            <span className="text-[12px] text-white/80 truncate">{preview.name || preview.path}</span>
            <div className="flex items-center gap-2 shrink-0">
              <span className="text-[10px] text-white/35">
                {preview.size}
                {preview.format ? ` · ${preview.format}` : ""}
              </span>
              <button
                onClick={() => setPreview(null)}
                className="text-white/40 hover:text-white/90 text-sm transition-colors"
              >
                ✕
              </button>
            </div>
          </div>
          <div className="overflow-y-auto scroll-thin px-3.5 pb-3">
            {previewLoading ? (
              <div className="text-[12px] text-white/40 py-3">读取中…</div>
            ) : preview.error ? (
              <div className="text-[12px] text-rose-300/90 py-2">{preview.error}</div>
            ) : (
              <pre className="text-[11px] leading-relaxed text-white/70 whitespace-pre-wrap break-words font-mono">
                {preview.format === "xlsx"
                  ? (preview.sheets || [])
                      .map((s: any) => `【${s.name}】${s.dims}\n${s.preview}`)
                      .join("\n\n")
                  : preview.content || "（无文本内容）"}
              </pre>
            )}
          </div>
        </div>
      )}

      {/* 底部提示 */}
      <div className="px-3.5 py-2 border-t border-white/10 text-[10px] text-white/35 leading-relaxed">
        浏览与读取为只读操作。写入 / 移动 / 删除请直接在对话里告诉君芷，她会先征求你确认再执行，删除一律进回收站。
      </div>
    </div>
  );
}

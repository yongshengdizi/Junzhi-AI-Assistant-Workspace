import { OUTFITS, SCENES, getOutfit, getScene, outfitThumb } from "../lib/avatarAssets";

interface Props {
  open: boolean;
  outfitId: string;
  sceneId: string;
  onOutfit: (id: string) => void;
  onScene: (id: string) => void;
  onClose: () => void;
}

/**
 * 衣橱 / 场景面板
 *
 * 资源清单驱动：把图片放进 public/avatar/ 并在 avatarAssets.ts 登记，
 * 这里会自动出现新卡片；素材缺失的条目显示为「待补充」占位，不会破图。
 */
export default function WardrobePanel({ open, outfitId, sceneId, onOutfit, onScene, onClose }: Props) {
  if (!open) return null;

  const outfit = getOutfit(outfitId);
  const scene = getScene(sceneId);

  return (
    <div
      className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4"
      onClick={onClose}
    >
      <div
        className="fade-up glass rounded-2xl w-full max-w-3xl max-h-[86vh] overflow-hidden flex flex-col shadow-glass"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 头部 */}
        <div className="flex items-center justify-between px-5 py-3 border-b border-white/10">
          <div>
            <div className="text-white/90 font-medium">衣橱 · 形象定制</div>
            <div className="text-[11px] text-white/45 mt-0.5">
              当前：{outfit.name} · {scene.name}
            </div>
          </div>
          <button
            onClick={onClose}
            className="text-white/50 hover:text-white/90 text-xl leading-none px-2 transition-colors"
          >
            ✕
          </button>
        </div>

        <div className="overflow-y-auto scroll-thin p-5 space-y-6">
          {/* 服装 */}
          <section>
            <div className="flex items-baseline gap-2 mb-3">
              <h3 className="text-sm text-white/85">服装</h3>
              <span className="text-[11px] text-white/40">
                点击切换，立绘即时生效（{OUTFITS.filter((o) => o.ready).length}/{OUTFITS.length} 已就绪）
              </span>
            </div>
            <div className="grid grid-cols-3 sm:grid-cols-5 gap-3">
              {OUTFITS.map((o) => {
                const active = o.id === outfitId;
                return (
                  <button
                    key={o.id}
                    onClick={() => onOutfit(o.id)}
                    className={`group relative rounded-xl overflow-hidden border text-left transition-all ${
                      active
                        ? "border-white/70 ring-2 ring-white/20"
                        : "border-white/10 hover:border-white/40"
                    }`}
                  >
                    <div className="aspect-[3/4] bg-slate-800/40">
                      {o.ready ? (
                        <img
                          src={outfitThumb(o)}
                          alt={o.name}
                          onError={(e) => {
                            (e.currentTarget as HTMLImageElement).src = "/avatar/junzhi-thumb.jpg";
                          }}
                          className="w-full h-full object-cover object-top transition-transform duration-500 group-hover:scale-[1.03]"
                          style={{ filter: active ? "none" : "saturate(0.78) brightness(0.9)" }}
                        />
                      ) : (
                        <div
                          className="w-full h-full flex flex-col items-center justify-center gap-1.5"
                          style={{ background: `linear-gradient(165deg, ${o.accent}35, rgba(15,23,42,0.92))` }}
                        >
                          <span className="text-2xl opacity-75">👗</span>
                          <span className="text-[11px] text-white/65">素材待补充</span>
                        </div>
                      )}
                    </div>
                    <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/85 to-transparent px-2 pt-6 pb-1.5">
                      <div className="text-[12px] text-white/90">{o.name}</div>
                      <div className="text-[10px] text-white/50 truncate">{o.desc}</div>
                    </div>
                    {!o.ready && (
                      <span className="absolute top-1.5 right-1.5 text-[9px] px-1.5 py-0.5 rounded-full bg-amber-400/20 text-amber-200 border border-amber-300/30">
                        待补充
                      </span>
                    )}
                    {active && (
                      <span className="absolute top-1.5 left-1.5 w-4 h-4 rounded-full bg-white/90 text-slate-900 text-[10px] flex items-center justify-center font-bold">
                        ✓
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </section>

          {/* 场景 */}
          <section>
            <div className="flex items-baseline gap-2 mb-3">
              <h3 className="text-sm text-white/85">场景</h3>
              <span className="text-[11px] text-white/40">切换数字人背后的环境</span>
            </div>
            <div className="grid grid-cols-3 sm:grid-cols-5 gap-3">
              {SCENES.map((s) => {
                const active = s.id === sceneId;
                return (
                  <button
                    key={s.id}
                    onClick={() => onScene(s.id)}
                    className={`rounded-xl border overflow-hidden transition-all ${
                      active ? "border-white/70 ring-2 ring-white/20" : "border-white/10 hover:border-white/40"
                    }`}
                  >
                    <div className="aspect-[3/4]" style={{ background: s.bg }} />
                    <div className="px-2 py-1 bg-black/40 text-[11px] text-white/80">{s.name}</div>
                  </button>
                );
              })}
            </div>
          </section>

          {/* 素材说明 */}
          <section className="rounded-xl border border-white/10 bg-white/[0.03] p-3.5">
            <div className="text-[12px] text-white/70 mb-1">如何补充更多服装？</div>
            <div className="text-[11px] text-white/45 leading-relaxed">
              把立绘图片放到{" "}
              <code className="px-1 py-0.5 rounded bg-black/40 text-white/70">apps/web/public/avatar/</code>
              ，命名如 <code className="px-1 py-0.5 rounded bg-black/40 text-white/70">junzhi-office.jpg</code>
              ，并在{" "}
              <code className="px-1 py-0.5 rounded bg-black/40 text-white/70">src/lib/avatarAssets.ts</code>{" "}
              的 OUTFITS 里登记（把 ready 改为 true）。刷新页面即可看到新服装，无需改任何组件代码。
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}

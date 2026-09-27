interface Props {
  onVoice: () => void;
  onCamera: () => void;
  onImage: () => void;
  onFile: () => void;
  onTools: () => void;
  onSettings: () => void;
  recording: boolean;
}

// 工具栏（§5.1 / §7）：语音 / 摄像头 / 图片 / 文件 / 工具 / 设置
export default function Toolbar({
  onVoice,
  onCamera,
  onImage,
  onFile,
  onTools,
  onSettings,
  recording,
}: Props) {
  const items = [
    { icon: recording ? "⏹" : "🎤", label: recording ? "停止" : "语音", fn: onVoice, active: recording },
    { icon: "📷", label: "摄像头", fn: onCamera, active: false },
    { icon: "🖼", label: "图片", fn: onImage, active: false },
    { icon: "📎", label: "文件", fn: onFile, active: false },
    { icon: "🔧", label: "工具", fn: onTools, active: false },
    { icon: "⚙", label: "设置", fn: onSettings, active: false },
  ];
  return (
    <div className="flex items-center justify-center gap-2 glass rounded-2xl px-3 py-2 shadow-glass">
      {items.map((it) => (
        <button
          key={it.label}
          onClick={it.fn}
          className={`flex flex-col items-center w-14 py-1 rounded-xl transition ${
            it.active ? "bg-glow/40 text-white" : "text-white/70 hover:bg-white/10"
          }`}
        >
          <span className="text-lg">{it.icon}</span>
          <span className="text-[10px] mt-0.5">{it.label}</span>
        </button>
      ))}
    </div>
  );
}

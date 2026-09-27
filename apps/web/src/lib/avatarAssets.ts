// 君芷形象资源清单（清单驱动）
//
// 设计：衣橱与场景都是「清单 + 图片」结构。
// 只要把对应图片放进 public/avatar/，清单里的条目就会自动生效；
// 图片缺失时前端自动回退到默认立绘，不会出现破图。
//
// ── 与「自然语言控制形象」相关的三件约定 ────────────────────────────
//  1. keywords —— 她说「换件白衬衫」时，靠这里把口语映射到具体条目。
//     关键词按长度优先匹配，所以「白衬衫」不会退化成「衬衫」以外的误命中。
//  2. mouth    —— 口型三层结构是**绑死在具体立绘构图**上的：
//     口腔暗区从 lip 向下展开、下唇层从 lip 往下裁切。
//     换立绘就必须重新标定，否则张嘴时暗区会露到嘴唇外面。
//     所以每套服装自带自己的嘴部标定；缺省时用 DEFAULT_MOUTH。
//  3. views    —— 全身多角度立绘（正/侧/背），「转个圈」用它做真实转身；
//     缺省时转圈退化为用正面图做 3D 旋转。
//
// 标定 lip 的注意事项见 AvatarStage.tsx 顶部注释（务必用像素法，不要肉眼读数）。

/** 嘴部标定：三层口型结构依赖的一组坐标（相对立绘自身宽/高） */
export interface MouthCalib {
  /** 嘴部区域左/右边界（用于算出口腔暗区的水平中心） */
  x0: number;
  x1: number;
  /** 唇缝（上/下唇分界）—— 口腔暗区顶边、下唇层裁切上沿 */
  lip: number;
  /** 下唇层保留到多深（下唇下缘） */
  y1: number;
  /** 接缝羽化宽度 */
  feather: number;
  /** 完全张口时下唇下移幅度（占图片高度） */
  maxDrop: number;
  /** 口腔暗区横向范围 */
  cavityW: number;
  /** 口腔暗区额外高度 */
  cavitySlack: number;
}

/** 全身多角度立绘（供「转个圈」使用） */
export interface OutfitViews {
  front: string;
  side: string;
  back: string;
}

export interface Outfit {
  id: string;
  name: string;
  /** 立绘图片路径 */
  img: string;
  /** 列表缩略图路径（缺省时回退 img） */
  thumb?: string;
  /** 该服装的主题色（用于光晕与高亮） */
  accent: string;
  /** 一句话描述，显示在衣橱卡片上 */
  desc: string;
  /** 是否已就绪（false 表示素材待补充，UI 显示占位卡片且不加载图片） */
  ready: boolean;
  /** 口语别名：她说出这些词就能切到这套服装 */
  keywords: string[];
  /** 该立绘的嘴部标定；省略则用 DEFAULT_MOUTH */
  mouth?: MouthCalib;
  /** 全身多角度立绘；省略则「转个圈」退化为正面图旋转 */
  views?: OutfitViews;
}

export interface Scene {
  id: string;
  name: string;
  /** CSS background 值（始终存在的兜底背景） */
  bg: string;
  /** 真实背景图（可选）。有图时铺满舞台、CSS 背景作为加载兜底 */
  bgImage?: string;
  accent: string;
  /** 口语别名：她说出这些词就能切到这个场景 */
  keywords: string[];
}

const DEFAULT_IMG = "/avatar/junzhi.jpg";
const DEFAULT_THUMB = "/avatar/junzhi-thumb.jpg";

/**
 * 默认嘴部标定 —— 对应 /avatar/junzhi.jpg（日常装半身立绘）。
 * 像素法读数：嘴唇纵向 27.4%~29.2%，唇缝取纵向中点 28.2%。
 */
export const DEFAULT_MOUTH: MouthCalib = {
  x0: 0.52,
  x1: 0.7,
  lip: 0.282,
  y1: 0.292,
  feather: 0.005,
  maxDrop: 0.02,
  cavityW: 0.145,
  cavitySlack: 0.004,
};

/**
 * 白衬衫立绘的嘴部标定（像素法实测，1024x1436）：
 *   唇区纵向 0.289~0.320，唇缝=红度峰+亮度局部极小 → 0.3043，取 0.304
 *   嘴角(唇缝行) x 0.551~0.650 → 中心 0.600、宽 0.0996
 *   故 x0/x1 取 0.55/0.65（中心 0.60），cavityW 收在嘴宽内取 0.10
 *   （旧值 lip=0.312 落在下唇下缘，暗区会「长到下巴上」；cavityW=0.14 比嘴还宽会溢出嘴角）
 */
const SHIRT_MOUTH: MouthCalib = {
  x0: 0.55,
  x1: 0.65,
  lip: 0.304,
  y1: 0.326,
  feather: 0.006,
  maxDrop: 0.024,
  cavityW: 0.10,
  cavitySlack: 0.005,
};

export const OUTFITS: Outfit[] = [
  {
    id: "daily",
    name: "日常",
    img: DEFAULT_IMG,
    thumb: DEFAULT_THUMB,
    accent: "#93c5fd",
    desc: "轻盈蓝白，日常陪伴",
    ready: true,
    keywords: ["日常", "平时", "默认", "原来那套", "原来的", "便装", "蓝白", "纱裙", "连衣裙", "裙子"],
    views: {
      front: "/avatar/junzhi-daily-front.png",
      side: "/avatar/junzhi-daily-side.png",
      back: "/avatar/junzhi-daily-back.png",
    },
  },
  {
    id: "shirt",
    name: "白衬衫",
    img: "/avatar/junzhi-shirt.jpg",
    thumb: "/avatar/junzhi-shirt-thumb.jpg",
    accent: "#e2e8f0",
    desc: "干净利落，通勤感",
    ready: true,
    keywords: ["白衬衫", "白衬衣", "白色衬衫", "衬衫", "衬衣", "正装", "职业装", "通勤", "上班", "工作装", "正式"],
    mouth: SHIRT_MOUTH,
    views: {
      front: "/avatar/junzhi-shirt-front.png",
      side: "/avatar/junzhi-shirt-side.png",
      back: "/avatar/junzhi-shirt-back.png",
    },
  },
  {
    id: "office",
    name: "职场",
    img: "/avatar/junzhi-office.jpg",
    accent: "#a78bfa",
    desc: "干练通勤，处理工作",
    ready: false,
    keywords: ["西装", "职场", "套装"],
  },
  {
    id: "casual",
    name: "休闲",
    img: "/avatar/junzhi-casual.jpg",
    accent: "#f9a8d4",
    desc: "轻松居家，聊天解闷",
    ready: false,
    keywords: ["休闲", "居家", "家居", "睡衣", "放松"],
  },
  {
    id: "traditional",
    name: "国风",
    img: "/avatar/junzhi-traditional.jpg",
    accent: "#fbbf24",
    desc: "东方韵味，节日限定",
    ready: false,
    keywords: ["国风", "古风", "汉服", "旗袍", "中式", "传统"],
  },
  {
    id: "night",
    name: "夜行",
    img: "/avatar/junzhi-night.jpg",
    accent: "#818cf8",
    desc: "深夜模式，陪你加班",
    ready: false,
    keywords: ["夜行", "深夜", "熬夜", "夜班"],
  },
];

/** 获取可用于列表展示的缩略图（未就绪的服装用默认缩略图，避免请求不存在的文件） */
export function outfitThumb(o: Outfit): string {
  if (!o.ready) return DEFAULT_THUMB;
  return o.thumb || o.img;
}

/** 取某套服装实际生效的嘴部标定 */
export function mouthOf(o: Outfit): MouthCalib {
  return o.mouth ?? DEFAULT_MOUTH;
}

export const SCENES: Scene[] = [
  {
    id: "default",
    name: "星夜",
    bg: "radial-gradient(120% 120% at 50% 20%, #1b2540, #0b0f1a)",
    accent: "#5b8cff",
    keywords: ["星夜", "星空", "夜空", "星星", "默认", "原来那个"],
  },
  {
    id: "bedroom",
    name: "卧房",
    bg: "linear-gradient(170deg,#e8dcc8, #b9a48b)",
    bgImage: "/avatar/bg-bedroom.jpg",
    accent: "#e7cfa6",
    keywords: ["卧房", "卧室", "睡房", "房间", "床上", "床", "家里", "我的房间", "睡觉的地方"],
  },
  {
    id: "grass",
    name: "草地",
    bg: "linear-gradient(180deg,#a8d8f0, #7fb069)",
    bgImage: "/avatar/bg-grass.jpg",
    accent: "#86efac",
    // 不收单字「草」——「草稿」「草书」会误命中；两个字的词都被双判据保护
    keywords: ["草地", "草坪", "草原", "公园", "绿地", "户外", "野外", "大自然", "操场"],
  },
  {
    id: "office",
    name: "书房",
    bg: "linear-gradient(160deg,#1e293b,#0f172a)",
    accent: "#7dd3fc",
    keywords: ["书房", "书桌", "办公", "办公室", "工作间"],
  },
  {
    id: "studio",
    name: "摄影棚",
    bg: "radial-gradient(100% 100% at 50% 0%, #2a1f3d, #0b0f1a)",
    accent: "#c084fc",
    keywords: ["摄影棚", "棚", "专业", "拍片"],
  },
  {
    id: "sakura",
    name: "樱庭",
    bg: "radial-gradient(120% 120% at 50% 10%, #3b2233, #150d16)",
    accent: "#fb7185",
    keywords: ["樱庭", "樱花", "庭院", "花园", "院子"],
  },
  {
    id: "mist",
    name: "晨雾",
    bg: "linear-gradient(180deg,#243244,#101720)",
    accent: "#94a3b8",
    keywords: ["晨雾", "雾", "清晨", "早上", "山里", "山"],
  },
];

export function getOutfit(id: string): Outfit {
  return OUTFITS.find((o) => o.id === id) ?? OUTFITS[0];
}

export function getScene(id: string): Scene {
  return SCENES.find((s) => s.id === id) ?? SCENES[0];
}

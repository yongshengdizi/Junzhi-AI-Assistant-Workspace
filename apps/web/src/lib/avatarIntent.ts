// 自然语言 → 形象指令解析
//
// ── 为什么放在本地解析，而不是丢给后端 LLM ─────────────────────────
//  1. 即时性：她说「转个圈」，画面就该立刻转，不该等一轮 LLM 往返 + TTS
//  2. 零成本：形象控制不该消耗 token，也不该因为模型抽风而失效
//  3. 可离线：断网时衣橱与场景依然听指令
//
// 代价是关键词匹配不如 LLM 聪明，所以这里用**双重判据**压低误触发：
//   A. 显式指令句式 —— 「换成白衬衫」「去卧房」「穿上…」
//   B. 整句近似     —— 整句几乎只有一个形象词（「卧房」「白衬衫」）
// 长句里的裸词（例如「帮我整理一下房间的文件」里的「房间」）命中不了这两条，
// 因此不会被误当成切场景指令。
//
// 另外支持**错别字容错**：她打字快时会出现「白衫杉」这种，
// 用编辑距离兜住（只在上面两种判据成立时才启用，避免扩大误触发面）。

import { OUTFITS, SCENES, getOutfit, getScene } from "./avatarAssets";

export interface AvatarPlan {
  /** 要切换到的服装 id */
  outfitId?: string;
  /** 要切换到的场景 id */
  sceneId?: string;
  /** 转几圈（1 表示转个圈） */
  turns?: number;
  /** 镜头：特写 / 全景 */
  camera?: "closeup" | "full";
  /** 恢复默认形象 */
  reset?: boolean;
  /** 识别到了但素材尚未就绪的条目名（不执行，只提示） */
  missing: string[];
  /** 人类可读的动作摘要，用于回显「已换上白衬衫」 */
  notes: string[];
}

/** 转圈类表达（这些词足够特殊，几乎不会误触发）。
 *  注意量词要同时覆盖「个/一/两/三/2/3」——「转两圈」必须能命中。 */
const TURN_PATTERNS: RegExp[] = [
  /(转|绕|旋)[个一0-9一二两三四五六]?(圈|圈圈|圈儿)/,
  /(转|绕)[个一]?身/,
  /原地(转|旋)/,
  /(转|旋)过来(让我|给我)?(看看|瞧瞧)/,
];

const CAMERA_CLOSE = ["拉近", "特写", "近一点", "近些", "凑近", "放大点", "放大一点"];
const CAMERA_FULL = ["拉远", "全景", "远一点", "远些", "全身", "退后", "看到全身", "全屏"];

const RESET_WORDS = ["变回原样", "恢复默认", "回到默认", "还原", "复位", "变回去", "换回原来", "恢复原样"];

/** 换装动词 */
const DRESS_VERBS = ["换上", "换成", "换件", "换套", "换身", "穿件", "穿上", "穿套", "穿", "换", "来件", "来套", "给我件", "想要", "想穿", "要"];
/** 场景动词 */
const SCENE_VERBS = ["切换到", "切到", "换到", "搬到", "出现在", "回到", "去", "到", "在", "背景是", "场景是", "换成场景"];

const CN_NUM: Record<string, number> = { 一: 1, 两: 2, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6 };

/**
 * 转圈匹配的后缀黑名单。
 * 「转圈」在中文里常作定语（转圈动画 / 转圈效果 / 转圈的代码），
 * 这类是**在做别的事**而不是让数字人转身，必须挡掉。
 */
const TURN_SUFFIX_BLOCK = ["的", "动画", "代码", "效果", "功能", "视频", "图片", "转场", "表情", "动作", "图"];

/** 全角 → 半角，去掉多余空白与常见语气词 */
function normalize(s: string): string {
  let t = s
    .replace(/[\uFF01-\uFF5E]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0))
    .replace(/\s+/g, "")
    .replace(/[，。！？、,.!?~～"'"'（）()【】\[\]]/g, "");
  // 去掉句尾语气词，避免「换成白衬衫吧」这类把整句近似判据撑长
  t = t.replace(/[吧呀啊哦呢嘛哈啦]+$/g, "");
  return t;
}

/** 编辑距离（带提前退出，词都很短，够用） */
function editDistance(a: string, b: string, max: number): number {
  if (Math.abs(a.length - b.length) > max) return max + 1;
  const dp = Array.from({ length: a.length + 1 }, (_, i) => [i, ...Array(b.length).fill(0)]);
  for (let j = 0; j <= b.length; j++) dp[0][j] = j;
  for (let i = 1; i <= a.length; i++) {
    for (let j = 1; j <= b.length; j++) {
      dp[i][j] = Math.min(
        dp[i - 1][j] + 1,
        dp[i][j - 1] + 1,
        dp[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1)
      );
    }
  }
  return dp[a.length][b.length];
}

/** 允许的编辑距离：词越长容忍越多 */
function tolFor(word: string): number {
  if (word.length >= 5) return 2;
  if (word.length >= 3) return 1;
  return 0;
}

/** 字符集合重合度（Jaccard） */
function charOverlap(a: string, b: string): number {
  const sa = new Set(a.split(""));
  const sb = new Set(b.split(""));
  let inter = 0;
  sa.forEach((c) => {
    if (sb.has(c)) inter++;
  });
  return inter / (sa.size + sb.size - inter);
}

/**
 * 模糊相等判定。两条容错通道：
 *  1. 编辑距离 —— 兜住漏字/多字（如「白衬」→「白衬衫」不适用，但「白衬衫」→「白衬衫子」适用）
 *  2. 同长 + 首字相同 + 字符重合 ≥ 0.5 —— 兜住**同音/形近错别字**。
 *     中文打字错误多是替换型（「白衫杉」→「白衬衫」是 2 处替换），
 *     单靠编辑距离要放到 tol=2 才兜得住，那会大幅扩大误配面；
 *     而「白衫杉」与「白衬衫」的字符集合重合度有 0.5，用重合度更精准。
 *     首字相同是额外的护栏，把误配面压回可接受范围。
 */
function isFuzzyMatch(a: string, b: string): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  const tol = tolFor(b);
  if (tol > 0 && Math.abs(a.length - b.length) <= tol && editDistance(a, b, tol) <= tol) return true;
  if (a.length === b.length && a.length >= 3 && a[0] === b[0] && charOverlap(a, b) >= 0.5) return true;
  return false;
}

interface Hit {
  id: string;
  name: string;
  ready: boolean;
  /** 命中的关键词 */
  kw: string;
  /** 匹配在规范化文本里的起始位置（模糊命中时 ≠ indexOf(kw)） */
  pos: number;
  /** 是否精确命中（非模糊） */
  exact: boolean;
}

/**
 * 为一个条目找出最佳命中的关键词。
 *
 * 必须**分两轮**：先全体精确匹配，再全体模糊匹配。
 * 否则文本里的「白衬衫」会被更长的「白色衬衫」用模糊匹配抢先命中，
 * 之后按关键词去 indexOf 定位就找不到真实位置，上下文判据（动词紧邻）随之失效。
 */
function matchOne(text: string, keywords: string[]): { kw: string; pos: number; exact: boolean } | null {
  const kws = [...keywords].sort((a, b) => b.length - a.length);
  for (const kw of kws) {
    const i = text.indexOf(kw);
    if (i >= 0) return { kw, pos: i, exact: true };
  }
  for (const kw of kws) {
    for (let i = 0; i + kw.length <= text.length; i++) {
      if (isFuzzyMatch(text.slice(i, i + kw.length), kw)) return { kw, pos: i, exact: false };
    }
  }
  return null;
}

/** 对每个条目找一次命中。ready 可选 —— 场景总有 CSS 渐变兜底，不存在「素材缺失」 */
function matchKeywords(
  text: string,
  entries: Array<{ id: string; name: string; ready?: boolean; keywords: string[] }>
): Hit[] {
  const hits: Hit[] = [];
  for (const e of entries) {
    const m = matchOne(text, e.keywords);
    if (m) hits.push({ id: e.id, name: e.name, ready: e.ready ?? true, ...m });
  }
  return hits;
}

/** 整句近似：剥离指令词与语气词后，剩余部分几乎就是关键词本身 */
function isBareUtterance(text: string, kw: string, verbs: string[]): boolean {
  let rest = text;
  for (const v of verbs) {
    if (rest.startsWith(v)) rest = rest.slice(v.length);
  }
  rest = rest.replace(/[的了着一下个]/g, "");
  if (!rest) return false;
  if (rest.includes(kw)) {
    // 关键词占剩余文本的比例要足够高，才认为是「整句就是在说这个」
    return kw.length / rest.length >= 0.6 || rest.length <= kw.length + 2;
  }
  // 错别字容错：整句几乎就是关键词本身（如「白衫杉」→「白衬衫」）
  if (rest.length <= kw.length + 2) return isFuzzyMatch(rest, kw);
  return false;
}

/** 句中出现「动词紧邻关键词」的显式句式。
 *  必须用 endsWith（动词紧贴关键词）而不是「前面出现过动词」——
 *  否则「我在整理房间的文件」里的「在」会被当成切场景动词。
 *  用真实的匹配位置 pos，模糊命中时 indexOf(kw) 是找不到的。 */
function hasVerbBefore(text: string, pos: number, verbs: string[]): boolean {
  if (pos <= 0) return false;
  const head = text.slice(0, pos);
  return verbs.some((v) => head.endsWith(v));
}

export function parseAvatarIntent(raw: string): AvatarPlan | null {
  if (!raw) return null;
  const text = normalize(raw);
  if (!text) return null;

  const plan: AvatarPlan = { missing: [], notes: [] };

  // ---- 1. 转圈 ----
  for (const re of TURN_PATTERNS) {
    const m = text.match(re);
    if (m) {
      // 后缀是「的/动画/代码/…」说明「转圈」只是定语，不是让数字人转身
      const tail = text.slice((m.index ?? 0) + m[0].length);
      if (TURN_SUFFIX_BLOCK.some((w) => tail.includes(w))) continue;
      // 「转三圈」这类：只在匹配片段本身里找数量词，避免抓到句子里无关的数字
      const seg = text.slice(Math.max(0, (m.index ?? 0) - 2), (m.index ?? 0) + m[0].length);
      const d = seg.match(/([0-9一二两三四五六])/);
      const times = d ? CN_NUM[d[1]] ?? (parseInt(d[1], 10) || 1) : 1;
      plan.turns = Math.min(Math.max(times, 1), 5);
      plan.notes.push(`转 ${plan.turns} 圈`);
      break;
    }
  }

  // ---- 2. 镜头 ----
  if (CAMERA_FULL.some((w) => text.includes(w))) {
    plan.camera = "full";
    plan.notes.push("镜头拉远（全景）");
  } else if (CAMERA_CLOSE.some((w) => text.includes(w))) {
    plan.camera = "closeup";
    plan.notes.push("镜头拉近（特写）");
  }

  // ---- 3. 复位 ----
  if (RESET_WORDS.some((w) => text.includes(w))) {
    plan.reset = true;
    plan.notes.push("恢复默认形象");
  }

  // ---- 4. 换装 ----
  const outfitHits = matchKeywords(text, OUTFITS);
  let bestOutfit: Hit | undefined;
  for (const h of outfitHits) {
    const explicit = hasVerbBefore(text, h.pos, DRESS_VERBS);
    const bare = isBareUtterance(text, h.kw, DRESS_VERBS) || text === h.kw || text.replace(/[的了着]/g, "") === h.kw;
    if (!explicit && !bare) continue;
    if (!bestOutfit || h.kw.length > bestOutfit.kw.length || (!bestOutfit.exact && h.exact)) bestOutfit = h;
  }
  if (bestOutfit) {
    if (bestOutfit.ready) {
      plan.outfitId = bestOutfit.id;
      plan.notes.push(`换上${getOutfit(bestOutfit.id).name}`);
    } else {
      plan.missing.push(`${bestOutfit.name}（素材待补充）`);
    }
  }

  // ---- 5. 换场景 ----
  const sceneHits = matchKeywords(text, SCENES);
  let bestScene: Hit | undefined;
  for (const h of sceneHits) {
    const explicit = hasVerbBefore(text, h.pos, SCENE_VERBS);
    const bare = isBareUtterance(text, h.kw, SCENE_VERBS) || text === h.kw || text.replace(/[的了着]/g, "") === h.kw;
    if (!explicit && !bare) continue;
    if (!bestScene || h.kw.length > bestScene.kw.length || (!bestScene.exact && h.exact)) bestScene = h;
  }
  if (bestScene) {
    plan.sceneId = bestScene.id;
    plan.notes.push(`场景切到${getScene(bestScene.id).name}`);
  }

  // ---- 6. 什么都没命中 ----
  const acted =
    plan.turns || plan.camera || plan.reset || plan.outfitId || plan.sceneId || plan.missing.length;
  if (!acted) return null;
  return plan;
}

/** 测试/调试用：把解析结果压成一行 */
export function describePlan(p: AvatarPlan | null): string {
  if (!p) return "（无形象指令）";
  const parts = [...p.notes];
  if (p.missing.length) parts.push(`素材缺失：${p.missing.join("、")}`);
  return parts.join(" + ") || "（空）";
}

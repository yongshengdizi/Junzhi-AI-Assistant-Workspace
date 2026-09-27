"""
口型映射（viseme）：把中文发音映射成数字人可以执行的嘴部姿态。

为什么放在后端做？
    因为只有后端拿得到 edge-tts 的逐词时间轴（WordBoundary）。把「哪个字在几点几分被念出来 +
    这个字该张多大嘴」一起算好送给前端，前端就退化成「按时钟播放姿态」，既省算力又不会抖。

口型三要素（前端据此驱动立绘）：
    open  开口度 0~1   竖向张嘴幅度，主要由韵母的开口大小决定
    wide  展唇度 0~1   嘴角横向拉伸（i / e 类）
    round 圆唇度 0~1   嘴唇收圆（u / o / ü 类）

英文/数字/符号不参与精确建模，统一给「中等开口」，因为它们在中文语音里本就占比极低。
"""

from __future__ import annotations

import re

try:  # pypinyin 为可选依赖：缺失时退化为「按字符数均分 + 固定张口」，功能不中断
    from pypinyin import Style, lazy_pinyin

    _HAS_PYPINYIN = True
except ImportError:  # pragma: no cover
    _HAS_PYPINYIN = False


# 韵母 → (open, wide, round)
# 依据发音时的实际口型：a 类最开、i 类最扁、u/o 类最圆。
_FINAL_SHAPES: dict[str, tuple[float, float, float]] = {
    # ---- a 系：大开口 ----
    "a": (1.00, 0.10, 0.00), "ia": (0.92, 0.18, 0.00), "ua": (0.90, 0.10, 0.22),
    "ai": (0.74, 0.32, 0.00), "uai": (0.72, 0.26, 0.20),
    "ao": (0.84, 0.06, 0.34), "iao": (0.80, 0.10, 0.32),
    "an": (0.70, 0.26, 0.00), "ian": (0.68, 0.34, 0.00), "uan": (0.66, 0.20, 0.24),
    "ang": (0.86, 0.08, 0.06), "iang": (0.82, 0.16, 0.06), "uang": (0.80, 0.10, 0.24),
    # ---- o / uo 系：圆唇 ----
    "o": (0.66, 0.00, 0.92), "uo": (0.62, 0.00, 0.90), "ou": (0.52, 0.04, 0.80),
    "iou": (0.50, 0.12, 0.74), "iu": (0.50, 0.14, 0.72),
    "ong": (0.52, 0.00, 0.94), "iong": (0.50, 0.10, 0.86),
    # ---- e 系：中开口 ----
    "e": (0.62, 0.24, 0.10), "er": (0.56, 0.20, 0.22),
    "ei": (0.46, 0.34, 0.10), "uei": (0.46, 0.22, 0.44), "ui": (0.46, 0.22, 0.44),
    "en": (0.40, 0.30, 0.06), "eng": (0.42, 0.26, 0.06),
    "uen": (0.40, 0.16, 0.42), "un": (0.40, 0.16, 0.42),
    # ---- i 系：扁唇小开 ----
    "i": (0.26, 0.86, 0.00), "in": (0.24, 0.72, 0.00), "ing": (0.24, 0.70, 0.00),
    # ---- u / ü 系：圆唇小开 ----
    "u": (0.30, 0.00, 0.96), "v": (0.28, 0.00, 0.94), "vn": (0.26, 0.00, 0.84),
    # ---- 舌尖元音（zhi chi shi ri / zi ci si）：嘴几乎不动 ----
    "": (0.18, 0.52, 0.00),
}

# 按长度倒序匹配，保证 "iang" 先于 "ia"/"ang" 命中
_FINALS_SORTED = sorted(
    (k for k in _FINAL_SHAPES if k), key=len, reverse=True
)

_ASCII_RE = re.compile(r"[A-Za-z0-9]")
_PUNCT_RE = re.compile(r"[\s，。！？；：、,.!?;:\-—…“”\"'（）()《》\[\]【】~·]+")


def _final_shape(final: str) -> tuple[float, float, float]:
    f = (final or "").strip().lower()
    if not f:
        return _FINAL_SHAPES[""]
    for key in _FINALS_SORTED:          # 先试完整匹配
        if f == key:
            return _FINAL_SHAPES[key]
    for key in _FINALS_SORTED:          # 再试包含匹配（处理 pypinyin 的少见拼写）
        if key in f:
            return _FINAL_SHAPES[key]
    return (0.40, 0.30, 0.10)


def text_to_shapes(text: str) -> list[dict]:
    """把一段文本拆成「逐字口型序列」。

    返回 [{char, pinyin, final, open, wide, round, is_speech}]
    is_speech=False 表示标点/空白，播放时该帧应闭嘴。
    """
    chars = list(text or "")
    if not _HAS_PYPINYIN or not chars:
        # 退化：逐字中等开口，标点闭嘴
        return [
            {
                "char": c,
                "pinyin": "",
                "final": "",
                "open": 0.45,
                "wide": 0.2,
                "round": 0.1,
                "is_speech": not bool(_PUNCT_RE.fullmatch(c)),
            }
            for c in chars
        ]

    pinyins = lazy_pinyin(text, style=Style.NORMAL, errors=lambda x: list(x))
    finals = lazy_pinyin(text, style=Style.FINALS, errors=lambda x: list(x))
    # pypinyin 会把连续的非中文字符合并，这里按字符对齐回退
    if len(pinyins) != len(chars):
        pinyins = (pinyins + [""] * len(chars))[: len(chars)]
    if len(finals) != len(chars):
        finals = (finals + [""] * len(chars))[: len(chars)]

    out: list[dict] = []
    for c, py, fin in zip(chars, pinyins, finals):
        silent = bool(_PUNCT_RE.fullmatch(c)) or c == ""
        if silent:
            out.append({"char": c, "pinyin": "", "final": "", "open": 0.0,
                        "wide": 0.0, "round": 0.0, "is_speech": False})
            continue
        if _ASCII_RE.fullmatch(c):
            out.append({"char": c, "pinyin": py, "final": "", "open": 0.5,
                        "wide": 0.4, "round": 0.1, "is_speech": True})
            continue
        o, w, r = _final_shape(fin)
        out.append({"char": c, "pinyin": py, "final": fin,
                    "open": round(o, 3), "wide": round(w, 3), "round": round(r, 3),
                    "is_speech": True})
    return out


def assign_timeline(text: str, offset_ms: int, duration_ms: int) -> list[dict]:
    """给逐字口型分配时间轴。

    WordBoundary 给的是「词」级时间，这里按字均分到词内（中文词长多为 1~2 字，
    均分误差在 ±40ms 量级，肉眼不可辨），并跳过标点（标点不占用发音时间）。
    """
    shapes = text_to_shapes(text)
    speakable = [s for s in shapes if s["is_speech"]]
    n = len(speakable)
    if n == 0:
        return []
    step = duration_ms / n
    t = offset_ms
    idx = 0
    for s in shapes:
        if not s["is_speech"]:
            s["offset_ms"] = int(t)
            s["duration_ms"] = 0
            continue
        s["offset_ms"] = int(round(t))
        s["duration_ms"] = int(round(step))
        t += step
        idx += 1
    return shapes


def viseme_for_word(word: str, offset_ms: int, duration_ms: int) -> dict:
    """供 TTS 层调用：把一个词转成「口型帧数组」。"""
    return {
        "text": word,
        "offset_ms": int(offset_ms),
        "duration_ms": int(duration_ms),
        "frames": assign_timeline(word, offset_ms, duration_ms),
    }

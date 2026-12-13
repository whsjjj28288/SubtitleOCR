"""语音结果与 OCR 字幕的对齐。

策略（按优先级）：
1. 时间**重叠**：把与该字幕时间区间重叠的所有语音段落按时间拼接；
2. 时间**不重叠**：在 ``align_window`` 秒内找最近的语音段落；
3. 文本**相似度**：用 RapidFuzz 计算语音文本与 OCR 文本的相似度，作为参考强度。

对齐结果只写入 ``asr_*`` 字段，绝不修改 OCR 原文。
"""
from __future__ import annotations

import bisect
import logging
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from .dedupe_utils import normalize_text

LOG = logging.getLogger(__name__)


@dataclass
class AlignStats:
    total: int = 0
    overlap: int = 0
    nearest: int = 0
    matched: int = 0
    low_conf_covered: int = 0
    similarity_avg: float = 0.0
    filled: int = 0

    def to_dict(self) -> dict:
        return {
            "total": self.total,
            "overlap": self.overlap,
            "nearest": self.nearest,
            "matched": self.matched,
            "low_conf_covered": self.low_conf_covered,
            "similarity_avg": round(self.similarity_avg, 3),
            "filled": self.filled,
        }


def _words_in_window(chosen: list[dict], start: float, end: float) -> str:
    """用词级时间戳裁剪出落在字幕时间窗内的文本。"""
    words: list[tuple[float, str]] = []
    tolerance = 0.06
    for item in chosen:
        for word in item.get("words") or []:
            try:
                w_start = float(word.get("start", 0.0))
                w_end = float(word.get("end", w_start))
                text = str(word.get("word", "")).strip()
            except Exception:
                continue
            if not text:
                continue
            middle = (w_start + w_end) / 2.0
            if start - tolerance <= middle <= end + tolerance:
                words.append((w_start, text))
    if not words:
        return ""
    words.sort(key=lambda item: item[0])
    return _join_texts([text for _start, text in words])


def _join_texts(texts: list[str]) -> str:
    texts = [t.strip() for t in texts if t and t.strip()]
    if not texts:
        return ""
    cjk = sum(1 for ch in "".join(texts) if "\u4e00" <= ch <= "\u9fff")
    total = sum(1 for ch in "".join(texts) if not ch.isspace())
    if total and cjk / total > 0.4:
        return "".join(texts)
    return " ".join(texts)


def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def align_segments(
    ocr_segments: list[dict],
    asr_segments: list[dict],
    align_window: float = 1.2,
    align_threshold: float = 0.45,
) -> AlignStats:
    """就地给每条 OCR 字幕写入 asr_* 字段，返回统计。"""
    stats = AlignStats(total=len(ocr_segments))
    if not ocr_segments:
        return stats
    if not asr_segments:
        for seg in ocr_segments:
            seg.setdefault("asr_text", "")
            seg.setdefault("asr_score", 0.0)
            seg.setdefault("asr_similarity", 0.0)
            seg.setdefault("asr_match", False)
            seg.setdefault("asr_adopted", False)
        return stats

    asr_sorted = sorted(asr_segments, key=lambda s: float(s.get("start", 0.0)))
    sims: list[float] = []
    cursor = 0
    ordered = sorted(ocr_segments, key=lambda s: float(s.get("start", 0.0)))

    for seg in ordered:
        start = float(seg.get("start", 0.0))
        end = max(start, float(seg.get("end", start)))
        seg.setdefault("asr_adopted", False)

        # 语音段落可能很长（跨越多条字幕），因此按「区间」搜索而不是按起点：
        # 先跳过已经结束的段落，再收集起点在窗口内的后续段落。
        while cursor < len(asr_sorted) and float(asr_sorted[cursor].get("end", 0.0)) < start - align_window:
            cursor += 1
        candidates = []
        probe = cursor
        while probe < len(asr_sorted) and float(asr_sorted[probe].get("start", 0.0)) <= end + align_window:
            if float(asr_sorted[probe].get("end", 0.0)) >= start - align_window:
                candidates.append(asr_sorted[probe])
            probe += 1

        overlapping = [
            item for item in candidates
            if _overlap(start, end, float(item.get("start", 0)), float(item.get("end", 0))) > 0.05
        ]
        source = "overlap"
        chosen: list[dict]
        if overlapping:
            chosen = overlapping
            stats.overlap += 1
        else:
            best = None
            best_gap = None
            for item in candidates:
                item_start = float(item.get("start", 0.0))
                item_end = float(item.get("end", item_start))
                gap = max(0.0, item_start - end, start - item_end)
                if best_gap is None or gap < best_gap:
                    best_gap, best = gap, item
            if best is None or (best_gap is not None and best_gap > align_window):
                seg["asr_text"] = ""
                seg["asr_score"] = 0.0
                seg["asr_similarity"] = 0.0
                seg["asr_match"] = False
                seg["asr_start"] = 0.0
                seg["asr_end"] = 0.0
                seg["asr_source"] = ""
                continue
            chosen = [best]
            source = "nearest"
            stats.nearest += 1

        chosen.sort(key=lambda s: float(s.get("start", 0.0)))
        text = _words_in_window(chosen, start, end)
        if not text:
            text = _join_texts([str(item.get("text", "")) for item in chosen])
        scores = [float(item.get("probability", 0.0)) for item in chosen]
        score = max(scores) if scores else 0.0
        if len(scores) > 1:
            durations = [
                max(0.1, float(item.get("end", 0)) - float(item.get("start", 0))) for item in chosen
            ]
            total = sum(durations)
            score = sum(s * d for s, d in zip(scores, durations)) / total if total else score

        ocr_norm = normalize_text(seg.get("text", ""))
        asr_norm = normalize_text(text)
        if ocr_norm and asr_norm:
            similarity = fuzz.ratio(ocr_norm, asr_norm) / 100.0
        elif asr_norm:
            similarity = 0.0
        else:
            similarity = 0.0

        seg["asr_text"] = text
        seg["asr_score"] = round(score, 4)
        seg["asr_similarity"] = round(similarity, 4)
        seg["asr_match"] = bool(similarity >= align_threshold)
        seg["asr_start"] = round(float(chosen[0].get("start", 0.0)), 3)
        seg["asr_end"] = round(float(chosen[-1].get("end", 0.0)), 3)
        seg["asr_source"] = source
        sims.append(similarity)
        if text:
            stats.filled += 1
        if text and (seg.get("low_confidence") or not str(seg.get("text", "")).strip()):
            stats.low_conf_covered += 1

    stats.matched = sum(1 for s in ocr_segments if s.get("asr_match"))
    stats.similarity_avg = sum(sims) / len(sims) if sims else 0.0
    LOG.info(
        "语音对齐完成: 字幕 %d, 重叠 %d, 邻近 %d, 相似命中 %d, 低置信覆盖 %d, 平均相似度 %.2f",
        stats.total, stats.overlap, stats.nearest, stats.matched,
        stats.low_conf_covered, stats.similarity_avg,
    )
    return stats


def asr_rows(asr_segments: list[dict]) -> list[dict]:
    """语音结果转导出/调试用扁平行。"""
    rows = []
    for index, seg in enumerate(asr_segments, start=1):
        rows.append(
            {
                "index": index,
                "start": float(seg.get("start", 0.0)),
                "end": float(seg.get("end", 0.0)),
                "text": seg.get("text", ""),
                "probability": float(seg.get("probability", 0.0)),
                "language": seg.get("language", ""),
                "model": seg.get("model", ""),
            }
        )
    return rows


def apply_asr_replacements(
    segments: list[dict],
    min_similarity: float = 0.35,
    only_low_confidence: bool = True,
) -> list[dict]:
    """把语音参考填入低置信度/空 OCR 行，返回被替换的字幕列表。

    替换会把该行标记为「人工修改 + 采用语音参考」，原始 OCR 文本保留在 orig_text。
    """
    replaced: list[dict] = []
    for seg in segments:
        asr_text = str(seg.get("asr_text", "")).strip()
        if not asr_text:
            continue
        ocr_text = str(seg.get("text", "")).strip()
        low = bool(seg.get("low_confidence")) or not ocr_text
        if only_low_confidence and not low:
            continue
        if float(seg.get("asr_similarity", 0.0)) < min_similarity and ocr_text:
            continue
        if asr_text == ocr_text:
            continue
        seg.setdefault("orig_text", ocr_text)
        seg["text"] = asr_text
        seg["edited"] = True
        seg["asr_adopted"] = True
        replaced.append(seg)
    return replaced

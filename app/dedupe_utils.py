"""字幕去重合并。

不是简单相等去重：在时间窗口内用 RapidFuzz 相似度判断，把同一句字幕的多个 OCR
结果合并成一条，保留起止时间、最高置信度与全部原始片段。比较只发生在相邻、有限
窗口内，复杂度 O(n·k)，不会退化成 O(n²)。
"""
from __future__ import annotations

import logging
import re
import unicodedata
from typing import Iterable

from rapidfuzz import fuzz

LOG = logging.getLogger(__name__)

_PUNCT_RE = re.compile(r"[\s\u3000,，.。!！?？:：;；\"'“”‘’、·…—\-_~()（）\[\]【】<>《》|/\\]+")
_TAG_RE = re.compile(r"<[^>]{1,12}>")


def normalize_text(text: str) -> str:
    """归一化：全角转半角、去标点空白、大小写统一。"""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    text = _TAG_RE.sub("", text)
    text = _PUNCT_RE.sub("", text)
    return text.strip().lower()


def similarity(a: str, b: str) -> float:
    """0~1 文本相似度（归一化后比较，兼容包含关系）。"""
    na, nb = normalize_text(a), normalize_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
        if len(shorter) >= 2:
            return max(0.90, fuzz.ratio(na, nb) / 100.0)
    return max(fuzz.ratio(na, nb), fuzz.partial_ratio(na, nb) * 0.92) / 100.0


def clean_text(text: str) -> str:
    """轻量清理：压缩空白、去掉孤立控制字符，保留原意。"""
    if not text:
        return ""
    text = str(text).replace("\x00", "")
    text = re.sub(r"[ \t\u3000]{2,}", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text.strip()


def vote_text(fragments: list[str], scores: list[float]) -> tuple[str, float]:
    """同一字幕的多帧识别结果投票：相似文本聚类后按总分选代表。

    对复杂背景特别有效：某几帧被灯光/噪点干扰产生的短垃圾文本，通常只出现一次，
    而真实字幕会在多帧重复出现，因此按「簇内累计置信度 + 文本完整度」选更稳。
    """
    clusters: list[dict] = []
    for text, score in zip(fragments, scores):
        norm = normalize_text(text)
        if not norm:
            continue
        placed = False
        for cluster in clusters:
            if similarity(norm, cluster["norm"]) >= 0.86:
                cluster["score"] += max(0.0, float(score))
                cluster["count"] += 1
                cluster["best"] = max(cluster["best"], float(score))
                if len(norm) > len(cluster["norm"]):
                    cluster["norm"] = norm
                    cluster["text"] = text
                placed = True
                break
        if not placed:
            clusters.append(
                {"norm": norm, "text": text, "score": max(0.0, float(score)),
                 "count": 1, "best": max(0.0, float(score))}
            )
    if not clusters:
        return ("", 0.0)
    best = max(clusters, key=lambda c: (c["score"], c["count"], len(c["norm"])))
    return best["text"], best["best"]


def _better_text(a: str, b: str, score_a: float, score_b: float) -> str:
    if not a:
        return b
    if not b:
        return a
    na, nb = normalize_text(a), normalize_text(b)
    if na == nb:
        return a if len(a) <= len(b) else b
    if na in nb and len(nb) > len(na):
        return b
    if nb in na and len(na) > len(nb):
        return a
    if abs(score_a - score_b) > 0.08:
        return a if score_a > score_b else b
    return a if len(na) >= len(nb) else b


def _merge_asr_fragments(fragments: list[str]) -> str:
    """按顺序拼接相邻窗口的语音片段，去掉边界重叠字符。"""
    result = ""
    for fragment in fragments:
        text = (fragment or "").strip()
        if not text:
            continue
        if not result:
            result = text
            continue
        # 找最长后缀/前缀重叠（至少 2 个字符）
        overlap = 0
        limit = min(len(result), len(text))
        for size in range(limit, 1, -1):
            if result[-size:] == text[:size]:
                overlap = size
                break
        if overlap:
            result += text[overlap:]
        else:
            cjk = sum(1 for ch in result[-1:] + text[:1] if "\u4e00" <= ch <= "\u9fff")
            result += ("" if cjk else " ") + text
    return result


ASR_FIELDS = (
    "asr_text",
    "asr_score",
    "asr_similarity",
    "asr_match",
    "asr_adopted",
    "asr_start",
    "asr_end",
    "asr_source",
    "asr_model",
    "asr_language",
)


def _asr_fields(segment: dict) -> dict:
    return {key: segment.get(key, "" if key in ("asr_text", "asr_source", "asr_model", "asr_language")
                            else (0.0 if key in ("asr_score", "asr_similarity", "asr_start", "asr_end")
                                  else False))
            for key in ASR_FIELDS}


def merge_segments(
    segments: Iterable[dict],
    similarity_threshold: float = 0.82,
    merge_window: float = 0.40,
    min_text_length: int = 1,
    confidence_threshold: float = 0.62,
    asr_align_threshold: float = 0.45,
) -> list[dict]:
    """合并相邻相似字幕，返回按时间排序的最终字幕列表。"""
    raw = [dict(s) for s in segments if s is not None]
    if not raw:
        return []
    raw.sort(key=lambda s: (float(s.get("start", 0.0)), int(s.get("region", 0))))

    merged: list[dict] = []
    for seg in raw:
        text = clean_text(seg.get("text") or "")
        score = float(seg.get("confidence", 0.0) or 0.0)
        start = float(seg.get("start", 0.0))
        end = max(start, float(seg.get("end", start)))
        region = int(seg.get("region", 0))

        if normalize_text(text) and len(normalize_text(text)) < max(1, min_text_length):
            continue
        if not normalize_text(text):
            # 空白帧（字幕间隙）不产出条目
            continue

        target = None
        # 只和同区域的最后 3 条比较（时间有序，天然有界）
        for candidate in reversed(merged[-3:]):
            if int(candidate.get("region", 0)) != region:
                continue
            gap = start - float(candidate.get("end", 0.0))
            if gap > max(1.0, merge_window * 2.5):
                break
            sim = similarity(text, candidate.get("text", ""))
            same_time = gap <= merge_window
            if (same_time and sim >= similarity_threshold) or (same_time and sim >= 0.99):
                target = candidate
            break

        if target is None:
            merged.append(
                {
                    "id": 0,
                    "start": start,
                    "end": end,
                    "region": region,
                    "text": text,
                    "confidence": score,
                    "frame_index": int(seg.get("frame_index", 0)),
                    "low_confidence": score < confidence_threshold,
                    "edited": bool(seg.get("edited", False)),
                    "fragments": [text] if text else [],
                    "fragment_scores": [score] if text else [],
                    "frames": [int(seg.get("frame_index", 0))],
                    "image": seg.get("image", ""),
                    **_asr_fields(seg),
                    "asr_fragments": [seg.get("asr_text", "")] if seg.get("asr_text") else [],
                }
            )
            continue

        # 合并
        target["end"] = max(float(target.get("end", 0.0)), end)
        target["start"] = min(float(target.get("start", 0.0)), start)
        old_score = float(target.get("confidence", 0.0))
        target["text"] = _better_text(target.get("text", ""), text, old_score, score)
        if score > old_score:
            target["confidence"] = score
            target["frame_index"] = int(seg.get("frame_index", target.get("frame_index", 0)))
            if seg.get("image"):
                target["image"] = seg["image"]
        target["low_confidence"] = float(target.get("confidence", 0.0)) < confidence_threshold
        # 语音参考：保留相似度更高 / 有文本的一条，任一命中即视为采用
        new_sim = float(seg.get("asr_similarity", 0.0) or 0.0)
        old_sim = float(target.get("asr_similarity", 0.0) or 0.0)
        if (seg.get("asr_text") and not target.get("asr_text")) or new_sim > old_sim + 1e-6:
            for key in ("asr_text", "asr_score", "asr_similarity", "asr_match",
                        "asr_start", "asr_end", "asr_source", "asr_model", "asr_language"):
                if key in seg:
                    target[key] = seg[key]
        target["asr_adopted"] = bool(target.get("asr_adopted")) or bool(seg.get("asr_adopted"))
        fragment = str(seg.get("asr_text", "") or "").strip()
        if fragment:
            target.setdefault("asr_fragments", []).append(fragment)
        if text:
            target.setdefault("fragments", []).append(text)
            target.setdefault("fragment_scores", []).append(score)
        target.setdefault("frames", []).append(int(seg.get("frame_index", 0)))

    # 同一区域内不允许时间重叠
    by_region: dict[int, list[dict]] = {}
    for item in merged:
        by_region.setdefault(int(item.get("region", 0)), []).append(item)
    final: list[dict] = []
    for region_items in by_region.values():
        region_items.sort(key=lambda s: float(s["start"]))
        for i in range(len(region_items) - 1):
            if float(region_items[i]["end"]) > float(region_items[i + 1]["start"]):
                region_items[i]["end"] = max(
                    float(region_items[i]["start"]) + 0.1, float(region_items[i + 1]["start"]) - 0.02
                )
        final.extend(region_items)

    final.sort(key=lambda s: (float(s["start"]), int(s.get("region", 0))))
    for i, item in enumerate(final, start=1):
        item["id"] = i
        fragments = item.get("fragments") or []
        scores = item.get("fragment_scores") or []
        if fragments and len(fragments) > 1 and len(fragments) == len(scores):
            text, best = vote_text(fragments, scores)
            if text:
                item["text"] = text
                item["confidence"] = max(float(item.get("confidence", 0.0)), best)
                item["low_confidence"] = float(item["confidence"]) < confidence_threshold
        item["text"] = clean_text(item.get("text", ""))
        item["duration"] = max(0.0, float(item["end"]) - float(item["start"]))
        fragments = [f for f in (item.pop("asr_fragments", None) or []) if f]
        if fragments:
            item["asr_text"] = _merge_asr_fragments(fragments)
        asr_text = str(item.get("asr_text", "") or "").strip()
        if asr_text:
            ocr_norm = normalize_text(item["text"])
            asr_norm = normalize_text(asr_text)
            asr_sim = fuzz.ratio(ocr_norm, asr_norm) / 100.0 if ocr_norm and asr_norm else 0.0
            item["asr_similarity"] = round(asr_sim, 4)
            item["asr_match"] = bool(asr_sim >= asr_align_threshold)
        else:
            item["asr_text"] = ""
            item["asr_similarity"] = 0.0
            item["asr_match"] = False
        if "asr_enabled" not in item:
            item["asr_enabled"] = bool(item.get("asr_text") or item.get("asr_model"))
    return final


def low_confidence_count(segments: Iterable[dict]) -> int:
    return sum(1 for s in segments if s.get("low_confidence"))


def apply_edits(segments: list[dict], edits: dict[int, str]) -> int:
    """把人工修改写回字幕列表，返回修改条数。"""
    changed = 0
    for seg in segments:
        seg_id = int(seg.get("id", 0))
        if seg_id in edits:
            new_text = edits[seg_id]
            if new_text != seg.get("text", ""):
                seg["text"] = new_text
                seg["edited"] = True
                changed += 1
    return changed


def segments_to_rows(segments: Iterable[dict]) -> list[dict]:
    """转换成导出用的扁平行。"""
    rows: list[dict] = []
    for seg in segments:
        rows.append(
            {
                "index": int(seg.get("id", 0)),
                "start": float(seg.get("start", 0.0)),
                "end": float(seg.get("end", 0.0)),
                "duration": round(max(0.0, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0))), 3),
                "text": seg.get("text", ""),
                "confidence": round(float(seg.get("confidence", 0.0)), 4),
                "region": int(seg.get("region", 0)) + 1,
                "frame_index": int(seg.get("frame_index", 0)),
                "low_confidence": bool(seg.get("low_confidence")),
                "edited": bool(seg.get("edited")),
                "fragments": " | ".join(seg.get("fragments") or []),
                "asr_text": seg.get("asr_text", ""),
                "asr_score": round(float(seg.get("asr_score", 0.0) or 0.0), 4),
                "asr_similarity": round(float(seg.get("asr_similarity", 0.0) or 0.0), 4),
                "asr_model": seg.get("asr_model", ""),
                "asr_language": seg.get("asr_language", ""),
                "asr_adopted": bool(seg.get("asr_adopted")),
                "asr_enabled": bool(seg.get("asr_enabled")),
            }
        )
    return rows

"""困难样本评测：对比不同档位在繁忙背景下的识别准确率与耗时。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rapidfuzz import fuzz  # noqa: E402

from app import pipeline, video_utils  # noqa: E402
from app.config import manager  # noqa: E402

VIDEO = ROOT / "build" / "test_media" / "test_hard.mp4"
PHRASES = [
    "大家好，欢迎收看本期节目",
    "今天我们聊聊本地字幕识别",
    "所有处理都在你的电脑上完成",
    "视频不会上传到任何服务器",
    "框选字幕区域后即可开始识别",
    "静态画面会自动跳过，节省时间",
    "识别结果可以导出为 SRT 字幕",
    "也可以导出 CSV 或 Excel 表格",
    "支持人工校对，修改后自动标记",
    "感谢观看，记得点赞收藏",
]
START, DUR, GAP = 0.6, 3.2, 0.45


def evaluate(segments: list[dict]) -> tuple[float, list[tuple[str, str, float]]]:
    details = []
    total = 0.0
    for i, phrase in enumerate(PHRASES):
        start = START + i * (DUR + GAP)
        end = start + DUR
        best_text, best_score = "", 0.0
        for seg in segments:
            overlap = min(end, seg["end"]) - max(start, seg["start"])
            if overlap <= 0.2:
                continue
            score = fuzz.ratio(phrase, seg.get("text", "")) / 100.0
            if score > best_score:
                best_score, best_text = score, seg.get("text", "")
        total += best_score
        details.append((phrase, best_text, best_score))
    return total / len(PHRASES), details


def main() -> int:
    profile = sys.argv[1] if len(sys.argv) > 1 else "balanced"
    cfgm = manager()
    cfgm.set_profile(profile)
    cfg = cfgm.effective()
    cfg["ocr"] = dict(cfg["ocr"])
    cfg["ocr"]["cpu_threads"] = 4
    regions = [video_utils.Region(0, 0.06, 0.80, 0.88, 0.12)]
    options = pipeline.PipelineOptions(str(VIDEO), regions, cfg, use_cache=False, force_rerun=True)
    t0 = time.perf_counter()
    result = pipeline.Pipeline(options, on_progress=None, on_log=lambda m: None).run()
    elapsed = time.perf_counter() - t0
    acc, details = evaluate(result.segments)
    stats = result.perf or {}
    counters = stats.get("counters", {})
    print(f"\n=== profile={profile} ===")
    print(f"耗时 {elapsed:.1f}s | 候选 {len(result.segments)} 条 | "
          f"解码帧 {int(counters.get('frames_scanned', 0))} | "
          f"OCR {int(counters.get('ocr_calls', 0))} | 空白跳过 {int(counters.get('blank_skipped', 0))}")
    print(f"句级平均准确率（模糊匹配）: {acc * 100:.1f}%")
    for phrase, text, score in details:
        flag = "OK " if score >= 0.9 else ("~~ " if score >= 0.6 else "XX ")
        print(f"  {flag}{score * 100:5.1f}%  GT={phrase!r}  OCR={text!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

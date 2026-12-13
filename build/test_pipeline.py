"""端到端流水线测试：扫描 → OCR → 合并 → 导出，并打印进度与性能报告。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import export_utils, pipeline, video_utils  # noqa: E402
from app.config import manager  # noqa: E402

VIDEO = ROOT / "build" / "test_media" / "test_subtitle.mp4"
OUT = ROOT / "build" / "test_out"


def main() -> int:
    profile = sys.argv[1] if len(sys.argv) > 1 else "balanced"
    force = "--force" in sys.argv
    cfgm = manager()
    cfgm.set_profile(profile)
    cfg = cfgm.effective()
    cfg["ocr"] = dict(cfg["ocr"])
    cfg["ocr"]["cpu_threads"] = 4
    print("档位:", profile, "scan_fps:", round(cfgm.scan_fps(), 2))

    regions = [video_utils.Region(0, 0.06, 0.80, 0.88, 0.12)]
    options = pipeline.PipelineOptions(str(VIDEO), regions, cfg, use_cache=True, force_rerun=force)
    last = {"t": 0.0}

    def on_progress(state):
        now = time.perf_counter()
        if now - last["t"] < 0.4 and not state.finished:
            return
        last["t"] = now
        d = state.display()
        print(
            f"[{state.stage_label}] {d['done']} {d['left']} | {d['frame']} | "
            f"{d['video']} | {d['eta']} | {d['elapsed']} | {d['total']} | 候选 "
            f"{state.counters.get('candidates', 0)}"
        )

    t0 = time.perf_counter()
    result = pipeline.Pipeline(options, on_progress=on_progress, on_log=lambda m: print("  ·", m)).run()
    dt = time.perf_counter() - t0
    print(f"\n结果: {len(result.segments)} 条字幕, 取消={result.cancelled}, 缓存={result.from_cache}, "
          f"耗时 {dt:.1f}s")
    for seg in result.segments[:20]:
        print(f"  {seg['start']:6.2f}-{seg['end']:6.2f} r{seg['region']} "
              f"conf={seg['confidence']:.2f} low={seg['low_confidence']} {seg['text']!r}")

    OUT.mkdir(parents=True, exist_ok=True)
    rows = json.loads(json.dumps(result.segments))
    files = pipeline.export_rows(rows, ["csv", "xlsx", "srt", "txt"], OUT, f"{profile}_字幕",
                                 on_progress=lambda s: None, on_log=lambda m: print("  ·", m))
    print("导出:", files)
    if result.perf:
        print("\n" + json.dumps({k: v for k, v in result.perf.items()
                                 if k in ("stage_seconds", "counters", "avg_ocr_seconds",
                                          "naive_estimate_seconds", "actual_seconds",
                                          "estimated_saved_seconds", "estimated_saved_percent")},
                                ensure_ascii=False, indent=2))
    (OUT / f"result_{profile}.json").write_text(
        json.dumps({"segments": result.segments, "perf": result.perf}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

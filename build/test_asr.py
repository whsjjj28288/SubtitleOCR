"""语音辅助端到端测试：ASR、对齐、合并、字段、无音轨降级。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import pipeline, video_utils  # noqa: E402
from app.config import manager  # noqa: E402

SPEECH = ROOT / "build" / "test_media" / "test_speech.mp4"
SILENT = ROOT / "build" / "test_media" / "test_subtitle.mp4"


def build_cfg(profile: str, model: str, enabled: bool = True):
    cfgm = manager()
    cfgm.set_profile(profile)
    cfg = cfgm.effective()
    cfg["asr"] = dict(cfg.get("asr") or {})
    cfg["asr"].update(
        {
            "enabled": enabled,
            "model": model,
            "language": "zh",
            "cpu_threads": 4,
            "beam_size": 1,
        }
    )
    cfg["ocr"] = dict(cfg.get("ocr") or {})
    cfg["ocr"]["cpu_threads"] = 4
    return cfg


def run(video: Path, cfg: dict, label: str, use_cache: bool = False):
    regions = [video_utils.Region(0, 0.06, 0.80, 0.88, 0.12)]
    options = pipeline.PipelineOptions(str(video), regions, cfg, use_cache=use_cache, force_rerun=True)
    stages = []
    t0 = time.perf_counter()
    result = pipeline.Pipeline(
        options,
        on_progress=lambda s: stages.append((s.stage, round(s.overall, 3), s.frame_text)),
        on_log=lambda m: None,
    ).run()
    elapsed = time.perf_counter() - t0
    meta = result.asr_meta or {}
    print(f"\n=== {label} ===")
    print(f"耗时 {elapsed:.1f}s | 字幕 {len(result.segments)} | 语音 {len(result.asr_segments or [])} 段 | "
          f"meta={ {k: meta.get(k) for k in ('enabled','model','language','segments','cached','skipped_reason')} }")
    if stages:
        print("阶段序列:", [s[0] for s in stages if s[0]][:8], "...")
    shown = 0
    for seg in result.segments:
        if seg.get("asr_text") or shown < 3:
            print(f"  {seg['start']:6.2f}-{seg['end']:6.2f} conf={seg['confidence']:.2f} "
                  f"OCR={seg['text']!r}")
            print(f"       ASR={seg.get('asr_text','')!r} sim={seg.get('asr_similarity',0):.2f} "
                  f"match={seg.get('asr_match')} adopted={seg.get('asr_adopted')}")
            shown += 1
        if shown >= 12:
            break
    return result


def main() -> int:
    model = sys.argv[1] if len(sys.argv) > 1 else "tiny"
    cfg = build_cfg("balanced", model, enabled=True)
    result = run(SPEECH, cfg, f"有音轨 + 语音({model})")
    filled = sum(1 for s in result.segments if s.get("asr_text"))
    print(f"有语音参考的字幕: {filled}/{len(result.segments)}")

    # 导出字段
    from app import dedupe_utils, export_utils
    rows = dedupe_utils.segments_to_rows(result.segments)
    print("导出字段示例:", {k: rows[0].get(k) for k in
                          ("text", "asr_text", "asr_score", "asr_model", "asr_language",
                           "asr_enabled", "asr_adopted")})
    out = ROOT / "build" / "test_out"
    out.mkdir(parents=True, exist_ok=True)
    export_utils.export_csv(out / "asr_test.csv", rows)
    print("CSV 头:", (out / "asr_test.csv").read_text(encoding="utf-8-sig").splitlines()[0])

    # 无音轨降级
    cfg2 = build_cfg("balanced", model, enabled=True)
    result2 = run(SILENT, cfg2, "无音轨 + 开启语音（应自动跳过）")
    print("无音轨时 OCR 字幕数:", len(result2.segments),
          "语音跳过原因:", result2.asr_meta.get("skipped_reason"))
    return 0 if result.segments and filled > 0 and len(result2.segments) > 0 else 1


if __name__ == "__main__":
    sys.exit(main())

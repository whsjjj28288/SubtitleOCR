"""ASR 增量自测 v2：强制重跑以验证语音缓存、取消、模型缺失降级。"""
from __future__ import annotations

import shutil
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import align_utils, asr_utils, export_utils, pipeline, video_utils  # noqa: E402
from app.config import manager  # noqa: E402

VIDEO = ROOT / "build" / "test_media" / "test_speech.mp4"


def cfg_for(model: str, enabled: bool = True):
    cfg = manager().effective()
    cfg["asr"] = dict(cfg.get("asr") or {})
    cfg["asr"].update({"enabled": enabled, "model": model, "language": "zh", "cpu_threads": 4})
    cfg["ocr"] = dict(cfg.get("ocr") or {})
    cfg["ocr"]["cpu_threads"] = 4
    return cfg


def run(cfg, label: str):
    regions = [video_utils.Region(0, 0.06, 0.80, 0.88, 0.12)]
    t0 = time.perf_counter()
    result = pipeline.Pipeline(
        pipeline.PipelineOptions(str(VIDEO), regions, cfg, use_cache=True, force_rerun=True)
    ).run()
    return result, time.perf_counter() - t0


def main() -> int:
    ok = True
    asr_utils.AsrCache(str(VIDEO)).clear()
    print("=== 1. 首次运行（转写）===")
    result, elapsed = run(cfg_for("base"), "first")
    meta = result.asr_meta or {}
    print(f"耗时 {elapsed:.1f}s 字幕 {len(result.segments)} 语音段 {len(result.asr_segments or [])} "
          f"cached={meta.get('cached')} model={meta.get('model')}")
    if not result.segments or meta.get("cached"):
        ok = False

    print("\n=== 2. 强制重跑（OCR 重算，语音应命中缓存）===")
    result2, elapsed2 = run(cfg_for("base"), "second")
    meta2 = result2.asr_meta or {}
    counters2 = (result2.perf or {}).get("counters") or {}
    print(f"耗时 {elapsed2:.1f}s cached={meta2.get('cached')} 语音段 {len(result2.asr_segments or [])} "
          f"asr_cache_hits={counters2.get('asr_cache_hits')}")
    if not meta2.get("cached") or not counters2.get("asr_cache_hits"):
        ok = False

    print("\n=== 3. small 未安装应回退 base ===")
    result3, elapsed3 = run(cfg_for("small"), "small")
    meta3 = result3.asr_meta or {}
    print(f"耗时 {elapsed3:.1f}s 请求 small -> 实际 {meta3.get('model')} cached={meta3.get('cached')}")
    if meta3.get("model") != "base":
        ok = False

    print("\n=== 4. 语音识别取消：保留已完成段 ===")
    cache = asr_utils.AsrCache(str(VIDEO))
    audio = cache.audio_path
    event = threading.Event()
    engine = asr_utils.AsrEngine(cfg_for("base")["asr"])
    threading.Timer(3.0, event.set).start()
    asr_result = engine.transcribe(audio, cancel_event=event)
    print(f"cancelled={asr_result.cancelled} 已完成段={len(asr_result.segments)}"
          "（短音频可能尚未产出首段，取消仍会保留已产出部分）")
    if not asr_result.cancelled:
        ok = False

    print("\n=== 5. 模型目录缺失：可用性检查应返回 False ===")
    asr_dir = ROOT / "models" / "asr"
    backup = ROOT / "models" / "asr__off"
    moved = False
    try:
        if asr_dir.exists():
            asr_dir.rename(backup)
            moved = True
        available, reason = asr_utils.is_asr_available(cfg_for("base"))
        print(f"available={available} reason={reason}")
        if available:
            ok = False
    finally:
        if moved and backup.exists():
            backup.rename(asr_dir)

    print("\n=== 6. SRT 低置信度替换 ===")
    segments = [dict(s) for s in result2.segments]
    for seg in segments[:2]:
        seg["low_confidence"] = True
        seg["confidence"] = 0.2
        seg["text"] = "识别错字示例"
        seg["asr_text"] = "这是语音参考文本"
        seg["asr_similarity"] = 0.2
    replaced = align_utils.apply_asr_replacements(segments, min_similarity=0.0)
    out = ROOT / "build" / "test_out" / "asr_replace.srt"
    out.parent.mkdir(parents=True, exist_ok=True)
    export_utils.export_srt(out, [dict(id=i + 1, start=s["start"], end=s["end"],
                                       text=s["text"], confidence=s.get("confidence", 0))
                                  for i, s in enumerate(segments)])
    text = out.read_text(encoding="utf-8-sig")
    print(f"替换 {len(replaced)} 条；SRT 含替换文本: {'这是语音参考文本' in text}")
    if not replaced or "这是语音参考文本" not in text:
        ok = False

    print("\n=== 7. 性能日志含语音阶段 ===")
    stages = (result.perf or {}).get("stage_seconds") or {}
    print("阶段:", {k: stages.get(k) for k in ("audio_extract", "asr", "scan", "ocr", "merge")})
    if "asr" not in stages or "audio_extract" not in stages:
        ok = False

    print("\nRESULT", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

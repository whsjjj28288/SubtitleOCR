"""OCR 单帧冒烟测试：验证 ffmpeg 抽帧 + 裁剪 + 预处理 + PaddleOCR 全链路。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import ocr_utils, preprocess_utils, video_utils  # noqa: E402
from app.config import manager  # noqa: E402

VIDEO = ROOT / "build" / "test_media" / "test_subtitle.mp4"


def main() -> int:
    cfg = manager().effective()
    print("视频:", VIDEO)
    info = video_utils.probe_video(VIDEO)
    print("探测:", info.summary())
    frame = video_utils.extract_frame(VIDEO, 1.6)
    if frame is None:
        print("抽帧失败")
        return 1
    print("帧尺寸:", frame.shape)
    region = video_utils.Region(0, 0.06, 0.80, 0.88, 0.12)
    rect = region.to_rect(info.width, info.height)
    print("裁剪区域:", rect)
    crop = video_utils.crop_rect(frame, rect)
    import cv2

    out_dir = ROOT / "build" / "test_out"
    out_dir.mkdir(exist_ok=True)
    cv2.imwrite(str(out_dir / "crop.png"), crop)
    prep = preprocess_utils.preprocess_crop(crop, cfg["preprocess"])
    assert prep is not None
    cv2.imwrite(str(out_dir / "crop_prep.png"), prep.image)
    print("预处理后:", prep.image.shape, "sharpness", round(prep.sharpness, 1))

    engine_cfg = dict(cfg["ocr"])
    engine_cfg["cpu_threads"] = 6
    engine = ocr_utils.create_engine(engine_cfg)
    print("引擎:", engine.name)
    t0 = time.perf_counter()
    engine.load()
    print(f"加载耗时 {time.perf_counter() - t0:.2f}s")
    print(f"预热耗时 {engine.warmup():.2f}s")
    t0 = time.perf_counter()
    res = engine.recognize(prep.image)
    dt = time.perf_counter() - t0
    print(f"识别耗时 {dt * 1000:.0f} ms")
    print("文本:", repr(res.text))
    print("置信度:", round(res.score, 3), "行数:", len(res.lines))
    return 0 if res.text else 2


if __name__ == "__main__":
    sys.exit(main())

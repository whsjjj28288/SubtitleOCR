"""核心纯逻辑单元测试：进度、去重、对齐、导出。

不需要 Qt / Paddle / FFmpeg，CI 中可直接运行：
    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.align_utils import align_segments  # noqa: E402
from app.dedupe_utils import merge_segments, segments_to_rows  # noqa: E402
from app.export_utils import EXPORT_FIELDS, export_csv, export_srt  # noqa: E402
from app.progress_utils import (  # noqa: E402
    STAGE_MERGE,
    STAGE_OCR,
    STAGE_SCAN,
    ProgressTracker,
    format_clock,
    format_duration_cn,
)


class ProgressTest(unittest.TestCase):
    def test_formats(self) -> None:
        self.assertEqual(format_clock(3725), "01:02:05")
        self.assertEqual(format_clock(65), "01:05")
        self.assertEqual(format_duration_cn(205), "3 分 25 秒")
        self.assertEqual(format_duration_cn(3661), "1 小时 1 分 1 秒")

    def test_overall_and_eta(self) -> None:
        tracker = ProgressTracker(
            [STAGE_SCAN, STAGE_OCR, STAGE_MERGE],
            {STAGE_SCAN: 0.5, STAGE_OCR: 0.4, STAGE_MERGE: 0.1},
        )
        tracker.begin_stage(STAGE_SCAN, units_total=10, video_total=10)
        tracker.update_stage(units_done=5, video_time=5)
        mid = tracker.overall
        self.assertAlmostEqual(mid, 0.25, places=2)
        tracker.update_stage(units_done=10, video_time=10)
        tracker.end_stage()

        tracker.begin_stage(STAGE_OCR, units_total=4)
        for _ in range(6):
            tracker.add_sample(0.5)
        tracker.update_stage(units_done=2)
        snap = tracker.snapshot()
        self.assertGreaterEqual(snap.overall, mid)
        self.assertIsNotNone(snap.eta)
        self.assertAlmostEqual(snap.eta or 0, 1.0, delta=0.6)
        self.assertIn("已完成", snap.display()["done"])


class DedupeTest(unittest.TestCase):
    def test_merge_similar_and_low_confidence(self) -> None:
        raw = [
            {"start": 0.0, "end": 2.0, "text": "你好世界", "confidence": 0.9, "region": 0,
             "frame_index": 1},
            {"start": 2.0, "end": 4.0, "text": "你好世界", "confidence": 0.8, "region": 0,
             "frame_index": 2},
            {"start": 4.0, "end": 6.0, "text": "完全不同的句子", "confidence": 0.3, "region": 0,
             "frame_index": 3},
        ]
        merged = merge_segments(raw, similarity_threshold=0.8, merge_window=0.5,
                                confidence_threshold=0.6)
        self.assertEqual(len(merged), 2)
        self.assertAlmostEqual(merged[0]["end"], 4.0)
        self.assertFalse(merged[0]["low_confidence"])
        self.assertTrue(merged[1]["low_confidence"])

    def test_merge_keeps_asr_reference(self) -> None:
        raw = [
            {"start": 0.0, "end": 2.0, "text": "你好世界", "confidence": 0.9, "region": 0,
             "asr_text": "你好世界", "asr_similarity": 0.9, "asr_score": 0.8,
             "asr_model": "base", "asr_language": "zh", "asr_adopted": False},
            {"start": 2.0, "end": 4.0, "text": "你好世界", "confidence": 0.8, "region": 0,
             "asr_text": "你好世界", "asr_similarity": 0.9, "asr_score": 0.8,
             "asr_model": "base", "asr_language": "zh", "asr_adopted": False},
        ]
        merged = merge_segments(raw, similarity_threshold=0.8, asr_align_threshold=0.4)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["asr_text"], "你好世界")
        self.assertTrue(merged[0]["asr_match"])
        rows = segments_to_rows(merged)
        self.assertTrue(rows[0]["asr_enabled"])
        self.assertIn("asr_text", rows[0])


class AlignTest(unittest.TestCase):
    def test_overlap_and_word_window(self) -> None:
        ocr = [{"start": 0.0, "end": 2.0, "text": "你好世界", "low_confidence": False}]
        asr = [{
            "start": 0.0, "end": 4.0, "text": "你好世界再见",
            "probability": 0.9,
            "words": [
                {"start": 0.2, "end": 0.6, "word": "你好"},
                {"start": 0.6, "end": 1.4, "word": "世界"},
                {"start": 3.0, "end": 3.6, "word": "再见"},
            ],
        }]
        stats = align_segments(ocr, asr, align_window=1.2, align_threshold=0.4)
        self.assertEqual(ocr[0]["asr_text"], "你好世界")
        self.assertGreaterEqual(ocr[0]["asr_similarity"], 0.99)
        self.assertTrue(ocr[0]["asr_match"])
        self.assertEqual(stats.overlap, 1)

    def test_nearest_window(self) -> None:
        ocr = [{"start": 10.0, "end": 12.0, "text": "下一句", "low_confidence": True}]
        asr = [{"start": 12.5, "end": 14.0, "text": "下一句", "probability": 0.7,
                "words": [{"start": 12.6, "end": 13.8, "word": "下一句"}]}]
        stats = align_segments(ocr, asr, align_window=1.2, align_threshold=0.4)
        self.assertEqual(ocr[0]["asr_text"], "下一句")
        self.assertEqual(stats.nearest, 1)
        self.assertTrue(ocr[0]["asr_match"])


class ExportTest(unittest.TestCase):
    def test_csv_and_srt_fields(self) -> None:
        rows = segments_to_rows([
            {
                "id": 1, "start": 0.5, "end": 2.5, "text": "示例字幕", "confidence": 0.9,
                "region": 0, "frame_index": 3, "low_confidence": False, "edited": True,
                "fragments": ["示例字幕"],
                "asr_text": "示例字幕", "asr_score": 0.8, "asr_similarity": 1.0,
                "asr_model": "base", "asr_language": "zh",
                "asr_enabled": True, "asr_adopted": True,
            }
        ])
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "out.csv"
            export_csv(csv_path, rows)
            header = csv_path.read_text(encoding="utf-8-sig").splitlines()[0]
            for label in ("语音参考文本", "语音置信度", "语音模型档位", "语音语言",
                          "是否启用语音辅助", "是否采用语音参考"):
                self.assertIn(label, header)

            srt_path = Path(tmp) / "out.srt"
            export_srt(srt_path, rows)
            content = srt_path.read_text(encoding="utf-8-sig")
            self.assertIn("00:00:00,500 --> 00:00:02,500", content)
            self.assertIn("示例字幕", content)
            self.assertEqual(EXPORT_FIELDS[-1][1], "是否采用语音参考")


if __name__ == "__main__":
    unittest.main()

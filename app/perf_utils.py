"""性能档位、阶段计时与性能日志。

* 档位定义在 config.PERF_PROFILES；
* 本模块负责运行期统计：各阶段耗时、平均单帧 OCR 耗时、跳过帧数、缓存命中数，
  并在结束时给出「相比朴素全量逐帧 OCR 估算节省时间」；
* 统计结果可导出为 JSON，便于横向比较不同档位。
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .paths import APP_VERSION, PIPELINE_VERSION, logs_root

LOG = logging.getLogger(__name__)

STAGE_NAMES = ("probe", "scan", "preprocess", "ocr", "merge", "export", "total")


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class PerformanceMonitor:
    """线程安全的阶段计时与计数器。"""

    def __init__(self, profile: str = "balanced", config: dict | None = None) -> None:
        self.profile = profile
        self.config = config or {}
        self._stage_seconds: dict[str, float] = {}
        self._counters: dict[str, float] = {}
        self._ocr_times: list[float] = []
        self._started_at = time.perf_counter()
        self._finished_at: float | None = None
        self._meta: dict[str, Any] = {}
        self._events: list[str] = []

    # -- 计时 ---------------------------------------------------------------
    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        finally:
            self.add_stage(name, time.perf_counter() - start)

    def add_stage(self, name: str, seconds: float) -> None:
        self._stage_seconds[name] = self._stage_seconds.get(name, 0.0) + max(0.0, seconds)

    # -- 计数 ---------------------------------------------------------------
    def bump(self, key: str, value: float = 1) -> None:
        self._counters[key] = self._counters.get(key, 0.0) + value

    def set(self, key: str, value: float) -> None:
        self._counters[key] = value

    def counter(self, key: str, default: float = 0) -> float:
        return self._counters.get(key, default)

    def record_ocr(self, seconds: float) -> None:
        if seconds >= 0:
            self._ocr_times.append(seconds)
            self.bump("ocr_calls")
            self.bump("ocr_seconds", seconds)

    def mark_finished(self) -> None:
        if self._finished_at is None:
            self._finished_at = time.perf_counter()

    def event(self, message: str) -> None:
        self._events.append(f"[{time.strftime('%H:%M:%S')}] {message}")
        LOG.info("perf: %s", message)

    def set_meta(self, **kwargs: Any) -> None:
        self._meta.update(kwargs)

    # -- 汇总 ---------------------------------------------------------------
    @property
    def elapsed(self) -> float:
        end = self._finished_at if self._finished_at is not None else time.perf_counter()
        return max(0.0, end - self._started_at)

    def avg_ocr_seconds(self) -> float | None:
        if not self._ocr_times:
            return None
        return sum(self._ocr_times) / len(self._ocr_times)

    def median_ocr_seconds(self) -> float | None:
        if not self._ocr_times:
            return None
        ordered = sorted(self._ocr_times)
        return ordered[len(ordered) // 2]

    def stage_seconds(self) -> dict[str, float]:
        data = {k: round(v, 3) for k, v in self._stage_seconds.items()}
        data["total"] = round(self.elapsed, 3)
        return data

    def naive_estimate_seconds(
        self,
        duration: float,
        frame_interval: float,
        region_count: int = 1,
    ) -> float | None:
        """朴素实现估算：整段视频按基础间隔逐帧裁剪 + 逐帧 OCR。

        公平起见，保留本次的启动/解码/合并等固定开销，只把「OCR 计算量」
        替换成朴素实现（时长/间隔 × 区域数 次），这样短测试片段上也不会
        出现「优化后更慢」的失真结论。
        """
        avg = self.median_ocr_seconds()
        if avg is None or duration <= 0:
            return None
        naive_frames = max(1.0, duration / max(0.1, frame_interval)) * max(1, region_count)
        naive_ocr = naive_frames * avg
        our_ocr_work = self._stage_seconds.get("ocr", 0.0) + self._stage_seconds.get("preprocess", 0.0)
        fixed = self.elapsed - our_ocr_work
        return max(self.elapsed, fixed + naive_ocr)

    def report(self, duration: float = 0.0, region_count: int = 1) -> dict[str, Any]:
        avg = self.avg_ocr_seconds()
        naive = self.naive_estimate_seconds(duration, float(self.config.get("frame_interval", 1.0)), region_count)
        actual = self.elapsed
        saved = max(0.0, (naive - actual)) if naive else None
        saved_pct = (saved / naive) if naive else None
        return {
            "app_version": APP_VERSION,
            "pipeline_version": PIPELINE_VERSION,
            "profile": self.profile,
            "profile_label": self._meta.get("profile_label", self.profile),
            "generated_at": _now_iso(),
            "video": self._meta.get("video", ""),
            "video_duration": round(duration, 3),
            "regions": region_count,
            "stage_seconds": self.stage_seconds(),
            "counters": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in self._counters.items()},
            "avg_ocr_seconds": round(avg, 4) if avg is not None else None,
            "ocr_frame_count": len(self._ocr_times),
            "naive_estimate_seconds": round(naive, 2) if naive else None,
            "actual_seconds": round(actual, 2),
            "estimated_saved_seconds": round(saved, 2) if saved is not None else None,
            "estimated_saved_percent": round(saved_pct * 100, 1) if saved_pct is not None else None,
            "settings": {
                "frame_interval": self.config.get("frame_interval"),
                "dense_factor": self.config.get("dense_factor"),
                "scan_fps": self._meta.get("scan_fps"),
                "diff_threshold": (self.config.get("scan") or {}).get("diff_threshold"),
                "det_limit_side_len": (self.config.get("ocr") or {}).get("det_limit_side_len"),
                "rec_batch_num": (self.config.get("ocr") or {}).get("rec_batch_num"),
                "cpu_threads": self._meta.get("cpu_threads"),
                "preprocess": self.config.get("preprocess"),
                "asr": self.config.get("asr"),
                "asr_enabled": self._meta.get("asr_enabled"),
                "asr_model": self._meta.get("asr_model"),
            },
            "environment": self._meta.get("environment", {}),
            "events": self._events[-200:],
        }

    def summary_text(self, report: dict[str, Any] | None = None) -> str:
        report = report or self.report()
        counters = report.get("counters", {})
        stage_seconds = report.get("stage_seconds", {})
        avg = report.get("avg_ocr_seconds")
        lines = [
            f"性能档位: {report.get('profile_label')} ({report.get('profile')})",
            f"视频时长: {report.get('video_duration')} 秒, 区域数: {report.get('regions')}",
            f"总耗时: {report.get('actual_seconds')} 秒",
            "阶段耗时: " + ", ".join(f"{k}={v}s" for k, v in stage_seconds.items()),
            (
                "平均单帧 OCR: "
                + (f"{avg * 1000:.0f} ms" if avg is not None else "无")
                + f" (样本 {report.get('ocr_frame_count')})"
            ),
            (
                "语音: 启用 {asr_on} / 语音段 {asr_seg} / 语音缓存命中 {asr_hit} / 音频提取 {audio}s / 语音耗时 {asr_s}s".format(
                    asr_on="是" if counters.get("asr_enabled") else "否",
                    asr_seg=int(counters.get("asr_segments", 0)),
                    asr_hit=int(counters.get("asr_cache_hits", 0)),
                    audio=stage_seconds.get("audio_extract", 0),
                    asr_s=stage_seconds.get("asr", 0),
                )
            ),
            (
                "计数: 扫描帧 {scan} / 静态跳过 {skip} / OCR {ocr} / 缓存命中 {hit} / 失败 {fail}".format(
                    scan=int(counters.get("frames_scanned", 0)),
                    skip=int(counters.get("static_skipped", 0)),
                    ocr=int(counters.get("ocr_candidates", 0)),
                    hit=int(counters.get("cache_hits", 0)),
                    fail=int(counters.get("ocr_failures", 0)),
                )
            ),
        ]
        if report.get("naive_estimate_seconds"):
            lines.append(
                "朴素实现估算: {naive}s，预计节省 {saved}s（约 {pct}%，内部基准估算）".format(
                    naive=report["naive_estimate_seconds"],
                    saved=report.get("estimated_saved_seconds"),
                    pct=report.get("estimated_saved_percent"),
                )
            )
        return "\n".join(lines)

    # -- 导出 ---------------------------------------------------------------
    def export(self, path: str | Path, report: dict | None = None) -> Path:
        report = report or self.report()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def default_log_path(self) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return logs_root() / f"perf_{stamp}.json"


def human_seconds(seconds: float | None) -> str:
    """给 UI 用：3 分 25 秒。"""
    if seconds is None or not math.isfinite(seconds):
        return "估算中…"
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} 小时")
    if m:
        parts.append(f"{m} 分")
    if s or not parts:
        parts.append(f"{s} 秒")
    return " ".join(parts)


def open_in_explorer(path: str | Path) -> None:
    """在资源管理器中定位文件 / 打开目录。"""
    path = Path(path)
    try:
        if path.is_file():
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            os.startfile(str(path))  # type: ignore[attr-defined]
    except Exception:
        LOG.exception("打开路径失败: %s", path)

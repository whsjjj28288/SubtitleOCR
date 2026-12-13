"""进度、时间轴与剩余时间估算（纯逻辑，无 UI 依赖，便于单元测试）。

设计要点
--------
1. 整体进度由「阶段权重 + 阶段内比例」加权得到，权重可配置（config.progress_weights）；
2. 剩余时间使用「最近 N 个样本 + EMA + 中位数」双重平滑，样本不足时返回 None（UI 显示"估算中…"）；
3. 对 ETA 做单调阻尼（每次变化不超过 ±35%），避免数字剧烈跳动；
4. 所有进度更新都在 worker 线程计算、按固定频率合并后发给 UI，不阻塞 OCR。
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Iterable

STAGE_SCAN = "scan"
STAGE_PREPROCESS = "preprocess"
STAGE_OCR = "ocr"
STAGE_ASR = "asr"
STAGE_ALIGN = "align"
STAGE_MERGE = "merge"
STAGE_EXPORT = "export"
STAGE_DONE = "done"

STAGE_LABELS = {
    STAGE_SCAN: "扫描抽帧",
    STAGE_PREPROCESS: "图像预处理",
    STAGE_OCR: "OCR 识别",
    STAGE_ASR: "语音识别",
    STAGE_ALIGN: "语音对齐",
    STAGE_MERGE: "去重合并",
    STAGE_EXPORT: "导出",
    STAGE_DONE: "已完成",
}

DEFAULT_WEIGHTS = {
    STAGE_SCAN: 0.34,
    STAGE_OCR: 0.36,
    STAGE_ASR: 0.24,
    STAGE_ALIGN: 0.02,
    STAGE_MERGE: 0.04,
}


# ---------------------------------------------------------------------------
# 格式化
# ---------------------------------------------------------------------------
def format_clock(seconds: float | None) -> str:
    """00:12:30 / 12:30（小于 1 小时时自动省略小时）。"""
    if seconds is None or not math.isfinite(seconds):
        return "--:--"
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_video_clock(seconds: float | None) -> str:
    """视频时间统一成 HH:MM:SS，方便与播放器对齐。"""
    if seconds is None or not math.isfinite(seconds):
        return "--:--:--"
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def format_duration_cn(seconds: float | None) -> str:
    """3 分 25 秒 / 1 小时 2 分 3 秒。"""
    if seconds is None or not math.isfinite(seconds):
        return "估算中…"
    seconds = max(0, int(round(seconds)))
    if seconds < 1:
        return "不足 1 秒"
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    parts: list[str] = []
    if h:
        parts.append(f"{h} 小时")
    if m:
        parts.append(f"{m} 分")
    if s or not parts:
        parts.append(f"{s} 秒")
    return " ".join(parts)


def format_rate(seconds_per_unit: float | None, unit: str = "帧") -> str:
    if seconds_per_unit is None or seconds_per_unit <= 0:
        return "--"
    if seconds_per_unit >= 1:
        return f"{seconds_per_unit:.2f} 秒/{unit}"
    return f"{seconds_per_unit * 1000:.0f} 毫秒/{unit}"


def format_percent(value: float, digits: int = 1) -> str:
    return f"{max(0.0, min(1.0, value)) * 100:.{digits}f}%"


# ---------------------------------------------------------------------------
# 平滑估计器
# ---------------------------------------------------------------------------
class EmaEstimator:
    """按样本估计「单位耗时」。

    * 前 ``min_samples`` 个样本返回 None（UI 显示"估算中…"）
    * 之后用 「滑动中位数 60% + EMA 40%」平滑，抵抗单帧异常
    """

    def __init__(self, alpha: float = 0.18, min_samples: int = 5, window: int = 40) -> None:
        self.alpha = alpha
        self.min_samples = min_samples
        self.window = window
        self._samples: deque[float] = deque(maxlen=window)
        self._ema: float | None = None
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._ema = None

    def add(self, value: float) -> None:
        if value is None or not math.isfinite(value) or value < 0:
            return
        with self._lock:
            if len(self._samples) >= 8:
                ordered = sorted(self._samples)
                median = ordered[len(ordered) // 2]
                if median > 0:
                    value = max(median * 0.15, min(median * 6.0, value))
            self._samples.append(float(value))
            if self._ema is None:
                self._ema = float(value)
            else:
                self._ema = self.alpha * float(value) + (1 - self.alpha) * self._ema

    @property
    def samples(self) -> int:
        with self._lock:
            return len(self._samples)

    @property
    def value(self) -> float | None:
        with self._lock:
            if self._ema is None or len(self._samples) < self.min_samples:
                return None
            ordered = sorted(self._samples)
            median = ordered[len(ordered) // 2]
            return 0.6 * median + 0.4 * self._ema

    @property
    def stable(self) -> bool:
        with self._lock:
            if len(self._samples) < self.min_samples:
                return False
            ordered = list(self._samples)
        mean = sum(ordered) / len(ordered)
        if mean <= 0:
            return False
        var = sum((x - mean) ** 2 for x in ordered) / len(ordered)
        return (var ** 0.5) / mean < 0.9

    def eta(self, units_left: float) -> float | None:
        value = self.value
        if value is None or units_left <= 0:
            return None
        return value * units_left


class RateEstimator:
    """按「单位/秒」估计剩余时间，用于抽帧阶段（视频时间推进速率稳定）。"""

    def __init__(self, alpha: float = 0.25, min_samples: int = 4, window: int = 20) -> None:
        self.alpha = alpha
        self.min_samples = min_samples
        self.window = window
        self._rates: deque[float] = deque(maxlen=window)
        self._ema: float | None = None
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._rates.clear()
            self._ema = None

    def add(self, units: float, seconds: float) -> None:
        if seconds <= 0 or units <= 0:
            return
        rate = units / seconds
        with self._lock:
            self._rates.append(rate)
            self._ema = rate if self._ema is None else self.alpha * rate + (1 - self.alpha) * self._ema

    @property
    def value(self) -> float | None:
        with self._lock:
            if len(self._rates) < self.min_samples or not self._ema:
                return None
            ordered = sorted(self._rates)
            median = ordered[len(ordered) // 2]
            return 0.5 * median + 0.5 * self._ema

    def eta(self, units_left: float) -> float | None:
        rate = self.value
        if not rate or units_left <= 0:
            return None
        return units_left / rate


class EtaDamper:
    """限制相邻两次 ETA 的跳变幅度，让数字看起来稳定。"""

    def __init__(self, max_ratio: float = 0.35, min_seconds: float = 3.0) -> None:
        self.max_ratio = max_ratio
        self.min_seconds = min_seconds
        self._last: float | None = None

    def reset(self) -> None:
        self._last = None

    def apply(self, value: float | None) -> float | None:
        if value is None:
            return None
        value = max(0.0, value)
        if self._last is None or self._last < self.min_seconds:
            self._last = value
            return value
        lo = self._last * (1 - self.max_ratio)
        hi = self._last * (1 + self.max_ratio)
        clamped = max(lo, min(hi, value))
        self._last = clamped
        return clamped


# ---------------------------------------------------------------------------
# 进度状态
# ---------------------------------------------------------------------------
@dataclass
class ProgressState:
    stage: str = STAGE_SCAN
    stage_label: str = STAGE_LABELS[STAGE_SCAN]
    stage_fraction: float = 0.0
    overall: float = 0.0
    frame_index: int = 0
    frame_total: int = 0
    video_time: float = 0.0
    video_total: float = 0.0
    elapsed: float = 0.0
    eta: float | None = None
    total_estimate: float | None = None
    stage_elapsed: float = 0.0
    detail: str = ""
    counters: dict[str, Any] = field(default_factory=dict)
    paused: bool = False
    finished: bool = False
    cancelled: bool = False
    unit: str = "帧"
    frame_text_override: str = ""

    # -- 显示辅助 -----------------------------------------------------------
    @property
    def percent_done(self) -> float:
        return max(0.0, min(1.0, self.overall))

    @property
    def percent_left(self) -> float:
        return 1.0 - self.percent_done

    @property
    def video_remaining(self) -> float:
        return max(0.0, self.video_total - self.video_time)

    @property
    def eta_text(self) -> str:
        if self.finished:
            return "已完成"
        if self.eta is None:
            return "估算中…"
        return format_duration_cn(self.eta)

    @property
    def frame_text(self) -> str:
        if self.frame_text_override:
            return self.frame_text_override
        if self.frame_total <= 0:
            return "准备中…"
        return f"第 {self.frame_index} / {self.frame_total} {self.unit}"

    @property
    def video_text(self) -> str:
        return (
            f"已处理到 {format_video_clock(self.video_time)} / "
            f"总时长 {format_video_clock(self.video_total)}"
        )

    @property
    def remaining_video_text(self) -> str:
        return f"剩余视频 {format_video_clock(self.video_remaining)}"

    def display(self) -> dict[str, str]:
        total_text = (
            f"预计总耗时 {format_clock(self.total_estimate)}"
            if self.total_estimate
            else "预计总耗时 估算中…"
        )
        return {
            "stage": self.stage_label,
            "done": f"已完成 {format_percent(self.percent_done)}",
            "left": f"剩余 {format_percent(self.percent_left)}",
            "frame": self.frame_text,
            "video": self.video_text,
            "video_remaining": self.remaining_video_text,
            "eta": f"预计剩余 {self.eta_text}" if self.eta is not None or self.finished else "预计剩余 估算中…",
            "elapsed": f"已用时间 {format_clock(self.elapsed)}",
            "total": total_text,
            "detail": self.detail,
        }


# ---------------------------------------------------------------------------
# 进度追踪器
# ---------------------------------------------------------------------------
class ProgressTracker:
    """线程安全的阶段化进度追踪器。

    用法::

        tracker = ProgressTracker(["scan", "ocr", "merge"], weights)
        tracker.begin(STAGE_SCAN, total_units=duration)
        tracker.update_stage(units_done=12.5, video_time=12.5)
        tracker.end_stage()
    """

    def __init__(
        self,
        plan: Iterable[str] | None = None,
        weights: dict[str, float] | None = None,
        eta_min_samples: int = 5,
    ) -> None:
        self._lock = threading.RLock()
        self._plan: list[str] = [s for s in (plan or [STAGE_SCAN, STAGE_OCR, STAGE_MERGE])]
        raw_weights = weights or DEFAULT_WEIGHTS
        total = sum(max(0.0, float(raw_weights.get(s, 0.0))) for s in self._plan) or 1.0
        self._weights = {s: max(0.0, float(raw_weights.get(s, 0.0))) / total for s in self._plan}
        self._stage_index = -1
        self._stage = self._plan[0] if self._plan else STAGE_SCAN
        self._stage_fraction = 0.0
        self._overall = 0.0
        self._started_at = time.perf_counter()
        self._stage_started_at = self._started_at
        self._last_progress_at = self._started_at
        self._last_units = 0.0
        self._last_units_at = self._started_at
        self._units_total = 0.0
        self._units_done = 0.0
        self._eta_estimator = EmaEstimator(min_samples=eta_min_samples)
        self._rate_estimator = RateEstimator(min_samples=2)
        self._damper = EtaDamper()
        self._video_time = 0.0
        self._video_total = 0.0
        self._frame_index = 0
        self._frame_total = 0
        self._detail = ""
        self._counters: dict[str, Any] = {}
        self._paused = False
        self._finished = False
        self._cancelled = False
        self._pause_started: float | None = None
        self._paused_total = 0.0
        self._unit = "帧"
        self._frame_text = ""

    # -- 基础属性 -----------------------------------------------------------
    @property
    def stage(self) -> str:
        with self._lock:
            return self._stage

    @property
    def overall(self) -> float:
        with self._lock:
            return self._overall

    def stage_fraction(self, stage: str) -> float:
        with self._lock:
            if stage == self._stage:
                return self._stage_fraction
            if stage in self._plan and self._plan.index(stage) < self._stage_index:
                return 1.0
            return 0.0

    def _elapsed(self) -> float:
        now = time.perf_counter()
        paused = self._paused_total
        if self._pause_started is not None:
            paused += now - self._pause_started
        return max(0.0, now - self._started_at - paused)

    # -- 阶段控制 -----------------------------------------------------------
    def begin_stage(
        self,
        stage: str,
        units_total: float = 0.0,
        frame_total: int = 0,
        video_total: float | None = None,
        detail: str = "",
        unit: str = "帧",
        frame_text: str = "",
    ) -> None:
        with self._lock:
            if stage in self._plan:
                self._stage_index = self._plan.index(stage)
                remaining = sum(self._weights[s] for s in self._plan[: self._stage_index])
                self._overall = max(self._overall, remaining)
            self._stage = stage
            self._stage_fraction = 0.0
            self._stage_started_at = time.perf_counter()
            self._units_total = max(0.0, float(units_total))
            self._units_done = 0.0
            self._last_units = 0.0
            self._last_units_at = self._stage_started_at
            self._eta_estimator.reset()
            self._rate_estimator.reset()
            self._damper.reset()
            self._frame_total = max(0, int(frame_total))
            self._frame_index = 0
            self._unit = unit or "帧"
            self._frame_text = frame_text or ""
            if video_total is not None:
                self._video_total = float(video_total)
            self._detail = detail
            self._paused = False
            self._pause_started = None
            self._paused_total = 0.0

    def end_stage(self, detail: str | None = None) -> None:
        with self._lock:
            if detail is not None:
                self._detail = detail
            if self._stage in self._plan:
                prefix = sum(self._weights[s] for s in self._plan[: self._plan.index(self._stage) + 1])
                self._overall = max(self._overall, prefix)
            self._stage_fraction = 1.0

    def add_sample(self, seconds: float, units: float = 1.0) -> None:
        """记录一个单位耗时样本（如单帧 OCR 时间）。"""
        self._eta_estimator.add(seconds / units if units else seconds)

    def add_rate_sample(self, units: float, seconds: float) -> None:
        self._rate_estimator.add(units, seconds)

    def update_stage(
        self,
        units_done: float | None = None,
        units_total: float | None = None,
        video_time: float | None = None,
        frame_index: int | None = None,
        frame_total: int | None = None,
        detail: str | None = None,
        counters: dict[str, Any] | None = None,
        sample_seconds: float | None = None,
        sample_units: float = 1.0,
        frame_text: str | None = None,
    ) -> None:
        with self._lock:
            now = time.perf_counter()
            if units_total is not None:
                self._units_total = max(0.0, float(units_total))
            if units_done is not None:
                done = max(0.0, float(units_done))
                if self._units_total > 0:
                    done = min(done, self._units_total)
                self._units_done = max(self._units_done, done)
            if video_time is not None:
                self._video_time = max(self._video_time, float(video_time))
            if frame_index is not None:
                self._frame_index = max(self._frame_index, int(frame_index))
            if frame_total is not None:
                self._frame_total = max(0, int(frame_total))
            if detail is not None:
                self._detail = detail
            if counters:
                self._counters.update(counters)
            if frame_text is not None:
                self._frame_text = frame_text
            if sample_seconds is not None:
                self._eta_estimator.add(sample_seconds / sample_units if sample_units else sample_seconds)

            # 阶段内比例：优先按单位数，其次按帧数
            frac = 0.0
            if self._units_total > 0:
                frac = self._units_done / self._units_total
            elif self._frame_total > 0:
                frac = self._frame_index / self._frame_total
            self._stage_fraction = max(self._stage_fraction, min(1.0, frac))

            if self._stage in self._plan:
                prefix = sum(self._weights[s] for s in self._plan[: self._plan.index(self._stage)])
                overall = prefix + self._weights[self._stage] * self._stage_fraction
                self._overall = max(self._overall, min(1.0, overall))

            # 抽帧阶段额外用「视频时间速率」做交叉验证
            delta_units = self._units_done - self._last_units
            if delta_units > 0:
                self._rate_estimator.add(delta_units, max(1e-3, now - self._last_units_at))
                self._last_units = self._units_done
                self._last_units_at = now
            self._last_progress_at = now

    # -- 暂停 ---------------------------------------------------------------
    def pause(self) -> None:
        with self._lock:
            if not self._paused:
                self._paused = True
                self._pause_started = time.perf_counter()

    def resume(self) -> None:
        with self._lock:
            if self._paused and self._pause_started is not None:
                self._paused_total += time.perf_counter() - self._pause_started
                self._pause_started = None
                self._paused = False

    # -- 完成 / 取消 --------------------------------------------------------
    def finish(self) -> None:
        with self._lock:
            self._overall = 1.0
            self._stage_fraction = 1.0
            self._finished = True
            self._stage = STAGE_DONE

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True

    # -- 快照 ---------------------------------------------------------------
    def snapshot(self) -> ProgressState:
        with self._lock:
            elapsed = self._elapsed()
            stage = self._stage
            units_left = max(0.0, self._units_total - self._units_done)
            eta: float | None
            if self._finished:
                eta = 0.0
            elif stage == STAGE_SCAN:
                eta = self._rate_estimator.eta(units_left)
                if eta is None and self._eta_estimator.value is not None:
                    eta = self._eta_estimator.eta(units_left)
            elif stage in (STAGE_OCR, STAGE_EXPORT):
                eta = self._eta_estimator.eta(units_left)
            else:
                eta = max(0.0, (elapsed / max(0.05, self._overall) - elapsed)) if self._overall > 0.02 else None
            eta = self._damper.apply(eta) if eta is not None else None
            total_estimate = (elapsed + eta) if eta is not None else None
            return ProgressState(
                stage=stage,
                stage_label=STAGE_LABELS.get(stage, stage),
                stage_fraction=self._stage_fraction,
                overall=self._overall,
                frame_index=self._frame_index,
                frame_total=self._frame_total,
                video_time=min(self._video_time, self._video_total) if self._video_total else self._video_time,
                video_total=self._video_total,
                elapsed=elapsed,
                eta=eta,
                total_estimate=total_estimate,
                stage_elapsed=max(0.0, time.perf_counter() - self._stage_started_at),
                detail=self._detail,
                counters=dict(self._counters),
                paused=self._paused,
                finished=self._finished,
                cancelled=self._cancelled,
                unit=self._unit,
                frame_text_override=self._frame_text,
            )


class UpdateThrottle:
    """限制回调节奏（默认 8 次/秒），保证 UI 文本稳定、动画顺滑。"""

    def __init__(self, interval: float = 0.12) -> None:
        self.interval = interval
        self._last = 0.0

    def ready(self, force: bool = False) -> bool:
        now = time.perf_counter()
        if force or now - self._last >= self.interval:
            self._last = now
            return True
        return False

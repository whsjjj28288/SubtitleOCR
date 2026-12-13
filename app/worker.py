"""后台线程：处理流水线、导出、抽帧。

所有耗时操作都放在 QThread 里，UI 线程只接收信号，保证长视频处理时窗口不卡。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal

from . import pipeline as pipeline_mod
from . import video_utils

LOG = logging.getLogger(__name__)


class PipelineWorker(QThread):
    progress = Signal(object)      # ProgressState
    log = Signal(str)
    finished_ok = Signal(object)   # PipelineResult
    failed = Signal(str)

    def __init__(self, options: pipeline_mod.PipelineOptions, parent=None) -> None:
        super().__init__(parent)
        self.options = options
        self._cancel_event = threading.Event()
        self._pipeline: pipeline_mod.Pipeline | None = None

    def cancel(self) -> None:
        LOG.info("用户请求取消识别任务")
        self._cancel_event.set()
        if self._pipeline is not None:
            self._pipeline.cancel()

    @property
    def cancel_event(self) -> threading.Event:
        return self._cancel_event

    def run(self) -> None:  # noqa: D401
        try:
            self._pipeline = pipeline_mod.Pipeline(
                self.options,
                on_progress=self.progress.emit,
                on_log=self.log.emit,
                cancel_event=self._cancel_event,
            )
            result = self._pipeline.run()
            self.finished_ok.emit(result)
        except Exception as exc:  # pragma: no cover - GUI 路径
            LOG.exception("处理线程异常")
            self.failed.emit(str(exc))
        finally:
            self._pipeline = None


class ExportWorker(QThread):
    progress = Signal(object)
    log = Signal(str)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, rows: list[dict], formats: list[str], out_dir: str | Path,
                 base_name: str, parent=None) -> None:
        super().__init__(parent)
        self.rows = rows
        self.formats = formats
        self.out_dir = out_dir
        self.base_name = base_name
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            result = pipeline_mod.export_rows(
                self.rows,
                self.formats,
                self.out_dir,
                self.base_name,
                on_progress=self.progress.emit,
                on_log=self.log.emit,
                cancel_event=self._cancel_event,
            )
            self.finished_ok.emit(result)
        except Exception as exc:  # pragma: no cover
            LOG.exception("导出线程异常")
            self.failed.emit(str(exc))


class FrameWorker(QThread):
    """后台抽取某一时间点的一帧，用于预览 / 无 QtMultimedia 时的降级显示。"""

    done = Signal(float, object)   # time, QImage|None
    failed = Signal(str)

    def __init__(self, video_path: str, seconds: float, max_width: int = 0, parent=None) -> None:
        super().__init__(parent)
        self.video_path = video_path
        self.seconds = float(seconds)
        self.max_width = max_width

    def run(self) -> None:
        try:
            from PySide6.QtGui import QImage

            frame = video_utils.extract_frame(self.video_path, self.seconds, self.max_width)
            if frame is None:
                self.done.emit(self.seconds, None)
                return
            import cv2

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            image = QImage(rgb.data, w, h, w * 3, QImage.Format_RGB888).copy()
            self.done.emit(self.seconds, image)
        except Exception as exc:  # pragma: no cover
            LOG.exception("抽帧线程异常")
            self.failed.emit(str(exc))


class ProbeWorker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, video_path: str, parent=None) -> None:
        super().__init__(parent)
        self.video_path = video_path

    def run(self) -> None:
        try:
            self.done.emit(video_utils.probe_video(self.video_path))
        except Exception as exc:
            self.failed.emit(str(exc))

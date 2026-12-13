"""视频探测、抽帧与区域裁剪（FFmpeg 子进程 + 顺序流式读取）。

要点
----
* 一次解码、顺序读取：只用 **一个** ffmpeg 进程按抽帧率输出原始 RGB 帧；
* 只输出「用户框选区域的并集」，避免整帧大图反复拷贝；
* 变更检测在 1/4 分辨率灰度图上做，开销可忽略；
* 帧流式读取，不在内存里保存整段视频，也不落盘全量帧。
"""
from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np

from .paths import ffmpeg_path, ffprobe_path, hide_console_kwargs

LOG = logging.getLogger(__name__)

VIDEO_EXTENSIONS = (".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".webm", ".m4v", ".ts", ".mpg", ".mpeg")


class VideoError(RuntimeError):
    pass


@dataclass
class VideoInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float
    codec: str
    bitrate: int
    size_bytes: int
    has_audio: bool
    rotation: int = 0
    nb_frames: int = 0

    @property
    def display_width(self) -> int:
        return self.width

    @property
    def display_height(self) -> int:
        return self.height

    @property
    def duration_text(self) -> str:
        from .progress_utils import format_video_clock

        return format_video_clock(self.duration)

    @property
    def size_text(self) -> str:
        return format_size(self.size_bytes)

    @property
    def resolution_text(self) -> str:
        return f"{self.width} × {self.height}"

    def summary(self) -> str:
        return (
            f"{Path(self.path).name} · {self.resolution_text} · {self.fps:.2f} fps · "
            f"{self.duration_text} · {self.codec} · {self.size_text}"
        )


@dataclass(frozen=True)
class Rect:
    """绝对像素矩形。"""

    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def clamp(self, width: int, height: int) -> "Rect":
        x = max(0, min(int(self.x), max(0, width - 2)))
        y = max(0, min(int(self.y), max(0, height - 2)))
        w = max(2, min(int(self.w), width - x))
        h = max(2, min(int(self.h), height - y))
        return Rect(x, y, w, h)

    def union(self, other: "Rect") -> "Rect":
        x = min(self.x, other.x)
        y = min(self.y, other.y)
        r = max(self.right, other.right)
        b = max(self.bottom, other.bottom)
        return Rect(x, y, r - x, b - y)

    def to_list(self) -> list[int]:
        return [self.x, self.y, self.w, self.h]

    def intersection(self, other: "Rect") -> "Rect | None":
        x = max(self.x, other.x)
        y = max(self.y, other.y)
        r = min(self.right, other.right)
        b = min(self.bottom, other.bottom)
        if r - x <= 0 or b - y <= 0:
            return None
        return Rect(x, y, r - x, b - y)


@dataclass
class Region:
    """相对坐标区域（0~1），适配不同分辨率。"""

    id: int
    x: float
    y: float
    w: float
    h: float

    def to_rect(self, width: int, height: int) -> Rect:
        return Rect(
            int(round(self.x * width)),
            int(round(self.y * height)),
            max(2, int(round(self.w * width))),
            max(2, int(round(self.h * height))),
        ).clamp(width, height)

    def to_dict(self) -> dict:
        return {"id": self.id, "x": round(self.x, 5), "y": round(self.y, 5),
                "w": round(self.w, 5), "h": round(self.h, 5)}

    @staticmethod
    def from_dict(data: dict) -> "Region":
        return Region(
            id=int(data.get("id", 0)),
            x=float(data.get("x", 0)),
            y=float(data.get("y", 0)),
            w=float(data.get("w", 0)),
            h=float(data.get("h", 0)),
        )

    def label(self) -> str:
        return f"区域 {self.id + 1}"


def format_size(num_bytes: int | float) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


# ---------------------------------------------------------------------------
# ffprobe
# ---------------------------------------------------------------------------
def _run(cmd: list[str], timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        **hide_console_kwargs(),
    )


def probe_video(path: str | Path) -> VideoInfo:
    path = Path(path)
    if not path.exists():
        raise VideoError(f"视频文件不存在：{path}")
    if path.stat().st_size == 0:
        raise VideoError("视频文件为空")
    fp = ffprobe_path()
    if not fp:
        raise VideoError("未找到 ffprobe，请确认 tools 目录完整")

    cmd = [
        fp, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    try:
        proc = _run(cmd, timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise VideoError("ffprobe 超时，视频可能损坏") from exc
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip()[:400]
        raise VideoError(f"无法读取视频信息：{msg or '文件格式不受支持'}")
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
    except Exception as exc:
        raise VideoError("ffprobe 返回数据无法解析") from exc

    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise VideoError("该文件不包含视频流")
    audio = any(s.get("codec_type") == "audio" for s in streams)

    fmt = data.get("format") or {}
    duration = 0.0
    for candidate in (video.get("duration"), fmt.get("duration")):
        try:
            if candidate and float(candidate) > 0:
                duration = float(candidate)
                break
        except (TypeError, ValueError):
            continue
    if duration <= 0:
        # 某些 ts/mkv 需要解码估算，退化处理
        duration = 0.0

    fps = 0.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = video.get(key)
        if raw and "/" in str(raw):
            try:
                num, den = str(raw).split("/")
                if float(den) > 0:
                    fps = float(num) / float(den)
                    if fps > 0:
                        break
            except Exception:
                continue
    if fps <= 0:
        fps = 25.0

    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    rotation = 0
    for side in video.get("side_data_list") or []:
        try:
            if "rotation" in side:
                rotation = int(float(side["rotation"]))
        except Exception:
            pass
    if rotation in (90, -90, 270, -270):
        width, height = height, width
    if width <= 0 or height <= 0:
        raise VideoError("无法获取视频分辨率")

    nb_frames = 0
    try:
        nb_frames = int(video.get("nb_frames") or 0)
    except Exception:
        nb_frames = 0
    if nb_frames <= 0 and duration > 0:
        nb_frames = int(round(duration * fps))

    return VideoInfo(
        path=str(path),
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        codec=str(video.get("codec_name") or "unknown"),
        bitrate=int(fmt.get("bit_rate") or 0),
        size_bytes=path.stat().st_size,
        has_audio=audio,
        rotation=rotation,
        nb_frames=nb_frames,
    )


# ---------------------------------------------------------------------------
# 单帧提取（预览 / 跳转定位）
# ---------------------------------------------------------------------------
def extract_frame(path: str | Path, seconds: float = 0.0, max_width: int = 0) -> np.ndarray | None:
    """提取指定时间点的一帧，返回 BGR ndarray（失败返回 None）。"""
    import cv2

    ff = ffmpeg_path()
    if not ff:
        return None
    seconds = max(0.0, float(seconds))
    vf = f"scale='min({max_width},iw)':-2" if max_width else "null"
    cmd = [
        ff, "-v", "error", "-nostdin",
        "-ss", f"{seconds:.3f}",
        "-i", str(path),
        "-frames:v", "1",
        "-vf", vf,
        "-f", "image2pipe", "-vcodec", "png",
        "-",
    ]
    try:
        proc = _run(cmd, timeout=60)
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0 or not proc.stdout:
        LOG.warning("提取帧失败 t=%.2f: %s", seconds, proc.stderr.decode("utf-8", "replace")[:200])
        return None
    data = np.frombuffer(proc.stdout, dtype=np.uint8)
    frame = cv2.imdecode(data, cv2.IMREAD_COLOR)
    return frame


# ---------------------------------------------------------------------------
# 顺序帧流
# ---------------------------------------------------------------------------
def _even(value: int) -> int:
    return max(2, int(value) // 2 * 2)


class FrameStream:
    """按固定采样率顺序读取「区域并集」裁剪后的原始 RGB 帧。"""

    def __init__(
        self,
        video: str | Path,
        rect: Rect,
        scan_fps: float,
        start_time: float = 0.0,
        threads: int = 2,
        cancel_event=None,
    ) -> None:
        self.video = str(video)
        self.rect = Rect(rect.x, rect.y, _even(rect.w), _even(rect.h))
        self.scan_fps = max(0.2, float(scan_fps))
        self.start_time = max(0.0, float(start_time))
        self.threads = max(1, int(threads))
        self.cancel_event = cancel_event
        self._proc: subprocess.Popen | None = None
        self.frame_bytes = self.rect.w * self.rect.h * 3

    def _command(self) -> list[str]:
        ff = ffmpeg_path()
        if not ff:
            raise VideoError("未找到 ffmpeg，请确认 tools 目录完整")
        vf = (
            f"fps={self.scan_fps:.4f},"
            f"crop={self.rect.w}:{self.rect.h}:{self.rect.x}:{self.rect.y},"
            "format=rgb24"
        )
        cmd = [
            ff, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-threads", str(self.threads),
        ]
        if self.start_time > 0.05:
            cmd += ["-ss", f"{self.start_time:.3f}"]
        cmd += [
            "-i", self.video,
            "-an", "-sn", "-dn",
            "-vf", vf,
            "-pix_fmt", "rgb24",
            "-f", "rawvideo",
            "-",
        ]
        return cmd

    def __iter__(self) -> Iterator[tuple[int, float, np.ndarray]]:
        cmd = self._command()
        LOG.info("帧流启动: fps=%.2f rect=%s start=%.2f", self.scan_fps, self.rect.to_list(), self.start_time)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=self.frame_bytes * 2,
            **hide_console_kwargs(),
        )
        self._proc = proc
        assert proc.stdout is not None
        buffer = bytearray(self.frame_bytes)
        view = memoryview(buffer)
        index = 0
        try:
            while True:
                if self.cancel_event is not None and self.cancel_event.is_set():
                    LOG.info("帧流被取消于第 %d 帧", index)
                    break
                filled = 0
                while filled < self.frame_bytes:
                    chunk = proc.stdout.readinto(view[filled:])
                    if not chunk:
                        break
                    filled += chunk
                if filled < self.frame_bytes:
                    break
                arr = np.frombuffer(buffer, dtype=np.uint8, count=self.frame_bytes)
                frame = arr.reshape((self.rect.h, self.rect.w, 3)).copy()
                t = self.start_time + index / self.scan_fps
                yield index, t, frame
                index += 1
        finally:
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            err = b""
            try:
                if proc.stderr:
                    err = proc.stderr.read() or b""
            except Exception:
                pass
            if err:
                text = err.decode("utf-8", "replace").strip()
                if text:
                    LOG.warning("ffmpeg 输出: %s", text[:500])
            self._proc = None

    def terminate(self) -> None:
        proc = self._proc
        if proc and proc.poll() is None:
            proc.terminate()


# ---------------------------------------------------------------------------
# 变更检测
# ---------------------------------------------------------------------------
SMALL_WIDTH = 192


def to_small_gray(frame_bgr: np.ndarray, width: int = SMALL_WIDTH) -> np.ndarray:
    import cv2

    h, w = frame_bgr.shape[:2]
    if w <= 0 or h <= 0:
        return np.zeros((8, width), np.uint8)
    scale = width / float(w)
    size = (width, max(8, int(round(h * scale))))
    small = cv2.resize(frame_bgr, size, interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)


def diff_score(prev_small: np.ndarray, cur_small: np.ndarray) -> float:
    """0~100 的差异分：平均灰度差 + 变化像素占比加权。"""
    if prev_small is None or cur_small is None:
        return 0.0
    if prev_small.shape != cur_small.shape:
        return 100.0
    diff = np.abs(prev_small.astype(np.int16) - cur_small.astype(np.int16))
    mean_abs = float(diff.mean())
    ratio = float((diff > 16).mean())
    return mean_abs + ratio * 60.0


def crop_rect(frame_bgr: np.ndarray, rect: Rect, origin: Rect | None = None) -> np.ndarray:
    """从帧（可能是区域并集）中裁出某区域。origin 为帧左上角在整帧中的坐标。"""
    ox = origin.x if origin else 0
    oy = origin.y if origin else 0
    x = max(0, rect.x - ox)
    y = max(0, rect.y - oy)
    x2 = min(frame_bgr.shape[1], x + rect.w)
    y2 = min(frame_bgr.shape[0], y + rect.h)
    if x2 <= x or y2 <= y:
        return np.zeros((2, 2, 3), np.uint8)
    return frame_bgr[y:y2, x:x2]


def read_image(path: str | Path) -> np.ndarray | None:
    """读取图片（兼容中文路径）。

    OpenCV 的 ``imread`` 在 Windows 上使用窄字符文件路径，遇到中文目录会直接返回 None，
    因此统一改成「Python 读字节 + imdecode」。
    """
    import cv2

    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except Exception:
        LOG.exception("读取图片失败: %s", path)
        return None
    if data.size == 0:
        return None
    frame = cv2.imdecode(data, cv2.IMREAD_COLOR)
    return frame


def write_image(path: str | Path, frame_bgr: np.ndarray, quality: int = 95) -> bool:
    """写图片（兼容中文路径）。"""
    import cv2

    try:
        suffix = Path(path).suffix or ".png"
        ok, buf = cv2.imencode(suffix, frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        if not ok:
            return False
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(buf.tobytes())
        return True
    except Exception:
        LOG.exception("写入图片失败: %s", path)
        return False


def encode_jpeg(frame_bgr: np.ndarray, quality: int = 92) -> bytes:
    import cv2

    ok, buf = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise VideoError("JPEG 编码失败")
    return buf.tobytes()


def union_rect(rects: list[Rect]) -> Rect:
    if not rects:
        raise VideoError("没有可用的字幕区域")
    result = rects[0]
    for rect in rects[1:]:
        result = result.union(rect)
    return result


def estimate_frame_count(duration: float, scan_fps: float) -> int:
    return max(1, int(math.ceil(max(0.0, duration) * max(0.2, scan_fps))))


def is_video_file(path: str | Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def open_file_dialog_filter() -> str:
    exts = " ".join(f"*{e}" for e in VIDEO_EXTENSIONS)
    return f"视频文件 ({exts});;所有文件 (*.*)"

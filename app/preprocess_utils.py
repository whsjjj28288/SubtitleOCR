"""字幕区域图像预处理。

只处理「用户框选的裁剪图」，并在送入 OCR 前按需缩放，避免无意义的大图计算。
所有滤镜都可按性能档位开关，低配档位走最轻的路径。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

LOG = logging.getLogger(__name__)

MAX_OCR_WIDTH = 2400
MAX_OCR_HEIGHT = 400


@dataclass
class PreprocessResult:
    image: np.ndarray          # BGR，送入 OCR
    scale: float               # 相对原裁剪图的缩放
    sharpness: float           # 拉普拉斯方差，用于挑选清晰帧


def estimate_sharpness(gray: np.ndarray) -> float:
    import cv2

    if gray is None or gray.size == 0:
        return 0.0
    if gray.shape[1] > 640:
        ratio = 640.0 / gray.shape[1]
        gray = cv2.resize(gray, (640, max(8, int(gray.shape[0] * ratio))), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _upscale(gray: np.ndarray, target_height: int) -> tuple[np.ndarray, float]:
    import cv2

    h, w = gray.shape[:2]
    if h <= 0 or w <= 0:
        return gray, 1.0
    scale = 1.0
    if h < target_height:
        scale = min(4.0, target_height / float(h))
    max_scale_w = MAX_OCR_WIDTH / float(w)
    max_scale_h = MAX_OCR_HEIGHT / float(h)
    scale = min(scale, max_scale_w, max_scale_h)
    if scale > 1.02:
        interp = cv2.INTER_CUBIC
        gray = cv2.resize(gray, (max(2, int(round(w * scale))), max(2, int(round(h * scale)))),
                          interpolation=interp)
        return gray, scale
    if scale < 0.98:
        gray = cv2.resize(gray, (max(2, int(round(w * scale))), max(2, int(round(h * scale)))),
                          interpolation=cv2.INTER_AREA)
        return gray, scale
    return gray, 1.0


def preprocess_crop(bgr: np.ndarray, cfg: dict | None = None) -> PreprocessResult | None:
    """增强字幕裁剪图。返回 None 表示图像无效。"""
    import cv2

    if bgr is None or bgr.size == 0:
        return None
    cfg = cfg or {}
    if bgr.ndim == 2:
        gray = bgr
    else:
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if cfg.get("grayscale", True) else None

    if gray is None:
        work = bgr.copy()
        work_gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    else:
        work_gray = gray

    sharpness = estimate_sharpness(work_gray)

    if cfg.get("upscale", True):
        work_gray, scale = _upscale(work_gray, int(cfg.get("target_height", 64) or 64))
    else:
        scale = 1.0

    if cfg.get("enhance_contrast", True):
        try:
            clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
            work_gray = clahe.apply(work_gray)
        except Exception:
            pass

    if cfg.get("denoise", True):
        try:
            if work_gray.shape[1] * work_gray.shape[0] <= 400_000:
                work_gray = cv2.bilateralFilter(work_gray, 5, 45, 45)
            else:
                work_gray = cv2.medianBlur(work_gray, 3)
        except Exception:
            pass

    if cfg.get("sharpen", False):
        try:
            blurred = cv2.GaussianBlur(work_gray, (0, 0), 1.2)
            work_gray = cv2.addWeighted(work_gray, 1.6, blurred, -0.6, 0)
        except Exception:
            pass

    if cfg.get("binarize", False):
        try:
            work_gray = cv2.adaptiveThreshold(
                work_gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 12
            )
        except Exception:
            pass

    image = cv2.cvtColor(work_gray, cv2.COLOR_GRAY2BGR)
    return PreprocessResult(image=image, scale=scale, sharpness=sharpness)


def make_thumbnail(bgr: np.ndarray, max_width: int = 220) -> np.ndarray | None:
    import cv2

    if bgr is None or bgr.size == 0:
        return None
    h, w = bgr.shape[:2]
    if w <= max_width:
        return bgr
    scale = max_width / float(w)
    return cv2.resize(bgr, (max_width, max(2, int(h * scale))), interpolation=cv2.INTER_AREA)


def blank_score(gray: np.ndarray) -> tuple[float, float]:
    """返回 (边缘密度, 灰度标准差)，用于判断「该帧根本没有文字」。"""
    import cv2

    if gray is None or gray.size == 0:
        return 0.0, 0.0
    work = gray
    if len(work.shape) == 3:
        work = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    if work.shape[1] > 1200:
        ratio = 1200.0 / work.shape[1]
        work = cv2.resize(work, (1200, max(8, int(work.shape[0] * ratio))), interpolation=cv2.INTER_AREA)
    gx = cv2.Sobel(work, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(work, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    edge_ratio = float((mag > 80).mean())
    return edge_ratio, float(work.std())


def is_blank_frame(gray: np.ndarray, edge_threshold: float = 0.0025, std_threshold: float = 18.0) -> bool:
    """保守判断空白帧：边缘极少且灰度平坦才跳过 OCR，避免漏识别。"""
    edge, std = blank_score(gray)
    return edge < edge_threshold and std < std_threshold

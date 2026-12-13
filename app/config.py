"""配置与性能档位。

所有可调参数集中在这里，UI 设置面板、配置文件、性能档位联动都读写同一份结构。
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
from typing import Any

from .paths import APP_VERSION, config_path

LOG = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 默认配置
# ---------------------------------------------------------------------------
DEFAULT_CONFIG: dict[str, Any] = {
    "version": APP_VERSION,
    "profile": "balanced",          # fast / balanced / precise
    "frame_interval": 1.0,          # 基础抽帧间隔（秒）
    "dense_factor": 3,              # 变化检测加密倍数：scan_fps = dense_factor / frame_interval
    "similarity_threshold": 0.82,   # 文本相似度阈值 0~1
    "merge_window": 0.40,           # 相邻字幕允许的最大时间间隙（秒）
    "confidence_threshold": 0.62,   # 低于该置信度标记为低置信度
    "min_segment_duration": 0.20,   # 候选字幕最短持续时间（秒）
    "max_segment_duration": 20.0,   # 候选字幕最长持续时间（秒）
    "min_text_length": 1,           # 少于此字符数视为噪点
    "preprocess": {
        "grayscale": True,
        "enhance_contrast": True,   # CLAHE
        "denoise": True,            # 中值/双边去噪
        "binarize": False,          # 自适应二值化（默认关闭，Paddle 检测器处理灰度更稳）
        "upscale": True,            # 小图放大
        "target_height": 64,        # 字幕区域目标高度（像素）
        "sharpen": False,
    },
    "ocr": {
        "lang": "ch",
        "use_angle_cls": False,
        "enable_mkldnn": True,
        "cpu_threads": 0,           # 0 = 自动（不超过物理核心数的一半）
        "rec_batch_num": 6,
        "det_limit_side_len": 960,
        "det_limit_type": "max",
        "retry_low_confidence": False,
        "skip_blank": True,
        "drop_score": 0.45,
        "engine": "auto",           # auto / paddle / rapid
    },
    "asr": {
        "enabled": False,           # 语音辅助默认关闭，用户可在 UI 开启
        "model": "base",            # tiny / base / small
        "language": "auto",         # auto / zh / en
        "cpu_threads": 2,           # 低配默认保守
        "beam_size": 1,
        "compute_type": "int8",
        "vad_filter": False,
        "align_window": 1.2,        # 无重叠时按最近窗口匹配（秒）
        "align_threshold": 0.45,    # 文本相似度达到该值视为“语音匹配”
        "initial_prompt": "以下是普通话的句子，请使用简体中文输出。",
    },
    "scan": {
        "diff_threshold": 2.6,      # 帧间差异阈值
        "stable_frames": 1,         # 连续多少帧稳定才算一段字幕
        "checkpoint_every": 120,    # 每多少帧写一次断点
        "threads": 2,               # ffmpeg 解码线程
        "fallback_interval": 0.9,   # 背景变化剧烈时改为定时采样的间隔（秒）
        "unstable_switch_after": 3, # 连续多少段过短后切换定时采样
    },
    "progress_weights": {
        "scan": 0.34,
        "ocr": 0.36,
        "asr": 0.24,
        "align": 0.02,
        "merge": 0.04,
    },
    "cache": {
        "max_gb": 4.0,
        "keep_days": 30,
        "enabled": True,
    },
    "export": {
        "last_dir": "",
        "batch_size": 500,
        "include_raw": False,
        "bom": True,
    },
    "ui": {
        "theme": "dark",
        "window_width": 1420,
        "window_height": 900,
        "show_welcome": True,
        "last_video": "",
        "last_dir": "",
    },
    "recent_videos": [],
}

# ---------------------------------------------------------------------------
# 性能档位：覆盖 base 配置中的子集
# ---------------------------------------------------------------------------
PERF_PROFILES: dict[str, dict[str, Any]] = {
    "fast": {
        "label": "快速",
        "desc": "抽帧更稀、预处理更轻、批量更小，优先吞吐。适合低配电脑初稿。",
        "frame_interval": 1.0,
        "dense_factor": 2,
        "similarity_threshold": 0.80,
        "merge_window": 0.50,
        "min_segment_duration": 0.20,
        "preprocess": {
            "grayscale": True,
            "enhance_contrast": False,
            "denoise": False,
            "binarize": False,
            "upscale": True,
            "target_height": 48,
            "sharpen": False,
        },
        "ocr": {
            "use_angle_cls": False,
            "rec_batch_num": 4,
            "det_limit_side_len": 736,
            "retry_low_confidence": False,
        },
        "scan": {"diff_threshold": 3.4, "threads": 2, "checkpoint_every": 180},
        "asr": {"model": "tiny", "cpu_threads": 1, "beam_size": 1},
        "cache": {"max_gb": 2.0},
        "speed_hint": "约为均衡档 1.4~1.8 倍吞吐（估算）",
    },
    "balanced": {
        "label": "均衡",
        "desc": "默认档位，速度与准确率平衡，适合大多数电脑。",
        "frame_interval": 1.0,
        "dense_factor": 3,
        "similarity_threshold": 0.82,
        "merge_window": 0.40,
        "min_segment_duration": 0.20,
        "preprocess": {
            "grayscale": True,
            "enhance_contrast": True,
            "denoise": True,
            "binarize": False,
            "upscale": True,
            "target_height": 64,
            "sharpen": False,
        },
        "ocr": {
            "use_angle_cls": False,
            "rec_batch_num": 6,
            "det_limit_side_len": 960,
            "retry_low_confidence": False,
        },
        "scan": {"diff_threshold": 2.6, "threads": 2, "checkpoint_every": 120},
        "asr": {"model": "base", "cpu_threads": 2, "beam_size": 1},
        "cache": {"max_gb": 4.0},
        "speed_hint": "默认推荐",
    },
    "precise": {
        "label": "精确",
        "desc": "抽帧更密、预处理更完整、低置信度重试，速度较慢。",
        "frame_interval": 0.75,
        "dense_factor": 4,
        "similarity_threshold": 0.86,
        "merge_window": 0.30,
        "min_segment_duration": 0.15,
        "preprocess": {
            "grayscale": True,
            "enhance_contrast": True,
            "denoise": True,
            "binarize": False,
            "upscale": True,
            "target_height": 80,
            "sharpen": True,
        },
        "ocr": {
            "use_angle_cls": True,
            "rec_batch_num": 8,
            "det_limit_side_len": 1280,
            "retry_low_confidence": True,
        },
        "scan": {"diff_threshold": 2.0, "threads": 3, "checkpoint_every": 90},
        "asr": {"model": "small", "cpu_threads": 4, "beam_size": 2},
        "cache": {"max_gb": 6.0},
        "speed_hint": "更准，约为均衡档 0.6~0.8 倍速度",
    },
}

PROFILE_ORDER = ["fast", "balanced", "precise"]


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if key in ("label", "desc", "speed_hint"):
            continue
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def apply_profile(config: dict, profile: str) -> dict:
    """返回应用了档位覆盖的新配置（不修改入参）。"""
    profile = profile if profile in PERF_PROFILES else "balanced"
    result = _deep_merge(config, PERF_PROFILES[profile])
    result["profile"] = profile
    return result


def load_config() -> dict:
    path = config_path()
    data = copy.deepcopy(DEFAULT_CONFIG)
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = _deep_merge(data, loaded)
        except Exception:
            LOG.exception("读取配置失败，使用默认配置: %s", path)
    if data.get("profile") not in PERF_PROFILES:
        data["profile"] = "balanced"
    return data


def save_config(config: dict) -> None:
    path = config_path()
    tmp = path.with_suffix(".json.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        LOG.exception("保存配置失败: %s", path)
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


class ConfigManager:
    """线程安全的配置容器。

    配置分三层：默认值 → 性能档位 → 用户手动覆盖（overrides）。
    这样切换档位会联动参数，而用户手动改过的值不会被档位悄悄覆盖。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._raw = load_config()
        self._raw.setdefault("overrides", {})
        self._effective = self._compute_effective()

    def _compute_effective(self) -> dict:
        overrides = dict(self._raw.get("overrides") or {})
        base = {k: v for k, v in self._raw.items() if k != "overrides"}
        merged = apply_profile(base, base.get("profile", "balanced"))
        effective = _deep_merge(merged, overrides)
        effective["profile"] = base.get("profile", "balanced")
        return effective

    # -- 原始（用户）配置 ---------------------------------------------------
    @property
    def raw(self) -> dict:
        with self._lock:
            return self._raw

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._effective.get(key, default)

    def section(self, key: str) -> dict:
        with self._lock:
            value = self._effective.get(key, {})
            return copy.deepcopy(value) if isinstance(value, dict) else {}

    def effective(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._effective)

    def overrides(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._raw.get("overrides") or {})

    # -- 更新 ---------------------------------------------------------------
    def set(self, key: str, value: Any, save: bool = True) -> None:
        with self._lock:
            if key == "profile":
                self._raw["profile"] = value
            else:
                overrides = self._raw.setdefault("overrides", {})
                if isinstance(value, dict) and isinstance(overrides.get(key), dict):
                    overrides[key] = _deep_merge(overrides[key], value)
                else:
                    overrides[key] = copy.deepcopy(value)
            self._effective = self._compute_effective()
            if save:
                save_config(self._raw)

    def update(self, values: dict, save: bool = True) -> None:
        with self._lock:
            for key, value in values.items():
                if key == "profile":
                    self._raw["profile"] = value
                    continue
                overrides = self._raw.setdefault("overrides", {})
                if isinstance(value, dict) and isinstance(overrides.get(key), dict):
                    overrides[key] = _deep_merge(overrides[key], value)
                else:
                    overrides[key] = copy.deepcopy(value)
            self._effective = self._compute_effective()
            if save:
                save_config(self._raw)

    def clear_overrides(self) -> None:
        with self._lock:
            self._raw["overrides"] = {}
            self._effective = self._compute_effective()
            save_config(self._raw)

    def set_profile(self, profile: str) -> None:
        self.set("profile", profile)

    def current_profile(self) -> str:
        with self._lock:
            return self._raw.get("profile", "balanced")

    def profile_meta(self) -> dict:
        return PERF_PROFILES.get(self.current_profile(), PERF_PROFILES["balanced"])

    # -- 派生参数 -----------------------------------------------------------
    def scan_fps(self) -> float:
        interval = max(0.2, float(self.get("frame_interval", 1.0)))
        factor = max(1, int(self.get("dense_factor", 3)))
        return min(12.0, factor / interval)

    def ocr_threads(self) -> int:
        configured = int(self.section("ocr").get("cpu_threads", 0) or 0)
        if configured > 0:
            return configured
        cores = os.cpu_count() or 4
        return max(1, min(8, cores // 2))


_MANAGER: ConfigManager | None = None
_MANAGER_LOCK = threading.Lock()


def manager() -> ConfigManager:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = ConfigManager()
        return _MANAGER

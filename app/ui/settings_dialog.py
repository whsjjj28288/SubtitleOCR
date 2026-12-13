"""设置对话框：性能档位、抽帧、预处理、OCR、缓存与高级参数。"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..cache_utils import cache_overview, prune_caches
from ..config import (
    DEFAULT_CONFIG,
    PERF_PROFILES,
    PROFILE_ORDER,
    apply_profile,
    manager,
)
from ..paths import cache_root, config_path
from . import icons
from .theme import COLORS, add_shadow, qcolor
from .widgets import AnimatedButton, Card, Chip, SegmentedControl, ToastManager

LOG = logging.getLogger(__name__)

ASR_FIELD_ALIASES = {
    "asr_enabled": "enabled",
    "asr_model": "model",
    "asr_language": "language",
    "asr_threads": "cpu_threads",
    "asr_beam": "beam_size",
    "asr_align_window": "align_window",
    "asr_align_threshold": "align_threshold",
}


class SettingsDialog(QDialog):
    def __init__(self, parent=None, focus_section: str = "") -> None:
        super().__init__(parent)
        self.config = manager()
        self.setWindowTitle("设置")
        self.setModal(True)
        self.setMinimumSize(900, 780)
        self.resize(920, 860)
        self.setStyleSheet(f"QDialog {{ background: {COLORS['bg']}; }}")

        self._fields: dict[str, tuple[str, QWidget]] = {}
        self._toast = ToastManager(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("设置")
        title.setObjectName("Title")
        header.addWidget(title)
        subtitle = QLabel("参数改动会立即生效，并保存到本地配置文件")
        subtitle.setObjectName("Subtitle")
        header.addSpacing(10)
        header.addWidget(subtitle)
        header.addStretch(1)
        header.addWidget(Chip("配置文件：" + str(config_path()), "neutral"))
        root.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        content = QWidget()
        content.setStyleSheet("background: transparent;")
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setContentsMargins(2, 2, 10, 2)
        self._content_layout.setSpacing(14)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        self._build_profile()
        self._build_scan()
        self._build_preprocess()
        self._build_ocr()
        self._build_asr()
        self._build_cache()
        self._build_advanced()
        self._content_layout.addStretch(1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.cache_label = QLabel("")
        self.cache_label.setObjectName("Dim")
        footer.addWidget(self.cache_label)
        footer.addStretch(1)
        self.reset_btn = AnimatedButton("恢复档位默认值", "refresh", "ghost")
        self.reset_btn.clicked.connect(self._reset_defaults)
        footer.addWidget(self.reset_btn)
        self.cancel_btn = AnimatedButton("取消", None, "secondary")
        self.cancel_btn.clicked.connect(self.reject)
        footer.addWidget(self.cancel_btn)
        self.save_btn = AnimatedButton("保存设置", "check", "primary")
        self.save_btn.clicked.connect(self._save)
        footer.addWidget(self.save_btn)
        root.addLayout(footer)

        self._refresh_cache_label()
        self._load_values()
        if focus_section:
            target = self._sections.get(focus_section)
            if target is not None:
                scroll.ensureWidgetVisible(target)

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    def _section(self, key: str, title: str, description: str = "") -> QVBoxLayout:
        card = Card(padding=18, spacing=12)
        head = QVBoxLayout()
        head.setSpacing(2)
        label = QLabel(title)
        label.setObjectName("SectionTitle")
        head.addWidget(label)
        if description:
            desc = QLabel(description)
            desc.setObjectName("Dim")
            head.addWidget(desc)
        card.body().addLayout(head)
        self._content_layout.addWidget(card)
        if not hasattr(self, "_sections"):
            self._sections = {}
        self._sections[key] = card
        return card.body()

    def _grid(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        return grid

    def _label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px;")
        return label

    def _spin(self, key: str, section: str, minimum: float, maximum: float,
              step: float, decimals: int = 2, suffix: str = "") -> QDoubleSpinBox:
        box = QDoubleSpinBox()
        box.setRange(minimum, maximum)
        box.setSingleStep(step)
        box.setDecimals(decimals)
        if suffix:
            box.setSuffix(suffix)
        box.setMinimumWidth(120)
        self._fields[key] = (section, box)
        return box

    def _int(self, key: str, section: str, minimum: int, maximum: int,
             step: int = 1, suffix: str = "", special: str = "") -> QSpinBox:
        box = QSpinBox()
        box.setRange(minimum, maximum)
        box.setSingleStep(step)
        if suffix:
            box.setSuffix(suffix)
        if special:
            box.setSpecialValueText(special)
        box.setMinimumWidth(120)
        self._fields[key] = (section, box)
        return box

    def _combo(self, key: str, section: str, options: list[tuple[str, str]]) -> QComboBox:
        box = QComboBox()
        for value, label in options:
            box.addItem(label, value)
        box.setMinimumWidth(132)
        self._fields[key] = (section, box)
        return box

    def _check(self, key: str, section: str, text: str) -> QCheckBox:
        box = QCheckBox(text)
        self._fields[key] = (section, box)
        return box

    def _build_profile(self) -> None:
        body = self._section("profile", "性能档位", "档位会联动抽帧间隔、加密倍数、预处理、OCR 输入尺寸、批大小与线程策略")
        row = QHBoxLayout()
        row.setSpacing(14)
        options = [
            (key, PERF_PROFILES[key]["label"], PERF_PROFILES[key]["desc"])
            for key in PROFILE_ORDER
        ]
        self.profile_control = SegmentedControl(options, self.config.current_profile(), width=330)
        self.profile_control.changed.connect(self._on_profile_changed)
        row.addWidget(self.profile_control)
        self.profile_desc = QLabel("")
        self.profile_desc.setObjectName("Dim")
        self.profile_desc.setWordWrap(True)
        row.addWidget(self.profile_desc, 1)
        body.addLayout(row)

    def _build_scan(self) -> None:
        body = self._section("scan", "抽帧与变化检测", "基础间隔 + 变化检测加密：只对画面发生变化的片段生成 OCR 候选")
        grid = self._grid()
        grid.addWidget(self._label("基础抽帧间隔"), 0, 0)
        grid.addWidget(self._spin("frame_interval", "root", 0.2, 5.0, 0.1, 2, " 秒"), 0, 1)
        grid.addWidget(self._label("变化检测加密倍数"), 0, 2)
        grid.addWidget(self._int("dense_factor", "root", 1, 6, 1, " ×"), 0, 3)
        grid.addWidget(self._label("帧差阈值（越小越敏感）"), 1, 0)
        grid.addWidget(self._spin("diff_threshold", "scan", 0.5, 20.0, 0.1, 2), 1, 1)
        grid.addWidget(self._label("最短字幕时长"), 1, 2)
        grid.addWidget(self._spin("min_segment_duration", "root", 0.05, 3.0, 0.05, 2, " 秒"), 1, 3)
        grid.addWidget(self._label("相似度阈值（去重）"), 2, 0)
        grid.addWidget(self._spin("similarity_threshold", "root", 0.30, 1.0, 0.01, 2), 2, 1)
        grid.addWidget(self._label("合并时间窗口"), 2, 2)
        grid.addWidget(self._spin("merge_window", "root", 0.0, 2.0, 0.05, 2, " 秒"), 2, 3)
        grid.addWidget(self._label("低置信度阈值"), 3, 0)
        grid.addWidget(self._spin("confidence_threshold", "root", 0.0, 1.0, 0.01, 2), 3, 1)
        grid.addWidget(self._label("ffmpeg 解码线程"), 3, 2)
        grid.addWidget(self._int("threads", "scan", 1, 8, 1), 3, 3)
        body.addLayout(grid)

    def _build_preprocess(self) -> None:
        body = self._section("preprocess", "图像预处理", "低配电脑建议关闭去噪与锐化，可明显降低单帧耗时")
        row1 = QHBoxLayout()
        row1.addWidget(self._check("grayscale", "preprocess", "灰度化"))
        row1.addWidget(self._check("enhance_contrast", "preprocess", "对比度增强 (CLAHE)"))
        row1.addWidget(self._check("denoise", "preprocess", "去噪"))
        row1.addStretch(1)
        body.addLayout(row1)
        row2 = QHBoxLayout()
        row2.addWidget(self._check("upscale", "preprocess", "小图放大"))
        row2.addWidget(self._check("sharpen", "preprocess", "锐化"))
        row2.addWidget(self._check("binarize", "preprocess", "二值化"))
        row2.addSpacing(12)
        row2.addWidget(self._label("目标高度"))
        row2.addWidget(self._int("target_height", "preprocess", 24, 160, 4, " px"))
        row2.addStretch(1)
        body.addLayout(row2)

    def _build_ocr(self) -> None:
        body = self._section("ocr", "OCR 识别", "PaddleOCR PP-OCRv4 轻量模型，全部离线运行")
        grid = self._grid()
        grid.addWidget(self._label("CPU 线程数"), 0, 0)
        grid.addWidget(self._int("cpu_threads", "ocr", 0, 16, 1, " 线程", special="自动"), 0, 1)
        grid.addWidget(self._label("识别批大小 rec_batch_num"), 0, 2)
        grid.addWidget(self._int("rec_batch_num", "ocr", 1, 32, 1), 0, 3)
        grid.addWidget(self._label("检测最长边"), 1, 0)
        grid.addWidget(self._int("det_limit_side_len", "ocr", 320, 1600, 32, " px"), 1, 1)
        grid.addWidget(self._label("重试次数（精确档）"), 1, 2)
        retry_label = QLabel("开启后仅对低置信度结果重试一次")
        retry_label.setObjectName("Dim")
        grid.addWidget(retry_label, 1, 3)
        body.addLayout(grid)
        row = QHBoxLayout()
        row.addWidget(self._check("use_angle_cls", "ocr", "启用方向分类（稍慢）"))
        row.addWidget(self._check("enable_mkldnn", "ocr", "启用 CPU 加速 (MKL-DNN)"))
        row.addWidget(self._check("skip_blank", "ocr", "跳过空白帧"))
        row.addWidget(self._check("retry_low_confidence", "ocr", "低置信度重试"))
        row.addStretch(1)
        body.addLayout(row)

    def _build_asr(self) -> None:
        body = self._section(
            "asr",
            "语音辅助（可选）",
            "faster-whisper 本地离线识别，用语音文本辅助核对 OCR；失败、无音轨或模型缺失时自动跳过",
        )
        row1 = QHBoxLayout()
        row1.addWidget(self._check("asr_enabled", "asr", "启用语音辅助"))
        row1.addSpacing(14)
        row1.addWidget(self._label("模型档位"))
        row1.addWidget(self._combo("asr_model", "asr", [
            ("tiny", "tiny · 最快"), ("base", "base · 均衡"), ("small", "small · 最准"),
        ]))
        row1.addSpacing(12)
        row1.addWidget(self._label("语言"))
        row1.addWidget(self._combo("asr_language", "asr", [
            ("auto", "自动检测"), ("zh", "中文"), ("en", "英文"),
        ]))
        row1.addStretch(1)
        body.addLayout(row1)

        grid = self._grid()
        grid.addWidget(self._label("CPU 线程数"), 0, 0)
        grid.addWidget(self._int("asr_threads", "asr", 1, 12, 1, " 线程"), 0, 1)
        grid.addWidget(self._label("beam size"), 0, 2)
        grid.addWidget(self._int("asr_beam", "asr", 1, 5, 1), 0, 3)
        grid.addWidget(self._label("无重叠时匹配窗口"), 1, 0)
        grid.addWidget(self._spin("asr_align_window", "asr", 0.5, 5.0, 0.1, 1, " 秒"), 1, 1)
        grid.addWidget(self._label("语音相似度阈值"), 1, 2)
        grid.addWidget(self._spin("asr_align_threshold", "asr", 0.0, 1.0, 0.05, 2), 1, 3)
        body.addLayout(grid)

        self.asr_models_label = QLabel("")
        self.asr_models_label.setObjectName("Dim")
        body.addWidget(self.asr_models_label)

    def _build_cache(self) -> None:
        body = self._section("cache", "缓存与断点续跑", "缓存保存在用户数据目录，删除视频文件后缓存会自动失效")
        row1 = QHBoxLayout()
        row1.addWidget(self._check("enabled", "cache", "启用缓存"))
        row1.addSpacing(16)
        row1.addWidget(self._label("缓存上限"))
        row1.addWidget(self._spin("max_gb", "cache", 0.2, 50.0, 0.5, 1, " GB"))
        row1.addSpacing(12)
        row1.addWidget(self._label("保留天数"))
        row1.addWidget(self._int("keep_days", "cache", 1, 365, 1, " 天"))
        row1.addStretch(1)
        body.addLayout(row1)
        row2 = QHBoxLayout()
        self.force_rerun_box = QCheckBox("下次开始识别时忽略缓存，强制重新处理")
        row2.addWidget(self.force_rerun_box)
        row2.addStretch(1)
        self.clear_cache_btn = AnimatedButton("清理全部缓存", "trash", "danger", height=32)
        self.clear_cache_btn.clicked.connect(self._clear_cache)
        row2.addWidget(self.clear_cache_btn)
        self.open_cache_btn = AnimatedButton("打开缓存目录", "folder", "ghost", height=32)
        self.open_cache_btn.clicked.connect(self._open_cache_dir)
        row2.addWidget(self.open_cache_btn)
        body.addLayout(row2)

    def _build_advanced(self) -> None:
        body = self._section(
            "advanced",
            "高级：阶段进度权重",
            "权重会自动归一化，决定整体进度条中各阶段的占比；语音关闭时其权重会被忽略",
        )
        row1 = QHBoxLayout()
        row1.addWidget(self._label("扫描抽帧"))
        row1.addWidget(self._spin("scan", "progress_weights", 0.05, 1.0, 0.01, 2))
        row1.addWidget(self._label("OCR 识别"))
        row1.addWidget(self._spin("ocr", "progress_weights", 0.05, 1.0, 0.01, 2))
        row1.addWidget(self._label("去重合并"))
        row1.addWidget(self._spin("merge", "progress_weights", 0.01, 1.0, 0.01, 2))
        row1.addStretch(1)
        body.addLayout(row1)
        row2 = QHBoxLayout()
        row2.addWidget(self._label("语音识别"))
        row2.addWidget(self._spin("w_asr", "progress_weights", 0.01, 1.0, 0.01, 2))
        row2.addWidget(self._label("语音对齐"))
        row2.addWidget(self._spin("w_align", "progress_weights", 0.0, 1.0, 0.01, 2))
        row2.addStretch(1)
        body.addLayout(row2)

    # ------------------------------------------------------------------
    # 数值
    # ------------------------------------------------------------------
    def _load_values(self) -> None:
        cfg = self.config.effective()
        self.profile_desc.setText(
            f"{PERF_PROFILES[self.config.current_profile()]['desc']} "
            f"（{PERF_PROFILES[self.config.current_profile()].get('speed_hint', '')}）"
        )
        weight_keys = {"scan": "scan", "ocr": "ocr", "merge": "merge",
                       "w_asr": "asr", "w_align": "align"}
        for key, (section, widget) in self._fields.items():
            if section == "progress_weights":
                value = (cfg.get("progress_weights") or {}).get(weight_keys.get(key, key), 0.0)
            elif section == "root":
                value = cfg.get(key)
            elif section == "asr":
                value = (cfg.get("asr") or {}).get(ASR_FIELD_ALIASES.get(key, key))
            else:
                value = (cfg.get(section) or {}).get(key)
            if isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, QComboBox):
                index = widget.findData(value)
                widget.setCurrentIndex(index if index >= 0 else 0)
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                try:
                    widget.setValue(float(value if value is not None else 0))
                except Exception:
                    widget.setValue(0)
        installed = []
        try:
            from .. import asr_utils

            installed = asr_utils.available_models()
        except Exception:
            installed = []
        self.asr_models_label.setText(
            "已安装语音模型：" + ("、".join(installed) if installed else "无（models\\asr\\tiny|base|small）")
            + "　|　缺失的档位会在识别时自动回退，不会影响 OCR"
        )
        self.force_rerun_box.setChecked(False)

    def _on_profile_changed(self, key: str) -> None:
        self.profile_desc.setText(
            f"{PERF_PROFILES[key]['desc']} （{PERF_PROFILES[key].get('speed_hint', '')}）"
        )
        # 档位切换后，未手动覆盖的参数会跟随档位；这里刷新显示默认值
        preview = apply_profile({k: v for k, v in self.config.raw.items() if k != "overrides"}, key)
        for field_key, (section, widget) in self._fields.items():
            if section == "progress_weights" or self._field_overridden(field_key):
                continue
            value = preview.get(field_key) if section == "root" else (preview.get(section) or {}).get(field_key)
            if value is None:
                continue
            if isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                widget.setValue(float(value))

    def _field_overridden(self, key: str) -> bool:
        overrides = self.config.overrides()
        for section, values in overrides.items():
            if isinstance(values, dict) and key in values:
                return True
        return key in overrides

    # ------------------------------------------------------------------
    # 操作
    # ------------------------------------------------------------------
    def _save(self) -> None:
        profile = self.profile_control.current
        new_overrides: dict = {}
        effective_defaults = apply_profile(
            {k: v for k, v in self.config.raw.items() if k != "overrides"}, profile
        )

        def differs(value, default) -> bool:
            if isinstance(value, bool) or isinstance(default, bool):
                return bool(value) != bool(default)
            try:
                return abs(float(value) - float(default)) > 1e-6
            except Exception:
                return value != default

        for key, (section, widget) in self._fields.items():
            if isinstance(widget, QCheckBox):
                value = widget.isChecked()
            elif isinstance(widget, QComboBox):
                value = widget.currentData()
            elif isinstance(widget, QSpinBox):
                value = int(widget.value())
            else:
                value = round(float(widget.value()), 4)
            if section == "progress_weights":
                continue
            if section == "root":
                default = effective_defaults.get(key)
                if default is None or differs(value, default):
                    new_overrides[key] = value
            elif section == "asr":
                target_key = ASR_FIELD_ALIASES.get(key, key)
                default = (effective_defaults.get("asr") or {}).get(target_key)
                if default is None or differs(value, default):
                    new_overrides.setdefault("asr", {})[target_key] = value
            else:
                default = (effective_defaults.get(section) or {}).get(key)
                if default is None or differs(value, default):
                    new_overrides.setdefault(section, {})[key] = value

        weights = {
            "scan": round(float(self._fields["scan"][1].value()), 3),
            "ocr": round(float(self._fields["ocr"][1].value()), 3),
            "merge": round(float(self._fields["merge"][1].value()), 3),
            "asr": round(float(self._fields["w_asr"][1].value()), 3),
            "align": round(float(self._fields["w_align"][1].value()), 3),
        }
        default_weights = DEFAULT_CONFIG["progress_weights"]
        if any(abs(weights[k] - default_weights[k]) > 1e-6 for k in weights):
            new_overrides["progress_weights"] = weights

        # 保留当前对话框未管理的覆盖项（例如 UI 记住的目录）
        managed = {"progress_weights", "scan", "ocr", "cache", "preprocess", "asr"}
        preserved = {
            key: value
            for key, value in self.config.overrides().items()
            if key not in managed
        }
        merged: dict = {}
        for key, value in new_overrides.items():
            # new_overrides 里既有 root 级标量（如 frame_interval），也有分节字典（如 scan）
            if isinstance(value, dict):
                existing = merged.get(key)
                if isinstance(existing, dict):
                    existing.update(value)
                else:
                    merged[key] = dict(value)
            else:
                merged[key] = value
        for key, value in preserved.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = {**value, **merged[key]}
            else:
                merged.setdefault(key, value)

        self.config.update(merged)
        self.config.set("profile", profile)
        self.accept()

    def _reset_defaults(self) -> None:
        self.config.clear_overrides()
        self.profile_control.set_current(self.config.current_profile())
        self._load_values()
        self._refresh_cache_label()
        self._toast.show("已恢复默认", "所有手动覆盖参数已清除，当前档位默认值生效", "success")

    def _clear_cache(self) -> None:
        removed, freed = prune_caches(max_gb=0.0, keep_days=0)
        self._refresh_cache_label()
        self._toast.show("缓存已清理", f"删除 {removed} 个任务缓存，释放 {freed} MB", "success")

    def _open_cache_dir(self) -> None:
        import os

        cache_root().mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(cache_root()))  # type: ignore[attr-defined]
        except Exception:
            LOG.exception("打开缓存目录失败")

    def _refresh_cache_label(self) -> None:
        info = cache_overview()
        self.cache_label.setText(
            f"当前缓存：{info['count']} 个任务 / {info['size_mb']} MB · {info['root']}"
        )

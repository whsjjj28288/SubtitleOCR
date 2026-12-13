"""主窗口：顶部工具栏 + 左视频右字幕 + 底部大进度卡片 + 状态栏 + Toast。"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import align_utils, asr_utils, dedupe_utils, export_utils, video_utils
from ..cache_utils import cache_overview, prune_caches
from ..config import PERF_PROFILES, manager
from ..paths import APP_TITLE, APP_VERSION, cache_root, data_root, logs_root
from ..perf_utils import human_seconds
from ..pipeline import PipelineOptions, PipelineResult
from ..progress_utils import STAGE_EXPORT, ProgressState, format_clock, format_duration_cn
from ..worker import ExportWorker, PipelineWorker
from . import icons
from .settings_dialog import SettingsDialog
from .theme import COLORS, add_shadow, fade_in, qcolor
from .widgets import (
    AnimatedButton,
    ToggleSwitch,
    Card,
    Chip,
    EmptyState,
    IconButton,
    ProgressCard,
    SegmentedControl,
    Spinner,
    SubtitleTable,
    ToastManager,
    VideoPlayerPanel,
)

LOG = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    processing_finished = Signal(object)
    processing_failed = Signal(str)
    export_finished = Signal(dict)
    export_failed = Signal(str)

    def __init__(self, config=None, parent=None) -> None:
        super().__init__(parent)
        self.config = config or manager()
        self.video_info: video_utils.VideoInfo | None = None
        self.video_path: str = ""
        self.regions: list[video_utils.Region] = []
        self.segments: list[dict] = []
        self.raw_records: list[dict] = []
        self.perf_report: dict | None = None
        self.last_state: ProgressState | None = None
        self.worker: PipelineWorker | None = None
        self.export_worker: ExportWorker | None = None
        self._last_cache_key = ""
        self._last_export_dir = ""
        self._force_rerun = False
        self._dirty = False
        self._current_segment_id: int | None = None
        self._suppress_seek = False
        self._log_lines: deque[str] = deque(maxlen=400)
        self._busy = False

        self.setWindowTitle(f"{APP_TITLE} · SubtitleOCR")
        self.setWindowIcon(icons.app_icon())
        self.setMinimumSize(1180, 760)
        ui = self.config.section("ui")
        self.resize(int(ui.get("window_width", 1420)), int(ui.get("window_height", 900)))
        self.setAcceptDrops(True)

        self._toast = ToastManager(self, top_offset=72)
        self._edit_timer = QTimer(self)
        self._edit_timer.setSingleShot(True)
        self._edit_timer.setInterval(450)
        self._edit_timer.timeout.connect(self._apply_editor_text)

        self._build_ui()
        self._build_shortcuts()
        self._sync_asr_controls()
        self._refresh_all()
        self._update_cache_chip()

        target = ui.get("last_video") or ""
        if target and Path(target).exists():
            QTimer.singleShot(200, lambda: self.load_video_path(target, silent=True))

    # ==================================================================
    # UI 构建
    # ==================================================================
    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("Central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(18, 14, 18, 12)
        root.setSpacing(12)

        root.addWidget(self._build_header())
        root.addWidget(self._build_asr_bar())

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self._build_left(), 6)
        body.addWidget(self._build_right(), 5)
        root.addLayout(body, 1)

        self.progress_card = ProgressCard()
        self.progress_card.cancel_requested.connect(self._on_cancel_clicked)
        self.progress_card.set_idle("打开视频并框选字幕区域后开始识别")
        root.addWidget(self.progress_card)

        self._build_statusbar()
        self._central = central

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setFixedHeight(58)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(12)

        logo = QLabel()
        logo.setPixmap(icons.render_pixmap("logo", 38, "#FFFFFF"))
        logo.setFixedSize(38, 38)
        layout.addWidget(logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        title = QLabel("字幕 OCR 提取与校对")
        title.setObjectName("Title")
        subtitle = QLabel("本地处理 · 不上传视频 · 变化检测加速")
        subtitle.setObjectName("Subtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        layout.addLayout(title_col)
        layout.addSpacing(6)
        self.version_chip = Chip(f"v{APP_VERSION}", "neutral")
        layout.addWidget(self.version_chip)
        layout.addStretch(1)

        self.open_btn = AnimatedButton("打开视频", "open", "primary", height=38)
        self.open_btn.setMinimumWidth(118)
        self.open_btn.clicked.connect(self.open_video)
        layout.addWidget(self.open_btn)

        profile_box = QVBoxLayout()
        profile_box.setSpacing(2)
        profile_label = QLabel("性能档位")
        profile_label.setObjectName("Dim")
        profile_label.setAlignment(Qt.AlignCenter)
        profile_box.addWidget(profile_label)
        self.profile_control = SegmentedControl(
            [(key, PERF_PROFILES[key]["label"], PERF_PROFILES[key]["desc"]) for key in ("fast", "balanced", "precise")],
            self.config.current_profile(),
            width=214,
            height=32,
        )
        self.profile_control.changed.connect(self._on_profile_changed)
        profile_box.addWidget(self.profile_control)
        layout.addLayout(profile_box)

        self.scan_settings_btn = AnimatedButton("抽帧设置", "crop", "ghost", height=38)
        self.scan_settings_btn.clicked.connect(lambda: self.open_settings("scan"))
        layout.addWidget(self.scan_settings_btn)

        self.settings_btn = IconButton("settings", "ghost", 38, "设置")
        self.settings_btn.clicked.connect(lambda: self.open_settings(""))
        layout.addWidget(self.settings_btn)

        self.start_btn = AnimatedButton("开始识别", "spark", "accent", height=40, icon_size=18)
        self.start_btn.setMinimumWidth(132)
        self.start_btn.clicked.connect(self.start_processing)
        layout.addWidget(self.start_btn)

        self.export_btn = AnimatedButton("导出", "export", "secondary", height=38)
        self.export_btn.setMinimumWidth(100)
        self.export_btn.clicked.connect(self._show_export_menu)
        layout.addWidget(self.export_btn)

        self.more_btn = IconButton("more", "ghost", 38, "更多")
        self.more_btn.clicked.connect(self._show_more_menu)
        layout.addWidget(self.more_btn)
        return header

    # ------------------------------------------------------------------
    # 语音辅助工具栏
    # ------------------------------------------------------------------
    def _build_asr_bar(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(38)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.setSpacing(9)

        icon = QLabel()
        icon.setPixmap(icons.render_pixmap("spark", 14, COLORS["accent"]))
        layout.addWidget(icon)
        label = QLabel("语音辅助")
        label.setObjectName("SectionTitle")
        layout.addWidget(label)

        asr_cfg = self.config.section("asr")
        self.asr_toggle = ToggleSwitch(bool(asr_cfg.get("enabled", False)))
        self.asr_toggle.setToolTip("开启后会在 OCR 之后本地识别音轨，结果仅作参考")
        self.asr_toggle.toggled.connect(self._on_asr_toggle)
        layout.addWidget(self.asr_toggle)

        self.asr_model_control = SegmentedControl(
            [
                ("off", "关闭", "关闭语音辅助"),
                ("tiny", "tiny", "最快，约 72MB"),
                ("base", "base", "均衡，约 138MB"),
                ("small", "small", "最准，需要自行放入 models/asr/small"),
            ],
            self._asr_model_key(),
            width=292,
            height=30,
        )
        self.asr_model_control.changed.connect(self._on_asr_model_changed)
        layout.addWidget(self.asr_model_control)

        self.asr_lang_control = SegmentedControl(
            [
                ("auto", "自动", "自动检测语言"),
                ("zh", "中文", "中文（简体输出）"),
                ("en", "英文", "英文"),
            ],
            str(asr_cfg.get("language", "auto") or "auto"),
            width=204,
            height=30,
        )
        self.asr_lang_control.changed.connect(self._on_asr_language_changed)
        layout.addWidget(self.asr_lang_control)

        self.asr_hint = QLabel("本地离线 · 仅作 OCR 参考")
        self.asr_hint.setObjectName("Dim")
        layout.addWidget(self.asr_hint)
        layout.addStretch(1)
        self.asr_install_chip = Chip("", "neutral")
        layout.addWidget(self.asr_install_chip)
        return bar

    def _asr_model_key(self) -> str:
        cfg = self.config.section("asr")
        if not cfg.get("enabled"):
            return "off"
        return str(cfg.get("model", "base") or "base")

    @staticmethod
    def _language_label(value: str) -> str:
        return {"auto": "自动", "zh": "中文", "en": "英文"}.get(value, value)

    def _sync_asr_controls(self) -> None:
        cfg = self.config.section("asr")
        enabled = bool(cfg.get("enabled"))
        self.asr_toggle.set_checked(enabled)
        self.asr_model_control.set_current(self._asr_model_key())
        self.asr_lang_control.set_current(str(cfg.get("language", "auto") or "auto"))
        installed = asr_utils.available_models()
        model = str(cfg.get("model", "base") or "base")
        if enabled:
            if not installed:
                self.asr_install_chip.setText("模型缺失")
                self.asr_install_chip.set_kind("danger")
            elif model not in installed:
                self.asr_install_chip.setText(f"{model} 未安装 · 回退 {installed[0]}")
                self.asr_install_chip.set_kind("warning")
            else:
                self.asr_install_chip.setText(f"已安装：{'/'.join(installed)}")
                self.asr_install_chip.set_kind("success")
        else:
            self.asr_install_chip.setText("未启用" if installed else "模型缺失")
            self.asr_install_chip.set_kind("neutral" if installed else "warning")
        self._update_asr_chip()

    def _update_asr_chip(self) -> None:
        cfg = self.config.section("asr")
        if cfg.get("enabled"):
            model = str(cfg.get("model", "base") or "base")
            label = {"tiny": "tiny", "base": "base", "small": "small"}.get(model, model)
            self.asr_chip.setText(f"语音 {label}")
            self.asr_chip.set_kind("primary")
        else:
            self.asr_chip.setText("语音关闭")
            self.asr_chip.set_kind("neutral")

    def _after_asr_setting_changed(self, message: str, kind: str = "info") -> None:
        suffix = "；重新识别后生效" if self.segments else ""
        self._toast.show("语音辅助设置", message + suffix, kind, 3600)
        self._set_status(message + suffix)

    def _on_asr_toggle(self, enabled: bool) -> None:
        cfg = dict(self.config.section("asr"))
        cfg["enabled"] = bool(enabled)
        if enabled and not cfg.get("model"):
            cfg["model"] = "base"
        self.config.update({"asr": cfg})
        self._sync_asr_controls()
        self._refresh_all()
        if enabled:
            installed = asr_utils.available_models()
            if not installed:
                self._after_asr_setting_changed("语音模型缺失，识别时会自动跳过", "warning")
                return
            model = str(cfg.get("model", "base"))
            tip = f"模型 {model}，语言 {self._language_label(str(cfg.get('language', 'auto')))}"
            if model not in installed:
                tip += f"（未安装，将回退 {installed[0]}）"
            self._after_asr_setting_changed("已开启，" + tip, "info")
        else:
            self._after_asr_setting_changed("已关闭，将只使用 OCR 文本", "warning")

    def _on_asr_model_changed(self, key: str) -> None:
        cfg = dict(self.config.section("asr"))
        if key == "off":
            cfg["enabled"] = False
        else:
            cfg["enabled"] = True
            cfg["model"] = key
        self.config.update({"asr": cfg})
        self._sync_asr_controls()
        self._refresh_all()
        if key == "off":
            self._after_asr_setting_changed("语音辅助已关闭", "warning")
            return
        installed = asr_utils.available_models()
        if key not in installed:
            self._after_asr_setting_changed(
                f"{key} 模型未安装，将自动回退到 {installed[0]}" if installed else "未安装任何语音模型",
                "warning",
            )
        else:
            self._after_asr_setting_changed(f"语音模型切换为 {key}", "info")

    def _on_asr_language_changed(self, key: str) -> None:
        cfg = dict(self.config.section("asr"))
        cfg["language"] = key
        self.config.update({"asr": cfg})
        self._after_asr_setting_changed(f"语音语言：{self._language_label(key)}", "info")

    def _on_view_changed(self, key: str) -> None:
        self.table.set_view(key)
        ui = dict(self.config.section("ui"))
        ui["asr_view"] = key
        self.config.update({"ui": ui})

    def _update_asr_box(self, seg: dict | None) -> None:
        text = str((seg or {}).get("asr_text", "") or "").strip()
        if not seg or not text:
            self.asr_box.hide()
            return
        similarity = float(seg.get("asr_similarity", 0.0) or 0.0)
        model = str(seg.get("asr_model", "") or "asr")
        language = str(seg.get("asr_language", "") or "")
        meta = f"相似度 {similarity:.0%} · {model}"
        if language:
            meta += f" · {language}"
        self.asr_meta_chip.setText(meta)
        self.asr_meta_chip.set_kind("success" if similarity >= 0.6 else "warning")
        low = bool(seg.get("low_confidence")) or not str(seg.get("text", "")).strip()
        color = COLORS["warning"] if low else COLORS["accent"]
        self.asr_label.setStyleSheet(f"color: {color}; font-size: 12px;")
        self.asr_label.setText(text)
        self.asr_fill_btn.setEnabled(text != str(seg.get("text", "")).strip())
        self.asr_box.show()

    def _apply_asr_reference(self) -> None:
        if self._current_segment_id is None:
            return
        seg = self._segment_by_id(self._current_segment_id)
        if not seg:
            return
        text = str(seg.get("asr_text", "") or "").strip()
        if not text:
            self._toast.show("没有语音参考", "该行没有匹配到语音文本", "warning", 2600)
            return
        seg.setdefault("orig_text", seg.get("text", ""))
        seg["text"] = text
        seg["edited"] = True
        seg["asr_adopted"] = True
        self._dirty = True
        self.table.update_segment_text(self._current_segment_id, text, edited=True)
        self.table.refresh_segment(self._current_segment_id)
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)
        self._update_chips()
        self._update_asr_box(seg)
        self._set_status("已采用语音参考，并标记为人工修改")
        self._toast.show("已填入语音参考", "该行已标记「人工修改 + 采用语音参考」", "success", 3200)

    def export_srt_with_asr(self) -> None:
        if not self.segments:
            self._toast.show("没有可导出的字幕", "请先完成识别", "warning")
            return
        candidates = [
            s for s in self.segments
            if str(s.get("asr_text", "")).strip()
            and (s.get("low_confidence") or not str(s.get("text", "")).strip())
        ]
        if not candidates:
            self._toast.show("没有可替换的行", "低置信度/空文本行没有语音参考", "info", 3000)
            return
        answer = QMessageBox.question(
            self,
            "用语音参考替换低置信度行？",
            f"将把 {len(candidates)} 条「低置信度 / OCR 为空」的字幕替换为语音参考文本，"
            "并标记为人工修改。\n\nSRT 时间轴保持不变，原始 OCR 文本仍保存在缓存中。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        replaced = align_utils.apply_asr_replacements(self.segments, min_similarity=0.30)
        if replaced:
            self.table.set_segments(self.segments, flash=True)
            self._update_chips()
            self.save_edits(silent=True)
            self._toast.show("已替换为语音参考", f"共 {len(replaced)} 条，已标记人工修改", "success", 3600)
        start_dir = self.config.section("export").get("last_dir") or str(Path(self.video_path).parent)
        out_dir = QFileDialog.getExistingDirectory(self, "选择 SRT 导出目录", start_dir)
        if out_dir:
            self._export_to(out_dir, ["srt"], base_name=export_utils.suggested_name(self.video_path, "csv").rsplit(".", 1)[0])

    def _build_left(self) -> QWidget:
        card = Card(padding=16, spacing=10)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("视频预览")
        title.setObjectName("SectionTitle")
        head.addWidget(title)
        self.video_chip = Chip("未加载视频", "neutral")
        head.addWidget(self.video_chip)
        head.addStretch(1)
        self.reselect_hint = QLabel("拖拽框选 · 选中后 Delete 删除")
        self.reselect_hint.setObjectName("Dim")
        head.addWidget(self.reselect_hint)
        self.clear_regions_btn = AnimatedButton("清除框选", "trash", "ghost", height=30)
        self.clear_regions_btn.clicked.connect(self._clear_regions)
        head.addWidget(self.clear_regions_btn)
        card.body().addLayout(head)

        self.player = VideoPlayerPanel()
        self.player.regions_changed.connect(self._on_regions_changed)
        self.player.position_changed.connect(self._on_video_position)
        self.player.media_error.connect(self._on_media_error)
        self.player.hint_changed.connect(lambda msg: self._set_status(msg))
        card.body().addWidget(self.player, 1)

        info_row = QHBoxLayout()
        info_row.setSpacing(10)
        self.video_info_label = QLabel("尚未打开视频")
        self.video_info_label.setObjectName("Mono")
        info_row.addWidget(self.video_info_label)
        info_row.addStretch(1)
        self.timecode_label = QLabel("00:00:00 / 00:00:00")
        self.timecode_label.setObjectName("Mono")
        info_row.addWidget(self.timecode_label)
        card.body().addLayout(info_row)
        return card

    def _build_right(self) -> QWidget:
        card = Card(padding=16, spacing=10)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("字幕校对")
        title.setObjectName("SectionTitle")
        head.addWidget(title)
        self.count_chip = Chip("0 条", "neutral")
        head.addWidget(self.count_chip)
        self.low_chip = Chip("低置信 0", "warning")
        self.low_chip.hide()
        head.addWidget(self.low_chip)
        self.edited_chip = Chip("已修改 0", "success")
        self.edited_chip.hide()
        head.addWidget(self.edited_chip)
        head.addStretch(1)
        card.body().addLayout(head)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        ui_cfg = self.config.section("ui")
        self.view_control = SegmentedControl(
            [
                ("ocr", "OCR", "只看 OCR 文本"),
                ("compare", "对照", "OCR 与语音参考并排"),
                ("asr", "语音", "只看语音参考文本"),
            ],
            ui_cfg.get("asr_view", "compare"),
            width=176,
            height=30,
        )
        self.view_control.changed.connect(self._on_view_changed)
        filter_row.addWidget(self.view_control)
        filter_row.addStretch(1)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("Search")
        self.search_edit.setPlaceholderText("搜索字幕 / 语音文本")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(196)
        self.search_edit.setMinimumHeight(32)
        self.search_edit.textChanged.connect(self._on_search)
        filter_row.addWidget(self.search_edit)
        card.body().addLayout(filter_row)

        self.table = SubtitleTable()
        self.table.setMinimumHeight(200)
        self.table.set_view(ui_cfg.get("asr_view", "compare"))
        self.table.segment_selected.connect(self._on_segment_selected)
        self.table.segment_edited.connect(self._on_table_edited)

        self.table_empty = EmptyState(
            "film",
            "还没有识别结果",
            "加载视频 → 框选字幕区域 → 点击「开始识别」，结果会显示在这里",
        )
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.table_empty)
        self.table_stack.addWidget(self.table)
        card.body().addWidget(self.table_stack, 1)

        detail = QFrame()
        detail.setObjectName("CardSoft")
        detail.setAttribute(Qt.WA_StyledBackground, True)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(12, 10, 12, 10)
        detail_layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.detail_time = QLabel("选择一条字幕查看详情")
        self.detail_time.setObjectName("Mono")
        top.addWidget(self.detail_time)
        self.detail_conf = Chip("--", "neutral")
        top.addWidget(self.detail_conf)
        top.addStretch(1)
        self.preview_label = QLabel()
        self.preview_label.setFixedSize(120, 44)
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setStyleSheet(
            f"background: {COLORS['bg_soft']}; border: 1px solid {COLORS['border']}; border-radius: 6px;"
        )
        top.addWidget(self.preview_label)
        detail_layout.addLayout(top)

        self.asr_box = QFrame()
        self.asr_box.setObjectName("CardSoft")
        self.asr_box.setAttribute(Qt.WA_StyledBackground, True)
        asr_layout = QVBoxLayout(self.asr_box)
        asr_layout.setContentsMargins(10, 6, 10, 6)
        asr_layout.setSpacing(3)
        asr_head = QHBoxLayout()
        asr_head.setSpacing(8)
        asr_title = QLabel("语音参考")
        asr_title.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {COLORS['text']};")
        asr_head.addWidget(asr_title)
        self.asr_meta_chip = Chip("", "primary")
        asr_head.addWidget(self.asr_meta_chip)
        asr_head.addStretch(1)
        self.asr_fill_btn = AnimatedButton("参考语音填入", "spark", "secondary", height=28, icon_size=14)
        self.asr_fill_btn.clicked.connect(self._apply_asr_reference)
        asr_layout.addLayout(asr_head)
        self.asr_label = QLabel("")
        self.asr_label.setWordWrap(True)
        self.asr_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.asr_label.setStyleSheet(f"color: {COLORS['accent']}; font-size: 12px;")
        asr_layout.addWidget(self.asr_label)
        self.asr_box.hide()
        detail_layout.addWidget(self.asr_box)

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("选中字幕行后可在此修改文本，修改会自动标记「人工修改」")
        self.editor.setFixedHeight(62)
        self.editor.textChanged.connect(self._on_editor_changed)
        detail_layout.addWidget(self.editor)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.edit_hint = QLabel("修改后自动保存到内存，导出时生效（Ctrl+S 保存到缓存）")
        self.edit_hint.setObjectName("Dim")
        actions.addWidget(self.edit_hint)
        actions.addStretch(1)
        actions.addWidget(self.asr_fill_btn)
        self.revert_btn = AnimatedButton("还原原文", "refresh", "ghost", height=30)
        self.revert_btn.clicked.connect(self._revert_edit)
        actions.addWidget(self.revert_btn)
        self.apply_btn = AnimatedButton("应用修改", "check", "secondary", height=30)
        self.apply_btn.clicked.connect(self._apply_editor_text)
        actions.addWidget(self.apply_btn)
        detail_layout.addLayout(actions)
        card.body().addWidget(detail)

        self.detail_panel = detail
        detail.setMaximumHeight(268)
        return card

    def _build_statusbar(self) -> None:
        bar = QStatusBar()
        bar.setSizeGripEnabled(False)
        self.setStatusBar(bar)
        self.status_label = QLabel("就绪 · 打开视频开始")
        self.status_label.setObjectName("Dim")
        bar.addWidget(self.status_label, 1)
        self.cache_chip = Chip("缓存 0 项", "neutral")
        bar.addPermanentWidget(self.cache_chip)
        self.ffmpeg_chip = Chip("FFmpeg", "neutral")
        bar.addPermanentWidget(self.ffmpeg_chip)
        self.asr_chip = Chip("语音关闭", "neutral")
        self.asr_chip.setToolTip("语音辅助开关 / 模型档位")
        bar.addPermanentWidget(self.asr_chip)
        self.profile_chip = Chip("均衡", "primary")
        bar.addPermanentWidget(self.profile_chip)
        version = QLabel(f"v{APP_VERSION}")
        version.setObjectName("Dim")
        bar.addPermanentWidget(version)

    def _build_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+O"), self, activated=self.open_video)
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self.start_processing)
        QShortcut(QKeySequence("F5"), self, activated=self.start_processing)
        QShortcut(QKeySequence("Ctrl+E"), self, activated=lambda: self.export_subtitles(["csv", "xlsx", "srt", "txt"]))
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save_edits)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=lambda: self.open_settings(""))
        QShortcut(QKeySequence("Space"), self, activated=self._toggle_play_if_possible)
        QShortcut(QKeySequence("Ctrl+."), self, activated=self._on_cancel_clicked)

    # ==================================================================
    # 状态刷新
    # ==================================================================
    def _refresh_all(self) -> None:
        has_video = self.video_info is not None
        has_segments = bool(self.segments)
        busy = self._busy
        self.start_btn.setEnabled(has_video and bool(self.regions) and not busy)
        self.open_btn.setEnabled(not busy)
        self.settings_btn.setEnabled(not busy)
        self.scan_settings_btn.setEnabled(not busy)
        self.profile_control.setEnabled(not busy)
        if hasattr(self, "asr_toggle"):
            self.asr_toggle.setEnabled(not busy)
            self.asr_model_control.setEnabled(not busy)
            self.asr_lang_control.setEnabled(not busy)
        self.export_btn.setEnabled(has_segments and not busy)
        self.clear_regions_btn.setEnabled(has_video and not busy)
        self.search_edit.setEnabled(has_segments)
        self.player.set_region_editable(has_video and not busy)
        self._update_chips()
        self._update_profile_chip()

    def _update_chips(self) -> None:
        total = len(self.segments)
        low = sum(1 for s in self.segments if s.get("low_confidence"))
        edited = sum(1 for s in self.segments if s.get("edited"))
        self.count_chip.setText(f"{total} 条")
        self.count_chip.set_kind("primary" if total else "neutral")
        self.low_chip.setText(f"低置信 {low}")
        self.low_chip.setVisible(low > 0)
        self.edited_chip.setText(f"已修改 {edited}")
        self.edited_chip.setVisible(edited > 0)
        if total:
            self.table_stack.setCurrentWidget(self.table)
            self.detail_panel.setVisible(True)
        else:
            self.table_stack.setCurrentWidget(self.table_empty)
            self.detail_panel.setVisible(False)

    def _update_profile_chip(self) -> None:
        meta = self.config.profile_meta()
        self.profile_chip.setText(meta.get("label", "均衡"))

    def _update_cache_chip(self) -> None:
        info = cache_overview()
        self.cache_chip.setText(f"缓存 {info['count']} 项 / {info['size_mb']} MB")
        self.cache_chip.setToolTip(info["root"])

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _on_profile_changed(self, key: str) -> None:
        self.config.set_profile(key)
        self._update_profile_chip()
        self._sync_asr_controls()
        meta = PERF_PROFILES.get(key, {})
        self._toast.show(
            f"已切换到「{meta.get('label', key)}」档位",
            meta.get("desc", ""),
            "info",
        )
        self._set_status(f"性能档位：{meta.get('label', key)} · {meta.get('speed_hint', '')}")

    # ==================================================================
    # 打开视频
    # ==================================================================
    def open_video(self) -> None:
        if self._busy:
            self._toast.show("正在处理中", "请等待当前任务完成或取消后再打开新视频", "warning")
            return
        last_dir = self.config.section("ui").get("last_dir") or str(Path.home())
        path, _ = QFileDialog.getOpenFileName(
            self, "打开视频", last_dir, video_utils.open_file_dialog_filter()
        )
        if path:
            self.load_video_path(path)

    def load_video_path(self, path: str, silent: bool = False) -> bool:
        if self._busy:
            return False
        try:
            info = video_utils.probe_video(path)
        except Exception as exc:
            LOG.exception("加载视频失败")
            self._toast.show("无法打开视频", str(exc), "error", 5200)
            self._set_status(f"加载失败：{exc}")
            return False
        self.video_info = info
        self.video_path = info.path
        self.regions = []
        self.segments = []
        self.raw_records = []
        self.perf_report = None
        self._last_cache_key = ""
        self._current_segment_id = None
        self.player.load_video(info)
        self.table.set_segments([], flash=False)
        self.editor.clear()
        self.detail_time.setText("选择一条字幕查看详情")
        self.detail_conf.setText("--")
        self.detail_conf.set_kind("neutral")
        self.preview_label.clear()
        self.asr_box.hide()
        self.video_chip.setText(Path(info.path).name)
        self.video_chip.set_kind("success")
        self.video_info_label.setText(
            f"{info.resolution_text} · {info.fps:.2f} fps · {info.duration_text} · "
            f"{info.codec} · {info.size_text}"
        )
        self.timecode_label.setText(f"00:00:00 / {format_clock(info.duration)}")
        self.progress_card.set_idle("视频已加载，请在画面中拖拽框选字幕区域")
        self._update_chips()
        self._refresh_all()
        self._set_status(f"已加载：{info.summary()}")

        ui = dict(self.config.section("ui"))
        ui["last_video"] = info.path
        ui["last_dir"] = str(Path(info.path).parent)
        self.config.update({"ui": ui})
        if not silent:
            self._toast.show("视频已加载", "在画面上拖拽框选字幕区域，然后点击「开始识别」", "success")
        self._fade_content()
        return True

    def _fade_content(self) -> None:
        try:
            fade_in(self.player.surface, 260, 0.55, 1.0)
        except Exception:
            pass

    # ==================================================================
    # 框选
    # ==================================================================
    def _on_regions_changed(self, regions: list[dict]) -> None:
        self.regions = [
            video_utils.Region(
                id=index,
                x=float(r.get("x", 0.0)),
                y=float(r.get("y", 0.0)),
                w=float(r.get("w", 0.0)),
                h=float(r.get("h", 0.0)),
            )
            for index, r in enumerate(regions)
        ]
        self._refresh_all()
        if self.regions:
            self._set_status(f"已框选 {len(self.regions)} 个字幕区域，可以开始识别")
        else:
            self._set_status("未框选区域 · 在画面中拖拽框选字幕")

    def _clear_regions(self) -> None:
        self.player.clear_regions()
        self.regions = []
        self._refresh_all()
        self._toast.show("已清除框选", "重新在画面上拖拽即可", "info", 2200)

    def set_regions_relative(self, rects: list[tuple[float, float, float, float]]) -> None:
        data = [{"id": i, "x": r[0], "y": r[1], "w": r[2], "h": r[3]} for i, r in enumerate(rects)]
        self.player.set_regions(data)
        self._on_regions_changed(data)

    # ==================================================================
    # 开始识别
    # ==================================================================
    def start_processing(self, force_rerun: bool | None = None) -> None:
        if self._busy:
            self._toast.show("正在处理中", "可点击进度卡片上的「取消」中止当前任务", "warning")
            return
        if not self.video_info:
            self._toast.show("请先打开视频", "支持 MP4 / MKV / MOV / AVI 等格式", "warning")
            return
        if not self.regions:
            self._toast.show("请先框选字幕区域", "在视频画面上拖拽出一个矩形区域", "warning")
            self.player.overlay.setFocus()
            return
        cfg = self.config.effective()
        cfg["cpu_threads"] = self.config.ocr_threads()
        cfg["profile_label"] = self.config.profile_meta().get("label", "")
        force = self._force_rerun if force_rerun is None else force_rerun
        self._force_rerun = False
        options = PipelineOptions(
            video_path=self.video_path,
            regions=list(self.regions),
            config=cfg,
            use_cache=bool((cfg.get("cache") or {}).get("enabled", True)),
            force_rerun=force,
        )
        self.segments = []
        self.raw_records = []
        self.perf_report = None
        self.table.set_segments([], flash=False)
        self.editor.clear()
        self.preview_label.clear()
        self._current_segment_id = None
        self._busy = True
        self.player.pause()
        self.progress_card.begin_processing(
            f"缓存{'已启用' if options.use_cache else '已关闭'}",
            asr_enabled=bool((cfg.get("asr") or {}).get("enabled")),
        )
        self._refresh_all()
        self._update_chips()
        self._set_status("正在准备识别…")
        asr_on = bool((cfg.get("asr") or {}).get("enabled"))
        self._toast.show(
            "开始识别",
            "首次加载 OCR 模型需要数秒，请稍候" + ("；语音辅助已开启" if asr_on else ""),
            "info",
            3000,
        )

        worker = PipelineWorker(options, self)
        worker.progress.connect(self._on_pipeline_progress)
        worker.log.connect(self._on_pipeline_log)
        worker.finished_ok.connect(self._on_pipeline_finished)
        worker.failed.connect(self._on_pipeline_failed)
        worker.finished.connect(worker.deleteLater)
        self.worker = worker
        worker.start()

    def _on_pipeline_progress(self, state: ProgressState) -> None:
        self.last_state = state
        self.progress_card.update_progress(state)
        if state.detail:
            self._set_status(f"{state.stage_label} · {state.detail}")

    def _on_pipeline_log(self, message: str) -> None:
        self._log_lines.append(message)
        LOG.info("pipeline: %s", message)
        self._set_status(message)

    def _on_pipeline_finished(self, result: PipelineResult) -> None:
        worker = self.sender()
        if worker is not None and worker is not self.worker:
            return
        self.worker = None
        self._busy = False
        self.segments = list(result.segments or [])
        self.raw_records = list(result.raw_records or [])
        self.perf_report = result.perf
        self._last_cache_key = result.cache_key or ""
        self.table.set_segments(self.segments, flash=bool(self.segments))
        self.search_edit.clear()
        self._update_chips()
        self._refresh_all()
        self._update_cache_chip()
        asr_meta = result.asr_meta or {}
        if asr_meta.get("enabled") and asr_meta.get("skipped_reason"):
            self._toast.show(
                "语音辅助已跳过",
                f"{asr_meta.get('skipped_reason')}（OCR 结果不受影响）",
                "warning",
                4600,
            )
        elif asr_meta.get("enabled"):
            reference_rows = sum(1 for s in self.segments if str(s.get("asr_text", "")).strip())
            if reference_rows:
                cache_text = "缓存命中" if asr_meta.get("cached") else "新建"
                self._toast.show(
                    "语音参考已对齐",
                    f"{reference_rows} 条字幕带语音参考（{asr_meta.get('model')} · {cache_text}），"
                    "可在「对照」视图中核查",
                    "info",
                    4600,
                )
                if self.table.view() == "ocr":
                    self.view_control.set_current("compare", emit=True)
        state = self.last_state or self._fallback_state()

        if result.cancelled:
            summary = f"已取消 · 保留 {len(self.segments)} 条结果（缓存已保存，可稍后继续）"
            self.progress_card.set_cancelled(state, summary)
            self._set_status(summary)
            self._toast.show("已取消处理", "已完成的结果与缓存均已保留", "warning", 4200)
        elif not self.segments:
            summary = "未识别到字幕：请检查框选区域是否覆盖字幕，或降低置信度阈值/切换精确档位"
            self.progress_card.set_completed(state, summary)
            self.table_empty.set_text("没有识别到字幕", "请确认框选区域覆盖字幕文字；也可在设置中降低置信度阈值或切换精确档位", "warning")
            self._update_chips()
            self._set_status(summary)
            self._toast.show("没有识别到字幕", "请检查框选区域，或切换「精确」档位重试", "warning", 5200)
        else:
            elapsed = state.elapsed if state.elapsed else 0.0
            stats = result.perf or {}
            saved = stats.get("estimated_saved_seconds")
            extra = ""
            if isinstance(saved, (int, float)) and saved > 0:
                extra = f" · 预计比朴素逐帧 OCR 节省 {human_seconds(saved)}（估算）"
            summary = f"共 {len(self.segments)} 条字幕 · 总耗时 {format_duration_cn(elapsed)}{extra}"
            self.progress_card.set_completed(state, summary)
            self._set_status(summary)
            prefix = "缓存命中，已直接载入" if result.from_cache else "处理完成"
            self._toast.show(prefix, summary, "success", 4800)
            self.save_edits(silent=True)
        self.processing_finished.emit(result)

    def _on_pipeline_failed(self, message: str) -> None:
        worker = self.sender()
        if worker is not None and worker is not self.worker:
            return
        self.worker = None
        self._busy = False
        self._refresh_all()
        self.progress_card.set_error(message)
        self._set_status(f"处理失败：{message}")
        self._toast.show("处理失败", message, "error", 6000)
        LOG.error("处理失败: %s", message)
        self.processing_failed.emit(message)

    def _fallback_state(self) -> ProgressState:
        state = ProgressState()
        state.video_total = self.video_info.duration if self.video_info else 0.0
        state.video_time = state.video_total
        state.elapsed = 0.0
        state.finished = True
        state.overall = 1.0
        return state

    def _on_cancel_clicked(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.progress_card.cancel_btn.setEnabled(False)
            self.progress_card.cancel_btn.setText("正在取消…")
            self._set_status("正在取消，已完成的缓存会保留…")
            self._toast.show("正在取消", "已完成部分会自动保留到缓存，下次可继续", "warning", 3000)
        elif self.export_worker is not None:
            self.export_worker.cancel()
            self.progress_card.cancel_btn.setEnabled(False)
            self.progress_card.cancel_btn.setText("正在取消…")
            self._set_status("正在取消导出…")

    # ==================================================================
    # 视频联动
    # ==================================================================
    def _on_video_position(self, seconds: float) -> None:
        if self.video_info:
            self.timecode_label.setText(
                f"{format_clock(seconds)} / {format_clock(self.video_info.duration)}"
            )

    def _on_media_error(self, message: str) -> None:
        LOG.warning("媒体播放错误: %s", message)
        if message:
            self._set_status(f"播放器提示：{message}（可拖动进度条预览）")

    def _toggle_play_if_possible(self) -> None:
        if self.editor.hasFocus():
            return
        self.player.toggle_play()

    # ==================================================================
    # 字幕选择 / 编辑
    # ==================================================================
    def _segment_by_id(self, segment_id: int) -> dict | None:
        for seg in self.segments:
            if int(seg.get("id", 0)) == segment_id:
                return seg
        return None

    def _on_segment_selected(self, segment_id: int) -> None:
        seg = self._segment_by_id(segment_id)
        if not seg:
            return
        self._current_segment_id = segment_id
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", 0.0))
        self.detail_time.setText(f"{format_clock(start)} → {format_clock(end)}  ·  区域 {int(seg.get('region', 0)) + 1}")
        conf = float(seg.get("confidence", 0.0))
        self.detail_conf.setText(f"置信度 {conf:.0%}")
        self.detail_conf.set_kind("success" if conf >= 0.85 else ("primary" if conf >= 0.6 else "warning"))
        self.editor.blockSignals(True)
        self.editor.setPlainText(seg.get("text", ""))
        self.editor.blockSignals(False)
        self._show_crop_preview(seg)
        self._update_asr_box(seg)
        if not self._suppress_seek:
            self.player.seek(max(0.0, start + 0.01))
        self._set_status(f"已定位到 {format_clock(start)} · {len(seg.get('text', ''))} 字符")

    def _show_crop_preview(self, seg: dict) -> None:
        self.preview_label.clear()
        name = str(seg.get("image") or "")
        if not name or not self._last_cache_key:
            return
        path = cache_root() / self._last_cache_key / "crops" / name
        if path.exists():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                self.preview_label.setPixmap(
                    pixmap.scaled(self.preview_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
        else:
            self.preview_label.setText("无预览")

    def _on_editor_changed(self) -> None:
        if self._current_segment_id is None:
            return
        self._edit_timer.start()

    def _apply_editor_text(self) -> None:
        if self._current_segment_id is None:
            return
        seg = self._segment_by_id(self._current_segment_id)
        if seg is None:
            return
        text = self.editor.toPlainText()
        if text == seg.get("text", ""):
            return
        seg.setdefault("orig_text", seg.get("text", ""))
        seg["text"] = text
        seg["edited"] = True
        self._dirty = True
        self.table.update_segment_text(self._current_segment_id, text, edited=True)
        self._update_chips()
        self._set_status("已标记「人工修改」，导出时生效（Ctrl+S 可保存到缓存）")

    def _on_table_edited(self, segment_id: int, text: str) -> None:
        seg = self._segment_by_id(segment_id)
        if seg is None:
            return
        seg.setdefault("orig_text", seg.get("text", ""))
        seg["text"] = text
        seg["edited"] = True
        self._dirty = True
        if self._current_segment_id == segment_id:
            self.editor.blockSignals(True)
            self.editor.setPlainText(text)
            self.editor.blockSignals(False)
        self._update_chips()
        self._set_status("已标记「人工修改」")

    def _revert_edit(self) -> None:
        if self._current_segment_id is None:
            return
        seg = self._segment_by_id(self._current_segment_id)
        if seg is None:
            return
        original = seg.get("orig_text")
        if original is None:
            self._toast.show("没有可还原的原文", "该条字幕尚未被修改", "info", 2200)
            return
        seg["text"] = original
        seg["edited"] = False
        self._dirty = True
        self.editor.blockSignals(True)
        self.editor.setPlainText(original)
        self.editor.blockSignals(False)
        self.table.update_segment_text(self._current_segment_id, original, edited=False)
        self._update_chips()
        self._set_status("已还原为 OCR 原文")

    def _on_search(self, text: str) -> None:
        self.table.set_filter(text)

    def save_edits(self, silent: bool = False) -> None:
        if not self.segments or not self._last_cache_key:
            if not silent:
                self._toast.show("暂无可保存的结果", "请先完成一次识别", "info", 2400)
            return
        path = cache_root() / self._last_cache_key / "result.json"
        try:
            data = {}
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
            data.setdefault("complete", True)
            data["segments"] = self.segments
            data["edited_at"] = time.time()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
            self._dirty = False
            if not silent:
                self._toast.show("校对结果已保存", f"已写入缓存：{path.name}", "success", 3000)
                self._set_status("校对结果已保存到缓存")
        except Exception as exc:
            LOG.exception("保存校对结果失败")
            if not silent:
                self._toast.show("保存失败", str(exc), "error", 4200)

    # ==================================================================
    # 导出
    # ==================================================================
    def _show_export_menu(self) -> None:
        menu = QMenu(self)
        actions = [
            ("全部格式（CSV + Excel + SRT + TXT）", lambda: self.export_subtitles(["csv", "xlsx", "srt", "txt"])),
            ("仅 CSV 表格", lambda: self.export_subtitles(["csv"])),
            ("仅 Excel 工作簿", lambda: self.export_subtitles(["xlsx"])),
            ("仅 SRT 字幕", lambda: self.export_subtitles(["srt"])),
            ("仅 TXT 文本", lambda: self.export_subtitles(["txt"])),
        ]
        for label, slot in actions:
            action = QAction(label, menu)
            action.triggered.connect(slot)
            menu.addAction(action)
        menu.addSeparator()
        srt_asr_action = QAction("SRT：低置信度行用语音参考替换…", menu)
        srt_asr_action.triggered.connect(self.export_srt_with_asr)
        menu.addAction(srt_asr_action)
        menu.addSeparator()
        raw_action = QAction("导出原始 OCR 数据（CSV）", menu)
        raw_action.triggered.connect(self.export_raw)
        menu.addAction(raw_action)
        perf_action = QAction("导出性能日志（JSON）", menu)
        perf_action.triggered.connect(self.export_perf_log)
        menu.addAction(perf_action)
        menu.addSeparator()
        open_action = QAction("打开导出目录", menu)
        open_action.triggered.connect(self._open_export_dir)
        menu.addAction(open_action)

        pos = self.export_btn.mapToGlobal(QPoint(0, self.export_btn.height() + 6))
        menu.exec(pos)

    def export_subtitles(self, formats: list[str]) -> None:
        if self._busy:
            self._toast.show("正在处理中", "请等待当前任务完成后再导出", "warning")
            return
        if not self.segments:
            self._toast.show("没有可导出的字幕", "请先完成识别", "warning")
            return
        start_dir = self.config.section("export").get("last_dir") or str(Path(self.video_path).parent or data_root())
        out_dir = QFileDialog.getExistingDirectory(self, "选择导出目录", start_dir)
        if not out_dir:
            return
        self._export_to(out_dir, formats)

    def _export_to(self, out_dir: str, formats: list[str], base_name: str | None = None) -> None:
        rows = dedupe_utils.segments_to_rows(self.segments)
        base = base_name or export_utils.suggested_name(self.video_path, "csv").rsplit(".", 1)[0]
        self._last_export_dir = out_dir
        self._busy = True
        self.progress_card.begin_processing("导出中")
        self.progress_card.cancel_btn.setText("取消")
        self.progress_card.cancel_btn.show()
        self._refresh_all()
        self._set_status(f"正在导出 {len(formats)} 种格式…")
        worker = ExportWorker(rows, formats, out_dir, base, self)
        worker.progress.connect(self._on_export_progress)
        worker.log.connect(self._on_pipeline_log)
        worker.finished_ok.connect(self._on_export_finished)
        worker.failed.connect(self._on_export_failed)
        worker.finished.connect(worker.deleteLater)
        self.export_worker = worker
        worker.start()

    def _on_export_progress(self, state: ProgressState) -> None:
        self.last_state = state
        self.progress_card.update_progress(state)
        self._set_status(f"导出 · {state.detail or '写入文件'} · {state.frame_text}")

    def _on_export_finished(self, result: dict) -> None:
        worker = self.sender()
        if worker is not None and worker is not self.export_worker:
            return
        self.export_worker = None
        self._busy = False
        self._refresh_all()
        files = result.get("files") or []
        seconds = result.get("seconds", 0)
        if result.get("cancelled"):
            self.progress_card.set_cancelled(
                self.last_state or self._fallback_state(), f"导出已取消，已完成 {len(files)} 个文件"
            )
            self._toast.show("导出已取消", f"已生成 {len(files)} 个文件", "warning", 3200)
        else:
            names = "、".join(Path(f).name for f in files[:4]) or "无"
            summary = f"已导出 {len(files)} 个文件 · 耗时 {seconds:.1f} 秒 · {names}"
            state = self.last_state or self._fallback_state()
            self.progress_card.set_completed(state, summary)
            self._toast.show("导出完成", summary, "success", 5200)
            self._set_status(summary)
            export_cfg = dict(self.config.section("export"))
            export_cfg["last_dir"] = str(Path(files[0]).parent) if files else self._last_export_dir
            self.config.update({"export": export_cfg})
            self.save_edits(silent=True)
        self.export_finished.emit(result)

    def _on_export_failed(self, message: str) -> None:
        worker = self.sender()
        if worker is not None and worker is not self.export_worker:
            return
        self.export_worker = None
        self._busy = False
        self._refresh_all()
        self.progress_card.set_error(message)
        self._toast.show("导出失败", message, "error", 5200)
        self._set_status(f"导出失败：{message}")
        self.export_failed.emit(message)

    def export_raw(self) -> None:
        if not self.raw_records:
            self._toast.show("没有原始 OCR 数据", "请先完成一次识别", "warning", 2600)
            return
        start_dir = self.config.section("export").get("last_dir") or str(Path(self.video_path).parent)
        path, _ = QFileDialog.getSaveFileName(
            self, "导出原始 OCR 数据",
            str(Path(start_dir) / export_utils.suggested_name(self.video_path, "raw.csv")),
            "CSV 文件 (*.csv)",
        )
        if not path:
            return
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            export_utils.export_raw_csv(path, self.raw_records)
            QApplication.restoreOverrideCursor()
            self._toast.show("原始数据已导出", Path(path).name, "success", 3200)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            self._toast.show("导出失败", str(exc), "error", 4200)

    def export_perf_log(self) -> None:
        if not self.perf_report:
            self._toast.show("暂无性能数据", "完成一次识别后即可导出性能日志", "info", 2600)
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出性能日志",
            str(Path.home() / "SubtitleOCR_perf.json"),
            "JSON 文件 (*.json)",
        )
        if not path:
            return
        try:
            Path(path).write_text(json.dumps(self.perf_report, ensure_ascii=False, indent=2), encoding="utf-8")
            self._toast.show("性能日志已导出", Path(path).name, "success", 3200)
        except Exception as exc:
            self._toast.show("导出失败", str(exc), "error", 4200)

    def _open_export_dir(self) -> None:
        target = self._last_export_dir or self.config.section("export").get("last_dir") or str(data_root())
        try:
            if Path(target).exists():
                os.startfile(str(target))  # type: ignore[attr-defined]
        except Exception:
            LOG.exception("打开目录失败")

    # ==================================================================
    # 菜单 / 设置 / 帮助
    # ==================================================================
    def _show_more_menu(self) -> None:
        menu = QMenu(self)
        save_action = QAction("保存校对结果到缓存", menu)
        save_action.triggered.connect(lambda: self.save_edits())
        menu.addAction(save_action)
        perf_action = QAction("查看本次性能报告", menu)
        perf_action.triggered.connect(self.show_perf_dialog)
        menu.addAction(perf_action)
        menu.addSeparator()
        clear_action = QAction("清除当前视频缓存", menu)
        clear_action.triggered.connect(self.clear_current_cache)
        menu.addAction(clear_action)
        cache_action = QAction("打开缓存目录", menu)
        cache_action.triggered.connect(self._open_cache_dir)
        menu.addAction(cache_action)
        prune_action = QAction("按上限清理旧缓存", menu)
        prune_action.triggered.connect(self._prune_cache)
        menu.addAction(prune_action)
        menu.addSeparator()
        guide_action = QAction("使用说明", menu)
        guide_action.triggered.connect(self.show_guide)
        menu.addAction(guide_action)
        about_action = QAction("关于 SubtitleOCR", menu)
        about_action.triggered.connect(self.show_about)
        menu.addAction(about_action)
        pos = self.more_btn.mapToGlobal(QPoint(0, self.more_btn.height() + 6))
        menu.exec(pos)

    def open_settings(self, focus: str = "") -> None:
        dialog = SettingsDialog(self, focus_section=focus)
        if dialog.exec() == QDialog.Accepted:
            self.profile_control.set_current(self.config.current_profile())
            self._update_profile_chip()
            self._refresh_all()
            self._toast.show("设置已保存", "新的参数将在下次开始识别时生效", "success", 3200)
            self._set_status(
                f"设置已更新 · 档位 {self.config.profile_meta().get('label')} · "
                f"扫描帧率 {self.config.scan_fps():.2f} fps"
            )

    def clear_current_cache(self) -> None:
        if not self._last_cache_key:
            self._toast.show("没有可清除的缓存", "请先完成一次识别", "info", 2400)
            return
        cache_dir = cache_root() / self._last_cache_key
        try:
            import shutil

            shutil.rmtree(cache_dir, ignore_errors=True)
            self._last_cache_key = ""
            self._update_cache_chip()
            self._toast.show("缓存已清除", "下次识别将重新处理", "success", 3000)
        except Exception as exc:
            self._toast.show("清除失败", str(exc), "error", 3600)

    def _open_cache_dir(self) -> None:
        cache_root().mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(cache_root()))  # type: ignore[attr-defined]
        except Exception:
            LOG.exception("打开缓存目录失败")

    def _prune_cache(self) -> None:
        cache_cfg = self.config.section("cache")
        removed, freed = prune_caches(
            max_gb=float(cache_cfg.get("max_gb", 4.0)), keep_days=int(cache_cfg.get("keep_days", 30))
        )
        self._update_cache_chip()
        self._toast.show("缓存已清理", f"删除 {removed} 个任务，释放 {freed} MB", "success", 3200)

    def show_perf_dialog(self) -> None:
        if not self.perf_report:
            self._toast.show("暂无性能数据", "完成一次识别后可查看各阶段耗时与缓存命中", "info", 2800)
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("性能报告")
        dialog.resize(680, 560)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 16)
        title = QLabel("本次处理性能")
        title.setObjectName("Title")
        layout.addWidget(title)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setStyleSheet("font-family: 'Cascadia Mono', Consolas, monospace; font-size: 12px;")
        view.setPlainText(_format_perf(self.perf_report))
        layout.addWidget(view, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        export_btn = AnimatedButton("导出 JSON", "export", "secondary")
        export_btn.clicked.connect(self.export_perf_log)
        row.addWidget(export_btn)
        close_btn = AnimatedButton("关闭", None, "primary")
        close_btn.clicked.connect(dialog.accept)
        row.addWidget(close_btn)
        layout.addLayout(row)
        dialog.exec()

    def show_guide(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("使用说明")
        dialog.resize(720, 620)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 16)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QLabel()
        content.setWordWrap(True)
        content.setTextFormat(Qt.RichText)
        content.setText(_GUIDE_HTML)
        content.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 13px; line-height: 1.6;")
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        ok = AnimatedButton("开始使用", "check", "primary")
        ok.clicked.connect(dialog.accept)
        row.addWidget(ok)
        layout.addLayout(row)
        dialog.exec()

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            "关于 SubtitleOCR",
            f"<b>{APP_TITLE}</b><br/>版本 {APP_VERSION}<br/><br/>"
            "本地运行的字幕 OCR 初稿工具：FFmpeg 抽帧 + PaddleOCR 识别 + 人工校对。<br/>"
            "所有处理都在本机完成，不上传任何视频或截图。<br/><br/>"
            f"数据目录：{data_root()}",
        )

    # ==================================================================
    # 窗口事件
    # ==================================================================
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_toast"):
            self._toast._layout()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if video_utils.is_video_file(url.toLocalFile()):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if video_utils.is_video_file(path):
                self.load_video_path(path)
                break

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait(2500)
        if self.export_worker is not None:
            self.export_worker.cancel()
            self.export_worker.wait(2000)
        if self._dirty:
            self.save_edits(silent=True)
        ui = dict(self.config.section("ui"))
        ui["window_width"] = self.width()
        ui["window_height"] = self.height()
        self.config.update({"ui": ui})
        super().closeEvent(event)


# ---------------------------------------------------------------------------
# 文案
# ---------------------------------------------------------------------------
_GUIDE_HTML = """
<h3 style="color:#EAF1FF">三步得到字幕初稿</h3>
<ol>
<li><b>打开视频</b>：点击左上角「打开视频」，或把视频文件拖进窗口。首帧会立即预览。</li>
<li><b>框选字幕区域</b>：在画面上按住鼠标拖出一个矩形，覆盖字幕文字即可；支持最多 4 个区域（双语字幕可分别框选）。
选中区域后按 <code>Delete</code> 可删除，点「清除框选」可全部重来。</li>
<li><b>开始识别</b>：点击「开始识别」。底部进度卡片会显示阶段、百分比、帧号、视频时间位置、预计剩余时间；
随时可以点「取消」，已完成的结果和缓存都会保留。</li>
</ol>
<h3 style="color:#EAF1FF">校对与导出</h3>
<ul>
<li>点击右侧表格任意一行，视频会跳到对应时间点；下方编辑框可直接改文本，修改会自动标记「人工修改」（绿色胶囊）。</li>
<li>「导出」支持 CSV / Excel / SRT / TXT，也可以导出原始 OCR 数据和性能日志。</li>
<li><code>Ctrl+S</code> 把校对结果写回缓存，下次打开同一视频无需重新识别。</li>
</ul>
<h3 style="color:#EAF1FF">性能档位怎么选</h3>
<ul>
<li><b>快速</b>：抽帧更稀、预处理更轻，适合低配电脑和「先出初稿」。</li>
<li><b>均衡</b>：默认推荐，速度与准确率平衡。</li>
<li><b>精确</b>：抽帧更密、低置信度会重试，适合字幕小、背景复杂的视频。</li>
</ul>
<p>静态画面会自动跳过、相同文本会合并，所以实际 OCR 次数远少于视频总帧数。处理完成后可在「更多 → 性能报告」查看各阶段耗时、缓存命中与「相比朴素逐帧 OCR 的估算节省时间」。</p>
<h3 style="color:#EAF1FF">常见问题</h3>
<ul>
<li><b>识别不全</b>：检查框选是否切到字幕边缘；尝试「精确」档位，或在设置里降低置信度阈值。</li>
<li><b>速度慢</b>：切换「快速」档位；设置里关闭去噪与方向分类；减少 OCR 线程数可避免占满 CPU。</li>
<li><b>没有字幕</b>：说明该区域画面没有变化或没有文字，可重新框选后重试。</li>
</ul>
"""


def _format_perf(report: dict) -> str:
    counters = report.get("counters") or {}
    stages = report.get("stage_seconds") or {}
    avg = report.get("avg_ocr_seconds")
    lines = [
        f"性能档位      : {report.get('profile_label') or report.get('profile')}",
        f"视频          : {Path(str(report.get('video', ''))).name}",
        f"视频时长      : {human_seconds(report.get('video_duration'))}",
        f"区域数        : {report.get('regions')}",
        "",
        "阶段耗时",
        f"  探测视频    : {stages.get('probe', 0):.2f} s",
        f"  扫描抽帧    : {stages.get('scan', 0):.2f} s",
        f"  预处理      : {stages.get('preprocess', 0):.2f} s",
        f"  引擎初始化  : {stages.get('engine_init', 0):.2f} s",
        f"  预热        : {stages.get('warmup', 0):.2f} s",
        f"  OCR 识别    : {stages.get('ocr', 0):.2f} s",
        f"  去重合并    : {stages.get('merge', 0):.2f} s",
        f"  总耗时      : {stages.get('total', 0):.2f} s",
        "",
        "统计",
        f"  解码帧数    : {int(counters.get('frames_scanned', 0))}",
        f"  静态跳过    : {int(counters.get('static_skipped', 0))}",
        f"  OCR 候选    : {int(counters.get('ocr_candidates', 0))}",
        f"  空白跳过    : {int(counters.get('blank_skipped', 0))}",
        f"  缓存命中    : {int(counters.get('cache_hits', 0))}",
        f"  OCR 失败    : {int(counters.get('ocr_failures', 0))}",
        f"  平均单帧 OCR: {(avg * 1000):.0f} ms" if avg else "  平均单帧 OCR: 无",
        "",
        "估算对比（内部基准，仅供参考）",
        f"  朴素实现估算: {human_seconds(report.get('naive_estimate_seconds'))}",
        f"  本次实际    : {human_seconds(report.get('actual_seconds'))}",
        f"  预计节省    : {human_seconds(report.get('estimated_saved_seconds'))}"
        f"（{report.get('estimated_saved_percent')}%）",
        "",
        "设置",
        f"  抽帧间隔    : {report.get('settings', {}).get('frame_interval')} s",
        f"  扫描帧率    : {report.get('settings', {}).get('scan_fps')} fps",
        f"  差异阈值    : {report.get('settings', {}).get('diff_threshold')}",
        f"  检测边长    : {report.get('settings', {}).get('det_limit_side_len')}",
        f"  识别批大小  : {report.get('settings', {}).get('rec_batch_num')}",
        f"  OCR 线程    : {report.get('settings', {}).get('cpu_threads')}",
    ]
    return "\n".join(lines)

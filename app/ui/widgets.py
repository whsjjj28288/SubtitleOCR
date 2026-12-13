"""通用 UI 组件：卡片、按钮、分段控件、时间轴进度、Toast、框选遮罩、视频面板、字幕表格。"""
from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..progress_utils import (
    STAGE_ALIGN,
    STAGE_ASR,
    STAGE_EXPORT,
    STAGE_MERGE,
    STAGE_OCR,
    STAGE_SCAN,
    ProgressState,
    format_clock,
    format_duration_cn,
    format_percent,
    format_video_clock,
)
from . import icons
from .theme import COLORS, RADIUS_CARD, add_shadow, blend, fade_in, qcolor

# ---------------------------------------------------------------------------
# 基础卡片
# ---------------------------------------------------------------------------


class Card(QFrame):
    def __init__(self, parent: QWidget | None = None, padding: int = 16, spacing: int = 12,
                 shadow: bool = True, object_name: str = "Card") -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(padding, padding, padding, padding)
        self._layout.setSpacing(spacing)
        if shadow:
            add_shadow(self, blur=38, y_offset=12, alpha=70)

    def body(self) -> QVBoxLayout:
        return self._layout

    def add(self, widget: QWidget, stretch: int = 0) -> QWidget:
        self._layout.addWidget(widget, stretch)
        return widget


class Chip(QLabel):
    def __init__(self, text: str = "", kind: str = "neutral", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.set_kind(kind)
        self.setAlignment(Qt.AlignCenter)
        self.setFixedHeight(22)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def set_kind(self, kind: str) -> None:
        palette = {
            "neutral": (COLORS["card_alt"], COLORS["text_muted"], COLORS["border"]),
            "primary": (COLORS["accent_soft"], COLORS["accent"], "rgba(34,211,238,0.35)"),
            "success": (COLORS["success_soft"], COLORS["success"], "rgba(52,211,153,0.35)"),
            "warning": (COLORS["warning_soft"], COLORS["warning"], "rgba(251,191,36,0.35)"),
            "danger": (COLORS["danger_soft"], COLORS["danger"], "rgba(248,113,113,0.35)"),
        }.get(kind, (COLORS["card_alt"], COLORS["text_muted"], COLORS["border"]))
        bg, fg, border = palette
        self.setStyleSheet(
            f"background: {bg}; color: {fg}; border: 1px solid {border};"
            "border-radius: 9px; padding: 2px 9px; font-size: 11px;"
        )


# ---------------------------------------------------------------------------
# 按钮
# ---------------------------------------------------------------------------
_ROLE_COLORS = {
    "primary": (COLORS["primary"], COLORS["primary_hover"], COLORS["primary_pressed"], "#FFFFFF", "transparent"),
    "accent": (COLORS["accent"], "#4EE3F8", "#12B8CF", "#04121A", "transparent"),
    "secondary": (COLORS["card_alt"], "#1E3150", "#0F1A2E", COLORS["text"], COLORS["border"]),
    "ghost": ("transparent", "rgba(255,255,255,0.07)", "rgba(255,255,255,0.12)", COLORS["text_muted"], "transparent"),
    "danger": (COLORS["danger_soft"], "rgba(248,113,113,0.24)", "rgba(248,113,113,0.34)", COLORS["danger"], "rgba(248,113,113,0.3)"),
    "success": (COLORS["success"], "#4FE3AC", "#22B584", "#04241A", "transparent"),
}


class AnimatedButton(QPushButton):
    """自绘按钮：hover/pressed 颜色平滑过渡，支持图标与不同视觉角色。"""

    def __init__(
        self,
        text: str = "",
        icon_name: str | None = None,
        role: str = "secondary",
        parent: QWidget | None = None,
        height: int = 36,
        icon_size: int = 17,
        min_width: int = 0,
    ) -> None:
        super().__init__(text, parent)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._role = role if role in _ROLE_COLORS else "secondary"
        self._hover = 0.0
        self._press = 0.0
        self._anim: QVariantAnimation | None = None
        self._hover_target = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(height)
        self.setMaximumHeight(height)
        self.setMinimumWidth(min_width)
        self._font = QFont(self.font())
        self._font.setPointSize(10)
        self._font.setWeight(QFont.DemiBold)
        self.setFont(self._font)

    # -- 状态动画 -----------------------------------------------------------
    def _animate(self, attr: str, target: float) -> None:
        start = getattr(self, attr)
        anim = QVariantAnimation(self)
        anim.setDuration(120 if target > start else 160)
        anim.setStartValue(start)
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.OutCubic)

        def on_value(value):
            setattr(self, attr, float(value))
            self.update()

        anim.valueChanged.connect(on_value)
        anim.start(QVariantAnimation.DeleteWhenStopped)
        setattr(self, "_anim", anim)

    def enterEvent(self, event) -> None:  # noqa: N802
        if self.isEnabled():
            self._animate("_hover", 1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._animate("_hover", 0.0)
        self._animate("_press", 0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._animate("_press", 1.0)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._animate("_press", 0.0)
        super().mouseReleaseEvent(event)

    # -- 尺寸 ---------------------------------------------------------------
    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(self._font)
        text_w = metrics.horizontalAdvance(self.text())
        icon_w = (self._icon_size + 7) if self._icon_name else 0
        width = text_w + icon_w + 34
        return QSize(max(width, self.minimumWidth()), self.maximumHeight())

    # -- 绘制 ---------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        base, hover, pressed, fg, border = _ROLE_COLORS[self._role]
        color = qcolor(base)
        if self._hover > 0.001:
            color = blend(color, qcolor(hover), self._hover)
        if self._press > 0.001:
            color = blend(color, qcolor(pressed), self._press)

        rect = QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        radius = 10.0
        if not self.isEnabled():
            painter.setOpacity(0.45)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(rect, radius, radius)
        if border and border != "transparent":
            pen = QPen(qcolor(border), 1.0)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, radius, radius)

        fg_color = qcolor(fg)
        if self.hasFocus():
            pen = QPen(qcolor("primary"), 1.2)
            pen.setStyle(Qt.DotLine)
            painter.setPen(pen)
            painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), radius - 2, radius - 2)

        metrics = QFontMetrics(self._font)
        text = self.text()
        text_w = metrics.horizontalAdvance(text)
        icon_w = (self._icon_size + 7) if self._icon_name else 0
        total = text_w + icon_w
        x = rect.center().x() - total / 2.0
        if self._icon_name:
            pixmap = icons.render_pixmap(self._icon_name, self._icon_size, fg_color.name())
            painter.drawPixmap(
                int(x), int(rect.center().y() - self._icon_size / 2.0), pixmap
            )
            x += icon_w
        painter.setFont(self._font)
        painter.setPen(fg_color)
        painter.drawText(
            QRectF(x, rect.top(), text_w + 2, rect.height()),
            Qt.AlignLeft | Qt.AlignVCenter,
            text,
        )
        painter.end()


class IconButton(AnimatedButton):
    def __init__(self, icon_name: str, role: str = "ghost", size: int = 36,
                 tooltip: str = "", parent: QWidget | None = None) -> None:
        super().__init__("", icon_name, role, parent, height=size, icon_size=18)
        self.setFixedWidth(size)
        self.setMinimumWidth(size)
        if tooltip:
            self.setToolTip(tooltip)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.maximumWidth(), self.maximumHeight())

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        base, hover, pressed, fg, border = _ROLE_COLORS[self._role]
        color = qcolor(base)
        if self._hover > 0.001:
            color = blend(color, qcolor(hover), self._hover)
        if self._press > 0.001:
            color = blend(color, qcolor(pressed), self._press)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(rect, 10, 10)
        if border and border != "transparent":
            painter.setPen(QPen(qcolor(border), 1.0))
            painter.drawRoundedRect(rect, 10, 10)
        pixmap = icons.render_pixmap(self._icon_name, 18, qcolor(fg).name())
        painter.drawPixmap(
            int(rect.center().x() - 9), int(rect.center().y() - 9), pixmap
        )
        painter.end()


class ToggleSwitch(QWidget):
    """主题化开关：滑块位置与颜色平滑过渡。"""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._pos = 1.0 if checked else 0.0
        self._hover = 0.0
        self._anim: QVariantAnimation | None = None
        self.setFixedSize(48, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def isChecked(self) -> bool:  # noqa: N802
        return self._checked

    def set_checked(self, checked: bool, emit: bool = False) -> None:
        checked = bool(checked)
        if checked == self._checked:
            return
        self._checked = checked
        anim = QVariantAnimation(self)
        anim.setDuration(180)
        anim.setStartValue(self._pos)
        anim.setEndValue(1.0 if checked else 0.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.valueChanged.connect(self._on_move)
        anim.start(QVariantAnimation.DeleteWhenStopped)
        self._anim = anim
        if emit:
            self.toggled.emit(checked)

    def _on_move(self, value) -> None:
        self._pos = float(value)
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.set_checked(not self._checked, emit=True)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Space, Qt.Key_Return):
            self.set_checked(not self._checked, emit=True)
        else:
            super().keyPressEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = 1.0
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = 0.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 2, -1, -2)
        off = qcolor("track")
        on = qcolor("primary")
        color = blend(off, on, self._pos)
        if self._hover:
            color = blend(color, qcolor("primary_hover"), 0.18 * self._hover)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        knob = 20.0
        x = rect.left() + 3 + (rect.width() - knob - 6) * self._pos
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(QRectF(x, rect.top() + (rect.height() - knob) / 2, knob, knob))
        painter.end()


class SegmentedControl(QWidget):
    """档位切换：带滑动指示块的分段控件。"""

    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str, str]], current: str = "",
                 parent: QWidget | None = None, width: int = 236, height: int = 36) -> None:
        super().__init__(parent)
        self._options = options
        self._keys = [o[0] for o in options]
        self._current = current if current in self._keys else self._keys[0]
        self._hover_index = -1
        self._pos = float(max(0, self._keys.index(self._current)))
        self._anim: QVariantAnimation | None = None
        self.setFixedSize(width, height)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        for key, label, tip in options:
            if tip:
                self.setToolTip(tip)

    @property
    def current(self) -> str:
        return self._current

    def set_current(self, key: str, emit: bool = False) -> None:
        if key not in self._keys or key == self._current:
            return
        self._current = key
        target = float(self._keys.index(key))
        anim = QVariantAnimation(self)
        anim.setDuration(220)
        anim.setStartValue(self._pos)
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.valueChanged.connect(self._on_move)
        anim.start(QVariantAnimation.DeleteWhenStopped)
        self._anim = anim
        if emit:
            self.changed.emit(key)

    def _on_move(self, value) -> None:
        self._pos = float(value)
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            return
        index = self._index_at(event.position().x())
        if index is not None:
            self.set_current(self._keys[index], emit=True)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        index = self._index_at(event.position().x())
        if index != self._hover_index:
            self._hover_index = index
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_index = -1
        self.update()

    def _index_at(self, x: float) -> int | None:
        if x < 0 or x > self.width():
            return None
        seg = self.width() / max(1, len(self._keys))
        index = int(x // seg)
        return max(0, min(len(self._keys) - 1, index))

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(qcolor("border"), 1))
        painter.setBrush(qcolor("bg_soft"))
        painter.drawRoundedRect(rect, 10, 10)
        seg = rect.width() / max(1, len(self._keys))
        indicator = QRectF(rect.left() + seg * self._pos + 3, rect.top() + 3, seg - 6, rect.height() - 6)
        gradient = QLinearGradient(indicator.topLeft(), indicator.topRight())
        gradient.setColorAt(0, qcolor("primary"))
        gradient.setColorAt(1, qcolor("#3E79E8"))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(indicator, 8, 8)

        font = QFont(self.font())
        font.setPointSize(10)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        for i, (key, label, _tip) in enumerate(self._options):
            cell = QRectF(rect.left() + seg * i, rect.top(), seg, rect.height())
            if key == self._current:
                painter.setPen(QColor("#FFFFFF"))
            elif i == self._hover_index:
                painter.setPen(qcolor("text"))
            else:
                painter.setPen(qcolor("text_muted"))
            painter.drawText(cell, Qt.AlignCenter, label)
        painter.end()


# ---------------------------------------------------------------------------
# 阶段胶囊 / 时间轴进度条
# ---------------------------------------------------------------------------
class StageChip(QWidget):
    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._label = label
        self._state = "pending"
        self._pulse = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)
        self.setFixedHeight(28)
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        font = QFont(self.font())
        font.setPointSize(9)
        self._font = font

    def set_state(self, state: str) -> None:
        if state == self._state:
            return
        self._state = state
        if state == "active":
            self._timer.start()
        else:
            self._timer.stop()
            self._pulse = 0.0
        self.updateGeometry()
        self.update()

    def _tick(self) -> None:
        self._pulse = (self._pulse + 0.06) % 1.0
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(self._font)
        return QSize(metrics.horizontalAdvance(self._label) + 34, 28)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 1, -0.5, -1)
        if self._state == "done":
            bg, fg, border = qcolor("success_soft"), qcolor("success"), qcolor("success", 0.35)
        elif self._state == "active":
            bg, fg, border = qcolor("accent_soft"), qcolor("accent"), qcolor("accent", 0.45)
        elif self._state == "error":
            bg, fg, border = qcolor("danger_soft"), qcolor("danger"), qcolor("danger", 0.35)
        else:
            bg, fg, border = qcolor("card_alt"), qcolor("text_dim"), qcolor("border_soft")
        painter.setPen(QPen(border, 1))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 9, 9)

        dot = QPointF(rect.left() + 13, rect.center().y())
        if self._state == "active":
            glow = 0.35 + 0.35 * math.sin(self._pulse * math.pi * 2)
            painter.setPen(Qt.NoPen)
            painter.setBrush(qcolor("accent", glow * 0.5))
            painter.drawEllipse(dot, 7, 7)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fg)
        painter.drawEllipse(dot, 3.2, 3.2)

        painter.setFont(self._font)
        painter.setPen(fg)
        painter.drawText(
            QRectF(rect.left() + 21, rect.top(), rect.width() - 26, rect.height()),
            Qt.AlignLeft | Qt.AlignVCenter,
            self._label,
        )
        painter.end()


class TimelineProgressBar(QWidget):
    """时间轴式进度条：已处理 / 当前位置 / 剩余 三段式 + 平滑动画。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._value = 0.0
        self._display = 0.0
        self._state = "idle"
        self._anim: QVariantAnimation | None = None
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(33)
        self._pulse_timer.timeout.connect(self._pulse_tick)
        self._pulse = 0.0
        self.setMinimumHeight(30)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_state(self, state: str) -> None:
        self._state = state
        if state in ("running", "paused"):
            self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
        self.update()

    def _pulse_tick(self) -> None:
        self._pulse = (self._pulse + 0.04) % 1.0
        if 0.0 < self._display < 1.0:
            self.update()

    def set_value(self, value: float, animate: bool = True) -> None:
        value = max(0.0, min(1.0, float(value)))
        self._value = value
        if not animate or abs(value - self._display) < 0.0005:
            self._display = value
            self.update()
            return
        anim = QVariantAnimation(self)
        anim.setDuration(260)
        anim.setStartValue(self._display)
        anim.setEndValue(value)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.valueChanged.connect(self._on_anim)
        anim.start(QVariantAnimation.DeleteWhenStopped)
        self._anim = anim

    def _on_anim(self, value) -> None:
        self._display = float(value)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        track = QRectF(2, self.height() / 2.0 - 5, self.width() - 4, 10)
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor("track"))
        painter.drawRoundedRect(track, 5, 5)

        # 刻度
        painter.setPen(QPen(qcolor("border", 0.85), 1))
        for i in range(1, 10):
            x = track.left() + track.width() * i / 10.0
            painter.drawLine(QPointF(x, track.top() + 2), QPointF(x, track.bottom() - 2))

        if self._display > 0:
            done = QRectF(track.left(), track.top(), max(10.0, track.width() * self._display), track.height())
            gradient = QLinearGradient(done.topLeft(), done.topRight())
            if self._state in ("done",):
                gradient.setColorAt(0, qcolor("success"))
                gradient.setColorAt(1, qcolor("accent"))
            elif self._state in ("cancelled", "error"):
                gradient.setColorAt(0, qcolor("warning"))
                gradient.setColorAt(1, qcolor("danger"))
            else:
                gradient.setColorAt(0, qcolor("primary"))
                gradient.setColorAt(1, qcolor("accent"))
            painter.setBrush(gradient)
            painter.drawRoundedRect(done, 5, 5)

        # 当前位置标记
        if 0.0 < self._display < 0.999 and self._state in ("running", "paused"):
            x = track.left() + track.width() * self._display
            glow = 0.18 + 0.18 * math.sin(self._pulse * math.pi * 2)
            painter.setPen(Qt.NoPen)
            painter.setBrush(qcolor("accent", glow))
            painter.drawEllipse(QPointF(x, track.center().y()), 11, 11)
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawEllipse(QPointF(x, track.center().y()), 4.2, 4.2)
        painter.end()


# ---------------------------------------------------------------------------
# 进度卡片
# ---------------------------------------------------------------------------
class ProgressCard(QFrame):
    cancel_requested = Signal()

    STAGE_CHIPS = [
        (STAGE_SCAN, "扫描抽帧"),
        (STAGE_OCR, "OCR 识别"),
        (STAGE_ASR, "语音识别"),
        (STAGE_MERGE, "去重合并"),
        (STAGE_ALIGN, "语音对齐"),
        (STAGE_EXPORT, "导出"),
    ]

    STAGE_ORDER = [STAGE_SCAN, STAGE_OCR, STAGE_ASR, STAGE_MERGE, STAGE_ALIGN, STAGE_EXPORT]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ProgressCard")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._state = "idle"
        self._asr_enabled = False
        self._expanded = False
        self._detail = "打开视频并框选字幕区域后开始识别"

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 16, 22, 18)
        root.setSpacing(10)

        # 第一行：标题 + 阶段胶囊 + 取消
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = QLabel("就绪")
        self.title.setObjectName("SectionTitle")
        top.addWidget(self.title)
        top.addSpacing(6)
        self.chips: dict[str, StageChip] = {}
        for key, label in self.STAGE_CHIPS:
            chip = StageChip(label)
            chip.hide()
            self.chips[key] = chip
            top.addWidget(chip)
        top.addStretch(1)
        self.cache_chip = Chip("缓存就绪", "neutral")
        self.cache_chip.hide()
        top.addWidget(self.cache_chip)
        self.cancel_btn = AnimatedButton("取消", "close", "danger", height=32, icon_size=14)
        self.cancel_btn.setMinimumWidth(92)
        self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        top.addWidget(self.cancel_btn)
        root.addLayout(top)

        # 第二行：大百分比 + ETA
        middle = QHBoxLayout()
        middle.setSpacing(14)
        self.percent = QLabel("0.0%")
        self.percent.setObjectName("BigPercent")
        self.percent.setMinimumWidth(132)
        middle.addWidget(self.percent)

        text_col = QVBoxLayout()
        text_col.setSpacing(4)
        self.percent_detail = QLabel("尚未开始")
        self.percent_detail.setObjectName("Subtitle")
        self.stage_detail = QLabel(self._detail)
        self.stage_detail.setObjectName("Dim")
        text_col.addWidget(self.percent_detail)
        text_col.addWidget(self.stage_detail)
        middle.addLayout(text_col)
        middle.addStretch(1)

        eta_col = QVBoxLayout()
        eta_col.setSpacing(4)
        self.eta = QLabel("预计剩余 估算中…")
        self.eta.setObjectName("BigEta")
        self.eta.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.time_detail = QLabel("已用时间 00:00 · 预计总耗时 估算中…")
        self.time_detail.setObjectName("Dim")
        self.time_detail.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        eta_col.addWidget(self.eta)
        eta_col.addWidget(self.time_detail)
        middle.addLayout(eta_col)
        root.addLayout(middle)

        # 语音专用进度行（仅语音/对齐阶段显示）
        self.asr_line = QLabel("")
        self.asr_line.setObjectName("Mono")
        self.asr_line.setStyleSheet(
            f"color: {COLORS['accent']}; font-size: 12px; padding: 2px 2px 0 2px;"
        )
        self.asr_line.hide()
        root.addWidget(self.asr_line)

        # 第三行：时间轴进度
        self.timeline = TimelineProgressBar()
        root.addWidget(self.timeline)

        # 第四行：视频位置 / 帧号
        bottom = QHBoxLayout()
        bottom.setSpacing(16)
        self.video_pos = QLabel("已处理到 --:--:-- / 总时长 --:--:--")
        self.video_pos.setObjectName("Mono")
        self.frame_pos = QLabel("准备中…")
        self.frame_pos.setObjectName("Mono")
        self.video_remain = QLabel("剩余视频 --:--:--")
        self.video_remain.setObjectName("Mono")
        bottom.addWidget(self.video_pos)
        bottom.addWidget(self.video_remain)
        bottom.addStretch(1)
        bottom.addWidget(self.frame_pos)
        root.addLayout(bottom)

        self._set_chips_visible(False)
        self.set_state("idle")

    # -- 状态 ---------------------------------------------------------------
    def set_state(self, state: str) -> None:
        self._state = state
        self.timeline.set_state(state)
        if state == "idle":
            self.eta.setStyleSheet(f"color: {COLORS['text_dim']}; font-size: 20px; font-weight: 600;")
            self.percent.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 40px; font-weight: 700;")
        elif state == "done":
            self.eta.setStyleSheet(f"color: {COLORS['success']}; font-size: 20px; font-weight: 600;")
            self.percent.setStyleSheet(f"color: {COLORS['text']}; font-size: 40px; font-weight: 700;")
        elif state == "error":
            self.eta.setStyleSheet(f"color: {COLORS['danger']}; font-size: 20px; font-weight: 600;")
            self.percent.setStyleSheet(f"color: {COLORS['danger']}; font-size: 40px; font-weight: 700;")
        elif state == "cancelled":
            self.eta.setStyleSheet(f"color: {COLORS['warning']}; font-size: 20px; font-weight: 600;")
            self.percent.setStyleSheet(f"color: {COLORS['text']}; font-size: 40px; font-weight: 700;")
        else:
            self.eta.setStyleSheet(f"color: {COLORS['accent']}; font-size: 20px; font-weight: 600;")
            self.percent.setStyleSheet(f"color: {COLORS['text']}; font-size: 40px; font-weight: 700;")
        self.update()

    def _set_chips_visible(self, visible: bool) -> None:
        for key, chip in self.chips.items():
            if key in (STAGE_ASR, STAGE_ALIGN):
                chip.setVisible(visible and self._asr_enabled)
            else:
                chip.setVisible(visible)

    def set_idle(self, detail: str = "打开视频并框选字幕区域后开始识别") -> None:
        self._detail = detail
        self.title.setText("就绪")
        self.percent.setText("0.0%")
        self.percent_detail.setText("尚未开始")
        self.stage_detail.setText(detail)
        self.eta.setText("预计剩余 估算中…")
        self.time_detail.setText("已用时间 00:00 · 预计总耗时 估算中…")
        self.video_pos.setText("已处理到 --:--:-- / 总时长 --:--:--")
        self.video_remain.setText("剩余视频 --:--:--")
        self.frame_pos.setText("准备中…")
        self.timeline.set_value(0.0, animate=False)
        self.asr_line.hide()
        self.cancel_btn.hide()
        self._set_chips_visible(False)
        self.cache_chip.hide()
        self.set_state("idle")

    def begin_processing(self, cache_hint: str = "", asr_enabled: bool = False) -> None:
        self._asr_enabled = bool(asr_enabled)
        self.asr_line.hide()
        self.title.setText("正在处理")
        self.stage_detail.setText("准备中…")
        self.percent_detail.setText("已完成 0.0% · 剩余 100.0%")
        self.eta.setText("预计剩余 估算中…")
        self.time_detail.setText("已用时间 00:00 · 预计总耗时 估算中…")
        self.timeline.set_value(0.0, animate=False)
        self._set_chips_visible(True)
        for key, chip in self.chips.items():
            chip.set_state("pending")
        self.cancel_btn.show()
        self.cancel_btn.setEnabled(True)
        if cache_hint:
            self.cache_chip.setText(cache_hint)
            self.cache_chip.show()
        else:
            self.cache_chip.hide()
        self.set_state("running")

    def update_progress(self, state: ProgressState) -> None:
        self.percent.setText(format_percent(state.percent_done))
        self.percent_detail.setText(
            f"已完成 {format_percent(state.percent_done)} · 剩余 {format_percent(state.percent_left)}"
        )
        if state.finished:
            for key, chip in self.chips.items():
                if key in (STAGE_ASR, STAGE_ALIGN) and not self._asr_enabled:
                    continue
                chip.set_state("done")
        elif state.stage in self.STAGE_ORDER:
            index = self.STAGE_ORDER.index(state.stage)
            for key, chip in self.chips.items():
                if key in (STAGE_ASR, STAGE_ALIGN) and not self._asr_enabled:
                    continue
                chip_index = self.STAGE_ORDER.index(key)
                if chip_index < index:
                    chip.set_state("done")
                elif chip_index == index:
                    chip.set_state("active")
                    chip.show()
                else:
                    chip.set_state("pending")

        # 语音阶段单独一行进度（音频时间 / 已识别段数 / 剩余时间）
        if state.stage in (STAGE_ASR, STAGE_ALIGN):
            if state.stage == STAGE_ASR:
                self.asr_line.setText(
                    "语音识别：已处理 "
                    f"{format_video_clock(state.video_time)} / {format_video_clock(state.video_total)}"
                    f" · {state.frame_text} · 预计剩余 {state.eta_text}"
                )
            else:
                self.asr_line.setText(f"语音对齐：{state.detail or '正在对齐'}")
            self.asr_line.show()
        else:
            self.asr_line.hide()

        self.stage_detail.setText(state.detail or "处理中…")
        self.eta.setText(f"预计剩余 {state.eta_text}" if state.eta is not None or state.finished else "预计剩余 估算中…")
        self.time_detail.setText(
            f"已用时间 {format_clock(state.elapsed)} · 预计总耗时 "
            + (format_clock(state.total_estimate) if state.total_estimate else "估算中…")
        )
        self.video_pos.setText(state.video_text)
        self.video_remain.setText(state.remaining_video_text)
        self.frame_pos.setText(state.frame_text)
        self.timeline.set_value(state.percent_done)
        self.cancel_btn.setEnabled(not state.finished)
        if state.cancelled:
            self.set_state("cancelled")
        elif state.finished:
            self.set_state("done")
        else:
            self.set_state("running")

    def set_completed(self, state: ProgressState, summary: str) -> None:
        self.title.setText("处理完成")
        self.percent.setText("100.0%")
        self.percent_detail.setText("已完成 100.0% · 剩余 0.0%")
        self.stage_detail.setText(summary)
        self.eta.setText(f"总耗时 {format_duration_cn(state.elapsed)}")
        self.time_detail.setText(
            f"已用时间 {format_clock(state.elapsed)} · 预计总耗时 {format_clock(state.elapsed)}"
        )
        self.video_pos.setText(state.video_text)
        self.video_remain.setText("剩余视频 00:00:00")
        self.frame_pos.setText(state.frame_text if state.frame_total else "已完成")
        self.timeline.set_value(1.0)
        for key, chip in self.chips.items():
            if key in (STAGE_ASR, STAGE_ALIGN) and not self._asr_enabled:
                continue
            chip.set_state("done")
        self.asr_line.hide()
        self.cancel_btn.hide()
        self.set_state("done")

    def set_cancelled(self, state: ProgressState, summary: str) -> None:
        self.title.setText("已取消")
        self.percent.setText(format_percent(state.percent_done))
        self.percent_detail.setText(summary)
        self.eta.setText("已取消")
        self.asr_line.hide()
        self.cancel_btn.hide()
        self.timeline.set_value(state.percent_done)
        self.set_state("cancelled")

    def set_error(self, message: str) -> None:
        self.title.setText("处理失败")
        self.percent.setText("--")
        self.percent_detail.setText("请查看提示信息后重试")
        self.stage_detail.setText(message)
        self.eta.setText("已中断")
        self.cancel_btn.hide()
        self.timeline.set_state("error")
        self.set_state("error")

    # -- 绘制 ---------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor("card"))
        painter.drawRoundedRect(rect, RADIUS_CARD, RADIUS_CARD)

        border = {
            "running": qcolor("primary", 0.55),
            "done": qcolor("success", 0.45),
            "cancelled": qcolor("warning", 0.45),
            "error": qcolor("danger", 0.55),
        }.get(self._state, qcolor("border"))
        painter.setPen(QPen(border, 1.2))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, RADIUS_CARD, RADIUS_CARD)

        if self._state in ("running", "done", "cancelled", "error"):
            accent = {
                "running": qcolor("primary"),
                "done": qcolor("success"),
                "cancelled": qcolor("warning"),
                "error": qcolor("danger"),
            }[self._state]
            gradient = QLinearGradient(rect.topLeft(), rect.topRight())
            gradient.setColorAt(0, accent)
            gradient.setColorAt(1, QColor(accent.red(), accent.green(), accent.blue(), 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(gradient)
            painter.drawRoundedRect(QRectF(rect.left() + 18, rect.top(), 150, 3), 1.5, 1.5)
        painter.end()


# ---------------------------------------------------------------------------
# Toast
# ---------------------------------------------------------------------------
class Toast(QWidget):
    closed = Signal(object)

    ICONS = {"success": "check", "info": "info", "warning": "warning", "error": "error"}

    def __init__(self, title: str, message: str = "", kind: str = "info", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.kind = kind if kind in self.ICONS else "info"
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._opacity = QGraphicsOpacityEffect(self)
        self._opacity.setOpacity(0.0)
        self.setGraphicsEffect(self._opacity)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 18, 12)
        layout.setSpacing(11)

        self._icon_label = QLabel()
        self._icon_label.setFixedSize(24, 24)
        self._icon_label.setPixmap(icons.render_pixmap(self.ICONS[self.kind], 22, self._accent_color()))
        layout.addWidget(self._icon_label, 0, Qt.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._title = QLabel(title)
        self._title.setStyleSheet("font-size: 13px; font-weight: 600; color: #EAF1FF;")
        text_col.addWidget(self._title)
        if message:
            self._msg = QLabel(message)
            self._msg.setWordWrap(True)
            self._msg.setStyleSheet("font-size: 12px; color: #93A4C2;")
            self._msg.setMaximumWidth(330)
            text_col.addWidget(self._msg)
        else:
            self._msg = None
        layout.addLayout(text_col, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide_animated)

        self.setMinimumWidth(260)
        self.setMaximumWidth(390)
        self.adjustSize()

    def _accent_color(self) -> str:
        return {
            "success": COLORS["success"],
            "info": COLORS["primary"],
            "warning": COLORS["warning"],
            "error": COLORS["danger"],
        }[self.kind]

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor("card_alt"))
        painter.drawRoundedRect(rect, 13, 13)
        painter.setPen(QPen(qcolor("border"), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, 13, 13)
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor(self._accent_color()))
        painter.drawRoundedRect(QRectF(rect.left(), rect.top() + 12, 3, rect.height() - 24), 1.5, 1.5)
        painter.end()

    def show_animated(self, duration: int = 3600) -> None:
        self.show()
        self.raise_()
        effect = self.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(effect)
        anim = QVariantAnimation(self)
        anim.setDuration(240)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.valueChanged.connect(lambda v: effect.setOpacity(float(v)))
        anim.start(QVariantAnimation.DeleteWhenStopped)
        self._timer.start(duration)

    def hide_animated(self) -> None:
        effect = self.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            self.closed.emit(self)
            self.deleteLater()
            return
        anim = QVariantAnimation(self)
        anim.setDuration(200)
        anim.setStartValue(effect.opacity())
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.InCubic)
        anim.valueChanged.connect(lambda v: effect.setOpacity(float(v)))
        anim.finished.connect(self._finish_close)
        anim.start(QVariantAnimation.DeleteWhenStopped)

    def _finish_close(self) -> None:
        self.closed.emit(self)
        self.hide()
        self.deleteLater()


class ToastManager:
    def __init__(self, parent: QWidget, top_offset: int = 0) -> None:
        self.parent = parent
        self.toasts: list[Toast] = []
        self.top_offset = top_offset

    def show(self, title: str, message: str = "", kind: str = "info", duration: int = 3600) -> Toast:
        toast = Toast(title, message, kind, self.parent)
        toast.closed.connect(self._remove)
        self.toasts.append(toast)
        if len(self.toasts) > 3:
            oldest = self.toasts.pop(0)
            oldest.hide_animated()
        self._layout()
        toast.show_animated(duration)
        return toast

    def _remove(self, toast: Toast) -> None:
        if toast in self.toasts:
            self.toasts.remove(toast)
        self._layout()

    def _layout(self) -> None:
        margin = 20
        y = margin + 6 + self.top_offset
        for toast in reversed(self.toasts):
            toast.adjustSize()
            x = self.parent.width() - toast.width() - margin
            toast.move(x, y)
            toast.raise_()
            y += toast.height() + 10


# ---------------------------------------------------------------------------
# 空状态 / 忙碌指示
# ---------------------------------------------------------------------------
class EmptyState(QWidget):
    def __init__(self, icon_name: str = "film", title: str = "", description: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(8)
        layout.addStretch(1)
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignCenter)
        self.icon_label.setPixmap(icons.render_pixmap(icon_name, 44, COLORS["text_dim"]))
        layout.addWidget(self.icon_label)
        self.title = QLabel(title)
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setStyleSheet("font-size: 14px; font-weight: 600; color: #C7D5EC;")
        layout.addWidget(self.title)
        self.desc = QLabel(description)
        self.desc.setAlignment(Qt.AlignCenter)
        self.desc.setWordWrap(True)
        self.desc.setStyleSheet("font-size: 12px; color: #5E718F;")
        layout.addWidget(self.desc)
        layout.addStretch(1)

    def set_text(self, title: str, description: str = "", icon_name: str | None = None) -> None:
        self.title.setText(title)
        self.desc.setText(description)
        if icon_name:
            self.icon_label.setPixmap(icons.render_pixmap(icon_name, 44, COLORS["text_dim"]))


class Spinner(QWidget):
    def __init__(self, size: int = 22, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._angle = 0
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        self._angle = (self._angle + 6) % 360
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        painter.setPen(QPen(qcolor("border"), 2.6))
        painter.drawEllipse(rect)
        pen = QPen(qcolor("accent"), 2.6)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawArc(rect, int(-self._angle * 16), 100 * 16)
        painter.end()


# ---------------------------------------------------------------------------
# 视频区域 + 框选遮罩
# ---------------------------------------------------------------------------
class VideoSurface(QWidget):
    """自绘视频画面：按比例居中显示，支持圆角与占位图。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image: QImage | None = None
        self._video_size = QSize(0, 0)
        self.setMinimumSize(320, 200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)

    def set_frame(self, image: QImage | None) -> None:
        if image is not None and not image.isNull():
            self._image = image
            if self._video_size.isEmpty():
                self._video_size = image.size()
            self.update()

    def set_video_size(self, width: int, height: int) -> None:
        self._video_size = QSize(max(1, width), max(1, height))
        self.update()

    def clear(self) -> None:
        self._image = None
        self.update()

    def video_rect(self) -> QRect:
        if self._video_size.isEmpty():
            return self.rect().adjusted(0, 0, 0, 0)
        avail = self.rect()
        vw, vh = self._video_size.width(), self._video_size.height()
        scale = min(avail.width() / vw, avail.height() / vh)
        w = int(vw * scale)
        h = int(vh * scale)
        return QRect(avail.left() + (avail.width() - w) // 2, avail.top() + (avail.height() - h) // 2, w, h)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), qcolor("bg_soft"))
        target = self.video_rect()
        if self._image is None or self._image.isNull():
            painter.setPen(QPen(qcolor("border"), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(target).adjusted(1, 1, -1, -1), 12, 12)
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(target), 12, 12)
        painter.setClipPath(path)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawImage(target, self._image)
        painter.end()


class RegionOverlay(QWidget):
    """半透明遮罩 + 可拖拽框选（支持多区域、控制点、尺寸提示）。"""

    regions_changed = Signal(list)
    region_selected = Signal(int)
    hint_changed = Signal(str)

    HANDLE = 9
    MAX_REGIONS = 4

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._regions: list[dict] = []
        self._selected = -1
        self._editable = True
        self._video_rect = QRect()
        self._drag_mode: str | None = None
        self._drag_start = QPointF()
        self._drag_index = -1
        self._original: dict | None = None
        self._hover_handle: str | None = None
        self._show_hint = True

    # -- 外部接口 -----------------------------------------------------------
    def set_video_rect(self, rect: QRect) -> None:
        self._video_rect = rect
        self.update()

    def set_regions(self, regions: list[dict], emit: bool = False) -> None:
        self._regions = [dict(r) for r in regions]
        self._selected = 0 if self._regions else -1
        self.update()
        if emit:
            self.regions_changed.emit(self._regions)

    def regions(self) -> list[dict]:
        return [dict(r) for r in self._regions]

    def set_editable(self, editable: bool) -> None:
        self._editable = editable
        self.setCursor(Qt.CrossCursor if editable else Qt.ArrowCursor)
        self.update()

    def clear(self) -> None:
        self._regions = []
        self._selected = -1
        self.update()
        self.regions_changed.emit([])

    def region_count(self) -> int:
        return len(self._regions)

    # -- 坐标换算 -----------------------------------------------------------
    def _vr(self) -> QRect:
        """始终取父级视频画面的实时显示区域，避免窗口缩放后尺寸滞后。"""
        parent = self.parentWidget()
        if parent is not None and hasattr(parent, "video_rect"):
            try:
                rect = parent.video_rect()
                if rect.width() > 2 and rect.height() > 2:
                    return rect
            except Exception:
                pass
        if not self._video_rect.isEmpty():
            return self._video_rect
        return self.rect()

    def _rect_of(self, region: dict) -> QRectF:
        vr = self._vr()
        return QRectF(
            vr.left() + region["x"] * vr.width(),
            vr.top() + region["y"] * vr.height(),
            max(2.0, region["w"] * vr.width()),
            max(2.0, region["h"] * vr.height()),
        )

    def _to_relative(self, rect: QRectF) -> dict:
        vr = self._vr()
        w = max(1, vr.width())
        h = max(1, vr.height())
        x = (rect.left() - vr.left()) / w
        y = (rect.top() - vr.top()) / h
        rw = rect.width() / w
        rh = rect.height() / h
        x = max(0.0, min(1.0 - 0.01, x))
        y = max(0.0, min(1.0 - 0.01, y))
        rw = max(0.01, min(1.0 - x, rw))
        rh = max(0.01, min(1.0 - y, rh))
        return {"id": 0, "x": x, "y": y, "w": rw, "h": rh}

    def _handle_at(self, pos: QPointF, index: int) -> str | None:
        if index < 0 or index >= len(self._regions):
            return None
        rect = self._rect_of(self._regions[index])
        hs = self.HANDLE
        points = {
            "tl": QPointF(rect.left(), rect.top()),
            "tr": QPointF(rect.right(), rect.top()),
            "bl": QPointF(rect.left(), rect.bottom()),
            "br": QPointF(rect.right(), rect.bottom()),
            "l": QPointF(rect.left(), rect.center().y()),
            "r": QPointF(rect.right(), rect.center().y()),
            "t": QPointF(rect.center().x(), rect.top()),
            "b": QPointF(rect.center().x(), rect.bottom()),
        }
        for name, point in points.items():
            if abs(pos.x() - point.x()) <= hs and abs(pos.y() - point.y()) <= hs:
                return name
        return None

    def _region_at(self, pos: QPointF) -> int:
        for index in range(len(self._regions) - 1, -1, -1):
            if self._rect_of(self._regions[index]).contains(pos):
                return index
        return -1

    # -- 鼠标事件 -----------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self._editable or event.button() != Qt.LeftButton:
            return
        pos = event.position()
        self.setFocus()
        handle = self._handle_at(pos, self._selected)
        if handle:
            self._drag_mode = "resize"
            self._drag_start = pos
            self._drag_index = self._selected
            self._original = dict(self._regions[self._selected])
            return
        index = self._region_at(pos)
        if index >= 0:
            self._selected = index
            self._drag_mode = "move"
            self._drag_start = pos
            self._drag_index = index
            self._original = dict(self._regions[index])
            self.region_selected.emit(index)
            self.update()
            return
        if len(self._regions) >= self.MAX_REGIONS:
            self.hint_changed.emit(f"最多支持 {self.MAX_REGIONS} 个区域")
            return
        self._drag_mode = "create"
        self._drag_start = pos
        self._drag_index = len(self._regions)
        self._regions.append({"id": 0, "x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0})
        self._selected = self._drag_index
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        if not self._drag_mode:
            if not self._editable:
                return
            handle = self._handle_at(pos, self._selected)
            if handle in ("tl", "br"):
                self.setCursor(Qt.SizeFDiagCursor)
            elif handle in ("tr", "bl"):
                self.setCursor(Qt.SizeBDiagCursor)
            elif handle in ("l", "r"):
                self.setCursor(Qt.SizeHorCursor)
            elif handle in ("t", "b"):
                self.setCursor(Qt.SizeVerCursor)
            elif self._region_at(pos) >= 0:
                self.setCursor(Qt.SizeAllCursor)
            elif self._vr().contains(pos.toPoint()):
                self.setCursor(Qt.CrossCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            return
        vr = QRectF(self._vr())
        if self._drag_mode == "create":
            rect = QRectF(self._drag_start, pos).normalized()
            rect = rect.intersected(vr)
            self._regions[self._drag_index] = self._to_relative(rect)
            self._selected = self._drag_index
        elif self._drag_mode == "move" and self._original is not None:
            dx = (pos.x() - self._drag_start.x()) / max(1.0, vr.width())
            dy = (pos.y() - self._drag_start.y()) / max(1.0, vr.height())
            region = dict(self._original)
            region["x"] = max(0.0, min(1.0 - region["w"], self._original["x"] + dx))
            region["y"] = max(0.0, min(1.0 - region["h"], self._original["y"] + dy))
            self._regions[self._drag_index] = region
        elif self._drag_mode == "resize" and self._original is not None:
            handle = self._handle_at(self._drag_start, self._drag_index) or "br"
            rect = self._rect_of(self._original)
            left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
            if "l" in handle:
                left = min(pos.x(), right - 12)
            if "r" in handle:
                right = max(pos.x(), left + 12)
            if "t" in handle:
                top = min(pos.y(), bottom - 12)
            if "b" in handle:
                bottom = max(pos.y(), top + 12)
            new_rect = QRectF(QPointF(left, top), QPointF(right, bottom)).intersected(vr)
            self._regions[self._drag_index] = self._to_relative(new_rect)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_mode == "create":
            region = self._regions[self._drag_index] if self._drag_index < len(self._regions) else None
            if region and (region["w"] * self.width() < 16 or region["h"] * self.height() < 10):
                self._regions.pop(self._drag_index)
                self._selected = len(self._regions) - 1
            else:
                self.hint_changed.emit("已添加字幕区域，可继续框选或开始识别")
        self._drag_mode = None
        self._original = None
        self.regions_changed.emit(self.regions())
        self.update()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape and self._drag_mode:
            self._drag_mode = None
            self._original = None
            self.update()
        elif event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and 0 <= self._selected < len(self._regions):
            self._regions.pop(self._selected)
            self._selected = min(self._selected, len(self._regions) - 1)
            self.regions_changed.emit(self.regions())
            self.update()
        else:
            super().keyPressEvent(event)

    # -- 绘制 ---------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        vr = QRectF(self._vr())
        if vr.isEmpty():
            return

        if self._show_hint and not self._regions:
            overlay = QColor(4, 10, 20, 120)
            painter.setPen(Qt.NoPen)
            painter.setBrush(overlay)
            painter.drawRoundedRect(vr, 12, 12)
            font = QFont(self.font())
            font.setPointSize(11)
            painter.setFont(font)
            painter.setPen(QColor("#C7D5EC"))
            painter.drawText(vr, Qt.AlignCenter, "在画面中拖拽框选字幕区域")
            painter.setPen(QPen(QColor(79, 140, 255, 140), 1.4, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(vr.adjusted(10, 10, -10, -10), 10, 10)
            return

        if not self._regions:
            return

        # 区域外遮罩
        mask = QPainterPath()
        mask.addRoundedRect(vr, 12, 12)
        holes = QPainterPath()
        for region in self._regions:
            holes.addRect(self._rect_of(region))
        mask = mask.subtracted(holes)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(4, 10, 20, 120))
        painter.drawPath(mask)

        for index, region in enumerate(self._regions):
            rect = self._rect_of(region)
            selected = index == self._selected
            fill = QColor(79, 140, 255, 40 if selected else 22)
            painter.setBrush(fill)
            painter.setPen(QPen(QColor(79, 140, 255, 230 if selected else 140), 2 if selected else 1.4))
            painter.drawRect(rect)

            label = f"区域 {index + 1} · {int(round(region['w'] * (vr.width() or 1)))}×" \
                    f"{int(round(region['h'] * (vr.height() or 1)))}"
            font = QFont(self.font())
            font.setPointSize(9)
            painter.setFont(font)
            metrics = QFontMetrics(font)
            text_w = metrics.horizontalAdvance(label)
            label_rect = QRectF(rect.left(), max(vr.top() + 2, rect.top() - 24), text_w + 16, 20)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(10, 18, 32, 220))
            painter.drawRoundedRect(label_rect, 5, 5)
            painter.setPen(QColor("#DCE9FF"))
            painter.drawText(label_rect, Qt.AlignCenter, label)

            if selected:
                painter.setBrush(QColor("#FFFFFF"))
                painter.setPen(QPen(QColor(79, 140, 255), 1.5))
                for point in (
                    QPointF(rect.left(), rect.top()),
                    QPointF(rect.right(), rect.top()),
                    QPointF(rect.left(), rect.bottom()),
                    QPointF(rect.right(), rect.bottom()),
                    QPointF(rect.center().x(), rect.top()),
                    QPointF(rect.center().x(), rect.bottom()),
                    QPointF(rect.left(), rect.center().y()),
                    QPointF(rect.right(), rect.center().y()),
                ):
                    painter.drawRect(QRectF(point.x() - 4, point.y() - 4, 8, 8))

        if self._drag_mode == "create" and self._regions:
            region = self._regions[-1]
            rect = self._rect_of(region)
            text = f"{int(round(region['w'] * vr.width()))} × " \
                   f"{int(round(region['h'] * vr.height()))}"
            font = QFont(self.font())
            font.setPointSize(10)
            painter.setFont(font)
            metrics = QFontMetrics(font)
            w = metrics.horizontalAdvance(text) + 18
            box = QRectF(rect.center().x() - w / 2, min(vr.bottom() - 26, rect.bottom() + 8), w, 22)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(79, 140, 255, 235))
            painter.drawRoundedRect(box, 6, 6)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(box, Qt.AlignCenter, text)
        painter.end()


# ---------------------------------------------------------------------------
# 字幕表格
# ---------------------------------------------------------------------------
class PillDelegate(QFrame):
    """用于置信度/状态列的胶囊绘制（配合 QStyledItemDelegate 使用）。"""


class SubtitleTable(QTableWidget):
    segment_selected = Signal(int)
    segment_edited = Signal(int, str)

    VIEWS = {
        "ocr": {
            "label": "OCR",
            "columns": [("index", "#"), ("start", "开始"), ("end", "结束"),
                        ("text", "字幕文本"), ("conf", "置信度"), ("status", "状态")],
            "widths": [48, 82, 82, "stretch", 84, 116],
        },
        "compare": {
            "label": "对照",
            "columns": [("index", "#"), ("start", "开始"), ("end", "结束"),
                        ("text", "OCR 文本"), ("asr", "语音参考"),
                        ("sim", "相似度"), ("status", "状态")],
            "widths": [44, 70, 70, "stretch", "stretch", 70, 104],
        },
        "asr": {
            "label": "语音",
            "columns": [("index", "#"), ("start", "开始"), ("end", "结束"),
                        ("asr", "语音参考文本"), ("sim", "相似度"), ("status", "状态")],
            "widths": [44, 80, 80, "stretch", 74, 112],
        },
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(0, 0, parent)
        self.verticalHeader().setVisible(False)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.setWordWrap(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalHeader().setDefaultSectionSize(38)

        self._populating = False
        self._segments: list[dict] = []
        self._filter = ""
        self._view = "compare"
        self._keys: list[str] = []
        self.itemChanged.connect(self._on_item_changed)
        self.itemSelectionChanged.connect(self._on_selection)
        self.set_view("compare")

    # -- 视图 ---------------------------------------------------------------
    def view(self) -> str:
        return self._view

    def set_view(self, mode: str, keep_selection: bool = True) -> None:
        mode = mode if mode in self.VIEWS else "compare"
        selected = self.selected_id() if keep_selection else None
        self._view = mode
        spec = self.VIEWS[mode]
        self._populating = True
        self.clear()
        self.setColumnCount(len(spec["columns"]))
        self.setHorizontalHeaderLabels([label for _key, label in spec["columns"]])
        self._keys = [key for key, _label in spec["columns"]]
        header = self.horizontalHeader()
        for col, width in enumerate(spec["widths"]):
            if width == "stretch":
                header.setSectionResizeMode(col, QHeaderView.Stretch)
            else:
                header.setSectionResizeMode(col, QHeaderView.Fixed)
                self.setColumnWidth(col, int(width))
        for col, key in enumerate(self._keys):
            if key in ("conf", "sim"):
                self.setItemDelegateForColumn(col, ConfidenceDelegate(self))
            elif key == "status":
                self.setItemDelegateForColumn(col, StatusDelegate(self))
        self._populating = False
        self._render(selected)

    # -- 数据 ---------------------------------------------------------------
    def set_segments(self, segments: list[dict], flash: bool = False) -> None:
        selected_id = self.selected_id()
        self._segments = list(segments)
        self._render(selected_id)
        if flash and self._segments:
            self._flash_rows(list(range(min(14, len(self._segments)))))

    def _render(self, selected_id: int | None = None) -> None:
        self._populating = True
        self.setRowCount(0)
        self.setRowCount(len(self._segments))
        for row, seg in enumerate(self._segments):
            self._fill_row(row, seg)
        self._populating = False
        self._apply_filter()
        if selected_id:
            self.select_segment(selected_id)
        elif self._segments:
            self.selectRow(0)
            self.segment_selected.emit(int(self._segments[0].get("id", 0)))

    def _cell(self, key: str, seg: dict, row: int) -> tuple[str, int, str]:
        """返回 (文本, 对齐方式, 颜色键)。"""
        low = bool(seg.get("low_confidence"))
        edited = bool(seg.get("edited"))
        asr_text = str(seg.get("asr_text", "") or "").replace("\n", " ").strip()
        if key == "index":
            return str(seg.get("id", row + 1)), Qt.AlignCenter, "text_muted"
        if key == "start":
            return format_clock(float(seg.get("start", 0.0))), Qt.AlignCenter, "text_muted"
        if key == "end":
            return format_clock(float(seg.get("end", 0.0))), Qt.AlignCenter, "text_muted"
        if key == "text":
            return str(seg.get("text", "")), Qt.AlignLeft | Qt.AlignVCenter, "text"
        if key == "asr":
            if not asr_text:
                return "—", Qt.AlignLeft | Qt.AlignVCenter, "text_dim"
            return asr_text, Qt.AlignLeft | Qt.AlignVCenter, ("warning" if low else "accent")
        if key == "sim":
            if not asr_text:
                return "—", Qt.AlignCenter, "text_dim"
            return f"{float(seg.get('asr_similarity', 0.0)):.0%}", Qt.AlignCenter, "text"
        if key == "conf":
            return f"{float(seg.get('confidence', 0.0)):.0%}", Qt.AlignCenter, "text"
        if key == "status":
            if seg.get("asr_adopted"):
                return "采用语音", Qt.AlignCenter, "success"
            if low:
                return "低置信度", Qt.AlignCenter, "warning"
            if edited:
                return "已修改", Qt.AlignCenter, "success"
            if asr_text and not str(seg.get("text", "")).strip():
                return "待补文本", Qt.AlignCenter, "warning"
            return "", Qt.AlignCenter, "text_dim"
        return "", Qt.AlignLeft, "text"

    def _fill_row(self, row: int, seg: dict) -> None:
        low = bool(seg.get("low_confidence"))
        asr_text = str(seg.get("asr_text", "") or "")
        empty_ocr = not str(seg.get("text", "")).strip()
        for col, key in enumerate(self._keys):
            text, align, color_key = self._cell(key, seg, row)
            item = QTableWidgetItem(text)
            item.setData(Qt.UserRole, int(seg.get("id", row + 1)))
            item.setTextAlignment(align)
            if key == "text":
                item.setFlags(item.flags() | Qt.ItemIsEditable)
            else:
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            if key == "asr" and asr_text:
                item.setToolTip(asr_text)
                if low or empty_ocr:
                    item.setToolTip(asr_text + "\n（该行 OCR 置信度较低，可参考语音文本）")
            elif key == "text":
                item.setToolTip(str(seg.get("text", "")))
            item.setForeground(qcolor(color_key))
            if low or (key == "asr" and empty_ocr and asr_text):
                item.setBackground(qcolor("warning_soft"))
            self.setItem(row, col, item)
        self.setRowHeight(row, 38)

    # -- 更新 ---------------------------------------------------------------
    def update_segment_text(self, segment_id: int, text: str, edited: bool = True) -> None:
        for row, seg in enumerate(self._segments):
            if int(seg.get("id", 0)) != segment_id:
                continue
            seg["text"] = text
            seg["edited"] = edited
            self._populating = True
            if "text" in self._keys:
                col = self._keys.index("text")
                item = self.item(row, col)
                if item is not None:
                    item.setText(text.replace("\n", " "))
                    item.setToolTip(text)
            if "status" in self._keys:
                status = self.item(row, self._keys.index("status"))
                if status is not None:
                    status_text, _align, color_key = self._cell("status", seg, row)
                    status.setText(status_text)
                    status.setForeground(qcolor(color_key))
            self._populating = False
            self._flash_rows([row])
            return

    def refresh_segment(self, segment_id: int) -> None:
        for row, seg in enumerate(self._segments):
            if int(seg.get("id", 0)) == segment_id:
                self._populating = True
                self._fill_row(row, seg)
                self._populating = False
                return

    def update_segments(self, segments: list[dict]) -> None:
        self.set_segments(list(segments))

    def segments(self) -> list[dict]:
        return self._segments

    def selected_id(self) -> int | None:
        row = self.currentRow()
        if 0 <= row < len(self._segments):
            return int(self._segments[row].get("id", 0))
        return None

    def selected_segment(self) -> dict | None:
        row = self.currentRow()
        if 0 <= row < len(self._segments):
            return self._segments[row]
        return None

    def select_segment(self, segment_id: int) -> None:
        for row, seg in enumerate(self._segments):
            if int(seg.get("id", 0)) == segment_id and not self.isRowHidden(row):
                self.selectRow(row)
                item = self.item(row, 0)
                if item is not None:
                    self.scrollToItem(item, QAbstractItemView.PositionAtCenter)
                return

    def set_filter(self, text: str) -> None:
        self._filter = (text or "").strip().lower()
        self._apply_filter()

    def _apply_filter(self) -> None:
        for row, seg in enumerate(self._segments):
            if not self._filter:
                self.setRowHidden(row, False)
                continue
            haystack = (
                f"{seg.get('text', '')} {seg.get('asr_text', '')} {seg.get('id', '')} "
                f"{format_clock(float(seg.get('start', 0)))}"
            ).lower()
            self.setRowHidden(row, self._filter not in haystack)

    # -- 交互 ---------------------------------------------------------------
    def _on_selection(self) -> None:
        seg = self.selected_segment()
        if seg:
            self.segment_selected.emit(int(seg.get("id", 0)))

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating or "text" not in self._keys:
            return
        if item.column() != self._keys.index("text"):
            return
        segment_id = item.data(Qt.UserRole)
        if segment_id is None:
            return
        self.segment_edited.emit(int(segment_id), item.text())

    # -- 行高亮动画 ---------------------------------------------------------
    def _flash_rows(self, rows: list[int]) -> None:
        if not rows:
            return
        steps = [(1.0, 0), (0.65, 60), (0.35, 120), (0.15, 180), (0.0, 240)]
        for row in rows[:14]:
            for factor, delay in steps:
                QTimer.singleShot(delay, lambda r=row, f=factor: self._apply_flash(r, f))

    def _apply_flash(self, row: int, factor: float) -> None:
        if row < 0 or row >= self.rowCount():
            return
        base = qcolor("accent_soft")
        color = QColor(base.red(), base.green(), base.blue(), int(60 * factor))
        for col in range(self.columnCount()):
            item = self.item(row, col)
            if item is None:
                continue
            existing = item.background().color()
            merged = QColor(
                int(existing.red() * (1 - factor) + color.red() * factor),
                int(existing.green() * (1 - factor) + color.green() * factor),
                int(existing.blue() * (1 - factor) + color.blue() * factor),
                int(existing.alpha() * (1 - factor) + color.alpha() * factor),
            )
            item.setBackground(merged)


# ---------------------------------------------------------------------------
# 表格委托：置信度 / 状态胶囊
# ---------------------------------------------------------------------------
from PySide6.QtWidgets import QStyle, QStyledItemDelegate  # noqa: E402


class ConfidenceDelegate(QStyledItemDelegate):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, qcolor("table_selected"))
        text = str(index.data(Qt.DisplayRole) or "0%")
        try:
            value = float(text.replace("%", "")) / 100.0
        except Exception:
            value = 0.0
        if value >= 0.85:
            bg, fg = qcolor("success_soft"), qcolor("success")
        elif value >= 0.6:
            bg, fg = qcolor("accent_soft"), qcolor("accent")
        else:
            bg, fg = qcolor("warning_soft"), qcolor("warning")
        rect = QRectF(option.rect).adjusted(8, 8, -8, -8)
        painter.setPen(Qt.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.setPen(fg)
        font = QFont(option.font)
        font.setPointSize(9)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignCenter, text)
        painter.restore()


class StatusDelegate(QStyledItemDelegate):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, qcolor("table_selected"))
        text = str(index.data(Qt.DisplayRole) or "")
        if not text:
            painter.restore()
            return
        if text == "低置信度":
            bg, fg = qcolor("warning_soft"), qcolor("warning")
        else:
            bg, fg = qcolor("success_soft"), qcolor("success")
        font = QFont(option.font)
        font.setPointSize(9)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(text) + 20
        rect = QRectF(option.rect).adjusted(8, 8, -8, -8)
        pill = QRectF(rect.left(), rect.top(), min(width, rect.width()), rect.height())
        painter.setPen(Qt.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)
        painter.setPen(fg)
        painter.drawText(pill, Qt.AlignCenter, text)
        painter.restore()


# ---------------------------------------------------------------------------
# 视频播放面板（自绘画面 + 框选遮罩 + 播放控制）
# ---------------------------------------------------------------------------
class VideoPlayerPanel(QFrame):
    position_changed = Signal(float)
    duration_changed = Signal(float)
    regions_changed = Signal(list)
    play_state_changed = Signal(bool)
    media_error = Signal(str)
    hint_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VideoPanel")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._video_info = None
        self._duration = 0.0
        self._position = 0.0
        self._seeking = False
        self._frame_worker = None
        self._player = None
        self._audio = None
        self._sink = None
        self._multimedia_ok = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        self.container = QWidget(self)
        self.container.setMinimumHeight(260)
        self.container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        self.surface = VideoSurface(self.container)
        container_layout.addWidget(self.surface)
        self.overlay = RegionOverlay(self.surface)
        self.overlay.setGeometry(self.surface.rect())
        self.overlay.set_editable(False)
        self.overlay.regions_changed.connect(self._on_regions_changed)
        self.overlay.hint_changed.connect(self.hint_changed.emit)
        self.surface.installEventFilter(self)
        root.addWidget(self.container, 1)

        self.empty = EmptyState("film", "打开视频开始", "支持 MP4 / MKV / MOV / AVI 等常见格式，全部本地处理", self.container)
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.empty.hide()

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.play_btn = IconButton("play", "secondary", 34, "播放 / 暂停（空格）")
        self.play_btn.clicked.connect(self.toggle_play)
        controls.addWidget(self.play_btn)
        self.time_label = QLabel("00:00")
        self.time_label.setObjectName("Mono")
        self.time_label.setMinimumWidth(52)
        controls.addWidget(self.time_label)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setValue(0)
        self.slider.setCursor(Qt.PointingHandCursor)
        self.slider.sliderPressed.connect(self._on_slider_pressed)
        self.slider.sliderReleased.connect(self._on_slider_released)
        self.slider.valueChanged.connect(self._on_slider_value)
        controls.addWidget(self.slider, 1)
        self.total_label = QLabel("00:00")
        self.total_label.setObjectName("Mono")
        self.total_label.setMinimumWidth(52)
        self.total_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        controls.addWidget(self.total_label)
        root.addLayout(controls)

        hint_row = QHBoxLayout()
        hint_row.setSpacing(8)
        hint_icon = QLabel()
        hint_icon.setPixmap(icons.render_pixmap("crop", 15, COLORS["text_dim"]))
        hint_row.addWidget(hint_icon)
        self.hint = QLabel("在画面上拖拽框选字幕区域（最多 4 个），选中后按 Delete 删除")
        self.hint.setObjectName("Dim")
        hint_row.addWidget(self.hint)
        hint_row.addStretch(1)
        self.region_chip = Chip("未框选", "neutral")
        hint_row.addWidget(self.region_chip)
        root.addLayout(hint_row)

        self._init_multimedia()
        self._update_controls(False)
        self.show_empty("打开视频开始", "支持 MP4 / MKV / MOV / AVI 等常见格式，全部本地处理")

    # -- 多媒体 -------------------------------------------------------------
    def _init_multimedia(self) -> None:
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink

            self._player = QMediaPlayer(self)
            self._audio = QAudioOutput(self)
            self._audio.setVolume(0.55)
            self._player.setAudioOutput(self._audio)
            self._sink = QVideoSink(self)
            self._player.setVideoSink(self._sink)
            self._sink.videoFrameChanged.connect(self._on_frame)
            self._player.positionChanged.connect(self._on_position)
            self._player.durationChanged.connect(self._on_duration)
            self._player.playbackStateChanged.connect(self._on_play_state)
            self._player.errorOccurred.connect(self._on_media_error)
            self._multimedia_ok = True
        except Exception as exc:  # pragma: no cover - 环境降级
            self._multimedia_ok = False
            self._player = None
            self.hint.setText("当前环境不支持视频播放，可拖动进度条逐帧预览并框选字幕区域")
            self.media_error.emit(str(exc))

    def _on_frame(self, frame) -> None:
        try:
            if not frame.isValid():
                return
            image = frame.toImage()
            if image.isNull():
                return
            self.surface.set_frame(image)
        except Exception:
            pass

    def _on_play_state(self, state) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        playing = state == QMediaPlayer.PlayingState
        self.play_btn._icon_name = "pause" if playing else "play"
        self.play_btn.update()
        self.play_state_changed.emit(bool(playing))

    def _on_media_error(self, *args) -> None:
        message = ""
        if self._player is not None:
            message = self._player.errorString() or "视频播放失败"
        self.media_error.emit(message or "视频播放失败")

    # -- 加载 ---------------------------------------------------------------
    def load_video(self, video_info) -> None:
        self._video_info = video_info
        self._duration = float(video_info.duration)
        self._position = 0.0
        self.slider.setValue(0)
        self.time_label.setText("00:00")
        self.total_label.setText(format_clock(self._duration))
        self.surface.set_video_size(video_info.width, video_info.height)
        self.surface.clear()
        self.empty.hide()
        self.overlay.show()
        self.overlay.set_editable(True)
        self.overlay.clear()
        self.overlay.set_video_rect(self.surface.video_rect())
        self.overlay.setGeometry(self.surface.rect())
        self.overlay.raise_()
        if self._player is not None and self._multimedia_ok:
            try:
                from PySide6.QtCore import QUrl

                self._player.setSource(QUrl.fromLocalFile(video_info.path))
                self._player.pause()
            except Exception as exc:
                self.media_error.emit(str(exc))
        self._update_controls(True)
        self.request_frame(0.15)
        self.hint_changed.emit("拖拽框选字幕区域后点击「开始识别」")
        self.duration_changed.emit(self._duration)
        self._update_region_chip()

    def request_frame(self, seconds: float) -> None:
        if not self._video_info:
            return
        from ..worker import FrameWorker

        worker = FrameWorker(self._video_info.path, max(0.0, seconds))
        worker.done.connect(self._on_frame_ready)
        worker.failed.connect(lambda msg: None)
        worker.finished.connect(worker.deleteLater)
        worker.start()
        self._frame_worker = worker

    def _on_frame_ready(self, seconds: float, image) -> None:
        if image is not None:
            self.surface.set_frame(image)

    def _update_controls(self, enabled: bool) -> None:
        self.play_btn.setEnabled(enabled and self._multimedia_ok)
        self.slider.setEnabled(enabled)
        if not self._multimedia_ok:
            self.play_btn.setToolTip("当前环境不支持播放，可拖动进度条预览画面")

    # -- 播放控制 -----------------------------------------------------------
    def toggle_play(self) -> None:
        if self._player is None or not self._multimedia_ok:
            return
        from PySide6.QtMultimedia import QMediaPlayer

        if self._player.playbackState() == QMediaPlayer.PlayingState:
            self._player.pause()
        else:
            if self._player.position() >= self._duration * 1000 - 100:
                self._player.setPosition(0)
            self._player.play()

    def pause(self) -> None:
        if self._player is not None:
            self._player.pause()

    def seek(self, seconds: float) -> None:
        seconds = max(0.0, min(seconds, self._duration if self._duration > 0 else seconds))
        self._position = seconds
        self.slider.blockSignals(True)
        self.slider.setValue(int(seconds / max(0.001, self._duration) * 1000))
        self.slider.blockSignals(False)
        self.time_label.setText(format_clock(seconds))
        if self._player is not None and self._multimedia_ok:
            try:
                self._player.setPosition(int(seconds * 1000))
            except Exception:
                pass
        else:
            self.request_frame(seconds)
        self.position_changed.emit(seconds)

    def _on_slider_pressed(self) -> None:
        self._seeking = True

    def _on_slider_released(self) -> None:
        self._seeking = False
        seconds = self.slider.value() / 1000.0 * max(0.001, self._duration)
        self.seek(seconds)

    def _on_slider_value(self, value: int) -> None:
        if not self._seeking:
            return
        seconds = value / 1000.0 * max(0.001, self._duration)
        self.time_label.setText(format_clock(seconds))

    def _on_position(self, ms: int) -> None:
        seconds = ms / 1000.0
        self._position = seconds
        if not self._seeking:
            self.slider.blockSignals(True)
            self.slider.setValue(int(seconds / max(0.001, self._duration) * 1000))
            self.slider.blockSignals(False)
            self.time_label.setText(format_clock(seconds))
        self.position_changed.emit(seconds)

    def _on_duration(self, ms: int) -> None:
        if ms > 0:
            self._duration = ms / 1000.0
            self.total_label.setText(format_clock(self._duration))
            self.duration_changed.emit(self._duration)

    def _on_media_error(self, *args) -> None:  # noqa: F811
        message = ""
        if self._player is not None:
            try:
                message = self._player.errorString()
            except Exception:
                message = ""
        self.media_error.emit(message or "视频播放失败")

    # -- 框选 ---------------------------------------------------------------
    def _on_regions_changed(self, regions: list) -> None:
        self._update_region_chip()
        self.regions_changed.emit(regions)

    def _update_region_chip(self) -> None:
        count = len(self.overlay.regions())
        if count:
            self.region_chip.setText(f"已框选 {count} 个区域")
            self.region_chip.set_kind("primary")
        else:
            self.region_chip.setText("未框选")
            self.region_chip.set_kind("neutral")

    def set_regions(self, regions: list) -> None:
        self.overlay.set_regions([dict(r) for r in regions])
        self.overlay.set_video_rect(self.surface.video_rect())
        self._update_region_chip()

    def get_regions(self) -> list[dict]:
        return self.overlay.regions()

    def clear_regions(self) -> None:
        self.overlay.clear()

    def set_region_editable(self, editable: bool) -> None:
        self.overlay.set_editable(editable)

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.surface and event.type() == event.Type.Resize:
            self.overlay.setGeometry(self.surface.rect())
            self.overlay.set_video_rect(self.surface.video_rect())
            self.empty.setGeometry(self.container.rect())
            self.empty.raise_()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.overlay.setGeometry(self.surface.rect())
        self.overlay.set_video_rect(self.surface.video_rect())
        self.empty.setGeometry(self.container.rect())

    def show_empty(self, title: str, description: str) -> None:
        self.empty.set_text(title, description)
        self.empty.setGeometry(self.container.rect())
        self.empty.show()
        self.empty.raise_()
        self.overlay.hide()

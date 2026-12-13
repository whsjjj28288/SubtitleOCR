"""视觉主题：配色、字体、圆角、QSS 与动效辅助。

所有颜色/尺寸集中在这里，QSS 通过字符串模板生成，保证打包后样式一致。
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QGraphicsDropShadowEffect, QWidget

# ---------------------------------------------------------------------------
# 调色板（深色科技感）
# ---------------------------------------------------------------------------
COLORS = {
    "bg": "#080D16",
    "bg_soft": "#0B1220",
    "card": "#101A2B",
    "card_alt": "#152136",
    "card_hover": "#182742",
    "border": "#1E2C45",
    "border_soft": "#182338",
    "text": "#EAF1FF",
    "text_muted": "#93A4C2",
    "text_dim": "#5E718F",
    "primary": "#4F8CFF",
    "primary_hover": "#6BA0FF",
    "primary_pressed": "#3D74DE",
    "accent": "#22D3EE",
    "accent_soft": "rgba(34, 211, 238, 0.16)",
    "success": "#34D399",
    "success_soft": "rgba(52, 211, 153, 0.14)",
    "warning": "#FBBF24",
    "warning_soft": "rgba(251, 191, 36, 0.14)",
    "danger": "#F87171",
    "danger_soft": "rgba(248, 113, 113, 0.14)",
    "track": "#1B2740",
    "table_row": "#0F1828",
    "table_row_alt": "#121C2F",
    "table_selected": "#1B2C4A",
}

FONT_FAMILY = '"Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "PingFang SC", sans-serif'
FONT_MONO = '"Cascadia Mono", "Consolas", monospace'

RADIUS_CARD = 16
RADIUS_CTRL = 10


def qcolor(name: str, alpha: float = 1.0) -> QColor:
    value = COLORS.get(name, name)
    if value.startswith("rgba"):
        parts = value[value.index("(") + 1: value.index(")")].split(",")
        r, g, b = (int(float(p)) for p in parts[:3])
        a = float(parts[3]) if len(parts) > 3 else 1.0
        return QColor(r, g, b, int(255 * a * alpha))
    color = QColor(value)
    if alpha < 1.0:
        color.setAlphaF(alpha)
    return color


def blend(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


def apply_palette(app: QApplication) -> None:
    palette = QPalette()
    palette.setColor(QPalette.Window, qcolor("bg"))
    palette.setColor(QPalette.WindowText, qcolor("text"))
    palette.setColor(QPalette.Base, qcolor("card"))
    palette.setColor(QPalette.AlternateBase, qcolor("card_alt"))
    palette.setColor(QPalette.Text, qcolor("text"))
    palette.setColor(QPalette.Button, qcolor("card_alt"))
    palette.setColor(QPalette.ButtonText, qcolor("text"))
    palette.setColor(QPalette.Highlight, qcolor("primary"))
    palette.setColor(QPalette.HighlightedText, qcolor("#FFFFFF"))
    palette.setColor(QPalette.ToolTipBase, qcolor("card_alt"))
    palette.setColor(QPalette.ToolTipText, qcolor("text"))
    palette.setColor(QPalette.PlaceholderText, qcolor("text_dim"))
    palette.setColor(QPalette.Disabled, QPalette.Text, qcolor("text_dim"))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, qcolor("text_dim"))
    app.setPalette(palette)


def base_font(point_size: int = 10) -> QFont:
    font = QFont()
    families = ["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "PingFang SC"]
    available = set(QFontDatabase.families())
    for name in families:
        if name in available:
            font.setFamily(name)
            break
    font.setPointSize(point_size)
    font.setHintingPreference(QFont.PreferFullHinting)
    return font


# ---------------------------------------------------------------------------
# QSS
# ---------------------------------------------------------------------------
def build_qss() -> str:
    c = COLORS
    return f"""
* {{
    outline: none;
}}
QWidget {{
    color: {c['text']};
    font-family: {FONT_FAMILY};
    font-size: 13px;
}}
QMainWindow, QDialog {{
    background: {c['bg']};
}}
QToolTip {{
    background: {c['card_alt']};
    color: {c['text']};
    border: 1px solid {c['border']};
    border-radius: 8px;
    padding: 6px 9px;
}}

/* ---------- 卡片 ---------- */
QFrame#Card {{
    background: {c['card']};
    border: 1px solid {c['border_soft']};
    border-radius: {RADIUS_CARD}px;
}}
QFrame#CardSoft {{
    background: {c['card_alt']};
    border: 1px solid {c['border_soft']};
    border-radius: 12px;
}}
QFrame#Divider {{
    background: {c['border_soft']};
    max-height: 1px;
    border: none;
}}

/* ---------- 文本 ---------- */
QLabel#Title {{
    font-size: 17px;
    font-weight: 600;
    color: {c['text']};
}}
QLabel#Subtitle {{
    color: {c['text_muted']};
    font-size: 12px;
}}
QLabel#Muted {{
    color: {c['text_muted']};
    font-size: 12px;
}}
QLabel#Dim {{
    color: {c['text_dim']};
    font-size: 11px;
}}
QLabel#SectionTitle {{
    font-size: 13px;
    font-weight: 600;
    color: {c['text']};
}}
QLabel#BigPercent {{
    font-size: 40px;
    font-weight: 700;
    color: {c['text']};
}}
QLabel#BigEta {{
    font-size: 20px;
    font-weight: 600;
    color: {c['accent']};
}}
QLabel#Mono {{
    font-family: {FONT_MONO};
    color: {c['text_muted']};
    font-size: 12px;
}}
QLabel#Badge {{
    background: {c['card_alt']};
    color: {c['text_muted']};
    border: 1px solid {c['border']};
    border-radius: 9px;
    padding: 2px 9px;
    font-size: 11px;
}}

/* ---------- 输入 ---------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {c['bg_soft']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_CTRL}px;
    padding: 6px 10px;
    min-height: 20px;
    selection-background-color: {c['primary']};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border: 1px solid {c['primary']};
}}
QLineEdit#Search {{
    padding-left: 30px;
    background: {c['bg_soft']};
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox::down-arrow {{
    image: none;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {c['text_muted']};
    margin-right: 8px;
}}
QComboBox QAbstractItemView {{
    background: {c['card_alt']};
    border: 1px solid {c['border']};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {c['primary']};
}}
QPlainTextEdit, QTextEdit {{
    background: {c['bg_soft']};
    border: 1px solid {c['border']};
    border-radius: 10px;
    padding: 8px 10px;
    selection-background-color: {c['primary']};
}}
QPlainTextEdit:focus, QTextEdit:focus {{
    border: 1px solid {c['primary']};
}}

/* ---------- 复选框 ---------- */
QCheckBox {{
    spacing: 8px;
    color: {c['text']};
}}
QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid {c['border']};
    background: {c['bg_soft']};
}}
QCheckBox::indicator:hover {{
    border: 1px solid {c['primary']};
}}
QCheckBox::indicator:checked {{
    background: {c['primary']};
    border: 1px solid {c['primary']};
}}

/* ---------- 表格 ---------- */
QTableWidget, QTableView {{
    background: {c['card']};
    border: 1px solid {c['border_soft']};
    border-radius: 12px;
    gridline-color: transparent;
    selection-background-color: {c['table_selected']};
    selection-color: {c['text']};
    alternate-background-color: {c['table_row_alt']};
}}
QTableWidget::item {{
    padding: 6px 8px;
    border: none;
}}
QTableWidget::item:selected {{
    background: {c['table_selected']};
    color: {c['text']};
}}
QHeaderView::section {{
    background: {c['card']};
    color: {c['text_muted']};
    border: none;
    border-bottom: 1px solid {c['border_soft']};
    padding: 9px 8px;
    font-size: 12px;
    font-weight: 600;
}}
QTableCornerButton::section {{
    background: {c['card']};
    border: none;
}}

/* ---------- 滚动条 ---------- */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 4px 2px 4px 0;
}}
QScrollBar::handle:vertical {{
    background: {c['border']};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{
    background: #2C3D5C;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 0 4px 2px 4px;
}}
QScrollBar::handle:horizontal {{
    background: {c['border']};
    border-radius: 4px;
    min-width: 30px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
}}

/* ---------- 滑块 ---------- */
QSlider::groove:horizontal {{
    height: 4px;
    background: {c['track']};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {c['primary']};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{
    background: {c['accent']};
}}

/* ---------- 菜单 ---------- */
QMenu {{
    background: {c['card_alt']};
    border: 1px solid {c['border']};
    border-radius: 10px;
    padding: 6px;
}}
QMenu::item {{
    padding: 7px 26px 7px 14px;
    border-radius: 7px;
    color: {c['text']};
}}
QMenu::item:selected {{
    background: {c['primary']};
    color: #FFFFFF;
}}
QMenu::separator {{
    height: 1px;
    background: {c['border']};
    margin: 5px 8px;
}}

/* ---------- 进度提示条 ---------- */
QProgressBar {{
    background: {c['track']};
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {c['primary']};
    border-radius: 4px;
}}

/* ---------- 分页/堆叠 ---------- */
QStackedWidget {{
    background: transparent;
}}

/* ---------- 状态栏 ---------- */
QStatusBar {{
    background: transparent;
    color: {c['text_dim']};
}}
QStatusBar::item {{
    border: none;
}}

/* ---------- 对话框按钮区 ---------- */
QDialogButtonBox QPushButton {{
    min-width: 82px;
}}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    apply_palette(app)
    app.setFont(base_font(10))
    app.setStyleSheet(build_qss())


# ---------------------------------------------------------------------------
# 动效辅助
# ---------------------------------------------------------------------------
def add_shadow(widget: QWidget, blur: int = 34, y_offset: int = 10, alpha: int = 90) -> QGraphicsDropShadowEffect:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, y_offset)
    effect.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(effect)
    return effect


def fade_in(widget: QWidget, duration: int = 320, start: float = 0.0, end: float = 1.0):
    from PySide6.QtWidgets import QGraphicsOpacityEffect

    effect = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration)
    anim.setStartValue(start)
    anim.setEndValue(end)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    anim.finished.connect(lambda: widget.setGraphicsEffect(None))
    anim.start(QPropertyAnimation.DeleteWhenStopped)
    return anim


def animate_height(widget: QWidget, start: int, end: int, duration: int = 280):
    anim = QPropertyAnimation(widget, b"maximumHeight", widget)
    anim.setDuration(duration)
    anim.setStartValue(start)
    anim.setEndValue(end)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    anim.start(QPropertyAnimation.DeleteWhenStopped)
    return anim


def elide(text: str, limit: int = 60) -> str:
    text = (text or "").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


__all__ = [
    "COLORS",
    "RADIUS_CARD",
    "RADIUS_CTRL",
    "FONT_FAMILY",
    "FONT_MONO",
    "QColor",
    "Qt",
    "apply_theme",
    "qcolor",
    "blend",
    "add_shadow",
    "fade_in",
    "animate_height",
    "elide",
]

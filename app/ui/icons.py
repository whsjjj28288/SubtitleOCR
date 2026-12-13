"""矢量图标：用 QPainter 直接绘制，无外部图片依赖，打包后不会丢资源。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

_DEFAULT = "#EAF1FF"


def _pen(painter: QPainter, color: QColor, width: float = 1.7) -> QPen:
    pen = QPen(color)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    return pen


def _draw(name: str, painter: QPainter, size: float, color: QColor) -> None:
    s = size
    pen = _pen(painter, color, max(1.4, s * 0.085))
    if name == "open":
        path = QPainterPath()
        path.moveTo(s * 0.14, s * 0.30)
        path.lineTo(s * 0.40, s * 0.30)
        path.lineTo(s * 0.47, s * 0.40)
        path.lineTo(s * 0.86, s * 0.40)
        path.lineTo(s * 0.86, s * 0.78)
        path.lineTo(s * 0.14, s * 0.78)
        path.closeSubpath()
        painter.drawPath(path)
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(s * 0.14, s * 0.28)
        path.lineTo(s * 0.42, s * 0.28)
        path.lineTo(s * 0.50, s * 0.38)
        path.lineTo(s * 0.88, s * 0.38)
        path.lineTo(s * 0.88, s * 0.80)
        path.lineTo(s * 0.12, s * 0.80)
        path.closeSubpath()
        painter.drawPath(path)
    elif name == "settings":
        painter.drawEllipse(QRectF(s * 0.32, s * 0.32, s * 0.36, s * 0.36))
        import math

        for i in range(8):
            angle = math.pi * 2 * i / 8
            x1 = s * 0.5 + math.cos(angle) * s * 0.30
            y1 = s * 0.5 + math.sin(angle) * s * 0.30
            x2 = s * 0.5 + math.cos(angle) * s * 0.40
            y2 = s * 0.5 + math.sin(angle) * s * 0.40
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    elif name == "play":
        painter.setBrush(color)
        painter.setPen(Qt.NoPen)
        path = QPainterPath()
        path.moveTo(s * 0.36, s * 0.24)
        path.lineTo(s * 0.78, s * 0.50)
        path.lineTo(s * 0.36, s * 0.76)
        path.closeSubpath()
        painter.drawPath(path)
    elif name == "pause":
        painter.setBrush(color)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(QRectF(s * 0.30, s * 0.24, s * 0.13, s * 0.52), 2, 2)
        painter.drawRoundedRect(QRectF(s * 0.57, s * 0.24, s * 0.13, s * 0.52), 2, 2)
    elif name == "export":
        painter.drawLine(QPointF(s * 0.5, s * 0.18), QPointF(s * 0.5, s * 0.62))
        path = QPainterPath()
        path.moveTo(s * 0.32, s * 0.46)
        path.lineTo(s * 0.5, s * 0.64)
        path.lineTo(s * 0.68, s * 0.46)
        painter.drawPath(path)
        painter.drawLine(QPointF(s * 0.22, s * 0.80), QPointF(s * 0.78, s * 0.80))
    elif name == "close":
        painter.drawLine(QPointF(s * 0.28, s * 0.28), QPointF(s * 0.72, s * 0.72))
        painter.drawLine(QPointF(s * 0.72, s * 0.28), QPointF(s * 0.28, s * 0.72))
    elif name == "check":
        path = QPainterPath()
        path.moveTo(s * 0.22, s * 0.52)
        path.lineTo(s * 0.42, s * 0.72)
        path.lineTo(s * 0.80, s * 0.30)
        painter.drawPath(path)
    elif name == "search":
        painter.drawEllipse(QRectF(s * 0.18, s * 0.18, s * 0.46, s * 0.46))
        painter.drawLine(QPointF(s * 0.62, s * 0.62), QPointF(s * 0.82, s * 0.82))
    elif name == "film":
        painter.drawRoundedRect(QRectF(s * 0.12, s * 0.22, s * 0.76, s * 0.56), s * 0.08, s * 0.08)
        painter.drawLine(QPointF(s * 0.30, s * 0.22), QPointF(s * 0.30, s * 0.78))
        painter.drawLine(QPointF(s * 0.70, s * 0.22), QPointF(s * 0.70, s * 0.78))
        painter.drawLine(QPointF(s * 0.12, s * 0.50), QPointF(s * 0.30, s * 0.50))
        painter.drawLine(QPointF(s * 0.70, s * 0.50), QPointF(s * 0.88, s * 0.50))
    elif name == "crop":
        painter.drawLine(QPointF(s * 0.24, s * 0.10), QPointF(s * 0.24, s * 0.76))
        painter.drawLine(QPointF(s * 0.24, s * 0.76), QPointF(s * 0.90, s * 0.76))
        painter.drawLine(QPointF(s * 0.10, s * 0.24), QPointF(s * 0.76, s * 0.24))
        painter.drawLine(QPointF(s * 0.76, s * 0.24), QPointF(s * 0.76, s * 0.90))
    elif name == "trash":
        painter.drawLine(QPointF(s * 0.18, s * 0.30), QPointF(s * 0.82, s * 0.30))
        painter.drawLine(QPointF(s * 0.40, s * 0.30), QPointF(s * 0.42, s * 0.20))
        painter.drawLine(QPointF(s * 0.42, s * 0.20), QPointF(s * 0.62, s * 0.20))
        painter.drawLine(QPointF(s * 0.62, s * 0.20), QPointF(s * 0.64, s * 0.30))
        path = QPainterPath()
        path.moveTo(s * 0.26, s * 0.30)
        path.lineTo(s * 0.32, s * 0.84)
        path.lineTo(s * 0.70, s * 0.84)
        path.lineTo(s * 0.76, s * 0.30)
        painter.drawPath(path)
    elif name == "spark":
        path = QPainterPath()
        path.moveTo(s * 0.50, s * 0.12)
        path.lineTo(s * 0.60, s * 0.40)
        path.lineTo(s * 0.88, s * 0.50)
        path.lineTo(s * 0.60, s * 0.60)
        path.lineTo(s * 0.50, s * 0.88)
        path.lineTo(s * 0.40, s * 0.60)
        path.lineTo(s * 0.12, s * 0.50)
        path.lineTo(s * 0.40, s * 0.40)
        path.closeSubpath()
        painter.drawPath(path)
    elif name == "refresh":
        rect = QRectF(s * 0.20, s * 0.20, s * 0.60, s * 0.60)
        painter.drawArc(rect, 40 * 16, 280 * 16)
        painter.setBrush(color)
        painter.setPen(Qt.NoPen)
        path = QPainterPath()
        path.moveTo(s * 0.78, s * 0.14)
        path.lineTo(s * 0.88, s * 0.36)
        path.lineTo(s * 0.64, s * 0.32)
        path.closeSubpath()
        painter.drawPath(path)
    elif name == "more":
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        for cx in (0.28, 0.50, 0.72):
            painter.drawEllipse(QRectF(s * (cx - 0.055), s * 0.445, s * 0.11, s * 0.11))
    elif name == "info":
        painter.drawEllipse(QRectF(s * 0.16, s * 0.16, s * 0.68, s * 0.68))
        painter.drawLine(QPointF(s * 0.50, s * 0.46), QPointF(s * 0.50, s * 0.68))
        painter.setBrush(color)
        painter.drawEllipse(QRectF(s * 0.455, s * 0.30, s * 0.09, s * 0.09))
    elif name == "warning":
        path = QPainterPath()
        path.moveTo(s * 0.50, s * 0.14)
        path.lineTo(s * 0.90, s * 0.82)
        path.lineTo(s * 0.10, s * 0.82)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(s * 0.50, s * 0.40), QPointF(s * 0.50, s * 0.60))
        painter.setBrush(color)
        painter.drawEllipse(QRectF(s * 0.455, s * 0.66, s * 0.09, s * 0.09))
    elif name == "error":
        painter.drawEllipse(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72))
        painter.drawLine(QPointF(s * 0.34, s * 0.34), QPointF(s * 0.66, s * 0.66))
        painter.drawLine(QPointF(s * 0.66, s * 0.34), QPointF(s * 0.34, s * 0.66))
    elif name == "clock":
        painter.drawEllipse(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72))
        painter.drawLine(QPointF(s * 0.50, s * 0.30), QPointF(s * 0.50, s * 0.52))
        painter.drawLine(QPointF(s * 0.50, s * 0.52), QPointF(s * 0.66, s * 0.60))
    elif name == "edit":
        path = QPainterPath()
        path.moveTo(s * 0.20, s * 0.72)
        path.lineTo(s * 0.26, s * 0.54)
        path.lineTo(s * 0.64, s * 0.16)
        path.lineTo(s * 0.82, s * 0.34)
        path.lineTo(s * 0.44, s * 0.72)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(s * 0.18, s * 0.86), QPointF(s * 0.84, s * 0.86))
    elif name == "logo":
        gradient = QLinearGradient(0, 0, s, s)
        gradient.setColorAt(0, QColor("#4F8CFF"))
        gradient.setColorAt(1, QColor("#22D3EE"))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(QRectF(0, 0, s, s), s * 0.28, s * 0.28)
        painter.setPen(QPen(QColor("#FFFFFF"), max(1.2, s * 0.06)))
        painter.drawRoundedRect(QRectF(s * 0.22, s * 0.28, s * 0.56, s * 0.40), s * 0.09, s * 0.09)
        painter.drawLine(QPointF(s * 0.34, s * 0.72), QPointF(s * 0.66, s * 0.72))
        painter.drawLine(QPointF(s * 0.38, s * 0.80), QPointF(s * 0.62, s * 0.80))
    else:
        painter.drawEllipse(QRectF(s * 0.25, s * 0.25, s * 0.5, s * 0.5))


def render_pixmap(name: str, size: int = 18, color: str = _DEFAULT, dpr: float = 2.0) -> QPixmap:
    physical = int(size * dpr)
    pixmap = QPixmap(physical, physical)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    _draw(name, painter, float(physical), QColor(color))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def make_icon(name: str, color: str = _DEFAULT, size: int = 18) -> QIcon:
    icon = QIcon()
    for scale, dpr in ((size, 1.0), (size, 2.0)):
        icon.addPixmap(render_pixmap(name, scale, color, dpr))
    return icon


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        _draw("logo", painter, float(size), QColor("#FFFFFF"))
        painter.end()
        icon.addPixmap(pixmap)
    return icon

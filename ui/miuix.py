"""Miuix / HyperOS 3 风格表单控件（自绘 radio / check / combo / spin + 图标）。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QComboBox, QRadioButton, QSizePolicy,
    QSpinBox, QWidget,
)

from .icons import paint_icon
from .theme import C

_ACCENT = C["accent"]
_TEXT = "#2A2F3A"
_MUTED = "#9AA0AB"
_LINE = "#C7CBD3"


def _text_left() -> int:
    return 28


class IconLabel(QWidget):
    """固定大小的 Miuix 线性图标。"""

    def __init__(self, name: str, size: int = 18, color: str = "#5F6673"):
        super().__init__()
        self.name = name
        self.icon_size = size
        self.color = color
        self.setFixedSize(size, size)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.icon_size, self.icon_size)

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        paint_icon(p, self.name, QRectF(0.8, 0.8, self.width() - 1.6,
                                        self.height() - 1.6),
                   self.color, 1.55)
        p.end()


class MiuixRadioButton(QRadioButton):
    """HyperOS 单选：20px 圆环，选中变实心蓝并留白点。"""

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(_text_left() + fm.horizontalAdvance(self.text()) + 6,
                     max(26, fm.height() + 8))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        cy = h / 2
        d = 18.0
        box = QRectF(2.0, cy - d / 2, d, d)
        enabled = self.isEnabled()
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(_ACCENT if enabled else "#CDD6E8"))
            p.drawEllipse(box)
            p.setBrush(QColor("#FFFFFF"))
            inner = QRectF(box.center().x() - 3.4, box.center().y() - 3.4, 6.8, 6.8)
            p.drawEllipse(inner)
        else:
            border = "#B9C4DA" if enabled else "#E2E5EB"
            if enabled and self.underMouse():
                border = "#9FBBF5"
            p.setPen(QPen(QColor(border), 1.6))
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(box.adjusted(0.8, 0.8, -0.8, -0.8))
        p.setPen(QColor(_TEXT if enabled else _MUTED))
        p.setFont(self.font())
        p.drawText(QRectF(_text_left(), 0, self.width() - _text_left(), h),
                   Qt.AlignVCenter | Qt.AlignLeft, self.text())
        p.end()


class MiuixCheckBox(QCheckBox):
    """HyperOS 勾选：18px 圆角方块，选中蓝底白勾。"""

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(_text_left() + fm.horizontalAdvance(self.text()) + 6,
                     max(26, fm.height() + 8))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        d = 18.0
        box = QRectF(2.0, (h - d) / 2, d, d)
        enabled = self.isEnabled()
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(_ACCENT if enabled else "#CDD6E8"))
            p.drawRoundedRect(box, 5.5, 5.5)
            pen = QPen(QColor("#FFFFFF"), 2.0, Qt.SolidLine, Qt.RoundCap,
                       Qt.RoundJoin)
            p.setPen(pen)
            path = QPainterPath(QPointF(box.left() + 4.4, box.top() + 9.4))
            path.lineTo(box.left() + 7.8, box.top() + 12.7)
            path.lineTo(box.left() + 13.7, box.top() + 5.2)
            p.drawPath(path)
        else:
            border = "#B9C4DA" if enabled else "#E2E5EB"
            if enabled and self.underMouse():
                border = "#9FBBF5"
            p.setPen(QPen(QColor(border), 1.6))
            p.setBrush(QColor("#FFFFFF"))
            p.drawRoundedRect(box.adjusted(0.8, 0.8, -0.8, -0.8), 5.0, 5.0)
        p.setPen(QColor(_TEXT if enabled else _MUTED))
        p.setFont(self.font())
        p.drawText(QRectF(_text_left(), 0, self.width() - _text_left(), h),
                   Qt.AlignVCenter | Qt.AlignLeft, self.text())
        p.end()


_COMBO_QSS = """
QComboBox { padding-left: 12px; padding-right: 27px; }
QComboBox::drop-down { width: 0px; border: none; background: transparent; }
QComboBox::down-arrow { image: none; width: 0px; height: 0px; }
"""

_SPIN_QSS = """
QSpinBox { padding-right: 24px; }
QSpinBox::up-button, QSpinBox::down-button {
    width: 0px; border: none; background: transparent;
}
"""


class MiuixComboBox(QComboBox):
    """去掉系统箭头，右侧画 HyperOS 的细线 chevron。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(_COMBO_QSS)

    def paintEvent(self, e):  # noqa: N802
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = "#8A909C" if self.isEnabled() else "#C7CBD3"
        p.setPen(QPen(QColor(color), 1.7, Qt.SolidLine, Qt.RoundCap,
                      Qt.RoundJoin))
        cx = self.width() - 14.0
        cy = self.height() / 2.0
        path = QPainterPath(QPointF(cx - 4.0, cy - 2.0))
        path.lineTo(cx, cy + 2.4)
        path.lineTo(cx + 4.0, cy - 2.0)
        p.drawPath(path)
        p.end()


class MiuixSpinBox(QSpinBox):
    """去掉系统上下小按钮，右侧自绘两条 chevron；点击可加减。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.setMouseTracking(True)
        self._hover = 0  # -1 up, 1 down
        self.setStyleSheet(_SPIN_QSS)

    def _zone(self, pos) -> int:
        if pos.x() < self.width() - 22:
            return 0
        return -1 if pos.y() < self.height() / 2 else 1

    def paintEvent(self, e):  # noqa: N802
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        enabled = self.isEnabled()
        if enabled and self._hover:
            cy = self.height() / 2 + (self._hover * self.height() / 4)
            box = QRectF(self.width() - 21, cy - self.height() / 4 + 1,
                         19, self.height() / 2 - 2)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#EEF3FF"))
            p.drawRoundedRect(box, 6, 6)
        color = "#7C8492" if enabled else "#C7CBD3"
        p.setPen(QPen(QColor(color), 1.6, Qt.SolidLine, Qt.RoundCap,
                      Qt.RoundJoin))
        cx = self.width() - 11.5
        cy = self.height() / 2.0
        up = QPainterPath(QPointF(cx - 3.6, cy - 3.0))
        up.lineTo(cx, cy - 6.6)
        up.lineTo(cx + 3.6, cy - 3.0)
        p.drawPath(up)
        down = QPainterPath(QPointF(cx - 3.6, cy + 3.0))
        down.lineTo(cx, cy + 6.6)
        down.lineTo(cx + 3.6, cy + 3.0)
        p.drawPath(down)
        p.end()

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            zone = self._zone(event.position().toPoint())
            if zone:
                if zone < 0:
                    self.stepUp()
                else:
                    self.stepDown()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        zone = self._zone(event.position().toPoint())
        if zone != self._hover:
            self._hover = zone
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = 0
        self.update()
        super().leaveEvent(event)

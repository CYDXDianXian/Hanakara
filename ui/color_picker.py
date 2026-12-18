"""Aegisub 风格选色器：2D HSV 光谱 + 色相条 + alpha 条 + RGB/ASS/HTML/HSL/HSV。"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from core import colors
from . import dialogs
from .widgets import button


def configure_spin(spin: QSpinBox, width: int = 92) -> QSpinBox:
    """统一给数值框足够宽度，避免上下箭头被挤扁/数字截断。"""
    spin.setMinimumWidth(width)
    spin.setMinimumHeight(27)
    spin.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return spin


def _checkerboard(p: QPainter, rect: QRect, cell: int = 8) -> None:
    p.fillRect(rect, QColor("#FFFFFF"))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#D8D8D8"))
    for y in range(rect.top(), rect.bottom() + 1, cell):
        for x in range(rect.left(), rect.right() + 1, cell):
            if ((x - rect.left()) // cell + (y - rect.top()) // cell) % 2:
                p.drawRect(QRect(x, y, cell, cell))


class ColorSpectrum(QWidget):
    changed = Signal(QColor)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._h = 0
        self._s = 255
        self._v = 255
        self._syncing = False
        self.setMinimumSize(300, 280)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.CrossCursor)

    def set_color(self, color: QColor) -> None:
        self._syncing = True
        hue = color.hsvHue()
        if hue < 0:
            hue = self._h
        self._h = hue
        self._s = color.hsvSaturation()
        self._v = color.value()
        self._syncing = False
        self.update()

    def color(self) -> QColor:
        return QColor.fromHsv(self._h, self._s, self._v)

    def set_hue(self, hue: int) -> None:
        self._h = max(0, min(359, int(hue)))
        self.update()
        if not self._syncing:
            self.changed.emit(self.color())

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        rect = self.rect().adjusted(0, 0, -1, -1)
        base = QColor.fromHsv(self._h, 255, 255)
        white = QLinearGradient(rect.left(), 0, rect.right(), 0)
        white.setColorAt(0, QColor("#FFFFFF"))
        white.setColorAt(1, base)
        p.fillRect(rect, white)
        black = QLinearGradient(0, rect.top(), 0, rect.bottom())
        black.setColorAt(0, QColor(0, 0, 0, 0))
        black.setColorAt(1, QColor(0, 0, 0, 255))
        p.fillRect(rect, black)
        x = rect.left() + self._s * rect.width() / 255.0
        y = rect.top() + (255 - self._v) * rect.height() / 255.0
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#000000"), 2))
        p.drawEllipse(QPoint(int(x), int(y)), 6, 6)
        p.setPen(QPen(QColor("#FFFFFF"), 1))
        p.drawEllipse(QPoint(int(x), int(y)), 7, 7)
        p.end()

    def _pick(self, pos) -> None:
        rect = self.rect()
        self._s = max(0, min(255, int(pos.x() * 255 / max(1, rect.width()))))
        self._v = max(0, min(255, int((rect.height() - pos.y()) * 255
                                      / max(1, rect.height()))))
        self.update()
        self.changed.emit(self.color())

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._pick(event.position())
            event.accept()

    def mouseMoveEvent(self, event):  # noqa: N802
        if event.buttons() & Qt.LeftButton:
            self._pick(event.position())
            event.accept()


class HueBar(QWidget):
    changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hue = 0
        self.setFixedWidth(22)
        self.setMinimumHeight(220)

    def set_hue(self, hue: int) -> None:
        self._hue = max(0, min(359, int(hue)))
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        rect = self.rect().adjusted(1, 1, -1, -1)
        grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
        for i in range(7):
            grad.setColorAt(i / 6.0, QColor.fromHsv(int(i * 359 / 6), 255, 255))
        p.fillRect(rect, grad)
        p.setPen(QPen(QColor("#FFFFFF"), 2))
        y = rect.top() + self._hue * rect.height() / 359.0
        p.drawLine(rect.left(), int(y), rect.right(), int(y))
        p.end()

    def _pick(self, pos) -> None:
        rect = self.rect()
        self._hue = max(0, min(359, int(pos.y() * 359
                                        / max(1, rect.height()))))
        self.update()
        self.changed.emit(self._hue)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._pick(event.position())

    def mouseMoveEvent(self, event):  # noqa: N802
        if event.buttons() & Qt.LeftButton:
            self._pick(event.position())


class AlphaBar(QWidget):
    changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._color = QColor(255, 255, 255)
        self._transparency = 0
        self.setFixedWidth(24)
        self.setMinimumHeight(220)

    def set_state(self, color: QColor, transparency: int) -> None:
        self._color = QColor(color)
        self._transparency = max(0, min(255, int(transparency)))
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        rect = self.rect().adjusted(1, 1, -1, -1)
        _checkerboard(p, rect, 7)
        grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
        # 顶部 _transparency=0 不透明，底部 _transparency=255 全透明
        top = QColor(self._color)
        top.setAlpha(255)
        bottom = QColor(self._color)
        bottom.setAlpha(0)
        grad.setColorAt(0, top)
        grad.setColorAt(1, bottom)
        p.fillRect(rect, grad)
        y = rect.top() + self._transparency * rect.height() / 255.0
        p.setPen(QPen(QColor("#000000"), 3))
        p.drawLine(rect.left(), int(y), rect.right(), int(y))
        p.setPen(QPen(QColor("#FFFFFF"), 1.5))
        p.drawLine(rect.left(), int(y), rect.right(), int(y))
        p.end()

    def _pick(self, pos) -> None:
        rect = self.rect()
        self._transparency = max(0, min(255, int(
            pos.y() * 255 / max(1, rect.height()))))
        self.update()
        self.changed.emit(self._transparency)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._pick(event.position())

    def mouseMoveEvent(self, event):  # noqa: N802
        if event.buttons() & Qt.LeftButton:
            self._pick(event.position())


class ColorPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._color = QColor("#FFFFFF")
        self.setMinimumHeight(44)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        rect = self.rect().adjusted(1, 1, -1, -1)
        _checkerboard(p, rect, 8)
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawRect(rect)
        p.setPen(QPen(QColor("#A0A6B1"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(rect)
        p.end()


PALETTE = [
    "#FFFFFF", "#000000", "#FF0000", "#00FF00", "#0000FF", "#FFFF00",
    "#FF00FF", "#00FFFF", "#C0C0C0", "#808080", "#800000", "#008000",
    "#000080", "#808000", "#800080", "#008080", "#FFC0CB", "#FFD700",
    "#FFA500", "#A52A2A", "#FFE4E1", "#F0E68C", "#E6E6FA", "#F5F5DC",
    "#6D41DD", "#E57C36", "#ECAC7B", "#8936FA", "#FB692A", "#22B573",
]


class ColorPickerDialog(dialogs.MiuixDialog):
    """Miuix 无边框选色器：2D HSV 光谱 + 色相条 + alpha 条 + RGB/ASS/HTML/HSL/HSV。"""

    def __init__(self, color: QColor | None = None, parent=None):
        super().__init__(
            parent,
            title="选择颜色",
            subtitle="支持 HSV、HSL、RGB 与 ASS 色值",
            surface="root",
            resizable=False,
        )
        self.resize(740, 500)
        self._color = QColor(color or QColor("#FFFFFF"))
        self._hue = max(0, self._color.hsvHue())
        self._transparency = 255 - self._color.alpha()
        self._updating = False
        self._build()
        self._set_color(self._color)

    @staticmethod
    def get_color(parent=None, initial: QColor | None = None) -> QColor | None:
        dlg = ColorPickerDialog(initial, parent)
        if dlg.exec() == QDialog.Accepted:
            return dlg.color()
        return None

    def color(self) -> QColor:
        c = QColor(self._color)
        c.setAlpha(255 - self._transparency)
        return c

    def _build(self) -> None:
        body = QHBoxLayout()
        body.setSpacing(10)

        left = QVBoxLayout()
        left.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.spectrum = ColorSpectrum()
        self.hue = HueBar()
        self.alpha = AlphaBar()
        row.addWidget(self.spectrum, 1)
        row.addWidget(self.hue)
        row.addWidget(self.alpha)
        left.addLayout(row, 1)
        self.preview = ColorPreview()
        self.preview.setFixedHeight(32)
        left.addWidget(QLabel("当前颜色"))
        left.addWidget(self.preview)
        body.addLayout(left, 5)

        right = QVBoxLayout()
        right.setSpacing(6)

        rgb_box = QGroupBox("RGB 色彩 / 色值")
        rg = QGridLayout(rgb_box)
        rg.setHorizontalSpacing(5)
        rg.setVerticalSpacing(4)
        self.spins: dict[str, QSpinBox] = {}
        for i, (key, label) in enumerate((("r", "红"), ("g", "绿"),
                                          ("b", "蓝"))):
            spin = configure_spin(QSpinBox(), 62)
            spin.setFixedWidth(64)
            spin.setRange(0, 255)
            self.spins[key] = spin
            rg.addWidget(QLabel(label), i, 0)
            rg.addWidget(spin, i, 1)
        self.ass_edit = QLineEdit()
        self.ass_edit.setMinimumWidth(96)
        self.ass_edit.setStyleSheet("font-family:Consolas, monospace;")
        self.html_edit = QLineEdit()
        self.html_edit.setMinimumWidth(96)
        self.html_edit.setStyleSheet("font-family:Consolas, monospace;")
        self.alpha_spin = configure_spin(QSpinBox(), 62)
        self.alpha_spin.setFixedWidth(64)
        self.alpha_spin.setRange(0, 255)
        rg.addWidget(QLabel("ASS"), 0, 2)
        rg.addWidget(self.ass_edit, 0, 3)
        rg.addWidget(QLabel("HTML"), 1, 2)
        rg.addWidget(self.html_edit, 1, 3)
        rg.addWidget(QLabel("透明"), 2, 2)
        rg.addWidget(self.alpha_spin, 2, 3)
        rg.setColumnMinimumWidth(2, 32)
        right.addWidget(rgb_box)

        hsl_box = QGroupBox("HSL 色彩")
        hg = QGridLayout(hsl_box)
        hg.setHorizontalSpacing(5)
        hg.setVerticalSpacing(4)
        self.hsl_h = configure_spin(QSpinBox(), 58)
        self.hsl_s = configure_spin(QSpinBox(), 58)
        self.hsl_l = configure_spin(QSpinBox(), 58)
        for spin in (self.hsl_h, self.hsl_s, self.hsl_l):
            spin.setRange(0, 255)
            spin.setFixedWidth(60)
        hg.addWidget(QLabel("H"), 0, 0); hg.addWidget(self.hsl_h, 0, 1)
        hg.addWidget(QLabel("S"), 1, 0); hg.addWidget(self.hsl_s, 1, 1)
        hg.addWidget(QLabel("L"), 2, 0); hg.addWidget(self.hsl_l, 2, 1)
        hsv_box = QGroupBox("HSV 色彩")
        vg = QGridLayout(hsv_box)
        vg.setHorizontalSpacing(5)
        vg.setVerticalSpacing(4)
        self.hsv_h = configure_spin(QSpinBox(), 58)
        self.hsv_s = configure_spin(QSpinBox(), 58)
        self.hsv_v = configure_spin(QSpinBox(), 58)
        for spin in (self.hsv_h, self.hsv_s, self.hsv_v):
            spin.setRange(0, 255)
            spin.setFixedWidth(60)
        vg.addWidget(QLabel("H"), 0, 0); vg.addWidget(self.hsv_h, 0, 1)
        vg.addWidget(QLabel("S"), 1, 0); vg.addWidget(self.hsv_s, 1, 1)
        vg.addWidget(QLabel("V"), 2, 0); vg.addWidget(self.hsv_v, 2, 1)
        hsrow = QHBoxLayout()
        hsrow.setSpacing(6)
        hsrow.addWidget(hsl_box, 1)
        hsrow.addWidget(hsv_box, 1)
        right.addLayout(hsrow)

        pal_box = QGroupBox("常用色板")
        self.palette_layout = QGridLayout(pal_box)
        self.palette_layout.setSpacing(2)
        for i, hex_color in enumerate(PALETTE):
            btn = QPushButton()
            btn.setFixedSize(20, 17)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background:{hex_color}; border:1px solid #C9CED8;"
                " border-radius:2px; padding:0; min-height:0; }")
            btn.clicked.connect(lambda _=False, c=hex_color: self._set_color(QColor(c)))
            self.palette_layout.addWidget(btn, i // 10, i % 10)
        right.addWidget(pal_box)
        right.addStretch(1)
        body.addLayout(right, 4)
        self.body.addLayout(body, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.btn_help = button("帮助", "Ghost")
        self.btn_cancel = button("取消", "Secondary")
        self.btn_ok = button("确认", "Primary")
        self.btn_ok.setDefault(True)
        bottom.addWidget(self.btn_help)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_cancel)
        bottom.addWidget(self.btn_ok)
        self.body.addLayout(bottom)
        self.btn_help.clicked.connect(lambda: dialogs.show_info(
            self, "选色帮助",
            "拖动左侧光谱选择颜色，拖动色相条选择色相，"
            "拖动 alpha 条设置透明度。ASS 使用 &HBBGGRR&。"))
        self.btn_ok.clicked.connect(self.accept)
        self.btn_cancel.clicked.connect(self.reject)

        self.spectrum.changed.connect(self._on_spectrum)
        self.hue.changed.connect(self._on_hue)
        self.alpha.changed.connect(self._on_transparency)
        for key, spin in self.spins.items():
            spin.valueChanged.connect(self._on_rgb_spin)
        self.alpha_spin.valueChanged.connect(self._on_transparency_spin)
        self.ass_edit.editingFinished.connect(self._on_ass_edit)
        self.html_edit.editingFinished.connect(self._on_html_edit)
        for spin in (self.hsl_h, self.hsl_s, self.hsl_l):
            spin.valueChanged.connect(self._on_hsl_spin)
        for spin in (self.hsv_h, self.hsv_s, self.hsv_v):
            spin.valueChanged.connect(self._on_hsv_spin)

    @staticmethod
    def _section(text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("color:#4A5160; font-size:11.5px; font-weight:600;")
        return label

    def _set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        if self._color.hsvHue() >= 0:
            self._hue = self._color.hsvHue()
        self._transparency = 255 - self._color.alpha()
        self._sync_controls()

    def _sync_controls(self) -> None:
        self._updating = True
        c = self._color
        hue = c.hsvHue()
        if hue >= 0:
            self._hue = hue
        self.spectrum.set_hue(self._hue)
        self.spectrum.set_color(c)
        self.hue.set_hue(self._hue)
        self.alpha.set_state(c, self._transparency)
        self.preview.set_color(self.color())
        self.spins["r"].setValue(c.red())
        self.spins["g"].setValue(c.green())
        self.spins["b"].setValue(c.blue())
        self.ass_edit.setText(colors.qcolor_to_ass_rgb(c))
        self.html_edit.setText(colors.qcolor_to_html(c))
        self.alpha_spin.setValue(self._transparency)
        h = c.hslHue() if c.hslHue() >= 0 else self._hue
        self.hsl_h.setValue(round(h * 255 / 359.0))
        self.hsl_s.setValue(c.hslSaturation())
        self.hsl_l.setValue(c.lightness())
        h2 = c.hsvHue() if c.hsvHue() >= 0 else self._hue
        self.hsv_h.setValue(round(h2 * 255 / 359.0))
        self.hsv_s.setValue(c.hsvSaturation())
        self.hsv_v.setValue(c.value())
        self._updating = False

    def _on_spectrum(self, color: QColor) -> None:
        if self._updating:
            return
        old_alpha = self.color().alpha()
        color.setAlpha(old_alpha)
        self._color = color
        self._sync_controls()

    def _on_hue(self, hue: int) -> None:
        if self._updating:
            return
        self._hue = max(0, min(359, int(hue)))
        c = self.spectrum.color()
        c = QColor.fromHsv(self._hue, c.hsvSaturation(), c.value(),
                           255 - self._transparency)
        self._color = c
        self._sync_controls()

    def _on_transparency(self, value: int) -> None:
        if self._updating:
            return
        self._transparency = int(value)
        c = QColor(self._color)
        c.setAlpha(255 - self._transparency)
        self._color = c
        self._sync_controls()

    def _on_rgb_spin(self, _value: int) -> None:
        if self._updating:
            return
        c = QColor(self.spins["r"].value(), self.spins["g"].value(),
                   self.spins["b"].value(), 255 - self._transparency)
        self._color = c
        self._sync_controls()

    def _on_transparency_spin(self, value: int) -> None:
        if self._updating:
            return
        self._on_transparency(value)

    def _on_ass_edit(self) -> None:
        if self._updating:
            return
        raw = self.ass_edit.text().strip()
        match = colors._ASS_RE.match(raw)
        if not match:
            return
        qc = colors.ass_to_qcolor(raw)
        if len(match.group(1)) == 8:
            self._transparency = 255 - qc.alpha()
        else:
            qc.setAlpha(255 - self._transparency)
        self._color = qc
        self._sync_controls()

    def _on_html_edit(self) -> None:
        if self._updating:
            return
        qc = QColor(self.html_edit.text())
        if not qc.isValid():
            return
        qc.setAlpha(255 - self._transparency)
        self._color = qc
        self._sync_controls()

    def _on_hsl_spin(self, _value: int) -> None:
        if self._updating:
            return
        h = max(0, min(359, int(self.hsl_h.value() * 359 / 255)))
        self._hue = h
        c = QColor.fromHsl(h, self.hsl_s.value(), self.hsl_l.value(),
                           255 - self._transparency)
        self._color = c
        self._sync_controls()

    def _on_hsv_spin(self, _value: int) -> None:
        if self._updating:
            return
        h = max(0, min(359, int(self.hsv_h.value() * 359 / 255)))
        self._hue = h
        c = QColor.fromHsv(h, self.hsv_s.value(), self.hsv_v.value(),
                           255 - self._transparency)
        self._color = c
        self._sync_controls()

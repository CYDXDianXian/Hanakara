"""④ 编辑时轴专用控件：工具栏图标、切分条、高亮器、Ruby 预览。"""
from __future__ import annotations

import re

from PySide6.QtCore import QLineF, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QFontMetricsF, QPainter,
                           QPainterPath, QPen, QPixmap, QPolygonF,
                           QSyntaxHighlighter, QTextCharFormat)
from PySide6.QtWidgets import (
    QAbstractButton, QScrollArea, QSizePolicy, QWidget,
)

from core import settings

from . import icons
from .fonts import ass_font_base
from .theme import C


class ToolIconButton(QAbstractButton):
    """自绘的音频工具栏图标按钮，复刻 Aegisub 的图标风格。"""

    BLUE = QColor("#3482FF")
    RED = QColor("#FF5A5F")
    BLACK = QColor("#2A2F3A")
    GREEN = QColor("#2FB344")

    def __init__(self, kind: str, tip: str, parent=None, badge: str | None = None):
        super().__init__(parent)
        self.kind = kind
        self.badge = badge
        self.setToolTip(tip)
        self.setFixedSize(30, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._hover = False

    def setKind(self, kind: str) -> None:  # noqa: N802
        if kind != self.kind:
            self.kind = kind
            self.update()

    def enterEvent(self, event):  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self.update()

    @staticmethod
    def _arrow(p, x1, x2, y, color):
        p.setPen(QPen(color, 1.8))
        p.drawLine(int(x1), int(y), int(x2), int(y))
        d = 1 if x2 > x1 else -1
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPolygon(QPolygonF([
            QPointF(x2, y), QPointF(x2 - 4 * d, y - 3), QPointF(x2 - 4 * d, y + 3),
        ]))

    @staticmethod
    def _bracket(p, x, y, color, left=True):
        p.setPen(QPen(color, 1.8))
        p.drawLine(int(x), int(y - 7), int(x), int(y + 7))

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.35)
        checked = self.isChecked()
        if checked or self._hover or self.isDown():
            p.setPen(Qt.NoPen)
            color = "#DDEBFF" if checked else ("#E8EEF9" if self.isDown() else "#F2F4F8")
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)

        r = QRectF(self.rect()).adjusted(7, 6, -7, -6)
        cx, cy = r.center().x(), r.center().y()
        blue, red, black, green = self.BLUE, self.RED, self.BLACK, self.GREEN

        if self.kind in ("scroll_left", "scroll_right"):
            p.setPen(Qt.NoPen)
            p.setBrush(black)
            if self.kind == "scroll_right":
                for i in range(2):
                    bx = cx - 7 + i * 7
                    p.drawPolygon(QPolygonF([
                        QPointF(bx, cy - 5), QPointF(bx, cy + 5), QPointF(bx + 5, cy),
                    ]))
            else:
                for i in range(2):
                    bx = cx + 5 - i * 7
                    p.drawPolygon(QPolygonF([
                        QPointF(bx, cy - 5), QPointF(bx, cy + 5), QPointF(bx - 5, cy),
                    ]))
        elif self.kind == "play":
            p.setPen(Qt.NoPen)
            p.setBrush(blue)
            p.drawPolygon(QPolygonF([
                QPointF(cx - 4, cy - 6), QPointF(cx - 4, cy + 6), QPointF(cx + 6, cy),
            ]))
        elif self.kind == "pause":
            p.setPen(Qt.NoPen)
            p.setBrush(blue)
            p.drawRoundedRect(QRectF(cx - 6.5, cy - 6, 4.5, 12), 1.5, 1.5)
            p.drawRoundedRect(QRectF(cx + 2, cy - 6, 4.5, 12), 1.5, 1.5)
        elif self.kind == "stop":
            p.setPen(Qt.NoPen)
            p.setBrush(black)
            p.drawRect(QRectF(cx - 4.5, cy - 4.5, 9, 9))
        elif self.kind == "next":
            p.setPen(QPen(blue, 1.8))
            p.drawLine(int(cx - 5), int(cy - 6), int(cx), int(cy))
            p.drawLine(int(cx + 5), int(cy - 6), int(cx), int(cy))
            p.setPen(QPen(black, 1.4))
            p.drawLine(int(cx - 6), int(cy + 5), int(cx + 6), int(cy + 5))
        elif self.kind == "scroll":
            p.setPen(QPen(blue, 1.6))
            p.drawLine(int(cx - 4), int(cy - 6), int(cx), int(cy - 1))
            p.drawLine(int(cx + 4), int(cy - 6), int(cx), int(cy - 1))
            p.drawLine(int(cx - 4), int(cy + 6), int(cx), int(cy + 1))
            p.drawLine(int(cx + 4), int(cy + 6), int(cx), int(cy + 1))
        elif self.kind == "tap":
            p.setPen(QPen(red, 1.8))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QRectF(cx - 6.5, cy - 6.5, 13, 13))
            p.setPen(Qt.NoPen)
            p.setBrush(red)
            p.drawEllipse(QRectF(cx - 2.5, cy - 2.5, 5, 5))
        elif self.kind in ("q", "d"):
            self._arrow(p, cx - 7, cx + 1, cy, red)
            self._bracket(p, cx + 5, cy, blue, left=True)
        elif self.kind in ("w", "e"):
            self._bracket(p, cx - 5, cy, blue, left=True)
            self._arrow(p, cx - 2, cx + 7, cy, red)
        elif self.kind == "to_end":
            self._bracket(p, cx - 7, cy, blue, left=True)
            self._arrow(p, cx - 4, cx + 7, cy, red)
        elif self.kind == "commit":
            p.setPen(QPen(green, 2.2))
            p.drawPolyline(QPolygonF([
                QPointF(cx - 6, cy), QPointF(cx - 1, cy + 5), QPointF(cx + 7, cy - 6),
            ]))
        elif self.kind in ("undo", "redo"):
            d = -1 if self.kind == "undo" else 1
            p.setPen(QPen(black, 1.8))
            p.drawPolyline(QPolygonF([
                QPointF(cx - d * 4, cy + 6), QPointF(cx - d * 4, cy - 3),
                QPointF(cx + d * 4, cy - 3),
            ]))
            p.setPen(Qt.NoPen)
            p.setBrush(black)
            p.drawPolygon(QPolygonF([
                QPointF(cx + d * 8, cy - 3), QPointF(cx + d * 3, cy - 7),
                QPointF(cx + d * 3, cy + 1),
            ]))
        elif self.kind == "link":
            color = "#3482FF" if self.isChecked() else "#7C8492"
            icon_w, icon_h = 22, 18
            scale = 4
            pm = QPixmap(icon_w * scale, icon_h * scale)
            pm.setDevicePixelRatio(scale)
            pm.fill(Qt.transparent)
            ip = QPainter(pm)
            ip.setRenderHint(QPainter.Antialiasing)
            icons.paint_icon(ip, "link", QRectF(0, 0, icon_w, icon_h), color, 1.5)
            ip.end()
            p.drawPixmap(QPointF(cx - icon_w / 2.0, cy - icon_h / 2.0), pm)
        elif self.kind == "loop":
            color = blue if self.isChecked() else black
            pen = QPen(color, 1.7)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            arc_r = QRectF(cx - 6, cy - 6, 12, 12)
            p.drawArc(arc_r, 35 * 16, 110 * 16)
            p.drawArc(arc_r, 215 * 16, 110 * 16)
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawPolygon(QPolygonF([
                QPointF(cx + 7.0, cy - 2.7),
                QPointF(cx + 2.4, cy - 4.4),
                QPointF(cx + 4.6, cy - 0.3),
            ]))
            p.drawPolygon(QPolygonF([
                QPointF(cx - 7.0, cy + 2.7),
                QPointF(cx - 2.4, cy + 4.4),
                QPointF(cx - 4.6, cy + 0.3),
            ]))
        elif self.kind == "auto":
            p.setPen(QPen(green, 1.8))
            p.drawArc(QRectF(cx - 6, cy - 6, 12, 12), 120 * 16, 250 * 16)
            p.setPen(Qt.NoPen)
            p.setBrush(green)
            p.drawPolygon(QPolygonF([
                QPointF(cx + 6, cy - 5), QPointF(cx + 1, cy - 7), QPointF(cx + 4, cy),
            ]))
        elif self.kind == "shift":
            self._bracket(p, cx - 5.5, cy, black, left=True)
            self._arrow(p, cx - 2.5, cx + 6.5, cy, blue)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(black)
            if self.kind == "up":
                p.drawPolygon(QPolygonF([QPointF(cx, cy - 6), QPointF(cx - 6, cy + 4),
                                         QPointF(cx + 6, cy + 4)]))
            elif self.kind == "down":
                p.drawPolygon(QPolygonF([QPointF(cx, cy + 6), QPointF(cx - 6, cy - 4),
                                         QPointF(cx + 6, cy - 4)]))
            elif self.kind == "left":
                p.drawPolygon(QPolygonF([QPointF(cx - 6, cy), QPointF(cx + 4, cy - 6),
                                         QPointF(cx + 4, cy + 6)]))
            else:
                p.drawPolygon(QPolygonF([QPointF(cx + 6, cy), QPointF(cx - 4, cy - 6),
                                         QPointF(cx - 4, cy + 6)]))
        if self.badge:
            bf = QFont("Consolas")
            bf.setPointSizeF(6.5)
            bf.setBold(True)
            p.setFont(bf)
            p.setPen(QColor("#7B8494"))
            p.drawText(QRectF(0, self.height() - 10, self.width() - 3, 9),
                       Qt.AlignRight | Qt.AlignVCenter, self.badge)
        p.end()


class SplitActionButton(QAbstractButton):
    """切分条的取消/确认按钮，红/绿语义色，Miuix 圆角底。"""

    def __init__(self, kind: str, tip: str):
        super().__init__()
        self.kind = kind
        self.setToolTip(tip)
        self.setFixedSize(26, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._hover = False

    def enterEvent(self, event):  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(Qt.NoPen)
        if self.kind == "accept":
            p.setBrush(QColor("#D8F4E2" if self._hover or self.isDown() else "#E9F9EF"))
        else:
            p.setBrush(QColor("#FFE0E0" if self._hover or self.isDown() else "#FFF0F0"))
        p.drawRoundedRect(rect, 8, 8)
        cx, cy = rect.center().x(), rect.center().y()
        if self.kind == "accept":
            p.setPen(QPen(QColor("#2FAE55"), 2.0))
            p.drawPolyline(QPolygonF([
                QPointF(cx - 5, cy), QPointF(cx - 1, cy + 4), QPointF(cx + 6, cy - 5),
            ]))
        else:
            p.setPen(QPen(QColor("#E25C5C"), 2.0))
            p.drawLine(QPointF(cx - 5, cy - 5), QPointF(cx + 5, cy + 5))
            p.drawLine(QPointF(cx - 5, cy + 5), QPointF(cx + 5, cy - 5))
        p.end()


class SliderGlyph(QWidget):
    """右侧滑杆上方的小图标：水平缩放 / 垂直缩放 / 音量。"""

    def __init__(self, kind: str):
        super().__init__()
        self.kind = kind
        self.setFixedSize(22, 14)
        self.setToolTip({"hzoom": "水平缩放", "vzoom": "垂直缩放：波形高度",
                         "volume": "音量"}.get(kind, ""))

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = QColor("#7C8492")
        p.setPen(QPen(color, 1.4))
        p.setBrush(color)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self.kind in ("hzoom", "vzoom"):
            if self.kind == "hzoom":
                p.drawLine(QLineF(cx - 7, cy, cx + 7, cy))
                for dx in (-7, 7):
                    d = 1 if dx > 0 else -1
                    p.drawPolygon(QPolygonF([
                        QPointF(cx + dx, cy), QPointF(cx + dx - 4 * d, cy - 3.5),
                        QPointF(cx + dx - 4 * d, cy + 3.5)]))
            else:
                p.drawLine(QLineF(cx, cy - 6, cx, cy + 6))
                for dy in (-6, 6):
                    d = 1 if dy > 0 else -1
                    p.drawPolygon(QPolygonF([
                        QPointF(cx, cy + dy), QPointF(cx - 3.5, cy + dy - 4 * d),
                        QPointF(cx + 3.5, cy + dy - 4 * d)]))
        elif self.kind == "volume":
            p.drawPolygon(QPolygonF([
                QPointF(cx - 8, cy - 3), QPointF(cx - 4, cy - 3),
                QPointF(cx + 1, cy - 7), QPointF(cx + 1, cy + 7),
                QPointF(cx - 4, cy + 3), QPointF(cx - 8, cy + 3)]))
            p.setBrush(Qt.NoBrush)
            p.drawArc(QRectF(cx + 1, cy - 6, 10, 12), -60 * 16, 120 * 16)
            p.drawArc(QRectF(cx + 1, cy - 3, 6, 6), -60 * 16, 120 * 16)
        p.end()


class KaraokeSplitBar(QWidget):
    """Aegisub 式单行切分条：注音文本与无文本音节的空 K。"""

    edited = Signal()
    PAD = 5
    GAP = 12
    SIDE = 8
    EMPTY_W = 26

    def __init__(self, segments=None):
        super().__init__()
        font = self.font()
        font.setPointSize(11)
        self.setFont(font)
        self.segments = list(segments) if segments is not None else ["君|きみ", "に", "届|とど", "け"]
        self.committed = list(self.segments)
        self._hover = None  # ("split", seg, gap) / ("merge", boundary)
        self._pointer_x: float | None = None
        self.durations: list[int] = []
        self.setMouseTracking(True)
        self.setMinimumHeight(38)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet("background: transparent;")

    def _make_fonts(self):
        normal = QFont(self.font())
        small = QFont(normal)
        small.setPointSizeF(max(6.5, normal.pointSizeF() * 0.68))
        small.setBold(False)
        return normal, small

    @classmethod
    def _gap_allowed(cls, seg: str, gi: int) -> bool:
        """gi 是 seg[:gi] / seg[gi:] 的切分索引。"""
        n = len(seg)
        if cls._is_blank(seg) or not 0 < gi < n:
            return False
        prefix = 2 if seg.startswith("#|") else (1 if seg.startswith("#") else 0)
        if gi <= prefix:
            return False
        pos = 0
        while True:
            pos = seg.find("#|", pos)
            if pos < 0:
                break
            if pos < gi <= pos + 2:
                return False
            pos += 2
        if seg[gi] == "|" or seg[gi - 1] == "|":
            return False
        return True

    @staticmethod
    def _split_segment_text(seg: str, gi: int,
                            auto_hash: bool = True) -> tuple[str, str]:
        """切分单段文本；默认切在 base|furi 注音部分时自动补 #| 前缀，auto_hash=False 时不补。"""
        left, right = seg[:gi], seg[gi:]
        pipe = seg.find("|")
        if auto_hash and pipe >= 0 and gi > pipe and not right.startswith("#"):
            right = "#|" + right
        return left, right

    @staticmethod
    def _split_durations(total: int, left: str, right: str) -> tuple[int, int]:
        total = max(0, int(total))
        if total and left and right:
            dl = max(1, round(total * len(left) / max(1, len(left) + len(right))))
            dl = min(total, dl)
            return dl, max(0, total - dl)
        return total, 0

    def _segment_glyphs(self, seg: str, normal: QFont, small: QFont):
        nf = QFontMetricsF(normal)
        sf = QFontMetricsF(small)
        glyphs = []
        i = 0
        furi = False

        def add(text: str, style: str, start: int, end: int,
                kind: str, fm: QFontMetricsF) -> None:
            glyphs.append({
                "text": text, "style": style, "start": start, "end": end,
                "font": kind, "advance": float(fm.horizontalAdvance(text)),
                "x": 0.0,
            })

        if seg.startswith("#|"):
            add("#|", "syntax", 0, 2, "small", sf)
            i = 2
            furi = True
        elif seg.startswith("#"):
            add("#", "syntax", 0, 1, "small", sf)
            i = 1
        while i < len(seg):
            if seg.startswith("#|", i):
                add("#|", "syntax", i, i + 2, "small", sf)
                i += 2
                furi = True
                continue
            if seg[i] == "|":
                add("|", "syntax", i, i + 1, "small", sf)
                i += 1
                furi = True
                continue
            add(seg[i], "furi" if furi else "base", i, i + 1, "normal", nf)
            i += 1
        return glyphs

    def _compute_layout(self) -> dict:
        key = (tuple(self.segments), self.font().toString())
        cached = getattr(self, "_layout_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        normal, small = self._make_fonts()
        items = []
        glyphs = []
        gaps = []
        x = float(self.SIDE)
        for si, seg in enumerate(self.segments):
            x0 = x
            if self._is_blank(seg):
                tw = float(self.EMPTY_W)
                gl = []
            else:
                gl = self._segment_glyphs(seg, normal, small)
                tw = sum(g["advance"] for g in gl)
                tx = x0 + self.PAD
                for g in gl:
                    g["x"] = tx
                    tx += g["advance"]
            x1 = x0 + self.PAD * 2 + tw
            items.append((x0, x1, tw))
            glyphs.append(gl)

            for gi in range(1, len(seg)):
                if not self._gap_allowed(seg, gi):
                    continue
                gx = None
                for g in gl:
                    if gi == g["end"]:
                        gx = g["x"] + g["advance"]
                        break
                    if gi == g["start"]:
                        gx = g["x"]
                        break
                if gx is not None:
                    gaps.append((si, gi, float(gx)))

            x = x1 + self.GAP
        total = x - self.GAP + self.SIDE
        data = {
            "items": items, "glyphs": glyphs, "gaps": gaps,
            "total": total, "normal": normal, "small": small,
        }
        self._layout_cache = (key, data)
        return data

    def _layout(self):
        data = self._compute_layout()
        return data["items"], data["total"]

    def minimumSizeHint(self):  # noqa: N802
        _, width = self._layout()
        return QSize(int(width), 38)

    def sizeHint(self):  # noqa: N802
        _, width = self._layout()
        return QSize(int(width), 38)

    def _gap_x(self, si: int, gi: int):
        for s, g, x in self._compute_layout()["gaps"]:
            if s == si and g == gi:
                return x
        return None

    def _nearest_gap(self, x: float, si: int | None = None):
        best = None
        best_dist = 1e18
        for s, g, gx in self._compute_layout()["gaps"]:
            if si is not None and s != si:
                continue
            dist = abs(x - gx)
            if dist < best_dist:
                best_dist = dist
                best = (s, g)
        return best

    def _segment_at(self, x: float) -> int:
        items = self._compute_layout()["items"]
        for i, (x0, x1, _tw) in enumerate(items):
            if x0 <= x <= x1:
                return i
        return len(self.segments) - 1 if self.segments else 0

    def set_durations(self, durations: list[int]) -> None:
        self.durations = list(durations)
        self.update()

    @staticmethod
    def _is_blank(seg: str) -> bool:
        return seg in ("", "#|", "#")

    @staticmethod
    def _marker_prefix(seg: str) -> str:
        if seg.startswith("#|"):
            return "#|"
        if seg.startswith("#"):
            return "#"
        return ""

    def _hit(self, x: float):
        data = self._compute_layout()
        items = data["items"]
        for i in range(len(self.segments) - 1):
            sep = items[i][1] + self.GAP / 2
            if abs(x - sep) <= 8:
                return ("merge", i)
        best = None
        best_dist = 1e18
        for si, gi, gx in data["gaps"]:
            dist = abs(x - gx)
            if dist < best_dist:
                best_dist = dist
                best = ("split", si, gi)
        if best is not None and best_dist <= 10:
            return best
        return None

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor("#E6E9EF"), 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(rect, 6, 6)
        p.setClipRect(rect)

        layout = self._compute_layout()
        items = layout["items"]
        glyphs = layout["glyphs"]
        p.setFont(layout["normal"])
        fm = p.fontMetrics()
        baseline = rect.center().y() + fm.ascent() / 2 - 2
        kfont = QFont("Consolas", 7)
        for i, (seg, (x0, x1, _tw)) in enumerate(zip(self.segments, items)):
            p.setFont(self.font())
            if self._is_blank(seg):
                hr = QRectF(x0 + 3, rect.top() + 4, x1 - x0 - 6, rect.height() - 8)
                p.save()
                p.setClipRect(hr, Qt.IntersectClip)
                p.fillRect(hr, QColor("#F4F6FA"))
                p.setPen(QPen(QColor("#DCE2EC"), 1))
                step = 6
                xx = hr.left() - hr.height()
                while xx < hr.right():
                    p.drawLine(QPointF(xx, hr.bottom()), QPointF(xx + hr.height(), hr.top()))
                    xx += step
                p.restore()
                p.setPen(QColor("#B9C0CC"))
                p.setFont(QFont("Consolas", 8))
                fm2 = p.fontMetrics()
                hint = seg if seg else "∅"
                p.drawText(QPointF((x0 + x1) / 2 - fm2.horizontalAdvance(hint) / 2,
                                   baseline), hint)
            else:
                for g in glyphs[i]:
                    p.setFont(layout["small"] if g["font"] == "small"
                              else layout["normal"])
                    color = {"syntax": QColor("#C3CAD6"),
                             "base": QColor("#1E2430"),
                             "furi": QColor("#2F6FE0")}.get(g["style"])
                    p.setPen(color or QColor("#1E2430"))
                    y = baseline - 1 if g["font"] == "small" else baseline
                    p.drawText(QPointF(g["x"], y), g["text"])
            if i < len(self.durations):
                p.setFont(kfont)
                p.setPen(QColor("#8A94A6"))
                p.drawText(QPointF(x0 + self.PAD, rect.bottom() - 3),
                           f"k{int(self.durations[i])}")
                p.setPen(QColor("#1E2430"))

        for i in range(len(self.segments) - 1):
            sep = items[i][1] + self.GAP / 2
            active = self._hover == ("merge", i)
            if active:
                p.setPen(QPen(QColor("#DDEBFF"), 7))
                p.drawLine(QPointF(sep, rect.top() + 3), QPointF(sep, rect.bottom() - 3))
            p.setPen(QPen(QColor("#3482FF"), 1.5))
            p.drawLine(QPointF(sep, rect.top() + 3), QPointF(sep, rect.bottom() - 3))

        if self._pointer_x is not None and rect.left() <= self._pointer_x <= rect.right():
            p.setPen(QPen(QColor("#9CC4FF"), 1.4))
            p.drawLine(QPointF(self._pointer_x, rect.top() + 2),
                       QPointF(self._pointer_x, rect.bottom() - 2))

        if self._hover and self._hover[0] == "split":
            _, si, gi = self._hover
            gx = self._gap_x(si, gi)
            if gx is not None:
                pen = QPen(QColor("#9CC4FF"), 1.2, Qt.DashLine)
                p.setPen(pen)
                p.drawLine(QPointF(gx, rect.top() + 5),
                           QPointF(gx, rect.bottom() - 5))
        p.setClipping(False)
        p.end()

    def mouseMoveEvent(self, event):  # noqa: N802
        x = event.position().x()
        hover = self._hit(x)
        changed = (hover != self._hover or abs((self._pointer_x or -999) - x) > 0.5)
        self._hover = hover
        self._pointer_x = x
        self.setCursor(Qt.PointingHandCursor if hover else Qt.IBeamCursor)
        if changed:
            self.update()

    def leaveEvent(self, event):  # noqa: N802
        self._hover = None
        self._pointer_x = None
        self.setCursor(Qt.ArrowCursor)
        self.update()

    def _ensure_durations(self) -> None:
        while len(self.durations) < len(self.segments):
            self.durations.append(0)
        if len(self.durations) > len(self.segments):
            self.durations = self.durations[:len(self.segments)]

    def _insert_empty(self, index: int) -> None:
        self._ensure_durations()
        index = max(0, min(index, len(self.segments)))
        marker = ""
        if index < len(self.segments):
            marker = self._marker_prefix(self.segments[index])
        elif self.segments:
            marker = self._marker_prefix(self.segments[-1])
        self.segments.insert(index, marker)
        self.durations.insert(index, 0)
        self.setToolTip("已插入空 K，默认 0ms，可拖动前后分割线分配时长")

    def _insert_empty_gap(self, si: int, gi: int,
                          auto_hash: bool = True) -> bool:
        self._ensure_durations()
        seg = self.segments[si]
        if self._is_blank(seg) or not self._gap_allowed(seg, gi):
            return False
        left, right = self._split_segment_text(seg, gi, auto_hash=auto_hash)
        dl, dr = self._split_durations(self.durations[si], left, right)
        marker = self._marker_prefix(right)
        self.segments[si:si + 1] = [left, marker, right]
        self.durations[si:si + 1] = [dl, 0, dr]
        return True

    def _insert_empty_at_x(self, x: float) -> bool:
        items = self._compute_layout()["items"]
        if not items or not self.segments:
            return False
        si = self._segment_at(x)
        seg = self.segments[si]
        if not self._is_blank(seg):
            gap = self._nearest_gap(x, si)
            if gap is not None and self._insert_empty_gap(gap[0], gap[1]):
                return True
        center = (items[si][0] + items[si][1]) / 2
        self._insert_empty(si if x < center else si + 1)
        return True

    def _merge_or_remove(self, index: int) -> bool:
        self._ensure_durations()
        if index < 0 or index >= len(self.segments) - 1:
            return False
        a, b = self.segments[index], self.segments[index + 1]
        da, db = self.durations[index], self.durations[index + 1]
        if self._is_blank(a) and self._is_blank(b):
            text = a if a else b
        elif self._is_blank(a):
            text = b
        elif self._is_blank(b):
            text = a
        elif "|" in a and b.startswith("#|"):
            text = a + b[2:]
        else:
            text = a + b
        self.segments[index:index + 2] = [text]
        self.durations[index:index + 2] = [da + db]
        return True

    def _split_at(self, si: int, gi: int, auto_hash: bool = True) -> bool:
        self._ensure_durations()
        seg = self.segments[si]
        if self._is_blank(seg) or not self._gap_allowed(seg, gi):
            return False
        left, right = self._split_segment_text(seg, gi, auto_hash=auto_hash)
        dl, dr = self._split_durations(self.durations[si], left, right)
        self.segments[si:si + 1] = [left, right]
        self.durations[si:si + 1] = [dl, dr]
        return True

    def mousePressEvent(self, event):  # noqa: N802
        self._ensure_durations()
        x = event.position().x()
        items = self._compute_layout()["items"]
        # 边缘热区严格落在首尾段外部，避免误吞首字符或大段空白点击。
        if event.button() == Qt.LeftButton and items:
            if x < max(float(self.SIDE), items[0][0]):
                self._insert_empty(0)
                self.edited.emit()
                self.update()
                return
            if items[-1][1] + 4.0 <= x <= items[-1][1] + 24.0:
                self._insert_empty(len(self.segments))
                self.edited.emit()
                self.update()
                return

        hit = self._hit(x)
        insert_mode = (event.button() == Qt.RightButton
                       or (event.button() == Qt.LeftButton
                           and bool(event.modifiers() & Qt.ShiftModifier)))
        if insert_mode:
            changed = False
            if hit is not None and hit[0] == "merge":
                self._insert_empty(hit[1] + 1)
                changed = True
            elif hit is not None and hit[0] == "split":
                changed = self._insert_empty_gap(hit[1], hit[2])
            else:
                changed = self._insert_empty_at_x(x)
            if changed:
                self.edited.emit()
                self.update()
            return
        if event.button() != Qt.LeftButton:
            return
        changed = False
        if hit is not None and hit[0] == "merge":
            changed = self._merge_or_remove(hit[1])
        elif hit is not None and hit[0] == "split":
            auto_hash = not bool(event.modifiers() & Qt.ControlModifier)
            changed = self._split_at(hit[1], hit[2], auto_hash=auto_hash)
        if changed:
            self._hover = None
            self.setCursor(Qt.ArrowCursor)
            self.update()
            self.edited.emit()

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if event.button() != Qt.LeftButton or not self.segments:
            return
        self._ensure_durations()
        x = event.position().x()
        si = self._segment_at(x)
        seg = self.segments[si]
        if self._is_blank(seg):
            return
        gap = self._nearest_gap(x, si)
        if gap is None:
            return
        if self._insert_empty_gap(gap[0], gap[1]):
            self.setToolTip("已在字符间隙插入空 K")
            self.update()
            self.edited.emit()

    def wheelEvent(self, event):  # noqa: N802
        delta = event.angleDelta().y() or event.angleDelta().x()
        if not delta:
            return
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            bar = parent.horizontalScrollBar()
            bar.setValue(bar.value() - delta)
            event.accept()
            return
        event.ignore()

    def accept(self) -> None:
        self.committed = list(self.segments)

    def cancel(self) -> None:
        self.segments = list(self.committed)
        self.update()


class RealPreview(QWidget):
    """单句高清 Ruby 预览：{\\k} 扫字 + 自动横向滚动居中当前音节。"""

    def __init__(self):
        super().__init__()
        self._groups: list[dict] = []
        self._line_start = 0
        self._pos = 0
        self._total_width = 0.0
        self._scroll = 0.0
        self._scroll_target = 0.0
        self._block_h = 0.0
        self._layout_dirty = True
        self._font_key: tuple[str, bool, bool] | None = None
        try:
            self._furigana_offset = int(
                settings.load_template_defaults().get("furigana_offset", 18))
        except Exception:  # noqa: BLE001
            self._furigana_offset = 18
        self.body_font = QFont("Microsoft YaHei UI")
        self.body_font.setPointSize(20)
        self.body_font.setWeight(QFont.Medium)
        self.ruby_font = QFont("Microsoft YaHei UI")
        self.ruby_font.setPointSize(11)
        self.ruby_font.setWeight(QFont.Normal)
        self.setMinimumHeight(0)
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(16)
        self._scroll_timer.timeout.connect(self._tick_scroll)

    def set_font_name(self, font_name: str, bold: bool = False,
                      italic: bool = False) -> None:
        key = (str(font_name or "").strip(), bool(bold), bool(italic))
        if key == self._font_key:
            return
        self._font_key = key
        fallback = QFont("Microsoft YaHei UI")
        body = ass_font_base(key[0], fallback)
        body.setPointSize(20)
        if not body.styleName():
            body.setWeight(QFont.Bold if key[1] else QFont.Medium)
        body.setItalic(key[2])

        ruby = ass_font_base(key[0], fallback)
        ruby.setPointSize(11)
        if not ruby.styleName():
            ruby.setWeight(QFont.Normal)
        ruby.setItalic(key[2])

        self.body_font = body
        self.ruby_font = ruby
        self._layout_dirty = True
        self._layout()
        self._update_scroll_target(reset=True)
        self.update()

    def set_line(self, units: list[dict], start_ms: int,
                 pos_ms: int | None = None) -> None:
        groups: list[dict] = []
        elapsed_cs = 0
        for unit in units or []:
            base = str(unit.get("base", ""))
            furi = str(unit.get("furi", ""))
            dur = max(0, int(unit.get("dur", 0)))
            if base == "#":
                if groups and groups[-1]["kind"] == "ruby" and furi:
                    groups[-1]["parts"].append({"text": furi, "dur": dur,
                                                "start": groups[-1]["dur"]})
                    groups[-1]["dur"] += dur
                elapsed_cs += dur
                continue
            if not base and not furi:
                elapsed_cs += dur
                continue
            if furi:
                groups.append({"kind": "ruby", "base": base,
                               "parts": [{"text": furi, "dur": dur, "start": 0}],
                               "dur": dur, "start": elapsed_cs * 10,
                               "width": 0.0, "x": 0.0})
            else:
                groups.append({"kind": "plain", "text": base, "dur": dur,
                               "start": elapsed_cs * 10,
                               "width": 0.0, "x": 0.0})
            elapsed_cs += dur
        self._groups = groups
        self._line_start = int(start_ms)
        self._pos = int(start_ms if pos_ms is None else pos_ms)
        self._layout_dirty = True
        self._layout()
        self._update_scroll_target(reset=True)
        self.update()

    def set_position(self, pos_ms: int) -> None:
        self._pos = int(pos_ms)
        self._update_scroll_target()
        self.update()

    def set_furigana_offset(self, offset: int) -> None:
        offset = max(-30, min(40, int(offset)))
        if offset == self._furigana_offset:
            return
        self._furigana_offset = offset
        self._layout_dirty = True
        self._layout()
        self.update()

    def _ruby_gap(self) -> float:
        body_h = max(16, QFontMetrics(self.body_font).height())
        ruby_h = max(11, QFontMetrics(self.ruby_font).height())
        return settings.furigana_gap_px(body_h, ruby_h, self._furigana_offset)

    def _layout(self) -> None:
        body_fm = QFontMetrics(self.body_font)
        ruby_fm = QFontMetrics(self.ruby_font)
        self._body_fm = body_fm
        self._ruby_fm = ruby_fm
        self._body_h = max(16, body_fm.height())
        self._ruby_h = max(11, ruby_fm.height())
        gap = self._ruby_gap()
        self._block_h = max(float(self._body_h), self._ruby_h + gap + self._body_h)
        x = 8.0
        for group in self._groups:
            if group["kind"] == "plain":
                group["width"] = float(body_fm.horizontalAdvance(group["text"]))
            else:
                base_w = body_fm.horizontalAdvance(group["base"])
                ruby_w = sum(ruby_fm.horizontalAdvance(pt["text"])
                             for pt in group["parts"])
                group["width"] = float(max(base_w, ruby_w))
            group["x"] = x
            x += group["width"]
        self._total_width = x + 8.0
        self._layout_dirty = False

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._layout_dirty = True
        self._layout()
        self._update_scroll_target(reset=True)
        self.update()

    def sizeHint(self):  # noqa: N802
        return QSize(max(120, int(self._total_width)), 150)

    def _viewport(self) -> float:
        return max(80.0, self.width() - 16.0)

    def _update_scroll_target(self, reset: bool = False) -> None:
        if self._layout_dirty:
            self._layout()
        view = self._viewport()
        if self._total_width <= view:
            target = 0.0
        else:
            elapsed = self._pos - self._line_start
            center = 8.0
            if self._groups:
                center = self._groups[-1]["x"] + self._groups[-1]["width"] / 2
                if elapsed <= 0:
                    center = self._groups[0]["x"] + self._groups[0]["width"] / 2
                else:
                    for group in self._groups:
                        g_start = group["start"]
                        if g_start <= elapsed < g_start + max(0, group["dur"]) * 10:
                            center = group["x"] + group["width"] / 2
                            if group["kind"] == "ruby":
                                ruby_w = sum(self._ruby_fm.horizontalAdvance(pt["text"])
                                             for pt in group["parts"])
                                rx = group["x"] + (group["width"] - ruby_w) / 2
                                for part in group["parts"]:
                                    p_start = g_start + part["start"] * 10
                                    pw = self._ruby_fm.horizontalAdvance(part["text"])
                                    if p_start <= elapsed < p_start + max(0, part["dur"]) * 10:
                                        center = rx + pw / 2
                                        break
                                    rx += pw
                            break
            target = center - view / 2
            target = max(0.0, min(target, self._total_width - view))
        self._scroll_target = target
        if reset:
            self._scroll = target
            self._scroll_timer.stop()
        elif abs(self._scroll_target - self._scroll) > 0.4:
            if not self._scroll_timer.isActive():
                self._scroll_timer.start()

    def _tick_scroll(self) -> None:
        diff = self._scroll_target - self._scroll
        if abs(diff) < 0.4:
            self._scroll = self._scroll_target
            self._scroll_timer.stop()
        else:
            self._scroll += diff * 0.25
        self.update()

    def _sung_color(self) -> QColor:
        return QColor(C["accent"])

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor("#E6E9EF"), 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(rect, 12, 12)
        if not self._groups:
            p.end()
            return
        if self._layout_dirty:
            self._layout()

        content_clip = QPainterPath()
        content_clip.addRoundedRect(rect.adjusted(3, 2, -3, -2), 10, 10)
        p.save()
        p.setClipPath(content_clip)

        body_fm = self._body_fm
        ruby_fm = self._ruby_fm
        view = rect.width() - 8
        content_w = self._total_width
        start_x = (rect.left() + (view - content_w) / 2
                   if content_w <= view else rect.left() + 4 - self._scroll)
        top = rect.center().y() - self._block_h / 2
        body_baseline = top + self._ruby_h + self._ruby_gap() + body_fm.ascent()
        ruby_baseline = top + ruby_fm.ascent()
        unsung = QColor("#9CA3AF")
        sung = self._sung_color()
        elapsed = float(self._pos - self._line_start)

        def draw_texts(color: QColor) -> None:
            for group in self._groups:
                x = start_x + group["x"]
                if group["kind"] == "plain":
                    p.setFont(self.body_font)
                    p.setPen(color)
                    p.drawText(QPointF(x, body_baseline), group["text"])
                else:
                    base_w = body_fm.horizontalAdvance(group["base"])
                    base_x = x + (group["width"] - base_w) / 2
                    p.setFont(self.body_font)
                    p.setPen(color)
                    p.drawText(QPointF(base_x, body_baseline), group["base"])
                    ruby_w = sum(ruby_fm.horizontalAdvance(pt["text"])
                                 for pt in group["parts"])
                    rx = x + (group["width"] - ruby_w) / 2
                    p.setFont(self.ruby_font)
                    p.setPen(color)
                    for part in group["parts"]:
                        p.drawText(QPointF(rx, ruby_baseline), part["text"])
                        rx += ruby_fm.horizontalAdvance(part["text"])

        draw_texts(unsung)
        p.setFont(self.body_font)
        for group in self._groups:
            x = start_x + group["x"]
            g_elapsed = elapsed - group["start"]
            if g_elapsed <= 0:
                continue
            p.save()
            p.setPen(sung)
            if group["kind"] == "plain":
                p.setFont(self.body_font)
                w = group["width"]
                frac = 1.0 if group["dur"] <= 0 else min(1.0, g_elapsed / (group["dur"] * 10))
                p.setClipRect(QRectF(x, top - 4, w * frac + 1, self._block_h + 8),
                              Qt.IntersectClip)
                p.drawText(QPointF(x, body_baseline), group["text"])
                p.restore()
                continue
            base_w = body_fm.horizontalAdvance(group["base"])
            base_x = x + (group["width"] - base_w) / 2
            frac = 1.0 if group["dur"] <= 0 else min(1.0, g_elapsed / (group["dur"] * 10))
            p.save()
            p.setClipRect(QRectF(base_x, top - 4, base_w * frac + 1, self._block_h + 8),
                          Qt.IntersectClip)
            p.drawText(QPointF(base_x, body_baseline), group["base"])
            p.restore()
            p.setFont(self.ruby_font)
            ruby_w = sum(ruby_fm.horizontalAdvance(pt["text"])
                         for pt in group["parts"])
            rx = x + (group["width"] - ruby_w) / 2
            for part in group["parts"]:
                part_start = g_elapsed - part["start"] * 10
                part_dur = max(0, part["dur"]) * 10
                pw = ruby_fm.horizontalAdvance(part["text"])
                if part_start > 0:
                    pf = 1.0 if part_dur <= 0 else min(1.0, part_start / part_dur)
                    p.save()
                    p.setClipRect(QRectF(rx, top - 4, pw * pf + 1, self._ruby_h + 8),
                                  Qt.IntersectClip)
                    p.drawText(QPointF(rx, ruby_baseline), part["text"])
                    p.restore()
                rx += pw
            p.restore()
        p.restore()
        p.end()


class KaraokeHighlighter(QSyntaxHighlighter):
    """当前行完整 k 文本高亮：{\\kX}、注音、|、# 用不同底色/颜色。"""

    def __init__(self, document):
        super().__init__(document)
        self.fmt_tag = QTextCharFormat()
        self.fmt_tag.setBackground(QColor("#EEF4FF"))
        self.fmt_tag.setForeground(QColor("#1F4FA8"))

        self.fmt_k = QTextCharFormat()
        self.fmt_k.setBackground(QColor("#E9F8ED"))
        self.fmt_k.setForeground(QColor("#157A37"))

        self.fmt_num = QTextCharFormat()
        self.fmt_num.setForeground(QColor("#B45309"))
        self.fmt_num.setFontWeight(QFont.Bold)

        self.fmt_pipe = QTextCharFormat()
        self.fmt_pipe.setForeground(QColor("#D81B60"))

        self.fmt_hash = QTextCharFormat()
        self.fmt_hash.setForeground(QColor("#E65100"))

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        for match in re.finditer(r"\{[^{}]*\}", text):
            start, end = match.span()
            body = match.group(0)
            has_k = bool(re.search(r"\\[kK](?:[fo]?)\d+", body))
            self.setFormat(start, end - start,
                           self.fmt_k if has_k else self.fmt_tag)
            for inner in re.finditer(r"\\[kK](?:[fo]?)(\d+)", body):
                self.setFormat(start + inner.start(1), len(inner.group(1)),
                               self.fmt_num)
        for match in re.finditer(r"\|", text):
            self.setFormat(match.start(), 1, self.fmt_pipe)
        for match in re.finditer(r"#", text):
            self.setFormat(match.start(), 1, self.fmt_hash)

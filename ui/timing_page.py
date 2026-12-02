"""③ 编辑时轴页面（布局预渲染 v2）。

只处理原词时轴：逐音（假名）打轴，不套模板、不显示 K1/K2、不显示双层交错/Intro。
本版仍为静态版式 + 假数据，用来确认布局与分区。
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QPainter,
                           QPainterPath, QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import (
    QAbstractButton, QCheckBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QPlainTextEdit, QScrollArea, QSizePolicy, QSlider, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.assfile import parse_karaoke

from . import icons
from .theme import C
from .widgets import Card, Chip, Segmented, button

SAMPLE_KARAOKE = (
    r"{\k151}{\k20}{\k21}綺麗事|<き{\k22}#|れ{\k12}#|い{\k13}#|ご{\k20}#|と{\k7}、"
    r"{\k8}絵空事|<え{\k16}#|そ{\k14}#|ら{\k16}#|ご{\k17}#|と{\k19}で{\k33}も"
    r"{\k31}な{\k11}い{\k473}{\k20}"
)

SAMPLE_LINES = [
    ("01", "0:00:04.00", "0:00:07.00", "今、雨　降る、止む"),
    ("02", "0:00:08.00", "0:00:11.00", "朝、夜　手を、手に"),
    ("03", "0:00:12.00", "0:00:14.60", "綺麗事、絵空事でもない"),
    ("04", "0:00:16.00", "0:00:19.00", "愛している、と"),
    ("05", "0:00:20.00", "0:00:23.00", "雨の夜に映る君が"),
    ("06", "0:00:24.00", "0:00:27.00", "何を見ていたか分からない"),
    ("07", "0:00:28.00", "0:00:31.00", "でもね　その瞳に映る"),
    ("08", "0:00:32.00", "0:00:35.00", "君は笑ってた"),
]

SAMPLE_UNITS = [("君", "きみ"), ("に", ""), ("届", "とど"), ("け", "")]


class ToolIconButton(QAbstractButton):
    """自绘的音频工具栏图标按钮（复刻 Aegisub 那排图标的风格）。"""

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

    # ---------------------------------------------------------- 绘制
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
        # 复刻里把 [ / ] 改成竖线 |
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
            # Aegisub：播放所选之前 / 末尾 500ms → 箭头指向选区边界
            self._arrow(p, cx - 7, cx + 1, cy, red)
            self._bracket(p, cx + 5, cy, blue, left=True)
        elif self.kind in ("w", "e"):
            # Aegisub：播放所选之后 / 开头 500ms → 从边界向区间外/内播放
            self._bracket(p, cx - 5, cy, blue, left=True)
            self._arrow(p, cx - 2, cx + 7, cy, red)
        elif self.kind == "to_end":
            # Aegisub：从选区起始播放到音频结束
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
            # Miuix 线性图标：[ 逆时针转 90° 的 U 形锁扣。
            # 先按 4× 分辨率画到透明 QPixmap 再缩放绘制，避免小尺寸出现锯齿。
            color = "#3482FF" if self.isChecked() else "#7C8492"
            icon_w, icon_h = 22, 18
            scale = 4
            pm = QPixmap(icon_w * scale, icon_h * scale)
            pm.setDevicePixelRatio(scale)
            pm.fill(Qt.transparent)
            ip = QPainter(pm)
            ip.setRenderHint(QPainter.Antialiasing)
            icons.paint_icon(ip, "link", QRectF(0, 0, icon_w, icon_h),
                             color, 1.5)
            ip.end()
            p.drawPixmap(QPointF(cx - icon_w / 2.0, cy - icon_h / 2.0), pm)
        elif self.kind == "loop":
            # Miuix 细线循环箭头：上下两段圆弧 + 两个小箭头
            color = blue if self.isChecked() else black
            pen = QPen(color, 1.7)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            r = QRectF(cx - 6, cy - 6, 12, 12)
            p.drawArc(r, 35 * 16, 110 * 16)
            p.drawArc(r, 215 * 16, 110 * 16)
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
        else:  # 方向键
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


class WaveformPreview(QFrame):
    """波形 + 音节文字：普通音文字悬空居中在波形上方；
    带注音的段（base|furi + #|furi…）注音在上、原文在下，内部切分线更短。"""

    def __init__(self):
        super().__init__()
        self.setObjectName("WaveformPreview")
        self.setMinimumHeight(180)
        self.syllables: list[dict] = []
        self.karaoke_mode = True
        self.view_start_ms = 0
        self.view_end_ms = 30000
        self.line_start_ratio = 0.18
        self.line_end_ratio = 0.62
        self.playhead_ratio = 0.34

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        outer = QRectF(self.rect()).adjusted(10, 6, -8, -16)
        p.fillRect(outer, QColor("#FFFFFF"))
        wave = outer.adjusted(0, 22, 0, -24)

        # 秒刻度（按当前缩放窗口）
        painter_pen = QPen(QColor("#EDEFF3"), 1)
        p.setPen(painter_pen)
        view_span = max(1, self.view_end_ms - self.view_start_ms)
        tick_ms = 1000
        first = (self.view_start_ms // tick_ms) * tick_ms
        t = first
        while t <= self.view_end_ms:
            ratio = (t - self.view_start_ms) / view_span
            if 0.0 <= ratio <= 1.0:
                x = wave.left() + wave.width() * ratio
                p.drawLine(int(x), int(wave.top()), int(x), int(wave.bottom()))
                if t % 5000 == 0:
                    p.setPen(QPen(QColor("#DDE1E8"), 1, Qt.DashLine))
                    p.drawLine(int(x), int(wave.top()), int(x), int(wave.bottom()))
                    p.setPen(QColor("#9AA1AC"))
                    p.drawText(int(x) + 3, int(outer.bottom()) + 12, f"{t // 1000}s")
                    p.setPen(painter_pen)
            t += tick_ms

        # 假波形
        mid = wave.center().y()
        p.setPen(QPen(QColor("#B9C2D0"), 1))
        bars = int(wave.width() / 3)
        for i in range(bars):
            x = wave.left() + i * 3
            t = i / max(1, bars)
            amp = abs(math.sin(t * 47) * 0.6 + math.sin(t * 13.7) * 0.35) * 0.9
            amp *= 0.25 + 0.75 * abs(math.sin(t * 3.1))
            h = amp * wave.height() * 0.42
            p.drawLine(int(x), int(mid - h), int(x), int(mid + h))

        # 选区
        sel_left = wave.left() + wave.width() * self.line_start_ratio
        sel_right = wave.left() + wave.width() * self.line_end_ratio
        p.fillRect(QRectF(sel_left, wave.top(), sel_right - sel_left,
                          wave.height()), QColor(52, 130, 255, 28))
        p.setPen(QPen(QColor("#3482FF"), 1.5))
        p.drawLine(int(sel_left), int(wave.top()), int(sel_left), int(wave.bottom()))
        p.drawLine(int(sel_right), int(wave.top()), int(sel_right), int(wave.bottom()))

        if self.karaoke_mode:
            self._paint_syllables(p, wave)

        x = wave.left() + wave.width() * self.playhead_ratio
        p.setPen(QPen(QColor("#FF5A5F"), 2))
        p.drawLine(int(x), int(wave.top()), int(x), int(wave.bottom()))
        p.setBrush(QColor("#FF5A5F"))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(x - 3, wave.top() - 2, 6, 6))
        p.end()

    def _paint_syllables(self, p, wave):  # noqa: N802
        syls = self.syllables
        if not syls:
            return
        font = QFont("Microsoft YaHei UI")
        font.setPointSize(7)
        p.setFont(font)
        fm = p.fontMetrics()
        durs = [max(1, int(syl.get("dur", 1))) for syl in syls]
        starts: list[int] = []
        acc = 0
        for dur in durs:
            starts.append(acc)
            acc += dur
        total = max(1, acc)
        xs = wave.left() + wave.width() * self.line_start_ratio
        xe = wave.left() + wave.width() * self.line_end_ratio
        span = xe - xs

        def x_at(value: float) -> float:
            return xs + span * (value / total)

        def full_line(x: float) -> None:
            p.setPen(QPen(QColor("#6C8FE0"), 1))
            p.drawLine(int(x), int(wave.top() - 4), int(x), int(wave.bottom() + 4))

        def short_line(x: float) -> None:
            # 内部分割线只占中段，给上下悬浮文字让位
            y0 = wave.top() + wave.height() * 0.30
            y1 = wave.bottom() - wave.height() * 0.30
            p.setPen(QPen(QColor("#9CC4FF"), 1))
            p.drawLine(int(x), int(y0), int(x), int(y1))

        def draw_halo(text: str, cx: float, baseline: float, color: QColor) -> None:
            # 白色柔光描边，避免叠在波形上看不清
            p.setPen(QColor(255, 255, 255, 215))
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                p.drawText(QPointF(cx - fm.horizontalAdvance(text) / 2 + dx,
                                   baseline + dy), text)
            p.setPen(color)
            p.drawText(QPointF(cx - fm.horizontalAdvance(text) / 2, baseline), text)

        # 文字悬浮在波形内部：上排贴顶、下排贴底
        text_y = wave.top() + 7 + fm.ascent()
        base_y = wave.bottom() - 6
        i = 0
        n = len(syls)
        while i < n:
            raw = syls[i].get("text", "")
            if not raw:
                i += 1
                continue
            base, sep, furi = raw.partition("|")
            furi = furi.lstrip("<")

            if base != "#" and sep:
                # 汉字组：base|<kana + #|<kana... 合并为一组
                j = i
                parts: list[str] = []
                while j < n:
                    text_j = syls[j].get("text", "")
                    if j > i and not text_j.startswith("#"):
                        break
                    b, sp, fu = text_j.partition("|")
                    parts.append((fu.lstrip("<") if sp else b))
                    j += 1
                group_start = starts[i]
                group_end = starts[j - 1] + durs[j - 1]
                full_line(x_at(group_start))
                full_line(x_at(group_end))
                for k in range(i, j):
                    kx0 = x_at(starts[k])
                    kx1 = x_at(starts[k] + durs[k])
                    kana = parts[k - i]
                    draw_halo(kana, (kx0 + kx1) / 2, text_y, QColor("#2F5FB3"))
                    if k > i:
                        short_line(x_at(starts[k]))
                center = (x_at(group_start) + x_at(group_end)) / 2
                draw_halo(base, center, base_y, QColor("#1E2430"))
                i = j
                continue

            if base == "#":
                kx0 = x_at(starts[i])
                kx1 = x_at(starts[i] + durs[i])
                draw_halo(furi, (kx0 + kx1) / 2, text_y, QColor("#2F5FB3"))
                short_line(kx0)
                i += 1
                continue

            # 普通音节
            kx0 = x_at(starts[i])
            kx1 = x_at(starts[i] + durs[i])
            full_line(kx0)
            draw_halo(base, (kx0 + kx1) / 2, text_y, QColor("#2F5FB3"))
            i += 1
        full_line(x_at(total))


class RubyPreview(QWidget):
    """渲染预览：黑底 + 假名注在对应文本上方 + 卡拉OK进度着色。"""

    TOKENS = [
        ("綺麗事", "きれいごと"), ("、", ""),
        ("絵空事", "えそらごと"), ("でも", ""), ("ない", ""),
    ]

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(78)

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor("#E6E9EF"), 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(rect, 12, 12)

        # 自动缩字号，保证整行不超过预览宽度
        content_width = rect.width() - 24
        chosen = None
        for pt in range(18, 9, -1):
            base_font = QFont("Microsoft YaHei UI")
            base_font.setPointSize(pt)
            base_font.setBold(True)
            furi_font = QFont("Microsoft YaHei UI")
            furi_font.setPointSize(max(7, int(pt * 0.45)))
            p.setFont(base_font)
            fm_base = p.fontMetrics()
            p.setFont(furi_font)
            fm_furi = p.fontMetrics()
            cells = []
            for base, furi in self.TOKENS:
                w = max(fm_base.horizontalAdvance(base),
                        fm_furi.horizontalAdvance(furi))
                cells.append((base, furi, w + 7))
            total = sum(c[2] for c in cells)
            chosen = (pt, base_font, furi_font, fm_base, fm_furi, cells, total)
            if total <= content_width:
                break
        _, base_font, furi_font, fm_base, fm_furi, cells, total = chosen
        content = rect.adjusted(8, 1, -8, -1)
        x = content.center().x() - total / 2
        baseline = content.center().y() + fm_base.ascent() / 2 + 2
        progress_x = content.left() + content.width() * 0.56

        def draw_texts(color_base, color_furi):
            nonlocal_x = x
            for base, furi, width in cells:
                cx = nonlocal_x + width / 2
                if furi:
                    p.setFont(furi_font)
                    p.setPen(color_furi)
                    p.drawText(QPointF(cx - fm_furi.horizontalAdvance(furi) / 2,
                                       baseline - fm_base.ascent() - 3), furi)
                p.setFont(base_font)
                p.setPen(color_base)
                p.drawText(QPointF(cx - fm_base.horizontalAdvance(base) / 2,
                                   baseline), base)
                nonlocal_x += width

        draw_texts(QColor("#8A909B"), QColor("#A6ABB5"))
        p.setClipRect(QRectF(content.left(), content.top(),
                             progress_x - content.left(), content.height()))
        draw_texts(QColor("#3482FF"), QColor("#66A6FF"))
        p.setClipping(False)
        p.end()


class SplitActionButton(QAbstractButton):
    """切分条的取消/确认按钮（红/绿语义色，Miuix 圆角底）。"""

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


class KaraokeSplitBar(QWidget):
    """Aegisub 式单行切分条：注音文本 + 空K（无文本音节）。"""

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

    # ---------------------------------------------------------- 几何 / 统一布局
    def _make_fonts(self):
        normal = QFont(self.font())
        small = QFont(normal)
        small.setPointSizeF(max(6.5, normal.pointSizeF() * 0.68))
        small.setBold(False)
        return normal, small

    @classmethod
    def _gap_allowed(cls, seg: str, gi: int) -> bool:
        """gi 是 seg[:gi] / seg[gi:] 的切分索引。

        #| 是原子标记：不能切在 # 与 | 之间，也不能紧贴 #| 之后切开。
        真正的 x 坐标由 _compute_layout() 用实际绘制字体计算。
        """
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
            if pos < gi < pos + 2:      # # 和 | 之间
                return False
            if gi == pos + 2:           # 紧贴 #| 之后，左段会留下不完整标记
                return False
            pos += 2
        # 不让 base|furi 的 | 落在左段尾或右段头
        if seg[gi] == "|" or seg[gi - 1] == "|":
            return False
        return True

    def _segment_glyphs(self, seg: str, normal: QFont, small: QFont):
        """逐字生成绘制 token；advance 就是实际绘制宽度。"""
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
            add("#|", "syntax", 0, 2, "small", nf if False else sf)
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
        """唯一布局来源：绘制、悬停、点击、双击都使用这里的精确 x。"""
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

    # ---------------------------------------------------------- 绘制
    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor("#E6E9EF"), 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(rect, 6, 6)
        p.setClipping(True)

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
                p.fillRect(hr, QColor("#F4F6FA"))
                p.setPen(QPen(QColor("#DCE2EC"), 1))
                step = 6
                xx = hr.left() - hr.height()
                while xx < hr.right():
                    p.drawLine(QPointF(xx, hr.bottom()), QPointF(xx + hr.height(), hr.top()))
                    xx += step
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

        # 段间蓝线 + 合并悬停高亮
        for i in range(len(self.segments) - 1):
            sep = items[i][1] + self.GAP / 2
            active = self._hover == ("merge", i)
            if active:
                p.setPen(QPen(QColor("#DDEBFF"), 7))
                p.drawLine(QPointF(sep, rect.top() + 3), QPointF(sep, rect.bottom() - 3))
            p.setPen(QPen(QColor("#3482FF"), 1.5))
            p.drawLine(QPointF(sep, rect.top() + 3), QPointF(sep, rect.bottom() - 3))

        # 跟随指针的竖线
        if self._pointer_x is not None and rect.left() <= self._pointer_x <= rect.right():
            p.setPen(QPen(QColor("#9CC4FF"), 1.4))
            p.drawLine(QPointF(self._pointer_x, rect.top() + 2),
                       QPointF(self._pointer_x, rect.bottom() - 2))

        # 段内合法切分点预览线：x 直接来自统一布局缓存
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

    # ---------------------------------------------------------- 交互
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
        self.setToolTip("已插入空 K（默认 0ms），可拖动前后分割线分配时长")

    def _insert_empty_gap(self, si: int, gi: int) -> None:
        self._ensure_durations()
        seg = self.segments[si]
        if self._is_blank(seg) or not self._gap_allowed(seg, gi):
            return
        left, right = seg[:gi], seg[gi:]
        total = max(0, self.durations[si])
        if total and left and right:
            dl = max(1, round(total * len(left) / max(1, len(left) + len(right))))
            dr = max(0, total - dl)
        else:
            dl, dr = total, 0
        marker = self._marker_prefix(right)
        self.segments[si:si + 1] = [left, marker, right]
        self.durations[si:si + 1] = [dl, 0, dr]

    def _insert_empty_at_x(self, x: float) -> None:
        items = self._compute_layout()["items"]
        si = self._segment_at(x)
        seg = self.segments[si]
        if not self._is_blank(seg):
            gap = self._nearest_gap(x, si)
            if gap is not None:
                self._insert_empty_gap(gap[0], gap[1])
                return
        center = (items[si][0] + items[si][1]) / 2
        self._insert_empty(si if x < center else si + 1)

    def _merge_or_remove(self, index: int) -> None:
        self._ensure_durations()
        if index < 0 or index >= len(self.segments) - 1:
            return
        a, b = self.segments[index], self.segments[index + 1]
        da, db = self.durations[index], self.durations[index + 1]
        if self._is_blank(a) or self._is_blank(b):
            text = a or b
            self.segments[index:index + 2] = [text]
            self.durations[index:index + 2] = [da + db]
        else:
            self.segments[index:index + 2] = [a + b]
            self.durations[index:index + 2] = [da + db]

    def _split_at(self, si: int, gi: int) -> None:
        self._ensure_durations()
        seg = self.segments[si]
        if self._is_blank(seg) or not self._gap_allowed(seg, gi):
            return
        left, right = seg[:gi], seg[gi:]
        total = max(0, self.durations[si])
        if total and left and right:
            dl = max(1, round(total * len(left) / max(1, len(left) + len(right))))
            dr = max(0, total - dl)
        else:
            dl, dr = total, 0
        self.segments[si:si + 1] = [left, right]
        self.durations[si:si + 1] = [dl, dr]

    def mousePressEvent(self, event):  # noqa: N802
        self._ensure_durations()
        x = event.position().x()
        # 首尾边缘热区：插入前置 / 后置空 K
        if event.button() == Qt.LeftButton and x <= self.SIDE + 10 and self.segments:
            self._insert_empty(0)
            self.edited.emit()
            self.update()
            return
        if event.button() == Qt.LeftButton and x >= self.width() - self.SIDE - 10 and self.segments:
            self._insert_empty(len(self.segments))
            self.edited.emit()
            self.update()
            return
        hit = self._hit(x)
        # 右键 / Shift+左键：在蓝线上插入空 K
        insert_mode = (event.button() == Qt.RightButton
                       or (event.button() == Qt.LeftButton
                           and event.modifiers() & Qt.ShiftModifier))
        if insert_mode:
            if hit is not None and hit[0] == "merge":
                self._insert_empty(hit[1] + 1)
            elif hit is not None and hit[0] == "split":
                self._insert_empty_gap(hit[1], hit[2])
            else:
                self._insert_empty_at_x(x)
            self.edited.emit()
            self.update()
            return
        if event.button() != Qt.LeftButton:
            return
        if hit is not None and hit[0] == "merge":
            self._merge_or_remove(hit[1])
        elif hit is not None and hit[0] == "split":
            self._split_at(hit[1], hit[2])
        # 其余位置单击不动作；双击插入空 K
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
        best_gap = gap[1]
        left, right = seg[:best_gap], seg[best_gap:]
        total = max(0, self.durations[si])
        if total and left and right:
            dl = max(1, round(total * len(left) / max(1, len(left) + len(right))))
            dr = max(0, total - dl)
        else:
            dl, dr = total, 0
        marker = self._marker_prefix(right)
        self.segments[si:si + 1] = [left, marker, right]
        self.durations[si:si + 1] = [dl, 0, dr]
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


class TimingPage(QWidget):
    """③ 编辑时轴：布局占位版 v2。"""

    nextRequested = Signal()

    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # ---------------- 标题
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(4)
        title = QLabel("③ 编辑时轴")
        title.setObjectName("H1")
        desc = QLabel("只处理原词时轴：逐音（假名）打轴，不套模板、不显示 K1/K2 与双层交错。")
        desc.setObjectName("Desc")
        desc.setWordWrap(True)
        col.addWidget(title)
        col.addWidget(desc)
        head.addLayout(col, 1)
        head.addWidget(Chip("未开始", "normal"), 0, Qt.AlignTop)
        root.addLayout(head)

        # ---------------- 页签 + karaoke 模式
        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(8)
        track = QFrame()
        track.setObjectName("TabTrack")
        tab_lay = QHBoxLayout(track)
        tab_lay.setContentsMargins(4, 4, 4, 4)
        tab_lay.setSpacing(4)
        self.page_seg = Segmented(["主词", "对唱", "和声"], "主词")
        tab_lay.addWidget(self.page_seg)
        tabs_row.addWidget(track)
        tabs_row.addStretch(1)
        self.mode_seg = Segmented(["行模式", "Karaoke"], "Karaoke")
        self.mode_seg.changed.connect(self._on_mode_changed)
        tabs_row.addWidget(self.mode_seg)
        root.addLayout(tabs_row)

        # ---------------- 波形 + 垂直缩放 / 音量 + 走带
        wave_card = Card("波形")
        wave_card.v.setContentsMargins(16, 8, 16, 8)
        wave_card.v.setSpacing(6)

        wave_row = QHBoxLayout()
        wave_row.setSpacing(6)
        self.wave = WaveformPreview()
        self.wave.setMinimumHeight(150)
        wave_row.addWidget(self.wave, 1)
        slider_col = QVBoxLayout()
        slider_col.setSpacing(3)
        slider_row = QHBoxLayout()
        slider_row.setSpacing(2)

        slider_qss = (
            "QSlider { background: transparent; }"
            "QSlider::groove:vertical { width: 3px; background: #DDE2EA;"
            " border-radius: 1px; }"
            "QSlider::sub-page:vertical, QSlider::add-page:vertical"
            " { background: transparent; }"
            "QSlider::handle:vertical { width: 20px; height: 5px;"
            " margin: 0 -9px; background: #3482FF; border-radius: 2px; }"
            "QSlider::handle:vertical:hover { background: #2F6FE0; }")

        def vslider(value, tip):
            sl = QSlider(Qt.Vertical)
            sl.setFixedWidth(22)
            sl.setRange(0, 100)
            sl.setValue(value)
            sl.setToolTip(tip)
            sl.setStyleSheet(slider_qss)
            return sl

        self.hzoom_slider = vslider(45, "水平缩放")
        self.vzoom_slider = vslider(60, "垂直缩放（波形高度）")
        self.volume_slider = vslider(80, "音量")
        for sl in (self.hzoom_slider, self.vzoom_slider, self.volume_slider):
            slider_row.addWidget(sl)
        slider_col.addLayout(slider_row)

        under_row = QHBoxLayout()
        under_row.setSpacing(2)
        under_row.addSpacing(24)  # 对齐到第二根（垂直缩放）下方
        self.link_button = ToolIconButton("link", "绑定垂直缩放与音量")
        self.link_button.setCheckable(True)
        self.link_button.setFixedSize(42, 20)
        self.link_button.toggled.connect(self._sync_vzoom_volume)
        under_row.addWidget(self.link_button)
        under_row.addStretch(1)
        slider_col.addLayout(under_row)
        wave_row.addLayout(slider_col)
        wave_card.v.addLayout(wave_row, 1)

        # 第一行：播放
        def icon_btn(kind, tip):
            return ToolIconButton(kind, tip)

        def sep():
            line = QFrame()
            line.setFixedSize(1, 18)
            line.setStyleSheet("background:#E6E9EF; border:none;")
            return line

        play_row = QHBoxLayout()
        play_row.setSpacing(4)
        play_row.addWidget(icon_btn("scroll_left", "左滚（A）"))
        play_row.addWidget(icon_btn("scroll_right", "右滚（F）"))
        play_row.addWidget(sep())
        self.btn_play_sel = icon_btn("play", "播放选区（S）")
        self.btn_stop = icon_btn("stop", "停止")
        play_row.addWidget(self.btn_play_sel)
        play_row.addWidget(self.btn_stop)
        for kind, tip in (("q", "播放起点前 0.5s（Q）"),
                          ("w", "播放起点后 0.5s（W）"),
                          ("e", "播放终点前 0.5s（E）"),
                          ("d", "播放终点后 0.5s（D）")):
            play_row.addWidget(icon_btn(kind, tip))
        play_row.addWidget(sep())
        play_row.addWidget(icon_btn("commit", "提交当前行（G）"))
        play_row.addWidget(icon_btn("auto", "自动提交开关"))
        play_row.addWidget(sep())
        play_row.addWidget(icon_btn("undo", "撤销（Ctrl+Z）"))
        play_row.addWidget(icon_btn("redo", "重做（Ctrl+Y）"))
        play_row.addStretch(1)
        for label in ("开始", "结束"):
            play_row.addWidget(QLabel(label))
            box = QLabel("0:00:12.00" if label == "开始" else "0:00:14.00")
            box.setFixedSize(88, 26)
            box.setAlignment(Qt.AlignCenter)
            box.setStyleSheet(
                "background:#F5F6F8; border-radius:8px; font-family:Consolas;"
                "font-size:11px; color:#1E2430;")
            play_row.addWidget(box)
        self.duration_label = QLabel("时长 2.60s")
        self.duration_label.setStyleSheet(
            "font-family: Consolas; font-size: 11.5px; color: #2A2F3A;")
        play_row.addSpacing(6)
        play_row.addWidget(self.duration_label)
        wave_card.v.addLayout(play_row)

        self.split_container = QWidget()
        split_lay = QHBoxLayout(self.split_container)
        split_lay.setContentsMargins(0, 0, 0, 0)
        split_lay.setSpacing(6)
        split_cancel = SplitActionButton("cancel", "放弃本次切分/合并")
        split_accept = SplitActionButton("accept", "应用切分/合并到波形")
        split_cancel.clicked.connect(self._cancel_split)
        split_accept.clicked.connect(self._accept_split)
        self.syllables = parse_karaoke(SAMPLE_KARAOKE)
        self.split_bar = KaraokeSplitBar([syl["text"] for syl in self.syllables])
        split_scroll = QScrollArea()
        split_scroll.setWidgetResizable(True)
        split_scroll.setFrameShape(QFrame.NoFrame)
        split_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        split_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        split_scroll.setFixedHeight(40)
        split_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        split_scroll.setWidget(self.split_bar)
        split_lay.addWidget(split_cancel)
        split_lay.addWidget(split_accept)
        split_lay.addWidget(split_scroll, 1)
        visible = [syl for syl in self.syllables if syl.get("text")]
        total_cs = sum(max(1, int(syl.get("dur", 1))) for syl in visible)
        self.wave.view_start_ms = 10000
        self.wave.view_end_ms = 16000
        line_end_ms = 12000 + total_cs * 10
        self.wave.line_start_ratio = (12000 - self.wave.view_start_ms) / 6000
        self.wave.line_end_ratio = (line_end_ms - self.wave.view_start_ms) / 6000
        self.wave.playhead_ratio = (12300 - self.wave.view_start_ms) / 6000
        self.wave.syllables = [
            dict(syl, dur=max(1, int(syl.get("dur", 1))))
            for syl in visible
        ]
        wave_card.v.addWidget(self.split_container)
        root.addWidget(wave_card, 2)

        # ---------------- 行列表（左） + 当前行（右，歌词/分段框左右对调）
        lower = QHBoxLayout()
        lower.setSpacing(8)

        list_card = Card("行列表")
        list_card.v.setContentsMargins(16, 12, 16, 12)
        list_card.v.setSpacing(8)
        table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["#", "开始", "结束", "原词"])
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setFrameShape(QFrame.NoFrame)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.verticalHeader().setDefaultSectionSize(26)
        table.horizontalHeader().setHighlightSections(False)
        table.horizontalHeader().setSectionsClickable(False)
        table.setStyleSheet(
            "QTableWidget { background: transparent; border: none;"
            " alternate-background-color: #F7F8FA; font-size: 11.5px; }"
            "QHeaderView::section { background: transparent; border: none;"
            " border-bottom: 1px solid #EDEFF3; color: #8A909B;"
            " font-size: 10.5px; padding: 3px 5px; }"
            "QTableWidget::item { padding: 1px 5px; border: none; }"
            "QTableWidget::item:selected { background: #E6F0FF; color: #1E2430; }")
        for row, (num, start, end, text) in enumerate(SAMPLE_LINES):
            table.insertRow(row)
            for col, value in enumerate((num, start, end, text)):
                cell = QTableWidgetItem(value)
                if col < 3:
                    cell.setTextAlignment(Qt.AlignCenter)
                table.setItem(row, col, cell)
        for col in range(4):
            item = table.horizontalHeaderItem(col)
            if item is not None:
                item.setTextAlignment(Qt.AlignCenter)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        for col in range(3):
            table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        table.horizontalHeader().setMinimumSectionSize(34)
        table.selectRow(2)
        table.setMinimumHeight(150)
        list_card.v.addWidget(table)

        line_card = Card()
        line_card.v.setContentsMargins(10, 10, 10, 10)
        line_card.v.setSpacing(0)
        self.line_edit = QPlainTextEdit("綺麗事、絵空事でもない")
        self.line_edit.setStyleSheet(
            "QPlainTextEdit { background:#FFFFFF; border:1px solid #E6E9EF;"
            " border-radius:10px; padding:10px; font-size:16px; color:#1E2430; }")
        self.line_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        line_card.v.addWidget(self.line_edit)

        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        self.right_col = right_col
        self.line_card_widget = line_card
        right_col.addWidget(line_card, 1)

        preview_card = Card("渲染预览")
        preview_card.setFixedHeight(178)
        preview_card.v.setContentsMargins(10, 8, 10, 10)
        self.preview_widget = RubyPreview()
        self.preview_widget.setMinimumHeight(96)
        preview_card.v.addWidget(self.preview_widget, 1)
        self.preview_card_widget = preview_card
        right_col.addWidget(preview_card, 0)

        lower.addWidget(list_card, 7)
        lower.addLayout(right_col, 3)
        root.addLayout(lower, 3)

        # ---------------- 底部
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.status_hint = QLabel("第 3 行 / 共 55 行")
        self.status_hint.setStyleSheet(f"color:{C['sub']}; font-size:11px;")
        bottom.addWidget(self.status_hint)
        bottom.addStretch(1)
        self.btn_next = button("下一步：应用模板", "Primary")
        bottom.addWidget(self.btn_next)
        root.addLayout(bottom)

    # ------------------------------------------------------------ 模式切换
    def _on_mode_changed(self, label: str) -> None:
        karaoke = label == "Karaoke"
        self.wave.karaoke_mode = karaoke
        self.wave.update()
        self.split_container.setVisible(karaoke)

    def _accept_split(self) -> None:
        self.split_bar.accept()
        syllables = []
        for segment in self.split_bar.committed:
            if not segment:
                continue
            base, sep, furi = segment.partition("|")
            syllables.append({"dur": 1, "text": segment, "base": base, "furi": furi})
        self.wave.syllables = syllables
        self.wave.update()

    def _cancel_split(self) -> None:
        self.split_bar.cancel()

    def _sync_vzoom_volume(self, enabled: bool) -> None:
        if enabled:
            self.vzoom_slider.valueChanged.connect(self.volume_slider.setValue)
            self.volume_slider.valueChanged.connect(self.vzoom_slider.setValue)
        else:
            try:
                self.vzoom_slider.valueChanged.disconnect(self.volume_slider.setValue)
                self.volume_slider.valueChanged.disconnect(self.vzoom_slider.setValue)
            except (TypeError, RuntimeError):
                pass

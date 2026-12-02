"""手绘的 Miuix / HyperOS 风格线性图标（纯矢量，不依赖图片资源）。

所有图标都在 24×24 的坐标里画，再按目标矩形缩放；线宽默认 1.7px，
圆头圆角，整体接近 HyperOS 3 的细线图标。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen

NAMES = {
    "import", "annotate", "waveform", "timing", "template", "render",
    "video", "audio", "file", "folder", "image", "source", "name", "tag",
    "refresh", "play", "export", "settings", "link",
}


def paint_icon(p: QPainter, name: str, rect: QRectF, color: str = "#5F6673",
               width: float = 1.7) -> None:
    if rect.width() <= 0 or rect.height() <= 0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    def pt(x: float, y: float) -> QPointF:
        return QPointF(rect.x() + x * rect.width() / 24.0,
                       rect.y() + y * rect.height() / 24.0)

    def line(*points: tuple[float, float]) -> None:
        path = QPainterPath(pt(*points[0]))
        for xy in points[1:]:
            path.lineTo(pt(*xy))
        p.drawPath(path)

    def circle(cx: float, cy: float, r: float, filled: bool = False) -> None:
        box = QRectF(pt(cx - r, cy - r), pt(cx + r, cy + r))
        p.setBrush(QColor(color) if filled else Qt.NoBrush)
        p.drawEllipse(box)

    def rrect(x: float, y: float, w: float, h: float, radius: float) -> None:
        r = radius * rect.width() / 24.0
        p.drawRoundedRect(QRectF(pt(x, y), pt(x + w, y + h)), r, r)

    def triangle(points: tuple[tuple[float, float], ...]) -> None:
        path = QPainterPath(pt(*points[0]))
        for xy in points[1:]:
            path.lineTo(pt(*xy))
        path.closeSubpath()
        p.setBrush(QColor(color))
        p.drawPath(path)

    if name in ("render", "video"):
        rrect(3, 5, 18, 14, 3)
        triangle(((10, 9), (10, 15), (15.5, 12)))
    elif name == "audio":
        line((7, 16), (7, 6))
        line((16, 16), (16, 4))
        line((7, 6), (16, 4))
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(pt(4.5, 15.5), pt(9.5, 20.5)))
        p.drawEllipse(QRectF(pt(13.5, 15.5), pt(18.5, 20.5)))
    elif name in ("file", "import"):
        path = QPainterPath(pt(6, 3))
        for item in (("line", (15, 3)), ("line", (20, 8)), ("line", (20, 21)),
                     ("line", (6, 21)), ("line", (6, 3))):
            path.lineTo(pt(*item[1]))
        p.drawPath(path)
        line((15, 3), (15, 8))
        line((15, 8), (20, 8))
        line((9, 13), (16, 13))
        line((9, 17), (15, 17))
        if name == "import":
            line((12, 9), (12, 18))
            line((9, 15), (12, 18), (15, 15))
    elif name == "folder":
        path = QPainterPath(pt(3, 7))
        for item in (("line", (9, 7)), ("line", (11, 9)), ("line", (21, 9)),
                     ("line", (21, 19)), ("line", (3, 19)), ("line", (3, 7))):
            path.lineTo(pt(*item[1]))
        p.drawPath(path)
    elif name == "image":
        rrect(3, 4, 18, 16, 3)
        circle(8.5, 9, 1.6, filled=True)
        line((5, 18), (10, 13), (13, 16), (16, 12), (20, 18))
    elif name == "source":
        circle(12, 12, 9)
        line((3, 12), (21, 12))
        path = QPainterPath(pt(12, 3))
        path.cubicTo(pt(17, 6), pt(17, 18), pt(12, 21))
        path.cubicTo(pt(7, 18), pt(7, 6), pt(12, 3))
        p.drawPath(path)
    elif name == "name":
        line((5, 6), (19, 6))
        line((12, 6), (12, 20))
        line((9, 20), (15, 20))
        line((5, 6), (5, 9))
        line((19, 6), (19, 9))
    elif name == "tag":
        path = QPainterPath(pt(4, 4))
        for item in (("line", (14, 4)), ("line", (20, 10)), ("line", (12, 19)),
                     ("line", (4, 11)), ("line", (4, 4))):
            path.lineTo(pt(*item[1]))
        p.drawPath(path)
        circle(8.5, 8.5, 1.3, filled=True)
    elif name == "refresh":
        path = QPainterPath(pt(19.5, 10))
        path.cubicTo(pt(18, 5.4), pt(13.4, 3), pt(8.8, 4.2))
        path.cubicTo(pt(4.2, 5.4), pt(2.4, 10.2), pt(3.6, 14.4))
        path.cubicTo(pt(4.8, 18.6), pt(9.2, 21), pt(13.6, 19.8))
        path.cubicTo(pt(16.4, 19), pt(18.4, 16.8), pt(19.6, 14))
        p.drawPath(path)
        line((19.5, 10), (19.8, 5.5), (15.6, 6.2))
    elif name == "play":
        triangle(((8, 5), (8, 19), (19, 12)))
    elif name == "export":
        line((4, 17), (4, 20), (20, 20), (20, 17))
        line((12, 15), (12, 4))
        line((8, 8), (12, 4), (16, 8))
    elif name == "annotate":
        path = QPainterPath(pt(4, 20))
        for item in (("line", (6, 14)), ("line", (15, 5)), ("line", (19, 9)),
                     ("line", (10, 18)), ("line", (4, 20))):
            path.lineTo(pt(*item[1]))
        p.drawPath(path)
        line((13, 7), (17, 11))
    elif name == "waveform":
        for x, h in ((4, 8), (8, 14), (12, 19), (16, 15), (20, 9)):
            line((x, 12 - h / 2), (x, 12 + h / 2))
    elif name == "timing":
        circle(12, 12, 9)
        line((12, 7), (12, 12), (15.5, 15))
    elif name == "template":
        path = QPainterPath(pt(12, 3))
        for item in (("line", (21, 8)), ("line", (12, 13)), ("line", (3, 8)),
                     ("line", (12, 3))):
            path.lineTo(pt(*item[1]))
        p.drawPath(path)
        line((3, 12), (12, 17), (21, 12))
        line((3, 16), (12, 21), (21, 16))
    elif name == "settings":
        for x, y in ((7, 7), (17, 7), (7, 17), (17, 17)):
            circle(x, y, 1.5, filled=True)
        circle(12, 12, 1.5, filled=True)
    elif name == "link":
        # Miuix 线性方括号 [ 逆时针旋转 90°：开口朝上的 U 形锁扣。
        # 在 24 格坐标系里加宽到 17 格，避免小按钮里显得又窄又挤。
        line((3.5, 5.0), (3.5, 19.0), (20.5, 19.0), (20.5, 5.0))
    p.restore()

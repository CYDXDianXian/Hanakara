"""首页：工作区（项目列表 + 新建）。"""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from core import projects
from . import theme
from .theme import C
from .widgets import button

DEFAULT_COVER_RATIO = 9 / 16.0     # 没有封面时按 16:9 占位


class CoverLabel(QWidget):
    """圆角封面：按封面原始比例完整显示（不裁切），没图画渐变占位。"""

    def __init__(self):
        super().__init__()
        self.pix: QPixmap | None = None
        self.ratio = DEFAULT_COVER_RATIO
        self.setMinimumHeight(48)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_cover(self, path: str | None) -> None:
        self.pix = None
        self.ratio = DEFAULT_COVER_RATIO
        if path and Path(path).is_file():
            pm = QPixmap(path)
            if not pm.isNull():
                self.pix = pm
                self.ratio = max(0.2, min(2.5, pm.height() / max(1, pm.width())))
        self.update()

    def paintEvent(self, _e):  # noqa: N802
        if self.width() <= 2 or self.height() <= 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = max(1.0, min(14.0, r.width() / 2 - 0.5, r.height() / 2 - 0.5))
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p.setClipPath(path)
        if self.pix:
            # 完整显示：等比缩放塞进封面区域，上下/左右多余部分只留底色，
            # 不再用 KeepAspectRatioByExpanding 裁掉封面的一半。
            scaled = self.pix.scaled(self.size(), Qt.KeepAspectRatio,
                                     Qt.SmoothTransformation)
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            if (scaled.width() < self.width() - 2
                    or scaled.height() < self.height() - 2):
                p.fillRect(self.rect(), QColor("#EEF1F7"))
            p.drawPixmap(x, y, scaled)
        else:
            # 用「裁剪 + 矩形渐变」而不是「渐变画路径」，后者在部分 Qt 光栅后端会崩
            grad = QLinearGradient(0, 0, self.width(), self.height())
            grad.setColorAt(0, QColor("#EAF1FF"))
            grad.setColorAt(1, QColor("#F3ECFF"))
            p.fillRect(self.rect(), QBrush(grad))
            p.setPen(QColor("#9BB9F5"))
            f = QFont(self.font())
            f.setPointSize(max(18, min(30, int(self.height() * 0.22))))
            p.setFont(f)
            p.drawText(self.rect(), Qt.AlignCenter, "♪")


class ProjectCard(QFrame):
    clicked = Signal(str)
    deleteRequested = Signal(str)

    def __init__(self, item: dict):
        super().__init__()
        self.pid = item["id"]
        self.setObjectName("ProjectCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(220)
        self.setAttribute(Qt.WA_Hover)
        self._hover = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 12)
        lay.setSpacing(6)

        self.cover = CoverLabel()
        self.cover.set_cover(item.get("cover"))
        lay.addWidget(self.cover)

        title = QLabel(item["title"])
        title.setObjectName("ProjectTitle")
        title.setWordWrap(False)
        title.setToolTip(item["title"])
        title.setMinimumWidth(0)
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(title)

        artist = item.get("artist") or "未知歌手"
        when = time.strftime("%m-%d %H:%M", time.localtime(item.get("updated") or time.time()))
        meta = QLabel(f"{artist} · {when}")
        meta.setObjectName("ProjectMeta")
        meta.setToolTip(f"文件夹：{item.get('dir', '')}")
        meta.setMinimumWidth(0)
        meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(meta)

        # 宽度变化时把封面高度同步成「宽 × 封面原始比例」，整张封面完整显示。
        self._cover_ratio = self.cover.ratio
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)

    def _context_menu(self, pos) -> None:
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        delete = menu.addAction("删除项目")
        if menu.exec(self.mapToGlobal(pos)) is delete:
            self.deleteRequested.emit(self.pid)

    def prepare_width(self, width: int) -> None:
        """布局前先按列宽把封面高度算好，避免第一帧行高跳一下。"""
        height = max(48, int(round(max(40, int(width) - 20) * self.cover.ratio)))
        if self.cover.minimumHeight() != height or self.cover.maximumHeight() != height:
            self.cover.setFixedHeight(height)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        width = max(40, self.width() - 20)      # 卡片左右 10px 内边距
        height = max(48, int(round(width * self.cover.ratio)))
        if self.cover.height() != height:
            self.cover.setFixedHeight(height)

    def enterEvent(self, e):  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, e):  # noqa: N802
        self._hover = False
        self.update()

    def paintEvent(self, _e):  # noqa: N802
        if self.width() <= 2 or self.height() <= 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = max(1.0, min(20.0, r.width() / 2 - 0.5, r.height() / 2 - 0.5))
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p.fillPath(path, QColor("#FCFDFF") if self._hover else QColor("#FFFFFF"))
        p.setPen(QPen(QColor("#C9DCFF") if self._hover else QColor("#E9ECF2"), 1))
        p.drawPath(path)
        p.end()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.pid)
        super().mouseReleaseEvent(e)


class HomePage(QWidget):
    newRequested = Signal()
    openRequested = Signal(str)
    deleteRequested = Signal(str)

    CARD_TARGET_WIDTH = 420       # 目标卡片宽度：窗口变宽就多排一列，变窄就少排
    CARD_GAP = 14

    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(14)

        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(4)
        title = QLabel("工作区")
        title.setObjectName("HomeTitle")
        self.sub = QLabel("还没有项目")
        self.sub.setObjectName("HomeSub")
        col.addWidget(title)
        col.addWidget(self.sub)
        head.addLayout(col, 1)
        self.btn_new = button("新建项目", "Primary")
        head.addWidget(self.btn_new, 0, Qt.AlignTop)
        root.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.host = QWidget()
        self.grid = QGridLayout(self.host)
        self.grid.setContentsMargins(2, 2, 8, 8)
        self.grid.setHorizontalSpacing(self.CARD_GAP)
        self.grid.setVerticalSpacing(self.CARD_GAP)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll.setWidget(self.host)
        root.addWidget(self.scroll, 1)

        self.empty = QLabel("还没有项目。点右上角「新建项目」开始，或者把已有的时间戳文件夹放进 projects 目录。")
        self.empty.setStyleSheet(f"color:{C['sub']}; font-size:12.5px; padding:28px 8px;")
        self.empty.setAlignment(Qt.AlignCenter)
        root.addWidget(self.empty)

        self._cards: list[ProjectCard] = []
        self._cols = 0
        self.scroll.viewport().installEventFilter(self)
        self.btn_new.clicked.connect(self.newRequested.emit)

    # ------------------------------------------------------------------ 布局
    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.scroll.viewport() and event.type() == QEvent.Resize:
            self._relayout()
        return super().eventFilter(obj, event)

    def _available_width(self) -> int:
        width = self.scroll.viewport().width()
        if width <= 0:
            width = self.width()
        margins = self.grid.contentsMargins()
        return max(1, width - margins.left() - margins.right())

    def _column_count(self) -> int:
        gap = max(0, self.grid.horizontalSpacing())
        return max(1, int(round((self._available_width() + gap) /
                                float(self.CARD_TARGET_WIDTH + gap))))

    def _relayout(self) -> None:
        if not self._cards:
            self._cols = 0
            return
        cols = self._column_count()
        if cols == self._cols:
            return
        gap = max(0, self.grid.horizontalSpacing())
        width = self._available_width()
        col_width = max(120, (width - gap * (cols - 1)) // cols)
        old_cols = max(self._cols, self.grid.columnCount())
        while self.grid.count():
            self.grid.takeAt(0)
        for c in range(old_cols):
            self.grid.setColumnStretch(c, 0)
        for card in self._cards:
            card.prepare_width(col_width)
        for i, card in enumerate(self._cards):
            self.grid.addWidget(card, i // cols, i % cols)
        for c in range(cols):
            self.grid.setColumnStretch(c, 1)
        self._cols = cols

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._relayout()

    # ------------------------------------------------------------------ 刷新
    def refresh(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._cards = []
        self._cols = 0

        items = projects.list_projects()
        self.sub.setText(f"{len(items)} 个项目" if items else "还没有项目")
        self.empty.setVisible(not items)
        self.scroll.setVisible(bool(items))

        for item in items:
            card = ProjectCard(item)
            card.clicked.connect(self.openRequested.emit)
            card.deleteRequested.connect(self.deleteRequested.emit)
            self._cards.append(card)
        self._relayout()

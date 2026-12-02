"""更改演唱者：可拖动排序的色块编辑框。"""
from __future__ import annotations

from PySide6.QtCore import QMimeData, QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QDrag, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from core import colors
from .desktop_style import apply_desktop_style

MIME = "application/x-kara-singer"


def _record_color(record: dict, fallback: str = "#6D41DD") -> QColor:
    color = colors.ass_to_qcolor(record.get("primary") or "")
    if not color.isValid():
        color = QColor(fallback)
    return color


class _SingerChip(QFrame):
    def __init__(self, name: str, color: QColor, dialog):
        super().__init__()
        self.name = name
        self.dialog = dialog
        self.setObjectName("SingerChip")
        self.setAcceptDrops(True)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("拖动调整演唱顺序")
        bg = QColor(color)
        bg.setAlpha(38)
        border = QColor(color)
        border.setAlpha(170)
        self.setStyleSheet(
            "QFrame#SingerChip {"
            f" background: rgba({bg.red()},{bg.green()},{bg.blue()},38);"
            f" border: 1px solid rgba({border.red()},{border.green()},{border.blue()},180);"
            " border-radius: 7px; }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(7, 3, 4, 3)
        lay.setSpacing(5)
        dot = QLabel()
        dot.setFixedSize(9, 9)
        dot.setStyleSheet(
            f"background:{color.name()}; border-radius:4px;")
        lay.addWidget(dot)
        self.label = QLabel(name)
        self.label.setStyleSheet("color:#1F2937; font-size:12px; font-weight:600;")
        lay.addWidget(self.label)
        self.close_btn = QPushButton("×")
        self.close_btn.setFixedSize(17, 17)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setStyleSheet(
            "QPushButton { background:transparent; border:none; color:#6B7280;"
            " font-size:13px; padding:0; }"
            "QPushButton:hover { color:#D23B3B; }")
        self.close_btn.clicked.connect(lambda: self.dialog.remove_singer(self.name))
        lay.addWidget(self.close_btn)
        self._press_pos: QPoint | None = None
        self._press_global: QPoint | None = None

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            self._press_global = event.globalPosition().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._press_pos is None or not (event.buttons() & Qt.LeftButton):
            return super().mouseMoveEvent(event)
        moved = (event.position().toPoint() - self._press_pos).manhattanLength()
        if moved < 8:
            return super().mouseMoveEvent(event)
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME, self.name.encode("utf-8"))
        drag.setMimeData(mime)
        pix = self.grab()
        drag.setPixmap(pix)
        drag.setHotSpot(self._press_pos)
        drag.exec(Qt.MoveAction)
        self.setCursor(Qt.OpenHandCursor)
        self._press_pos = None

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._press_pos = None
        self.setCursor(Qt.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):  # noqa: N802
        if event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()

    def dropEvent(self, event):  # noqa: N802
        if not event.mimeData().hasFormat(MIME):
            return
        source = bytes(event.mimeData().data(MIME)).decode("utf-8", "replace")
        after = event.position().x() > self.width() / 2
        self.dialog.move_singer(source, self.name, after)
        event.acceptProposedAction()


class SingerOrderDialog(QDialog):
    def __init__(self, records: list[dict], current: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("更改演唱者")
        self.resize(560, 214)
        self._records = {str(r.get("name") or ""): r for r in records
                         if str(r.get("name") or "").strip()}
        order: list[str] = []
        for name in current or []:
            name = str(name or "").strip()
            if name and name not in order:
                order.append(name)
        self._order = order
        self.result_names: list[str] | None = None
        self._build()
        apply_desktop_style(self)
        self._rebuild()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(7)
        title = QLabel("当前已分配的演唱者")
        title.setStyleSheet("font-weight:600; font-size:12.5px; color:#111827;")
        root.addWidget(title)
        hint = QLabel("拖动色块左右调整先后顺序；× 移除，+ 追加。多人合唱会按此顺序写入 ASS。")
        hint.setStyleSheet("color:#6B7280; font-size:11px;")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFixedHeight(64)
        self.scroll.setStyleSheet(
            "QScrollArea { background:#F7F8FA; border:1px solid #E3E6EC;"
            " border-radius:7px; }")
        self.chip_host = QWidget()
        self.chip_host.setAcceptDrops(True)
        self.chip_lay = QHBoxLayout(self.chip_host)
        self.chip_lay.setContentsMargins(7, 7, 7, 7)
        self.chip_lay.setSpacing(6)
        self.scroll.setWidget(self.chip_host)
        root.addWidget(self.scroll)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.btn_add = QPushButton("+ 追加演唱者")
        self.btn_add.clicked.connect(self._show_add_menu)
        actions.addWidget(self.btn_add)
        actions.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_apply = QPushButton("应用")
        self.btn_apply.setDefault(True)
        actions.addWidget(self.btn_cancel)
        actions.addWidget(self.btn_apply)
        root.addLayout(actions)

        self.status = QLabel("")
        self.status.setStyleSheet("color:#8A909C; font-size:10.5px;")
        root.addWidget(self.status)

        self.btn_cancel.clicked.connect(self.reject)
        self.btn_apply.clicked.connect(self._apply)

    def _clear_chips(self) -> None:
        while self.chip_lay.count():
            item = self.chip_lay.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild(self) -> None:
        self._clear_chips()
        missing = [n for n in self._order if n not in self._records]
        if not self._order:
            empty = QLabel("还没有分配演唱者，点下方「+ 追加演唱者」添加。")
            empty.setStyleSheet("color:#9AA1AD; font-size:11.5px;")
            self.chip_lay.addWidget(empty)
        else:
            for name in self._order:
                record = self._records.get(name) or {
                    "name": name, "primary": "&H00FFFFFF&"}
                self.chip_lay.addWidget(_SingerChip(
                    name, _record_color(record), self))
        self.chip_lay.addStretch(1)
        if missing:
            self.status.setText("工程里找不到这些演唱者的配色，将使用默认颜色：" +
                                "、".join(missing))
        else:
            self.status.setText("")

    def remove_singer(self, name: str) -> None:
        if name in self._order:
            self._order.remove(name)
            self._rebuild()

    def move_singer(self, source: str, target: str, after: bool) -> None:
        if source == target or source not in self._order or target not in self._order:
            return
        self._order.remove(source)
        index = self._order.index(target) if target in self._order else len(self._order)
        if after:
            index += 1
        self._order.insert(max(0, min(index, len(self._order))), source)
        QTimer.singleShot(0, self._rebuild)

    def _show_add_menu(self) -> None:
        menu = QMenu(self)
        for name in self._records:
            if name in self._order:
                continue
            action = menu.addAction(name)
            action.triggered.connect(
                lambda _checked=False, n=name: self._add_singer(n))
        if not menu.actions():
            action = menu.addAction("工程演唱者已全部加入")
            action.setEnabled(False)
        menu.exec(self.btn_add.mapToGlobal(QPoint(0, self.btn_add.height())))

    def _add_singer(self, name: str) -> None:
        if name and name not in self._order:
            self._order.append(name)
            self._rebuild()

    def _apply(self) -> None:
        self.result_names = list(self._order)
        self.accept()

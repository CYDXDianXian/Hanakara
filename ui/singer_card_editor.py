"""编辑歌手显示子页面：从歌手填充、更改显示名、多歌手合并渐变显示。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem,
)

from core import template as template_core
from . import dialogs
from .widgets import Card, button


class SingerCardEditorDialog(dialogs.MiuixDialog):
    """歌手演唱追踪配置子页面：支持从歌手填充、更改显示名与多歌手合并显示。"""

    def __init__(self, project: dict | None,
                 items: list[dict] | None = None,
                 parent=None):
        super().__init__(
            parent,
            title="编辑歌手显示",
            subtitle="配置「歌手演唱追踪」的显示名、顺序与多歌手合并上色",
            surface="root",
            resizable=True,
        )
        self.resize(620, 440)
        self.setMinimumSize(520, 360)
        self.project = project
        self._result_items: list[dict] = []

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_fill = button("从歌手填充", "Secondary")
        self.btn_merge = button("合并选中歌手", "Secondary")
        self.btn_up = button("上移", "Ghost")
        self.btn_down = button("下移", "Ghost")
        self.btn_del = button("删除", "Ghost")
        for btn in (self.btn_fill, self.btn_merge, self.btn_up, self.btn_down, self.btn_del):
            btn.setFixedHeight(28)
            bar.addWidget(btn)
        bar.addStretch(1)
        self.body.addLayout(bar)

        card = Card()
        card.v.setContentsMargins(12, 10, 12, 10)
        card.v.setSpacing(6)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["关联歌手（上色源）", "显示名（双击修改）"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setStyleSheet(
            "QTableWidget { background:#FFFFFF; border:1px solid #EAEDF3;"
            " border-radius:10px; gridline-color:#EEF0F5; }"
            "QHeaderView::section { background:#F7F8FA; border:none;"
            " border-bottom:1px solid #ECEEF3; color:#6E7480;"
            " font-size:12px; font-weight:600; padding:6px 10px; }")
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        card.v.addWidget(self.table, 1)

        tip = QLabel("提示：按住 Ctrl/Shift 多选至少 2 位歌手后点「合并选中歌手」，"
                     "将以「歌手A;歌手B」联动多色渐变显示。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#7E8594; font-size:11.5px;")
        card.v.addWidget(tip)
        self.body.addWidget(card, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        bottom.addStretch(1)
        btn_cancel = button("取消", "Ghost")
        btn_ok = button("保存", "Primary")
        btn_ok.setDefault(True)
        btn_cancel.clicked.connect(self.reject)
        btn_ok.clicked.connect(self._on_accept)
        bottom.addWidget(btn_cancel)
        bottom.addWidget(btn_ok)
        self.body.addLayout(bottom)

        self.btn_fill.clicked.connect(self.fill_from_project)
        self.btn_merge.clicked.connect(self.merge_selected)
        self.btn_up.clicked.connect(lambda: self._move_selected(-1))
        self.btn_down.clicked.connect(lambda: self._move_selected(1))
        self.btn_del.clicked.connect(self._delete_selected)

        initial = list(items or [])
        if not initial and project:
            initial = template_core.collect_project_singer_card_items(project)
        self._set_rows(initial)

    def _set_rows(self, items: list[dict]) -> None:
        self.table.setRowCount(0)
        for item in items:
            actor = str(item.get("actor") or "").strip()
            disp = str(item.get("display") or actor).strip()
            if not actor:
                continue
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setRowHeight(r, 34)
            it_actor = QTableWidgetItem(actor)
            it_actor.setFlags(it_actor.flags() & ~Qt.ItemIsEditable)
            it_disp = QTableWidgetItem(disp)
            self.table.setItem(r, 0, it_actor)
            self.table.setItem(r, 1, it_disp)

    def _collect_rows(self) -> list[dict]:
        out: list[dict] = []
        for r in range(self.table.rowCount()):
            a_item = self.table.item(r, 0)
            d_item = self.table.item(r, 1)
            actor = str(a_item.text() if a_item else "").strip()
            disp = str(d_item.text() if d_item else "").strip() or actor
            if actor:
                out.append({"actor": actor, "display": disp})
        return out

    def fill_from_project(self) -> None:
        if not self.project:
            return
        items = template_core.collect_project_singer_card_items(self.project)
        self._set_rows(items)

    def merge_selected(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        if len(rows) < 2:
            dialogs.show_info(self, "合并歌手显示", "请先选中至少 2 行歌手再合并。")
            return
        current = self._collect_rows()
        actors: list[str] = []
        displays: list[str] = []
        for r in rows:
            if not (0 <= r < len(current)):
                continue
            for part in str(current[r]["actor"]).split(";"):
                p = part.strip()
                if p and p not in actors:
                    actors.append(p)
            d = str(current[r]["display"] or "").strip()
            if d and d not in displays:
                displays.append(d)
        merged_actor = ";".join(actors)
        default_disp = "・".join(displays)
        disp_text, ok = dialogs.ask_text(
            self, "合并歌手显示", "输入合并后的显示名称", initial=default_disp)
        if not ok:
            return
        final_disp = disp_text.strip() or default_disp
        first_idx = rows[0]
        row_set = set(rows)
        new_items: list[dict] = []
        for i, item in enumerate(current):
            if i == first_idx:
                new_items.append({"actor": merged_actor, "display": final_disp})
            elif i not in row_set:
                new_items.append(item)
        self._set_rows(new_items)
        self.table.selectRow(first_idx)

    def _move_selected(self, delta: int) -> None:
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        if len(rows) != 1:
            return
        r = rows[0]
        target = r + delta
        items = self._collect_rows()
        if not (0 <= target < len(items)):
            return
        items[r], items[target] = items[target], items[r]
        self._set_rows(items)
        self.table.selectRow(target)

    def _delete_selected(self) -> None:
        rows = {idx.row() for idx in self.table.selectionModel().selectedRows()}
        if not rows:
            return
        items = [it for i, it in enumerate(self._collect_rows()) if i not in rows]
        self._set_rows(items)

    def _on_accept(self) -> None:
        self._result_items = self._collect_rows()
        self.accept()

    def result_items(self) -> list[dict]:
        return list(self._result_items)

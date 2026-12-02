"""演唱者管理器：左全局 / 中编辑 / 右当前工程。"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout,
    QWidget,
)

from core import colors, projects, singers
from .color_picker import ColorPickerDialog
from .desktop_style import apply_desktop_style, compact_list


def _swatch_icon(color: QColor) -> QIcon:
    pm = QPixmap(14, 14)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(color)
    p.setPen(QColor("#8A909C"))
    p.drawEllipse(1, 1, 11, 11)
    p.end()
    return QIcon(pm)


class SingerManagerDialog(QDialog):
    def __init__(self, project: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("演唱者管理器")
        self.resize(820, 390)
        self.project = project
        self.global_records = singers.load()
        self.local_records = singers.project_singers(project)
        self.applied = False
        self._side = "global"
        self._index = -1
        self._color = QColor("#E57C36")
        self._updating = False
        self._build()
        apply_desktop_style(self)
        self._refresh_lists()
        if self.global_records:
            self.left.setCurrentRow(0)

    # ------------------------------------------------------------ UI
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        body = QHBoxLayout()
        body.setSpacing(8)
        # 左全局
        left_box = QGroupBox("全局演唱者库")
        lv = QVBoxLayout(left_box)
        self.left = QListWidget()
        self.left.currentRowChanged.connect(lambda r: self._select("global", r))
        lv.addWidget(self.left, 1)
        lr = QHBoxLayout()
        self.btn_new = QPushButton("新建")
        self.btn_del = QPushButton("删除")
        lr.addWidget(self.btn_new); lr.addWidget(self.btn_del)
        lv.addLayout(lr)
        self.btn_to_local = QPushButton("复制到本地 ->")
        lv.addWidget(self.btn_to_local)
        compact_list(self.left)
        body.addWidget(left_box, 3)

        # 中编辑
        mid_box = QGroupBox("演唱者数据")
        mv = QVBoxLayout(mid_box)
        mv.setSpacing(8)
        mv.addWidget(QLabel("名字"))
        self.name_edit = QLineEdit()
        mv.addWidget(self.name_edit)
        mv.addWidget(QLabel("别名 / 匹配关键词（逗号分隔）"))
        self.alias_edit = QLineEdit()
        mv.addWidget(self.alias_edit)
        mv.addWidget(QLabel("代表色"))
        self.color_btn = QPushButton()
        self.color_btn.setFixedHeight(34)
        self.color_btn.setCursor(Qt.PointingHandCursor)
        self.color_btn.clicked.connect(self._pick_color)
        mv.addWidget(self.color_btn)
        vals = QGridLayout()
        self.hex_edit = QLineEdit(); self.hex_edit.setReadOnly(True)
        self.ass_edit = QLineEdit(); self.ass_edit.setReadOnly(True)
        self.hex_edit.setStyleSheet("font-family:Consolas;")
        self.ass_edit.setStyleSheet("font-family:Consolas;")
        vals.addWidget(QLabel("HEX"), 0, 0); vals.addWidget(self.hex_edit, 0, 1)
        vals.addWidget(QLabel("ASS"), 1, 0); vals.addWidget(self.ass_edit, 1, 1)
        mv.addLayout(vals)
        self.btn_save_changes = QPushButton("保存修改")
        self.btn_save_changes.setMinimumHeight(34)
        mv.addWidget(self.btn_save_changes)
        mv.addStretch(1)
        body.addWidget(mid_box, 4)

        # 右本地
        right_box = QGroupBox("当前工程演唱者")
        rv = QVBoxLayout(right_box)
        self.right = QListWidget()
        self.right.currentRowChanged.connect(lambda r: self._select("local", r))
        rv.addWidget(self.right, 1)
        self.btn_to_global = QPushButton("<- 保存到全局")
        self.btn_remove_local = QPushButton("移出当前工程")
        self.btn_apply = QPushButton("应用颜色到当前工程")
        self.btn_apply.setMinimumHeight(26)
        for btn in (self.btn_to_global, self.btn_remove_local, self.btn_apply):
            rv.addWidget(btn)
        compact_list(self.right)
        body.addWidget(right_box, 3)
        root.addLayout(body, 1)

        bottom = QHBoxLayout()
        self.status = QLabel("全局数据保存在 data/singers.json")
        self.status.setStyleSheet("color:#6B7280; font-size:11px;")
        bottom.addWidget(self.status, 1)
        self.btn_close = QPushButton("关闭")
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self.btn_new.clicked.connect(self._new_global)
        self.btn_del.clicked.connect(self._delete_global)
        self.btn_to_local.clicked.connect(self._copy_to_local)
        self.btn_save_changes.clicked.connect(self._save_changes)
        self.btn_to_global.clicked.connect(self._copy_to_global)
        self.btn_remove_local.clicked.connect(self._remove_local)
        self.btn_apply.clicked.connect(self._apply_color)
        self.btn_apply.setDefault(True)
        self.btn_close.clicked.connect(self.reject)
        if self.project is None:
            self.btn_to_local.setEnabled(False)
            self.btn_remove_local.setEnabled(False)
            self.btn_apply.setEnabled(False)

    # ------------------------------------------------------------ 列表
    def _refresh_lists(self) -> None:
        self.left.blockSignals(True)
        self.left.clear()
        for i, rec in enumerate(self.global_records):
            item = QListWidgetItem(_swatch_icon(colors.ass_to_qcolor(
                rec.get("primary") or "")),
                rec.get("name") or "未命名")
            item.setToolTip("、".join(rec.get("aliases") or []))
            item.setData(Qt.UserRole, i)
            item.setSizeHint(QSize(0, 23))
            self.left.addItem(item)
        self.left.blockSignals(False)
        self.right.blockSignals(True)
        self.right.clear()
        for i, rec in enumerate(self.local_records):
            item = QListWidgetItem(_swatch_icon(colors.ass_to_qcolor(
                rec.get("primary") or "")),
                rec.get("name") or "未命名")
            item.setToolTip("、".join(rec.get("aliases") or []))
            item.setData(Qt.UserRole, i)
            item.setSizeHint(QSize(0, 23))
            self.right.addItem(item)
        self.right.blockSignals(False)

    def _record(self, side: str | None = None, index: int | None = None) -> dict | None:
        side = side or self._side
        index = self._index if index is None else index
        records = self.global_records if side == "global" else self.local_records
        if 0 <= index < len(records):
            return records[index]
        return None

    def _select(self, side: str, row: int) -> None:
        if self._updating or row < 0:
            return
        self._updating = True
        if side == "global":
            self.right.clearSelection()
        else:
            self.left.clearSelection()
        self._updating = False
        self._side = side
        self._index = row
        rec = self._record()
        if rec is None:
            return
        self.name_edit.setText(rec.get("name") or "")
        self.alias_edit.setText("，".join(rec.get("aliases") or []))
        self._set_color(colors.ass_to_qcolor(rec.get("primary") or ""))
        self.status.setText(f"正在编辑：{rec.get('name') or ''}"
                            " · 全局库" if side == "global" else
                            f"正在编辑：{rec.get('name') or ''} · 当前工程")

    def _set_color(self, color: QColor) -> None:
        if not color.isValid():
            color = QColor("#FFFFFF")
        self._color = QColor(color)
        self.color_btn.setStyleSheet(
            f"QPushButton {{ background:{color.name()}; border:1px solid #BFC5D0;"
            " border-radius:7px; }")
        self.hex_edit.setText(colors.qcolor_to_html(color))
        self.ass_edit.setText(colors.qcolor_to_ass_rgb(color))

    def _pick_color(self) -> None:
        picked = ColorPickerDialog.get_color(self, self._color)
        if picked is not None:
            picked.setAlpha(255)
            self._set_color(picked)

    # ------------------------------------------------------------ 编辑/持久化
    def _form_record(self, base: dict | None = None) -> dict:
        rec = dict(base or {})
        rec["name"] = self.name_edit.text().strip() or "未命名"
        rec["aliases"] = [x.strip() for x in
                          self.alias_edit.text().replace("、", ",")
                          .replace("，", ",").split(",") if x.strip()]
        rec["primary"] = colors.qcolor_to_ass(self._color)
        rec.setdefault("secondary", "&H000000FF&")
        rec.setdefault("outline", "&H00000000&")
        rec.setdefault("shadow", "&H80000000&")
        return rec

    def _save_global(self) -> None:
        singers.save(self.global_records)

    def _save_project(self) -> None:
        if self.project is None:
            return
        singers.save_project_singers(self.project, self.local_records)
        theme = self.project.get("theme") or {}
        singer_name = str(theme.get("singer") or "")
        if singer_name:
            applied = next((x for x in self.local_records
                            if x.get("name") == singer_name), None)
            if applied:
                self.project["theme"] = singers.palette(applied)
        try:
            projects.save(self.project)
        except OSError:
            pass

    def _save_changes(self) -> None:
        rec = self._record()
        if rec is None:
            return
        updated = self._form_record(rec)
        records = (self.global_records if self._side == "global"
                   else self.local_records)
        records[self._index] = updated
        if self._side == "global":
            self._save_global()
        else:
            self._save_project()
        self._refresh_lists()
        self._select_row(self._side, self._index)
        self.status.setText(f"已保存：{updated.get('name')}")

    def _select_row(self, side: str, row: int) -> None:
        target = self.left if side == "global" else self.right
        target.setCurrentRow(max(0, min(row, target.count() - 1)))

    def _new_global(self) -> None:
        base = {"name": "新演唱者", "aliases": [],
                "primary": "&H00FFFFFF&", "secondary": "&H000000FF&",
                "outline": "&H00000000&", "shadow": "&H80000000&"}
        name = base["name"]; n = 2
        while any(x.get("name") == name for x in self.global_records):
            name = f"新演唱者 {n}"; n += 1
        base["name"] = name
        self.global_records.append(base)
        self._save_global()
        self._refresh_lists()
        self.left.setCurrentRow(len(self.global_records) - 1)
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _delete_global(self) -> None:
        if not (0 <= self._index < len(self.global_records)) or self._side != "global":
            return
        if len(self.global_records) <= 1:
            QMessageBox.warning(self, "演唱者管理器", "至少保留一条全局记录")
            return
        self.global_records.pop(self._index)
        self._save_global()
        self._refresh_lists()
        self.left.setCurrentRow(min(self._index, len(self.global_records) - 1))

    def _copy_to_local(self) -> None:
        if self.project is None or self._side != "global":
            return
        rec = self._record()
        if rec is None:
            return
        name = rec.get("name") or "演唱者"
        n = 2
        while any(x.get("name") == name for x in self.local_records):
            name = f"{rec.get('name')} {n}"; n += 1
        new = dict(rec); new["name"] = name
        self.local_records.append(new)
        self._save_project()
        self._refresh_lists()
        self.right.setCurrentRow(len(self.local_records) - 1)
        self.status.setText(f"已复制到当前工程：{name}")

    def _copy_to_global(self) -> None:
        if self._side != "local":
            return
        rec = self._record()
        if rec is None:
            return
        existing = next((i for i, x in enumerate(self.global_records)
                         if x.get("name") == rec.get("name")), None)
        if existing is None:
            self.global_records.append(dict(rec))
        else:
            self.global_records[existing] = dict(rec)
        self._save_global()
        self._refresh_lists()
        self._select_row("local", self._index)
        self.status.setText(f"已保存到全局库：{rec.get('name')}")

    def _remove_local(self) -> None:
        if self.project is None or self._side != "local":
            return
        if not (0 <= self._index < len(self.local_records)):
            return
        removed = self.local_records.pop(self._index)
        theme = (self.project.get("theme") or {}) if self.project else {}
        if theme.get("singer") == removed.get("name"):
            self.project.pop("theme", None)
        self._save_project()
        self._refresh_lists()
        if self.local_records:
            self.right.setCurrentRow(min(self._index, len(self.local_records) - 1))
        self.status.setText(f"已移出当前工程：{removed.get('name')}")

    def _apply_color(self) -> None:
        if self.project is None:
            return
        rec = self._record()
        if rec is None:
            return
        self._save_changes()
        rec = self._record()
        if rec is None:
            return
        self.project["theme"] = singers.palette(rec)
        self._save_project()
        self.applied = True
        self.accept()

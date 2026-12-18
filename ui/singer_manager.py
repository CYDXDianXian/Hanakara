"""演唱者管理器：左全局 / 中编辑 / 右当前工程。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout,
)

from core import colors, projects, singers, template
from . import dialogs
from .color_picker import ColorPickerDialog
from .widgets import Card, button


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


class SingerManagerDialog(dialogs.MiuixDialog):
    def __init__(self, project: dict | None = None, parent=None):
        super().__init__(
            parent,
            title="歌手管理器",
            surface="root",
            resizable=True,
        )
        self.resize(880, 480)
        self.project = project
        self.global_records = singers.load()
        self.local_records = singers.project_singers(project)
        self.applied = False
        self._side = "global"
        self._index = -1
        self._color = QColor("#E57C36")
        self._updating = False
        self._build()
        self._refresh_lists()
        if self.global_records:
            self.left.setCurrentRow(0)

    # ------------------------------------------------------------ UI
    def _build(self) -> None:
        body = QHBoxLayout()
        body.setSpacing(10)
        left_card = Card("全局歌手库")
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索歌手 / 别名...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._refresh_lists)
        left_card.v.addWidget(self.search_edit)
        self.left = QListWidget()
        self.left.currentRowChanged.connect(lambda r: self._select("global", r))
        left_card.v.addWidget(self.left, 1)
        lr = QHBoxLayout()
        lr.setSpacing(6)
        self.btn_new = button("新建", "Secondary")
        self.btn_del = button("删除", "Ghost")
        lr.addWidget(self.btn_new); lr.addWidget(self.btn_del)
        left_card.v.addLayout(lr)
        self.btn_import_ass = button("从 ASS 模板导入", "Secondary")
        left_card.v.addWidget(self.btn_import_ass)
        self.btn_to_local = button("复制到当前工程 →", "Secondary")
        left_card.v.addWidget(self.btn_to_local)
        body.addWidget(left_card, 3)

        mid_card = Card("歌手数据")
        mid_card.v.addWidget(QLabel("名字"))
        self.name_edit = QLineEdit()
        mid_card.v.addWidget(self.name_edit)
        mid_card.v.addWidget(QLabel("别名 / 匹配关键词，用逗号分隔"))
        self.alias_edit = QLineEdit()
        mid_card.v.addWidget(self.alias_edit)
        mid_card.v.addWidget(QLabel("代表色"))
        self.color_btn = QPushButton()
        self.color_btn.setFixedHeight(36)
        self.color_btn.setCursor(Qt.PointingHandCursor)
        self.color_btn.clicked.connect(self._pick_color)
        mid_card.v.addWidget(self.color_btn)
        vals = QGridLayout()
        self.hex_edit = QLineEdit()
        self.ass_edit = QLineEdit()
        self.hex_edit.setPlaceholderText("#RRGGBB")
        self.ass_edit.setPlaceholderText("&HBBGGRR&")
        self.hex_edit.setStyleSheet("font-family:Consolas;")
        self.ass_edit.setStyleSheet("font-family:Consolas;")
        self.hex_edit.textEdited.connect(self._on_hex_edited)
        self.ass_edit.textEdited.connect(self._on_ass_edited)
        self.hex_edit.editingFinished.connect(self._normalize_color_edits)
        self.ass_edit.editingFinished.connect(self._normalize_color_edits)
        vals.addWidget(QLabel("HEX"), 0, 0); vals.addWidget(self.hex_edit, 0, 1)
        vals.addWidget(QLabel("ASS"), 1, 0); vals.addWidget(self.ass_edit, 1, 1)
        mid_card.v.addLayout(vals)
        self.btn_save_changes = button("保存修改", "Secondary")
        mid_card.v.addWidget(self.btn_save_changes)
        mid_card.v.addStretch(1)
        body.addWidget(mid_card, 4)

        right_card = Card("当前工程歌手")
        self.right = QListWidget()
        self.right.currentRowChanged.connect(lambda r: self._select("local", r))
        right_card.v.addWidget(self.right, 1)
        self.btn_to_global = button("← 保存到全局", "Secondary")
        self.btn_remove_local = button("移出当前工程", "Ghost")
        self.btn_apply = button("应用颜色到当前工程", "Primary")
        for btn in (self.btn_to_global, self.btn_remove_local, self.btn_apply):
            right_card.v.addWidget(btn)
        body.addWidget(right_card, 3)
        self.body.addLayout(body, 1)

        bottom = QHBoxLayout()
        self.status = QLabel("全局数据保存在 data/singers.json")
        self.status.setStyleSheet("color:#7E8594; font-size:11.5px;")
        bottom.addWidget(self.status, 1)
        self.btn_close = button("关闭", "Secondary")
        bottom.addWidget(self.btn_close)
        self.body.addLayout(bottom)

        self.btn_new.clicked.connect(self._new_global)
        self.btn_del.clicked.connect(self._delete_global)
        self.btn_import_ass.clicked.connect(self._import_from_ass)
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
        query = self.search_edit.text().strip().lower() if hasattr(self, "search_edit") else ""
        self.left.blockSignals(True)
        self.left.clear()
        for i, rec in enumerate(self.global_records):
            name = rec.get("name") or "未命名"
            aliases = rec.get("aliases") or []
            if query:
                haystack = " ".join([name, *(str(a) for a in aliases)]).lower()
                if query not in haystack:
                    continue
            item = QListWidgetItem(_swatch_icon(colors.ass_to_qcolor(
                rec.get("primary") or "")), name)
            item.setToolTip("、".join(aliases))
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
            item = self.left.item(row)
            real_index = item.data(Qt.UserRole) if item is not None else row
        else:
            self.left.clearSelection()
            item = self.right.item(row)
            real_index = item.data(Qt.UserRole) if item is not None else row
        self._updating = False
        self._side = side
        self._index = int(real_index) if isinstance(real_index, int) else row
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
        self._paint_color_btn()
        self.hex_edit.setText(colors.qcolor_to_html(color))
        self.ass_edit.setText(colors.qcolor_to_ass_rgb(color))

    def _paint_color_btn(self) -> None:
        self.color_btn.setStyleSheet(
            f"QPushButton {{ background:{self._color.name()}; border:1px solid #BFC5D0;"
            " border-radius:7px; }")

    def _on_hex_edited(self, text: str) -> None:
        raw = str(text or "").strip().lstrip("#")
        if len(raw) != 6 or any(c not in "0123456789abcdefABCDEF" for c in raw):
            return
        qc = QColor(f"#{raw}")
        if not qc.isValid():
            return
        self._color = qc
        self._paint_color_btn()
        self.ass_edit.setText(colors.qcolor_to_ass_rgb(qc))

    def _on_ass_edited(self, text: str) -> None:
        raw = str(text or "").strip().upper().strip("&")
        if not raw.startswith("H"):
            return
        digits = raw[1:]
        if len(digits) not in (6, 8) or any(c not in "0123456789ABCDEF" for c in digits):
            return
        qc = colors.ass_rgb_to_qcolor(f"&H{digits}&")
        if not qc.isValid():
            return
        self._color = qc
        self._paint_color_btn()
        self.hex_edit.setText(colors.qcolor_to_html(qc))

    def _normalize_color_edits(self) -> None:
        self.hex_edit.setText(colors.qcolor_to_html(self._color))
        self.ass_edit.setText(colors.qcolor_to_ass_rgb(self._color))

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
        if target.count() == 0:
            self._index = -1
            return
        for r in range(target.count()):
            item = target.item(r)
            if item is not None and item.data(Qt.UserRole) == row:
                target.setCurrentRow(r)
                return
        target.setCurrentRow(max(0, min(row, target.count() - 1)))

    def _new_global(self) -> None:
        base = {"name": "新歌手", "aliases": [],
                "primary": "&H00FFFFFF&", "secondary": "&H000000FF&",
                "outline": "&H00000000&", "shadow": "&H80000000&"}
        name = base["name"]; n = 2
        while any(x.get("name") == name for x in self.global_records):
            name = f"新歌手 {n}"; n += 1
        base["name"] = name
        self.global_records.append(base)
        self._save_global()
        if self.search_edit.text():
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
        self._refresh_lists()
        self._select_row("global", len(self.global_records) - 1)
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _delete_global(self) -> None:
        if not (0 <= self._index < len(self.global_records)) or self._side != "global":
            return
        if len(self.global_records) <= 1:
            dialogs.show_warning(self, "歌手管理器", "至少保留一条全局记录")
            return
        self.global_records.pop(self._index)
        self._save_global()
        self._refresh_lists()
        self._select_row("global", min(self._index, len(self.global_records) - 1))

    def _import_from_ass(self) -> None:
        choices = [
            ("builtin", "内置模板 template_k1k2.ass", "Primary"),
            ("file", "选择其他 ASS 模板文件...", "Secondary"),
        ]
        picked = dialogs.ask_choice(
            self, "从 ASS 模板导入歌手",
            "选择要解析 color_table 的模板来源：", choices,
        )
        if not picked:
            return
        if picked == "builtin":
            ass_path = template.builtin_template()
        else:
            file_path, _ = QFileDialog.getOpenFileName(
                self, "选择 ASS 模板", str(template.builtin_template().parent),
                "ASS 字幕 (*.ass);;所有文件 (*.*)",
            )
            if not file_path:
                return
            ass_path = Path(file_path)
        merged, stats = singers.merge_from_ass(
            ass_path, self.global_records, update_existing=False,
        )
        if stats["total"] == 0:
            dialogs.show_warning(
                self, "从 ASS 模板导入",
                "未在所选 ASS 文件中找到 color_table 歌手配色表。",
            )
            return
        self.global_records = merged
        self._save_global()
        self._refresh_lists()
        summary = (
            f"共解析 {stats['total']} 位：新增 {stats['added']} 位，"
            f"已存在保留 {stats['skipped']} 位"
        )
        self.status.setText(summary)
        dialogs.show_info(self, "从 ASS 模板导入", summary)

    def _copy_to_local(self) -> None:
        if self.project is None or self._side != "global":
            return
        rec = self._record()
        if rec is None:
            return
        name = rec.get("name") or "歌手"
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

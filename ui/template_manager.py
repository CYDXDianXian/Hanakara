"""模板管理器：导入 / 重命名 / 设为默认 / 删除本地 .ass 模板。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout,
)

from core import template_library
from .desktop_style import apply_desktop_style, compact_list


class TemplateManagerDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("模板管理器")
        self.resize(620, 380)
        self.changed = False
        self._build()
        apply_desktop_style(self)
        self.refresh()

    # ------------------------------------------------------------ UI
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("本地模板库")
        title.setStyleSheet("font-weight:600; font-size:12.5px; color:#111827;")
        head.addWidget(title)
        self.default_label = QLabel("")
        self.default_label.setStyleSheet("color:#2563EB; font-size:11.5px;")
        head.addWidget(self.default_label, 1)
        self.btn_builtin = QPushButton("恢复内置默认")
        self.btn_builtin.clicked.connect(self._reset_builtin)
        head.addWidget(self.btn_builtin)
        root.addLayout(head)

        self.list = QListWidget()
        self.list.setAlternatingRowColors(False)
        self.list.currentRowChanged.connect(self._sync_buttons)
        self.list.itemDoubleClicked.connect(lambda _i: self._rename())
        compact_list(self.list)
        root.addWidget(self.list, 1)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.btn_import = QPushButton("导入模板…")
        self.btn_rename = QPushButton("重命名…")
        self.btn_default = QPushButton("设为默认")
        self.btn_delete = QPushButton("删除")
        for btn in (self.btn_import, self.btn_rename,
                    self.btn_default, self.btn_delete):
            actions.addWidget(btn)
        actions.addStretch(1)
        self.btn_close = QPushButton("关闭")
        self.btn_close.setDefault(True)
        actions.addWidget(self.btn_close)
        root.addLayout(actions)

        self.status = QLabel("导入的模板会复制到 data/templates，原文件移走也不影响工程。")
        self.status.setStyleSheet("color:#6B7280; font-size:11px;")
        root.addWidget(self.status)

        self.btn_import.clicked.connect(self._import)
        self.btn_rename.clicked.connect(self._rename)
        self.btn_default.clicked.connect(self._set_default)
        self.btn_delete.clicked.connect(self._delete)
        self.btn_close.clicked.connect(self.accept)
        self._sync_buttons()

    # ------------------------------------------------------------ 数据
    def refresh(self, select_id: str | None = None) -> None:
        if select_id is None:
            current = self._selected()
            select_id = current["id"] if current else None
        default = template_library.default_template()
        self.default_label.setText(f"当前默认：{default.get('name') or '内置模板'}")
        self.default_label.setToolTip(default.get("path") or "")

        self.list.blockSignals(True)
        self.list.clear()
        rows: list[dict] = []
        for entry in template_library.items():
            rows.append(entry)
            suffix = "　★ 默认" if entry.get("default") else ""
            item = QListWidgetItem(f"{entry.get('name') or '未命名模板'}{suffix}")
            item.setData(Qt.UserRole, entry["id"])
            item.setToolTip(entry.get("path") or "")
            item.setSizeHint(QSize(0, 24))
            self.list.addItem(item)
        self.list.blockSignals(False)

        if select_id:
            for row, entry in enumerate(rows):
                if entry["id"] == select_id:
                    self.list.setCurrentRow(row)
                    break
        elif rows and self.list.currentRow() < 0:
            self.list.setCurrentRow(0)
        self._sync_buttons()

    def _selected(self) -> dict | None:
        item = self.list.currentItem()
        if item is None:
            return None
        return template_library.find(str(item.data(Qt.UserRole) or ""))

    def _sync_buttons(self) -> None:
        entry = self._selected()
        has = entry is not None
        default = template_library.default_template()
        for btn in (self.btn_rename, self.btn_delete):
            btn.setEnabled(has)
        self.btn_default.setEnabled(has and entry["id"] != default.get("id"))
        self.btn_builtin.setEnabled(default.get("id") != template_library.BUILTIN_ID)

    # ------------------------------------------------------------ 操作
    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入 ASS 模板", "", "ASS 模板 (*.ass *.ASS);;所有文件 (*)")
        if not path:
            return
        try:
            entry = template_library.import_template(Path(path))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "模板管理器", f"导入失败：{exc}")
            return
        self.changed = True
        self.status.setText(f"已导入：{entry.get('name')}")
        self.refresh(entry["id"])

    def _rename(self) -> None:
        entry = self._selected()
        if entry is None:
            return
        name, ok = QInputDialog.getText(
            self, "重命名模板", "模板名称：", text=entry.get("name") or "")
        if not ok or not name.strip():
            return
        renamed = template_library.rename_template(entry["id"], name)
        if renamed is None:
            QMessageBox.warning(self, "模板管理器", "模板已经不存在")
            self.refresh()
            return
        self.changed = True
        self.status.setText(f"已重命名：{renamed.get('name')}")
        self.refresh(entry["id"])

    def _set_default(self) -> None:
        entry = self._selected()
        if entry is None:
            return
        template_library.set_default(entry["id"])
        self.changed = True
        self.status.setText(f"已设为默认：{entry.get('name')}")
        self.refresh(entry["id"])

    def _reset_builtin(self) -> None:
        template_library.set_default(template_library.BUILTIN_ID)
        self.changed = True
        self.status.setText("已恢复内置 K1/K2 为默认模板")
        self.refresh()

    def _delete(self) -> None:
        entry = self._selected()
        if entry is None:
            return
        box = QMessageBox(self)
        box.setWindowTitle("删除模板")
        box.setText(f"从模板库删除「{entry.get('name')}」？\n只删除库内副本，原文件不受影响。")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        was_default = bool(entry.get("default"))
        template_library.delete_template(entry["id"])
        self.changed = True
        self.status.setText(
            "已删除；默认模板回落到内置 K1/K2" if was_default
            else f"已删除：{entry.get('name')}")
        self.refresh()

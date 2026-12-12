"""一级窗口：Aegisub 风格样式管理器（样式库 vs 当前脚本）。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QToolButton,
    QVBoxLayout, QWidget,
)

from core import assfile, projects, styles as style_lib, template as template_core
from .desktop_style import apply_desktop_style, compact_list
from .style_editor import StyleEditorDialog


def _default_style(name: str = "新样式") -> dict:
    values = {key: "0" for key in assfile.STYLE_FIELDS}
    values.update({
        "Name": name, "Fontname": "Arial", "Fontsize": "48",
        "PrimaryColour": "&H00FFFFFF&", "SecondaryColour": "&H000000FF&",
        "OutlineColour": "&H00000000&", "BackColour": "&H80000000&",
        "Bold": "0", "Italic": "0", "Underline": "0", "StrikeOut": "0",
        "ScaleX": "100", "ScaleY": "100", "Spacing": "0",
        "Outline": "2", "Shadow": "2", "Alignment": "2",
        "MarginL": "10", "MarginR": "10", "MarginV": "10",
        "BorderStyle": "1", "Encoding": "1",
    })
    return values


class _Side(QWidget):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(5)
        head = QLabel(title)
        head.setStyleSheet("font-weight:600; color:#4A5160;")
        root.addWidget(head)
        row = QHBoxLayout()
        row.setSpacing(5)
        self.list = QListWidget()
        self.list.setAlternatingRowColors(True)
        row.addWidget(self.list, 1)
        buttons = QVBoxLayout()
        buttons.setSpacing(2)
        self.btn_up = QToolButton(); self.btn_up.setText("▲")
        self.btn_down = QToolButton(); self.btn_down.setText("▼")
        self.btn_top = QToolButton(); self.btn_top.setText("⤒")
        self.btn_bottom = QToolButton(); self.btn_bottom.setText("⤓")
        self.btn_sort = QToolButton(); self.btn_sort.setText("A↕")
        for btn in (self.btn_up, self.btn_down, self.btn_top,
                    self.btn_bottom, self.btn_sort):
            btn.setFixedSize(26, 26)
            buttons.addWidget(btn)
        buttons.addStretch(1)
        row.addLayout(buttons)
        root.addLayout(row, 1)


class StyleManagerDialog(QDialog):
    def __init__(self, source_path: Path, project: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("样式管理器 · Aegisub Style Manager")
        self.resize(760, 510)
        self.source_path = Path(source_path)
        self.project = project
        self.doc = assfile.load(self.source_path)
        if self.project:
            template_core.apply_project_styles(self.doc, self.project)
        self.saved_path: Path | None = None
        self.library_name = ""
        self.library: list[dict] = []
        self._dirty = False
        self._build()
        apply_desktop_style(self)
        self._reload_libraries()
        self._fill_side("right", self.doc.styles, 0)

    # ------------------------------------------------------------ UI
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        top = QHBoxLayout()
        top.addWidget(QLabel("可用样式库目录"))
        self.library_combo = QComboBox()
        self.library_combo.setMinimumWidth(260)
        self.library_combo.currentTextChanged.connect(self._on_library_changed)
        top.addWidget(self.library_combo, 1)
        self.btn_lib_new = QPushButton("新建")
        self.btn_lib_del = QPushButton("删除")
        top.addWidget(self.btn_lib_new)
        top.addWidget(self.btn_lib_del)
        top.addStretch(1)
        root.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(8)
        self.left = _Side("样式库")
        self.right = _Side("当前脚本")
        compact_list(self.left.list)
        compact_list(self.right.list)

        left_panel = QWidget()
        lp = QVBoxLayout(left_panel)
        lp.setContentsMargins(0, 0, 0, 0)
        lp.setSpacing(4)
        lp.addWidget(self.left, 1)
        self.btn_copy_to_script = QPushButton("复制到当前脚本 ->")
        lp.addWidget(self.btn_copy_to_script)
        lrow = QHBoxLayout()
        lrow.setSpacing(4)
        self.btn_left_new = QPushButton("新建(N)")
        self.btn_left_edit = QPushButton("编辑(E)")
        self.btn_left_copy = QPushButton("复制(C)")
        self.btn_left_del = QPushButton("删除(D)")
        for btn in (self.btn_left_new, self.btn_left_edit,
                    self.btn_left_copy, self.btn_left_del):
            lrow.addWidget(btn)
        lp.addLayout(lrow)

        right_panel = QWidget()
        rp = QVBoxLayout(right_panel)
        rp.setContentsMargins(0, 0, 0, 0)
        rp.setSpacing(4)
        rp.addWidget(self.right, 1)
        copy_lib_row = QHBoxLayout()
        copy_lib_row.setSpacing(4)
        self.btn_copy_to_lib = QPushButton("<- 复制到样式库")
        self.btn_import_script = QPushButton("从脚本中导入...")
        copy_lib_row.addWidget(self.btn_copy_to_lib, 1)
        copy_lib_row.addWidget(self.btn_import_script, 1)
        rp.addLayout(copy_lib_row)
        rrow = QHBoxLayout()
        rrow.setSpacing(4)
        self.btn_right_new = QPushButton("新建(N)")
        self.btn_right_edit = QPushButton("编辑(E)")
        self.btn_right_copy = QPushButton("复制(C)")
        self.btn_right_del = QPushButton("删除(D)")
        for btn in (self.btn_right_new, self.btn_right_edit,
                    self.btn_right_copy, self.btn_right_del):
            rrow.addWidget(btn)
        rp.addLayout(rrow)
        body.addWidget(left_panel, 1)
        body.addWidget(right_panel, 1)
        root.addLayout(body, 1)

        bottom = QHBoxLayout()
        self.status = QLabel(str(self.source_path))
        self.status.setStyleSheet("color:#8A909C; font-size:10.5px; font-family:Consolas;")
        bottom.addWidget(self.status, 1)
        self.btn_save = QPushButton("关闭" if self.project else "保存并关闭")
        self.btn_close = QPushButton("关闭")
        self.btn_save.setMinimumWidth(100)
        self.btn_save.setDefault(True)
        if self.project:
            self.btn_close.hide()
        bottom.addWidget(self.btn_close)
        bottom.addWidget(self.btn_save)
        root.addLayout(bottom)

        self.btn_lib_new.clicked.connect(self._new_library)
        self.btn_lib_del.clicked.connect(self._delete_library)
        self.btn_copy_to_script.clicked.connect(self._copy_to_script)
        self.btn_copy_to_lib.clicked.connect(self._copy_to_library)
        self.btn_import_script.clicked.connect(self._import_script)
        self.left.btn_up.clicked.connect(lambda: self._move("left", "up"))
        self.left.btn_down.clicked.connect(lambda: self._move("left", "down"))
        self.left.btn_top.clicked.connect(lambda: self._move("left", "top"))
        self.left.btn_bottom.clicked.connect(lambda: self._move("left", "bottom"))
        self.left.btn_sort.clicked.connect(lambda: self._sort("left"))
        self.right.btn_up.clicked.connect(lambda: self._move("right", "up"))
        self.right.btn_down.clicked.connect(lambda: self._move("right", "down"))
        self.right.btn_top.clicked.connect(lambda: self._move("right", "top"))
        self.right.btn_bottom.clicked.connect(lambda: self._move("right", "bottom"))
        self.right.btn_sort.clicked.connect(lambda: self._sort("right"))
        self.left.list.doubleClicked.connect(lambda _i: self._edit_side("left"))
        self.right.list.doubleClicked.connect(lambda _i: self._edit_side("right"))
        self.btn_left_new.clicked.connect(lambda: self._new_style("left"))
        self.btn_left_edit.clicked.connect(lambda: self._edit_side("left"))
        self.btn_left_copy.clicked.connect(lambda: self._copy_style("left"))
        self.btn_left_del.clicked.connect(lambda: self._delete_style("left"))
        self.btn_right_new.clicked.connect(lambda: self._new_style("right"))
        self.btn_right_edit.clicked.connect(lambda: self._edit_side("right"))
        self.btn_right_copy.clicked.connect(lambda: self._copy_style("right"))
        self.btn_right_del.clicked.connect(lambda: self._delete_style("right"))
        self.btn_save.clicked.connect(self._save_and_close)
        self.btn_close.clicked.connect(self.reject)

    # ------------------------------------------------------------ 库
    def _reload_libraries(self, select: str | None = None) -> None:
        names = style_lib.list_libraries()
        self.library_combo.blockSignals(True)
        self.library_combo.clear()
        self.library_combo.addItems(names)
        chosen = select if select in names else (self.library_name
                                                  if self.library_name in names
                                                  else names[0])
        self.library_combo.setCurrentText(chosen)
        self.library_combo.blockSignals(False)
        self._load_library(chosen)

    def _on_library_changed(self, name: str) -> None:
        if name:
            self._load_library(name)

    def _load_library(self, name: str) -> None:
        self.library_name = name
        self.library = style_lib.load_library(name)
        self._fill_side("left", self.library, 0)

    def _save_library(self) -> None:
        if self.library_name:
            style_lib.save_library(self.library_name, self.library)

    def _new_library(self) -> None:
        name, ok = QInputDialog.getText(self, "新建样式库", "样式库名称")
        if not ok or not str(name).strip():
            return
        created = style_lib.create_library(str(name).strip(), [])
        self.library_name = created
        self._reload_libraries(created)

    def _delete_library(self) -> None:
        if not self.library_name:
            return
        if QMessageBox.question(
                self, "删除样式库",
                f"删除样式库「{self.library_name}」？") != QMessageBox.Yes:
            return
        style_lib.delete_library(self.library_name)
        self.library_name = ""
        self._reload_libraries()

    # ------------------------------------------------------------ 列表
    def _fill_side(self, side: str, entries: list, select: int = 0) -> None:
        widget = self.left if side == "left" else self.right
        widget.list.blockSignals(True)
        widget.list.clear()
        for entry in entries:
            name = (entry.get("Name") if isinstance(entry, dict)
                    else entry.name) or "未命名"
            item = QListWidgetItem(name)
            item.setSizeHint(QSize(0, 23))
            widget.list.addItem(item)
        widget.list.blockSignals(False)
        if entries:
            widget.list.setCurrentRow(max(0, min(select, len(entries) - 1)))

    def _entries(self, side: str) -> list:
        return self.library if side == "left" else self.doc.styles

    def _selected(self, side: str) -> int:
        widget = self.left if side == "left" else self.right
        return widget.list.currentRow()

    def _refresh_side(self, side: str, select: int | None = None) -> None:
        entries = self._entries(side)
        self._fill_side(side, entries,
                        self._selected(side) if select is None else select)

    def _move(self, side: str, action: str) -> None:
        entries = self._entries(side)
        row = self._selected(side)
        if not (0 <= row < len(entries)):
            return
        if action == "up" and row > 0:
            entries[row - 1], entries[row] = entries[row], entries[row - 1]
            new = row - 1
        elif action == "down" and row < len(entries) - 1:
            entries[row + 1], entries[row] = entries[row], entries[row + 1]
            new = row + 1
        elif action == "top" and row > 0:
            entries.insert(0, entries.pop(row)); new = 0
        elif action == "bottom" and row < len(entries) - 1:
            entries.append(entries.pop(row)); new = len(entries) - 1
        else:
            return
        if side == "left":
            self._save_library()
        else:
            self._mark_script_changed()
        self._refresh_side(side, new)

    def _sort(self, side: str) -> None:
        entries = self._entries(side)
        entries.sort(key=lambda e: str(
            e.get("Name") if isinstance(e, dict) else e.name
        ).casefold())
        if side == "left":
            self._save_library()
        else:
            self._mark_script_changed()
        self._refresh_side(side, 0)

    def _unique_name(self, entries: list, base: str) -> str:
        name = base
        n = 2

        def current(entry) -> str:
            return (entry.get("Name") if isinstance(entry, dict)
                    else entry.name) or ""

        while any(current(x) == name for x in entries):
            name = f"{base} {n}"
            n += 1
        return name

    def _validate_style_name(self, name: str, entries: list,
                             skip_index: int = -1) -> str | None:
        name = str(name or "").strip()
        if not name:
            QMessageBox.warning(self, "样式管理器", "样式名称不能为空")
            return None
        if "," in name or "\n" in name or "\r" in name:
            QMessageBox.warning(self, "样式管理器", "样式名称不能包含英文逗号或换行符")
            return None
        for i, entry in enumerate(entries):
            if i == skip_index:
                continue
            cur = entry.name if hasattr(entry, "name") else entry.get("Name")
            if cur == name:
                QMessageBox.warning(self, "样式管理器", f"样式名已存在：{name}")
                return None
        return name

    def _new_style(self, side: str) -> None:
        entries = self._entries(side)
        values = _default_style(self._unique_name(entries, "新样式"))
        inserted_row = -1

        def apply(new_values: dict) -> bool:
            nonlocal inserted_row
            name = self._validate_style_name(
                new_values.get("Name") or "", entries, skip_index=inserted_row)
            if name is None:
                return False
            cleaned = dict(new_values)
            cleaned["Name"] = name
            if side == "left":
                if inserted_row < 0:
                    self.library.append(cleaned)
                    inserted_row = len(self.library) - 1
                else:
                    self.library[inserted_row] = cleaned
                self._save_library()
            else:
                if inserted_row < 0:
                    self.doc.styles.append(assfile.Style(cleaned))
                    inserted_row = len(self.doc.styles) - 1
                else:
                    self.doc.styles[inserted_row].values.update(cleaned)
                self._mark_script_changed()
            self._refresh_side(side, inserted_row)
            self.status.setText(f"已新建样式：{name}")
            return True

        dlg = StyleEditorDialog(
            values, self, apply,
            scope=("当前脚本（会应用到 main.ass）" if side == "right"
                   else "样式库（只保存到样式库）"))
        dlg.exec()
        if inserted_row >= 0:
            self._refresh_side(side, inserted_row)

    def _copy_style(self, side: str) -> None:
        entries = self._entries(side)
        row = self._selected(side)
        if not (0 <= row < len(entries)):
            return
        src = entries[row]
        src_name = (src.get("Name") if isinstance(src, dict) else src.name) or "样式"
        name = self._unique_name(entries, str(src_name))
        if side == "left":
            values = dict(src)
            values["Name"] = name
            self.library.append(values)
            self._save_library()
        else:
            cloned = src.clone(name) if hasattr(src, "clone") else assfile.Style(dict(src, Name=name))
            self.doc.styles.append(cloned)
            self._mark_script_changed()
        self._refresh_side(side, len(entries) - 1)

    def _delete_style(self, side: str) -> None:
        entries = self._entries(side)
        row = self._selected(side)
        if not (0 <= row < len(entries)):
            return
        if not entries:
            return
        entries.pop(row)
        if side == "left":
            self._save_library()
        else:
            self._mark_script_changed()
        self._refresh_side(side, min(row, len(entries) - 1))

    def _edit_side(self, side: str) -> None:
        entries = self._entries(side)
        row = self._selected(side)
        if not (0 <= row < len(entries)):
            return
        entry = entries[row]
        original_name = entry.name if side == "right" else (entry.get("Name") or "")
        values = dict(entry.values) if side == "right" else dict(entry)

        def apply(new_values: dict) -> bool:
            nonlocal original_name
            name = self._validate_style_name(
                new_values.get("Name") or "", entries, skip_index=row)
            if name is None:
                return False
            cleaned = dict(new_values)
            cleaned["Name"] = name
            if side == "left":
                self.library[row] = cleaned
                self._save_library()
            else:
                st = self.doc.styles[row]
                st.values.update(cleaned)
                if name != original_name:
                    for event in self.doc.events:
                        if event.style == original_name:
                            event.style = name
                    original_name = name
                self._mark_script_changed()
            self._refresh_side(side, row)
            suffix = "已保存到当前工程" if (side == "right" and self.project) else "已修改"
            self.status.setText(f"{suffix}样式：{name}")
            return True

        dlg = StyleEditorDialog(
            values, self, apply,
            scope=("当前脚本（会应用到 main.ass）" if side == "right"
                   else "样式库（只保存到样式库）"))
        dlg.exec()
        self._refresh_side(side, row)

    # ------------------------------------------------------------ 复制/导入
    def _copy_to_script(self) -> None:
        row = self._selected("left")
        if not (0 <= row < len(self.library)):
            return
        values = dict(self.library[row])
        values["Name"] = self._unique_name(self.doc.styles,
                                           values.get("Name") or "样式")
        self.doc.styles.append(assfile.Style(values))
        self._mark_script_changed()
        self._refresh_side("right", len(self.doc.styles) - 1)
        self.status.setText(f"已复制到当前脚本：{values['Name']}")

    def _copy_to_library(self) -> None:
        row = self._selected("right")
        if not (0 <= row < len(self.doc.styles)):
            return
        style = self.doc.styles[row]
        name = self._unique_name(self.library, style.name)
        values = dict(style.values)
        values["Name"] = name
        self.library.append(values)
        self._save_library()
        self._refresh_side("left", len(self.library) - 1)
        self.status.setText(f"已复制到样式库：{name}")

    def _import_script(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "从脚本导入样式", "", "ASS 脚本 (*.ass *.ASS);;所有文件 (*)")
        if not path:
            return
        try:
            other = assfile.load(Path(path))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "样式管理器", f"读取失败：{exc}")
            return
        if not other.styles:
            QMessageBox.warning(self, "样式管理器", "脚本中没有可导入的样式")
            return
        incoming: dict[str, dict] = {}
        order: list[str] = []
        for style in other.styles:
            name = str(style.name or "").strip()
            if not name:
                continue
            values = {key: str(style.values.get(key, "0"))
                      for key in assfile.STYLE_FIELDS}
            values["Name"] = name
            if name not in incoming:
                order.append(name)
            incoming[name] = values
        if not incoming:
            return
        # 完整覆盖同名样式，不生成“K1 2”之类残留；模板中的其它样式保留。
        merged: list[assfile.Style] = []
        used: set[str] = set()
        replaced = 0
        for style in self.doc.styles:
            name = style.name
            if name in incoming:
                if name in used:
                    continue
                merged.append(assfile.Style(dict(incoming[name])))
                used.add(name)
                replaced += 1
            else:
                merged.append(style)
        added = 0
        for name in order:
            if name in used:
                continue
            merged.append(assfile.Style(dict(incoming[name])))
            used.add(name)
            added += 1
        self.doc.styles = merged
        self._mark_script_changed()
        self._refresh_side("right", 0)
        self.status.setText(
            f"已导入 {len(incoming)} 个样式：覆盖 {replaced}，新增 {added}")
        self._persist_project_styles()

    def _mark_script_changed(self) -> None:
        self._dirty = True
        if self.project:
            self.status.setText("样式已保存到当前工程（应用模板后生效）")
        else:
            self.status.setText("当前脚本样式已修改（保存后生效）")
        self._persist_project_styles()

    def _persist_project_styles(self) -> bool:
        """把当前脚本样式立即写入工程数据；不写安装包模板。"""
        if not self.project:
            return False
        template_core.store_project_styles(self.project, self.doc.styles)
        try:
            projects.save(self.project)
        except OSError as exc:
            QMessageBox.warning(self, "样式管理器", f"保存工程失败：{exc}")
            return False
        self.saved_path = self.source_path
        self._dirty = False
        return True

    # ------------------------------------------------------------ 保存
    def _save_script(self) -> bool:
        if self.project:
            return self._persist_project_styles()
        try:
            assfile.save(self.doc, self.source_path)
        except OSError as exc:
            QMessageBox.warning(self, "样式管理器", f"保存失败：{exc}")
            return False
        self.saved_path = self.source_path
        self._dirty = False
        return True

    def _save_and_close(self) -> None:
        if self._save_script():
            self.accept()

    def reject(self) -> None:  # noqa: N802
        if not self.project and self._dirty:
            box = QMessageBox(self)
            box.setWindowTitle("样式管理器")
            box.setIcon(QMessageBox.Question)
            box.setText("当前脚本样式有未保存的修改，是否保存？")
            box.setStandardButtons(
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            box.setDefaultButton(QMessageBox.Save)
            choice = box.exec()
            if choice == QMessageBox.Save:
                if self._save_script():
                    self.accept()
                return
            if choice == QMessageBox.Cancel:
                return
        super().reject()

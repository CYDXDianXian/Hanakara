"""样式管理器：项目内聚焦当前启用轨道的「区域 | 样式 | 附属样式」表；独立模式编辑脚本样式。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QTableWidget, QVBoxLayout,
    QWidget,
)

from core import (
    assfile, colors, projects, styles as style_lib, template as template_core,
)
from . import dialogs
from .miuix import MiuixComboBox
from .style_editor import StyleEditorDialog
from .widgets import Card, button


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


class _StyleCellTile(QFrame):
    """表格单元格内的可点击 Miuix 样式块。"""

    editRequested = Signal(str, bool)  # style_name, is_translation

    def __init__(self, style_name: str, style_obj: assfile.Style | None,
                 is_translation: bool = False):
        super().__init__()
        self.style_name = style_name
        self.is_translation = is_translation

        if not style_name:
            lay = QHBoxLayout(self)
            lay.setContentsMargins(12, 8, 12, 8)
            empty = QLabel("未启用翻译样式")
            empty.setStyleSheet("color:#A6ABB5; font-size:12px;")
            lay.addWidget(empty)
            lay.addStretch(1)
            return

        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("StyleTile")
        self.setStyleSheet(
            "QFrame#StyleTile { background:#F7F8FB; border:1px solid #EAEDF3;"
            " border-radius:11px; }"
            "QFrame#StyleTile:hover { background:#EEF4FF; border-color:#C7D9FF; }")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 10, 8)
        lay.setSpacing(10)

        dot = QLabel()
        dot.setFixedSize(12, 12)
        if style_obj is not None:
            qc = colors.ass_to_qcolor(
                style_obj.values.get("PrimaryColour") or "&H00FFFFFF&")
            dot.setStyleSheet(
                f"background:{qc.name()}; border:1px solid #B9C0CC; border-radius:6px;")
        else:
            dot.setStyleSheet(
                "background:#FDF3E4; border:1px solid #E9A13B; border-radius:6px;")
        lay.addWidget(dot, 0, Qt.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setSpacing(1)
        name_lbl = QLabel(style_name)
        name_lbl.setStyleSheet("color:#1E2430; font-size:13px; font-weight:600;")
        info_col.addWidget(name_lbl)

        if style_obj is not None:
            font = str(style_obj.values.get("Fontname") or "").strip() or "Default"
            size = str(style_obj.values.get("Fontsize") or "0").strip()
            meta_text = f"{font} · {size}pt"
            meta_color = "#7E8594"
        else:
            meta_text = "脚本中缺失（点击创建并编辑）"
            meta_color = "#B4761B"
        meta_lbl = QLabel(meta_text)
        meta_lbl.setStyleSheet(f"color:{meta_color}; font-size:11px;")
        info_col.addWidget(meta_lbl)
        lay.addLayout(info_col, 1)

        btn = QPushButton("编辑" if style_obj is not None else "创建")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedSize(52, 26)
        btn.setStyleSheet(
            "QPushButton { background:#FFFFFF; border:1px solid #DDE2EC;"
            " border-radius:8px; color:#2A2F3A; font-size:11.5px; }"
            "QPushButton:hover { background:#3482FF; border-color:#3482FF; color:#FFFFFF; }")
        btn.clicked.connect(
            lambda _=False: self.editRequested.emit(self.style_name, self.is_translation))
        lay.addWidget(btn, 0, Qt.AlignVCenter)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if (self.style_name and event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.editRequested.emit(self.style_name, self.is_translation)
        super().mouseReleaseEvent(event)


class StyleManagerDialog(dialogs.MiuixDialog):
    """项目内只展示启用轨道与样式对；独立模式提供脚本样式列表。"""

    def __init__(self, source_path: Path, project: dict | None = None, parent=None):
        subtitle = ("仅展示当前工程已启用的歌词区域与绑定样式；完整样式库请到「设置 → 样式库管理」。"
                    if project else "查看与编辑当前 ASS 脚本样式")
        super().__init__(
            parent,
            title="样式管理器",
            subtitle=subtitle,
            surface="root",
            resizable=True,
        )
        self.resize(840, 540)
        self.setMinimumSize(720, 440)
        self.source_path = Path(source_path)
        self.project = project
        self.doc = assfile.load(self.source_path)
        if self.project:
            template_core.apply_project_styles(self.doc, self.project)
        self.saved_path: Path | None = None
        self._dirty = False
        self.bindings_changed = False
        self._track_bindings: list[dict] = []

        if self.project:
            self._build_project_ui()
            self._reload_library_combo()
            self._refresh_project_table()
        else:
            self._build_standalone_ui()
            self._refresh_standalone_list(0)

    # ------------------------------------------------------------ 项目模式 UI
    def _build_project_ui(self) -> None:
        bar_card = Card()
        bar_card.v.setContentsMargins(14, 10, 14, 10)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("从样式库套用"))
        self.lib_combo = MiuixComboBox()
        self.lib_combo.setMinimumWidth(180)
        bar.addWidget(self.lib_combo)

        self.btn_apply_lib = button("套用匹配样式", "Secondary")
        self.btn_import_script = button("从脚本导入…", "Secondary")
        self.btn_fill_missing = button("补齐缺失样式", "Secondary")
        self.btn_open_settings = button("绑定与样式库…", "Ghost")

        self.btn_apply_lib.clicked.connect(self._apply_library_to_active)
        self.btn_import_script.clicked.connect(self._import_script)
        self.btn_fill_missing.clicked.connect(self._fill_missing_active_styles)
        self.btn_open_settings.clicked.connect(self._open_settings_dialog)

        bar.addWidget(self.btn_apply_lib)
        bar.addWidget(self.btn_import_script)
        bar.addStretch(1)
        bar.addWidget(self.btn_fill_missing)
        bar.addWidget(self.btn_open_settings)
        bar_card.v.addLayout(bar)
        self.body.addWidget(bar_card)

        table_card = Card()
        table_card.v.setContentsMargins(14, 12, 14, 12)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["区域", "样式", "附属样式"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setShowGrid(True)
        self.table.setStyleSheet(
            "QTableWidget { background:#FFFFFF; border:1px solid #EAEDF3;"
            " border-radius:14px; gridline-color:#EEF0F5; }"
            "QHeaderView::section { background:#F7F8FA; border:none;"
            " border-bottom:1px solid #ECEEF3; color:#6E7480;"
            " font-size:12px; font-weight:600; padding:8px 10px; }")
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setSectionsClickable(False)
        hdr.setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 176)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        table_card.v.addWidget(self.table, 1)
        self.body.addWidget(table_card, 1)

        bottom = QHBoxLayout()
        self.status = QLabel("点击任意样式卡片即可修改；改动即时保存到当前工程。")
        self.status.setStyleSheet("color:#7E8594; font-size:12px;")
        bottom.addWidget(self.status, 1)
        self.btn_save = button("关闭", "Primary")
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._save_and_close)
        bottom.addWidget(self.btn_save)
        self.body.addLayout(bottom)

    def _reload_library_combo(self) -> None:
        names = style_lib.list_libraries()
        cur = self.lib_combo.currentText()
        self.lib_combo.blockSignals(True)
        self.lib_combo.clear()
        self.lib_combo.addItems(names)
        if cur in names:
            self.lib_combo.setCurrentText(cur)
        self.lib_combo.blockSignals(False)

    def _style_map(self) -> dict[str, assfile.Style]:
        return {st.name: st for st in self.doc.styles}

    def _active_style_names(self) -> tuple[set[str], set[str]]:
        main_names: set[str] = set()
        trans_names: set[str] = set()
        for info in self._track_bindings:
            for s in info.get("styles") or []:
                if str(s or "").strip():
                    main_names.add(str(s).strip())
            for ts in info.get("trans_styles") or []:
                if str(ts or "").strip():
                    trans_names.add(str(ts).strip())
        return main_names, trans_names

    def _refresh_project_table(self) -> None:
        self._track_bindings = template_core.project_track_bindings(self.project)
        style_map = self._style_map()

        self.table.clearSpans()
        self.table.setRowCount(0)

        missing_any = False
        for info in self._track_bindings:
            styles = list(info.get("styles") or ["K1"])
            trans = list(info.get("trans_styles") or [])
            n = max(1, len(styles))
            start_row = self.table.rowCount()
            for layer_idx in range(n):
                row = self.table.rowCount()
                self.table.insertRow(row)
                self.table.setRowHeight(row, 64)

                s_name = str(styles[layer_idx] if layer_idx < len(styles) else "").strip()
                t_name = str(trans[layer_idx] if layer_idx < len(trans) else "").strip()
                s_obj = style_map.get(s_name) if s_name else None
                t_obj = style_map.get(t_name) if t_name else None
                if (s_name and s_obj is None) or (t_name and t_obj is None):
                    missing_any = True

                tile_main = _StyleCellTile(s_name, s_obj, is_translation=False)
                tile_main.editRequested.connect(self._edit_active_style)
                wrap_main = QWidget()
                wm = QHBoxLayout(wrap_main)
                wm.setContentsMargins(6, 6, 6, 6)
                wm.addWidget(tile_main)
                self.table.setCellWidget(row, 1, wrap_main)

                tile_trans = _StyleCellTile(t_name, t_obj, is_translation=True)
                tile_trans.editRequested.connect(self._edit_active_style)
                wrap_trans = QWidget()
                wt = QHBoxLayout(wrap_trans)
                wt.setContentsMargins(6, 6, 6, 6)
                wt.addWidget(tile_trans)
                self.table.setCellWidget(row, 2, wrap_trans)

            if n > 1:
                self.table.setSpan(start_row, 0, n, 1)
            region = QWidget()
            rlay = QVBoxLayout(region)
            rlay.setContentsMargins(10, 6, 10, 6)
            rlay.setAlignment(Qt.AlignCenter)
            rlay.setSpacing(3)
            title = QLabel(str(info.get("page_name") or "主词"))
            title.setAlignment(Qt.AlignCenter)
            title.setStyleSheet("color:#1E2430; font-size:14px; font-weight:700;")
            sub = QLabel("双层交错" if info.get("mode") != "single" else "单层")
            sub.setAlignment(Qt.AlignCenter)
            sub.setStyleSheet("color:#8A909C; font-size:11px;")
            rlay.addWidget(title)
            rlay.addWidget(sub)
            self.table.setCellWidget(start_row, 0, region)

        self.btn_fill_missing.setVisible(missing_any)

    def _ensure_style_exists(self, name: str, is_translation: bool) -> assfile.Style:
        existing = self.doc.style(name)
        if existing is not None:
            return existing
        template_core._ensure_bound_styles(
            self.doc,
            set() if is_translation else {name},
            {name} if is_translation else set(),
            None,
        )
        created = self.doc.style(name)
        if created is None:
            created = assfile.Style(_default_style(name))
            self.doc.styles.append(created)
        self._mark_script_changed()
        return created

    def _edit_active_style(self, style_name: str, is_translation: bool) -> None:
        name = str(style_name or "").strip()
        if not name:
            return
        style = self._ensure_style_exists(name, is_translation)
        original_name = style.name
        values = dict(style.values)

        def apply(new_values: dict) -> bool:
            nonlocal original_name
            new_name = self._validate_style_name(
                new_values.get("Name") or "", self.doc.styles,
                skip_index=self.doc.styles.index(style))
            if new_name is None:
                return False
            cleaned = {k: str(new_values.get(k, "0")) for k in assfile.STYLE_FIELDS}
            cleaned["Name"] = new_name
            style.values.update(cleaned)
            if new_name != original_name:
                for ev in self.doc.events:
                    if ev.style == original_name:
                        ev.style = new_name
                original_name = new_name
            self._mark_script_changed()
            self._refresh_project_table()
            self.status.setText(f"已保存到当前工程：{new_name}")
            return True

        StyleEditorDialog(
            values, self, apply,
            scope="当前工程（应用模板后生效）").exec()
        self._refresh_project_table()

    def _apply_library_to_active(self) -> None:
        lib_name = self.lib_combo.currentText().strip()
        if not lib_name:
            return
        lib_styles = {str(s.get("Name") or ""): s for s in style_lib.load_library(lib_name)
                      if str(s.get("Name") or "").strip()}
        main_names, trans_names = self._active_style_names()
        active = main_names | trans_names
        if not active:
            return
        matched = 0
        for name in sorted(active):
            src = lib_styles.get(name)
            if src is None:
                continue
            vals = {k: str(src.get(k, "0")) for k in assfile.STYLE_FIELDS}
            vals["Name"] = name
            existing = self.doc.style(name)
            if existing is not None:
                existing.values = vals
            else:
                self.doc.styles.append(assfile.Style(vals))
            matched += 1
        if matched:
            self._mark_script_changed()
            self._refresh_project_table()
            self.status.setText(f"已从「{lib_name}」套用 {matched} 个启用样式")
        else:
            dialogs.show_info(
                self, "套用样式库",
                f"样式库「{lib_name}」里没有与当前启用样式同名的条目。")

    def _fill_missing_active_styles(self) -> None:
        main_names, trans_names = self._active_style_names()
        added = template_core._ensure_bound_styles(
            self.doc, main_names, trans_names, None)
        if added:
            self._mark_script_changed()
            self._refresh_project_table()
            self.status.setText("已补齐缺失样式：" + "、".join(added))

    def _open_settings_dialog(self) -> None:
        from .settings_dialog import SettingsDialog  # noqa: PLC0415

        dlg = SettingsDialog(
            self, initial_tab="bindings",
            available_styles=[st.name for st in self.doc.styles])
        dlg.exec()
        if dlg.saved or dlg.styles_changed:
            self.bindings_changed = True
            self._reload_library_combo()
            self._refresh_project_table()
            self.status.setText("绑定规则或样式库已更新")

    # ------------------------------------------------------------ 独立模式 UI
    def _build_standalone_ui(self) -> None:
        card = Card("当前脚本样式")
        self.list = QListWidget()
        self.list.doubleClicked.connect(lambda _i: self._edit_standalone())
        card.v.addWidget(self.list, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_new = button("新建", "Secondary")
        self.btn_edit = button("编辑", "Secondary")
        self.btn_copy = button("复制", "Secondary")
        self.btn_del = button("删除", "Ghost")
        self.btn_import_script = button("从脚本导入…", "Secondary")
        self.btn_new.clicked.connect(self._new_standalone)
        self.btn_edit.clicked.connect(self._edit_standalone)
        self.btn_copy.clicked.connect(self._copy_standalone)
        self.btn_del.clicked.connect(self._del_standalone)
        self.btn_import_script.clicked.connect(self._import_script)
        for btn in (self.btn_new, self.btn_edit, self.btn_copy,
                    self.btn_del, self.btn_import_script):
            row.addWidget(btn)
        row.addStretch(1)
        card.v.addLayout(row)
        self.body.addWidget(card, 1)

        bottom = QHBoxLayout()
        self.status = QLabel(str(self.source_path))
        self.status.setStyleSheet("color:#7E8594; font-size:11.5px;")
        bottom.addWidget(self.status, 1)
        self.btn_close = button("关闭", "Secondary")
        self.btn_save = button("保存并关闭", "Primary")
        self.btn_save.setDefault(True)
        self.btn_close.clicked.connect(self.reject)
        self.btn_save.clicked.connect(self._save_and_close)
        bottom.addWidget(self.btn_close)
        bottom.addWidget(self.btn_save)
        self.body.addLayout(bottom)

    def _refresh_standalone_list(self, select: int = 0) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for st in self.doc.styles:
            item = QListWidgetItem(st.name or "未命名")
            item.setSizeHint(QSize(0, 28))
            self.list.addItem(item)
        self.list.blockSignals(False)
        if self.doc.styles:
            self.list.setCurrentRow(max(0, min(select, len(self.doc.styles) - 1)))

    def _new_standalone(self) -> None:
        values = _default_style(self._unique_name(self.doc.styles, "新样式"))
        inserted = -1

        def apply(new_vals: dict) -> bool:
            nonlocal inserted
            name = self._validate_style_name(
                new_vals.get("Name") or "", self.doc.styles, inserted)
            if name is None:
                return False
            cleaned = {k: str(new_vals.get(k, "0")) for k in assfile.STYLE_FIELDS}
            cleaned["Name"] = name
            if inserted < 0:
                self.doc.styles.append(assfile.Style(cleaned))
                inserted = len(self.doc.styles) - 1
            else:
                self.doc.styles[inserted].values.update(cleaned)
            self._mark_script_changed()
            self._refresh_standalone_list(inserted)
            return True

        StyleEditorDialog(values, self, apply, scope="当前脚本").exec()

    def _edit_standalone(self) -> None:
        row = self.list.currentRow()
        if not (0 <= row < len(self.doc.styles)):
            return
        st = self.doc.styles[row]
        original_name = st.name

        def apply(new_vals: dict) -> bool:
            nonlocal original_name
            name = self._validate_style_name(
                new_vals.get("Name") or "", self.doc.styles, row)
            if name is None:
                return False
            cleaned = {k: str(new_vals.get(k, "0")) for k in assfile.STYLE_FIELDS}
            cleaned["Name"] = name
            st.values.update(cleaned)
            if name != original_name:
                for ev in self.doc.events:
                    if ev.style == original_name:
                        ev.style = name
                original_name = name
            self._mark_script_changed()
            self._refresh_standalone_list(row)
            return True

        StyleEditorDialog(dict(st.values), self, apply, scope="当前脚本").exec()

    def _copy_standalone(self) -> None:
        row = self.list.currentRow()
        if not (0 <= row < len(self.doc.styles)):
            return
        src = self.doc.styles[row]
        name = self._unique_name(self.doc.styles, src.name or "样式")
        self.doc.styles.append(src.clone(name))
        self._mark_script_changed()
        self._refresh_standalone_list(len(self.doc.styles) - 1)

    def _del_standalone(self) -> None:
        row = self.list.currentRow()
        if not (0 <= row < len(self.doc.styles)):
            return
        self.doc.styles.pop(row)
        self._mark_script_changed()
        self._refresh_standalone_list(min(row, len(self.doc.styles) - 1))

    # ------------------------------------------------------------ 通用逻辑
    @staticmethod
    def _unique_name(entries: list, base: str) -> str:
        name = base
        n = 2
        while any((x.name if hasattr(x, "name") else x.get("Name")) == name
                  for x in entries):
            name = f"{base} {n}"
            n += 1
        return name

    def _validate_style_name(self, name: str, entries: list,
                             skip_index: int = -1) -> str | None:
        name = str(name or "").strip()
        if not name:
            dialogs.show_warning(self, "样式管理器", "样式名称不能为空")
            return None
        if "," in name or "\n" in name or "\r" in name:
            dialogs.show_warning(self, "样式管理器", "样式名称不能包含英文逗号或换行符")
            return None
        for i, entry in enumerate(entries):
            if i == skip_index:
                continue
            cur = entry.name if hasattr(entry, "name") else entry.get("Name")
            if cur == name:
                dialogs.show_warning(self, "样式管理器", f"样式名已存在：{name}")
                return None
        return name

    def _import_script(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "从脚本导入样式", "", "ASS 脚本 (*.ass *.ASS);;所有文件 (*)")
        if not path:
            return
        try:
            other = assfile.load(Path(path))
        except Exception as exc:  # noqa: BLE001
            dialogs.show_warning(self, "样式管理器", f"读取失败：{exc}")
            return
        if not other.styles:
            dialogs.show_warning(self, "样式管理器", "脚本中没有可导入的样式")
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
        if self.project:
            self._refresh_project_table()
        else:
            self._refresh_standalone_list(0)
        self.status.setText(
            f"已导入 {len(incoming)} 个样式：覆盖 {replaced}，新增 {added}")

    def _mark_script_changed(self) -> None:
        self._dirty = True
        if self.project:
            self.status.setText("样式已保存到当前工程（重新应用模板后生效）")
            self._persist_project_styles()
        else:
            self.status.setText("当前脚本样式已修改（保存后生效）")

    def _persist_project_styles(self) -> bool:
        if not self.project:
            return False
        template_core.store_project_styles(self.project, self.doc.styles)
        try:
            projects.save(self.project)
        except OSError as exc:
            dialogs.show_warning(self, "样式管理器", f"保存工程失败：{exc}")
            return False
        self.saved_path = self.source_path
        self._dirty = False
        return True

    def _save_script(self) -> bool:
        if self.project:
            return self._persist_project_styles()
        try:
            assfile.save(self.doc, self.source_path)
        except OSError as exc:
            dialogs.show_warning(self, "样式管理器", f"保存失败：{exc}")
            return False
        self.saved_path = self.source_path
        self._dirty = False
        return True

    def _save_and_close(self) -> None:
        if self._save_script():
            self.accept()

    def reject(self) -> None:  # noqa: N802
        if not self.project and self._dirty:
            choice = dialogs.ask_choice(
                self, "样式管理器", "当前脚本样式有未保存的修改，是否保存？",
                [("cancel", "取消", "Ghost"),
                 ("discard", "不保存", "Secondary"),
                 ("save", "保存", "Primary")])
            if choice == "save":
                if self._save_script():
                    self.accept()
                return
            if choice != "discard":
                return
        super().reject()

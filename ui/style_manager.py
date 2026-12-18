"""样式管理器：项目内聚焦当前启用轨道的「区域 | 样式 | 附属样式」表；独立模式编辑脚本样式。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QStackedWidget,
    QTableWidget, QVBoxLayout, QWidget,
)

from core import (
    assfile, colors, projects, settings as app_settings, styles as style_lib,
    template as template_core,
)
from . import dialogs
from .miuix import MiuixComboBox
from .style_creator import StyleCreatorDialog
from .style_editor import StyleEditorDialog
from .widgets import Card, Segmented, button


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
            meta_text = "脚本中缺失，点击创建并编辑"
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
    def __init__(self, source_path: Path, project: dict | None = None, parent=None):
        subtitle = "当前工程已启用的样式" if project else "当前 ASS 脚本样式"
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
            self._refresh_functional_panel()
        else:
            self._build_standalone_ui()
            self._refresh_standalone_list(0)

    # ------------------------------------------------------------ 项目模式 UI
    def _build_project_ui(self) -> None:
        seg_row = QHBoxLayout()
        seg_row.setSpacing(10)
        self.scope_seg = Segmented(["启用轨道样式", "功能性样式"], "启用轨道样式")
        self.scope_seg.changed.connect(
            lambda val: self.project_stack.setCurrentIndex(0 if val == "启用轨道样式" else 1))
        seg_row.addWidget(self.scope_seg)
        seg_hint = QLabel("Intro / 演唱者 / 播放器 / Default 等功能性样式已隔离保护，不可删除或改名")
        seg_hint.setStyleSheet("color:#8A909C; font-size:12px;")
        seg_row.addWidget(seg_hint, 1)
        self.body.addLayout(seg_row)

        self.project_stack = QStackedWidget()
        self.body.addWidget(self.project_stack, 1)

        # Page 0: 启用轨道样式
        page_active = QWidget()
        active_lay = QVBoxLayout(page_active)
        active_lay.setContentsMargins(0, 0, 0, 0)
        active_lay.setSpacing(10)

        bar_card = Card()
        bar_card.v.setContentsMargins(14, 10, 14, 10)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("从样式库套用"))
        self.lib_combo = MiuixComboBox()
        self.lib_combo.setMinimumWidth(160)
        bar.addWidget(self.lib_combo)

        self.btn_apply_lib = button("套用匹配样式", "Secondary")
        self.btn_create_style = button("新建样式…", "Secondary")
        self.btn_open_settings = button("样式组与设置…", "Ghost")

        self.btn_apply_lib.clicked.connect(self._apply_library_to_active)
        self.btn_create_style.clicked.connect(self._create_project_style)
        self.btn_open_settings.clicked.connect(self._open_settings_dialog)

        bar.addWidget(self.btn_apply_lib)
        bar.addWidget(self.btn_create_style)
        bar.addStretch(1)
        bar.addWidget(self.btn_open_settings)
        bar_card.v.addLayout(bar)
        active_lay.addWidget(bar_card)

        split = QHBoxLayout()
        split.setSpacing(10)

        # 左栏：工程歌词组（主词 / 和声 / 对唱...）
        left_card = Card("歌词组（当前工程轨道）")
        left_card.v.setContentsMargins(14, 10, 14, 12)
        left_card.v.setSpacing(8)
        self.lyric_group_list = QListWidget()
        self.lyric_group_list.setStyleSheet(
            "QListWidget { background:#F8F9FC; border:1px solid #EAEDF3; border-radius:10px; padding:4px; }"
            "QListWidget::item { padding:8px 10px; border-radius:7px; color:#1E2430; }"
            "QListWidget::item:selected { background:#EAF1FF; color:#1E4EC7; font-weight:600; }")
        self.lyric_group_list.currentRowChanged.connect(self._on_lyric_group_selected)
        left_card.v.addWidget(self.lyric_group_list, 1)
        split.addWidget(left_card, 4)

        # 右栏：解耦样式组（主词 / 歌词2 / 自定义...）
        right_card = Card("样式组（独立复用 · 主词 / 歌词2…）")
        right_card.v.setContentsMargins(14, 10, 14, 12)
        right_card.v.setSpacing(8)
        self.style_group_list = QListWidget()
        self.style_group_list.setStyleSheet(
            "QListWidget { background:#F8F9FC; border:1px solid #EAEDF3; border-radius:10px; padding:4px; }"
            "QListWidget::item { padding:8px 10px; border-radius:7px; color:#1E2430; }"
            "QListWidget::item:selected { background:#EAF1FF; color:#1E4EC7; font-weight:600; }")
        self.style_group_list.itemDoubleClicked.connect(lambda _i: self._bind_selected_style_group())
        right_card.v.addWidget(self.style_group_list, 1)

        rg_ops = QHBoxLayout()
        rg_ops.setSpacing(8)
        self.btn_bind_style_group = button("应用到所选歌词组", "Primary")
        self.btn_unbind_style_group = button("解除绑定", "Ghost")
        self.btn_edit_style_group = button("编辑样式组", "Secondary")
        self.btn_bind_style_group.setFixedHeight(28)
        self.btn_unbind_style_group.setFixedHeight(28)
        self.btn_edit_style_group.setFixedHeight(28)
        self.btn_bind_style_group.clicked.connect(self._bind_selected_style_group)
        self.btn_unbind_style_group.clicked.connect(self._unbind_selected_lyric_group)
        self.btn_edit_style_group.clicked.connect(self._edit_selected_style_group)
        rg_ops.addWidget(self.btn_bind_style_group)
        rg_ops.addWidget(self.btn_unbind_style_group)
        rg_ops.addWidget(self.btn_edit_style_group)
        rg_ops.addStretch(1)
        right_card.v.addLayout(rg_ops)
        split.addWidget(right_card, 5)

        active_lay.addLayout(split, 1)
        self.project_stack.addWidget(page_active)

        # Page 1: 功能性样式
        func_scroll = QScrollArea()
        func_scroll.setWidgetResizable(True)
        func_scroll.setFrameShape(QFrame.NoFrame)
        func_scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")
        func_body = QWidget()
        func_body.setStyleSheet("background:transparent;")
        self.func_lay = QVBoxLayout(func_body)
        self.func_lay.setContentsMargins(0, 0, 4, 0)
        self.func_lay.setSpacing(10)
        self.func_lay.addStretch(1)
        func_scroll.setWidget(func_body)
        self.project_stack.addWidget(func_scroll)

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

    def _collect_style_groups(self) -> list[dict]:
        """从全局 style_groups 读取解耦后的样式组列表（默认主词 + 自定义组）。"""
        groups_map = app_settings.load_style_groups()
        ordered_names: list[str] = []
        if "主词" in groups_map:
            ordered_names.append("主词")
        for gname in groups_map:
            if gname not in ordered_names:
                ordered_names.append(gname)
        groups: list[dict] = []
        for gname in ordered_names:
            rule = groups_map[gname]
            groups.append({
                "group_name": gname,
                "mode": rule.get("mode", "dual"),
                "styles": list(rule.get("styles") or []),
                "no_trans_styles": list(rule.get("no_trans_styles") or []),
                "trans_styles": list(rule.get("trans_styles") or []),
                "countdown": bool(rule.get("countdown", False)),
            })
        return groups

    def _match_style_group_name(self, styles: list[str], groups: list[dict]) -> str:
        target = tuple(styles or [])
        for grp in groups:
            if tuple(grp.get("styles") or []) == target:
                return str(grp["group_name"])
        return " / ".join(styles) if styles else "未绑定"

    def _refresh_project_table(self) -> None:
        self._track_bindings = template_core.project_track_bindings(self.project)
        self._style_groups = self._collect_style_groups()

        cur_lyric_row = max(0, self.lyric_group_list.currentRow())
        self.lyric_group_list.blockSignals(True)
        self.lyric_group_list.clear()
        for info in self._track_bindings:
            pname = str(info.get("page_name") or "主词")
            if not info.get("bound"):
                label = f"{pname}   →   未绑定"
            else:
                matched = str(info.get("style_group") or "").strip() or self._match_style_group_name(
                    list(info.get("styles") or []), self._style_groups)
                mode_txt = "双行" if info.get("mode") != "single" else "单行"
                label = f"{pname}   [{mode_txt}]   →   {matched}"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, info)
            item.setSizeHint(QSize(0, 38))
            self.lyric_group_list.addItem(item)
        self.lyric_group_list.blockSignals(False)

        self.style_group_list.blockSignals(True)
        self.style_group_list.clear()
        for grp in self._style_groups:
            st_str = " / ".join(grp.get("styles") or [])
            nt_list = grp.get("no_trans_styles") or []
            nt_str = (" / ".join(nt_list)) if nt_list else "沿用主样式"
            item = QListWidgetItem(f"{grp['group_name']}   ·   {st_str}  （无译：{nt_str}）")
            item.setData(Qt.UserRole, grp)
            item.setSizeHint(QSize(0, 38))
            self.style_group_list.addItem(item)
        self.style_group_list.blockSignals(False)

        if self.lyric_group_list.count():
            row = min(cur_lyric_row, self.lyric_group_list.count() - 1)
            self.lyric_group_list.setCurrentRow(row)
            self._on_lyric_group_selected(row)

    def _on_lyric_group_selected(self, row: int) -> None:
        item = self.lyric_group_list.item(row)
        if item is None:
            self.btn_unbind_style_group.setEnabled(False)
            return
        info = item.data(Qt.UserRole) or {}
        can_unbind = int(info.get("page_index", 0) or 0) != 0 and bool(info.get("bound"))
        self.btn_unbind_style_group.setEnabled(can_unbind)
        if not info.get("bound"):
            return
        target_name = str(info.get("style_group") or "").strip()
        target_styles = tuple(info.get("styles") or [])
        for i in range(self.style_group_list.count()):
            grp = self.style_group_list.item(i).data(Qt.UserRole) or {}
            if (target_name and grp.get("group_name") == target_name) or (
                not target_name and tuple(grp.get("styles") or []) == target_styles
            ):
                self.style_group_list.setCurrentRow(i)
                return

    def _bind_selected_style_group(self) -> None:
        l_item = self.lyric_group_list.currentItem()
        r_item = self.style_group_list.currentItem()
        if l_item is None or r_item is None:
            return
        info = l_item.data(Qt.UserRole) or {}
        grp = r_item.data(Qt.UserRole) or {}
        page_name = str(info.get("page_name") or "主词").strip() or "主词"
        group_name = str(grp.get("group_name") or "主词").strip() or "主词"
        if isinstance(self.project, dict):
            mapping = self.project.setdefault("page_style_groups", {})
            mapping[page_name] = group_name
            try:
                projects.save(self.project)
            except OSError as exc:
                dialogs.show_warning(self, "样式管理器", f"保存工程失败：{exc}")
        self.bindings_changed = True
        self._refresh_project_table()
        self.status.setText(f"已将「{page_name}」绑定到「{group_name}」")

    def _unbind_selected_lyric_group(self) -> None:
        l_item = self.lyric_group_list.currentItem()
        if l_item is None:
            return
        info = l_item.data(Qt.UserRole) or {}
        if int(info.get("page_index", 0) or 0) == 0:
            self.status.setText("「主词」为默认基础页，不可解除绑定")
            return
        page_name = str(info.get("page_name") or "").strip()
        if isinstance(self.project, dict) and isinstance(self.project.get("page_style_groups"), dict):
            self.project["page_style_groups"].pop(page_name, None)
            try:
                projects.save(self.project)
            except OSError as exc:
                dialogs.show_warning(self, "样式管理器", f"保存工程失败：{exc}")
        self.bindings_changed = True
        self._refresh_project_table()
        self.status.setText(f"已解除「{page_name}」的样式组绑定")

    def _edit_selected_style_group(self) -> None:
        r_item = self.style_group_list.currentItem()
        if r_item is None:
            return
        grp = r_item.data(Qt.UserRole) or {}
        style_map = {st.name: dict(st.values) for st in self.doc.styles}
        dlg = StyleCreatorDialog(
            existing_names=set(style_map.keys()),
            base_main=style_map.get("K1"),
            base_trans=style_map.get("K1翻译"),
            edit_group={
                "track_name": grp.get("group_name", "歌词组"),
                "mode": grp.get("mode", "dual"),
                "styles": list(grp.get("styles") or []),
                "no_trans_styles": list(grp.get("no_trans_styles") or []),
                "style_map": style_map,
            },
            parent=self,
        )
        if not dlg.exec():
            return
        created = dlg.result_styles()
        if not created:
            return
        for vals in created:
            existing = self.doc.style(vals["Name"])
            if existing is not None:
                existing.values.update(vals)
            else:
                self.doc.styles.append(assfile.Style(vals))
            style_lib.add_or_replace(vals)
        group_name = str(grp.get("group_name") or "").strip()
        if group_name:
            no_trans_names = [
                v["Name"] for v in created if v["Name"].endswith("无翻译")
            ]
            main_names = [
                v["Name"] for v in created
                if not v["Name"].endswith("翻译") and not v["Name"].endswith("无翻译")
            ]
            if main_names:
                data = app_settings.load()
                groups_map = app_settings.load_style_groups(data)
                prev_grp = groups_map.get(group_name) or {}
                groups_map[group_name] = app_settings.normalize_style_group({
                    **prev_grp,
                    "mode": "dual" if len(main_names) >= 2 else "single",
                    "styles": main_names,
                    "no_trans_styles": no_trans_names,
                    "trans_styles": [
                        app_settings.derive_translation_style(s) for s in main_names
                    ],
                })
                data["style_groups"] = groups_map
                app_settings.save(data)
                self.bindings_changed = True
        self._mark_script_changed()
        self._refresh_project_table()
        self.status.setText(f"已更新样式组「{grp.get('group_name')}」")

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
            is_func = style_lib.is_functional_style(original_name)
            requested_name = original_name if is_func else (new_values.get("Name") or "")
            new_name = self._validate_style_name(
                requested_name, self.doc.styles,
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
            self._refresh_functional_panel()
            self.status.setText(f"已保存到当前工程：{new_name}")
            return True

        StyleEditorDialog(
            values, self, apply,
            scope="当前工程，应用模板后生效").exec()
        self._refresh_project_table()
        self._refresh_functional_panel()

    def _refresh_functional_panel(self) -> None:
        if not hasattr(self, "func_lay"):
            return
        while self.func_lay.count() > 1:
            item = self.func_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        style_map = self._style_map()
        for grp_name, names in style_lib.FUNCTIONAL_STYLE_GROUPS:
            card = Card(grp_name)
            card.v.setContentsMargins(14, 10, 14, 10)
            card.v.setSpacing(6)
            for sname in names:
                st = style_map.get(sname)
                row = QHBoxLayout()
                row.setSpacing(10)
                lbl_name = QLabel(sname)
                lbl_name.setFixedWidth(96)
                lbl_name.setStyleSheet("color:#1E2430; font-size:13px; font-weight:600;")
                row.addWidget(lbl_name)
                if st is not None:
                    v = st.values
                    info = QLabel(
                        f"{v.get('Fontname', '')} · {v.get('Fontsize', '')}pt · "
                        f"位置 {v.get('Alignment', '2')} · "
                        f"L{v.get('MarginL', '0')}/R{v.get('MarginR', '0')}/V{v.get('MarginV', '0')}"
                    )
                    info.setStyleSheet("color:#667085; font-size:12px;")
                else:
                    info = QLabel("模板缺失，点击编辑或恢复默认")
                    info.setStyleSheet("color:#B4761B; font-size:12px;")
                row.addWidget(info, 1)
                btn_edit = button("编辑", "Secondary")
                btn_edit.setFixedHeight(26)
                btn_edit.clicked.connect(
                    lambda _=False, n=sname: self._edit_active_style(n, False))
                btn_rst = button("恢复默认", "Ghost")
                btn_rst.setFixedHeight(26)
                btn_rst.clicked.connect(
                    lambda _=False, n=sname: self._restore_functional_style(n))
                row.addWidget(btn_edit)
                row.addWidget(btn_rst)
                card.v.addLayout(row)
            self.func_lay.insertWidget(max(0, self.func_lay.count() - 1), card)

    def _restore_functional_style(self, name: str) -> None:
        defaults = style_lib.builtin_style_map()
        src = defaults.get(name)
        if not src:
            return
        vals = {k: str(src.get(k, "0")) for k in assfile.STYLE_FIELDS}
        vals["Name"] = name
        existing = self.doc.style(name)
        if existing is not None:
            existing.values = vals
        else:
            self.doc.styles.append(assfile.Style(vals))
        self._mark_script_changed()
        self._refresh_functional_panel()
        self.status.setText(f"已恢复功能性样式默认配置：{name}")

    def _create_project_style(self) -> None:
        base_main = (self.doc.style("K1").values if self.doc.style("K1") else None)
        base_trans = (self.doc.style("K1翻译").values if self.doc.style("K1翻译") else None)
        existing = {st.name for st in self.doc.styles}
        dlg = StyleCreatorDialog(
            existing_names=existing,
            base_main=base_main,
            base_trans=base_trans,
            template_path=self.source_path,
            translation_speed=template_core.translation_speed(self.project),
            parent=self,
        )
        if not dlg.exec():
            return
        created = dlg.result_styles()
        if not created:
            return
        for vals in created:
            self.doc.styles.append(assfile.Style(vals))
            style_lib.add_or_replace(vals)
        no_trans_names = [
            v["Name"] for v in created if v["Name"].endswith("无翻译")
        ]
        main_names = [
            v["Name"] for v in created
            if not v["Name"].endswith("翻译") and not v["Name"].endswith("无翻译")
        ]
        if main_names:
            data = app_settings.load()
            groups_map = app_settings.load_style_groups(data)
            idx = max(2, len(groups_map) + 1)
            gname = f"歌词{idx}"
            while gname in groups_map:
                idx += 1
                gname = f"歌词{idx}"
            groups_map[gname] = app_settings.normalize_style_group({
                "mode": "dual" if len(main_names) >= 2 else "single",
                "styles": main_names,
                "no_trans_styles": no_trans_names,
                "trans_styles": [app_settings.derive_translation_style(s) for s in main_names],
                "countdown": False,
            })
            data["style_groups"] = groups_map
            app_settings.save(data)
            self.bindings_changed = True
        self._mark_script_changed()
        self._refresh_project_table()
        self.status.setText("已新建并写入样式：" + "、".join(v["Name"] for v in created))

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
            available_styles=[st.name for st in self.doc.styles],
            template_path=self.source_path,
            translation_speed=template_core.translation_speed(self.project))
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
            self.status.setText("样式已保存到当前工程，重新应用模板后生效")
            self._persist_project_styles()
        else:
            self.status.setText("当前脚本样式已修改，保存后生效")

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

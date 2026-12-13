"""全局设置窗口：左侧边栏导航 + 轨道绑定卡片 + 模板默认参数 + 分类样式库管理。"""
from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea,
    QSizePolicy, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from core import assfile, colors, lyric_search, settings, styles as style_lib
from . import dialogs
from .miuix import MiuixCheckBox, MiuixComboBox, MiuixSpinBox
from .theme import C
from .widgets import Card, Segmented, button

_BUILTIN_ORDER = ("主词", "和声", "对唱")
_DEFAULT_LABEL = "其它自定义页（默认）"
_NONE_TRANS = "（无）"


def _collect_style_names(extra: list[str] | None = None) -> list[str]:
    seen: set[str] = set()
    names: list[str] = []

    def add(name: str) -> None:
        clean = str(name or "").strip()
        if not clean or clean in seen or clean.endswith("-furigana"):
            return
        seen.add(clean)
        names.append(clean)

    for item in extra or []:
        add(item)

    tpl_path = Path(__file__).resolve().parent.parent / "resources" / "template_k1k2.ass"
    if tpl_path.is_file():
        try:
            doc = assfile.load(tpl_path)
            for st in doc.styles:
                add(st.name)
        except Exception:  # noqa: BLE001
            pass

    try:
        for st in style_lib.load():
            add(st.get("Name") or "")
    except Exception:  # noqa: BLE001
        pass

    for fallback in ("K1", "K2", "K3", "K4", "和声", "K1翻译", "K2翻译",
                     "K3翻译", "K4翻译", "和声翻译", "Default"):
        add(fallback)
    return names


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


def _swatch_icon(ass_color: str) -> QIcon:
    pm = QPixmap(12, 12)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = colors.ass_to_qcolor(ass_color or "&H00FFFFFF&")
    p.setBrush(c)
    p.setPen(QColor("#9AA0AB"))
    p.drawEllipse(1, 1, 10, 10)
    p.end()
    return QIcon(pm)


class _NavItem(QFrame):
    clicked = Signal(int)

    def __init__(self, index: int, title: str, desc: str):
        super().__init__()
        self.index = index
        self.setObjectName("StepItem")
        self.setCursor(Qt.PointingHandCursor)
        self.setProperty("active", False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(2)

        self.title_lbl = QLabel(title)
        self.title_lbl.setObjectName("StepTitle")
        self.desc_lbl = QLabel(desc)
        self.desc_lbl.setObjectName("StepDesc")
        lay.addWidget(self.title_lbl)
        lay.addWidget(self.desc_lbl)

    def set_active(self, active: bool) -> None:
        self.setProperty("active", bool(active))
        self.style().unpolish(self)
        self.style().polish(self)
        self.title_lbl.setStyleSheet(
            f"color:{C['accent'] if active else '#2A2F3A'}; font-size:13.5px; font-weight:600;")

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.index)
        super().mouseReleaseEvent(event)


class SettingsDialog(dialogs.MiuixDialog):
    """全局设置：左侧导航栏切换轨道绑定、模板默认参数、全局样式库管理。"""

    def __init__(self, parent=None, initial_tab: str = "general",
                 available_styles: list[str] | None = None):
        super().__init__(
            parent,
            title="设置",
            subtitle="常规与硬件、轨道样式绑定、模板/压制参数与全局样式库",
            surface="root",
            resizable=True,
        )
        self.resize(1040, 680)
        self.setMinimumSize(900, 560)
        self.saved = False
        self.styles_changed = False
        self._extra_styles = list(available_styles or [])
        self._style_names = _collect_style_names(self._extra_styles)
        self._rule_rows: list[dict] = []
        self.library_name = ""
        self.library: list[dict] = []
        self._lib_category = "全部"

        self._tab_map = {
            "general": 0, "bindings": 1, "params": 2,
            "render": 3, "lyric_search": 4, "styles": 5,
        }
        self._build_content()
        self._load_from_settings()
        self._reload_libraries()
        self.set_section(self._tab_map.get(initial_tab, 0))

    # ------------------------------------------------------------------ UI
    def _build_content(self) -> None:
        main_row = QHBoxLayout()
        main_row.setContentsMargins(0, 0, 0, 0)
        main_row.setSpacing(12)

        # 左侧边栏
        sidebar = QWidget()
        sidebar.setFixedWidth(196)
        side_lay = QVBoxLayout(sidebar)
        side_lay.setContentsMargins(2, 2, 2, 2)
        side_lay.setSpacing(6)

        self.nav_items: list[_NavItem] = []
        items = [
            ("常规与硬件", "自动剥离人声、GPU 与引擎"),
            ("轨道与样式绑定", "多页歌词默认样式对"),
            ("模板默认参数", "交错、倒计时与分辨率"),
            ("压制与标签", "默认编码器与快捷标签管理"),
            ("歌词搜索", "LDDC 引擎、搜索源与导入"),
            ("样式库管理", "全局样式库与分类管理"),
        ]
        for idx, (title, desc) in enumerate(items):
            nav = _NavItem(idx, title, desc)
            nav.clicked.connect(self.set_section)
            self.nav_items.append(nav)
            side_lay.addWidget(nav)
        side_lay.addStretch(1)

        cfg_hint = QLabel(f"配置文件：{settings.SETTINGS_PATH.name}")
        cfg_hint.setToolTip(str(settings.SETTINGS_PATH))
        cfg_hint.setStyleSheet("color:#9AA0AB; font-size:11px; padding:4px 8px;")
        side_lay.addWidget(cfg_hint)
        main_row.addWidget(sidebar)

        # 右侧内容区
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_general_page())
        self.stack.addWidget(self._build_bindings_page())
        self.stack.addWidget(self._build_params_page())
        self.stack.addWidget(self._build_render_page())
        self.stack.addWidget(self._build_lyric_search_page())
        self.stack.addWidget(self._build_library_page())
        main_row.addWidget(self.stack, 1)
        self.body.addLayout(main_row, 1)

        # 底部操作栏
        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        hint = QLabel("除样式库管理即时保存外，其余设置点击「保存设置」生效。")
        hint.setStyleSheet("color:#7E8594; font-size:12px;")
        bottom.addWidget(hint)
        bottom.addStretch(1)
        self.btn_cancel = button("取消", "Secondary")
        self.btn_save = button("保存设置", "Primary")
        self.btn_save.setDefault(True)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save.clicked.connect(self._save_and_close)
        bottom.addWidget(self.btn_cancel)
        bottom.addWidget(self.btn_save)
        self.body.addLayout(bottom)

    def set_section(self, index: int) -> None:
        idx = max(0, min(int(index), len(self.nav_items) - 1))
        self.stack.setCurrentIndex(idx)
        for i, item in enumerate(self.nav_items):
            item.set_active(i == idx)

    # -------------------------------------------------------- Page 0: 常规与硬件
    @staticmethod
    def _set_combo_data(combo: MiuixComboBox, value) -> None:
        for idx in range(combo.count()):
            if combo.itemData(idx) == value:
                combo.setCurrentIndex(idx)
                return

    def _build_general_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")

        container = QWidget()
        container.setObjectName("SettingsScrollBody")
        container.setStyleSheet("#SettingsScrollBody { background:transparent; }")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)

        # Card 1: 项目与工作流
        wf_card = Card("项目与工作流")
        self.chk_auto_sep = MiuixCheckBox("新建 / 打开项目时自动后台剥离人声与伴奏")
        wf_card.v.addWidget(self.chk_auto_sep)
        sep_hint = QLabel("关闭后进入工程不会自动触发伴奏分离，可随时在 ③「自动打轴」或 ⑥「压制导出」手动点击分离。")
        sep_hint.setWordWrap(True)
        sep_hint.setStyleSheet("color:#7E8594; font-size:11.5px; padding-left:24px;")
        wf_card.v.addWidget(sep_hint)

        self.chk_auto_singer = MiuixCheckBox("新建项目时自动匹配演唱者配色")
        wf_card.v.addWidget(self.chk_auto_singer)

        wf_grid = QGridLayout()
        wf_grid.setHorizontalSpacing(14)
        wf_grid.setVerticalSpacing(10)
        lbl_read = QLabel("默认注音模式")
        lbl_read.setObjectName("FieldLabel")
        self.cmb_reading_mode = MiuixComboBox()
        self.cmb_reading_mode.addItem("本地离线 (local)", "local")
        self.cmb_reading_mode.addItem("在线大模型 (online)", "online")
        self.cmb_reading_mode.setFixedWidth(210)
        wf_grid.addWidget(lbl_read, 0, 0)
        wf_grid.addWidget(self.cmb_reading_mode, 0, 1, Qt.AlignLeft)

        lbl_align = QLabel("默认自动打轴引擎")
        lbl_align.setObjectName("FieldLabel")
        self.cmb_align_engine = MiuixComboBox()
        self.cmb_align_engine.addItem("MiliKara（推荐）", "milikara")
        self.cmb_align_engine.addItem("FA-Kara", "fa_kara")
        self.cmb_align_engine.setFixedWidth(210)
        wf_grid.addWidget(lbl_align, 1, 0)
        wf_grid.addWidget(self.cmb_align_engine, 1, 1, Qt.AlignLeft)
        wf_grid.setColumnStretch(1, 1)
        wf_card.v.addLayout(wf_grid)
        lay.addWidget(wf_card)

        # Card 2: 硬件与 GPU 加速
        hw_card = Card("硬件与 GPU 加速")
        hw_grid = QGridLayout()
        hw_grid.setHorizontalSpacing(14)
        hw_grid.setVerticalSpacing(10)

        lbl_gpu = QLabel("默认 GPU / 运算设备")
        lbl_gpu.setObjectName("FieldLabel")
        gpu_row = QHBoxLayout()
        gpu_row.setSpacing(8)
        self.cmb_gpu_device = MiuixComboBox()
        self.cmb_gpu_device.setMinimumWidth(260)
        self.btn_refresh_gpu = button("刷新设备", "Ghost")
        self.btn_refresh_gpu.clicked.connect(self._refresh_gpu_devices)
        gpu_row.addWidget(self.cmb_gpu_device)
        gpu_row.addWidget(self.btn_refresh_gpu)
        gpu_row.addStretch(1)
        hw_grid.addWidget(lbl_gpu, 0, 0)
        hw_grid.addLayout(gpu_row, 0, 1)

        lbl_dec = QLabel("视频硬件解码")
        lbl_dec.setObjectName("FieldLabel")
        self.cmb_decode = MiuixComboBox()
        self.cmb_decode.addItem("硬件解码（CUDA / D3D11）", "hw")
        self.cmb_decode.addItem("CPU 软件解码 (sw)", "sw")
        self.cmb_decode.setFixedWidth(220)
        hw_grid.addWidget(lbl_dec, 1, 0)
        hw_grid.addWidget(self.cmb_decode, 1, 1, Qt.AlignLeft)
        hw_grid.setColumnStretch(1, 1)
        hw_card.v.addLayout(hw_grid)

        hw_hint = QLabel("默认 GPU 设置同步作用于 NVENC / AMD AMF (含 APU 核显) 压制、ffmpeg 解码/代理、MiliKara / FA-Kara 对齐以及人声分离；选择「仅 CPU」将禁用 GPU 加速。")
        hw_hint.setWordWrap(True)
        hw_hint.setStyleSheet("color:#7E8594; font-size:11.5px;")
        hw_card.v.addWidget(hw_hint)
        lay.addWidget(hw_card)
        lay.addStretch(1)

        self._populate_gpu_combo("auto", force=False)
        scroll.setWidget(container)
        return scroll

    def _populate_gpu_combo(self, selected: str | None = None, *, force: bool = False) -> None:
        cur = selected if selected is not None else (self.cmb_gpu_device.currentData() or "auto")
        gpus = settings.detect_gpus(force=force)
        vendor_tags = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}
        self.cmb_gpu_device.blockSignals(True)
        self.cmb_gpu_device.clear()
        self.cmb_gpu_device.addItem("自动选择（推荐）", "auto")
        seen_ids: set[str] = set()
        for item in gpus:
            gid = str(item.get("id") or "").strip()
            vendor = str(item.get("vendor") or "nvidia").strip().lower()
            idx = str(item.get("index") or gid).strip()
            name = str(item.get("name") or f"GPU #{idx}").strip()
            if gid and gid not in seen_ids:
                seen_ids.add(gid)
                prefix = vendor_tags.get(vendor, vendor.upper())
                self.cmb_gpu_device.addItem(f"{prefix} #{idx} · {name}", gid)
        cur_vendor, cur_idx = settings.parse_gpu_device(str(cur))
        if cur_vendor in ("nvidia", "amd", "intel") and str(cur) not in seen_ids:
            prefix = vendor_tags.get(cur_vendor, cur_vendor.upper())
            self.cmb_gpu_device.addItem(f"{prefix} #{cur_idx}（已配置）", str(cur))
        self.cmb_gpu_device.addItem("仅 CPU（禁用 GPU 加速）", "cpu")
        self._set_combo_data(self.cmb_gpu_device, cur)
        self.cmb_gpu_device.blockSignals(False)

    def _refresh_gpu_devices(self) -> None:
        self._populate_gpu_combo(force=True)

    # -------------------------------------------------------- Page 1: 轨道绑定
    def _build_bindings_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        card = Card("多页歌词默认样式绑定")
        desc = QLabel(
            "按①「导入歌词」的页面名称自动匹配样式。各页在⑤应用模板时独立交错，"
            "避免主词与和声/对唱互相抢占轨道。")
        desc.setStyleSheet("color:#7E8594; font-size:12px;")
        desc.setWordWrap(True)
        card.v.addWidget(desc)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_add_rule = button("＋ 新增轨道规则", "Secondary")
        self.btn_reset_rules = button("恢复默认规则", "Ghost")
        self.btn_add_rule.clicked.connect(self._add_rule_row)
        self.btn_reset_rules.clicked.connect(self._reset_bindings)
        bar.addWidget(self.btn_add_rule)
        bar.addWidget(self.btn_reset_rules)
        bar.addStretch(1)
        card.v.addLayout(bar)

        self.rules_scroll = QScrollArea()
        self.rules_scroll.setWidgetResizable(True)
        self.rules_scroll.setFrameShape(QFrame.NoFrame)
        self.rules_host = QWidget()
        self.rules_lay = QVBoxLayout(self.rules_host)
        self.rules_lay.setContentsMargins(0, 2, 4, 2)
        self.rules_lay.setSpacing(10)
        self.rules_lay.addStretch(1)
        self.rules_scroll.setWidget(self.rules_host)
        card.v.addWidget(self.rules_scroll, 1)

        lay.addWidget(card, 1)
        return page

    def _make_style_combo(self, value: str, allow_none: bool = False) -> MiuixComboBox:
        combo = MiuixComboBox()
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.NoInsert)
        combo.setMinimumWidth(0)
        combo.setFixedHeight(32)
        combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if allow_none:
            combo.addItem(_NONE_TRANS)
        for name in self._style_names:
            combo.addItem(name)
        target = str(value or "").strip()
        if allow_none and not target:
            combo.setCurrentIndex(0)
        elif target:
            idx = combo.findText(target)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            else:
                combo.setEditText(target)
        return combo

    def _populate_bindings_cards(self, rules: dict[str, dict]) -> None:
        while self._rule_rows:
            row = self._rule_rows.pop()
            w = row["card"]
            self.rules_lay.removeWidget(w)
            w.setParent(None)
            w.deleteLater()

        ordered_keys: list[str] = []
        for k in _BUILTIN_ORDER:
            if k in rules:
                ordered_keys.append(k)
        for k in rules:
            if k not in ordered_keys and k != "__default__":
                ordered_keys.append(k)
        if "__default__" in rules:
            ordered_keys.append("__default__")
        for key in ordered_keys:
            self._append_rule_card(key, rules[key])

    def _append_rule_card(self, key: str, rule: dict) -> dict:
        is_default = key == "__default__"
        is_locked = key in ("主词", "__default__")

        box = QFrame()
        box.setObjectName("RuleSubCard")
        box.setStyleSheet(
            "QFrame#RuleSubCard { background:#F6F7FA; border:1px solid #ECEEF3;"
            " border-radius:14px; }")
        vl = QVBoxLayout(box)
        vl.setContentsMargins(14, 10, 14, 12)
        vl.setSpacing(8)

        # 第一行：页名称 + 模式 + 倒计时 + 删除
        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        name_edit = QLineEdit(_DEFAULT_LABEL if is_default else key)
        name_edit.setFixedSize(196, 32)
        name_edit.setProperty("rule_key", key)
        if is_locked:
            name_edit.setReadOnly(True)
            name_edit.setStyleSheet(
                "QLineEdit { background:#EAECEF; border:none; border-radius:9px;"
                " padding:0 10px; color:#3A4250; font-weight:600; font-size:12.5px; }")
        else:
            name_edit.setPlaceholderText("输入歌词页名称")
            name_edit.setStyleSheet(
                "QLineEdit { background:#FFFFFF; border:1px solid #E2E6EE; border-radius:9px;"
                " padding:0 10px; color:#1E2430; font-size:12.5px; }")
        top_row.addWidget(name_edit)

        mode_lbl = QLabel("模式")
        mode_lbl.setStyleSheet("color:#6E7480; font-size:12px;")
        mode_combo = MiuixComboBox()
        mode_combo.addItems(["双层交错", "单层"])
        mode_combo.setFixedSize(118, 32)
        is_single = rule.get("mode") == "single"
        mode_combo.setCurrentIndex(1 if is_single else 0)
        top_row.addWidget(mode_lbl)
        top_row.addWidget(mode_combo)

        chk_cd = MiuixCheckBox("生成 Intro 倒计时")
        chk_cd.setChecked(bool(rule.get("countdown", False)))
        top_row.addWidget(chk_cd)
        top_row.addStretch(1)

        if not is_locked:
            btn_del = QPushButton("删除")
            btn_del.setCursor(Qt.PointingHandCursor)
            btn_del.setFixedSize(54, 28)
            btn_del.setStyleSheet(
                "QPushButton { background:#FFF0F0; color:#C93A3F; border:none;"
                " border-radius:8px; font-size:11.5px; font-weight:600; }"
                "QPushButton:hover { background:#FFE0E0; }")
            top_row.addWidget(btn_del)
        else:
            btn_del = None

        vl.addLayout(top_row)

        # 第二行：4 列等宽网格（主样式 1 / 主样式 2 / 翻译样式 1 / 翻译样式 2）
        styles = list(rule.get("styles") or ["K1", "K2"])
        trans = list(rule.get("trans_styles") or [])
        s1_val = styles[0] if len(styles) >= 1 else "K1"
        s2_val = styles[1] if len(styles) >= 2 else (
            "K2" if s1_val == "K1" else ("K4" if s1_val == "K3" else s1_val))
        t1_val = trans[0] if len(trans) >= 1 else settings.derive_translation_style(s1_val)
        t2_val = trans[1] if len(trans) >= 2 else settings.derive_translation_style(s2_val)

        c_s1 = self._make_style_combo(s1_val, allow_none=False)
        c_s2 = self._make_style_combo(s2_val, allow_none=False)
        c_t1 = self._make_style_combo(t1_val, allow_none=True)
        c_t2 = self._make_style_combo(t2_val, allow_none=True)
        c_s1.setProperty("_prev_style", s1_val)
        c_s2.setProperty("_prev_style", s2_val)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        headers = ("主样式 1", "主样式 2", "翻译样式 1", "翻译样式 2")
        combos = (c_s1, c_s2, c_t1, c_t2)
        for col, (cap, cb) in enumerate(zip(headers, combos)):
            lbl = QLabel(cap)
            lbl.setStyleSheet("color:#7E8594; font-size:11.5px;")
            grid.addWidget(lbl, 0, col)
            grid.addWidget(cb, 1, col)
            grid.setColumnStretch(col, 1)
        vl.addLayout(grid)

        rec = {
            "card": box, "rule_key": key, "name_edit": name_edit,
            "mode_combo": mode_combo, "s1": c_s1, "s2": c_s2,
            "t1": c_t1, "t2": c_t2, "chk_cd": chk_cd,
        }
        self._rule_rows.append(rec)
        # 插入在最后的 stretch 之前
        self.rules_lay.insertWidget(max(0, self.rules_lay.count() - 1), box)

        def sync_mode(_idx=0) -> None:
            single = mode_combo.currentIndex() == 1
            c_s2.setEnabled(not single)
            c_t2.setEnabled(not single)

        def sync_trans(style_combo: MiuixComboBox, trans_combo: MiuixComboBox) -> None:
            new_style = style_combo.currentText().strip()
            old_style = str(style_combo.property("_prev_style") or "")
            old_auto = settings.derive_translation_style(old_style)
            cur_trans = trans_combo.currentText().strip()
            if cur_trans in ("", old_auto) and new_style:
                derived = settings.derive_translation_style(new_style)
                idx = trans_combo.findText(derived)
                if idx >= 0:
                    trans_combo.setCurrentIndex(idx)
                else:
                    trans_combo.setEditText(derived)
            style_combo.setProperty("_prev_style", new_style)

        mode_combo.currentIndexChanged.connect(sync_mode)
        c_s1.currentTextChanged.connect(lambda _t: sync_trans(c_s1, c_t1))
        c_s2.currentTextChanged.connect(lambda _t: sync_trans(c_s2, c_t2))
        if btn_del is not None:
            btn_del.clicked.connect(lambda _=False, r=rec: self._remove_rule_row(r))
        sync_mode()
        return rec

    def _remove_rule_row(self, rec: dict) -> None:
        if rec in self._rule_rows:
            self._rule_rows.remove(rec)
            w = rec["card"]
            self.rules_lay.removeWidget(w)
            w.setParent(None)
            w.deleteLater()

    def _add_rule_row(self) -> None:
        existing = {rec["name_edit"].text().strip() for rec in self._rule_rows}
        idx = 1
        name = "自定义"
        while name in existing:
            idx += 1
            name = f"自定义{idx}"
        rules = self._collect_bindings(validate=False) or copy.deepcopy(
            settings.DEFAULT_TRACK_BINDINGS)
        default_rule = copy.deepcopy(rules.get("__default__", settings.DEFAULT_TRACK_BINDINGS["__default__"]))
        ordered: dict[str, dict] = {}
        for k, v in rules.items():
            if k != "__default__":
                ordered[k] = v
        ordered[name] = default_rule
        if "__default__" in rules:
            ordered["__default__"] = rules["__default__"]
        self._populate_bindings_cards(ordered)

    def _reset_bindings(self) -> None:
        self._populate_bindings_cards(copy.deepcopy(settings.DEFAULT_TRACK_BINDINGS))

    def _refresh_rule_combo_options(self) -> None:
        self._style_names = _collect_style_names(self._extra_styles)
        for rec in self._rule_rows:
            for key, allow_none in (("s1", False), ("s2", False),
                                    ("t1", True), ("t2", True)):
                combo: MiuixComboBox = rec[key]
                cur = combo.currentText().strip()
                combo.blockSignals(True)
                combo.clear()
                if allow_none:
                    combo.addItem(_NONE_TRANS)
                for name in self._style_names:
                    combo.addItem(name)
                if cur:
                    idx = combo.findText(cur)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
                    else:
                        combo.setEditText(cur)
                combo.blockSignals(False)

    # -------------------------------------------------------- Page 1: 模板参数
    def _build_params_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        card = Card("模板默认参数")
        desc = QLabel("这些默认值用于 ⑤「应用模板」双层交错、Intro 倒计时与演唱者卡上色。")
        desc.setStyleSheet("color:#7E8594; font-size:12px;")
        card.v.addWidget(desc)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)

        self.spins: dict[str, MiuixSpinBox] = {}
        rows = [
            ("首句提前（advance）", "advance", 3000, 0, 15000),
            ("末句延后（extend）", "extend", 1000, 0, 15000),
            ("分段阈值（sep）", "sep", 4000, 0, 60000),
        ]
        for row_idx, (label_text, key, default_val, low, high) in enumerate(rows):
            lbl = QLabel(label_text)
            lbl.setObjectName("FieldLabel")
            spin = MiuixSpinBox()
            spin.setRange(low, high)
            spin.setSingleStep(100)
            spin.setValue(default_val)
            spin.setSuffix(" ms")
            spin.setFixedWidth(156)
            grid.addWidget(lbl, row_idx, 0)
            grid.addWidget(spin, row_idx, 1, Qt.AlignLeft)
            self.spins[key] = spin

        lbl_cd = QLabel("Intro 倒计时")
        lbl_cd.setObjectName("FieldLabel")
        cd_row = QHBoxLayout()
        cd_row.setSpacing(10)
        self.chk_countdown = MiuixCheckBox("允许生成 Intro 倒计时（按轨道开关生效）")
        self.countdown_edit = QLineEdit("●●●")
        self.countdown_edit.setFixedWidth(104)
        self.countdown_edit.setPlaceholderText("●●●")
        cd_row.addWidget(self.chk_countdown)
        cd_row.addWidget(self.countdown_edit)
        cd_row.addStretch(1)
        grid.addWidget(lbl_cd, 3, 0)
        grid.addLayout(cd_row, 3, 1)

        lbl_res = QLabel("默认分辨率（无视频时回退）")
        lbl_res.setObjectName("FieldLabel")
        self.play_res = MiuixComboBox()
        self.play_res.addItems(["1920 × 1080", "2560 × 1440"])
        self.play_res.setFixedWidth(186)
        grid.addWidget(lbl_res, 4, 0)
        grid.addWidget(self.play_res, 4, 1, Qt.AlignLeft)

        lbl_singer = QLabel("演唱者卡上色")
        lbl_singer.setObjectName("FieldLabel")
        self.chk_singer = MiuixCheckBox("模板展开后自动运行「演唱者卡上色.lua」")
        grid.addWidget(lbl_singer, 5, 0)
        grid.addWidget(self.chk_singer, 5, 1, Qt.AlignLeft)

        lbl_furi = QLabel("振假名垂直偏移")
        lbl_furi.setObjectName("FieldLabel")
        furi_row = QHBoxLayout()
        furi_row.setSpacing(10)
        self.spin_furigana_offset = MiuixSpinBox()
        self.spin_furigana_offset.setRange(-30, 40)
        self.spin_furigana_offset.setSingleStep(1)
        self.spin_furigana_offset.setValue(18)
        self.spin_furigana_offset.setSuffix(" px")
        self.spin_furigana_offset.setFixedWidth(136)
        self.spin_furigana_offset.setToolTip(
            "联动模板内 remember(\"furigana_offset\", N)：默认 18，数值越大越贴近正文，"
            "越小越向上拉开距离，同时作用于 ②/③/⑤ 预渲染显示")
        furi_hint = QLabel("与脚本 furigana_offset 联动（默认 18，越小越靠上）· 同步预渲染")
        furi_hint.setStyleSheet("color:#7E8594; font-size:12px;")
        furi_row.addWidget(self.spin_furigana_offset)
        furi_row.addWidget(furi_hint)
        furi_row.addStretch(1)
        grid.addWidget(lbl_furi, 6, 0)
        grid.addLayout(furi_row, 6, 1)

        grid.setColumnStretch(1, 1)
        card.v.addLayout(grid)

        btn_row = QHBoxLayout()
        self.btn_reset_params = button("恢复默认参数", "Ghost")
        self.btn_reset_params.clicked.connect(self._reset_params)
        btn_row.addWidget(self.btn_reset_params)
        btn_row.addStretch(1)
        card.v.addLayout(btn_row)
        card.v.addStretch(1)
        lay.addWidget(card, 1)
        return page

    def _reset_params(self) -> None:
        self._apply_params_to_ui(copy.deepcopy(settings.DEFAULT_TEMPLATE_PARAMS))

    # -------------------------------------------------------- Page 3: 压制与标签
    def _build_render_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")

        container = QWidget()
        container.setObjectName("SettingsScrollBody")
        container.setStyleSheet("#SettingsScrollBody { background:transparent; }")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)

        # Card 1: 默认压制参数
        rc = Card("默认压制参数")
        rdesc = QLabel("新建或打开工程进入 ⑥「压制导出」时将默认采用以下视频编码设置。")
        rdesc.setStyleSheet("color:#7E8594; font-size:12px;")
        rc.v.addWidget(rdesc)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)

        self.cmb_def_encoder = MiuixComboBox()
        self.cmb_def_encoder.addItem("NVENC (N卡)", "nvenc")
        self.cmb_def_encoder.addItem("AMD AMF (A卡/核显)", "amf")
        self.cmb_def_encoder.addItem("CPU (软编)", "cpu")
        self.cmb_def_encoder.setFixedWidth(176)

        self.cmb_def_codec = MiuixComboBox()
        self.cmb_def_codec.addItem("HEVC", "hevc")
        self.cmb_def_codec.addItem("H.264", "h264")
        self.cmb_def_codec.addItem("AV1", "av1")
        self.cmb_def_codec.setFixedWidth(140)

        self.cmb_def_depth = MiuixComboBox()
        self.cmb_def_depth.addItem("8 bit", 8)
        self.cmb_def_depth.addItem("10 bit", 10)
        self.cmb_def_depth.setFixedWidth(140)

        self.cmb_def_preset = MiuixComboBox()
        self.cmb_def_preset.addItem("质量优先", "quality")
        self.cmb_def_preset.addItem("均衡", "default")
        self.cmb_def_preset.addItem("速度优先", "performance")
        self.cmb_def_preset.setFixedWidth(160)

        self.cmb_def_rate_mode = MiuixComboBox()
        self.cmb_def_rate_mode.addItem("VBR", "vbr")
        self.cmb_def_rate_mode.addItem("CBR", "cbr")
        self.cmb_def_rate_mode.setFixedWidth(140)

        self.spin_def_bitrate = MiuixSpinBox()
        self.spin_def_bitrate.setRange(100, 60000)
        self.spin_def_bitrate.setSingleStep(100)
        self.spin_def_bitrate.setSuffix(" kbps")
        self.spin_def_bitrate.setFixedWidth(160)

        self.spin_def_vbr_quality = MiuixSpinBox()
        self.spin_def_vbr_quality.setRange(0, 51)
        self.spin_def_vbr_quality.setSpecialValueText("自动")
        self.spin_def_vbr_quality.setFixedWidth(140)

        self.chk_def_cover = MiuixCheckBox("默认同时导出封面")
        self.chk_def_keep_audio = MiuixCheckBox("默认保留此音轨")

        pairs = [
            ("默认编码器", self.cmb_def_encoder, "默认输出编码", self.cmb_def_codec),
            ("默认位深", self.cmb_def_depth, "默认质量预设", self.cmb_def_preset),
            ("默认编码模式", self.cmb_def_rate_mode, "默认码率", self.spin_def_bitrate),
        ]
        for row_idx, (l1, w1, l2, w2) in enumerate(pairs):
            lb1 = QLabel(l1); lb1.setObjectName("FieldLabel")
            lb2 = QLabel(l2); lb2.setObjectName("FieldLabel")
            grid.addWidget(lb1, row_idx, 0)
            grid.addWidget(w1, row_idx, 1, Qt.AlignLeft)
            grid.addWidget(lb2, row_idx, 2)
            grid.addWidget(w2, row_idx, 3, Qt.AlignLeft)

        lb_q = QLabel("VBR / CRF 质量")
        lb_q.setObjectName("FieldLabel")
        grid.addWidget(lb_q, 3, 0)
        grid.addWidget(self.spin_def_vbr_quality, 3, 1, Qt.AlignLeft)

        chk_row = QHBoxLayout()
        chk_row.setContentsMargins(0, 2, 0, 0)
        chk_row.setSpacing(20)
        chk_row.addWidget(self.chk_def_cover)
        chk_row.addWidget(self.chk_def_keep_audio)
        chk_row.addStretch(1)
        grid.addLayout(chk_row, 4, 0, 1, 4)
        grid.setColumnStretch(3, 1)
        rc.v.addLayout(grid)
        self.cmb_def_codec.currentIndexChanged.connect(self._sync_def_render_controls)
        lay.addWidget(rc)

        # Card 2: 标签快捷选入管理
        tc = Card("压制导出「标签快捷选入」管理")
        tdesc = QLabel("管理 ⑥ 页面视频名称旁的可选标签；勾选左侧复选框的标签将作为新建工程的默认前缀。")
        tdesc.setStyleSheet("color:#7E8594; font-size:12px;")
        tc.v.addWidget(tdesc)

        self.lbl_tag_preview = QLabel("新建工程默认前缀：")
        self.lbl_tag_preview.setStyleSheet("color:#2A5DE6; font-size:12px; font-weight:600;")
        tc.v.addWidget(self.lbl_tag_preview)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.tag_input = QLineEdit()
        self.tag_input.setPlaceholderText("输入新标签名称，如：4K / 无损 / 原版")
        self.btn_tag_add = button("+ 添加标签", "Secondary")
        self.btn_tag_add.clicked.connect(self._add_export_tag)
        self.tag_input.returnPressed.connect(self._add_export_tag)
        add_row.addWidget(self.tag_input, 1)
        add_row.addWidget(self.btn_tag_add)
        tc.v.addLayout(add_row)

        self.tag_list = QListWidget()
        self.tag_list.setMinimumHeight(170)
        self.tag_list.itemChanged.connect(lambda _item: self._update_tag_preview())
        tc.v.addWidget(self.tag_list)

        tag_btns = QHBoxLayout()
        tag_btns.setSpacing(8)
        self.btn_tag_rename = button("重命名", "Secondary")
        self.btn_tag_up = button("上移", "Secondary")
        self.btn_tag_down = button("下移", "Secondary")
        self.btn_tag_del = button("删除", "Ghost")
        self.btn_tag_reset = button("恢复默认", "Ghost")
        self.btn_tag_rename.clicked.connect(self._rename_export_tag)
        self.btn_tag_up.clicked.connect(lambda: self._move_export_tag(-1))
        self.btn_tag_down.clicked.connect(lambda: self._move_export_tag(1))
        self.btn_tag_del.clicked.connect(self._delete_export_tag)
        self.btn_tag_reset.clicked.connect(self._reset_export_tags)
        for btn in (self.btn_tag_rename, self.btn_tag_up, self.btn_tag_down,
                    self.btn_tag_del):
            tag_btns.addWidget(btn)
        tag_btns.addStretch(1)
        tag_btns.addWidget(self.btn_tag_reset)
        tc.v.addLayout(tag_btns)
        lay.addWidget(tc, 1)

        scroll.setWidget(container)
        return scroll

    def _sync_def_render_controls(self) -> None:
        codec = self.cmb_def_codec.currentData()
        self.cmb_def_depth.setEnabled(codec in ("hevc", "av1"))
        if codec == "h264" and self.cmb_def_depth.currentData() == 10:
            self.cmb_def_depth.setCurrentIndex(0)

    def _populate_export_tags(self, tags: list[str], defaults: list[str]) -> None:
        default_set = set(defaults)
        self.tag_list.blockSignals(True)
        self.tag_list.clear()
        for tag in tags:
            item = QListWidgetItem(tag)
            item.setFlags(
                Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
            )
            item.setCheckState(Qt.Checked if tag in default_set else Qt.Unchecked)
            item.setSizeHint(QSize(0, 26))
            self.tag_list.addItem(item)
        self.tag_list.blockSignals(False)
        self._update_tag_preview()

    def _collect_export_tags(self) -> tuple[list[str], list[str]]:
        tags: list[str] = []
        defaults: list[str] = []
        for i in range(self.tag_list.count()):
            item = self.tag_list.item(i)
            name = item.text().strip()
            if not name or name in tags:
                continue
            tags.append(name)
            if item.checkState() == Qt.Checked:
                defaults.append(name)
        return tags or list(settings.DEFAULT_EXPORT_TAGS), defaults

    def _update_tag_preview(self) -> None:
        _, defaults = self._collect_export_tags()
        prefix = f"【{'/'.join(defaults)}】" if defaults else "（无默认标签前缀）"
        self.lbl_tag_preview.setText(f"新建工程默认前缀：{prefix}")

    def _add_export_tag(self) -> None:
        name = settings._clean_tag(self.tag_input.text())
        if not name:
            return
        tags, defaults = self._collect_export_tags()
        if name in tags:
            dialogs.show_warning(self, "添加标签", f"标签「{name}」已存在")
            return
        tags.append(name)
        self._populate_export_tags(tags, defaults)
        self.tag_input.clear()
        self.tag_list.setCurrentRow(self.tag_list.count() - 1)

    def _rename_export_tag(self) -> None:
        row = self.tag_list.currentRow()
        if row < 0:
            return
        item = self.tag_list.item(row)
        old = item.text().strip()
        text, ok = dialogs.ask_text(
            self, "重命名标签", "输入新的标签名称：", text=old,
        )
        if not ok:
            return
        new_name = settings._clean_tag(text)
        if not new_name:
            dialogs.show_warning(self, "重命名标签", "标签名称不能为空")
            return
        if new_name != old and any(
                self.tag_list.item(i).text().strip() == new_name
                for i in range(self.tag_list.count())):
            dialogs.show_warning(self, "重命名标签", f"标签「{new_name}」已存在")
            return
        item.setText(new_name)
        self._update_tag_preview()

    def _move_export_tag(self, delta: int) -> None:
        row = self.tag_list.currentRow()
        nxt = row + delta
        if row < 0 or not (0 <= nxt < self.tag_list.count()):
            return
        item = self.tag_list.takeItem(row)
        self.tag_list.insertItem(nxt, item)
        self.tag_list.setCurrentRow(nxt)
        self._update_tag_preview()

    def _delete_export_tag(self) -> None:
        row = self.tag_list.currentRow()
        if row < 0:
            return
        if self.tag_list.count() <= 1:
            dialogs.show_warning(self, "删除标签", "至少保留一个标签")
            return
        name = self.tag_list.item(row).text()
        if not dialogs.ask_confirm(
                self, "删除标签", f"确定从快捷标签列表中删除「{name}」？",
                ok_text="删除", danger=True):
            return
        self.tag_list.takeItem(row)
        self.tag_list.setCurrentRow(min(row, self.tag_list.count() - 1))
        self._update_tag_preview()

    def _reset_export_tags(self) -> None:
        self._populate_export_tags(
            list(settings.DEFAULT_EXPORT_TAGS),
            list(settings.DEFAULT_ACTIVE_EXPORT_TAGS),
        )

    # -------------------------------------------------------- Page 4: 歌词搜索（LDDC）
    def _build_lyric_search_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")

        container = QWidget()
        container.setObjectName("SettingsScrollBody")
        container.setStyleSheet("#SettingsScrollBody { background:transparent; }")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)

        # Card 1: LDDC 引擎与本地路径
        ec = Card("在线搜索引擎（chenmozhijin/LDDC）")
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)

        self.cmb_ls_engine = MiuixComboBox()
        self.cmb_ls_engine.addItem("自动（优先 LDDC 内核，回退内置多源）", "auto")
        self.cmb_ls_engine.addItem("仅使用 LDDC 内核", "lddc")
        self.cmb_ls_engine.addItem("仅使用内置多源（QQ/网易云/酷狗/LRCLIB）", "builtin")
        lb_eng = QLabel("搜索内核")
        lb_eng.setObjectName("FieldLabel")
        grid.addWidget(lb_eng, 0, 0)
        grid.addWidget(self.cmb_ls_engine, 0, 1, 1, 2)

        self.edit_lddc_dir = QLineEdit()
        self.edit_lddc_dir.setPlaceholderText("可选：本地 LDDC 源码目录（如已 pip 安装可留空）")
        self.edit_lddc_dir.textChanged.connect(self._refresh_lddc_status)
        self.btn_lddc_browse = button("浏览…", "Secondary")
        self.btn_lddc_browse.clicked.connect(self._browse_lddc_dir)
        lb_dir = QLabel("LDDC 目录")
        lb_dir.setObjectName("FieldLabel")
        grid.addWidget(lb_dir, 1, 0)
        grid.addWidget(self.edit_lddc_dir, 1, 1)
        grid.addWidget(self.btn_lddc_browse, 1, 2)

        self.lbl_lddc_status = QLabel("")
        self.lbl_lddc_status.setStyleSheet("color:#7E8594; font-size:12px;")
        self.lbl_lddc_status.setWordWrap(True)
        grid.addWidget(self.lbl_lddc_status, 2, 1, 1, 2)
        grid.setColumnStretch(1, 1)
        ec.v.addLayout(grid)
        lay.addWidget(ec)

        # Card 2: 搜索源与结果上限
        sc = Card("搜索平台与聚合设置")
        s_grid = QGridLayout()
        s_grid.setHorizontalSpacing(12)
        s_grid.setVerticalSpacing(10)

        lb_src = QLabel("启用平台")
        lb_src.setObjectName("FieldLabel")
        s_grid.addWidget(lb_src, 0, 0)
        src_row = QHBoxLayout()
        src_row.setSpacing(14)
        self.chk_ls_sources: dict[str, MiuixCheckBox] = {}
        for code, label in lyric_search.SOURCES:
            chk = MiuixCheckBox(label)
            self.chk_ls_sources[code] = chk
            src_row.addWidget(chk)
        src_row.addStretch(1)
        s_grid.addLayout(src_row, 0, 1, 1, 3)

        self.cmb_ls_default_src = MiuixComboBox()
        self.cmb_ls_default_src.addItem("全部聚合", "all")
        for code, label in lyric_search.SOURCES:
            self.cmb_ls_default_src.addItem(label, code)
        self.cmb_ls_default_src.setMinimumWidth(160)
        lb_def = QLabel("默认搜索源")
        lb_def.setObjectName("FieldLabel")
        s_grid.addWidget(lb_def, 1, 0)
        s_grid.addWidget(self.cmb_ls_default_src, 1, 1, Qt.AlignLeft)

        self.spin_ls_limit = MiuixSpinBox()
        self.spin_ls_limit.setRange(5, 30)
        self.spin_ls_limit.setSuffix(" 条/源")
        self.spin_ls_limit.setFixedWidth(120)
        lb_lim = QLabel("每源上限")
        lb_lim.setObjectName("FieldLabel")
        s_grid.addWidget(lb_lim, 1, 2)
        s_grid.addWidget(self.spin_ls_limit, 1, 3, Qt.AlignLeft)
        s_grid.setColumnStretch(3, 1)
        sc.v.addLayout(s_grid)
        lay.addWidget(sc)

        # Card 3: 导入清洗与双语联动
        ic = Card("导入与清洗选项")
        self.chk_ls_prefer_verbatim = MiuixCheckBox("优先获取逐字歌词并自动生成 ④ 逐音时轴")
        self.chk_ls_keep_ts = MiuixCheckBox("保留 LRC 行级时间戳")
        self.chk_ls_filter_credits = MiuixCheckBox("自动过滤作词 / 作曲 / 编曲等制作人员行")
        self.chk_ls_auto_bilingual = MiuixCheckBox("含翻译时自动切双语并合成")
        self.chk_ls_to_simp = MiuixCheckBox("繁体翻译自动转简体")
        for chk in (self.chk_ls_prefer_verbatim, self.chk_ls_keep_ts,
                    self.chk_ls_filter_credits, self.chk_ls_auto_bilingual,
                    self.chk_ls_to_simp):
            ic.v.addWidget(chk)
        lay.addWidget(ic)
        lay.addStretch(1)

        scroll.setWidget(container)
        return scroll

    def _browse_lddc_dir(self) -> None:
        picked = QFileDialog.getExistingDirectory(
            self, "选择 LDDC 仓库或源码根目录", self.edit_lddc_dir.text().strip() or "",
        )
        if picked:
            self.edit_lddc_dir.setText(picked)

    def _refresh_lddc_status(self) -> None:
        info = lyric_search.lddc_status(self.edit_lddc_dir.text().strip())
        if info["available"]:
            self.lbl_lddc_status.setStyleSheet("color:#128A5B; font-size:12px;")
            self.lbl_lddc_status.setText(f"● LDDC 已就绪：{info['path']}")
        else:
            self.lbl_lddc_status.setStyleSheet("color:#7E8594; font-size:12px;")
            self.lbl_lddc_status.setText("○ 未检测到 LDDC，使用内置多源")

    # -------------------------------------------------------- Page 5: 样式库管理
    def _build_library_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        card = Card("全局样式库管理")
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("可用样式库"))
        self.lib_combo = MiuixComboBox()
        self.lib_combo.setMinimumWidth(220)
        self.lib_combo.currentTextChanged.connect(self._on_library_changed)
        top.addWidget(self.lib_combo, 1)
        self.btn_lib_new = button("新建库", "Secondary")
        self.btn_lib_del = button("删除库", "Secondary")
        self.btn_lib_import = button("从 ASS 导入…", "Secondary")
        self.btn_lib_new.clicked.connect(self._new_library)
        self.btn_lib_del.clicked.connect(self._delete_library)
        self.btn_lib_import.clicked.connect(self._import_into_library)
        top.addWidget(self.btn_lib_new)
        top.addWidget(self.btn_lib_del)
        top.addWidget(self.btn_lib_import)
        card.v.addLayout(top)

        cat_row = QHBoxLayout()
        cat_row.setSpacing(8)
        self.cat_seg = Segmented(["全部", *style_lib.STYLE_CATEGORIES], "全部")
        self.cat_seg.changed.connect(self._on_category_changed)
        cat_row.addWidget(self.cat_seg)
        cat_row.addStretch(1)
        self.lib_count_lbl = QLabel("")
        self.lib_count_lbl.setStyleSheet("color:#8A909C; font-size:11.5px;")
        cat_row.addWidget(self.lib_count_lbl)
        card.v.addLayout(cat_row)

        list_row = QHBoxLayout()
        list_row.setSpacing(8)
        self.lib_list = QListWidget()
        self.lib_list.setIconSize(QSize(14, 14))
        self.lib_list.doubleClicked.connect(lambda _i: self._edit_lib_style())
        list_row.addWidget(self.lib_list, 1)

        move_col = QVBoxLayout()
        move_col.setSpacing(4)
        self.btn_lib_up = QToolButton(); self.btn_lib_up.setText("▲")
        self.btn_lib_down = QToolButton(); self.btn_lib_down.setText("▼")
        self.btn_lib_top = QToolButton(); self.btn_lib_top.setText("⤒")
        self.btn_lib_bottom = QToolButton(); self.btn_lib_bottom.setText("⤓")
        self.btn_lib_sort = QToolButton(); self.btn_lib_sort.setText("A↕")
        for btn, act in ((self.btn_lib_up, "up"), (self.btn_lib_down, "down"),
                         (self.btn_lib_top, "top"), (self.btn_lib_bottom, "bottom")):
            btn.setFixedSize(30, 30)
            btn.clicked.connect(lambda _=False, a=act: self._move_lib_style(a))
            move_col.addWidget(btn)
        self.btn_lib_sort.setFixedSize(30, 30)
        self.btn_lib_sort.clicked.connect(self._sort_lib_styles)
        move_col.addWidget(self.btn_lib_sort)
        move_col.addStretch(1)
        list_row.addLayout(move_col)
        card.v.addLayout(list_row, 1)

        ops = QHBoxLayout()
        ops.setSpacing(8)
        self.btn_style_new = button("新建样式", "Secondary")
        self.btn_style_edit = button("编辑样式", "Secondary")
        self.btn_style_copy = button("复制样式", "Secondary")
        self.btn_style_del = button("删除样式", "Ghost")
        self.btn_style_new.clicked.connect(self._new_lib_style)
        self.btn_style_edit.clicked.connect(self._edit_lib_style)
        self.btn_style_copy.clicked.connect(self._copy_lib_style)
        self.btn_style_del.clicked.connect(self._delete_lib_style)
        for btn in (self.btn_style_new, self.btn_style_edit,
                    self.btn_style_copy, self.btn_style_del):
            ops.addWidget(btn)
        ops.addStretch(1)
        card.v.addLayout(ops)

        lay.addWidget(card, 1)
        return page

    def _reload_libraries(self, select: str | None = None) -> None:
        names = style_lib.list_libraries()
        self.lib_combo.blockSignals(True)
        self.lib_combo.clear()
        self.lib_combo.addItems(names)
        chosen = (select if select in names
                  else (self.library_name if self.library_name in names else names[0]))
        self.lib_combo.setCurrentText(chosen)
        self.lib_combo.blockSignals(False)
        self._load_library(chosen)

    def _on_library_changed(self, name: str) -> None:
        if name:
            self._load_library(name)

    def _load_library(self, name: str) -> None:
        self.library_name = name
        self.library = style_lib.load_library(name)
        self._refresh_lib_list(0)

    def _save_library(self) -> None:
        if self.library_name:
            style_lib.save_library(self.library_name, self.library)
            self.styles_changed = True
            self._refresh_rule_combo_options()

    def _on_category_changed(self, cat: str) -> None:
        self._lib_category = cat or "全部"
        self._refresh_lib_list(self._selected_lib_index())

    def _selected_lib_index(self) -> int:
        item = self.lib_list.currentItem()
        if item is not None:
            idx = item.data(Qt.UserRole)
            if idx is not None:
                return int(idx)
        return -1

    def _refresh_lib_list(self, select_real: int = 0) -> None:
        bindings = self._collect_bindings(validate=False) or settings.load_track_bindings()
        self.lib_list.blockSignals(True)
        self.lib_list.clear()
        visible_row = -1
        for real_idx, entry in enumerate(self.library):
            name = str(entry.get("Name") or "未命名")
            cat = style_lib.classify_style(name, bindings)
            if self._lib_category != "全部" and cat != self._lib_category:
                continue
            font = str(entry.get("Fontname") or "")
            size = str(entry.get("Fontsize") or "")
            label = f"{name}   [{cat}]   ·   {font} {size}pt"
            item = QListWidgetItem(_swatch_icon(entry.get("PrimaryColour") or ""), label)
            item.setData(Qt.UserRole, real_idx)
            item.setSizeHint(QSize(0, 32))
            self.lib_list.addItem(item)
            if real_idx == select_real:
                visible_row = self.lib_list.count() - 1
        self.lib_list.blockSignals(False)
        if self.lib_list.count():
            self.lib_list.setCurrentRow(visible_row if visible_row >= 0 else 0)
        self.lib_count_lbl.setText(
            f"显示 {self.lib_list.count()} / 共 {len(self.library)} 个样式")
        can_reorder = self._lib_category == "全部"
        for btn in (self.btn_lib_up, self.btn_lib_down,
                    self.btn_lib_top, self.btn_lib_bottom, self.btn_lib_sort):
            btn.setEnabled(can_reorder)

    def _new_library(self) -> None:
        name, ok = dialogs.ask_text(
            self, "新建样式库", "输入新的全局样式库名称", placeholder="例如：默认双语库")
        if not ok or not name.strip():
            return
        created = style_lib.create_library(name.strip(), [])
        self.library_name = created
        self._reload_libraries(created)

    def _delete_library(self) -> None:
        if not self.library_name:
            return
        if not dialogs.ask_confirm(
                self, "删除样式库", f"确定删除样式库「{self.library_name}」？",
                ok_text="删除", danger=True):
            return
        style_lib.delete_library(self.library_name)
        self.library_name = ""
        self._reload_libraries()

    def _import_into_library(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "从 ASS 脚本导入样式到样式库", "", "ASS 脚本 (*.ass *.ASS);;所有文件 (*)")
        if not path:
            return
        try:
            other = assfile.load(Path(path))
        except Exception as exc:  # noqa: BLE001
            dialogs.show_warning(self, "导入样式", f"读取脚本失败：{exc}")
            return
        if not other.styles:
            dialogs.show_warning(self, "导入样式", "脚本中没有可导入的样式")
            return
        incoming: dict[str, dict] = {}
        order: list[str] = []
        for st in other.styles:
            name = str(st.name or "").strip()
            if not name:
                continue
            vals = {k: str(st.values.get(k, "0")) for k in assfile.STYLE_FIELDS}
            vals["Name"] = name
            if name not in incoming:
                order.append(name)
            incoming[name] = vals
        existing_pos = {str(s.get("Name") or ""): i for i, s in enumerate(self.library)}
        for name in order:
            if name in existing_pos:
                self.library[existing_pos[name]] = incoming[name]
            else:
                self.library.append(incoming[name])
                existing_pos[name] = len(self.library) - 1
        self._save_library()
        self._refresh_lib_list(0)
        dialogs.show_info(self, "导入样式", f"已导入并合并 {len(order)} 个样式到「{self.library_name}」。")

    def _unique_lib_style_name(self, base: str) -> str:
        name = base
        n = 2
        existing = {str(s.get("Name") or "") for s in self.library}
        while name in existing:
            name = f"{base} {n}"
            n += 1
        return name

    def _validate_lib_style_name(self, name: str, skip_idx: int = -1) -> str | None:
        name = str(name or "").strip()
        if not name:
            dialogs.show_warning(self, "样式库", "样式名称不能为空")
            return None
        if "," in name or "\n" in name or "\r" in name:
            dialogs.show_warning(self, "样式库", "样式名称不能包含英文逗号或换行符")
            return None
        for i, entry in enumerate(self.library):
            if i == skip_idx:
                continue
            if str(entry.get("Name") or "") == name:
                dialogs.show_warning(self, "样式库", f"样式名已存在：{name}")
                return None
        return name

    def _new_lib_style(self) -> None:
        from .style_editor import StyleEditorDialog  # noqa: PLC0415

        values = _default_style(self._unique_lib_style_name("新样式"))
        inserted = -1

        def apply(new_vals: dict) -> bool:
            nonlocal inserted
            name = self._validate_lib_style_name(new_vals.get("Name") or "", inserted)
            if name is None:
                return False
            cleaned = {k: str(new_vals.get(k, "0")) for k in assfile.STYLE_FIELDS}
            cleaned["Name"] = name
            if inserted < 0:
                self.library.append(cleaned)
                inserted = len(self.library) - 1
            else:
                self.library[inserted] = cleaned
            self._save_library()
            self._refresh_lib_list(inserted)
            return True

        StyleEditorDialog(values, self, apply, scope=f"样式库 · {self.library_name}").exec()

    def _edit_lib_style(self) -> None:
        from .style_editor import StyleEditorDialog  # noqa: PLC0415

        idx = self._selected_lib_index()
        if not (0 <= idx < len(self.library)):
            return
        values = dict(self.library[idx])

        def apply(new_vals: dict) -> bool:
            name = self._validate_lib_style_name(new_vals.get("Name") or "", idx)
            if name is None:
                return False
            cleaned = {k: str(new_vals.get(k, "0")) for k in assfile.STYLE_FIELDS}
            cleaned["Name"] = name
            self.library[idx] = cleaned
            self._save_library()
            self._refresh_lib_list(idx)
            return True

        StyleEditorDialog(values, self, apply, scope=f"样式库 · {self.library_name}").exec()

    def _copy_lib_style(self) -> None:
        idx = self._selected_lib_index()
        if not (0 <= idx < len(self.library)):
            return
        src = dict(self.library[idx])
        src["Name"] = self._unique_lib_style_name(str(src.get("Name") or "样式"))
        self.library.append(src)
        self._save_library()
        self._refresh_lib_list(len(self.library) - 1)

    def _delete_lib_style(self) -> None:
        idx = self._selected_lib_index()
        if not (0 <= idx < len(self.library)):
            return
        name = str(self.library[idx].get("Name") or "")
        if not dialogs.ask_confirm(
                self, "删除样式", f"确定从样式库删除「{name}」？",
                ok_text="删除", danger=True):
            return
        self.library.pop(idx)
        self._save_library()
        self._refresh_lib_list(min(idx, len(self.library) - 1))

    def _move_lib_style(self, action: str) -> None:
        idx = self._selected_lib_index()
        if not (0 <= idx < len(self.library)):
            return
        if action == "up" and idx > 0:
            self.library[idx - 1], self.library[idx] = self.library[idx], self.library[idx - 1]
            new_idx = idx - 1
        elif action == "down" and idx < len(self.library) - 1:
            self.library[idx + 1], self.library[idx] = self.library[idx], self.library[idx + 1]
            new_idx = idx + 1
        elif action == "top" and idx > 0:
            self.library.insert(0, self.library.pop(idx))
            new_idx = 0
        elif action == "bottom" and idx < len(self.library) - 1:
            self.library.append(self.library.pop(idx))
            new_idx = len(self.library) - 1
        else:
            return
        self._save_library()
        self._refresh_lib_list(new_idx)

    def _sort_lib_styles(self) -> None:
        self.library.sort(key=lambda s: str(s.get("Name") or "").casefold())
        self._save_library()
        self._refresh_lib_list(0)

    # -------------------------------------------------------- 读写与保存
    def _apply_general_to_ui(self, data: dict) -> None:
        self.chk_auto_sep.setChecked(bool(data.get("auto_separate_on_open", True)))
        self.chk_auto_singer.setChecked(bool(data.get("auto_match_singer", True)))
        self._set_combo_data(
            self.cmb_reading_mode,
            str(data.get("reading_mode") or "local").strip().lower(),
        )
        self._set_combo_data(
            self.cmb_align_engine,
            str(data.get("align_engine") or "milikara").strip().lower(),
        )
        self._populate_gpu_combo(settings.load_gpu_device(data), force=False)
        render_defs = settings.load_render_defaults(data)
        self._set_combo_data(self.cmb_decode, render_defs.get("decode", "hw"))

    def _apply_render_to_ui(self, data: dict) -> None:
        rdef = settings.load_render_defaults(data)
        self._set_combo_data(self.cmb_def_encoder, rdef.get("encoder", "nvenc"))
        self._set_combo_data(self.cmb_def_codec, rdef.get("codec", "hevc"))
        self._set_combo_data(self.cmb_def_depth, int(rdef.get("depth", 8)))
        self._set_combo_data(self.cmb_def_preset, rdef.get("preset", "quality"))
        self._set_combo_data(self.cmb_def_rate_mode, rdef.get("rate_mode", "vbr"))
        self.spin_def_bitrate.setValue(int(rdef.get("bitrate", 800)))
        self.spin_def_vbr_quality.setValue(int(rdef.get("vbr_quality", 0)))
        self.chk_def_cover.setChecked(bool(rdef.get("export_cover", False)))
        self.chk_def_keep_audio.setChecked(bool(rdef.get("keep_audio", True)))
        self._sync_def_render_controls()
        self._populate_export_tags(
            settings.load_export_tags(data),
            settings.load_default_export_tags(data),
        )

    def _apply_params_to_ui(self, params: dict) -> None:
        for key in ("advance", "extend", "sep"):
            self.spins[key].setValue(int(params.get(key, 0)))
        self.chk_countdown.setChecked(bool(params.get("countdown", True)))
        self.countdown_edit.setText(str(params.get("countdown_text") or "●●●"))
        res = params.get("play_res") or [1920, 1080]
        self.play_res.setCurrentIndex(0 if int(res[0]) <= 1920 else 1)
        self.chk_singer.setChecked(bool(params.get("singer_color", True)))
        if hasattr(self, "spin_furigana_offset"):
            self.spin_furigana_offset.setValue(
                max(-30, min(40, int(params.get("furigana_offset", 18)))))

    def _apply_lyric_search_to_ui(self, data: dict) -> None:
        ls = settings.load_lyric_search(data)
        self._set_combo_data(self.cmb_ls_engine, ls.get("engine", "auto"))
        self.edit_lddc_dir.setText(str(ls.get("lddc_dir") or ""))
        enabled = set(ls.get("sources") or [s[0] for s in lyric_search.SOURCES])
        for code, chk in self.chk_ls_sources.items():
            chk.setChecked(code in enabled)
        self._set_combo_data(self.cmb_ls_default_src, ls.get("default_source", "all"))
        self.spin_ls_limit.setValue(int(ls.get("limit", 10)))
        self.chk_ls_prefer_verbatim.setChecked(bool(ls.get("prefer_verbatim", True)))
        self.chk_ls_keep_ts.setChecked(bool(ls.get("keep_timestamps", True)))
        self.chk_ls_filter_credits.setChecked(bool(ls.get("filter_credits", True)))
        self.chk_ls_auto_bilingual.setChecked(bool(ls.get("auto_bilingual", True)))
        self.chk_ls_to_simp.setChecked(bool(ls.get("trans_to_simplified", False)))
        self._refresh_lddc_status()

    def _load_from_settings(self) -> None:
        data = settings.load()
        self._apply_general_to_ui(data)
        self._populate_bindings_cards(settings.load_track_bindings(data))
        self._apply_params_to_ui(settings.load_template_defaults(data))
        self._apply_render_to_ui(data)
        self._apply_lyric_search_to_ui(data)

    @staticmethod
    def _trans_value(combo: MiuixComboBox) -> str:
        text = combo.currentText().strip()
        return "" if text in ("", _NONE_TRANS) else text

    def _collect_bindings(self, validate: bool = True) -> dict[str, dict] | None:
        rules: dict[str, dict] = {}
        for idx, rec in enumerate(self._rule_rows):
            raw_key = rec["rule_key"]
            key = "__default__" if raw_key == "__default__" else rec["name_edit"].text().strip()
            if validate and not key:
                dialogs.show_warning(self, "设置", f"第 {idx + 1} 行的歌词页名称不能为空")
                return None
            if validate and key in rules:
                dialogs.show_warning(self, "设置", f"歌词页名称重复：{key}")
                return None
            single = rec["mode_combo"].currentIndex() == 1
            s1 = rec["s1"].currentText().strip()
            s2 = rec["s2"].currentText().strip()
            if validate and (not s1 or (not single and not s2)):
                label = _DEFAULT_LABEL if key == "__default__" else key
                dialogs.show_warning(self, "设置", f"「{label}」的主样式不能为空")
                return None
            styles = [s1 or "K1"] if single else [s1 or "K1", s2 or "K2"]
            trans_styles = ([self._trans_value(rec["t1"])] if single
                            else [self._trans_value(rec["t1"]),
                                  self._trans_value(rec["t2"])])
            rules[key or f"__row_{idx}"] = {
                "mode": "single" if single else "dual",
                "styles": styles,
                "trans_styles": trans_styles,
                "countdown": bool(rec["chk_cd"].isChecked()),
            }
        return rules

    def _collect_params(self) -> dict:
        res = [1920, 1080] if self.play_res.currentIndex() == 0 else [2560, 1440]
        return {
            "advance": int(self.spins["advance"].value()),
            "extend": int(self.spins["extend"].value()),
            "sep": int(self.spins["sep"].value()),
            "countdown": bool(self.chk_countdown.isChecked()),
            "countdown_text": self.countdown_edit.text().strip() or "●●●",
            "play_res": res,
            "singer_color": bool(self.chk_singer.isChecked()),
            "furigana_offset": int(self.spin_furigana_offset.value()),
        }

    def _collect_render_defaults(self) -> dict:
        return {
            "encoder": self.cmb_def_encoder.currentData() or "nvenc",
            "codec": self.cmb_def_codec.currentData() or "hevc",
            "depth": int(self.cmb_def_depth.currentData() or 8),
            "preset": self.cmb_def_preset.currentData() or "quality",
            "rate_mode": self.cmb_def_rate_mode.currentData() or "vbr",
            "bitrate": int(self.spin_def_bitrate.value()),
            "vbr_quality": int(self.spin_def_vbr_quality.value()),
            "decode": self.cmb_decode.currentData() or "hw",
            "export_cover": bool(self.chk_def_cover.isChecked()),
            "keep_audio": bool(self.chk_def_keep_audio.isChecked()),
        }

    def _collect_lyric_search(self) -> dict:
        sources = [
            code for code, chk in self.chk_ls_sources.items() if chk.isChecked()
        ]
        if not sources:
            sources = [s[0] for s in lyric_search.SOURCES]
        return {
            "engine": self.cmb_ls_engine.currentData() or "auto",
            "lddc_dir": self.edit_lddc_dir.text().strip(),
            "sources": sources,
            "default_source": self.cmb_ls_default_src.currentData() or "all",
            "limit": int(self.spin_ls_limit.value()),
            "prefer_verbatim": bool(self.chk_ls_prefer_verbatim.isChecked()),
            "keep_timestamps": bool(self.chk_ls_keep_ts.isChecked()),
            "filter_credits": bool(self.chk_ls_filter_credits.isChecked()),
            "auto_bilingual": bool(self.chk_ls_auto_bilingual.isChecked()),
            "trans_to_simplified": bool(self.chk_ls_to_simp.isChecked()),
        }

    def _save_and_close(self) -> None:
        bindings = self._collect_bindings(validate=True)
        if bindings is None:
            return
        tags, default_tags = self._collect_export_tags()
        data = settings.load()
        data["auto_separate_on_open"] = bool(self.chk_auto_sep.isChecked())
        data["auto_match_singer"] = bool(self.chk_auto_singer.isChecked())
        data["reading_mode"] = self.cmb_reading_mode.currentData() or "local"
        data["align_engine"] = self.cmb_align_engine.currentData() or "milikara"
        data["gpu_device"] = self.cmb_gpu_device.currentData() or "auto"
        data["render_defaults"] = self._collect_render_defaults()
        data["export_tags"] = tags
        data["default_export_tags"] = default_tags
        data["track_bindings"] = bindings
        data["template_defaults"] = self._collect_params()
        data["lyric_search"] = self._collect_lyric_search()
        settings.save(data)
        self.saved = True
        self.accept()

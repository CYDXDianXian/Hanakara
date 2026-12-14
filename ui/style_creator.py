"""直观可视化新建歌词样式弹窗：共用基础 + 套组分页 + 联动 aegisub-cli 实时渲染预览。"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QRectF, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from core import assfile, preview as preview_core, styles as style_lib, template as template_core
from . import dialogs
from .miuix import MiuixCheckBox, MiuixComboBox, MiuixSpinBox
from .widgets import Card, Segmented, button


_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_ALIGN_ROWS = (
    (7, "7 左上"), (8, "8 中上"), (9, "9 右上"),
    (4, "4 左中"), (5, "5 正中"), (6, "6 右中"),
    (1, "1 左下"), (2, "2 中下"), (3, "3 右下"),
)


class _RealPreviewWorker(QThread):
    """后台运行 aegisub-cli + ffmpeg，在 1920x1080 空白画布上渲染真实样式效果。"""

    rendered = Signal(int, QPixmap, str)  # seq, pixmap, status_msg

    def __init__(self, seq: int, styles: list[dict], *,
                 preview_with_trans: bool, single_mode: bool, parent=None):
        super().__init__(parent)
        self.seq = int(seq)
        self.styles = [dict(s) for s in styles]
        self.preview_with_trans = bool(preview_with_trans)
        self.single_mode = bool(single_mode)

    def run(self) -> None:
        info = template_core.toolchain_info()
        ff = preview_core.ffmpeg_path()
        if not info.get("ok") or not ff:
            self.rendered.emit(self.seq, QPixmap(), "未检测到 aegisub-cli / ffmpeg，已显示排版示意图")
            return
        cli = Path(info["cli"])
        lua = Path(info["automation"]) / "autoload" / "kara-templater.lua"
        if not cli.is_file() or not lua.is_file():
            self.rendered.emit(self.seq, QPixmap(), "缺少 kara-templater.lua，已显示排版示意图")
            return

        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_dir = Path(tmp)
                doc = assfile.load(template_core.builtin_template())
                doc.info["PlayResX"] = "1920"
                doc.info["PlayResY"] = "1080"

                if self.preview_with_trans:
                    active_styles = [
                        s for s in self.styles
                        if not str(s.get("Name") or "").endswith("无翻译")
                    ]
                else:
                    no_trans = [
                        s for s in self.styles
                        if str(s.get("Name") or "").endswith("无翻译")
                    ]
                    active_styles = no_trans or [
                        s for s in self.styles
                        if not str(s.get("Name") or "").endswith("翻译")
                    ]

                main_names: list[str] = []
                trans_names: list[str] = []
                for st_dict in active_styles:
                    name = str(st_dict.get("Name") or "").strip()
                    if not name:
                        continue
                    existing = doc.style(name)
                    if existing is not None:
                        existing.values.update(st_dict)
                    else:
                        doc.styles.append(assfile.Style(st_dict))
                    if name.endswith("翻译") and not name.endswith("无翻译"):
                        trans_names.append(name)
                    else:
                        main_names.append(name)

                if not main_names:
                    self.rendered.emit(self.seq, QPixmap(), "无可用预览样式")
                    return

                template_core._ensure_template_style_hooks(
                    doc, set(main_names), set(trans_names), None, replace=True)
                for ev in doc.events:
                    if ev.comment and "color_table" in ev.text:
                        span = template_core._color_table_span(ev.text)
                        if span:
                            ev.text = (
                                ev.text[:span[0]]
                                + '["预览"]="&H6D41DD&"'
                                + ev.text[span[1]:]
                            )
                        break

                template_core._prune_unused_template_features(
                    doc,
                    has_intro=False,
                    has_trans=bool(trans_names),
                    has_progress=False,
                    has_sweep=False,
                    used_styles={"Default"} | set(main_names) | set(trans_names),
                )
                doc.events = [
                    ev for ev in doc.events
                    if ev.comment and ev.name != "line_scroll"
                ]
                for ev in doc.events:
                    if ev.comment and "template" in ev.effect.lower():
                        ev.text = re.sub(r"\\fad\([^)]*\)", "", ev.text)

                s1 = main_names[0]
                s2 = main_names[1] if len(main_names) >= 2 else main_names[0]
                # 第 1 行呈 overlay 已唱高亮态（\k1），第 2 行呈 base 未唱底色态（\k400）
                doc.events.append(assfile.Event(
                    layer=0, start=0, end=6000, style=s1, name="预览", effect="karaoke",
                    text=(
                        r"{\k1}歌詞|かし{\k1}テスト{\k1}Dream|ドリーム{\k1}の"
                        r"{\k1}世界|せかい{\k1}へ{\k1}2026{\k1}年|ねん{\k1}の{\k1}光|ひかり"
                    ),
                    comment=False,
                ))
                if not self.single_mode and len(main_names) >= 2:
                    doc.events.append(assfile.Event(
                        layer=0, start=0, end=6000, style=s2, name="预览", effect="karaoke",
                        text=(
                            r"{\k400}字幕|じまく{\k400}プレビュー{\k400}Star|スター{\k400}と"
                            r"{\k400}未来|みらい{\k400}の{\k400}123{\k400}番目|ばんめ"
                        ),
                        comment=False,
                    ))
                if self.preview_with_trans and trans_names:
                    t1 = trans_names[0]
                    t2 = trans_names[1] if len(trans_names) >= 2 else trans_names[0]
                    doc.events.append(assfile.Event(
                        layer=0, start=0, end=6000, style=t1, name="预览", effect="karaoke",
                        text="第一行完整测试翻译文本 Sample Text 2026 用于检查边距与排版效果",
                        comment=False,
                    ))
                    if not self.single_mode and len(trans_names) >= 2:
                        doc.events.append(assfile.Event(
                            layer=0, start=0, end=6000, style=t2, name="预览", effect="karaoke",
                            text="第二行完整测试翻译文本 Preview Line 123 用于检查对齐与行距效果",
                            comment=False,
                        ))

                src_ass = tmp_dir / "src.ass"
                out_ass = tmp_dir / "out.ass"
                out_png = tmp_dir / "preview.png"
                assfile.save(doc, src_ass)

                res_cli = subprocess.run(
                    [str(cli), "--loglevel", "1", "--automation", str(lua),
                     str(src_ass), str(out_ass), template_core.TEMPLATE_MACRO],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    creationflags=_CREATE_NO_WINDOW, timeout=20,
                )
                if res_cli.returncode != 0 or not out_ass.is_file():
                    self.rendered.emit(self.seq, QPixmap(), "aegisub-cli 渲染失败，显示排版示意图")
                    return

                res_ff = subprocess.run(
                    [ff, "-y", "-f", "lavfi", "-i", "color=c=#181C24:s=1920x1080:d=0.8",
                     "-vf", "subtitles=out.ass:original_size=1920x1080",
                     "-ss", "0.50", "-frames:v", "1", "preview.png"],
                    cwd=str(tmp_dir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    creationflags=_CREATE_NO_WINDOW, timeout=20,
                )
                if res_ff.returncode != 0 or not out_png.is_file():
                    self.rendered.emit(self.seq, QPixmap(), "ffmpeg 渲染失败，显示排版示意图")
                    return

                pix = QPixmap(str(out_png))
                if pix.isNull():
                    self.rendered.emit(self.seq, QPixmap(), "预览图加载失败")
                    return
                self.rendered.emit(self.seq, pix, "aegisub-cli 实时渲染 (1920 × 1080)")
        except Exception as exc:  # noqa: BLE001
            self.rendered.emit(self.seq, QPixmap(), f"实时预览异常：{exc}")


class _LayoutPreviewCanvas(QWidget):
    """16:9 实时预览画布：优先展示 aegisub-cli + ffmpeg 渲染图，兜底显示排版示意图。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._styles: list[dict] = []
        self._pixmap: QPixmap = QPixmap()
        self.setMinimumSize(400, 240)
        self.setFixedHeight(260)

    def set_styles(self, styles: list[dict]) -> None:
        self._styles = list(styles or [])
        self.update()

    def set_rendered_pixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        cw = min(w - 8, int((h - 8) * 16 / 9))
        ch = int(cw * 9 / 16)
        ox = (w - cw) / 2.0
        oy = (h - ch) / 2.0
        canvas = QRectF(ox, oy, cw, ch)

        if not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                int(cw), int(ch), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            px = ox + (cw - scaled.width()) / 2.0
            py = oy + (ch - scaled.height()) / 2.0
            p.drawPixmap(int(px), int(py), scaled)
            p.setPen(QPen(QColor("#D5DCE8"), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(canvas, 8, 8)
            p.end()
            return

        p.setPen(QPen(QColor("#D5DCE8"), 1.2))
        p.setBrush(QColor("#1A1F2B"))
        p.drawRoundedRect(canvas, 8, 8)

        sx = cw / 1920.0
        sy = ch / 1080.0
        p.setPen(QPen(QColor(255, 255, 255, 28), 1, Qt.DashLine))
        p.drawLine(ox + cw / 2, oy + 8, ox + cw / 2, oy + ch - 8)
        p.drawLine(ox + 8, oy + ch / 2, ox + cw - 8, oy + ch / 2)

        for st in self._styles:
            name = str(st.get("Name") or "")
            is_trans = name.endswith("翻译") and not name.endswith("无翻译")
            align = int(st.get("Alignment") or 1)
            ml = int(st.get("MarginL") or 0) * sx
            mr = int(st.get("MarginR") or 0) * sx
            mv = int(st.get("MarginV") or 0) * sy
            fsize = max(8.0, int(st.get("Fontsize") or 60) * sy * 0.9)
            box_h = max(14.0, fsize * 1.15)
            box_w = max(56.0, min(cw * 0.48, (cw - ml - mr) * 0.62))

            col = (align - 1) % 3
            row = (align - 1) // 3
            bx = ox + ml if col == 0 else (ox + cw - mr - box_w if col == 2 else ox + ml + max(0.0, (cw - ml - mr - box_w) / 2.0))
            by = oy + mv if row == 2 else (oy + ch - mv - box_h if row == 0 else oy + (ch - box_h) / 2.0)
            bx = max(ox + 4, min(ox + cw - box_w - 4, bx))
            by = max(oy + 4, min(oy + ch - box_h - 4, by))
            rect = QRectF(bx, by, box_w, box_h)

            fill = QColor(110, 175, 255, 58) if not is_trans else QColor(255, 198, 109, 55)
            border = QColor("#67A8FF") if not is_trans else QColor("#FFC46B")
            p.setPen(QPen(border, 1.2))
            p.setBrush(fill)
            p.drawRoundedRect(rect, 5, 5)

            font = QFont(self.font())
            font.setPixelSize(max(9, min(14, int(box_h * 0.62))))
            font.setBold(not is_trans)
            p.setFont(font)
            p.setPen(QColor("#F4F7FC"))
            align_flag = (
                Qt.AlignLeft if col == 0 else (Qt.AlignRight if col == 2 else Qt.AlignHCenter)
            ) | Qt.AlignVCenter
            p.drawText(rect.adjusted(6, 0, -6, 0), align_flag,
                       f"{name} ({st.get('Fontsize')}pt)")

        p.end()


class StyleCreatorDialog(dialogs.MiuixDialog):
    """最直观的新建歌词样式窗口：上方共用基础 + 下方按套组分页联动右侧实时预览。"""

    def __init__(self, existing_names: set[str] | None = None,
                 base_main: dict | None = None,
                 base_trans: dict | None = None,
                 edit_group: dict | None = None,
                 parent=None):
        track_label = str((edit_group or {}).get("track_name") or "").strip()
        dlg_title = f"编辑样式组 · {track_label}" if edit_group else "新建歌词样式"
        super().__init__(
            parent,
            title=dlg_title,
            subtitle="左边切换套组调字号与离底高度，右边实时查看渲染效果",
            surface="root",
            resizable=True,
        )
        self.resize(980, 650)
        self._existing = {str(n).strip() for n in (existing_names or set()) if str(n).strip()}
        self._edit_group = dict(edit_group) if edit_group else None
        self._base_main = dict(base_main) if base_main else None
        self._base_trans = dict(base_trans) if base_trans else None
        self._result_styles: list[dict] = []
        self._single_align = 2
        self._preview_seq = 0
        self._worker: _RealPreviewWorker | None = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(400)
        self._preview_timer.timeout.connect(self._run_real_preview)

        self.mode_seg = Segmented(["双行交错（两对）", "单个样式"], "双行交错（两对）")
        self.mode_seg.changed.connect(self._on_mode_changed)
        self.body.addWidget(self.mode_seg, 0, Qt.AlignLeft)

        split = QHBoxLayout()
        split.setSpacing(14)

        # ---------------- 左侧：上下两张清爽卡片 ----------------
        left_col = QVBoxLayout()
        left_col.setSpacing(10)

        # Card 1: 共用基础（名称、字体、左右边距、套组开关与绑定）
        base_card = Card("共用基础")
        base_card.v.setContentsMargins(14, 10, 14, 12)
        base_card.v.setSpacing(8)
        base_grid = QGridLayout()
        base_grid.setHorizontalSpacing(10)
        base_grid.setVerticalSpacing(8)

        self.lbl_name1 = QLabel("第1行 (左下)")
        self.name1_edit = QLineEdit("K5")
        self.lbl_name2 = QLabel("第2行 (右下)")
        self.name2_edit = QLineEdit("K6")
        base_grid.addWidget(self.lbl_name1, 0, 0)
        base_grid.addWidget(self.name1_edit, 0, 1)
        base_grid.addWidget(self.lbl_name2, 0, 2)
        base_grid.addWidget(self.name2_edit, 0, 3)

        fonts = sorted(set(QFontDatabase.families()))
        def_main_font = str((self._base_main or {}).get("Fontname") or "Zen Maru Gothic Black")
        def_main_size = int((self._base_main or {}).get("Fontsize") or 100)
        def_trans_font = str((self._base_trans or {}).get("Fontname") or "Maruko Gothic CJKsc Medium")
        def_trans_size = int((self._base_trans or {}).get("Fontsize") or 62)

        self.font_main_combo = self._make_font_combo(fonts, def_main_font)
        self.near_spin = MiuixSpinBox()
        self.near_spin.setRange(0, 960)
        self.near_spin.setSingleStep(10)
        self.near_spin.setValue(340)
        self.far_spin = MiuixSpinBox()
        self.far_spin.setRange(0, 960)
        self.far_spin.setSingleStep(10)
        self.far_spin.setValue(30)

        base_grid.addWidget(QLabel("主词字体"), 1, 0)
        base_grid.addWidget(self.font_main_combo, 1, 1)
        margin_row = QHBoxLayout()
        margin_row.setSpacing(6)
        margin_row.addWidget(QLabel("靠边"))
        margin_row.addWidget(self.near_spin, 1)
        margin_row.addWidget(QLabel("对向"))
        margin_row.addWidget(self.far_spin, 1)
        base_grid.addWidget(QLabel("水平边距"), 1, 2)
        base_grid.addLayout(margin_row, 1, 3)

        self.chk_with_trans = MiuixCheckBox("同时配置翻译套组（共 6 套）")
        self.chk_with_trans.setChecked(False)
        self.binding_combo = MiuixComboBox()
        self.binding_combo.addItem("仅加入样式库（暂不绑定）", None)
        for track_name in ("主词", "和声", "对唱"):
            self.binding_combo.addItem(f"绑定到「{track_name}」歌词组", track_name)
        self.lbl_binding = QLabel("轨道绑定")
        base_grid.addWidget(self.chk_with_trans, 2, 0, 1, 2)
        base_grid.addWidget(self.lbl_binding, 2, 2)
        base_grid.addWidget(self.binding_combo, 2, 3)

        self.single_align_box = QWidget()
        ag_grid = QGridLayout(self.single_align_box)
        ag_grid.setContentsMargins(0, 2, 0, 0)
        ag_grid.setSpacing(4)
        self._align_group = QButtonGroup(self)
        self._align_group.setExclusive(True)
        for idx, (aval, alabel) in enumerate(_ALIGN_ROWS):
            btn = QPushButton(alabel)
            btn.setCheckable(True)
            btn.setFixedHeight(26)
            btn.setChecked(aval == self._single_align)
            btn.setStyleSheet(
                "QPushButton { background:#F5F7FA; border:1px solid #E1E5ED; border-radius:7px;"
                " font-size:11.5px; color:#2C3340; }"
                "QPushButton:checked { background:#3482FF; border-color:#3482FF; color:#FFFFFF; }")
            self._align_group.addButton(btn, aval)
            ag_grid.addWidget(btn, idx // 3, idx % 3)
        self._align_group.idClicked.connect(self._on_single_align_clicked)
        self.single_align_box.hide()
        base_grid.addWidget(self.single_align_box, 3, 0, 1, 4)

        base_grid.setColumnStretch(1, 3)
        base_grid.setColumnStretch(3, 3)
        base_card.v.addLayout(base_grid)
        left_col.addWidget(base_card)

        # Card 2: 套组独立排版（同一时间只看一套，并与右侧实时预览联动）
        set_card = Card()
        set_card.v.setContentsMargins(14, 10, 14, 12)
        set_card.v.setSpacing(10)

        set_head = QHBoxLayout()
        set_head.setSpacing(8)
        self.set_seg = Segmented(["无翻译套组", "有翻译套组"], "无翻译套组")
        self.set_seg.changed.connect(self._on_set_switched)
        set_head.addWidget(self.set_seg)
        self.set_align_hint = QLabel("位置：左下 (1) · 右下 (3)")
        self.set_align_hint.setStyleSheet("color:#7E8594; font-size:12px;")
        set_head.addStretch(1)
        set_head.addWidget(self.set_align_hint)
        set_card.v.addLayout(set_head)

        self.set_stack = QStackedWidget()
        set_card.v.addWidget(self.set_stack, 1)

        # Page 0: 无翻译套组（极简 3 框）
        page_nt = QWidget()
        nt_grid = QGridLayout(page_nt)
        nt_grid.setContentsMargins(0, 4, 0, 0)
        nt_grid.setHorizontalSpacing(10)
        nt_grid.setVerticalSpacing(10)
        self.size_main_nt_spin = MiuixSpinBox()
        self.size_main_nt_spin.setRange(12, 240)
        self.size_main_nt_spin.setValue(max(def_main_size, 110))
        self.size_main_nt_spin.setSuffix(" pt")
        self.mv1_nt_spin = MiuixSpinBox()
        self.mv1_nt_spin.setRange(0, 1000)
        self.mv1_nt_spin.setSingleStep(5)
        self.mv1_nt_spin.setValue(190)
        self.lbl_mv2_nt = QLabel("第2行离底")
        self.mv2_nt_spin = MiuixSpinBox()
        self.mv2_nt_spin.setRange(0, 1000)
        self.mv2_nt_spin.setSingleStep(5)
        self.mv2_nt_spin.setValue(40)
        nt_grid.addWidget(QLabel("主词字号"), 0, 0)
        nt_grid.addWidget(self.size_main_nt_spin, 0, 1)
        nt_grid.addWidget(QLabel("第1行离底"), 1, 0)
        nt_grid.addWidget(self.mv1_nt_spin, 1, 1)
        nt_grid.addWidget(self.lbl_mv2_nt, 1, 2)
        nt_grid.addWidget(self.mv2_nt_spin, 1, 3)
        nt_grid.setRowStretch(2, 1)
        nt_grid.setColumnStretch(1, 1)
        nt_grid.setColumnStretch(3, 1)
        self.set_stack.addWidget(page_nt)

        # Page 1: 有翻译套组
        page_tr = QWidget()
        tr_grid = QGridLayout(page_tr)
        tr_grid.setContentsMargins(0, 4, 0, 0)
        tr_grid.setHorizontalSpacing(10)
        tr_grid.setVerticalSpacing(8)
        self.size_main_spin = MiuixSpinBox()
        self.size_main_spin.setRange(12, 240)
        self.size_main_spin.setValue(def_main_size)
        self.size_main_spin.setSuffix(" pt")
        self.size_trans_spin = MiuixSpinBox()
        self.size_trans_spin.setRange(10, 180)
        self.size_trans_spin.setValue(def_trans_size)
        self.size_trans_spin.setSuffix(" pt")
        self.font_trans_combo = self._make_font_combo(fonts, def_trans_font)

        self.mv1_spin = MiuixSpinBox()
        self.mv1_spin.setRange(0, 1000)
        self.mv1_spin.setSingleStep(5)
        self.mv1_spin.setValue(285)
        self.mv1_trans_spin = MiuixSpinBox()
        self.mv1_trans_spin.setRange(0, 1000)
        self.mv1_trans_spin.setSingleStep(5)
        self.mv1_trans_spin.setValue(230)

        self.lbl_mv2 = QLabel("第2行原词离底")
        self.mv2_spin = MiuixSpinBox()
        self.mv2_spin.setRange(0, 1000)
        self.mv2_spin.setSingleStep(5)
        self.mv2_spin.setValue(40)
        self.lbl_mv2_trans = QLabel("第2行翻译离底")
        self.mv2_trans_spin = MiuixSpinBox()
        self.mv2_trans_spin.setRange(0, 1000)
        self.mv2_trans_spin.setSingleStep(5)
        self.mv2_trans_spin.setValue(170)

        tr_grid.addWidget(QLabel("主词字号"), 0, 0)
        tr_grid.addWidget(self.size_main_spin, 0, 1)
        tr_grid.addWidget(QLabel("翻译字号"), 0, 2)
        tr_grid.addWidget(self.size_trans_spin, 0, 3)
        tr_grid.addWidget(QLabel("翻译字体"), 1, 0)
        tr_grid.addWidget(self.font_trans_combo, 1, 1, 1, 3)
        tr_grid.addWidget(QLabel("第1行原词离底"), 2, 0)
        tr_grid.addWidget(self.mv1_spin, 2, 1)
        tr_grid.addWidget(QLabel("第1行翻译离底"), 2, 2)
        tr_grid.addWidget(self.mv1_trans_spin, 2, 3)
        tr_grid.addWidget(self.lbl_mv2, 3, 0)
        tr_grid.addWidget(self.mv2_spin, 3, 1)
        tr_grid.addWidget(self.lbl_mv2_trans, 3, 2)
        tr_grid.addWidget(self.mv2_trans_spin, 3, 3)
        tr_grid.setColumnStretch(1, 1)
        tr_grid.setColumnStretch(3, 1)
        self.set_stack.addWidget(page_tr)

        left_col.addWidget(set_card, 1)
        split.addLayout(left_col, 3)

        # ---------------- 右侧：真实渲染预览 ----------------
        right_card = Card()
        right_card.v.setContentsMargins(14, 12, 14, 12)
        right_card.v.setSpacing(8)

        preview_bar = QHBoxLayout()
        preview_bar.setSpacing(8)
        self.preview_title_lbl = QLabel("实时预览 · 无翻译套组 (1920 × 1080)")
        self.preview_title_lbl.setStyleSheet("color:#1E2430; font-size:13px; font-weight:600;")
        preview_bar.addWidget(self.preview_title_lbl)
        preview_bar.addStretch(1)
        self.btn_refresh_preview = button("刷新预览", "Secondary")
        self.btn_refresh_preview.setFixedHeight(26)
        self.btn_refresh_preview.clicked.connect(self._run_real_preview)
        preview_bar.addWidget(self.btn_refresh_preview)
        right_card.v.addLayout(preview_bar)

        self.preview_canvas = _LayoutPreviewCanvas()
        right_card.v.addWidget(self.preview_canvas)
        self.preview_status = QLabel("准备实时渲染…")
        self.preview_status.setStyleSheet("color:#7E8594; font-size:11.5px;")
        right_card.v.addWidget(self.preview_status)

        self.margin_summary = QLabel("")
        self.margin_summary.setWordWrap(True)
        self.margin_summary.setStyleSheet("color:#667085; font-size:12px; line-height:1.5;")
        right_card.v.addWidget(self.margin_summary)
        right_card.v.addStretch(1)
        split.addWidget(right_card, 2)

        self.body.addLayout(split, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        bottom.addStretch(1)
        btn_cancel = button("取消", "Ghost")
        self.btn_ok = button("保存整组" if self._edit_group else "创建样式", "Primary")
        self.btn_ok.setDefault(True)
        btn_cancel.clicked.connect(self._on_cancel)
        self.btn_ok.clicked.connect(self._on_accept)
        bottom.addWidget(btn_cancel)
        bottom.addWidget(self.btn_ok)
        self.body.addLayout(bottom)

        for w in (self.name1_edit, self.name2_edit):
            w.textChanged.connect(self._on_param_changed)
        for w in (self.font_main_combo, self.font_trans_combo):
            w.currentTextChanged.connect(self._on_param_changed)
        for sp in (self.size_main_nt_spin, self.size_main_spin, self.size_trans_spin,
                   self.near_spin, self.far_spin,
                   self.mv1_nt_spin, self.mv2_nt_spin,
                   self.mv1_spin, self.mv1_trans_spin,
                   self.mv2_spin, self.mv2_trans_spin):
            sp.valueChanged.connect(self._on_param_changed)
        self.chk_with_trans.toggled.connect(self._on_trans_toggled)

        if self._edit_group is not None:
            self._apply_edit_group(self._edit_group)
        else:
            self._on_mode_changed("双行交错（两对）")

    def _apply_edit_group(self, grp: dict) -> None:
        self.lbl_binding.hide()
        self.binding_combo.hide()
        mode = "single" if grp.get("mode") == "single" else "dual"
        main_names = [str(s or "").strip() for s in (grp.get("styles") or []) if str(s or "").strip()]
        nt_names = [str(s or "").strip() for s in (grp.get("no_trans_styles") or []) if str(s or "").strip()]
        smap = grp.get("style_map") or {}

        n1 = main_names[0] if len(main_names) >= 1 else "K1"
        n2 = main_names[1] if len(main_names) >= 2 else (f"{n1}_2")
        # 从冲突集合中剔除本组原有样式，允许原地保存
        own_names = set(main_names) | set(nt_names) | {f"{s}翻译" for s in main_names}
        self._existing -= own_names

        self.name1_edit.setText(n1)
        self.name2_edit.setText(n2)

        st1 = smap.get(n1) or {}
        st2 = smap.get(n2) or {}
        nt1 = smap.get(nt_names[0]) if len(nt_names) >= 1 else None
        nt2 = smap.get(nt_names[1]) if len(nt_names) >= 2 else None
        tr1 = smap.get(f"{n1}翻译")
        tr2 = smap.get(f"{n2}翻译")

        if st1:
            self.font_main_combo.setCurrentText(str(st1.get("Fontname") or "Zen Maru Gothic Black"))
            self.size_main_spin.setValue(int(st1.get("Fontsize") or 100))
            self.mv1_spin.setValue(int(st1.get("MarginV") or 285))
            ml = int(st1.get("MarginL") or 340)
            mr = int(st1.get("MarginR") or 30)
            self.near_spin.setValue(max(ml, mr))
            self.far_spin.setValue(min(ml, mr))
            if mode == "single":
                self._single_align = int(st1.get("Alignment") or 2)
                btn = self._align_group.button(self._single_align)
                if btn is not None:
                    btn.setChecked(True)
        if st2:
            self.mv2_spin.setValue(int(st2.get("MarginV") or 40))

        if nt1:
            self.size_main_nt_spin.setValue(int(nt1.get("Fontsize") or 110))
            self.mv1_nt_spin.setValue(int(nt1.get("MarginV") or 190))
        elif st1:
            self.size_main_nt_spin.setValue(int(st1.get("Fontsize") or 110))
            self.mv1_nt_spin.setValue(int(st1.get("MarginV") or 190))
        if nt2:
            self.mv2_nt_spin.setValue(int(nt2.get("MarginV") or 40))
        elif st2:
            self.mv2_nt_spin.setValue(int(st2.get("MarginV") or 40))

        has_trans_set = bool(tr1 or tr2 or nt1 or nt2)
        if tr1:
            self.font_trans_combo.setCurrentText(str(tr1.get("Fontname") or "Maruko Gothic CJKsc Medium"))
            self.size_trans_spin.setValue(int(tr1.get("Fontsize") or 62))
            self.mv1_trans_spin.setValue(int(tr1.get("MarginV") or 230))
        if tr2:
            self.mv2_trans_spin.setValue(int(tr2.get("MarginV") or 170))

        self.mode_seg.set_current("单个样式" if mode == "single" else "双行交错（两对）", emit=False)
        self.chk_with_trans.setChecked(has_trans_set)
        self._on_mode_changed(self.mode_seg.current())

    @staticmethod
    def _make_font_combo(fonts: list[str], current: str) -> MiuixComboBox:
        combo = MiuixComboBox()
        combo.setEditable(True)
        combo.setMinimumWidth(175)
        if current and current not in fonts:
            combo.addItem(current)
        combo.addItems(fonts[:80] if len(fonts) > 80 else fonts)
        combo.setCurrentText(current)
        if combo.lineEdit() is not None:
            combo.lineEdit().setCursorPosition(0)
            combo.currentTextChanged.connect(
                lambda _t, c=combo: QTimer.singleShot(
                    0, lambda: c.lineEdit().setCursorPosition(0) if c.lineEdit() else None))
        return combo

    def _is_pair_mode(self) -> bool:
        return self.mode_seg.current() == "双行交错（两对）"

    def _preview_with_trans(self) -> bool:
        return self.chk_with_trans.isChecked() and self.set_seg.current() == "有翻译套组"

    def _on_mode_changed(self, _value: str) -> None:
        is_pair = self._is_pair_mode()
        self.lbl_name1.setText("第1行 (左下)" if is_pair else "样式名称")
        self.lbl_name2.setVisible(is_pair)
        self.name2_edit.setVisible(is_pair)
        self.single_align_box.setVisible(not is_pair)
        self.lbl_mv2_nt.setVisible(is_pair)
        self.mv2_nt_spin.setVisible(is_pair)
        self.lbl_mv2.setVisible(is_pair)
        self.mv2_spin.setVisible(is_pair)
        self.lbl_mv2_trans.setVisible(is_pair)
        self.mv2_trans_spin.setVisible(is_pair)
        self.chk_with_trans.setText(
            "同时配置翻译套组（共 6 套）" if is_pair else "同时配置翻译套组（共 3 套）"
        )
        self.set_align_hint.setText(
            "位置锁定：左下 (1) · 右下 (3)" if is_pair else f"当前位置：{self._single_align}"
        )
        self._on_trans_toggled(self.chk_with_trans.isChecked())

    def _on_trans_toggled(self, checked: bool) -> None:
        self.set_seg.setVisible(checked)
        if not checked:
            self.set_seg.set_current("无翻译套组", emit=False)
            self.set_stack.setCurrentIndex(0)
        else:
            self.set_seg.set_current("有翻译套组", emit=False)
            self.set_stack.setCurrentIndex(1)
        self._on_param_changed()

    def _on_set_switched(self, value: str) -> None:
        self.set_stack.setCurrentIndex(1 if value == "有翻译套组" else 0)
        self._on_param_changed()

    def _on_single_align_clicked(self, align_id: int) -> None:
        self._single_align = int(align_id)
        self.set_align_hint.setText(f"当前位置：{self._single_align}")
        self._on_param_changed()

    def _build_draft_styles(self) -> list[dict]:
        n1 = self.name1_edit.text().strip() or "新样式1"
        n2 = self.name2_edit.text().strip() or "新样式2"
        if n2 == n1:
            n2 = f"{n1}_2"
        return style_lib.build_style_group(
            mode="pair" if self._is_pair_mode() else "single",
            name1=n1,
            name2=n2,
            font_main=self.font_main_combo.currentText().strip() or "Zen Maru Gothic Black",
            size_main=self.size_main_spin.value(),
            size_main_no_trans=self.size_main_nt_spin.value(),
            with_trans=self.chk_with_trans.isChecked(),
            font_trans=self.font_trans_combo.currentText().strip() or "Maruko Gothic CJKsc Medium",
            size_trans=self.size_trans_spin.value(),
            align_single=self._single_align,
            near_margin=self.near_spin.value(),
            far_margin=self.far_spin.value(),
            margin_v1_no_trans=self.mv1_nt_spin.value(),
            margin_v2_no_trans=self.mv2_nt_spin.value(),
            margin_v1=self.mv1_spin.value(),
            margin_v1_trans=self.mv1_trans_spin.value(),
            margin_v2=self.mv2_spin.value(),
            margin_v2_trans=self.mv2_trans_spin.value(),
            base_main=self._base_main,
            base_trans=self._base_trans,
        )

    def _on_param_changed(self, *_args) -> None:
        draft = self._build_draft_styles()
        preview_trans = self._preview_with_trans()
        self.preview_title_lbl.setText(
            "实时预览 · 有翻译套组 (1920 × 1080)"
            if preview_trans else
            "实时预览 · 无翻译套组 (1920 × 1080)"
        )
        if preview_trans:
            shown = [s for s in draft if not str(s.get("Name") or "").endswith("无翻译")]
        else:
            nt = [s for s in draft if str(s.get("Name") or "").endswith("无翻译")]
            shown = nt or draft
        self.preview_canvas.set_styles(shown)
        lines = [
            f"• {st['Name']}：{st['Fontsize']}pt · 位置{st['Alignment']} · "
            f"L={st['MarginL']} R={st['MarginR']} 离底={st['MarginV']}"
            for st in shown
        ]
        self.margin_summary.setText("\n".join(lines))
        self._preview_timer.start()

    def _run_real_preview(self) -> None:
        self._preview_seq += 1
        seq = self._preview_seq
        draft = self._build_draft_styles()
        preview_trans = self._preview_with_trans()
        self.preview_status.setText("正在调用 aegisub-cli 实时渲染…")
        worker = _RealPreviewWorker(
            seq, draft,
            preview_with_trans=preview_trans,
            single_mode=not self._is_pair_mode(),
            parent=self,
        )
        worker.rendered.connect(self._on_real_preview_done)
        self._worker = worker
        worker.start()

    def _on_real_preview_done(self, seq: int, pixmap: QPixmap, status: str) -> None:
        if seq != self._preview_seq:
            return
        self.preview_status.setText(status)
        if not pixmap.isNull():
            self.preview_canvas.set_rendered_pixmap(pixmap)

    def _stop_preview_worker(self) -> None:
        self._preview_timer.stop()
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(1500)

    def _on_cancel(self) -> None:
        self._stop_preview_worker()
        self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop_preview_worker()
        super().closeEvent(event)

    def _on_accept(self) -> None:
        n1 = self.name1_edit.text().strip()
        n2 = self.name2_edit.text().strip()
        is_pair = self._is_pair_mode()
        names_to_check = [n1, n2] if is_pair else [n1]
        for nm in names_to_check:
            if not nm:
                dialogs.show_warning(self, "新建样式", "样式名称不能为空")
                return
            if "," in nm or "\n" in nm or "\r" in nm:
                dialogs.show_warning(self, "新建样式", "样式名称不能包含英文逗号或换行符")
                return
            if style_lib.is_functional_style(nm):
                dialogs.show_warning(self, "新建样式", f"「{nm}」为系统功能性样式保留名称，请换一个名称")
                return
        if is_pair and n1 == n2:
            dialogs.show_warning(self, "新建样式", "双行模式下第 1 行和第 2 行样式名称不能相同")
            return
        self._result_styles = self._build_draft_styles()
        conflicts = [st["Name"] for st in self._result_styles if st["Name"] in self._existing]
        if conflicts:
            dialogs.show_warning(self, "新建样式", "以下样式已存在：" + "、".join(conflicts))
            return
        self._stop_preview_worker()
        self.accept()

    def result_styles(self) -> list[dict]:
        return list(self._result_styles)

    def binding_track(self) -> str | None:
        data = self.binding_combo.currentData()
        return str(data) if data else None

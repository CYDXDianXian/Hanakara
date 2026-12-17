"""演唱者标注模式的预渲染歌词视图。

视觉原则：
  - 连续假名不留格子缝，多音节振假名合并回一个视觉单元，例如 花|は + #|な → 花 / はな；
  - 不画默认灰框；只用底部 2px 色条表示演唱者，选中时叠柔和浅蓝底纹；
  - 播放时按每个视觉单元内部 k 时长做从左到右的扫字，振假名同步。
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter,
    QPainterPath, QPen,
)
from PySide6.QtWidgets import QWidget

from core import settings

from .fonts import ass_font_base

TEXT = QColor("#20242B")
FURI = QColor("#7C8492")
UNSUNG = QColor("#B8BEC9")
DIM = QColor("#A6ABB5")
ROW_BG = QColor("#F5F9FF")
SELECT_BG = QColor("#DCEBFF")
CHECK_BORDER = QColor("#C5CBD6")
ACCENT = QColor("#3482FF")
DEFAULT_SINGER = QColor("#6D41DD")

def _style_font(name: str, px: int, bold: bool = False,
                italic: bool = False, underline: bool = False,
                strike_out: bool = False, fallback: QFont | None = None) -> QFont:
    font = ass_font_base(name, fallback)
    font.setPixelSize(max(1, int(px)))
    font.setBold(bool(bold))
    font.setItalic(bool(italic))
    font.setUnderline(bool(underline))
    font.setStrikeOut(bool(strike_out))
    return font


class RubyLyricsView(QWidget):
    """把当前轨道的音节画成自然注音排版；选择状态由本视图维护。"""

    selectionChanged = Signal()
    interactionChanged = Signal(bool)
    currentLineChanged = Signal(int)
    unitActivated = Signal(int, int)

    PAD_X = 8
    PAD_Y = 5
    CHECK_W = 28
    ROW_GAP = 4

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self._rows: list[dict] = []
        self._visuals: list[dict] = []
        self._line_rects: dict[int, QRectF] = {}
        self._check_rects: dict[int, QRectF] = {}
        self._selected: set[tuple[int, int]] = set()
        self._checked_rows: set[int] = set()
        self._anchor_visual: int | None = None
        self._press_visual: int | None = None
        self._press_pos = QPoint()
        self._press_moved = False
        self._paint_active = False
        self._last_paint_visual = -1
        self._current_line = -1
        self._position_ms = 0
        self._user_selecting = False
        self._singer_colors: dict[str, QColor] = {}
        self._default_color = QColor(DEFAULT_SINGER)
        self._show_furigana = True
        self._literal_units = False
        self._issue_mode = False
        self._issue_units: dict[int, set[int]] = {}
        self._issue_messages: dict[tuple[int, int], str] = {}
        self._align = "left"
        self._align_explicit = False
        self._checkboxes_visible = True
        self._selection_enabled = True
        self._long_press = QTimer(self)
        self._long_press.setSingleShot(True)
        self._long_press.setInterval(250)
        self._long_press.timeout.connect(self._begin_paint)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumHeight(120)
        self._font_px = 18
        try:
            self._furigana_offset = int(
                settings.load_template_defaults().get("furigana_offset", 18))
        except Exception:  # noqa: BLE001
            self._furigana_offset = 18
        self._style_base_name = ""
        self._style_furi_name = ""
        self._style_bold = False
        self._style_italic = False
        self._style_underline = False
        self._style_strike = False
        self.base_font = QFont(self.font())
        self.base_font.setPixelSize(18)
        self.furi_font = QFont(self.font())
        self.furi_font.setPixelSize(11)
        self._base_fm = QFontMetricsF(self.base_font)
        self._furi_fm = QFontMetricsF(self.furi_font)

    def set_show_furigana(self, visible: bool) -> None:
        """翻译视图没有振假名，隐藏假名行并压缩行高。"""
        visible = bool(visible)
        if visible == self._show_furigana:
            return
        self._show_furigana = visible
        self._relayout()
        self._current_line = self._line_at(self._position_ms)
        self.update()

    def set_literal_units(self, literal: bool) -> None:
        """翻译单元里 # 也是普通字符，不能按原词的续接标记处理。"""
        literal = bool(literal)
        if literal == self._literal_units:
            return
        self._literal_units = literal
        self._rebuild_visuals()
        self._relayout()
        self.update()

    def set_alignment(self, mode: str) -> None:
        if mode not in ("left", "center", "right"):
            mode = "left"
        self._align_explicit = True
        if mode == self._align:
            return
        self._align = mode
        self._relayout()
        self.update()

    def set_issue_mode(self, enabled: bool) -> None:
        """问题音节只读视图：隐藏勾选框，禁用划选，双击定位。"""
        enabled = bool(enabled)
        if enabled == self._issue_mode:
            return
        self._issue_mode = enabled
        if enabled and not self._align_explicit:
            self._align = "center"
        self._checkboxes_visible = not enabled
        self._selection_enabled = not enabled
        self._selected.clear()
        self._checked_rows.clear()
        self._relayout()
        self.update()

    def set_issue_highlights(self, units: dict[int, set[int]],
                             messages: dict[tuple[int, int], str] | None = None
                             ) -> None:
        self._issue_units = {int(row): set(indices)
                             for row, indices in (units or {}).items()}
        self._issue_messages = dict(messages or {})
        self.update()

    def _issue_unit_at(self, visual: dict) -> int | None:
        row = int(visual["row"])
        marked = self._issue_units.get(row) or set()
        for unit_idx in visual.get("unit_indices") or []:
            if int(unit_idx) in marked:
                return int(unit_idx)
        return None

    def _apply_fonts(self) -> None:
        fallback = self.font()
        self.base_font = _style_font(
            self._style_base_name, self._font_px,
            self._style_bold, self._style_italic,
            self._style_underline, self._style_strike, fallback)
        self.furi_font = _style_font(
            self._style_furi_name or self._style_base_name,
            max(8, round(self._font_px * 0.62)),
            self._style_bold, self._style_italic,
            self._style_underline, self._style_strike, fallback)
        self._base_fm = QFontMetricsF(self.base_font)
        self._furi_fm = QFontMetricsF(self.furi_font)
        self._relayout()
        self._current_line = self._line_at(self._position_ms)
        self.update()

    def set_style_fonts(self, base_name: str, furi_name: str = "",
                        bold: bool = False, italic: bool = False,
                        underline: bool = False, strike_out: bool = False) -> None:
        """使用样式管理器里的 ASS 字体；字号仍由预览滑杆控制。"""
        key = (str(base_name or ""), str(furi_name or ""),
               bool(bold), bool(italic), bool(underline), bool(strike_out))
        old = (self._style_base_name, self._style_furi_name,
               self._style_bold, self._style_italic,
               self._style_underline, self._style_strike)
        if key == old:
            return
        (self._style_base_name, self._style_furi_name, self._style_bold,
         self._style_italic, self._style_underline,
         self._style_strike) = key
        self._apply_fonts()

    def set_font_size(self, px: int) -> None:
        px = max(12, min(28, int(px)))
        if px == self._font_px:
            return
        self._font_px = px
        self._apply_fonts()

    def font_size(self) -> int:
        return self._font_px

    def set_furigana_offset(self, offset: int) -> None:
        offset = max(-30, min(40, int(offset)))
        if offset == self._furigana_offset:
            return
        self._furigana_offset = offset
        self._relayout()
        self.update()

    def furigana_offset(self) -> int:
        return self._furigana_offset

    def _ruby_gap_px(self) -> float:
        if not self._show_furigana:
            return 0.0
        return settings.furigana_gap_px(
            self._font_px, self._furi_fm.height(), self._furigana_offset)

    # ------------------------------------------------------------ 模型
    def set_model(self, rows: list[dict], colors: dict[str, QColor],
                  default_color: QColor) -> None:
        self._rows = rows or []
        self._singer_colors = dict(colors or {})
        self._default_color = QColor(default_color)
        self._selected.clear()
        self._checked_rows.clear()
        self._anchor_visual = None
        self._press_visual = None
        self._paint_active = False
        self._position_ms = 0
        self._current_line = -1
        self._rebuild_visuals()
        self._relayout()
        self.update()
        self.selectionChanged.emit()

    def refresh_annotations(self) -> None:
        """actor 变化后重算视觉单元，保留选择与播放位置。"""
        self._rebuild_visuals()
        self._relayout()
        self._current_line = self._line_at(self._position_ms)
        self.update()

    @staticmethod
    def _add_actors(target: list[str], value: str) -> None:
        for name in str(value or "").split(";"):
            name = name.strip()
            if name and name not in target:
                target.append(name)

    def _rebuild_visuals(self) -> None:
        self._visuals = []
        for row_idx, row in enumerate(self._rows):
            line = row.get("line_ref") or {}
            line_actor = str(line.get("actor") or line.get("singer") or "")
            cursor = int(line.get("start", 0) or 0)
            current: dict | None = None
            for unit_idx, unit in enumerate(row.get("units") or []):
                dur = max(0, int(unit.get("dur", 0) or 0))
                start = cursor
                end = cursor + dur * 10
                cursor = end
                base = str(unit.get("base") or "")
                furi = str(unit.get("furi") or "")
                actor = str(unit.get("actor") or "").strip() or line_actor
                if not self._literal_units and base in ("", "#"):
                    if current is not None:
                        current["furi"] += furi
                        current["unit_indices"].append(unit_idx)
                        current["end_ms"] = end
                        self._add_actors(current["actor_names"], actor)
                    continue
                if current is not None:
                    self._visuals.append(current)
                names: list[str] = []
                self._add_actors(names, actor)
                current = {
                    "row": row_idx,
                    "unit_indices": [unit_idx],
                    "base": base,
                    "furi": furi,
                    "start_ms": start,
                    "end_ms": end,
                    "actor_names": names,
                    "is_space": bool(base.isspace()),
                    "rect": QRectF(),
                    "line_top": 0.0,
                    "base_top": 0.0,
                    "base_x": 0.0,
                    "base_w": 0.0,
                    "furi_x": 0.0,
                    "furi_w": 0.0,
                }
            if current is not None:
                self._visuals.append(current)
        for flat, visual in enumerate(self._visuals):
            visual["flat"] = flat

    # ------------------------------------------------------------ 布局
    def _line_at(self, ms: int) -> int:
        for idx, row in enumerate(self._rows):
            line = row.get("line_ref") or {}
            start = int(line.get("start", 0) or 0)
            end = int(line.get("end", start) or start)
            if end <= start:
                end = start + 1
            if start <= ms < end:
                return idx
        return -1

    def _relayout(self) -> None:
        width = max(320.0, float(self.width() or 600))
        left = float(self.PAD_X + (self.CHECK_W if self._checkboxes_visible else 0))
        right = 12.0
        furi_h = self._furi_fm.height() if self._show_furigana else 0.0
        base_h = self._base_fm.height()
        ruby_gap = self._ruby_gap_px()
        furi_span = max(furi_h * 0.25, furi_h + ruby_gap) if self._show_furigana else 0.0
        line_h = furi_span + base_h + 6.0
        y = float(self.PAD_Y)
        self._line_rects = {}
        self._check_rects = {}
        grouped: dict[int, list[dict]] = {}
        for visual in self._visuals:
            grouped.setdefault(int(visual["row"]), []).append(visual)
        for row_idx, row in enumerate(self._rows):
            row_top = y
            x = left
            sub_y = y
            visuals = grouped.get(row_idx, [])
            for visual in visuals:
                base = str(visual.get("base") or "")
                furi = str(visual.get("furi") or "")
                display = base if base not in ("", "#") else "·"
                base_w = self._base_fm.horizontalAdvance(display) if display else 0.0
                furi_w = self._furi_fm.horizontalAdvance(furi) if furi else 0.0
                item_w = max(base_w, furi_w, 6.0)
                if bool(visual.get("is_space")):
                    item_w = max(base_w, 4.0)
                elif furi:
                    item_w += 2.0
                if x > left and x + item_w > width - right:
                    x = left
                    sub_y += line_h
                rect = QRectF(x, sub_y, item_w, line_h)
                visual["rect"] = rect
                visual["line_top"] = sub_y
                visual["base_top"] = sub_y + furi_span
                visual["base_x"] = x + (item_w - base_w) / 2.0
                visual["base_w"] = base_w
                visual["furi_x"] = x + (item_w - furi_w) / 2.0
                visual["furi_w"] = furi_w
                x += item_w
            line_bottom = sub_y + line_h
            self._line_rects[row_idx] = QRectF(
                2.0, row_top, max(10.0, width - 4.0),
                max(line_h, line_bottom - row_top))
            if self._checkboxes_visible:
                self._check_rects[row_idx] = QRectF(
                    self.PAD_X + 4.0, row_top + (line_h - 14.0) / 2.0,
                    14.0, 14.0)
            y = line_bottom + self.ROW_GAP
        if self._align in ("center", "right"):
            # 按当前对齐模式整体对齐每行歌词，长行换行后每一段也同步对齐
            self._align_rows(left, width - right)
        total = int(y + self.PAD_Y)
        if self.minimumHeight() != total:
            self.setMinimumHeight(total)
            self.updateGeometry()

    def _align_rows(self, left: float, right_edge: float) -> None:
        if self._align not in ("center", "right"):
            return
        avail = max(1.0, right_edge - left)
        groups: dict[tuple[int, float], list[dict]] = {}
        for visual in self._visuals:
            key = (int(visual["row"]), round(float(visual["line_top"]), 1))
            groups.setdefault(key, []).append(visual)
        for items in groups.values():
            if not items:
                continue
            x0 = min(float(v["rect"].left()) for v in items)
            x1 = max(float(v["rect"].right()) for v in items)
            span = x1 - x0
            if self._align == "center":
                shift = left + max(0.0, (avail - span) / 2.0) - x0
            else:
                shift = max(left, right_edge - span) - x0
            if abs(shift) < 0.5:
                continue
            for visual in items:
                visual["rect"].translate(shift, 0.0)
                visual["base_x"] += shift
                visual["furi_x"] += shift

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._relayout()
        self._current_line = self._line_at(self._position_ms)

    def sizeHint(self):  # noqa: N802
        return QSize(600, max(120, self.minimumHeight()))

    # ------------------------------------------------------------ 时间
    def set_position(self, ms: int) -> None:
        ms = max(0, int(ms))
        old_line = self._current_line
        self._position_ms = ms
        new_line = self._line_at(ms)
        self._current_line = new_line
        if new_line != old_line:
            self.update()
            self.currentLineChanged.emit(new_line)
        elif new_line >= 0:
            rect = self._line_rects.get(new_line)
            if rect is not None:
                self.update(rect.toRect().adjusted(-2, -2, 2, 4))

    def current_line_index(self) -> int:
        return self._current_line

    def line_rect(self, row: int) -> QRectF | None:
        return self._line_rects.get(row)

    def _progress(self, visual: dict, pos: int | None = None) -> float:
        """绝对时间 → 该视觉单元的扫字进度；不依赖“当前行”索引。"""
        pos = self._position_ms if pos is None else int(pos)
        row_idx = int(visual["row"])
        if not (0 <= row_idx < len(self._rows)):
            return 0.0
        line = self._rows[row_idx].get("line_ref") or {}
        line_start = int(line.get("start", 0) or 0)
        line_end = int(line.get("end", line_start) or line_start)
        if line_end <= line_start:
            line_end = line_start + 1
        if pos >= line_end:
            return 1.0
        if pos < line_start:
            return 0.0
        start = int(visual.get("start_ms", line_start))
        end = int(visual.get("end_ms", start))
        if end <= start:
            return 1.0 if pos >= start else 0.0
        ratio = (pos - start) / float(end - start)
        return max(0.0, min(1.0, ratio))

    def _line_state(self, row_idx: int) -> str:
        if not (0 <= row_idx < len(self._rows)):
            return "future"
        line = self._rows[row_idx].get("line_ref") or {}
        start = int(line.get("start", 0) or 0)
        end = int(line.get("end", start) or start)
        if end <= start:
            end = start + 1
        if self._position_ms >= end:
            return "past"
        if self._position_ms >= start:
            return "current"
        return "future"

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#FFFFFF"))
        if not self._rows:
            p.setPen(QColor("#A6ABB5"))
            p.setFont(self.base_font)
            p.drawText(self.rect().adjusted(16, 8, -16, 0),
                       Qt.AlignLeft | Qt.AlignTop, "当前轨道没有歌词行")
            p.end()
            return
        for row_idx in range(len(self._rows)):
            line_rect = self._line_rects.get(row_idx)
            if line_rect is None:
                continue
            checked = row_idx in self._checked_rows
            if checked:
                p.fillRect(line_rect, ROW_BG)
            check = self._check_rects.get(row_idx)
            if check is not None:
                self._paint_check(p, check, checked)
            state = self._line_state(row_idx)
            for visual in self._visuals:
                if int(visual["row"]) != row_idx:
                    continue
                self._paint_visual(p, visual, checked, state)
        p.end()

    def _paint_check(self, p: QPainter, rect: QRectF, checked: bool) -> None:
        path = QPainterPath()
        path.addRoundedRect(rect, 3.0, 3.0)
        if checked:
            p.fillPath(path, ACCENT)
            p.setPen(QPen(QColor("#FFFFFF"), 1.6,
                          Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            mark = QPainterPath()
            mark.moveTo(rect.left() + 3.2, rect.top() + 6.8)
            mark.lineTo(rect.left() + 5.5, rect.top() + 9.2)
            mark.lineTo(rect.left() + 10.0, rect.top() + 3.8)
            p.drawPath(mark)
        else:
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(QPen(CHECK_BORDER, 1.0))
            p.drawPath(path)

    def _visual_selected(self, visual: dict) -> bool:
        row = int(visual["row"])
        return any((row, int(idx)) in self._selected
                   for idx in visual["unit_indices"])

    def _actor_brush(self, visual: dict, span: QRectF):
        names = [n for n in visual.get("actor_names") or [] if n]
        if not names:
            return QColor(self._default_color)
        colors = [self._singer_colors.get(n, QColor("#AEB6C2")) for n in names]
        if len(colors) == 1:
            return colors[0]
        grad = QLinearGradient(span.left(), 0.0, span.right(), 0.0)
        for i, color in enumerate(colors):
            grad.setColorAt(i / max(1, len(colors) - 1), color)
        return grad

    @staticmethod
    def _set_text_brush(p: QPainter, brush) -> None:
        if isinstance(brush, QColor):
            p.setPen(QPen(brush))
        else:
            p.setPen(QPen(QBrush(brush), 1.0))

    def _paint_visual(self, p: QPainter, visual: dict, row_checked: bool,
                      state: str) -> None:
        rect = visual["rect"]
        if self._issue_mode and self._issue_unit_at(visual) is not None:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#E5B32E"))
            p.drawRect(QRectF(rect.left(), visual["line_top"],
                              max(1.0, rect.width()),
                              max(1.0, rect.height() - 2.0)))
        selected = self._visual_selected(visual)
        if selected and not row_checked:
            p.setPen(Qt.NoPen)
            p.setBrush(SELECT_BG)
            p.drawRect(QRectF(rect.left(), visual["line_top"],
                              rect.width(), max(1.0, rect.height() - 2.0)))
        names = visual.get("actor_names") or []
        if names and not bool(visual.get("is_space")):
            bar = QRectF(rect.left() + 1.0,
                         visual["base_top"] + self._base_fm.height() + 1.0,
                         max(1.0, rect.width() - 2.0), 2.5)
            brush = self._actor_brush(
                visual, QRectF(rect.left(), 0.0,
                               max(1.0, rect.width()), 0.0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(brush) if not isinstance(brush, QColor)
                       else QBrush(brush))
            p.drawRect(bar)
        display = str(visual.get("base") or "·")
        if not self._literal_units and display in ("", "#"):
            display = "·"
        full_brush = self._actor_brush(
            visual, QRectF(rect.left(), 0.0, max(1.0, rect.width()), 0.0))
        if state == "past":
            # 已唱完：绝对时间锁死成已唱色，间奏/空隙期绝不回退成黑色。
            # 没有逐音演唱者标注时也保持行级/默认演唱者色，而不是退回正文黑。
            self._draw_visual_text(p, visual, display, full_brush)
            return
        if state == "current":
            self._draw_visual_text(p, visual, display, UNSUNG)
            progress = self._progress(visual)
            if progress > 0.0:
                p.save()
                clip = QRectF(rect.left(), visual["line_top"],
                              max(1.0, rect.width() * progress),
                              rect.height())
                p.setClipRect(clip)
                self._draw_visual_text(p, visual, display, full_brush)
                p.restore()
            return
        self._draw_visual_text(p, visual, display, TEXT)

    def _draw_visual_text(self, p: QPainter, visual: dict, display: str,
                          brush) -> None:
        furi = str(visual.get("furi") or "")
        if furi and self._show_furigana:
            self._set_text_brush(p, brush)
            p.setFont(self.furi_font)
            p.drawText(QRectF(visual["furi_x"], visual["line_top"],
                              max(1.0, visual["furi_w"]),
                              max(1.0, self._furi_fm.height())),
                       Qt.AlignHCenter | Qt.AlignVCenter, furi)
        if bool(visual.get("is_space")):
            return
        self._set_text_brush(p, brush)
        p.setFont(self.base_font)
        p.drawText(QRectF(visual["base_x"], visual["base_top"],
                          max(1.0, visual["base_w"]),
                          max(1.0, self._base_fm.height())),
                   Qt.AlignHCenter | Qt.AlignVCenter, display)

    # ------------------------------------------------------------ 命中
    def _visual_at(self, pos: QPoint) -> dict | None:
        for visual in self._visuals:
            if visual["rect"].contains(QPoint(pos)):
                return visual
        return None

    def _flat_index(self, visual: dict) -> int:
        return int(visual.get("flat", -1))

    def _check_at(self, pos: QPoint) -> int:
        for row, rect in self._check_rects.items():
            if rect.adjusted(-4, -4, 4, 4).contains(QPoint(pos)):
                return row
        return -1

    # ------------------------------------------------------------ 选择 API
    def selected_unit_pairs(self) -> set[tuple[int, int]]:
        return set(self._selected)

    def checked_rows(self) -> set[int]:
        return set(self._checked_rows)

    def line_block_units(self, row: int) -> set[int]:
        return {int(idx) for visual in self._visuals
                if int(visual["row"]) == int(row)
                for idx in visual["unit_indices"]}

    def clear_selection(self) -> None:
        changed = bool(self._selected or self._checked_rows)
        self._selected.clear()
        self._checked_rows.clear()
        self._anchor_visual = None
        if changed:
            self.update()
            self.selectionChanged.emit()

    def selected_counts(self) -> tuple[int, int]:
        selected_visuals = sum(
            1 for visual in self._visuals if self._visual_selected(visual))
        return len(self._checked_rows), selected_visuals

    def current_row_index(self) -> int:
        return self._current_line

    def is_user_selecting(self) -> bool:
        return self._user_selecting

    def select_row(self, row: int, checked: bool) -> None:
        if not (0 <= row < len(self._rows)):
            return
        self._selected.clear()
        if checked:
            self._checked_rows.add(row)
        else:
            self._checked_rows.discard(row)
        self.update()
        self.selectionChanged.emit()

    def _pairs_for_visuals(self, visuals: list[dict]) -> set[tuple[int, int]]:
        pairs: set[tuple[int, int]] = set()
        for visual in visuals:
            row = int(visual["row"])
            for idx in visual["unit_indices"]:
                pairs.add((row, int(idx)))
        return pairs

    def _select_visuals(self, visuals: list[dict]) -> None:
        self._checked_rows.clear()
        self._selected = self._pairs_for_visuals(visuals)
        self.update()
        self.selectionChanged.emit()

    def _select_visual_range(self, start: int, end: int) -> None:
        lo, hi = sorted((int(start), int(end)))
        lo = max(0, lo)
        hi = min(len(self._visuals) - 1, hi)
        self._select_visuals(self._visuals[lo:hi + 1])

    def _toggle_visual(self, visual: dict) -> None:
        pairs = self._pairs_for_visuals([visual])
        if pairs and pairs.issubset(self._selected):
            self._selected -= pairs
        else:
            self._checked_rows.clear()
            self._selected |= pairs
        self.update()
        self.selectionChanged.emit()

    # ------------------------------------------------------------ 鼠标
    def mousePressEvent(self, event):  # noqa: N802
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus()
        if not self._selection_enabled:
            return
        pos = event.position().toPoint()
        self._long_press.stop()
        check_row = self._check_at(pos)
        if check_row >= 0:
            self.select_row(check_row, check_row not in self._checked_rows)
            return
        visual = self._visual_at(pos)
        if visual is None:
            self._selected.clear()
            self._checked_rows.clear()
            self._anchor_visual = None
            self.update()
            self.selectionChanged.emit()
            return
        flat = self._flat_index(visual)
        modifiers = event.modifiers()
        self._press_visual = flat
        self._press_pos = pos
        self._press_moved = False
        self._paint_active = False
        self._last_paint_visual = flat
        self._user_selecting = True
        self.interactionChanged.emit(True)
        if modifiers & Qt.ControlModifier:
            self._toggle_visual(visual)
            self._anchor_visual = flat
            return
        if modifiers & Qt.ShiftModifier and self._anchor_visual is not None:
            self._select_visual_range(self._anchor_visual, flat)
            return
        self._anchor_visual = flat
        self._select_visuals([visual])
        self._long_press.start()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._issue_mode:
            visual = self._visual_at(event.position().toPoint())
            if visual is None:
                self.setToolTip("")
            else:
                idx = self._issue_unit_at(visual)
                row = int(visual["row"])
                if idx is None:
                    unit_indices = visual.get("unit_indices") or []
                    idx = int(unit_indices[0]) if unit_indices else None
                msg = (self._issue_messages.get((row, idx), "")
                       if idx is not None else "")
                self.setToolTip(msg or "双击跳到④编辑时轴的这个音")
            return
        if self._press_visual is None or not (event.buttons() & Qt.LeftButton):
            return super().mouseMoveEvent(event)
        pos = event.position().toPoint()
        if (pos - self._press_pos).manhattanLength() > 6:
            self._press_moved = True
            if self._long_press.isActive():
                self._long_press.stop()
                self._begin_paint()
        if self._paint_active:
            self._auto_scroll(pos)
            visual = self._visual_at(pos)
            if visual is not None:
                flat = self._flat_index(visual)
                if flat != self._last_paint_visual and self._anchor_visual is not None:
                    self._select_visual_range(self._anchor_visual, flat)
                    self._last_paint_visual = flat

    def _begin_paint(self) -> None:
        if self._press_visual is None:
            return
        self._paint_active = True
        self._last_paint_visual = self._press_visual
        if self._anchor_visual is None:
            self._anchor_visual = self._press_visual
        self.setCursor(Qt.CrossCursor)
        self.page._set_mode_status("正在划选音节…")

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        self._long_press.stop()
        self._paint_active = False
        self._press_visual = None
        self.setCursor(Qt.ArrowCursor)
        if self._user_selecting:
            self._user_selecting = False
            self.interactionChanged.emit(False)
        super().mouseReleaseEvent(event)

    def _auto_scroll(self, pos: QPoint) -> None:
        scroll = self.parentWidget()
        while scroll is not None and not hasattr(scroll, "verticalScrollBar"):
            scroll = scroll.parentWidget()
        if scroll is None:
            return
        bar = scroll.verticalScrollBar()
        viewport = scroll.viewport()
        top = bar.value()
        bottom = top + viewport.height()
        if pos.y() < top + 20:
            bar.setValue(bar.value() - max(8, bar.singleStep()))
        elif pos.y() > bottom - 20:
            bar.setValue(bar.value() + max(8, bar.singleStep()))

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if not self._issue_mode:
            return super().mouseDoubleClickEvent(event)
        visual = self._visual_at(event.position().toPoint())
        if visual is None:
            return
        unit_idx = self._issue_unit_at(visual)
        if unit_idx is None:
            indices = visual.get("unit_indices") or []
            if not indices:
                return
            unit_idx = int(indices[0])
        self.unitActivated.emit(int(visual["row"]), int(unit_idx))

    def contextMenuEvent(self, event):  # noqa: N802
        if self._issue_mode:
            return
        pos = event.pos()
        check_row = self._check_at(pos)
        if check_row >= 0 and check_row not in self._checked_rows:
            self.select_row(check_row, True)
        else:
            visual = self._visual_at(pos)
            if visual is not None and not self._visual_selected(visual):
                self._select_visuals([visual])
        self.page._show_annotation_menu(event.globalPos(), source="ruby")

    def keyPressEvent(self, event):  # noqa: N802
        if self._issue_mode:
            return super().keyPressEvent(event)
        if self.page._handle_shortcut_key(event):
            return
        super().keyPressEvent(event)

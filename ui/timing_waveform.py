"""④ 编辑时轴 Aegisub 风格波形与 STFT 频谱画布。"""
from __future__ import annotations

import copy
import math
import time

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QImage, QPainter, QPainterPath,
                           QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import QFrame, QToolTip

from core import audio

try:
    import numpy as _np
    HAS_NUMPY = True
except Exception:  # noqa: BLE001
    _np = None  # type: ignore
    HAS_NUMPY = False

SAMPLE_MS = audio.SAMPLE_MS
SPECTRUM_FFT = 1024
SPECTRUM_MAX_HZ = 16000.0
SPECTRUM_DB_FLOOR = -65.0
SPECTRUM_DB_CEIL = -5.0
SPECTRUM_LUT_SIZE = 256


class RealWaveform(QFrame):
    """Aegisub 风格波形：顶部自适应时间尺、Peak+RMS 双层、可拖拽选区。"""

    clicked = Signal(int)
    hoverChanged = Signal(bool)
    viewChanged = Signal(int, int)
    lineStartPicked = Signal(int)
    lineEndPicked = Signal(int)
    unitSelected = Signal(int)
    unitPlayRequested = Signal(int)
    unitPlaySlowRequested = Signal(int)
    dividerDraft = Signal(int, int, int)
    dividerFinished = Signal()
    lineBoundaryDragStarted = Signal(str)
    lineBoundaryDragged = Signal(str, int, int)
    lineBoundaryCommitted = Signal(str, int, int)

    SNAP_MS = 100
    ADJ_LINE_COLOR = "#C8CDD5"
    ADJ_LINE_WIDTH = 1.7
    ADJ_TRI_SIZE = 5.5

    PCM_BRIGHT_PEAK = QColor("#52D168")
    PCM_BRIGHT_RMS = QColor("#86EFAC")
    PCM_DIM_PEAK = QColor("#0F6A1F")
    PCM_DIM_RMS = QColor("#1A7A31")

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(178)
        self.setMouseTracking(True)
        self.setToolTip(
            "顶部时间尺｜滚轮平移，Ctrl+滚轮缩放｜行模式左键 / Karaoke Ctrl+左键拖红蓝边界｜"
            "按住 Alt 临时关闭吸附｜Shift+右键短音扩 30ms 语境")
        self.peaks: list[int] = []
        self.rms: list[int] = []
        self.pcm = None
        self._pcm_np = None
        self.pcm_rate = 48000
        self.pcm_duration_ms = 0
        self._pyramid: list[dict] = []
        self._pyr_np: list[dict] = []
        self._wave_pm = None
        self._wave_pm_key = None
        self.sample_ms = SAMPLE_MS
        self.duration_ms = 0
        self.view_start = 0
        self.view_end = 1000
        self.line_start = 0
        self.line_end = 1000
        self.playhead = 0
        self.units: list[dict] = []
        self.karaoke_mode = True
        self.gain = 1.0
        self.mode = "karaoke"          # karaoke / line
        self.selected_unit = -1
        self.hover_ms: int | None = None
        self._drag_divider: int | None = None
        self._drag_group: list[int] = []
        self._drag_press_ms = 0
        self._divider_drag_snapshot: list[dict] | None = None
        self._line_drag: str | None = None
        self._line_drag_snapshot: dict | None = None
        self._drag_changed = False
        self._prev_end: int | None = None
        self._next_start: int | None = None
        self._prev_range: tuple[int, int] | None = None
        self._next_range: tuple[int, int] | None = None
        self._other_ranges: list[tuple[int, int]] = []
        self._snap_flash_which: str | None = None
        self._snap_flash_until = 0.0
        self._snap_timer = QTimer(self)
        self._snap_timer.setSingleShot(True)
        self._snap_timer.timeout.connect(self._clear_snap_flash)
        self.show_playhead = False
        self.spectrum = False
        self.loading_text = ""
        self._spectrum_pm = None
        self._spectrum_key = None
        self._edge_scroll_dir = 0
        self._last_drag_x = 0.0
        self._last_drag_mods = Qt.NoModifier
        self._last_drag_gpos = QPointF()
        self._edge_scroll_timer = QTimer(self)
        self._edge_scroll_timer.setInterval(30)
        self._edge_scroll_timer.timeout.connect(self._on_edge_scroll_tick)

    # ------------------------------------------------------------------ 数据
    def set_line_context(self, prev: dict | None, nxt: dict | None,
                         ranges: list[tuple[int, int]] | None = None) -> None:
        """给当前行提供相邻行区间：画参考区 + 用于 100ms 磁吸。"""
        self._prev_range = None
        self._next_range = None
        self._prev_end = None
        self._next_start = None
        self._other_ranges = []
        if isinstance(prev, dict):
            start, end = int(prev.get("start", 0) or 0), int(prev.get("end", 0) or 0)
            if end > start:
                self._prev_range = (start, end)
                self._prev_end = end
        if isinstance(nxt, dict):
            start, end = int(nxt.get("start", 0) or 0), int(nxt.get("end", 0) or 0)
            if end > start:
                self._next_range = (start, end)
                self._next_start = start
        for item in ranges or []:
            try:
                start, end = int(item[0]), int(item[1])
            except (TypeError, ValueError, IndexError):
                continue
            if end > start:
                self._other_ranges.append((start, end))
        if not self._other_ranges:
            self._other_ranges = [r for r in (self._prev_range, self._next_range) if r]
        self._invalidate_wave(keep_spectrum=True)
        self.update()

    def _visible_other_ranges(self) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        for start, end in self._other_ranges:
            if end <= start or end <= self.view_start or start >= self.view_end:
                continue
            out.append((start, end))
        return out

    def _bright_mask(self, width: int) -> list[bool]:
        width = max(1, int(width))
        mask = [False] * width
        span = max(1, self.view_end - self.view_start)

        def fill(a: int, b: int) -> None:
            if b <= a:
                return
            i0 = int((a - self.view_start) / span * width)
            i1 = int(math.ceil((b - self.view_start) / span * width))
            i0 = max(0, min(width, i0))
            i1 = max(0, min(width, i1))
            for i in range(i0, i1):
                mask[i] = True

        fill(self.line_start, self.line_end)
        for start, end in self._other_ranges:
            fill(start, end)
        return mask

    def _snap_boundary(self, which: str, ms: int,
                       modifiers=None, global_pos=None) -> tuple[int, bool]:
        modifiers = Qt.NoModifier if modifiers is None else modifiers
        if modifiers & Qt.AltModifier:
            return int(ms), False
        target = self._prev_end if which == "start" else self._next_start
        if target is None or abs(int(ms) - int(target)) > self.SNAP_MS:
            return int(ms), False
        was_active = (self._snap_flash_which == which
                      and time.monotonic() < self._snap_flash_until)
        self._snap_flash_which = which
        self._snap_flash_until = time.monotonic() + 0.45
        self._snap_timer.start(450)
        if global_pos is not None and not was_active:
            QToolTip.showText(global_pos, "已吸附", self)
        return int(target), True

    def _clear_snap_flash(self) -> None:
        self._snap_flash_which = None
        self._snap_flash_until = 0.0
        self.update()

    def set_peaks(self, data: dict) -> None:
        self.peaks = list(data.get("peaks") or [])
        self.rms = list(data.get("rms") or [])
        self.sample_ms = int(data.get("sample_ms", SAMPLE_MS))
        self.duration_ms = int(data.get("duration_ms", 0)) or self.pcm_duration_ms
        self._invalidate_wave()
        self.update()

    def set_pcm(self, samples, rate: int, pyramid=None) -> None:
        if samples is None:
            self.pcm = None
            self._pcm_np = None
            self.pcm_rate = int(rate) or 48000
            self.pcm_duration_ms = 0
            self._pyramid = []
            self._pyr_np = []
            self._invalidate_wave()
            self.update()
            return
        self.loading_text = ""
        self.pcm = samples
        self._pcm_np = (_np.frombuffer(samples, dtype=_np.int16)
                        if HAS_NUMPY and _np is not None else None)
        self.pcm_rate = int(rate) or 48000
        self.pcm_duration_ms = int(len(samples) * 1000 / self.pcm_rate)
        self.duration_ms = max(self.duration_ms, self.pcm_duration_ms)
        self._pyramid = list(pyramid) if pyramid else audio.build_pyramid(samples)
        self._pyr_np = []
        if HAS_NUMPY and _np is not None:
            for lv in self._pyramid:
                try:
                    self._pyr_np.append({
                        "block": int(lv["block"]),
                        "count": int(lv["count"]),
                        "mins": _np.frombuffer(lv["mins"], dtype=_np.int16),
                        "maxs": _np.frombuffer(lv["maxs"], dtype=_np.int16),
                        "rms": (_np.frombuffer(lv["rms"], dtype=_np.int16)
                                if lv.get("rms") else None),
                    })
                except Exception:  # noqa: BLE001
                    self._pyr_np = []
                    break
        self._invalidate_wave()
        self.update()

    def set_loading(self, text: str = "") -> None:
        text = str(text or "")
        if text == self.loading_text:
            return
        self.loading_text = text
        self._invalidate_wave()
        self.update()

    def _paint_loading(self, p: QPainter, wave: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        font = QFont("Microsoft YaHei UI")
        font.setPointSize(9)
        p.setFont(font)
        p.setPen(QColor("#8B949E"))
        p.drawText(wave, Qt.AlignCenter, self.loading_text)
        p.restore()

    def _invalidate_wave(self, keep_spectrum: bool = False) -> None:
        self._wave_pm = None
        self._wave_pm_key = None
        if not keep_spectrum:
            self._spectrum_pm = None
            self._spectrum_key = None

    def set_spectrum(self, enabled: bool) -> None:
        self.spectrum = bool(enabled)
        self._invalidate_wave()
        self.update()

    def set_timing(self, view_start: int, view_end: int,
                   line_start: int, line_end: int,
                   units: list[dict], playhead: int) -> None:
        self.view_start = int(view_start)
        self.view_end = max(int(view_end), int(view_start) + 20)
        self.line_start = int(line_start)
        self.line_end = int(line_end)
        self.playhead = int(playhead)
        self.units = [dict(u) for u in units]
        # 不在此处无条件 _invalidate_wave()：缓存失效完全交给 _ensure_wave_pm /
        # _ensure_spectrum_pm 的 cache key 判断，避免频谱模式拖动分界线卡死。
        self.update()

    def set_playhead(self, ms: int) -> None:
        self.playhead = int(ms)
        self.update()

    def set_selection(self, start: int, end: int) -> None:
        self.line_start = int(start)
        self.line_end = max(int(end), int(start) + 80)
        self.update()

    # ------------------------------------------------------------------ 几何
    def _outer(self) -> QRectF:
        return QRectF(self.rect()).adjusted(8, 4, -6, -10)

    def _ruler(self) -> QRectF:
        outer = self._outer()
        return QRectF(outer.left(), outer.top(), outer.width(), 26)

    def _wave(self) -> QRectF:
        outer = self._outer()
        return QRectF(outer.left(), outer.top() + 27,
                      outer.width(), max(20, outer.height() - 27))

    def _x(self, ms: float, left: float, width: float) -> float:
        span = max(1, self.view_end - self.view_start)
        return left + width * (ms - self.view_start) / span

    def _ms(self, x: float, left: float, width: float) -> int:
        span = max(1, self.view_end - self.view_start)
        return int(self.view_start + (x - left) / max(1, width) * span)

    # ------------------------------------------------------------------ 时间尺
    @staticmethod
    def _choose_major(px_per_sec: float) -> int:
        steps = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 30, 60,
                 120, 300, 600]
        for step in steps:
            if step * px_per_sec >= 80:
                return max(10, int(step * 1000))
        return 600000

    @staticmethod
    def _fmt_clock(ms: int) -> str:
        ms = max(0, int(ms))
        total_s, milli = divmod(ms, 1000)
        h, rem = divmod(total_s, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}.{milli // 10:02d}"

    # ------------------------------------------------------------------ 绘制
    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        outer = self._outer()
        ruler = self._ruler()
        wave = self._wave()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0D1117"))
        p.drawRoundedRect(outer, 10, 10)
        outer_clip = QPainterPath()
        outer_clip.addRoundedRect(outer, 10, 10)
        p.save()
        p.setClipPath(outer_clip)

        rr = 10
        ruler_path = QPainterPath()
        ruler_path.moveTo(ruler.left() + rr, ruler.top())
        ruler_path.lineTo(ruler.right() - rr, ruler.top())
        ruler_path.quadTo(ruler.right(), ruler.top(), ruler.right(), ruler.top() + rr)
        ruler_path.lineTo(ruler.right(), ruler.bottom())
        ruler_path.lineTo(ruler.left(), ruler.bottom())
        ruler_path.lineTo(ruler.left(), ruler.top() + rr)
        ruler_path.quadTo(ruler.left(), ruler.top(), ruler.left() + rr, ruler.top())
        ruler_path.closeSubpath()
        p.fillPath(ruler_path, QColor("#10141E"))
        p.fillRect(wave, QColor("#000000"))

        if not self.spectrum:
            for s_ms, e_ms in self._visible_other_ranges():
                ax0 = max(wave.left(), min(wave.right(),
                                            self._x(s_ms, wave.left(), wave.width())))
                ax1 = max(wave.left(), min(wave.right(),
                                            self._x(e_ms, wave.left(), wave.width())))
                if ax1 > ax0:
                    p.fillRect(QRectF(ax0, wave.top(), ax1 - ax0, wave.height()),
                               QColor("#132618"))

        span = max(1, self.view_end - self.view_start)
        width = max(1, int(wave.width()))
        px_per_sec = width / (span / 1000.0)
        major = self._choose_major(px_per_sec)
        minor = max(1, major // 5)
        p.setFont(QFont("Consolas", 8.5, QFont.Bold))
        fm = p.fontMetrics()

        def fmt_label(t: int, first: bool) -> str:
            sec = t / 1000.0
            if first:
                h = int(sec // 3600)
                m = int((sec % 3600) // 60)
                s2 = sec % 60
                if h:
                    return (f"{h}:{m:02d}:{s2:04.1f}" if major < 1000
                            else f"{h}:{m:02d}:{int(s2):02d}")
                return (f"0:{m:02d}:{s2:04.1f}" if major < 1000
                        else f"0:{m:02d}:{int(s2):02d}")
            if major < 1000:
                dec = 2 if major < 100 else 1
                if sec >= 60:
                    return f"{int(sec // 60)}:{sec % 60:0{3 + dec}.{dec}f}"
                return f"{sec:.{dec}f}"
            if sec >= 60:
                return f"{int(sec // 60)}:{int(sec % 60):02d}"
            return f"{int(sec)}"

        p.setPen(QPen(QColor("#30363D"), 1))
        p.drawLine(QLineF(ruler.left(), ruler.bottom() - 1,
                          ruler.right(), ruler.bottom() - 1))
        first_major = True
        t = (self.view_start // major) * major
        while t <= self.view_end:
            x = self._x(t, wave.left(), wave.width())
            if wave.left() - 1 <= x <= wave.right() + 1:
                px = math.floor(x) + 0.5
                p.setPen(QPen(QColor("#161B22"), 1))
                p.drawLine(QLineF(px, wave.top(), px, wave.bottom()))
                p.setPen(QPen(QColor("#79C0FF"), 1.2))
                p.drawLine(QLineF(px, ruler.bottom() - 8, px, ruler.bottom() - 1))
                label = fmt_label(t, first_major)
                first_major = False
                tw = fm.horizontalAdvance(label)
                if 20 < x - wave.left() and wave.right() - x > 20:
                    p.setPen(QColor("#C9D1D9"))
                    p.drawText(QPointF(px - tw / 2, ruler.bottom() - 10), label)
            t += major

        if minor and minor * px_per_sec / 1000.0 >= 3:
            t = (self.view_start // minor) * minor
            while t <= self.view_end:
                if t % major:
                    x = self._x(t, wave.left(), wave.width())
                    px = math.floor(x) + 0.5
                    p.setPen(QPen(QColor("#484F58"), 1))
                    p.drawLine(QLineF(px, ruler.bottom() - 4, px, ruler.bottom() - 1))
                t += minor

        line_sel = self.line_end > self.line_start
        raw_x0 = raw_x1 = 0.0
        fx0 = fx1 = 0.0
        if line_sel:
            raw_x0 = self._x(self.line_start, wave.left(), wave.width())
            raw_x1 = self._x(self.line_end, wave.left(), wave.width())
            fx0 = max(wave.left(), raw_x0)
            fx1 = min(wave.right(), raw_x1)
            if not self.spectrum and fx1 > fx0:
                p.fillRect(QRectF(fx0, wave.top(), fx1 - fx0, wave.height()),
                           QColor("#1A1633"))

        if self.spectrum:
            self._draw_spectrum(p, wave)
        else:
            self._draw_wave(p, wave)
        if self.pcm is None and self.loading_text:
            self._paint_loading(p, wave)

        if line_sel and self.spectrum and fx1 > fx0:
            p.fillRect(QRectF(fx0, wave.top(), fx1 - fx0, wave.height()),
                       QColor(26, 22, 51, 55))

        self._paint_adjacent_bounds(p, wave)
        p.setPen(QPen(QColor("#333333"), 1))
        p.drawLine(QLineF(wave.left(), wave.center().y(),
                          wave.right(), wave.center().y()))

        if line_sel:
            flashing = time.monotonic() < self._snap_flash_until
            start_color = (QColor("#00E5FF")
                           if flashing and self._snap_flash_which == "start"
                           else QColor("#FF4D4F"))
            end_color = (QColor("#00E5FF")
                         if flashing and self._snap_flash_which == "end"
                         else QColor("#3B82F6"))
            start_visible = (wave.left() - 2.0) <= raw_x0 <= (wave.right() + 2.0)
            end_visible = (wave.left() - 2.0) <= raw_x1 <= (wave.right() + 2.0)
            if start_visible:
                sx = min(max(raw_x0, wave.left() + 1.0), wave.right() - 1.0)
                sw = 3.4 if flashing and self._snap_flash_which == "start" else 2.4
                p.setPen(QPen(start_color, sw))
                p.drawLine(QLineF(sx, wave.top(), sx, wave.bottom()))
                p.setPen(Qt.NoPen)
                p.setBrush(start_color)
                p.drawPolygon(QPolygonF([
                    QPointF(sx, wave.top()),
                    QPointF(sx, wave.top() + 10),
                    QPointF(sx + 7, wave.top() + 5),
                ]))
                p.drawPolygon(QPolygonF([
                    QPointF(sx, wave.bottom()),
                    QPointF(sx, wave.bottom() - 10),
                    QPointF(sx + 7, wave.bottom() - 5),
                ]))
            if end_visible:
                ex = min(max(raw_x1, wave.left() + 1.0), wave.right() - 1.0)
                ew = 3.4 if flashing and self._snap_flash_which == "end" else 2.4
                p.setPen(QPen(end_color, ew))
                p.drawLine(QLineF(ex, wave.top(), ex, wave.bottom()))
                p.setPen(Qt.NoPen)
                p.setBrush(end_color)
                p.drawPolygon(QPolygonF([
                    QPointF(ex, wave.top()),
                    QPointF(ex, wave.top() + 10),
                    QPointF(ex - 7, wave.top() + 5),
                ]))
                p.drawPolygon(QPolygonF([
                    QPointF(ex, wave.bottom()),
                    QPointF(ex, wave.bottom() - 10),
                    QPointF(ex - 7, wave.bottom() - 5),
                ]))

        if self.karaoke_mode:
            intervals = self._unit_intervals()
            if 0 <= self.selected_unit < len(intervals):
                s_ms, e_ms = intervals[self.selected_unit]
                ax0 = self._x(s_ms, wave.left(), wave.width())
                ax1 = self._x(e_ms, wave.left(), wave.width())
                if ax1 > wave.left() and ax0 < wave.right():
                    p.save()
                    p.setClipRect(wave)
                    p.fillRect(QRectF(ax0, wave.top(), ax1 - ax0, wave.height()),
                               QColor(255, 255, 255, 32))
                    p.setPen(QPen(QColor(255, 255, 255, 100), 1.2))
                    p.drawLine(QLineF(ax0, wave.top(), ax0, wave.bottom()))
                    p.drawLine(QLineF(ax1, wave.top(), ax1, wave.bottom()))
                    p.restore()
            self._paint_units(p, wave)

        p.setPen(QPen(QColor("#30363D"), 1))
        p.drawLine(QLineF(outer.left(), wave.bottom() - 1,
                          outer.right(), wave.bottom() - 1))

        if self.hover_ms is not None and self.view_start <= self.hover_ms <= self.view_end:
            hx = self._x(self.hover_ms, wave.left(), wave.width())
            p.setPen(QPen(QColor("#FFFFFF"), 1.2))
            p.drawLine(QLineF(hx, ruler.bottom(), hx, wave.bottom()))
            label = self._fmt_clock(self.hover_ms)
            p.setFont(QFont("Consolas", 8.5, QFont.Bold))
            fmh = p.fontMetrics()
            lw = fmh.horizontalAdvance(label)
            lx = min(max(hx - lw / 2, wave.left() + 2), wave.right() - lw - 2)
            ly = wave.center().y() + 4
            p.setPen(QColor(0, 0, 0, 220))
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                p.drawText(QPointF(lx + dx, ly + dy), label)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(QPointF(lx, ly), label)

        if self.show_playhead and self.view_start <= self.playhead <= self.view_end:
            px = self._x(self.playhead, wave.left(), wave.width())
            p.setPen(QPen(QColor(255, 71, 87, 50), 5))
            p.drawLine(QLineF(px, ruler.top(), px, wave.bottom()))
            p.setPen(QPen(QColor("#FF4757"), 1.8))
            p.drawLine(QLineF(px, ruler.top(), px, wave.bottom()))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#FF4757"))
            p.drawPolygon(QPolygonF([
                QPointF(px - 5, ruler.bottom() - 1),
                QPointF(px + 5, ruler.bottom() - 1),
                QPointF(px, ruler.bottom() + 6),
            ]))
            label = self._fmt_clock(self.playhead)
            p.setFont(QFont("Consolas", 9.5, QFont.Bold))
            fm2 = p.fontMetrics()
            lw = fm2.horizontalAdvance(label)
            lx = min(max(px - lw / 2, wave.left() + 2), wave.right() - lw - 2)
            ly = wave.center().y() - 6
            p.setPen(QColor(0, 0, 0, 220))
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                p.drawText(QPointF(lx + dx, ly + dy), label)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(QPointF(lx, ly), label)
        p.restore()
        p.end()

    def _paint_adjacent_bounds(self, p: QPainter, wave: QRectF) -> None:
        ranges = self._visible_other_ranges()
        if not ranges:
            return
        p.save()
        p.setClipRect(wave)
        span = max(1, self.view_end - self.view_start)
        left, width_px = wave.left(), max(1.0, wave.width())

        def x_of(ms: int) -> float:
            return left + width_px * (ms - self.view_start) / span

        entries: list[tuple[int, float, str]] = []
        for start_ms, end_ms in ranges:
            if self.view_start <= start_ms <= self.view_end:
                entries.append((start_ms, x_of(start_ms), "start"))
            if self.view_start <= end_ms <= self.view_end:
                entries.append((end_ms, x_of(end_ms), "end"))
        if not entries:
            p.restore()
            return

        flashing = time.monotonic() < self._snap_flash_until
        flash_ms = None
        if flashing:
            flash_ms = (self._prev_end if self._snap_flash_which == "start"
                        else self._next_start)

        def paint_entries(items: list[tuple[int, float, str]],
                          color: QColor, line_width: float,
                          dashed: bool = False, halo: bool = False) -> None:
            for _ms, x, kind in items:
                if halo:
                    p.setPen(QPen(QColor(0, 0, 0, 195), line_width + 2.0))
                    p.drawLine(QLineF(x, wave.top(), x, wave.bottom()))
                pen = QPen(color, line_width)
                if dashed:
                    pen.setStyle(Qt.DashLine)
                    pen.setDashPattern([5.0, 3.0])
                p.setPen(pen)
                p.drawLine(QLineF(x, wave.top(), x, wave.bottom()))
                direction = 1 if kind == "start" else -1
                base_x = x + (1.6 if direction > 0 else -1.6)
                size = self.ADJ_TRI_SIZE + (1.0 if halo else 0.0)
                if halo:
                    p.setPen(QPen(QColor(0, 0, 0, 210), 1.4))
                else:
                    p.setPen(Qt.NoPen)
                p.setBrush(color)
                p.drawPolygon(QPolygonF([
                    QPointF(base_x, wave.top() + 1.5),
                    QPointF(base_x, wave.top() + 8.5),
                    QPointF(base_x + direction * size, wave.top() + 5.0),
                ]))
                p.drawPolygon(QPolygonF([
                    QPointF(base_x, wave.bottom() - 1.5),
                    QPointF(base_x, wave.bottom() - 8.5),
                    QPointF(base_x + direction * size, wave.bottom() - 5.0),
                ]))

        # 频谱图下叠加黑底描边 + 高对比琥珀虚线与顶部色带，避免被亮/暗色阶淹没
        if self.spectrum:
            for start_ms, end_ms in ranges:
                rx0 = max(wave.left(), x_of(start_ms))
                rx1 = min(wave.right(), x_of(end_ms))
                if rx1 > rx0:
                    p.fillRect(QRectF(rx0, wave.top(), rx1 - rx0, 3.5),
                               QColor(255, 214, 102, 165))

        highlighted = [item for item in entries
                       if flash_ms is not None
                       and abs(int(item[0]) - int(flash_ms)) <= 11]
        base_color = QColor("#FFE082") if self.spectrum else QColor(self.ADJ_LINE_COLOR)
        base_width = 1.8 if self.spectrum else self.ADJ_LINE_WIDTH
        paint_entries(sorted(entries, key=lambda item: item[1]),
                      base_color, base_width,
                      dashed=bool(self.spectrum), halo=bool(self.spectrum))
        if highlighted:
            paint_entries(highlighted, QColor("#00E5FF"), 2.8,
                          dashed=False, halo=bool(self.spectrum))
        p.restore()

    # ------------------------------------------------------------------ 波形引擎
    def _draw_wave(self, p: QPainter, wave: QRectF) -> None:
        pm = self._ensure_wave_pm(wave)
        if pm is not None:
            p.drawPixmap(wave.topLeft(), pm)

    def _ensure_wave_pm(self, wave: QRectF):
        key = (int(wave.width()), int(wave.height()),
               int(self.view_start), int(self.view_end),
               round(self.gain, 3), id(self.pcm), self.pcm_rate,
               int(self.line_start), int(self.line_end),
               tuple(self._other_ranges))
        if self._wave_pm is not None and self._wave_pm_key == key:
            return self._wave_pm
        dpr = self.devicePixelRatioF() or 1.0
        pw = max(1, int(wave.width() * dpr))
        ph = max(1, int(wave.height() * dpr))
        pm = QPixmap(pw, ph)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        qp = QPainter(pm)
        qp.setRenderHint(QPainter.Antialiasing, False)
        if self.pcm is not None and len(self.pcm) > 1:
            self._render_pcm(qp, int(wave.width()), int(wave.height()))
        else:
            self._render_peaks(qp, int(wave.width()), int(wave.height()))
        qp.end()
        self._wave_pm = pm
        self._wave_pm_key = key
        return pm

    def _draw_spectrum(self, p: QPainter, wave: QRectF) -> None:
        pm = self._ensure_spectrum_pm(wave)
        if pm is None:
            self._draw_wave(p, wave)
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(wave, pm, QRectF(pm.rect()))

    def _ensure_spectrum_pm(self, wave: QRectF):
        if (self.pcm is None or len(self.pcm) < 16
                or not HAS_NUMPY or _np is None):
            return None
        key = (int(wave.width()), int(wave.height()),
               int(self.view_start), int(self.view_end),
               id(self.pcm), int(self.pcm_rate),
               round(float(self.gain), 3), SPECTRUM_FFT, SPECTRUM_MAX_HZ)
        if self._spectrum_pm is not None and self._spectrum_key == key:
            return self._spectrum_pm
        try:
            rate = max(1, int(self.pcm_rate))
            pcm = self._pcm_np
            if pcm is None:
                pcm = _np.frombuffer(self.pcm, dtype=_np.int16)
                self._pcm_np = pcm
            total = len(pcm)
            v0 = max(0, int(self.view_start / 1000.0 * rate))
            v1 = min(total, int(self.view_end / 1000.0 * rate))
            if v1 <= v0 + 1:
                return None
            n_cols = max(1, min(int(wave.width()), 2048))
            centers = _np.linspace(v0, max(v0, v1 - 1), n_cols, dtype=_np.int64)
            n_fft = SPECTRUM_FFT
            offsets = _np.arange(n_fft, dtype=_np.int64) - n_fft // 2
            idx = centers[:, None] + offsets[None, :]
            valid = (idx >= 0) & (idx < total)
            data = pcm[_np.clip(idx, 0, total - 1)].astype(_np.float32)
            data[~valid] = 0.0
            window = _np.hanning(n_fft).astype(_np.float32)
            frames = data * window[None, :]
            mags = _np.abs(_np.fft.rfft(frames, axis=1))
            win_sum = float(_np.sum(window)) / 2.0
            mags = mags / max(1e-9, win_sum)
            gain_db = 20.0 * math.log10(max(0.03, float(self.gain)))
            db = 20.0 * _np.log10(_np.maximum(mags, 1e-9) / 32768.0) + gain_db
            _np.clip(db, SPECTRUM_DB_FLOOR, SPECTRUM_DB_CEIL, out=db)
            max_bin = min(db.shape[1] - 1, int(SPECTRUM_MAX_HZ / rate * n_fft))
            db = db[:, :max_bin + 1]
            rows = max(56, int(wave.height()))
            norm = (db - SPECTRUM_DB_FLOOR) / (SPECTRUM_DB_CEIL - SPECTRUM_DB_FLOOR)
            norm = _np.power(_np.clip(norm, 0.0, 1.0), 1.45)
            src = _np.linspace(float(max_bin), 0.0, rows)
            i0 = _np.floor(src).astype(_np.int64)
            i1 = _np.minimum(i0 + 1, max_bin)
            frac = (src - i0)[None, :]
            freq = norm[:, i0] * (1.0 - frac) + norm[:, i1] * frac
            lut = self._spectrum_lut_np()
            idx8 = _np.clip(freq * 255.0, 0, 255).astype(_np.uint8)
            rgb = lut[idx8]
            rgb = _np.ascontiguousarray(_np.transpose(rgb, (1, 0, 2)))
            image = QImage(rgb.tobytes(), rgb.shape[1], rgb.shape[0],
                           rgb.shape[1] * 3, QImage.Format_RGB888).copy()
            self._spectrum_pm = QPixmap.fromImage(image)
            self._spectrum_key = key
            return self._spectrum_pm
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _spectrum_lut_np():
        lut = getattr(RealWaveform, "_SPECTRUM_LUT", None)
        if lut is not None:
            return lut
        stops = ((0.00, (0, 0, 0)), (0.12, (0, 2, 30)),
                 (0.28, (0, 14, 78)), (0.46, (0, 54, 150)),
                 (0.62, (0, 132, 205)), (0.74, (0, 210, 225)),
                 (0.84, (0, 255, 170)), (0.91, (0, 255, 80)),
                 (0.97, (215, 255, 120)), (1.00, (255, 255, 255)))
        ts = _np.linspace(0.0, 1.0, SPECTRUM_LUT_SIZE)
        out = _np.zeros((SPECTRUM_LUT_SIZE, 3), dtype=_np.uint8)
        for c in range(3):
            vals = _np.interp(ts, [x[0] for x in stops], [x[1][c] for x in stops])
            out[:, c] = _np.clip(vals, 0, 255).astype(_np.uint8)
        RealWaveform._SPECTRUM_LUT = out
        return out

    def _render_pcm(self, qp: QPainter, w: int, h: int) -> None:
        rate = max(1, self.pcm_rate)
        total = len(self.pcm)
        start = max(0, int(self.view_start / 1000.0 * rate))
        end = min(total, max(start + 1, int(self.view_end / 1000.0 * rate)))
        if end <= start:
            return
        n = end - start
        mid = h / 2.0
        scale = h * 0.47 * self.gain / 32768.0
        bright = self._bright_mask(w)
        if n / max(1, w) >= 1:
            spp = n / max(1, w)
            use_np = HAS_NUMPY and _np is not None and self._pcm_np is not None
            use_pyr_np = use_np and bool(self._pyr_np)
            pyr = self._pyr_np if use_pyr_np else self._pyramid
            level = None
            if spp >= 2048 and len(pyr) > 1:
                level = pyr[1]
            elif spp >= 256 and pyr:
                level = pyr[0]
            pcm_np = self._pcm_np if use_np else None
            for px in range(w):
                s0 = start + int(px * n / w)
                s1 = min(total, max(s0 + 1, start + int((px + 1) * n / w)))
                if s0 >= total:
                    break
                rms = 0
                if level is not None:
                    block = level["block"]
                    i0 = s0 // block
                    i1 = min(level["count"], max(i0 + 1, (s1 + block - 1) // block))
                    if i0 >= level["count"]:
                        continue
                    if use_pyr_np:
                        mn = int(level["mins"][i0:i1].min())
                        mx = int(level["maxs"][i0:i1].max())
                        if level.get("rms") is not None:
                            rms = int(level["rms"][i0:i1].max())
                    else:
                        mn = min(level["mins"][i0:i1])
                        mx = max(level["maxs"][i0:i1])
                        if level.get("rms"):
                            rms = max(level["rms"][i0:i1])
                elif pcm_np is not None:
                    seg = pcm_np[s0:s1]
                    if seg.size == 0:
                        continue
                    mn = int(seg.min())
                    mx = int(seg.max())
                    fseg = seg.astype(_np.float32)
                    rms = int(math.sqrt(float(_np.dot(fseg, fseg)) / seg.size))
                else:
                    seg = self.pcm[s0:s1]
                    if not seg:
                        continue
                    mn = min(seg)
                    mx = max(seg)
                    rms = int(math.sqrt(sum(v * v for v in seg) / len(seg)))
                lit = bright[px] if px < len(bright) else False
                peak_color = self.PCM_BRIGHT_PEAK if lit else self.PCM_DIM_PEAK
                rms_color = self.PCM_BRIGHT_RMS if lit else self.PCM_DIM_RMS
                ytop = max(0.0, min(float(h), mid - mx * scale))
                ybot = max(0.0, min(float(h), mid - mn * scale))
                if ybot - ytop < 1:
                    ybot = min(float(h), ytop + 1)
                qp.fillRect(int(px), int(ytop), 1, max(1, int(ybot - ytop)),
                            peak_color)
                if rms:
                    r0 = max(0.0, min(float(h), mid - rms * scale))
                    r1 = max(0.0, min(float(h), mid + rms * scale))
                    qp.fillRect(int(px), int(r0), 1, max(1, int(r1 - r0)),
                                rms_color)
        else:
            qp.setRenderHint(QPainter.Antialiasing, True)
            mid_ms = (self.view_start + self.view_end) / 2.0
            lit = (self.line_start <= mid_ms <= self.line_end
                   or any(s <= mid_ms <= e for s, e in self._other_ranges))
            qp.setPen(QPen(self.PCM_BRIGHT_PEAK if lit else self.PCM_DIM_PEAK, 1.35))
            poly = QPolygonF()
            for idx in range(start, end):
                x = (idx - start) / n * w
                y = max(0.0, min(float(h), mid - self.pcm[idx] * scale))
                poly.append(QPointF(x, y))
            qp.drawPolyline(poly)

    def _render_peaks(self, qp: QPainter, w: int, h: int) -> None:
        if not self.peaks or self.duration_ms <= 0:
            return
        mid = h / 2.0
        start_ms = self.view_start
        span = max(1, self.view_end - self.view_start)
        ms_per_px = span / max(1, w)
        bright = self._bright_mask(w)
        last_lit: bool | None = None
        for px in range(w):
            t0 = start_ms + ms_per_px * px
            i0 = int(t0 / self.sample_ms)
            i1 = max(i0 + 1, int((t0 + ms_per_px) / self.sample_ms))
            if i0 >= len(self.peaks):
                break
            chunk = self.peaks[max(0, i0):i1]
            if not chunk:
                continue
            lit = bright[px] if px < len(bright) else False
            if lit != last_lit:
                qp.setPen(QPen(self.PCM_BRIGHT_PEAK if lit
                               else self.PCM_DIM_PEAK, 1))
                last_lit = lit
            peak = max(chunk)
            hp = min(mid, peak / 100.0 * self.gain * h * 0.47)
            qp.drawLine(QLineF(px + 0.5, mid - hp, px + 0.5, mid + hp))

    def _paint_units(self, p: QPainter, wave: QRectF) -> None:
        units = self.units
        if not units:
            return
        font = QFont("Microsoft YaHei UI")
        font.setPointSize(8)
        font.setBold(True)
        p.setFont(font)
        fm = p.fontMetrics()
        durs = [max(0, int(u.get("dur", 0))) for u in units]
        starts: list[int] = []
        acc = 0
        for d in durs:
            starts.append(acc)
            acc += d
        x0 = self._x(self.line_start, wave.left(), wave.width())
        x1 = self._x(self.line_end, wave.left(), wave.width())

        def x_at(value: float) -> float:
            return self._x(self.line_start + value * 10, wave.left(), wave.width())

        p.save()
        p.setClipRect(wave)
        last_full = [-1e9]
        last_short = [-1e9]

        def full(x: float) -> None:
            if abs(x - last_full[0]) < 1.0:
                return
            last_full[0] = x
            if abs(x - x0) <= 0.6:
                p.setPen(QPen(QColor("#FF4D4F"), 2.0))
            elif abs(x - x1) <= 0.6:
                p.setPen(QPen(QColor("#3B82F6"), 2.0))
            else:
                pen = QPen(QColor("#FFFF00"), 1.5, Qt.DashLine)
                pen.setDashPattern([3, 3])
                p.setPen(pen)
            p.drawLine(QLineF(x, wave.top(), x, wave.bottom()))

        def short(x: float) -> None:
            if abs(x - last_short[0]) < 1.0:
                return
            last_short[0] = x
            y0 = wave.top() + 36
            y1 = wave.bottom() - 36
            if y1 <= y0 + 2:
                cy = wave.center().y()
                y0, y1 = cy - 6, cy + 6
            pen = QPen(QColor("#FFFF00"), 1.2, Qt.DashLine)
            pen.setDashPattern([2, 2])
            p.setPen(pen)
            p.drawLine(QLineF(x, y0, x, y1))

        text_y = wave.top() + 8 + fm.ascent()
        base_y = wave.bottom() - 6

        def halo(text: str, cx: float, baseline: float) -> None:
            if not text:
                return
            p.setPen(QColor(0, 0, 0, 220))
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                p.drawText(QPointF(cx - fm.horizontalAdvance(text) / 2 + dx,
                                   baseline + dy), text)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(QPointF(cx - fm.horizontalAdvance(text) / 2, baseline), text)

        i, n = 0, len(units)
        while i < n:
            base = units[i].get("base", "")
            furi = units[i].get("furi", "")
            if base == "" and not furi:
                full(x_at(starts[i]))
                i += 1
                continue
            if base != "#" and furi:
                j = i
                parts: list[str] = []
                while j < n:
                    b = units[j].get("base", "")
                    if j > i and b != "#":
                        break
                    parts.append(units[j].get("furi", "") or units[j].get("base", ""))
                    j += 1
                gstart = starts[i]
                gend = starts[j - 1] + durs[j - 1]
                full(x_at(gstart))
                full(x_at(gend))
                for k in range(i, j):
                    kx0 = x_at(starts[k])
                    kx1 = x_at(starts[k] + durs[k])
                    halo(parts[k - i] if k - i < len(parts) else "",
                         (kx0 + kx1) / 2, text_y)
                    if k > i:
                        short(x_at(starts[k]))
                halo(base, (x_at(gstart) + x_at(gend)) / 2, base_y)
                i = j
                continue
            kx0 = x_at(starts[i])
            kx1 = x_at(starts[i] + durs[i])
            full(kx0)
            halo(furi if base == "#" else base, (kx0 + kx1) / 2, text_y)
            i += 1
        if acc > 0:
            full(x_at(acc))
        p.restore()

    # ------------------------------------------------------------------ 交互
    def _unit_intervals(self) -> list[tuple[int, int]]:
        if not self.units:
            return []
        out = []
        acc = 0
        for unit in self.units:
            dur = max(0, int(unit.get("dur", 0)))
            out.append((self.line_start + acc * 10,
                        self.line_start + (acc + dur) * 10))
            acc += dur
        return out

    def _unit_at(self, ms: int) -> int:
        for i, (start, end) in enumerate(self._unit_intervals()):
            if start <= ms < end:
                return i
        return -1

    def _line_edge_at(self, x: float) -> str | None:
        if self.line_end <= self.line_start:
            return None
        wave = self._wave()
        x0 = self._x(self.line_start, wave.left(), wave.width())
        x1 = self._x(self.line_end, wave.left(), wave.width())
        in_view_start = (wave.left() - 8.0) <= x0 <= (wave.right() + 8.0)
        in_view_end = (wave.left() - 8.0) <= x1 <= (wave.right() + 8.0)
        d0 = abs(x - x0) if in_view_start else 1e9
        d1 = abs(x - x1) if in_view_end else 1e9
        if d0 <= 8 and d0 <= d1:
            return "start"
        if d1 <= 8:
            return "end"
        return None

    def _divider_group_at(self, x: float) -> list[int]:
        wave = self._wave()
        intervals = self._unit_intervals()
        hits: list[tuple[float, int, int]] = []
        for i in range(1, len(self.units)):
            start, _end = intervals[i]
            dx = self._x(start, wave.left(), wave.width())
            dist = abs(x - dx)
            if dist <= 7:
                hits.append((dist, i, int(start)))
        if not hits:
            return []
        hits.sort(key=lambda item: item[0])
        target_start = hits[0][2]
        return sorted(i for _dist, i, st in hits if abs(st - target_start) <= 1)

    def _set_edge_scroll_dir(self, direction: int) -> None:
        direction = -1 if direction < 0 else (1 if direction > 0 else 0)
        self._edge_scroll_dir = direction
        if direction == 0:
            self._edge_scroll_timer.stop()
        elif not self._edge_scroll_timer.isActive():
            self._edge_scroll_timer.start()

    def _update_edge_scroll_from_x(self, x: float, wave: QRectF) -> None:
        margin = 28.0
        if x < wave.left() + margin:
            self._set_edge_scroll_dir(-1)
        elif x > wave.right() - margin:
            self._set_edge_scroll_dir(1)
        else:
            self._set_edge_scroll_dir(0)

    def _on_edge_scroll_tick(self) -> None:
        if (self._line_drag is None and not self._drag_group) or not self._edge_scroll_dir:
            self._edge_scroll_timer.stop()
            return
        span = max(300, int(self.view_end) - int(self.view_start))
        step = max(20, int(round(span * 0.045))) * self._edge_scroll_dir
        new_start = int(self.view_start) + step
        new_end = int(self.view_end) + step
        if new_start < 0:
            new_end -= new_start
            new_start = 0
        if self.duration_ms > 0 and new_end > self.duration_ms:
            shift = new_end - self.duration_ms
            new_start = max(0, new_start - shift)
            new_end = int(self.duration_ms)
        if (new_start, new_end) == (self.view_start, self.view_end):
            return
        self.view_start = new_start
        self.view_end = new_end
        wave = self._wave()
        ms = self._ms(self._last_drag_x, wave.left(), wave.width())
        self.hover_ms = ms
        if self._line_drag is not None:
            self._apply_line_drag_step(
                ms, self._last_drag_mods, self._last_drag_gpos.toPoint())
        elif self._drag_group:
            self._apply_divider_drag_step(ms)
        self.update()

    def _apply_line_drag_step(self, ms: int, mods, gpos) -> None:
        snap = self._line_drag_snapshot
        if not snap or self._line_drag is None:
            return
        units = snap.get("units") or []
        snap_start = int(snap.get("start", self.line_start))
        snap_end = int(snap.get("end", self.line_end))
        if self._line_drag == "start":
            if self.mode == "line":
                max_start = max(0, snap_end - 100)
            elif units:
                max_start = snap_start + max(0, int(units[0].get("dur", 0))) * 10
            else:
                max_start = snap_end
            snapped, did_snap = self._snap_boundary("start", ms, mods, gpos)
            if did_snap and 0 <= snapped <= max_start:
                new_start = snapped
            else:
                if did_snap:
                    self._clear_snap_flash()
                new_start = max(0, min(ms, max_start))
            new_end = snap_end
        else:
            if self.mode == "line":
                min_end = snap_start + 100
            elif units:
                min_end = snap_start + sum(
                    max(0, int(u.get("dur", 0))) for u in units[:-1]) * 10
            else:
                min_end = snap_start
            max_end = max(min_end, int(self.duration_ms or snap_end))
            snapped, did_snap = self._snap_boundary("end", ms, mods, gpos)
            if did_snap and min_end <= snapped <= max_end:
                new_end = snapped
            else:
                if did_snap:
                    self._clear_snap_flash()
                new_end = max(min_end, min(ms, max_end))
            new_start = snap_start

        if new_start != self.line_start or new_end != self.line_end:
            self._drag_changed = True
            self.line_start = new_start
            self.line_end = new_end
            self.lineBoundaryDragged.emit(self._line_drag,
                                          self.line_start, self.line_end)

    def _apply_divider_drag_step(self, ms: int) -> None:
        if not self._drag_group:
            return
        if self._drag_divider is None:
            delta = ms - self._drag_press_ms
            if delta < 0:
                candidates = [idx for idx in self._drag_group
                              if 0 < idx < len(self.units)
                              and int(self.units[idx - 1].get("dur", 0)) > 0]
                self._drag_divider = (min(candidates) if candidates
                                      else min(self._drag_group))
            elif delta > 0:
                candidates = [idx for idx in self._drag_group
                              if 0 < idx < len(self.units)
                              and int(self.units[idx].get("dur", 0)) > 0]
                self._drag_divider = (max(candidates) if candidates
                                      else max(self._drag_group))
            else:
                return
        intervals = self._unit_intervals()
        i = self._drag_divider
        if 0 < i < len(intervals):
            left_start = intervals[i - 1][0]
            right_end = intervals[i][1]
            span = right_end - left_start
            if span <= 0:
                return
            m = min(max(ms, left_start), right_end)
            total_cs = max(0, int(self.units[i - 1].get("dur", 0))
                           + int(self.units[i].get("dur", 0)))
            left_cs = min(total_cs, max(0, int(round(
                (m - left_start) / span * total_cs))))
            right_cs = total_cs - left_cs
            if (int(self.units[i - 1].get("dur", 0)) != left_cs
                    or int(self.units[i].get("dur", 0)) != right_cs):
                self._drag_changed = True
                self.units[i - 1]["dur"] = int(left_cs)
                self.units[i]["dur"] = int(right_cs)
                self.dividerDraft.emit(i, int(left_cs), int(right_cs))

    def cancel_drag(self) -> bool:
        """拖拽过程中按 Esc/右键取消：恢复原边界或音节，不提交。"""
        self._set_edge_scroll_dir(0)
        if self._line_drag is not None:
            snap = self._line_drag_snapshot
            self._line_drag = None
            self._line_drag_snapshot = None
            self._drag_changed = False
            self._clear_snap_flash()
            if snap:
                self.line_start = int(snap["start"])
                self.line_end = int(snap["end"])
                self.units = copy.deepcopy(snap["units"])
            self.setCursor(Qt.CrossCursor)
            self.update()
            return True
        if self._drag_group:
            snap_units = self._divider_drag_snapshot
            self._drag_group = []
            self._drag_divider = None
            self._divider_drag_snapshot = None
            self._drag_changed = False
            if snap_units is not None:
                self.units = copy.deepcopy(snap_units)
            self.setCursor(Qt.CrossCursor)
            self.update()
            return True
        return False

    def resizeEvent(self, event):  # noqa: N802
        self._invalidate_wave()
        super().resizeEvent(event)

    def enterEvent(self, event):  # noqa: N802
        self.hoverChanged.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self.hoverChanged.emit(False)
        self.hover_ms = None
        if self._line_drag is None and not self._drag_group:
            self._set_edge_scroll_dir(0)
            self.setCursor(Qt.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        wave = self._wave()
        x = event.position().x()
        ms = self._ms(x, wave.left(), wave.width())
        self.hover_ms = ms
        if self._line_drag is not None:
            self._last_drag_x = x
            self._last_drag_mods = event.modifiers()
            self._last_drag_gpos = event.globalPosition()
            self._apply_line_drag_step(ms, self._last_drag_mods, self._last_drag_gpos.toPoint())
            self._update_edge_scroll_from_x(x, wave)
            self.setCursor(Qt.SizeHorCursor)
            self.update()
            return

        if self._drag_group:
            self._last_drag_x = x
            self._last_drag_mods = event.modifiers()
            self._last_drag_gpos = event.globalPosition()
            self._apply_divider_drag_step(ms)
            self._update_edge_scroll_from_x(x, wave)
            self.setCursor(Qt.SizeHorCursor)
            self.update()
            return

        allow_edge = (self.mode == "line"
                      or bool(event.modifiers() & Qt.ControlModifier))
        if allow_edge and self._line_edge_at(x) is not None:
            self.setCursor(Qt.SizeHorCursor)
        elif self.mode == "karaoke" and self._divider_group_at(x):
            self.setCursor(Qt.SizeHorCursor)
        else:
            self.setCursor(Qt.CrossCursor)
        self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.RightButton and (
                self._line_drag is not None or self._drag_group):
            if self.cancel_drag():
                # 通知外层撤销视觉上的草稿改动
                self.lineBoundaryCommitted.emit("cancel", self.line_start, self.line_end)
            return

        wave = self._wave()
        x = event.position().x()
        ms = self._ms(x, wave.left(), wave.width())
        allow_edge = (self.mode == "line"
                      or bool(event.modifiers() & Qt.ControlModifier))
        edge = self._line_edge_at(x) if allow_edge else None
        if event.button() == Qt.LeftButton and edge:
            self._line_drag = edge
            self._drag_changed = False
            self._line_drag_snapshot = {
                "which": edge,
                "start": int(self.line_start),
                "end": int(self.line_end),
                "units": copy.deepcopy(self.units),
                "duration_ms": int(self.duration_ms),
            }
            self.lineBoundaryDragStarted.emit(edge)
            self.setCursor(Qt.SizeHorCursor)
            return
        if self.mode == "line":
            if event.button() == Qt.LeftButton:
                picked, _ = self._snap_boundary(
                    "start", ms, event.modifiers(),
                    event.globalPosition().toPoint())
                self.lineStartPicked.emit(picked)
            elif event.button() == Qt.RightButton:
                picked, _ = self._snap_boundary(
                    "end", ms, event.modifiers(),
                    event.globalPosition().toPoint())
                self.lineEndPicked.emit(picked)
            return
        group = self._divider_group_at(x)
        if event.button() == Qt.LeftButton and group:
            self._drag_group = group
            self._drag_press_ms = ms
            self._drag_divider = group[0] if len(group) == 1 else None
            self._divider_drag_snapshot = copy.deepcopy(self.units)
            self._drag_changed = False
            self.setCursor(Qt.SizeHorCursor)
            return
        unit = self._unit_at(ms)
        if event.button() == Qt.LeftButton:
            if unit >= 0:
                self.selected_unit = unit
                self.unitSelected.emit(unit)
                self.update()
            self.clicked.emit(self._ms(x, wave.left(), wave.width()))
        elif event.button() == Qt.RightButton:
            if unit >= 0:
                self.selected_unit = unit
                if event.modifiers() & Qt.ShiftModifier:
                    self.unitPlaySlowRequested.emit(unit)
                else:
                    self.unitPlayRequested.emit(unit)
                self.update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._set_edge_scroll_dir(0)
        if self._line_drag is not None:
            which = self._line_drag
            changed = self._drag_changed
            self._line_drag = None
            self._line_drag_snapshot = None
            self._drag_changed = False
            self.setCursor(Qt.CrossCursor)
            self.lineBoundaryCommitted.emit(
                which if changed else "noop", self.line_start, self.line_end)
            return
        if self._drag_group:
            moved = self._drag_changed
            self._drag_group = []
            self._drag_divider = None
            self._divider_drag_snapshot = None
            self._drag_changed = False
            self.setCursor(Qt.CrossCursor)
            if moved:
                self.dividerFinished.emit()

    def wheelEvent(self, event):  # noqa: N802
        if self._line_drag is not None or self._drag_group:
            return
        if not self.peaks and self.pcm is None:
            return
        delta = event.angleDelta().y() or event.angleDelta().x()
        if not delta:
            return
        span = max(300, self.view_end - self.view_start)
        wave = self._wave()
        if event.modifiers() & Qt.ControlModifier:
            factor = 0.82 if delta > 0 else 1.22
            new_span = max(300, int(span * factor))
            ratio = max(0.0, min(1.0, (event.position().x() - wave.left())
                                 / max(1.0, wave.width())))
            cursor_ms = self.view_start + ratio * span
            self.view_start = int(round(cursor_ms - ratio * new_span))
            self.view_end = int(self.view_start + new_span)
        else:
            shift = int(span * 0.12) * (-1 if delta > 0 else 1)
            self.view_start += shift
            self.view_end += shift
        if self.duration_ms > 0:
            if self.view_start < 0:
                self.view_end -= self.view_start
                self.view_start = 0
            if self.view_end > self.duration_ms:
                shift = self.view_end - self.duration_ms
                self.view_start = max(0, self.view_start - shift)
                self.view_end = self.duration_ms
        self.viewChanged.emit(self.view_start, self.view_end)
        self.update()
        event.accept()

"""③ 编辑时轴（真实数据版）。

- 真实音频波形（ffmpeg 抽峰值）+ QMediaPlayer 播放/选区
- 从 ② 注音结果载入逐行文本与音节
- 波形上按 k 时长分布的音节分割线/上下悬浮文字
- Aegisub 式单行切分条：切分、合并、确认后回写
- 行模式改词、提交、自动保存
"""
from __future__ import annotations

import copy
import math
import re
import threading
import time
from array import array
from pathlib import Path

from PySide6.QtCore import (QEvent, QIODevice, QLineF, QObject, QPointF, QRectF,
                            QSize, Qt, QThread, QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QFont, QImage, QKeySequence, QPainter,
                           QPainterPath, QPen, QPixmap, QPolygonF, QShortcut,
                           QSyntaxHighlighter, QTextCharFormat, QTextOption)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QAbstractItemView, QPlainTextEdit, QScrollArea, QSizePolicy, QSlider,
    QTableWidget, QTableWidgetItem, QTextEdit, QToolTip, QVBoxLayout, QWidget,
)

try:  # 无 QtMultimedia 时仍可打轴，只是不能播放
    from PySide6.QtMultimedia import (
        QAudio, QAudioFormat, QAudioOutput, QAudioSink, QMediaDevices,
        QMediaPlayer,
    )
    HAS_MEDIA = True
except Exception:  # noqa: BLE001
    QAudio = QAudioFormat = QAudioOutput = QAudioSink = None  # type: ignore
    QMediaDevices = QMediaPlayer = None  # type: ignore
    HAS_MEDIA = False

from core import alignment, audio
from core.assfile import format_time, parse_time

from .theme import C
from .timing_page import KaraokeSplitBar, SplitActionButton, ToolIconButton
from .widgets import Card, Segmented, button

SAMPLE_MS = audio.SAMPLE_MS

try:
    import numpy as _np
    HAS_NUMPY = True
except Exception:  # noqa: BLE001
    _np = None  # type: ignore
    HAS_NUMPY = False


class PcmFeedDevice(QIODevice):
    """常驻音频流：音频回调里直接按「最新播放区间」读 PCM。

    播放中拖动红/蓝线只改 ``_pos / _end``，readData 每次拿最新值，
    不需要重新切流 / 重建 QAudioSink；seek 只移动读指针并带 4ms 淡入。
    空闲时持续输出零静音，保持 QAudioSink 常驻 Active，避免起停咔哒声。
    """

    def __init__(self, rate: int, parent=None):
        super().__init__(parent)
        self._rate = max(1, int(rate))
        self._lock = threading.Lock()
        self._pcm = None          # 完整 mono int16 PCM
        self._pos = 0             # 当前读取帧
        self._end = 0             # 播放终点帧（运行时可变）
        self._muted = True
        self._fade_from = 0
        self._fade_len = 0
        self._fade_out = max(1, int(self._rate * 0.006))   # 6ms 收尾淡出
        self._consumed = 0

    # ---- UI 线程调用 ----
    def set_pcm(self, pcm) -> None:
        with self._lock:
            self._pcm = pcm
            self._muted = pcm is None

    def play_range(self, start_frame: int, end_frame: int,
                   fade_ms: float = 4.0) -> None:
        with self._lock:
            total = len(self._pcm) if self._pcm is not None else 0
            start = max(0, min(int(start_frame), max(0, total - 1)))
            end = max(start + 1, min(int(end_frame), total)) if total else start + 1
            self._pos = start
            self._end = end
            self._muted = self._pcm is None
            self._consumed = 0
            self._fade_from = start
            self._fade_len = max(1, int(self._rate * max(0.5, fade_ms) / 1000.0))

    def seek(self, frame: int, fade_ms: float = 4.0) -> None:
        with self._lock:
            total = len(self._pcm) if self._pcm is not None else 0
            self._pos = max(0, min(int(frame), max(0, total - 1)))
            self._fade_from = self._pos
            self._fade_len = max(1, int(self._rate * max(0.5, fade_ms) / 1000.0))
            self._consumed = 0

    def set_end(self, frame: int) -> None:
        with self._lock:
            self._end = max(1, int(frame))

    def clear(self) -> None:
        """暂停/停止：立即静音，但保留 PCM 和读取区间。"""
        with self._lock:
            self._muted = True
            self._consumed = 0

    def consumed(self) -> int:
        with self._lock:
            return self._consumed

    # ---- QIODevice ----
    def isSequential(self) -> bool:  # noqa: N802
        return True

    def bytesAvailable(self) -> int:  # noqa: N802
        # 常驻供流：让 backend 持续调用 readData（空闲时读到静音）
        return 1 << 20

    def readData(self, maxlen: int):  # noqa: N802
        want = max(0, (int(maxlen) // 4) * 4)
        if want <= 0:
            return b""
        frames = want // 4
        out = bytearray(want)          # 全 0 = 静音
        with self._lock:
            pcm = self._pcm
            if pcm is None or self._muted or self._end <= self._pos:
                return bytes(out)
            pos, end = self._pos, self._end
            fade_from, fade_len, fade_out = (self._fade_from, self._fade_len,
                                             self._fade_out)
            total = len(pcm)
            written = 0
            while written < frames and pos < end:
                chunk = min(frames - written, end - pos, total - pos, 65536)
                if chunk <= 0:
                    break
                vals = array("h", pcm[pos:pos + chunk])
                if fade_len > 0:
                    i0 = max(0, fade_from - pos)
                    i1 = min(chunk, fade_from + fade_len - pos)
                    for i in range(i0, i1):
                        g = 0.5 - 0.5 * math.cos(
                            math.pi * (pos + i - fade_from) / fade_len)
                        vals[i] = int(vals[i] * g)
                if fade_out > 0:
                    i0 = max(0, end - fade_out - pos)
                    for i in range(i0, chunk):
                        g = 0.5 - 0.5 * math.cos(
                            math.pi * (end - (pos + i)) / fade_out)
                        vals[i] = int(vals[i] * g)
                stereo = array("h", [0]) * (chunk * 2)
                stereo[0::2] = vals
                stereo[1::2] = vals
                out[written * 4:(written + chunk) * 4] = stereo.tobytes()
                written += chunk
                pos += chunk
            self._pos = pos
            self._consumed += written
        return bytes(out)

    def writeData(self, _data) -> int:  # noqa: N802
        return -1


def build_playback_slice(pcm, rate: int, start_ms: int, end_ms: int,
                         fade_ms: float = 5.0,
                         pad_ms: float = 90.0) -> tuple[bytes, int]:
    """截取 mono int16 PCM，首尾余弦淡入淡出，末尾拼接静音垫片。

    返回 (立体声 16-bit bytes, 有效 mono 帧数)。有效帧用于播放头，
    尾部 pad 只用于让硬件缓冲把尾音完整吐出来。
    """
    total = len(pcm)
    rate = max(1, int(rate))
    s = max(0, min(total, int(start_ms * rate / 1000)))
    e = max(s, min(total, int(end_ms * rate / 1000)))
    n = e - s
    if n <= 0:
        return b"", 0
    mono = array("h", pcm[s:e])
    fade = max(0, int(rate * max(0.0, fade_ms) / 1000.0))
    if n < int(rate * 0.020):          # 极短音：淡入淡出不超过 1/4
        fade = min(fade, max(0, n // 4))
    fade = min(fade, n // 2)
    if fade > 0:
        for i in range(fade):
            gain = 0.5 - 0.5 * math.cos(math.pi * i / fade)
            mono[i] = int(mono[i] * gain)
            j = n - 1 - i
            mono[j] = int(mono[j] * gain)
    pad = max(0, int(rate * max(0.0, pad_ms) / 1000.0))
    out = array("h", [0]) * ((n + pad) * 2)
    out[0:2 * n:2] = mono
    out[1:2 * n:2] = mono
    return out.tobytes(), n


SPECTRUM_FFT = 1024
SPECTRUM_MAX_HZ = 16000.0
SPECTRUM_DB_FLOOR = -65.0
SPECTRUM_DB_CEIL = -5.0
SPECTRUM_LUT_SIZE = 256


class PeaksWorker(QThread):
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, media: Path, project: dict):
        super().__init__()
        self.media = media
        self.project = project

    def run(self) -> None:  # noqa: D401
        try:
            data = audio.extract(self.media)
            audio.save_cache(self.project, data)
            self.done.emit(data)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class AudioLoadJob(threading.Thread):
    """后台解码 PCM + 波形金字塔，进 ④ 时不再卡 UI。

    用 daemon 线程而不是 QThread：解码慢时用户直接关窗口也不会因为
    「QThread 还在跑」而崩溃。只把 project 的 id 带进线程（workdir 只需要它），
    避免和 UI 线程写工程 JSON 抢同一份 dict；媒体路径先在 UI 线程解析好。
    结果通过 bridge 的信号回到 UI 线程。
    """

    def __init__(self, token: int, project_id: str, media: Path,
                 bridge: "_AudioBridge"):
        super().__init__(daemon=True, name="kara-audio-load")
        self.token = int(token)
        self.project = {"id": str(project_id)}
        self.media = media
        self.bridge = bridge

    def run(self) -> None:  # noqa: D401
        try:
            pcm, rate = audio.load_pcm(self.project, self.media)
            pyramid = audio.ensure_pyramid(self.project, self.media, pcm)
        except Exception as exc:  # noqa: BLE001
            try:
                self.bridge.failed.emit(self.token, str(exc))
            except RuntimeError:      # 窗口已关闭，通道已被销毁
                pass
            return
        try:
            self.bridge.done.emit(self.token, pcm, int(rate), pyramid)
        except RuntimeError:
            pass


class _AudioBridge(QObject):
    """后台线程 → UI 线程的通道（信号可以跨线程安全排队）。"""

    done = Signal(int, object, int, object)   # token, pcm, rate, pyramid
    failed = Signal(int, str)


class SliderGlyph(QWidget):
    """右侧滑杆上方的小图标：水平缩放 / 垂直缩放 / 音量。"""

    def __init__(self, kind: str):
        super().__init__()
        self.kind = kind
        self.setFixedSize(22, 14)
        self.setToolTip({"hzoom": "水平缩放", "vzoom": "垂直缩放（波形高度）",
                         "volume": "音量"}.get(kind, ""))

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = QColor("#7C8492")
        p.setPen(QPen(color, 1.4))
        p.setBrush(color)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self.kind in ("hzoom", "vzoom"):
            if self.kind == "hzoom":
                p.drawLine(QLineF(cx - 7, cy, cx + 7, cy))
                for dx in (-7, 7):
                    d = 1 if dx > 0 else -1
                    p.drawPolygon(QPolygonF([
                        QPointF(cx + dx, cy), QPointF(cx + dx - 4 * d, cy - 3.5),
                        QPointF(cx + dx - 4 * d, cy + 3.5)]))
            else:
                p.drawLine(QLineF(cx, cy - 6, cx, cy + 6))
                for dy in (-6, 6):
                    d = 1 if dy > 0 else -1
                    p.drawPolygon(QPolygonF([
                        QPointF(cx, cy + dy), QPointF(cx - 3.5, cy + dy - 4 * d),
                        QPointF(cx + 3.5, cy + dy - 4 * d)]))
        elif self.kind == "volume":
            p.drawPolygon(QPolygonF([
                QPointF(cx - 8, cy - 3), QPointF(cx - 4, cy - 3),
                QPointF(cx + 1, cy - 7), QPointF(cx + 1, cy + 7),
                QPointF(cx - 4, cy + 3), QPointF(cx - 8, cy + 3)]))
            p.setBrush(Qt.NoBrush)
            p.drawArc(QRectF(cx + 1, cy - 6, 10, 12), -60 * 16, 120 * 16)
            p.drawArc(QRectF(cx + 1, cy - 3, 6, 6), -60 * 16, 120 * 16)
        p.end()


class RealWaveform(QFrame):
    """Aegisub 风格波形：顶部自适应时间尺、Peak+RMS 双层、可拖拽选区。"""

    clicked = Signal(int)
    hoverChanged = Signal(bool)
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

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(178)
        self.setMouseTracking(True)
        self.setToolTip("顶部时间尺｜滚轮平移，Ctrl+滚轮缩放｜拖动黄色边界改开始/结束｜Shift+右键短音扩 30ms 语境")
        self.peaks: list[int] = []
        self.rms: list[int] = []
        self.pcm = None
        self.pcm_rate = 48000
        self.pcm_duration_ms = 0
        self._pyramid: list[dict] = []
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
        self._line_drag: str | None = None
        self._prev_end: int | None = None
        self._next_start: int | None = None
        self._prev_range: tuple[int, int] | None = None
        self._next_range: tuple[int, int] | None = None
        # 当前页所有非活动行的区间（上一行/下一行之外，视口内其它可见行）
        self._other_ranges: list[tuple[int, int]] = []
        self._snap_flash_which: str | None = None
        self._snap_flash_until = 0.0
        self._snap_timer = QTimer(self)
        self._snap_timer.setSingleShot(True)
        self._snap_timer.timeout.connect(self._clear_snap_flash)
        self.show_playhead = True
        self.spectrum = False
        self.loading_text = ""
        self._spectrum_pm = None
        self._spectrum_key = None

    # ------------------------------------------------------------------ 数据
    SNAP_MS = 100

    def set_line_context(self, prev: dict | None, nxt: dict | None,
                         ranges: list[tuple[int, int]] | None = None) -> None:
        """给当前行提供相邻行区间：画参考区 + 用于 100ms 磁吸。

        ranges 是当前页所有非活动行的 (start, end)：除了紧挨着的上一/下一行，
        视口内其它可见行也按 Aegisub 风格画出银灰边界和角标。
        """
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
            self._other_ranges = [r for r in (self._prev_range,
                                              self._next_range) if r]
        self._invalidate_wave()
        self.update()

    def _visible_other_ranges(self) -> list[tuple[int, int]]:
        """与当前视口有交集的非活动行区间。"""
        out: list[tuple[int, int]] = []
        for start, end in self._other_ranges:
            if end <= start:
                continue
            if end <= self.view_start or start >= self.view_end:
                continue
            out.append((start, end))
        return out

    def _bright_mask(self, width: int) -> list[bool]:
        """每一列是否属于「当前行 / 相邻行」：这些列用亮绿波形，其余压暗。"""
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
                       modifiers=None, global_pos=None) -> int:
        modifiers = Qt.NoModifier if modifiers is None else modifiers
        if modifiers & Qt.AltModifier:
            return int(ms)
        target = self._prev_end if which == "start" else self._next_start
        if target is None or abs(int(ms) - int(target)) > self.SNAP_MS:
            return int(ms)
        was_active = (self._snap_flash_which == which
                      and time.monotonic() < self._snap_flash_until)
        self._snap_flash_which = which
        self._snap_flash_until = time.monotonic() + 0.45
        self._snap_timer.start(450)
        if global_pos is not None and not was_active:
            QToolTip.showText(global_pos, "已吸附", self)
        self.update()
        return int(target)

    def _clear_snap_flash(self) -> None:
        self._snap_flash_which = None
        self._snap_flash_until = 0.0
        self.update()

    def set_peaks(self, data: dict) -> None:
        self.peaks = list(data.get("peaks") or [])
        self.rms = list(data.get("rms") or [])
        self.sample_ms = int(data.get("sample_ms", SAMPLE_MS))
        # 没有峰值缓存时保留 PCM 算出的时长，避免滚轮/视图钳制失效
        self.duration_ms = int(data.get("duration_ms", 0)) or self.pcm_duration_ms
        self._invalidate_wave()
        self.update()

    def set_pcm(self, samples, rate: int, pyramid=None) -> None:
        if samples is None:
            self.pcm = None
            self.pcm_rate = int(rate) or 48000
            self.pcm_duration_ms = 0
            self._pyramid = []
            self._invalidate_wave()
            self.update()
            return
        self.loading_text = ""
        self.pcm = samples
        self.pcm_rate = int(rate) or 48000
        self.pcm_duration_ms = int(len(samples) * 1000 / self.pcm_rate)
        self.duration_ms = max(self.duration_ms, self.pcm_duration_ms)
        # 金字塔由调用方从磁盘缓存提供；没提供时走 audio 的 numpy 快路径
        # 现算，不再在 UI 线程里用纯 Python 扫全曲（约 6 秒）。
        self._pyramid = list(pyramid) if pyramid else audio.build_pyramid(samples)
        self._invalidate_wave()
        self.update()

    def set_loading(self, text: str = "") -> None:
        """波形还没就绪时在深色区域显示一行提示，页面可以先出来。"""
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

    def _invalidate_wave(self) -> None:
        self._wave_pm = None
        self._wave_pm_key = None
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
        self._invalidate_wave()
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
    def _step_ms(span: int, width: int) -> int:
        target = max(900.0, span * 72.0 / max(1, width))
        steps = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000,
                 10000, 15000, 30000, 60000, 120000, 300000, 600000]
        for step in steps:
            if step >= target:
                return step
        return steps[-1]

    @staticmethod
    def _fmt_ms(ms: int, step: int) -> str:
        sec = ms / 1000.0
        if step < 1000:
            if sec >= 60:
                return f"{int(sec // 60)}:{sec % 60:04.1f}"
            return f"{sec:.1f}"
        if sec >= 60:
            return f"{int(sec // 60)}:{int(sec % 60):02d}"
        return f"{int(sec)}"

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
        # 所有波形/选区/手柄都裁进圆角外框，避免左右边缘和圆角处
        # 出现凸出卡片的黑块、红线/蓝线。
        outer_clip = QPainterPath()
        outer_clip.addRoundedRect(outer, 10, 10)
        p.save()
        p.setClipPath(outer_clip)
        # 时间尺背景：上半圆角、下半直角，和波形区分开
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
        # 波形区底色：Aegisub 纯黑（空白/无轴区域）
        p.fillRect(wave, QColor("#000000"))
        # 相邻行区域：Aegisub 深灰绿底，和纯黑空白区拉开对比。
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

        # 基线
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
        x0 = x1 = None
        if line_sel:
            x0 = self._x(self.line_start, wave.left(), wave.width())
            x1 = self._x(self.line_end, wave.left(), wave.width())
            # 选区贴到视口两端时，2px 红线/蓝线会一半画到黑区外；
            # 向内收 1px，手柄也留在波形内。
            x0 = min(max(x0, wave.left() + 1.0), wave.right() - 1.0)
            x1 = min(max(x1, wave.left() + 1.0), wave.right() - 1.0)
            if not self.spectrum:
                # 先把当前行选区铺成深紫蓝底，再画绿色波形，波形保持纯绿
                p.fillRect(QRectF(x0, wave.top(), x1 - x0, wave.height()),
                           QColor("#1A1633"))

        # 波形/频谱：PCM 无损 min/max 引擎或 STFT 频谱
        if self.spectrum:
            self._draw_spectrum(p, wave)
        else:
            self._draw_wave(p, wave)
        if self.pcm is None and self.loading_text:
            self._paint_loading(p, wave)

        if line_sel:
            if self.spectrum:
                p.fillRect(QRectF(x0, wave.top(), x1 - x0, wave.height()),
                           QColor(26, 22, 51, 55))
            # 相邻行的银灰边界 + 角标先画（当前行最后画，保持最顶层）
            self._paint_adjacent_bounds(p, wave)
            # 零电平中心线
            p.setPen(QPen(QColor("#333333"), 1))
            p.drawLine(QLineF(wave.left(), wave.center().y(),
                              wave.right(), wave.center().y()))
            flashing = time.monotonic() < self._snap_flash_until
            start_color = (QColor("#00E5FF")
                           if flashing and self._snap_flash_which == "start"
                           else QColor("#FF4D4F"))
            end_color = (QColor("#00E5FF")
                         if flashing and self._snap_flash_which == "end"
                         else QColor("#3B82F6"))
            start_width = 3.4 if start_color.name() == "#00e5ff" else 2.4
            end_width = 3.4 if end_color.name() == "#00e5ff" else 2.4
            p.setPen(QPen(start_color, start_width))
            p.drawLine(QLineF(x0, wave.top(), x0, wave.bottom()))
            p.setPen(QPen(end_color, end_width))
            p.drawLine(QLineF(x1, wave.top(), x1, wave.bottom()))
            # Aegisub 式上下三角手柄：起点红、终点蓝；吸附时亮青。
            p.setPen(Qt.NoPen)
            for hx, direction, color in ((x0, 1, start_color),
                                         (x1, -1, end_color)):
                p.setBrush(color)
                p.drawPolygon(QPolygonF([
                    QPointF(hx, wave.top()),
                    QPointF(hx, wave.top() + 10),
                    QPointF(hx + 7 * direction, wave.top() + 5),
                ]))
                p.drawPolygon(QPolygonF([
                    QPointF(hx, wave.bottom()),
                    QPointF(hx, wave.bottom() - 10),
                    QPointF(hx + 7 * direction, wave.bottom() - 5),
                ]))
        else:
            self._paint_adjacent_bounds(p, wave)
            p.setPen(QPen(QColor("#333333"), 1))
            p.drawLine(QLineF(wave.left(), wave.center().y(),
                              wave.right(), wave.center().y()))

        if self.karaoke_mode:
            intervals = self._unit_intervals()
            if 0 <= self.selected_unit < len(intervals):
                s_ms, e_ms = intervals[self.selected_unit]
                ax0 = self._x(s_ms, wave.left(), wave.width())
                ax1 = self._x(e_ms, wave.left(), wave.width())
                p.fillRect(QRectF(ax0, wave.top(), ax1 - ax0, wave.height()),
                           QColor(255, 255, 255, 32))
                p.setPen(QPen(QColor(255, 255, 255, 100), 1.2))
                p.drawLine(QLineF(ax0, wave.top(), ax0, wave.bottom()))
                p.drawLine(QLineF(ax1, wave.top(), ax1, wave.bottom()))
            self._paint_units(p, wave)

        # 波形区底部分隔线：最后画，保证竖线不穿过它
        clip_path = QPainterPath()
        clip_path.addRoundedRect(outer, 10, 10)
        p.save()
        p.setClipPath(clip_path)
        p.setPen(QPen(QColor("#30363D"), 1))
        p.drawLine(QLineF(outer.left(), wave.bottom() - 1,
                          outer.right(), wave.bottom() - 1))
        p.restore()

        # 鼠标跟随红线（离开波形消失）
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

        # 播放头 + 居中时间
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

    ADJ_LINE_COLOR = "#C8CDD5"
    ADJ_LINE_WIDTH = 1.7
    ADJ_TRI_SIZE = 5.5

    def _paint_adjacent_bounds(self, p: QPainter, wave: QRectF) -> None:
        """Aegisub 风格相邻行边界：银灰实线 + 上下小三角 + 吸附高亮。"""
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
                          color: QColor, line_width: float) -> None:
            p.setPen(Qt.NoPen)
            for _ms, x, kind in items:
                p.setPen(QPen(color, line_width))
                p.drawLine(QLineF(x, wave.top(), x, wave.bottom()))
                p.setPen(Qt.NoPen)
                p.setBrush(color)
                direction = 1 if kind == "start" else -1
                # 起点向右、终点向左，都指向区间内部；两者重合时留 1.6px 缝，
                # 紧挨着的「上一行尾」和「下一行头」也能看出两个方向。
                base_x = x + (1.6 if direction > 0 else -1.6)
                size = self.ADJ_TRI_SIZE
                p.drawPolygon(QPolygonF([
                    QPointF(base_x, wave.top() + 1.5),
                    QPointF(base_x, wave.top() + 8.0),
                    QPointF(base_x + direction * size, wave.top() + 4.75),
                ]))
                p.drawPolygon(QPolygonF([
                    QPointF(base_x, wave.bottom() - 1.5),
                    QPointF(base_x, wave.bottom() - 8.0),
                    QPointF(base_x + direction * size, wave.bottom() - 4.75),
                ]))

        highlighted = [item for item in entries
                       if flash_ms is not None
                       and abs(int(item[0]) - int(flash_ms)) <= 11]
        paint_entries(sorted(entries, key=lambda item: item[1]),
                      QColor(self.ADJ_LINE_COLOR), self.ADJ_LINE_WIDTH)
        if highlighted:
            # 吸附到相邻行边界：重合的银灰线高亮成亮青色（松手后恢复）
            paint_entries(highlighted, QColor("#00E5FF"), 2.8)
        p.restore()

    @staticmethod
    def _fmt_clock(ms: int) -> str:
        ms = max(0, int(ms))
        total_s, milli = divmod(ms, 1000)
        h, rem = divmod(total_s, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}.{milli // 10:02d}"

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
            if getattr(self, "_spectrum_np_id", None) != id(self.pcm):
                self._spectrum_np = _np.frombuffer(self.pcm, dtype=_np.int16)
                self._spectrum_np_id = id(self.pcm)
            pcm = self._spectrum_np
            total = len(pcm)
            span = max(1, int(self.view_end) - int(self.view_start))
            hop = 64 if span <= 2000 else 128
            v0 = max(0, int(self.view_start / 1000.0 * rate))
            v1 = min(total, int(self.view_end / 1000.0 * rate))
            if v1 <= v0:
                return None
            centers = _np.arange(v0, v1, hop, dtype=_np.int64)
            if centers.size > 3000:
                stride = int(math.ceil(centers.size / 3000.0))
                centers = centers[::stride]
            n_fft = SPECTRUM_FFT
            offsets = _np.arange(n_fft, dtype=_np.int64) - n_fft // 2
            idx = centers[:, None] + offsets[None, :]
            valid = (idx >= 0) & (idx < total)
            data = pcm[_np.clip(idx, 0, total - 1)].astype(_np.float32)
            data[~valid] = 0.0
            window = _np.hanning(n_fft).astype(_np.float32)
            frames = data * window[None, :]
            mags = _np.abs(_np.fft.rfft(frames, axis=1))
            # 以满幅单音为 0 dBFS，-80 dB 以下视为静音
            win_sum = float(_np.sum(window)) / 2.0
            mags = mags / max(1e-9, win_sum)
            db = 20.0 * _np.log10(_np.maximum(mags, 1e-9) / 32768.0)
            _np.clip(db, SPECTRUM_DB_FLOOR, SPECTRUM_DB_CEIL, out=db)
            max_bin = min(db.shape[1] - 1,
                          int(SPECTRUM_MAX_HZ / rate * n_fft))
            db = db[:, :max_bin + 1]
            rows = max(56, int(wave.height()))
            norm = ((db - SPECTRUM_DB_FLOOR)
                    / (SPECTRUM_DB_CEIL - SPECTRUM_DB_FLOOR))
            # Aegisub 风格：严格压暗底噪，Gamma 拉高共振峰对比
            norm = _np.power(_np.clip(norm, 0.0, 1.0), 1.8)
            # vzoom 作为频谱增益/阈值，默认 20 时约 1.2 倍
            contrast = 0.75 + float(self.gain) * 0.90
            norm = _np.clip(norm * contrast, 0.0, 1.0)
            # 线性频率轴：底 0Hz，顶 8kHz（或当前 PCM 的奈奎斯特上限）
            src = _np.linspace(float(max_bin), 0.0, rows)
            i0 = _np.floor(src).astype(_np.int64)
            i1 = _np.minimum(i0 + 1, max_bin)
            frac = (src - i0)[None, :]
            freq = (norm[:, i0] * (1.0 - frac)
                    + norm[:, i1] * frac)          # frames × rows
            lut = self._spectrum_lut_np()
            idx8 = _np.clip(freq * 255.0, 0, 255).astype(_np.uint8)
            rgb = lut[idx8]                        # frames × rows × 3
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
            vals = _np.interp(ts,
                              [x[0] for x in stops],
                              [x[1][c] for x in stops])
            out[:, c] = _np.clip(vals, 0, 255).astype(_np.uint8)
        RealWaveform._SPECTRUM_LUT = out
        return out

    # 空白/无轴区 vs 当前行/相邻行：两种绿色，拉开对比（Aegisub 风格）
    PCM_BRIGHT_PEAK = QColor("#52D168")
    PCM_BRIGHT_RMS = QColor("#86EFAC")
    PCM_DIM_PEAK = QColor("#0F6A1F")
    PCM_DIM_RMS = QColor("#1A7A31")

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
            level = None
            if spp >= 2048 and len(self._pyramid) > 1:
                level = self._pyramid[1]
            elif spp >= 256 and self._pyramid:
                level = self._pyramid[0]
            for px in range(w):
                s0 = start + int(px * n / w)
                s1 = start + int((px + 1) * n / w)
                s1 = max(s1, s0 + 1)
                if s0 >= total:
                    break
                s1 = min(s1, total)
                rms = 0
                if level is not None:
                    block = level["block"]
                    i0 = s0 // block
                    i1 = min(level["count"], max(i0 + 1, (s1 + block - 1) // block))
                    if i0 >= level["count"]:
                        continue
                    mn = min(level["mins"][i0:i1])
                    mx = max(level["maxs"][i0:i1])
                    if level.get("rms"):
                        rms = max(level["rms"][i0:i1])
                else:
                    seg = self.pcm[s0:s1]
                    if not seg:
                        continue
                    mn = min(seg)
                    mx = max(seg)
                    mean_sq = sum(v * v for v in seg) / len(seg)
                    rms = int(math.sqrt(mean_sq))
                lit = bright[px] if px < len(bright) else False
                peak_color = self.PCM_BRIGHT_PEAK if lit else self.PCM_DIM_PEAK
                rms_color = self.PCM_BRIGHT_RMS if lit else self.PCM_DIM_RMS
                ytop = mid - mx * scale
                ybot = mid - mn * scale
                if ybot - ytop < 1:
                    ybot = ytop + 1
                qp.fillRect(int(px), int(ytop), 1, max(1, int(ybot - ytop)),
                            peak_color)
                if rms:
                    r0 = mid - rms * scale
                    r1 = mid + rms * scale
                    qp.fillRect(int(px), int(r0), 1, max(1, int(r1 - r0)),
                                rms_color)
        else:
            qp.setRenderHint(QPainter.Antialiasing, True)
            mid_ms = (self.view_start + self.view_end) / 2.0
            lit = (self.line_start <= mid_ms <= self.line_end
                   or any(s <= mid_ms <= e for s, e in self._other_ranges))
            qp.setPen(QPen(self.PCM_BRIGHT_PEAK if lit else self.PCM_DIM_PEAK,
                           1.35))
            poly = QPolygonF()
            for idx in range(start, end):
                x = (idx - start) / n * w
                y = mid - self.pcm[idx] * scale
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
            hp = peak / 100.0 * self.gain * h * 0.47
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
        total = max(1, acc)
        x0 = self._x(self.line_start, wave.left(), wave.width())
        x1 = self._x(self.line_end, wave.left(), wave.width())

        def x_at(value: float) -> float:
            # 严格按累计 k*10ms 的真实时间映射，不做行内比例拉伸
            return self._x(self.line_start + value * 10,
                           wave.left(), wave.width())

        # 只在波形区域内绘制竖线/文字，不要越过上下边界
        p.save()
        p.setClipRect(wave)

        last_full = [-1e9]
        last_short = [-1e9]

        def full(x: float) -> None:
            if abs(x - last_full[0]) < 1.0:
                return
            last_full[0] = x
            # 行首/行尾用实线，行内单元分界用虚线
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
            # 汉字读音内部的 mora 分界：虚线，上下各缩进 36px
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

        def halo(text: str, cx: float, baseline: float, _color: QColor | None = None) -> None:
            if not text:
                return
            # 两种模式统一：纯白文字 + 1px 深黑色半透明阴影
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
                # 空 K（k0）：左右边界必须完全重合，不留最小像素宽度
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
            halo(furi if base == "#" else base,
                 (kx0 + kx1) / 2, text_y)
            i += 1
        full(x_at(total))
        p.restore()

    # ------------------------------------------------------------------ 交互
    def _unit_intervals(self) -> list[tuple[int, int]]:
        """严格按累计 k*10ms 映射，k0 的 start == end。"""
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
        wave = self._wave()
        x0 = self._x(self.line_start, wave.left(), wave.width())
        x1 = self._x(self.line_end, wave.left(), wave.width())
        if abs(x - x0) <= 8:
            return "start"
        if abs(x - x1) <= 8:
            return "end"
        return None

    def _divider_group_at(self, x: float) -> list[int]:
        """返回鼠标 x 命中的所有边界索引（k0 重叠时会有多条）。"""
        wave = self._wave()
        intervals = self._unit_intervals()
        group = []
        for i in range(1, len(self.units)):
            start, _end = intervals[i]
            dx = self._x(start, wave.left(), wave.width())
            if abs(x - dx) <= 7:
                group.append(i)
        return group

    def _divider_at(self, x: float) -> int | None:
        group = self._divider_group_at(x)
        return group[0] if group else None

    def resizeEvent(self, event):  # noqa: N802
        self._invalidate_wave()
        super().resizeEvent(event)

    def enterEvent(self, event):  # noqa: N802
        self.hoverChanged.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self.hoverChanged.emit(False)
        self.hover_ms = None
        self.setCursor(Qt.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        wave = self._wave()
        x = event.position().x()
        ms = self._ms(x, wave.left(), wave.width())
        self.hover_ms = ms
        if self._line_drag is not None:
            snap = self._line_drag_snapshot
            if not snap:
                return
            units = snap.get("units") or []
            snap_start = int(snap.get("start", self.line_start))
            snap_end = int(snap.get("end", self.line_end))
            if self._line_drag == "start":
                if units:
                    first_end = snap_start + max(0, int(
                        units[0].get("dur", 0))) * 10
                else:
                    first_end = snap_end
                # [0, 第一个音节右边界]；右边界先锁死不变
                new_start = max(0, min(ms, first_end))
                new_start = self._snap_boundary(
                    "start", new_start, event.modifiers(),
                    event.globalPosition().toPoint())
                self.line_start = new_start
                self.line_end = snap_end
            else:
                if units:
                    last_start = snap_start + sum(
                        max(0, int(u.get("dur", 0)))
                        for u in units[:-1]) * 10
                else:
                    last_start = snap_start
                max_end = max(last_start, int(self.duration_ms or snap_end))
                # [最后一个音节左边界, 音频总时长]；左边界先锁死不变
                new_end = max(last_start, min(ms, max_end))
                new_end = self._snap_boundary(
                    "end", new_end, event.modifiers(),
                    event.globalPosition().toPoint())
                self.line_start = snap_start
                self.line_end = new_end
            self.lineBoundaryDragged.emit(self._line_drag,
                                          self.line_start, self.line_end)
            self.setCursor(Qt.SizeHorCursor)
            self.update()
            return
        if self._drag_group:
            # 重合分界线：按拖拽方向选择最左/最右边界
            if self._drag_divider is None:
                delta = ms - self._drag_press_ms
                if delta < 0:
                    self._drag_divider = min(self._drag_group)
                elif delta > 0:
                    self._drag_divider = max(self._drag_group)
                else:
                    self.setCursor(Qt.SizeHorCursor)
                    self.update()
                    return
            intervals = self._unit_intervals()
            i = self._drag_divider
            if 0 < i < len(intervals):
                left_start = intervals[i - 1][0]
                right_end = intervals[i][1]
                span = right_end - left_start
                if span <= 0:
                    return
                # 严格闭区间 [左边界, 右边界]，允许直接到 0
                m = min(max(ms, left_start), right_end)
                total_cs = max(0, int(self.units[i - 1].get("dur", 0))
                               + int(self.units[i].get("dur", 0)))
                left_cs = int(round((m - left_start) / span * total_cs))
                left_cs = min(total_cs, max(0, left_cs))
                right_cs = total_cs - left_cs
                self.units[i - 1]["dur"] = int(left_cs)
                self.units[i]["dur"] = int(right_cs)
                self.dividerDraft.emit(i, int(left_cs), int(right_cs))
                self.update()
            return
        if self._line_edge_at(x) is not None:
            self.setCursor(Qt.SizeHorCursor)
        elif self.mode == "karaoke" and self._divider_group_at(x):
            self.setCursor(Qt.SizeHorCursor)
        else:
            self.setCursor(Qt.CrossCursor)
        self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        wave = self._wave()
        x = event.position().x()
        ms = self._ms(x, wave.left(), wave.width())
        edge = self._line_edge_at(x)
        if event.button() == Qt.LeftButton and edge:
            self._line_drag = edge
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
                picked = self._snap_boundary(
                    "start", ms, event.modifiers(),
                    event.globalPosition().toPoint())
                self.lineStartPicked.emit(picked)
            elif event.button() == Qt.RightButton:
                picked = self._snap_boundary(
                    "end", ms, event.modifiers(),
                    event.globalPosition().toPoint())
                self.lineEndPicked.emit(picked)
            return
        group = self._divider_group_at(x)
        if event.button() == Qt.LeftButton and group:
            self._drag_group = group
            self._drag_press_ms = ms
            self._drag_divider = group[0] if len(group) == 1 else None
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
        if self._line_drag is not None:
            which = self._line_drag
            self._line_drag = None
            self._line_drag_snapshot = None
            self.setCursor(Qt.CrossCursor)
            self.lineBoundaryCommitted.emit(which, self.line_start, self.line_end)
            return
        if self._drag_group:
            moved = self._drag_divider is not None
            self._drag_group = []
            self._drag_divider = None
            self.setCursor(Qt.CrossCursor)
            if moved:
                self.dividerFinished.emit()

    def wheelEvent(self, event):  # noqa: N802
        if self._line_drag is not None or self._drag_group:
            # 拖拽边界/分界线期间锁定视口，禁止缩放/平移造成鼠标坐标漂移
            return
        if not self.peaks and self.pcm is None:
            return
        delta = event.angleDelta().y() or event.angleDelta().x()
        if not delta:
            return
        span = max(300, self.view_end - self.view_start)
        wave = self._wave()
        center = self._ms(event.position().x(), wave.left(), wave.width())
        if event.modifiers() & Qt.ControlModifier:
            factor = 0.82 if delta > 0 else 1.22
            new_span = max(300, int(span * factor))
            self.view_start = int(center - new_span / 2)
            self.view_end = int(center + new_span / 2)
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
        self._invalidate_wave()
        self.update()
        event.accept()


class RealPreview(QWidget):
    """单句高清 Ruby 预览：{\\k} 扫字 + 自动横向滚动居中当前音节。"""

    def __init__(self):
        super().__init__()
        self._groups: list[dict] = []
        self._line_start = 0
        self._pos = 0
        self._total_width = 0.0
        self._scroll = 0.0
        self._scroll_target = 0.0
        self._block_h = 0.0
        self._layout_dirty = True
        self.body_font = QFont("Microsoft YaHei UI")
        self.body_font.setPointSize(20)
        self.body_font.setWeight(QFont.Medium)
        self.ruby_font = QFont("Microsoft YaHei UI")
        self.ruby_font.setPointSize(11)
        self.ruby_font.setWeight(QFont.Normal)
        self.setMinimumHeight(0)
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(16)
        self._scroll_timer.timeout.connect(self._tick_scroll)

    # ------------------------------------------------------------ 数据
    def set_line(self, units: list[dict], start_ms: int,
                 pos_ms: int | None = None) -> None:
        groups: list[dict] = []
        elapsed_cs = 0
        for unit in units or []:
            base = str(unit.get("base", ""))
            furi = str(unit.get("furi", ""))
            dur = max(0, int(unit.get("dur", 0)))
            if base == "#":
                if groups and groups[-1]["kind"] == "ruby" and furi:
                    groups[-1]["parts"].append({"text": furi, "dur": dur,
                                                "start": groups[-1]["dur"]})
                    groups[-1]["dur"] += dur
                elapsed_cs += dur
                continue
            if not base and not furi:
                elapsed_cs += dur
                continue
            if furi:
                groups.append({"kind": "ruby", "base": base,
                               "parts": [{"text": furi, "dur": dur, "start": 0}],
                               "dur": dur, "start": elapsed_cs * 10,
                               "width": 0.0, "x": 0.0})
            else:
                groups.append({"kind": "plain", "text": base, "dur": dur,
                               "start": elapsed_cs * 10,
                               "width": 0.0, "x": 0.0})
            elapsed_cs += dur
        self._groups = groups
        self._line_start = int(start_ms)
        self._pos = int(start_ms if pos_ms is None else pos_ms)
        self._layout_dirty = True
        self._layout()
        self._update_scroll_target(reset=True)
        self.update()

    def set_position(self, pos_ms: int) -> None:
        self._pos = int(pos_ms)
        self._update_scroll_target()
        self.update()

    # ------------------------------------------------------------ 布局
    def _layout(self) -> None:
        from PySide6.QtGui import QFontMetrics
        body_fm = QFontMetrics(self.body_font)
        ruby_fm = QFontMetrics(self.ruby_font)
        self._body_fm = body_fm
        self._ruby_fm = ruby_fm
        self._body_h = max(16, body_fm.height())
        self._ruby_h = max(11, ruby_fm.height())
        self._block_h = self._ruby_h + 5 + self._body_h
        x = 8.0
        for group in self._groups:
            if group["kind"] == "plain":
                group["width"] = float(body_fm.horizontalAdvance(group["text"]))
            else:
                base_w = body_fm.horizontalAdvance(group["base"])
                ruby_w = sum(ruby_fm.horizontalAdvance(p["text"])
                             for p in group["parts"])
                group["width"] = float(max(base_w, ruby_w))
            group["x"] = x
            x += group["width"]
        self._total_width = x + 8.0
        self._layout_dirty = False

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._layout_dirty = True
        self._layout()
        self._update_scroll_target(reset=True)
        self.update()

    def sizeHint(self):  # noqa: N802
        return QSize(max(120, int(self._total_width)), 150)

    # ------------------------------------------------------------ 滚动
    def _viewport(self) -> float:
        return max(80.0, self.width() - 16.0)

    def _update_scroll_target(self, reset: bool = False) -> None:
        if self._layout_dirty:
            self._layout()
        view = self._viewport()
        if self._total_width <= view:
            target = 0.0
        else:
            elapsed = self._pos - self._line_start
            center = 8.0
            if self._groups:
                center = self._groups[-1]["x"] + self._groups[-1]["width"] / 2
                if elapsed <= 0:
                    center = self._groups[0]["x"] + self._groups[0]["width"] / 2
                else:
                    for group in self._groups:
                        g_start = group["start"]
                        if g_start <= elapsed < g_start + max(0, group["dur"]) * 10:
                            center = group["x"] + group["width"] / 2
                            if group["kind"] == "ruby":
                                ruby_w = sum(self._ruby_fm.horizontalAdvance(pt["text"])
                                             for pt in group["parts"])
                                rx = group["x"] + (group["width"] - ruby_w) / 2
                                for part in group["parts"]:
                                    p_start = g_start + part["start"] * 10
                                    pw = self._ruby_fm.horizontalAdvance(part["text"])
                                    if p_start <= elapsed < p_start + max(0, part["dur"]) * 10:
                                        center = rx + pw / 2
                                        break
                                    rx += pw
                            break
            target = center - view / 2
            target = max(0.0, min(target, self._total_width - view))
        self._scroll_target = target
        if reset:
            self._scroll = target
            self._scroll_timer.stop()
        elif abs(self._scroll_target - self._scroll) > 0.4:
            if not self._scroll_timer.isActive():
                self._scroll_timer.start()

    def _tick_scroll(self) -> None:
        diff = self._scroll_target - self._scroll
        if abs(diff) < 0.4:
            self._scroll = self._scroll_target
            self._scroll_timer.stop()
        else:
            self._scroll += diff * 0.25
        self.update()

    # ------------------------------------------------------------ 绘制
    def _sung_color(self) -> QColor:
        return QColor(C["accent"])

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor("#E6E9EF"), 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(rect, 12, 12)
        if not self._groups:
            p.end()
            return
        if self._layout_dirty:
            self._layout()
        body_fm = self._body_fm
        ruby_fm = self._ruby_fm
        view = rect.width() - 8
        content_w = self._total_width
        start_x = rect.left() + (view - content_w) / 2 if content_w <= view else rect.left() + 4 - self._scroll
        top = rect.center().y() - self._block_h / 2
        body_baseline = top + self._ruby_h + 5 + body_fm.ascent()
        ruby_baseline = top + ruby_fm.ascent()
        unsung = QColor("#9CA3AF")
        sung = self._sung_color()
        elapsed = float(self._pos - self._line_start)

        def draw_texts(color: QColor) -> None:
            for group in self._groups:
                x = start_x + group["x"]
                if group["kind"] == "plain":
                    p.setFont(self.body_font)
                    p.setPen(color)
                    p.drawText(QPointF(x, body_baseline), group["text"])
                else:
                    base_w = body_fm.horizontalAdvance(group["base"])
                    base_x = x + (group["width"] - base_w) / 2
                    p.setFont(self.body_font)
                    p.setPen(color)
                    p.drawText(QPointF(base_x, body_baseline), group["base"])
                    ruby_w = sum(ruby_fm.horizontalAdvance(pt["text"])
                                 for pt in group["parts"])
                    rx = x + (group["width"] - ruby_w) / 2
                    p.setFont(self.ruby_font)
                    p.setPen(color)
                    for part in group["parts"]:
                        p.drawText(QPointF(rx, ruby_baseline), part["text"])
                        rx += ruby_fm.horizontalAdvance(part["text"])

        draw_texts(unsung)
        # 已唱部分：逐 group / 逐 rt 音节的扫过宽度
        p.setFont(self.body_font)
        for group in self._groups:
            x = start_x + group["x"]
            g_elapsed = elapsed - group["start"]
            if g_elapsed <= 0:
                continue
            p.save()
            p.setPen(sung)
            if group["kind"] == "plain":
                p.setFont(self.body_font)
                w = group["width"]
                frac = 1.0 if group["dur"] <= 0 else min(1.0, g_elapsed / (group["dur"] * 10))
                p.setClipRect(QRectF(x, top - 4, w * frac + 1, self._block_h + 8))
                p.drawText(QPointF(x, body_baseline), group["text"])
                p.restore()
                continue
            base_w = body_fm.horizontalAdvance(group["base"])
            base_x = x + (group["width"] - base_w) / 2
            frac = 1.0 if group["dur"] <= 0 else min(1.0, g_elapsed / (group["dur"] * 10))
            p.setClipRect(QRectF(base_x, top - 4, base_w * frac + 1, self._block_h + 8))
            p.drawText(QPointF(base_x, body_baseline), group["base"])
            p.setFont(self.ruby_font)
            ruby_w = sum(ruby_fm.horizontalAdvance(pt["text"])
                         for pt in group["parts"])
            rx = x + (group["width"] - ruby_w) / 2
            for part in group["parts"]:
                part_start = g_elapsed - part["start"] * 10
                part_dur = max(0, part["dur"]) * 10
                pw = ruby_fm.horizontalAdvance(part["text"])
                if part_start > 0:
                    pf = 1.0 if part_dur <= 0 else min(1.0, part_start / part_dur)
                    p.setClipRect(QRectF(rx, top - 4, pw * pf + 1, self._ruby_h + 8))
                    p.drawText(QPointF(rx, ruby_baseline), part["text"])
                rx += pw
            p.restore()
        p.end()


class KaraokeHighlighter(QSyntaxHighlighter):
    """当前行完整 k 文本高亮：{\\kX}、注音、|、# 用不同底色/颜色。"""

    def __init__(self, document):
        super().__init__(document)
        # 只用颜色/底色区分，不再整段加粗：CJK 合成粗体会互相挤压，
        # 加上每 6 个字符一个色块，看起来就像「糊成一团」。
        self.fmt_tag = QTextCharFormat()
        self.fmt_tag.setBackground(QColor("#EEF4FF"))
        self.fmt_tag.setForeground(QColor("#1F4FA8"))

        self.fmt_k = QTextCharFormat()
        self.fmt_k.setBackground(QColor("#E9F8ED"))
        self.fmt_k.setForeground(QColor("#157A37"))

        self.fmt_num = QTextCharFormat()
        self.fmt_num.setForeground(QColor("#B45309"))
        self.fmt_num.setFontWeight(QFont.Bold)

        self.fmt_pipe = QTextCharFormat()
        self.fmt_pipe.setForeground(QColor("#D81B60"))

        self.fmt_hash = QTextCharFormat()
        self.fmt_hash.setForeground(QColor("#E65100"))

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        for match in re.finditer(r"\{[^{}]*\}", text):
            start, end = match.span()
            body = match.group(0)
            self.setFormat(start, end - start,
                           self.fmt_k if body.startswith("{\\k") else self.fmt_tag)
            for inner in re.finditer(r"\\k(\d+)", body):
                self.setFormat(start + inner.start(1), len(inner.group(1)),
                               self.fmt_num)
        for match in re.finditer(r"\|", text):
            self.setFormat(match.start(), 1, self.fmt_pipe)
        for match in re.finditer(r"#", text):
            self.setFormat(match.start(), 1, self.fmt_hash)


def tokens_from_units(units: list[dict]) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    for unit in units:
        base = unit.get("base", "")
        furi = unit.get("furi", "")
        if base == "#":
            if tokens:
                tokens[-1] = (tokens[-1][0], tokens[-1][1] + furi)
            continue
        if not base:
            continue
        tokens.append((base, furi))
    return tokens


class TimingPage(QWidget):
    autosaveRequested = Signal(dict)
    notified = Signal(str)
    nextRequested = Signal()
    returnToAutoRequested = Signal()

    def __init__(self):
        super().__init__()
        self.project: dict | None = None
        self.artifact: dict | None = None
        self.page_index = 0
        self.line_index = 0
        self.media: Path | None = None
        self._audio_key: tuple | None = None
        self._audio_token = 0
        self._audio_job: AudioLoadJob | None = None
        self._audio_jobs: list[AudioLoadJob] = []
        self._audio_pending_key: tuple | None = None
        self._audio_media_key: tuple | None = None
        self._pending_refresh: tuple[int, int, int | None, bool] | None = None
        self._table_page = -1
        self._peaks_worker: PeaksWorker | None = None
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._play_end = 0
        # 播放类型：line=整行选区（跟随行结束时间），unit/fixed/to_end 固定范围
        self._play_kind: str | None = None
        self._play_req_start = 0
        self._play_req_end = 0
        # 行模式播放时用于检测「行首是否被改」的基准：从行中间起播（Aegisub
        # Space 从播放头开始）时它仍等于行首，不会把播放位置误判成改起点。
        self._play_follow_start = 0
        self._loop_enabled = False
        self._syncing = False
        self.tapping = False
        self.tap_bounds: list[int] = []
        self.tap_units: list[dict] = []
        self.tap_needed = 0
        self._wave_hover = False
        self._dragging_selection = False
        self._playing = False
        self._boundary_guard = False
        self._boundary_snapshot: dict | None = None
        self.draft_units: list[dict] = []
        self.committed_units: list[dict] = []
        self.selected_unit = -1
        self._anchor_ms = 0
        self._anchor_t = 0.0

        self.player = None
        self.audio_out = None
        self._pcm_sink = None
        self._pcm_feed = None
        self._pcm_stream_ready = False
        self._pcm_stream_rate = 0
        self._pcm_playing = False
        self._last_req_start = 0
        self._last_req_end = 0
        self._pcm_start_ms = 0
        self._pcm_end_ms = 0
        self._pcm_real_end_ms = 0
        self._pcm_base_us = 0
        self._pcm_output_started = False
        self._from_auto = False
        self._manual_anchor_times: dict[str, int] = {}
        if HAS_MEDIA and QApplication.platformName() != "offscreen":
            try:
                self.player = QMediaPlayer(self)
                self.audio_out = QAudioOutput(self)
                self.player.setAudioOutput(self.audio_out)
                self.player.positionChanged.connect(self._on_player_position)
            except Exception:  # noqa: BLE001
                self.player = None
                self.audio_out = None

        self._pos_timer = QTimer(self)
        self._pos_timer.setInterval(16)
        self._pos_timer.timeout.connect(self._on_position)

        # 进 ④ 时先把页面显示出来，表格重填/定位交给下一帧（16ms ≈ 一帧），
        # 保证「点下去页面就出来」，重活不挡切页那一次绘制。
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(16)
        self._refresh_timer.timeout.connect(self._apply_pending_refresh)

        # 后台解码线程 → UI 线程的信号通道。
        self._audio_bridge = _AudioBridge(self)
        self._audio_bridge.done.connect(self._on_audio_loaded)
        self._audio_bridge.failed.connect(self._on_audio_failed)

        self._build_ui()
        self._wire()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 0, 4, 0)
        root.setSpacing(10)

        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(8)
        self.tabs_row = tabs_row
        self.page_tabs: Segmented | None = None
        self.status_label = QLabel("未开始")
        self.status_label.setStyleSheet(f"color:{C['sub']}; font-size:11px;")
        self.btn_back_auto = button("返回自动打轴", "Secondary")
        self.btn_back_auto.setFixedHeight(34)
        self.btn_back_auto.hide()
        self.btn_back_auto.clicked.connect(self._on_return_auto)
        tabs_row.addWidget(self.btn_back_auto)
        tabs_row.addStretch(1)
        self.mode_seg = Segmented(["行模式", "Karaoke"], "Karaoke")
        tabs_row.addWidget(self.status_label)
        tabs_row.addWidget(self.mode_seg)
        root.addLayout(tabs_row)

        # ---------------- 波形
        wave_card = Card()
        wave_card.v.setContentsMargins(16, 8, 16, 8)
        wave_card.v.setSpacing(6)
        wave_row = QHBoxLayout()
        wave_row.setSpacing(6)
        self.wave = RealWaveform()
        wave_row.addWidget(self.wave, 1)

        slider_col = QVBoxLayout()
        slider_col.setSpacing(3)
        slider_row = QHBoxLayout()
        slider_row.setSpacing(2)
        qss = (
            "QSlider { background: transparent; }"
            "QSlider::groove:vertical { width: 3px; background: #DDE2EA;"
            " border-radius: 1px; }"
            "QSlider::sub-page:vertical, QSlider::add-page:vertical"
            " { background: transparent; }"
            "QSlider::handle:vertical { width: 20px; height: 5px;"
            " margin: 0 -9px; background: #3482FF; border-radius: 2px; }"
            "QSlider::handle:vertical:hover { background: #2F6FE0; }")

        def vslider(value: int, tip: str) -> QSlider:
            sl = QSlider(Qt.Vertical)
            sl.setFixedWidth(22)
            sl.setRange(0, 100)
            sl.setValue(value)
            sl.setToolTip(tip)
            sl.setStyleSheet(qss)
            return sl

        self.hzoom = vslider(45, "水平缩放（最大 40×）")
        self.vzoom = vslider(28, "垂直缩放（波形高度）")
        self.volume = vslider(80, "音量")
        # 位置保持原样：左→右 水平缩放、垂直缩放、音量；图标单独画在滑杆上方。
        glyph_row = QHBoxLayout()
        glyph_row.setSpacing(2)
        for kind in ("hzoom", "vzoom", "volume"):
            glyph = SliderGlyph(kind)
            glyph_row.addWidget(glyph)
        slider_col.addLayout(glyph_row)
        for sl in (self.hzoom, self.vzoom, self.volume):
            slider_row.addWidget(sl)
        slider_col.addLayout(slider_row)
        link_row = QHBoxLayout()
        link_row.setSpacing(2)
        link_row.addSpacing(24)
        self.link_button = ToolIconButton("link", "绑定垂直缩放与音量")
        self.link_button.setCheckable(True)
        self.link_button.setFixedSize(48, 22)
        link_row.addWidget(self.link_button)
        link_row.addStretch(1)
        slider_col.addLayout(link_row)
        wave_row.addLayout(slider_col)
        wave_card.v.addLayout(wave_row, 1)

        # 工具栏
        bar = QHBoxLayout()
        bar.setSpacing(4)

        def sep() -> QFrame:
            line = QFrame()
            line.setFixedSize(1, 18)
            line.setStyleSheet("background:#C4CCD8; border:none;")
            return line

        self.btn_scroll_left = ToolIconButton("scroll_left", "波形左移（A）")
        self.btn_scroll_right = ToolIconButton("scroll_right", "波形右移（F）")
        self.btn_play = ToolIconButton("play", "播放/暂停所选（空格 / S）；R 播放整行")
        self.btn_stop = ToolIconButton("stop", "停止")
        bar.addWidget(self.btn_scroll_left)
        bar.addWidget(self.btn_scroll_right)
        bar.addWidget(sep())
        bar.addWidget(self.btn_play)
        bar.addWidget(self.btn_stop)
        self.btn_loop = ToolIconButton("loop", "循环播放当前范围（Ctrl+L）")
        self.btn_loop.setCheckable(True)
        self.btn_loop.toggled.connect(self._toggle_loop)
        bar.addWidget(self.btn_loop)
        for kind, tip in (("q", "播放所选部分之前 500ms（Q）"),
                          ("w", "播放所选部分之后 500ms（W）"),
                          ("e", "播放所选部分开头 500ms（E）"),
                          ("d", "播放所选部分末尾 500ms（D）")):
            btn = ToolIconButton(kind, tip, badge=kind.upper())
            setattr(self, f"btn_{kind}", btn)
            bar.addWidget(btn)
        self.btn_to_end = ToolIconButton("to_end", "播放所选起始到音频结束（T）", badge="T")
        bar.addWidget(self.btn_to_end)
        bar.addWidget(sep())
        self.btn_commit = ToolIconButton("commit", "提交当前行（含切分草稿，Ctrl+Enter）")
        self.btn_auto = ToolIconButton("auto", "时间编辑自动提交（切分草稿用工具条 ✓ 提交）")
        self.btn_auto.setCheckable(True)
        self.btn_auto_next = ToolIconButton("next", "提交后自动转到下一行")
        self.btn_auto_next.setCheckable(True)
        self.btn_auto_scroll = ToolIconButton("scroll", "自动滚动到所选行")
        self.btn_auto_scroll.setCheckable(True)
        self.btn_auto_scroll.setChecked(True)
        self.btn_tap = ToolIconButton("tap", "逐音打点：Ctrl+空格 开始/记录，最后一下收尾")
        self.btn_undo = ToolIconButton("undo", "撤销（Ctrl+Z）")
        self.btn_redo = ToolIconButton("redo", "重做（Ctrl+Y）")
        for w in (self.btn_commit, self.btn_auto, self.btn_auto_next,
                  self.btn_auto_scroll, self.btn_tap, self.btn_undo, self.btn_redo):
            bar.addWidget(w)
        bar.addWidget(sep())
        self.spec_seg = Segmented(["波形", "频谱"], "波形")
        self.spec_seg.setFixedHeight(30)
        self.spec_seg.setToolTip("波形 / STFT 频谱图")
        self.spec_seg.changed.connect(
            lambda text: self.wave.set_spectrum(text == "频谱"))
        bar.addWidget(self.spec_seg)
        bar.addStretch(1)
        bar.addWidget(QLabel("开始"))
        self.start_edit = QLineEdit("0:00:00.00")
        self.end_edit = QLineEdit("0:00:00.00")
        for edit in (self.start_edit, self.end_edit):
            edit.setFixedSize(96, 26)
            edit.setAlignment(Qt.AlignCenter)
            edit.setStyleSheet(
                "QLineEdit { background:#F5F6F8; border:none; border-radius:8px;"
                " font-family:Consolas; font-size:11px; color:#1E2430; }")
        bar.addWidget(self.start_edit)
        arrow = QLabel("→")
        arrow.setStyleSheet("color:#8A94A6; font-size:13px;")
        bar.addWidget(arrow)
        bar.addWidget(self.end_edit)
        self.duration_label = QLabel("时长 0.00s")
        self.duration_label.setStyleSheet(
            "font-family:Consolas; font-size:11.5px; color:#2A2F3A;")
        bar.addSpacing(6)
        bar.addWidget(self.duration_label)
        wave_card.v.addLayout(bar)

        # 切分条
        self.split_container = QWidget()
        split_lay = QHBoxLayout(self.split_container)
        split_lay.setContentsMargins(0, 0, 0, 0)
        split_lay.setSpacing(6)
        self.split_cancel = SplitActionButton("cancel", "撤销本次切分/合并（回到已提交状态）")
        self.split_bar = KaraokeSplitBar([])
        self.split_scroll = QScrollArea()
        self.split_scroll.setWidgetResizable(True)
        self.split_scroll.setFrameShape(QFrame.NoFrame)
        self.split_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.split_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.split_scroll.setFixedHeight(47)
        self.split_scroll.setStyleSheet(
            "QScrollArea { background: transparent; }"
            "QScrollBar:horizontal { height:5px; background:transparent; margin:0; }"
            "QScrollBar::handle:horizontal { background:#B9C8DE;"
            " min-width:28px; border-radius:2px; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal"
            " { width:0; }"
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal"
            " { background:transparent; }")
        sch = self.split_scroll.horizontalScrollBar()
        sch.setStyleSheet(
            "QScrollBar { height:5px; background:transparent; margin:0; }"
            "QScrollBar::handle:horizontal { background:#B9C8DE;"
            " min-width:28px; border-radius:2px; }"
            "QScrollBar::handle:horizontal:hover { background:#8FA8CC; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal"
            " { width:0; }"
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal"
            " { background:transparent; }")
        self.split_scroll.setWidget(self.split_bar)
        split_lay.addWidget(self.split_cancel, 0, Qt.AlignTop)
        split_lay.addWidget(self.split_scroll, 1)
        wave_card.v.addWidget(self.split_container)
        root.addWidget(wave_card, 5)

        # ---------------- 行列表 + 当前行 + 预览
        lower = QHBoxLayout()
        lower.setSpacing(8)
        list_card = Card()
        list_card.v.setContentsMargins(16, 10, 16, 12)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["#", "开始", "结束", "文本"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setFrameShape(QFrame.NoFrame)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.horizontalHeader().setSectionsClickable(False)
        self.table.setStyleSheet(
            "QTableWidget { background: transparent; border: none;"
            " alternate-background-color: #F7F8FA; font-size: 11.5px; }"
            "QHeaderView::section { background: transparent; border: none;"
            " border-bottom: 1px solid #EDEFF3; color: #8A909B;"
            " font-size: 10.5px; padding: 3px 5px; }"
            "QTableWidget::item { padding: 1px 5px; border: none; }"
            "QTableWidget::item:selected { background: #E6F0FF; color: #1E2430; }")
        for col in range(4):
            item = self.table.horizontalHeaderItem(col)
            if item is not None:
                item.setTextAlignment(Qt.AlignCenter)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        for col in range(3):
            self.table.horizontalHeader().setSectionResizeMode(
                col, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setMinimumSectionSize(34)
        self.table.setMinimumHeight(150)
        list_card.v.addWidget(self.table)
        lower.addWidget(list_card, 6)

        right_widget = QWidget()
        right_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        right_col = QVBoxLayout(right_widget)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(8)
        line_card = Card()
        line_card.v.setContentsMargins(10, 10, 10, 10)
        self.line_edit = QPlainTextEdit("")
        self.line_edit.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.line_edit.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.line_edit.setMinimumHeight(96)
        self.line_edit.document().setDocumentMargin(5)
        self.highlighter = KaraokeHighlighter(self.line_edit.document())
        self.line_edit.setStyleSheet(
            "QPlainTextEdit { background:#FFFFFF; border:1px solid #E6E9EF;"
            " border-radius:10px; padding:8px 10px; font-size:13px;"
            " line-height:150%; color:#1E2430; }")
        line_card.v.addWidget(self.line_edit)
        right_col.addWidget(line_card, 1)

        preview_card = Card()
        preview_card.setFixedHeight(174)
        preview_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        preview_card.v.setContentsMargins(10, 10, 10, 10)
        preview_card.v.setSpacing(0)
        self.preview = RealPreview()
        self.preview.setMinimumHeight(0)
        self.preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        preview_card.v.addWidget(self.preview, 1)
        right_col.addWidget(preview_card, 0)
        lower.addWidget(right_widget, 4)
        root.addLayout(lower, 5)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.status_hint = QLabel("")
        self.status_hint.setStyleSheet(f"color:{C['sub']}; font-size:11px;")
        bottom.addWidget(self.status_hint)
        bottom.addStretch(1)
        self.btn_next = button("下一步：应用模板", "Primary")
        bottom.addWidget(self.btn_next)
        root.addLayout(bottom)

    # ------------------------------------------------------------------ 接线
    def _wire(self) -> None:
        self.mode_seg.changed.connect(self._on_mode_changed)
        self.table.itemSelectionChanged.connect(self._on_table_selection)
        self.btn_play.clicked.connect(self._toggle_play)
        self.btn_stop.clicked.connect(self._stop)
        self.btn_scroll_left.clicked.connect(lambda: self._pan_view(-1))
        self.btn_scroll_right.clicked.connect(lambda: self._pan_view(1))
        self.wave.hoverChanged.connect(self._on_wave_hover)
        self.wave.lineStartPicked.connect(self._on_line_start_picked)
        self.wave.lineEndPicked.connect(self._on_line_end_picked)
        self.wave.unitSelected.connect(self._on_unit_selected)
        self.wave.unitPlayRequested.connect(self._play_unit)
        self.wave.unitPlaySlowRequested.connect(self._play_unit_slow)
        self.wave.dividerDraft.connect(self._on_divider_draft)
        self.wave.dividerFinished.connect(self._on_divider_finished)
        self.wave.lineBoundaryDragStarted.connect(self._on_line_boundary_started)
        self.wave.lineBoundaryDragged.connect(self._on_line_boundary_dragged)
        self.wave.lineBoundaryCommitted.connect(self._on_line_boundary_committed)
        self.btn_to_end.clicked.connect(self._play_to_end)
        self.btn_commit.clicked.connect(lambda: self._commit(manual=True))
        self.btn_auto_next.toggled.connect(lambda _v: None)
        # 自动滚动只在行列表切换选中行时生效；开关本身不立刻移动视口
        self.btn_auto_scroll.toggled.connect(lambda _on: None)
        self.btn_tap.clicked.connect(self._tap_action)
        self.btn_undo.clicked.connect(self._undo_line)
        self.btn_redo.clicked.connect(self._redo_line)
        self.btn_q.clicked.connect(self._play_q)
        self.btn_w.clicked.connect(self._play_w)
        self.btn_e.clicked.connect(self._play_e)
        self.btn_d.clicked.connect(self._play_d)
        self.start_edit.editingFinished.connect(self._on_time_edited)
        self.end_edit.editingFinished.connect(self._on_time_edited)
        self.hzoom.valueChanged.connect(self._on_hzoom)
        self.vzoom.valueChanged.connect(self._on_vzoom)
        self.volume.valueChanged.connect(self._on_volume)
        self.link_button.toggled.connect(self._link_sliders)
        self.split_bar.edited.connect(self._on_split_edited)
        self.split_cancel.clicked.connect(self._cancel_draft)
        self.wave.clicked.connect(self._on_wave_click)
        self.btn_next.clicked.connect(self._on_next)
        self.line_edit.textChanged.connect(self._on_line_text)
        self._line_timer = QTimer(self)
        self._line_timer.setSingleShot(True)
        self._line_timer.setInterval(500)
        self._line_timer.timeout.connect(self._commit_full_text)

        for key, fn in (("Ctrl+Space", self._tap_action),
                        ("Ctrl+P", self._toggle_play),
                        ("Ctrl+L", self._toggle_loop),
                        ("Ctrl+Enter", lambda: self._commit(manual=True)),
                        ("Ctrl+Z", self._undo_line),
                        ("Ctrl+Y", self._redo_line)):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(fn)

    # ------------------------------------------------------------------ 数据
    def set_project(self, project: dict | None, reload: bool = False) -> None:
        if not project:
            return
        if not reload and self.project is project and self.artifact is not None:
            return
        self._stop()
        self.project = project
        artifact = alignment.build(project)
        same = self.artifact is not None and artifact == self.artifact
        self.artifact = artifact
        self.page_index = 0
        self.line_index = 0
        self._undo.clear()
        self._redo.clear()
        self._setup_audio(project)
        self._rebuild_tabs()
        # 页面先切出来：表格重填和定位放到下一帧再做，
        # PCM/波形本身由后台线程补（见 _setup_audio）。
        if not same:
            self.table.clearContents()
            self.table.setRowCount(0)
            self._table_page = -1
        self._pending_refresh = (0, 0, None, same)
        self._refresh_timer.start()
        self.set_status(project.get("stages", {}).get("align", {}).get("status", "pending"))

    def _apply_pending_refresh(self) -> None:
        """下一帧再填表/定位：点「手动补时轴」时 ④ 页面先出来，不卡这一帧。"""
        pending = self._pending_refresh
        if pending is None:
            return
        if not self.isVisible():
            return          # 还停在别的步骤，等真正切到 ④ 再填充
        self._pending_refresh = None
        page_index, line_index, unit_index, reuse = pending
        pages = (self.artifact or {}).get("pages") or []
        if not pages:
            return
        page_index = max(0, min(int(page_index), len(pages) - 1))
        self.page_index = page_index
        if self.page_tabs is not None:
            name = pages[page_index].get("name") or f"页{page_index + 1}"
            for btn in self.page_tabs.group.buttons():
                btn.setChecked(btn.text() == name)
        lines = pages[page_index].get("lines") or []
        # 工程没变、当前表里就是这一页：只改选中行，不重填 84 行表格。
        if not (reuse and self._table_page == page_index
                and self.table.rowCount() == len(lines)):
            self._fill_table()
        if lines:
            line_index = max(0, min(int(line_index), len(lines) - 1))
            self.table.selectRow(line_index)
            self._select_line(line_index)
            item = self.table.item(line_index, 0)
            if item is not None:
                self.table.scrollToItem(item,
                                        QAbstractItemView.PositionAtCenter)
        if unit_index is not None:
            self._reveal_unit(int(unit_index))
        self._update_wave_view()

    def set_saved(self, stamp: str) -> None:
        self.saved_stamp = stamp

    def set_status(self, status: str | None) -> None:
        text = {"done": "已完成", "running": "进行中", "stale": "上游已变",
                "draft": "自动对齐草稿 · 待校对", "failed": "失败",
                "pending": "未开始"}.get(status or "", "未开始")
        self.status_label.setText(text)

    def current_page(self) -> dict | None:
        if not self.artifact:
            return None
        pages = self.artifact.get("pages") or []
        if not pages:
            return None
        self.page_index = max(0, min(self.page_index, len(pages) - 1))
        return pages[self.page_index]

    def current_line(self) -> dict | None:
        page = self.current_page()
        if not page or not page.get("lines"):
            return None
        self.line_index = max(0, min(self.line_index, len(page["lines"]) - 1))
        return page["lines"][self.line_index]

    def _setup_audio(self, project: dict) -> None:
        """异步准备 ④ 的 PCM/波形：内存命中立刻用，否则丢后台线程。

        进 ④ 的点击不再等解码；先让页面出来，波形区域显示「正在加载波形…」，
        后台线程算完再通过信号补进来（见 _on_audio_loaded）。
        """
        self._stop_pcm()
        self.media = audio.project_media(project)
        if self.player is not None:
            self.player.stop()
        if self.audio_out is not None:
            self.audio_out.setVolume(self.volume.value() / 100.0)
        media_key = None
        if self.media is not None:
            try:
                stat = self.media.stat()
                media_key = (str(self.media), int(stat.st_size),
                             int(stat.st_mtime))
            except OSError:
                media_key = None

        # 热加载：同一工程的 PCM/波形金字塔还在内存里，直接复用（约 1ms）。
        if (media_key is not None and media_key == self._audio_key
                and self.wave.pcm is not None):
            self._audio_token += 1          # 作废还在跑的旧任务
            self._audio_pending_key = None
            self._audio_media_key = None
            self.wave.set_loading("")
            cached = audio.load_cache(project)
            self.wave.set_peaks(cached if cached else {})
            self._set_player_source()
            if self._pcm_available():
                self._ensure_pcm_stream()
            return

        self._audio_key = None
        if self.media is None or media_key is None:
            self._audio_token += 1
            self._audio_pending_key = None
            self._audio_media_key = None
            self.wave.set_loading("")
            self.wave.set_peaks({})
            self.wave.set_pcm(None, 48000)
            self._shutdown_pcm_stream()
            self.status_hint.setText("未找到工程音频/视频")
            if self.player is not None:
                self.player.setSource(QUrl())
            return

        # 同一个媒体已经在后台加载（还没把结果交回 UI 线程）：等它，不重复解码。
        if (self._audio_job is not None
                and self._audio_pending_key == media_key):
            self.wave.set_loading("正在加载波形…")
        else:
            self._audio_token += 1
            self._audio_media_key = media_key
            self._audio_pending_key = media_key
            self.wave.set_peaks({})
            self.wave.set_pcm(None, 48000)
            self.wave.set_loading("正在加载波形…")
            self._shutdown_pcm_stream()
            self.status_hint.setText("波形加载中…")
            self._start_audio_job(project, self._audio_token)
        self._set_player_source()

    def _set_player_source(self) -> None:
        if self.player is not None and self.media is not None:
            self.player.setSource(QUrl.fromLocalFile(str(self.media)))

    def _start_audio_job(self, project: dict, token: int) -> None:
        media = self.media
        if media is None:
            return
        job = AudioLoadJob(token, str(project.get("id") or ""), media,
                           self._audio_bridge)
        self._audio_job = job
        self._audio_jobs.append(job)
        job.start()

    def _retire_audio_job(self, token: int) -> None:
        """任务结束（成功/失败）后把线程对象从列表里摘掉，避免泄漏。"""
        self._audio_jobs = [j for j in self._audio_jobs if j.token != token]
        if self._audio_job is not None and self._audio_job.token == token:
            self._audio_job = None

    def _on_audio_loaded(self, token: int, pcm, rate: int, pyramid) -> None:
        self._retire_audio_job(token)
        if token != self._audio_token:
            return                      # 已经切到别的工程/媒体，丢弃结果
        self._audio_key = self._audio_media_key
        self._audio_pending_key = None
        self._audio_media_key = None
        self.wave.set_loading("")
        self.wave.set_pcm(pcm, int(rate or 48000), pyramid=pyramid)
        if (self._pcm_stream_ready
                and self._pcm_stream_rate != int(rate or 48000)):
            self._shutdown_pcm_stream()
        if self._pcm_available():
            self._ensure_pcm_stream()
        self.status_hint.setText(
            f"波形 {len(pcm) / max(1, int(rate or 48000)):.1f}s")
        self._update_wave_view()
        self.wave.update()

    def _on_audio_failed(self, token: int, err: str) -> None:
        self._retire_audio_job(token)
        if token != self._audio_token:
            return
        self._audio_pending_key = None
        self._audio_media_key = None
        self.wave.set_loading("")
        self.wave.set_peaks({})
        self.status_hint.setText("波形加载失败")
        self.notified.emit(f"PCM 解码失败：{err}")

    def _on_peaks(self, data: dict) -> None:
        self.wave.set_peaks(data)
        self._update_wave_view()
        self.status_hint.setText(f"波形 {data.get('duration_ms', 0) / 1000:.1f}s")

    def _on_peaks_failed(self, err: str) -> None:
        self.wave.set_peaks({})
        self.notified.emit(f"波形提取失败：{err}")
        self.status_hint.setText("波形提取失败")

    # ------------------------------------------------------------------ 页面/行
    def _rebuild_tabs(self) -> None:
        if self.page_tabs is not None:
            self.tabs_row.removeWidget(self.page_tabs)
            # 先隐藏/摘出父级再 deleteLater，避免删除事件处理前旧页签还画在界面上
            self.page_tabs.hide()
            self.page_tabs.setParent(None)
            self.page_tabs.deleteLater()
            self.page_tabs = None
        pages = (self.artifact or {}).get("pages") or []
        names = [p.get("name") or f"页{i + 1}" for i, p in enumerate(pages)] or ["主词"]
        self.page_tabs = Segmented(names, names[0])
        self.page_tabs.changed.connect(self._on_page_changed)
        self.tabs_row.insertWidget(0, self.page_tabs)

    def _on_page_changed(self, name: str) -> None:
        pages = (self.artifact or {}).get("pages") or []
        for i, page in enumerate(pages):
            if (page.get("name") or f"页{i + 1}") == name:
                self.page_index = i
                break
        # 用户手动切页：取消还没执行的延迟刷新，立即按新页填表。
        self._pending_refresh = None
        self._refresh_timer.stop()
        self._load_page(self.page_index)

    def _load_page(self, index: int) -> None:
        self.page_index = index
        self._fill_table()
        if self.table.rowCount():
            self.table.selectRow(0)
            self._select_line(0)

    def reveal_line(self, page_index: int, line_index: int,
                    unit_index: int | None = None) -> None:
        """从 ⑤ 字幕行/③ 问题音节跳转：切页、选行，可额外选中某个音。"""
        pages = (self.artifact or {}).get("pages") or []
        if not pages:
            return
        page_index = max(0, min(int(page_index), len(pages) - 1))
        if self.page_tabs is not None:
            name = pages[page_index].get("name") or f"页{page_index + 1}"
            for btn in self.page_tabs.group.buttons():
                btn.setChecked(btn.text() == name)
        if unit_index is not None and self.mode_seg is not None:
            for btn in self.mode_seg.group.buttons():
                if btn.text() == "Karaoke":
                    btn.setChecked(True)
                    break
            self.split_container.setVisible(True)
            self.wave.karaoke_mode = True
            self.wave.mode = "karaoke"
        lines = (pages[page_index].get("lines") or [])
        # 刚 set_project 还没填表：先记下目标，等下一帧统一填表 + 定位。
        if self._pending_refresh is not None:
            self._pending_refresh = (page_index, int(line_index), unit_index,
                                    self._pending_refresh[3])
            return
        # 从 ③「手动补时轴」/⑤ 双击进来前，show_step 已经按当前工程重建过
        # 表格；目标页相同时不必再整页重填（84 行 × 4 格约 40ms）。
        if self.page_index != page_index or self.table.rowCount() != len(lines):
            self._load_page(page_index)
        if lines:
            line_index = max(0, min(int(line_index), len(lines) - 1))
            self.table.selectRow(line_index)
            self._select_line(line_index)
            item = self.table.item(line_index, 0)
            if item is not None:
                self.table.scrollToItem(item,
                                        QAbstractItemView.PositionAtCenter)
        if unit_index is not None:
            self._reveal_unit(int(unit_index))
        self._update_wave_view()

    def show_line_mode(self, page_index: int, line_index: int) -> None:
        """从③「手动补时轴」进入：行模式 + 定位到指定行。"""
        for btn in self.mode_seg.group.buttons():
            if btn.text() == "行模式":
                btn.setChecked(True)
                break
        self._on_mode_changed("行模式")
        self._from_auto = True
        self._manual_anchor_times = {}
        self.btn_back_auto.show()
        self.reveal_line(page_index, line_index)

    def show_return_to_auto(self, visible: bool) -> None:
        self.btn_back_auto.setVisible(bool(visible))
        if not visible:
            self._from_auto = False

    def manual_anchor_times(self) -> dict[str, int]:
        """手动补时轴的行时间（作为 ③ 的 LRC 软锚点）。

        除了显式 commit 过的行，当前页里已经有真实行时间的也一并算作锚点：
        这样之前手打过、或从上一轮结果里保留下来的时间不会丢。
        """
        out = dict(self._manual_anchor_times)
        page = self.current_page()
        if self._from_auto and page:
            for i, line in enumerate(page.get("lines") or []):
                try:
                    start = int(line.get("start", 0) or 0)
                    end = int(line.get("end", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if end > start and (start, end) != (0, 5000):
                    out.setdefault(f"{self.page_index}:{i}", start)
        return out

    def _on_return_auto(self) -> None:
        self._commit(manual=True)
        self.btn_back_auto.hide()
        self.returnToAutoRequested.emit()

    def _reveal_unit(self, unit_index: int) -> None:
        intervals = self.wave._unit_intervals()
        if not (0 <= unit_index < len(intervals)):
            return
        start, end = intervals[unit_index]
        self.selected_unit = unit_index
        self.wave.selected_unit = unit_index
        self.wave.show_playhead = True
        self.wave.set_playhead(start)
        self._anchor_ms = start
        try:
            self.preview.set_position(start)
        except Exception:  # noqa: BLE001
            pass
        self.status_hint.setText(
            f"第 {self.line_index + 1} 行 · 第 {unit_index + 1} 音 "
            f"{format_time(start)} – {format_time(end)}")
        self._update_wave_view()
        self.wave.update()

    def _fill_table(self) -> None:
        page = self.current_page()
        lines = page.get("lines") if page else []
        self._syncing = True
        # 每行 4 个单元格逐个刷新时，QTableWidget 会触发大量局部重绘；
        # 关掉更新再一次性打开，进 ④ 页面少 30ms 左右的卡顿。
        self.table.setUpdatesEnabled(False)
        try:
            self.table.clearContents()
            self.table.setRowCount(len(lines or []))
            for i, line in enumerate(lines or []):
                values = (str(i + 1), format_time(line["start"]),
                          format_time(line["end"]), line.get("plain", ""))
                for col, value in enumerate(values):
                    cell = QTableWidgetItem(str(value))
                    if col < 3:
                        cell.setTextAlignment(Qt.AlignCenter)
                    self.table.setItem(i, col, cell)
        finally:
            self.table.setUpdatesEnabled(True)
            self._syncing = False
            self._table_page = self.page_index

    def _on_table_selection(self) -> None:
        if self._syncing:
            return
        rows = self.table.selectionModel().selectedRows()
        if rows:
            self._select_line(rows[0].row())

    def _refresh_preview(self) -> None:
        line = self.current_line()
        if not line:
            return
        units = self.draft_units if self.draft_units else line.get("units", [])
        self.preview.set_line(units, int(line.get("start", 0)),
                              int(self.wave.playhead))

    def _select_line(self, index: int) -> None:
        if self.tapping:
            self.tapping = False
            self.tap_bounds = []
            self._pos_timer.stop()
            if self.player is not None:
                self.player.pause()
        page = self.current_page()
        if not page or not page.get("lines"):
            return
        prev_index = self.line_index
        target = max(0, min(index, len(page["lines"]) - 1))
        # 手动打轴：从上一行往下走时，下一行还没打轴就自动接在上一行结尾后 2 秒。
        if self._from_auto and target == prev_index + 1:
            self._chain_untimed_line(page, target)
        if self._playing:
            self._playing = False
            self._pos_timer.stop()
            if self.player is not None:
                self.player.pause()
        self.line_index = target
        line = page["lines"][self.line_index]
        prev_line = (page["lines"][self.line_index - 1]
                     if self.line_index > 0 else None)
        next_line = (page["lines"][self.line_index + 1]
                     if self.line_index + 1 < len(page["lines"]) else None)
        other_ranges = [
            (int(other.get("start", 0)), int(other.get("end", 0)))
            for pos, other in enumerate(page["lines"]) if pos != self.line_index
        ]
        self.wave.set_line_context(prev_line, next_line, other_ranges)
        self._syncing = True
        self.start_edit.setText(format_time(line["start"]))
        self.end_edit.setText(format_time(line["end"]))
        self.duration_label.setText(f"时长 {(line['end'] - line['start']) / 1000:.2f}s")
        self._syncing = False
        self._refresh_k_text(reset_cursor=True)
        self._sync_row(self.line_index)
        self.committed_units = copy.deepcopy(line.get("units", []))
        self.draft_units = copy.deepcopy(self.committed_units)
        self.selected_unit = -1
        self.wave.selected_unit = -1
        self.wave.show_playhead = False
        checked = self.mode_seg.group.checkedButton() if self.mode_seg else None
        self.wave.mode = "karaoke" if (checked is not None and checked.text() == "Karaoke") else "line"
        self.split_bar.segments = [alignment.unit_segment(u) for u in self.draft_units]
        self.split_bar.committed = list(self.split_bar.segments)
        self.split_bar.set_durations([int(u.get("dur", 1)) for u in self.draft_units])
        self.split_bar.updateGeometry()
        self.split_bar.update()
        self._playing = False
        self._anchor_ms = int(line["start"])
        self._pos_timer.stop()
        self._pause_pcm()
        if self.player is not None:
            self.player.pause()
        self.wave.playhead = line["start"]
        self._refresh_preview()
        if self.btn_auto_scroll.isChecked() and not self._boundary_guard:
            self._update_wave_view()
        else:
            self.wave.set_timing(self.wave.view_start, self.wave.view_end,
                                 line["start"], line["end"],
                                 self.draft_units, self.wave.playhead)
        self.status_hint.setText(
            f"第 {self.line_index + 1} 行 / 共 {len(page['lines'])} 行 · "
            f"{len(line.get('units', []))} 音")

    # ------------------------------------------------------------ 手动打轴衔接
    @staticmethod
    def _line_is_untimed(line: dict) -> bool:
        """还没打轴的行：仍是 0:00.00–0:05.00 默认值（或时间反向）。"""
        try:
            start = int(line.get("start", 0))
            end = int(line.get("end", 0))
        except (TypeError, ValueError):
            return True
        return end <= start or (start == 0 and end == 5000)

    def _manual_timed(self, index: int) -> bool:
        """这一行是否已经有（手动）时间：本会话提交/工程锚点/非默认时间。"""
        page = self.current_page()
        lines = (page or {}).get("lines") or []
        if not (0 <= index < len(lines)):
            return False
        key = f"{self.page_index}:{index}"
        if key in self._manual_anchor_times:
            return True
        if key in ((self.project or {}).get("manual_anchors") or {}):
            return True
        return not self._line_is_untimed(lines[index])

    def _chain_untimed_line(self, page: dict, index: int) -> bool:
        """顺序手打：下一行还没打轴时，起点接在上一行结尾，默认 2 秒。"""
        if not self._from_auto or index <= 0:
            return False
        lines = page.get("lines") or []
        if not (0 <= index < len(lines)):
            return False
        if self._manual_timed(index) or not self._manual_timed(index - 1):
            return False
        start = int(lines[index - 1].get("end", 0) or 0)
        if start <= 0:
            return False
        end = start + 2000
        total = int(self.wave.duration_ms or 0)
        if total > 0:
            end = min(end, total)
            if end <= start + 100:
                return False
        line = lines[index]
        units = line.get("units") or []
        if not units:
            from core import timing as _timing  # noqa: PLC0415
            units = _timing.line_to_units(line.get("text") or "")
        if not units:
            return False
        alignment.apply_durations(units, start, end)
        line["units"] = units
        line["start"], line["end"] = start, end
        alignment.refresh_plain(line)
        return True

    def _update_wave_view(self) -> None:
        if self._boundary_guard:
            # 拖拽行首/行尾或静默提交期间，绝不重新居中/移动视口
            return
        line = self.current_line()
        if not line:
            return
        start, end = int(line["start"]), int(line["end"])
        duration = max(200, end - start)
        hz = min(1.0, max(0.0, self.hzoom.value() / 100.0))
        max_span = duration * 3 + 1000
        min_span = max(40, duration / 40.0)
        view_span = min_span + (max_span - min_span) * ((1.0 - hz) ** 2)
        center = (start + end) / 2.0
        view_start = int(center - view_span / 2)
        view_end = int(center + view_span / 2)
        if view_start < 0:
            view_end -= view_start
            view_start = 0
        if self.wave.duration_ms > 0 and view_end > self.wave.duration_ms:
            shift = view_end - self.wave.duration_ms
            view_start = max(0, view_start - shift)
            view_end = self.wave.duration_ms
        self.wave.gain = 0.2 + self.vzoom.value() / 100.0 * 1.5
        units = self.draft_units or line.get("units", [])
        self.wave.set_timing(view_start, view_end, start, end,
                             units, self.wave.playhead)

    def _on_hzoom(self, value: int) -> None:
        if self._boundary_guard:
            return
        line = self.current_line()
        if not line:
            self._update_wave_view()
            return
        start, end = int(line["start"]), int(line["end"])
        duration = max(200, end - start)
        hz = min(1.0, max(0.0, value / 100.0))
        max_span = duration * 3 + 1000
        min_span = max(40, duration / 40.0)
        view_span = min_span + (max_span - min_span) * ((1.0 - hz) ** 2)
        anchor = None
        if self.wave.mode == "karaoke" and self.selected_unit >= 0:
            intervals = self.wave._unit_intervals()
            if 0 <= self.selected_unit < len(intervals):
                s_ms, e_ms = intervals[self.selected_unit]
                anchor = (s_ms + e_ms) / 2.0
        if anchor is None:
            anchor = (self.wave.view_start + self.wave.view_end) / 2.0
        view_start = int(anchor - view_span / 2)
        view_end = int(anchor + view_span / 2)
        if view_start < 0:
            view_end -= view_start
            view_start = 0
        if self.wave.duration_ms > 0 and view_end > self.wave.duration_ms:
            shift = view_end - self.wave.duration_ms
            view_start = max(0, view_start - shift)
            view_end = self.wave.duration_ms
        self.wave.gain = 0.2 + value / 100.0 * 1.5
        units = self.draft_units or line.get("units", [])
        self.wave.set_timing(view_start, view_end, start, end,
                             units, self.wave.playhead)

    # ------------------------------------------------------------------ 编辑
    def _current_times(self) -> tuple[int, int] | None:
        try:
            start = parse_time(self.start_edit.text())
            end = parse_time(self.end_edit.text())
        except ValueError:
            self.notified.emit("时间格式应为 0:00:00.00")
            return None
        if end <= start:
            end = start + 100
        return start, end

    def _on_time_edited(self) -> None:
        if self._syncing:
            return
        if self.btn_auto.isChecked():
            self._commit()

    def _nudge(self, delta: int, which: str) -> None:
        times = self._current_times()
        if not times:
            return
        start, end = times
        if which == "start":
            start = max(0, start + delta)
            if start >= end:
                end = start + 100
        else:
            end = max(start + 100, end + delta)
        self._syncing = True
        self.start_edit.setText(format_time(start))
        self.end_edit.setText(format_time(end))
        self.duration_label.setText(f"时长 {(end - start) / 1000:.2f}s")
        self._syncing = False
        self.wave.set_timing(self.wave.view_start, self.wave.view_end,
                             start, end, self.current_line().get("units", [])
                             if self.current_line() else [], self.wave.playhead)
        if self.btn_auto.isChecked():
            self._commit()

    def _snapshot(self) -> None:
        page = self.current_page()
        if page:
            self._undo.append(copy.deepcopy(page))
            if len(self._undo) > 60:
                self._undo.pop(0)
            self._redo.clear()

    def _undo_line(self) -> None:
        if not self._undo:
            return
        page = self.current_page()
        if not page:
            return
        self._redo.append(copy.deepcopy(page))
        restored = self._undo.pop()
        page.clear()
        page.update(restored)
        self._after_page_restore()

    def _redo_line(self) -> None:
        if not self._redo:
            return
        page = self.current_page()
        if not page:
            return
        self._undo.append(copy.deepcopy(page))
        restored = self._redo.pop()
        page.clear()
        page.update(restored)
        self._after_page_restore()

    def _after_page_restore(self) -> None:
        self._fill_table()
        self.table.selectRow(self.line_index)
        self._select_line(self.line_index)
        self._emit_autosave()

    def _commit(self, manual: bool = False, silent: bool = False) -> None:
        line = self.current_line()
        times = self._current_times()
        if not line or not times:
            return
        self._snapshot()
        start, end = times
        line["start"], line["end"] = start, end
        if self._from_auto:
            self._manual_anchor_times[f"{self.page_index}:{self.line_index}"] = int(start)
        units = and_draft = copy.deepcopy(self.draft_units or line.get("units", []))
        total_cs = max(len(units), (end - start) // 10)
        if units:
            alignment.scale_durations(units, total_cs)
            line["end"] = start + total_cs * 10
        line["units"] = units
        alignment.refresh_plain(line)
        self.draft_units = copy.deepcopy(units)
        self.committed_units = copy.deepcopy(units)
        self.split_bar.segments = [alignment.unit_segment(u) for u in units]
        self.split_bar.committed = list(self.split_bar.segments)
        self.split_bar.set_durations([int(u.get("dur", 1)) for u in units])
        self.split_bar.updateGeometry()
        self.split_bar.update()
        self._syncing = True
        self.end_edit.setText(format_time(line["end"]))
        self.duration_label.setText(
            f"时长 {(line['end'] - line['start']) / 1000:.2f}s")
        self._syncing = False
        self._sync_row(self.line_index)
        self._refresh_preview()
        self.wave.set_timing(self.wave.view_start, self.wave.view_end,
                             line["start"], line["end"], units,
                             self.wave.playhead)
        self._emit_autosave()
        self._refresh_k_text()
        k_text = "/".join(str(int(u.get("dur", 1))) for u in units)
        self.status_hint.setText(
            "已静默提交" if silent else f"已提交 · k={k_text}")
        if not silent:
            self.notified.emit(f"第 {self.line_index + 1} 行已提交")
        # 播放中改时间后提交：起点/终点立即跟随（自动下一行前先同步）
        self._follow_line_playback()
        # 只有用户主动提交（工具条 ✓ / G / Enter / Ctrl+Enter）才允许自动跳行
        if manual and self.btn_auto_next.isChecked():
            self._move_line(1)

    def _commit_full_text(self) -> None:
        if self._syncing:
            return
        line = self.current_line()
        if not line:
            return
        text = self.line_edit.toPlainText().strip()
        if not text:
            return
        times = self._current_times() or (int(line["start"]), int(line["end"]))
        units = alignment.parse_karaoke_text(text)
        if units:
            total_cs = sum(int(u.get("dur", 0)) for u in units)
            start = times[0]
            end = start + max(10, total_cs) * 10
            line["units"] = units
            line["start"], line["end"] = start, end
            line["text"] = text
            alignment.refresh_plain(line)
        else:
            from core import timing
            units = timing.line_to_units(text)
            if not units:
                return
            line["units"] = units
            line["start"], line["end"] = times
            alignment.apply_durations(units, *times)
            line["text"] = text
            alignment.refresh_plain(line)
        self._syncing = True
        self.start_edit.setText(format_time(line["start"]))
        self.end_edit.setText(format_time(line["end"]))
        self.duration_label.setText(
            f"时长 {(line['end'] - line['start']) / 1000:.2f}s")
        self._syncing = False
        self.draft_units = copy.deepcopy(line["units"])
        self.committed_units = copy.deepcopy(line["units"])
        self.split_bar.segments = [alignment.unit_segment(u) for u in line["units"]]
        self.split_bar.committed = list(self.split_bar.segments)
        self.split_bar.set_durations([int(u.get("dur", 1)) for u in line["units"]])
        self.split_bar.updateGeometry()
        self.split_bar.update()
        self._refresh_preview()
        self._sync_row(self.line_index)
        self.wave.set_timing(self.wave.view_start, self.wave.view_end,
                             line["start"], line["end"], self.draft_units,
                             self.wave.playhead)
        self._emit_autosave()
        self._follow_line_playback()

    def _refresh_k_text(self, units: list[dict] | None = None,
                        reset_cursor: bool = False) -> None:
        """重画当前行完整 k 文本：先彻底清空旧文本/旧格式，再整体写入重新高亮。

        setPlainText 会重建文档；再显式 clear + rehighlight，避免频繁更新时
        旧格式残留导致的字符重叠/行距塌陷。
        """
        line = self.current_line()
        if not line:
            return
        if units is not None:
            text = alignment.units_to_karaoke_text(units)
        else:
            text = alignment.line_to_karaoke_text(line)
        pos = 0 if reset_cursor else self.line_edit.textCursor().position()
        self._syncing = True
        self.line_edit.setUpdatesEnabled(False)
        try:
            self.line_edit.setLineWrapMode(QPlainTextEdit.WidgetWidth)
            self.line_edit.clear()
            self.line_edit.document().clear()
            self.line_edit.setPlainText(text)
            new_cursor = self.line_edit.textCursor()
            new_cursor.setPosition(min(pos, len(text)))
            self.line_edit.setTextCursor(new_cursor)
            self.highlighter.rehighlight()
            bar = self.line_edit.verticalScrollBar()
            if reset_cursor:
                bar.setValue(0)
        finally:
            self.line_edit.setUpdatesEnabled(True)
            self._syncing = False

    def _sync_row(self, row: int) -> None:
        page = self.current_page()
        if not page or row >= self.table.rowCount():
            return
        line = page["lines"][row]
        self._syncing = True
        self.table.setItem(row, 1, QTableWidgetItem(format_time(line["start"])))
        self.table.setItem(row, 2, QTableWidgetItem(format_time(line["end"])))
        self.table.setItem(row, 3, QTableWidgetItem(line.get("plain", "")))
        for col in (1, 2):
            item = self.table.item(row, col)
            if item:
                item.setTextAlignment(Qt.AlignCenter)
        self._syncing = False

    def _on_line_text(self) -> None:
        if not self._syncing:
            self._line_timer.start()

    def _cancel_draft(self) -> None:
        line = self.current_line()
        if not line:
            return
        self.draft_units = copy.deepcopy(self.committed_units or line.get("units", []))
        self.wave.units = copy.deepcopy(self.draft_units)
        self.split_bar.segments = [alignment.unit_segment(u) for u in self.draft_units]
        self.split_bar.committed = list(self.split_bar.segments)
        self.split_bar.set_durations([int(u.get("dur", 1)) for u in self.draft_units])
        self.split_bar.updateGeometry()
        self.split_bar.update()
        self.wave.update()
        self._refresh_preview()
        self.status_hint.setText("已取消草稿修改")

    def _on_line_text_edit_done(self) -> None:
        self._commit_full_text()

    def _on_mode_changed(self, label: str) -> None:
        karaoke = label == "Karaoke"
        self.wave.karaoke_mode = karaoke
        self.wave.mode = "karaoke" if karaoke else "line"
        self.wave.selected_unit = -1
        self.selected_unit = -1
        self.split_container.setVisible(karaoke)
        self.wave.update()

    # ------------------------------------------------------------------ 播放
    def _playhead(self) -> int:
        return int(self.wave.playhead)

    def _pcm_available(self) -> bool:
        return (HAS_MEDIA and QAudioSink is not None
                and QApplication.platformName() != "offscreen"
                and self.wave.pcm is not None
                and len(self.wave.pcm) > 8)

    def _ensure_pcm_stream(self) -> bool:
        """打开一次常驻 QAudioSink；之后空闲持续输出零静音。"""
        if not self._pcm_available():
            return False
        rate = int(self.wave.pcm_rate or 48000)
        if self._pcm_stream_ready and self._pcm_sink is not None:
            if self._pcm_stream_rate != rate:
                self._shutdown_pcm_stream()
            else:
                try:
                    if self._pcm_sink.state() == QAudio.State.StoppedState:
                        self._pcm_sink.start(self._pcm_feed)
                except Exception:  # noqa: BLE001
                    return False
                return True
        try:
            fmt = QAudioFormat()
            fmt.setSampleRate(rate)
            fmt.setChannelCount(2)
            fmt.setSampleFormat(QAudioFormat.Int16)
            device = QMediaDevices.defaultAudioOutput()
            if device.isNull() or not device.isFormatSupported(fmt):
                return False
            feed = PcmFeedDevice(rate, self)
            if not feed.open(QIODevice.ReadOnly):
                return False
            sink = QAudioSink(device, fmt, self)
            # 约 85ms。波形平移/缩放/滑杆重绘会在 UI 线程里占用 GIL，
            # 10ms 缓冲太容易 underrun 出爆音；加大后拖动波形仍能连续出声。
            sink.setBufferSize(16384)
            sink.setVolume(self.volume.value() / 100.0)
            sink.start(feed)
            self._pcm_sink = sink
            self._pcm_feed = feed
            self._pcm_stream_ready = True
            self._pcm_stream_rate = rate
            return True
        except Exception:  # noqa: BLE001
            self._pcm_sink = None
            self._pcm_feed = None
            self._pcm_stream_ready = False
            return False

    def _shutdown_pcm_stream(self) -> None:
        if self._pcm_sink is not None:
            try:
                self._pcm_sink.stop()
            except Exception:  # noqa: BLE001
                pass
            self._pcm_sink.deleteLater()
            self._pcm_sink = None
        if self._pcm_feed is not None:
            try:
                self._pcm_feed.close()
            except Exception:  # noqa: BLE001
                pass
            self._pcm_feed.deleteLater()
            self._pcm_feed = None
        self._pcm_stream_ready = False
        self._pcm_stream_rate = 0
        self._pcm_playing = False

    def _flush_pcm_buffer(self) -> None:
        """清掉 QAudioSink 里还没播的旧数据，切流时避免两段声音叠在一起。"""
        if self._pcm_sink is None:
            return
        try:
            self._pcm_sink.reset()
        except Exception:  # noqa: BLE001
            return
        # Qt 的 reset() 会把 sink 停掉；重新挂上常驻流，后续 readData 继续供流
        try:
            if self._pcm_feed is not None and self._pcm_feed.isOpen():
                self._pcm_sink.start(self._pcm_feed)
        except Exception:  # noqa: BLE001
            pass

    def _start_pcm(self, pos: int, end: int) -> bool:
        if not self._ensure_pcm_stream():
            return False
        try:
            rate = int(self.wave.pcm_rate or 48000)
            total = int(self.wave.pcm_duration_ms or self.wave.duration_ms or 0)
            pos = max(0, int(pos))
            real_end = int(end) if end > 0 else total
            if real_end <= pos:
                real_end = pos + 20
            start_frame = int(pos * rate / 1000.0)
            end_frame = int(real_end * rate / 1000.0)
            self._flush_pcm_buffer()
            self._pcm_feed.set_pcm(self.wave.pcm)
            self._pcm_feed.play_range(start_frame, end_frame, fade_ms=4.0)
            self._pcm_start_ms = int(pos)
            self._pcm_end_ms = int(real_end)
            self._pcm_real_end_ms = int(real_end)
            self._pcm_base_us = int(self._pcm_sink.processedUSecs())
            self._pcm_output_started = False
            self._pcm_playing = True
            return True
        except Exception:  # noqa: BLE001
            self._pcm_playing = False
            return False

    def _seek_pcm_playback(self, pos: int, end: int) -> bool:
        """播放中重定位到新起点（点击设起点 / 拖动红线松手）：带 4ms 淡入。"""
        if not self._pcm_playing or self._pcm_sink is None:
            return False
        if self._pcm_feed is None:
            return False
        try:
            rate = int(self.wave.pcm_rate or 48000)
            pos = max(0, int(pos))
            end = max(pos + 20, int(end))
            self._flush_pcm_buffer()
            self._pcm_feed.set_pcm(self.wave.pcm)
            self._pcm_feed.set_end(int(end * rate / 1000.0))
            self._pcm_feed.seek(int(pos * rate / 1000.0), fade_ms=4.0)
            self._pcm_start_ms = pos
            self._pcm_end_ms = end
            self._pcm_real_end_ms = end
            self._pcm_base_us = int(self._pcm_sink.processedUSecs())
            self._pcm_output_started = False
            self._anchor_ms = pos
            self._anchor_t = time.monotonic()
            return True
        except Exception:  # noqa: BLE001
            return False

    def _pause_pcm(self) -> None:
        """用户暂停/切行：立即静音当前试听，但常驻流不关闭。"""
        if self._pcm_playing:
            self._anchor_ms = self._pcm_now()
        if self._pcm_feed is not None:
            self._pcm_feed.clear()
        self._pcm_output_started = False
        self._pcm_playing = False

    def _finish_pcm_natural(self) -> None:
        """自然播完：不 clear、不 stop，让末尾静音把缓冲吐完。"""
        self._pcm_playing = False

    def _stop_pcm(self) -> None:
        if self._pcm_feed is not None:
            self._pcm_feed.clear()
        self._pcm_output_started = False
        self._pcm_playing = False

    def _pcm_now(self) -> int:
        if (self._pcm_sink is None or not self._pcm_playing
                or self._pcm_feed is None):
            return int(self._anchor_ms)
        try:
            if not self._pcm_output_started:
                # 常驻流在空闲时会预缓冲一段静音；等 backend 真正开始
                # 消费本次切片后，再让播放头从切片起点开始走。
                if self._pcm_feed.consumed() <= 0:
                    return int(self._pcm_start_ms)
                self._pcm_output_started = True
                self._pcm_base_us = int(self._pcm_sink.processedUSecs())
            elapsed = (int(self._pcm_sink.processedUSecs())
                       - self._pcm_base_us) / 1000.0
            pos = self._pcm_start_ms + elapsed
        except Exception:  # noqa: BLE001
            return int(self._anchor_ms)
        # 播放头只按真实音节时长走，不被 90ms 静音垫片拖长
        return int(min(self._pcm_real_end_ms,
                       max(self._pcm_start_ms, pos)))

    def _start_playback_range(self, pos: int, end: int,
                              kind: str | None = None) -> None:
        pos = max(0, int(pos))
        end = max(0, int(end))
        total = int(self.wave.duration_ms or self.wave.pcm_duration_ms or 0)
        if total > 0:
            pos = min(pos, total)
            if end > 0:
                end = min(end, total)
        if self.media is None and not self._pcm_available():
            self.notified.emit("没有可播放的音频/视频")
            return
        if kind is not None:
            self._play_kind = kind
        elif self._play_kind is None:
            self._play_kind = "line"
        self._stop_pcm()
        self._last_req_start = int(pos)
        self._last_req_end = int(end)
        self._play_req_start = int(pos)
        self._play_req_end = int(end)
        self._play_follow_start = int(pos)
        if self._play_kind == "line":
            line = self.current_line()
            if line:
                try:
                    self._play_follow_start = int(line.get("start", 0) or 0)
                except (TypeError, ValueError):
                    pass
        self._play_end = end
        self._anchor_ms = pos
        self._anchor_t = time.monotonic()
        self._playing = True
        self.wave.show_playhead = True
        self.wave.set_playhead(pos)
        self.preview.set_position(pos)
        started = self._start_pcm(pos, end)
        if started:
            self._play_end = self._pcm_real_end_ms
        elif self.player is not None and self.media is not None:
            self.player.setPosition(pos)
            self.player.play()
        self._pos_timer.start()

    def _play_selection(self) -> None:
        """Aegisub audio/play/selection：从当前播放头（若在选区内）播到选区结尾。

        行模式选区=当前行；Karaoke 模式选区=当前选中音节。
        """
        sel = self._play_range()
        if not sel:
            return
        start_sel, end_sel = sel
        if end_sel <= start_sel:
            return
        pos = int(self._now_playhead())
        if not (start_sel <= pos < end_sel):
            pos = start_sel
        unit_mode = (self.wave.mode == "karaoke"
                     and 0 <= self.selected_unit < len(self.draft_units))
        self._start_playback_range(pos, end_sel,
                                   kind="unit" if unit_mode else "line")

    def _play_line(self) -> None:
        """Aegisub audio/play/line（R）：从头播放当前整行。"""
        line = self.current_line()
        if not line:
            return
        try:
            start = int(line.get("start", 0) or 0)
            end = int(line.get("end", 0) or 0)
        except (TypeError, ValueError):
            return
        if end <= start:
            return
        self._start_playback_range(start, end, kind="line")

    def _play_unit(self, index: int) -> None:
        intervals = self.wave._unit_intervals()
        if 0 <= index < len(intervals):
            start, end = intervals[index]
            self.selected_unit = index
            self.wave.selected_unit = index
            self._start_playback_range(start, end, kind="unit")

    def _play_unit_slow(self, index: int) -> None:
        intervals = self.wave._unit_intervals()
        if not 0 <= index < len(intervals):
            return
        start, end = intervals[index]
        if end - start <= 30:
            start = max(0, start - 30)
            end = end + 30
        self.selected_unit = index
        self.wave.selected_unit = index
        if end - start <= 60:
            self.status_hint.setText("短音语境试听：前后各扩 30ms")
        self._start_playback_range(start, end, kind="unit")

    def _play_range(self) -> tuple[int, int] | None:
        if (self.wave.mode == "karaoke" and 0 <= self.selected_unit
                < len(self.draft_units)):
            intervals = self.wave._unit_intervals()
            if 0 <= self.selected_unit < len(intervals):
                return intervals[self.selected_unit]
        return self._current_times()

    def _play_q(self) -> None:
        """Q：播放所选部分之前 500ms。"""
        rng = self._play_range()
        if rng:
            self._start_playback_range(max(0, rng[0] - 500), rng[0], kind="fixed")

    def _play_w(self) -> None:
        """W：播放所选部分之后 500ms。"""
        rng = self._play_range()
        if not rng:
            return
        total = int(self.wave.duration_ms or self.wave.pcm_duration_ms or 0)
        end = rng[1] + 500
        if total > 0:
            end = min(end, total)
        self._start_playback_range(rng[1], max(rng[1] + 20, end), kind="fixed")

    def _play_e(self) -> None:
        """E：播放所选部分开头 500ms。"""
        rng = self._play_range()
        if rng:
            self._start_playback_range(
                rng[0], min(rng[1], rng[0] + 500), kind="fixed")

    def _play_d(self) -> None:
        """D：播放所选部分末尾 500ms。"""
        rng = self._play_range()
        if rng:
            self._start_playback_range(max(rng[0], rng[1] - 500), rng[1],
                                       kind="fixed")

    def _play_to_end(self) -> None:
        """T：播放所选部分起始至音频结束。"""
        rng = self._play_range()
        if not rng:
            return
        total = int(self.wave.duration_ms or self.wave.pcm_duration_ms or rng[1])
        self._start_playback_range(max(0, rng[0]), max(rng[1], total),
                                   kind="to_end")

    def _toggle_play(self) -> None:
        """空格 / S：播放或暂停所选部分（Aegisub audio/play/selection）。"""
        if self._playing:
            if self._pcm_playing:
                self._pause_pcm()
            elif self.player is not None:
                self._anchor_ms = int(self.player.position())
                self.player.pause()
            else:
                self._anchor_ms = self._now_playhead()
            self._playing = False
            self._pos_timer.stop()
            self.wave.show_playhead = False
            self.wave.set_playhead(self._anchor_ms)
            self.preview.set_position(self._anchor_ms)
            self.wave.update()
            return
        self._play_selection()

    def _stop(self) -> None:
        if self._playing:
            # 停止后音频光标留在当前位置：再按空格会从光标处继续播到选区结尾
            self._anchor_ms = self._now_playhead()
            self._anchor_t = time.monotonic()
        self.tapping = False
        self.tap_bounds = []
        self._playing = False
        self._pos_timer.stop()
        self._stop_pcm()
        if self.player is not None:
            self.player.stop()
        self.wave.show_playhead = False
        self.wave.update()

    def _on_player_position(self, pos: int) -> None:
        if self._playing:
            self._anchor_ms = int(pos)
            self._anchor_t = time.monotonic()

    def _follow_line_playback(self) -> None:
        """播放中改当前行 start/end：实时跟随播放区间。

        - 改 start：点击设起点立即 seek 到新起点并继续；拖动红线时等松手
          再 seek（避免拖动过程中每 16ms 重启一次造成爆音）；
        - 改 end：直接改音频回调里的播放终点（PcmFeedDevice.set_end）：
          延长时自然继续播，缩短且播放头已过新终点则立即停止/循环回起点。
        """
        if not self._playing or self._play_kind != "line":
            return
        line = self.current_line()
        if not line:
            return
        start = int(line.get("start", 0) or 0)
        end = int(line.get("end", 0) or 0)
        total = int(self.wave.duration_ms or self.wave.pcm_duration_ms or 0)
        if total > 0:
            start = max(0, min(start, max(0, total - 100)))
            end = min(end, total)
        if end <= start:
            end = start + 100
        changed_start = start != int(self._play_follow_start or 0)
        changed_end = end != int(self._play_req_end or 0)
        if changed_start and self._boundary_guard:
            # 正在拖红线：松手时 _finish_boundary_commit 会再调一次，先不重启
            changed_start = False
        if not (changed_start or changed_end):
            return
        self._play_follow_start = start
        self._play_req_start = start
        self._play_req_end = end
        self._last_req_start = start
        self._last_req_end = end
        self._play_end = end
        rate = int(self.wave.pcm_rate or 48000)
        if self._pcm_playing:
            if changed_start:
                self._seek_pcm_playback(start, end)
                self.wave.set_playhead(start)
                self.preview.set_position(start)
                self.status_hint.setText("已从新的起点重播")
                return
            if self._pcm_feed is not None:
                self._pcm_feed.set_end(int(end * rate / 1000.0))
            self._pcm_real_end_ms = end
            if self._now_playhead() >= end:
                self._handle_playback_end()
        elif self.player is not None:
            if changed_start:
                self.player.setPosition(start)
                self._anchor_ms = start
                self._anchor_t = time.monotonic()
                self.wave.set_playhead(start)
                self.preview.set_position(start)
            if self._now_playhead() >= end:
                self._handle_playback_end()

    def _handle_playback_end(self) -> None:
        """播放头到达/超过结束点：循环时跳回起点继续，否则停止。"""
        if self._loop_enabled and int(self._play_end) > int(self._play_req_start):
            self._restart_playback_loop()
            return
        pos = int(self._play_end)
        self._finish_pcm_natural()
        if self.player is not None:
            self.player.pause()
        self._anchor_ms = pos
        self._playing = False
        self._pos_timer.stop()
        self.wave.show_playhead = True
        self.wave.set_playhead(pos)
        self.preview.set_position(pos)

    def _restart_playback_loop(self) -> None:
        start = int(self._play_req_start or self._last_req_start or 0)
        end = int(self._play_req_end or self._play_end or 0)
        if end <= start:
            return
        if self._pcm_playing:
            self._seek_pcm_playback(start, end)
        elif self.player is not None:
            self.player.setPosition(start)
            self.player.play()
        self._anchor_ms = start
        self._anchor_t = time.monotonic()
        self.wave.show_playhead = True
        self.wave.set_playhead(start)
        self.preview.set_position(start)

    def _toggle_loop(self, on: bool | None = None) -> None:
        if on is None:
            on = not self._loop_enabled
        self._loop_enabled = bool(on)
        if hasattr(self, "btn_loop"):
            self.btn_loop.setChecked(self._loop_enabled)
        self.status_hint.setText("循环播放：开" if self._loop_enabled
                                 else "循环播放：关")

    def _on_position(self) -> None:
        if not self._playing:
            self._pos_timer.stop()
            return
        self._follow_line_playback()
        pos = self._now_playhead()
        if self._play_end and pos >= self._play_end:
            self._handle_playback_end()
            pos = int(self._now_playhead()) if self._playing else int(self._play_end)
        self.wave.set_playhead(pos)
        self.preview.set_position(pos)

    def _now_playhead(self) -> int:
        if self._playing and self._pcm_playing:
            return self._pcm_now()
        if self._playing:
            return int(self._anchor_ms + (time.monotonic() - self._anchor_t) * 1000)
        return int(self._anchor_ms)

    def _on_wave_click(self, ms: int) -> None:
        if self.tapping:
            self._record_tap(ms)
            return
        ms = int(ms)
        if self._playing:
            end = int(self._play_end or self.wave.duration_ms
                      or self.wave.pcm_duration_ms or ms + 1000)
            self._start_playback_range(ms, max(ms + 20, end))
            return
        self._anchor_ms = ms
        self._anchor_t = time.monotonic()
        self.wave.show_playhead = True
        self.wave.set_playhead(ms)
        self.preview.set_position(ms)

    def _on_line_start_picked(self, ms: int) -> None:
        if self.wave.mode != "line":
            return
        line = self.current_line()
        if not line:
            return
        total = int(self.wave.duration_ms or self.wave.pcm_duration_ms or 0)
        new_start = max(0, int(ms))
        if total > 0 and new_start >= total - 100:
            new_start = max(0, total - 1500)
        old_start = int(line.get("start", 0) or 0)
        old_end = int(line.get("end", 0) or 0)
        old_dur = max(100, old_end - old_start)
        if new_start >= old_end:
            # Aegisub 习惯：起点越过原终点时，终点顺移，保持原时长（至少 1.5s），
            # 不允许出现红线在蓝线右边/反向或超长选区。
            span = max(1500, old_dur)
            new_end = new_start + span
            if total > 0:
                new_end = min(new_end, total)
                if new_end <= new_start + 100:
                    new_start = max(0, new_end - 100)
            line["start"], line["end"] = new_start, new_end
        else:
            line["start"] = new_start
        total_cs = max(len(self.draft_units), (line["end"] - line["start"]) // 10)
        if self.draft_units:
            alignment.scale_durations(self.draft_units, total_cs)
            line["end"] = line["start"] + total_cs * 10
        self._syncing = True
        self.start_edit.setText(format_time(line["start"]))
        self.end_edit.setText(format_time(line["end"]))
        self.duration_label.setText(
            f"时长 {(line['end'] - line['start']) / 1000:.2f}s")
        self._syncing = False
        self.wave.set_selection(line["start"], line["end"])
        self.wave.units = copy.deepcopy(self.draft_units)
        self.wave.update()
        self._refresh_preview()
        self._sync_row(self.line_index)
        self._refresh_k_text(self.draft_units)
        self._emit_autosave()
        # 播放中左键设起点：立即从新起点重播
        self._follow_line_playback()

    def _on_line_end_picked(self, ms: int) -> None:
        if self.wave.mode != "line":
            return
        line = self.current_line()
        if not line:
            return
        total = int(self.wave.duration_ms or self.wave.pcm_duration_ms or 0)
        end = max(int(ms), int(line["start"]) + 100)
        if total > 0:
            end = min(end, total)
            if end <= int(line["start"]) + 100:
                end = int(line["start"]) + 100
        line["end"] = end
        total_cs = max(len(self.draft_units), (line["end"] - line["start"]) // 10)
        if self.draft_units:
            alignment.scale_durations(self.draft_units, total_cs)
            line["end"] = line["start"] + total_cs * 10
        self._syncing = True
        self.start_edit.setText(format_time(line["start"]))
        self.end_edit.setText(format_time(line["end"]))
        self.duration_label.setText(
            f"时长 {(line['end'] - line['start']) / 1000:.2f}s")
        self._syncing = False
        self.wave.set_selection(line["start"], line["end"])
        self.wave.units = copy.deepcopy(self.draft_units)
        self.wave.update()
        self._refresh_preview()
        self._sync_row(self.line_index)
        self._refresh_k_text(self.draft_units)
        self._emit_autosave()
        # 播放中右键重设终点：动态终点立即生效
        self._follow_line_playback()

    def _on_line_boundary_started(self, which: str) -> None:
        line = self.current_line()
        if not line:
            self._boundary_guard = False
            self._boundary_snapshot = None
            return
        # 按下瞬间锁存：之后所有计算都基于这份快照，禁止增量累计
        self._boundary_guard = True
        self._boundary_snapshot = {
            "which": which,
            "start": int(line.get("start", 0)),
            "end": int(line.get("end", 0)),
            "units": copy.deepcopy(self.draft_units
                                    or line.get("units", [])),
        }
        self._snapshot()
        self.status_hint.setText("拖拽行边界…（视口已锁定）")

    def _apply_boundary(self, which: str, start: int, end: int) -> None:
        line = self.current_line()
        snap = self._boundary_snapshot
        if not line or not snap:
            return
        snap_start = int(snap.get("start", line.get("start", 0)))
        snap_end = int(snap.get("end", line.get("end", 0)))
        units = copy.deepcopy(snap.get("units") or [])
        if which == "start":
            # 右侧所有音节绝对时间、整行 end 全部锁死。
            if units:
                first_end = snap_start + max(
                    0, int(units[0].get("dur", 0))) * 10
                raw_start = max(0, min(int(start), first_end))
                delta_cs = max(0, int(round((first_end - raw_start) / 10.0)))
                new_start = first_end - delta_cs * 10
                if new_start < 0:
                    new_start = 0
                    delta_cs = max(0, int(round(first_end / 10.0)))
                new_end = snap_end
                units[0]["dur"] = delta_cs
            else:
                new_start = max(0, min(int(start), snap_end))
                new_end = snap_end
        else:
            # 左侧所有音节绝对时间、整行 start 全部锁死。
            if units:
                last_start = snap_start + sum(
                    max(0, int(u.get("dur", 0)))
                    for u in units[:-1]) * 10
                max_end = max(last_start,
                              int(self.wave.duration_ms or snap_end))
                new_end = max(last_start, min(int(end), max_end))
                new_start = snap_start
                units[-1]["dur"] = max(
                    0, int(round((new_end - last_start) / 10.0)))
            else:
                new_start = snap_start
                new_end = max(snap_start, min(
                    int(end), int(self.wave.duration_ms or snap_end)))
        line["start"], line["end"] = int(new_start), int(new_end)
        self.draft_units = units
        self.wave.units = copy.deepcopy(units)
        self.wave.playhead = max(line["start"],
                                 min(self.wave.playhead, line["end"]))
        self._syncing = True
        self.start_edit.setText(format_time(line["start"]))
        self.end_edit.setText(format_time(line["end"]))
        self.duration_label.setText(
            f"时长 {(line['end'] - line['start']) / 1000:.2f}s")
        self._syncing = False
        self.split_bar.segments = [alignment.unit_segment(u) for u in units]
        self.split_bar.set_durations(
            [max(0, int(u.get("dur", 0))) for u in units])
        self.split_bar.updateGeometry()
        self.split_bar.update()
        self.wave.set_timing(self.wave.view_start, self.wave.view_end,
                             line["start"], line["end"], units,
                             self.wave.playhead)
        # 拖动过程中就同步左侧表格「开始/结束」，不要等松手/提交。
        self._sync_row(self.line_index)
        self._refresh_k_text(units)
        self._refresh_preview()

    def _on_line_boundary_dragged(self, which: str, start: int, end: int) -> None:
        self._apply_boundary(which, start, end)

    def _on_line_boundary_committed(self, which: str, start: int, end: int) -> None:
        self._apply_boundary(which, start, end)
        self._finish_boundary_commit()
        # 松手即恢复正常颜色（吸附高亮只在拖动过程中显示）
        self.wave._clear_snap_flash()

    def _finish_boundary_commit(self) -> None:
        """静默提交边界拖拽：只写回当前 start/end/units，不缩放、不跳行、不动视口。"""
        line = self.current_line()
        if line:
            units = copy.deepcopy(self.draft_units or line.get("units", []))
            line["units"] = units
            alignment.refresh_plain(line)
            self.draft_units = copy.deepcopy(units)
            self.committed_units = copy.deepcopy(units)
            self.split_bar.segments = [alignment.unit_segment(u) for u in units]
            self.split_bar.committed = list(self.split_bar.segments)
            self.split_bar.set_durations(
                [max(0, int(u.get("dur", 0))) for u in units])
            self.split_bar.updateGeometry()
            self.split_bar.update()
            self.wave.units = copy.deepcopy(units)
            self._syncing = True
            self.start_edit.setText(format_time(line["start"]))
            self.end_edit.setText(format_time(line["end"]))
            self.duration_label.setText(
                f"时长 {(line['end'] - line['start']) / 1000:.2f}s")
            self._syncing = False
            self.wave.set_timing(self.wave.view_start, self.wave.view_end,
                                 line["start"], line["end"], units,
                                 self.wave.playhead)
            self._sync_row(self.line_index)
            self._refresh_k_text(units)
            self._refresh_preview()
            self._emit_autosave()
        self._boundary_guard = False
        self._boundary_snapshot = None
        if line:
            self.status_hint.setText("边界已静默提交（视口未移动）")
        # 拖动红线松手：如果正在播放，立即从新的起点重播
        self._follow_line_playback()

    def _on_split_edited(self) -> None:
        self.split_bar._ensure_durations()
        units = alignment.segments_to_units(list(self.split_bar.segments))
        durs = list(self.split_bar.durations)
        for i, unit in enumerate(units):
            unit["dur"] = int(durs[i]) if i < len(durs) else 0
        self.draft_units = units
        self.wave.units = copy.deepcopy(units)
        self.wave.update()
        self._refresh_k_text(self.draft_units)
        self._refresh_preview()
        self.status_hint.setText(
            f"切分草稿已同步：{len(units)} 音 · 松手/✓ 提交 / × 撤销")

    def _on_divider_finished(self) -> None:
        # 松手静默提交，但绝不触发“自动下一行”
        self._commit(manual=False, silent=True)

    def _on_unit_selected(self, index: int) -> None:
        self.selected_unit = index
        self.wave.selected_unit = index
        total = len(self.draft_units)
        self.status_hint.setText(
            f"音节 {index + 1}/{total} · 左键选中，右键/空格试听，Z/X 切换")
        self.wave.update()

    def _on_divider_draft(self, index: int, left_cs: int, right_cs: int) -> None:
        if not self.draft_units or index <= 0 or index >= len(self.draft_units):
            return
        self.draft_units[index - 1]["dur"] = int(left_cs)
        self.draft_units[index]["dur"] = int(right_cs)
        self.wave.units = copy.deepcopy(self.draft_units)
        self.split_bar.set_durations(
            [int(u.get("dur", 1)) for u in self.draft_units])
        self.split_bar.update()
        self._refresh_k_text(self.draft_units)
        self._refresh_preview()
        self.status_hint.setText(
            f"草稿 k={left_cs}/{right_cs} · 实时同步中，松手自动提交")

    def _select_unit(self, delta: int) -> None:
        if self.wave.mode != "karaoke" or not self.draft_units:
            return
        count = len(self.draft_units)
        if self.selected_unit < 0:
            idx = 0 if delta >= 0 else count - 1
        else:
            idx = max(0, min(count - 1, self.selected_unit + delta))
        self.selected_unit = idx
        self.wave.selected_unit = idx
        intervals = self.wave._unit_intervals()
        if 0 <= idx < len(intervals):
            start = intervals[idx][0]
            self.wave.set_playhead(start)
            self.preview.set_position(start)
        self._on_unit_selected(idx)

    def _on_wave_hover(self, inside: bool) -> None:
        self._wave_hover = inside
        if inside:
            self.status_hint.setToolTip(
                "Aegisub 式快捷键：R 播整行，空格/S 播所选到结尾，"
                "Q 前 500ms、W 后 500ms、E 开头 500ms、D 末尾 500ms、T 播到音频结束；"
                "Z/X 切音节，Enter 提交，A/F 滚动，↑↓ 切行")
        else:
            self.status_hint.setToolTip("")

    def _pan_view(self, direction: int) -> None:
        span = max(300, self.wave.view_end - self.wave.view_start)
        shift = int(span * 0.15) * direction
        self.wave.view_start += shift
        self.wave.view_end += shift
        if self.wave.duration_ms > 0:
            if self.wave.view_start < 0:
                self.wave.view_end -= self.wave.view_start
                self.wave.view_start = 0
            if self.wave.view_end > self.wave.duration_ms:
                shift2 = self.wave.view_end - self.wave.duration_ms
                self.wave.view_start = max(0, self.wave.view_start - shift2)
                self.wave.view_end = self.wave.duration_ms
        self.wave.update()

    def _seek_relative(self, delta: int) -> None:
        pos = max(0, self._now_playhead() + delta)
        self._on_wave_click(pos)

    def _move_line(self, delta: int) -> None:
        page = self.current_page()
        if not page or not page.get("lines"):
            return
        idx = max(0, min(self.line_index + delta, len(page["lines"]) - 1))
        self.table.selectRow(idx)

    def eventFilter(self, obj, event):  # noqa: N802
        focus = QApplication.focusWidget()
        text_focus = isinstance(focus, (QLineEdit, QPlainTextEdit, QTextEdit))
        if (event.type() == QEvent.KeyPress and not text_focus
                and QApplication.activeModalWidget() is None
                and self.window() is not None and self.window().isActiveWindow()
                and not (event.modifiers()
                         & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))):
            key = event.key()
            actions = {
                Qt.Key_Space: self._toggle_play,
                Qt.Key_S: self._toggle_play,
                Qt.Key_R: self._play_line,
                Qt.Key_T: self._play_to_end,
                Qt.Key_G: lambda: self._commit(manual=True),
                Qt.Key_Return: lambda: self._commit(manual=True),
                Qt.Key_Enter: lambda: self._commit(manual=True),
                Qt.Key_Escape: self._cancel_draft,
                Qt.Key_Q: self._play_q,
                Qt.Key_W: self._play_w,
                Qt.Key_E: self._play_e,
                Qt.Key_D: self._play_d,
                Qt.Key_Z: lambda: self._select_unit(-1),
                Qt.Key_X: lambda: self._select_unit(1),
                Qt.Key_A: lambda: self._pan_view(-1),
                Qt.Key_F: lambda: self._pan_view(1),
                Qt.Key_Left: lambda: self._select_unit(-1),
                Qt.Key_Right: lambda: self._select_unit(1),
                Qt.Key_Up: lambda: self._move_line(-1),
                Qt.Key_Down: lambda: self._move_line(1),
            }
            action = actions.get(key)
            if action is not None:
                action()
                return True
        return super().eventFilter(obj, event)

    def _on_vzoom(self, value: int) -> None:
        self.wave.gain = 0.2 + value / 100.0 * 1.5
        if self.wave.spectrum:
            self.wave._invalidate_wave()
        self.wave.update()

    def _on_volume(self, value: int) -> None:
        if self.audio_out is not None:
            self.audio_out.setVolume(value / 100.0)
        if self._pcm_sink is not None:
            try:
                self._pcm_sink.setVolume(value / 100.0)
            except Exception:  # noqa: BLE001
                pass

    def _link_sliders(self, enabled: bool) -> None:
        if enabled:
            self.vzoom.valueChanged.connect(self.volume.setValue)
            self.volume.valueChanged.connect(self.vzoom.setValue)
        else:
            try:
                self.vzoom.valueChanged.disconnect(self.volume.setValue)
                self.volume.valueChanged.disconnect(self.vzoom.setValue)
            except (TypeError, RuntimeError):
                pass

    # ------------------------------------------------------------------ 逐音打点
    def _tap_action(self) -> None:
        if self.tapping:
            self._record_tap()
            return
        line = self.current_line()
        if not line or not line.get("units"):
            return
        if (not self._pcm_available()
                and (self.player is None or self.media is None)):
            self.notified.emit("没有可播放的音频/视频")
            return
        self._snapshot()
        self.tapping = True
        self.tap_bounds = []
        self.tap_units = line.get("units", [])
        self.tap_needed = len(self.tap_units) + 1
        pre = max(0, int(line["start"]) - 1200)
        total = int(self.wave.duration_ms or self.wave.pcm_duration_ms or pre + 1000)
        self._start_playback_range(pre, total, kind="to_end")
        self.status_hint.setText(
            f"逐音打点 0/{self.tap_needed}：Ctrl+空格 或点击波形记录")

    def _record_tap(self, ms: int | None = None) -> None:
        if not self.tapping:
            return
        if self._playing:
            pos = self._now_playhead()
        elif ms is not None:
            pos = int(ms)
        else:
            pos = int(self.wave.playhead)
        self.tap_bounds.append(pos)
        line = self.current_line()
        units = self.tap_units
        if not line or not units:
            return
        if len(self.tap_bounds) >= 2:
            for i in range(min(len(units), len(self.tap_bounds) - 1)):
                units[i]["dur"] = max(1, (self.tap_bounds[i + 1]
                                           - self.tap_bounds[i]) // 10)
            for i in range(len(self.tap_bounds) - 1, len(units)):
                units[i]["dur"] = 0
            line["start"] = self.tap_bounds[0]
            line["end"] = self.tap_bounds[-1]
            self._syncing = True
            self.start_edit.setText(format_time(line["start"]))
            self.end_edit.setText(format_time(line["end"]))
            self.duration_label.setText(
                f"时长 {(line['end'] - line['start']) / 1000:.2f}s")
            self._syncing = False
            self._sync_row(self.line_index)
            self.wave.set_playhead(pos)
            self._update_wave_view()
            self._refresh_preview()
        if len(self.tap_bounds) >= self.tap_needed:
            self._finalize_tap()
        else:
            self.status_hint.setText(
                f"逐音打点 {len(self.tap_bounds)}/{self.tap_needed}："
                f"Ctrl+空格 或点击波形记录")

    def _finalize_tap(self) -> None:
        line = self.current_line()
        units = self.tap_units
        if not line or not units:
            return
        bounds = self.tap_bounds[:self.tap_needed]
        for i in range(len(units)):
            units[i]["dur"] = max(1, (bounds[i + 1] - bounds[i]) // 10)
        line["units"] = units
        line["start"] = bounds[0]
        line["end"] = bounds[-1]
        alignment.refresh_plain(line)
        self.tapping = False
        self.tap_bounds = []
        self._playing = False
        self._pos_timer.stop()
        self._pause_pcm()
        if self.player is not None:
            self.player.pause()
        self._sync_row(self.line_index)
        self._select_line(self.line_index)
        self.status_hint.setText(
            f"打点完成：{len(units)} 音，时长 {(line['end'] - line['start']) / 1000:.2f}s")
        self._emit_autosave()
        self.notified.emit("逐音打点完成")

    # ------------------------------------------------------------------ 保存/导航
    def _emit_autosave(self) -> None:
        if not self.artifact or not self.project:
            return
        try:
            self.artifact["ass"] = alignment.write_ass(self.project, self.artifact)
        except Exception:  # noqa: BLE001
            pass
        self.artifact["created"] = time.time()
        payload = {"artifact": copy.deepcopy(self.artifact)}
        anchors = self.manual_anchor_times()
        if anchors:
            # 手动补时轴模式下持续把锚点写回工程：即使从左侧导航直接离开 ④，
            # 下次回到 ③ 也不会丢掉刚打的时间。
            payload["manual_anchors"] = anchors
        self.autosaveRequested.emit(payload)

    def _on_next(self) -> None:
        self._commit(manual=True)
        self.nextRequested.emit()

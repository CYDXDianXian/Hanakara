"""④ 编辑时轴音频引擎：常驻 PCM 输出流与后台解码任务。"""
from __future__ import annotations

import math
import threading
from array import array
from pathlib import Path

from PySide6.QtCore import QIODevice, QObject, Signal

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

try:
    import numpy as _np
    HAS_NUMPY = True
except Exception:  # noqa: BLE001
    _np = None  # type: ignore
    HAS_NUMPY = False

from core import audio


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
        self._pcm = None
        self._pcm_np = None
        self._pos = 0
        self._end = 0
        self._muted = True
        self._fade_from = 0
        self._fade_len = 0
        self._fade_out = max(1, int(self._rate * 0.006))
        self._consumed = 0

    # ---- UI 线程调用 ----
    def set_pcm(self, pcm) -> None:
        pcm_np = None
        if pcm is not None and HAS_NUMPY and _np is not None:
            try:
                pcm_np = _np.frombuffer(pcm, dtype=_np.int16)
            except Exception:  # noqa: BLE001
                pcm_np = None
        with self._lock:
            self._pcm = pcm
            self._pcm_np = pcm_np
            if pcm is None:
                self._muted = True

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
            self._muted = self._pcm is None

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
        return 1 << 20

    def _encode_chunk_numpy(self, pcm_np, pos: int, chunk: int, end: int,
                            fade_from: int, fade_len: int, fade_out: int) -> bytes:
        seg = pcm_np[pos:pos + chunk]
        need_fade_in = fade_len > 0 and pos < fade_from + fade_len and pos + chunk > fade_from
        need_fade_out = fade_out > 0 and pos + chunk > end - fade_out
        if need_fade_in or need_fade_out:
            fvals = seg.astype(_np.float32, copy=True)
            if need_fade_in:
                i0 = max(0, fade_from - pos)
                i1 = min(chunk, fade_from + fade_len - pos)
                if i1 > i0:
                    idx = _np.arange(i0, i1, dtype=_np.float32)
                    phase = _np.pi * (pos + idx - fade_from) / float(fade_len)
                    fvals[i0:i1] *= 0.5 - 0.5 * _np.cos(phase)
            if need_fade_out:
                i0 = max(0, end - fade_out - pos)
                if i0 < chunk:
                    idx = _np.arange(i0, chunk, dtype=_np.float32)
                    phase = _np.pi * (end - (pos + idx)) / float(fade_out)
                    fvals[i0:chunk] *= 0.5 - 0.5 * _np.cos(phase)
            seg_i16 = _np.clip(_np.rint(fvals), -32768.0, 32767.0).astype(_np.int16)
        else:
            seg_i16 = seg
        return _np.repeat(seg_i16, 2).tobytes()

    @staticmethod
    def _encode_chunk_python(pcm, pos: int, chunk: int, end: int,
                             fade_from: int, fade_len: int, fade_out: int) -> bytes:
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
        return stereo.tobytes()

    def readData(self, maxlen: int):  # noqa: N802
        want = max(0, (int(maxlen) // 4) * 4)
        if want <= 0:
            return b""
        frames = want // 4
        out = bytearray(want)
        with self._lock:
            pcm = self._pcm
            pcm_np = self._pcm_np
            if pcm is None or self._muted or self._end <= self._pos:
                return bytes(out)
            pos, end = self._pos, self._end
            fade_from, fade_len, fade_out = (
                self._fade_from, self._fade_len, self._fade_out)
            total = len(pcm)
            written = 0
            while written < frames and pos < end:
                chunk = min(frames - written, end - pos, total - pos, 65536)
                if chunk <= 0:
                    break
                if pcm_np is not None:
                    raw = self._encode_chunk_numpy(
                        pcm_np, pos, chunk, end, fade_from, fade_len, fade_out)
                else:
                    raw = self._encode_chunk_python(
                        pcm, pos, chunk, end, fade_from, fade_len, fade_out)
                out[written * 4:(written + chunk) * 4] = raw
                written += chunk
                pos += chunk
            self._pos = pos
            self._consumed += written
        return bytes(out)

    def writeData(self, _data) -> int:  # noqa: N802
        return -1


class AudioLoadJob(threading.Thread):
    """后台解码 PCM + 波形金字塔，进 ④ 时不再卡 UI。"""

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
            except RuntimeError:
                pass
            return
        try:
            self.bridge.done.emit(self.token, pcm, int(rate), pyramid)
        except RuntimeError:
            pass


class _AudioBridge(QObject):
    """后台线程 → UI 线程的信号桥接。"""

    done = Signal(int, object, int, object)   # token, pcm, rate, pyramid
    failed = Signal(int, str)

"""一图流静帧合成与后台生成任务。"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QRectF, QThread, Qt, Signal
from PySide6.QtGui import (
    QColor, QImage, QImageReader, QPainter, QPainterPath, QPixmap,
)
from PySide6.QtWidgets import (
    QGraphicsBlurEffect, QGraphicsPixmapItem, QGraphicsScene,
)

from core import oneimage

_BLUR_RADIUS = 100
_DIM = QColor(8, 12, 24, 115)
_COVER_SIZE = 480
_COVER_X = 120
_COVER_Y = 90
_COVER_RADIUS = 28
_SHADOW_PAD = 60


class _Cancelled(Exception):
    pass


def _read_image(path: str | Path) -> QImage:
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        raise oneimage.OneImageError(
            f"图片无法读取：{reader.errorString() or Path(path).name}")
    return image


def _fill_crop(image: QImage, width: int, height: int) -> QImage:
    scaled = image.scaled(width, height, Qt.KeepAspectRatioByExpanding,
                          Qt.SmoothTransformation)
    x = max(0, (scaled.width() - width) // 2)
    y = max(0, (scaled.height() - height) // 2)
    return scaled.copy(x, y, width, height)


def _blurred_background(image: QImage) -> QImage:
    background = _fill_crop(image, oneimage.WIDTH, oneimage.HEIGHT)
    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(QPixmap.fromImage(background))
    effect = QGraphicsBlurEffect()
    effect.setBlurRadius(_BLUR_RADIUS)
    item.setGraphicsEffect(effect)
    scene.addItem(item)
    scene.setSceneRect(QRectF(0, 0, oneimage.WIDTH, oneimage.HEIGHT))
    canvas = QImage(oneimage.WIDTH, oneimage.HEIGHT,
                    QImage.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.black)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    scene.render(painter,
                 QRectF(0, 0, oneimage.WIDTH, oneimage.HEIGHT),
                 QRectF(0, 0, oneimage.WIDTH, oneimage.HEIGHT))
    painter.fillRect(QRectF(0, 0, oneimage.WIDTH, oneimage.HEIGHT), _DIM)
    painter.end()
    return canvas


def _cover_shadow() -> QImage:
    side = _COVER_SIZE + _SHADOW_PAD * 2
    layer = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
    layer.fill(Qt.transparent)
    painter = QPainter(layer)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(0, 0, 0, 150))
    painter.drawRoundedRect(
        QRectF(_SHADOW_PAD, _SHADOW_PAD + 8, _COVER_SIZE, _COVER_SIZE),
        _COVER_RADIUS + 6, _COVER_RADIUS + 6)
    painter.end()
    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(QPixmap.fromImage(layer))
    effect = QGraphicsBlurEffect()
    effect.setBlurRadius(34)
    item.setGraphicsEffect(effect)
    scene.addItem(item)
    scene.setSceneRect(QRectF(0, 0, side, side))
    out = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    scene.render(painter, QRectF(0, 0, side, side), QRectF(0, 0, side, side))
    painter.end()
    return out


def compose_still(image_path: str | Path, out_path: str | Path) -> None:
    """合成参考构图静帧：模糊铺底 + 左侧圆角封面。需在 GUI 线程调用。"""
    image = _read_image(image_path)
    canvas = _blurred_background(image)
    painter = QPainter(canvas)
    painter.drawImage(_COVER_X - _SHADOW_PAD, _COVER_Y - _SHADOW_PAD,
                      _cover_shadow())
    cover = _fill_crop(image, _COVER_SIZE, _COVER_SIZE)
    path = QPainterPath()
    path.addRoundedRect(
        QRectF(_COVER_X, _COVER_Y, _COVER_SIZE, _COVER_SIZE),
        _COVER_RADIUS, _COVER_RADIUS)
    painter.setClipPath(path)
    painter.drawImage(QRectF(_COVER_X, _COVER_Y, _COVER_SIZE, _COVER_SIZE), cover)
    painter.end()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not canvas.save(str(out), "PNG"):
        raise oneimage.OneImageError("保存一图流背景失败")


def write_cover(image_path: str | Path, out_path: str | Path) -> None:
    image = _read_image(image_path)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(out), "JPEG", 95):
        raise oneimage.OneImageError("写入项目封面失败")


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


class OneImageJob(QThread):
    progressed = Signal(int, str)
    succeeded = Signal(dict)
    failed = Signal(str)

    def __init__(self, still: str | Path, audio: str | Path,
                 out: str | Path, parent=None):
        super().__init__(parent)
        self.still = Path(still)
        self.audio = Path(audio)
        self.out_path = Path(out)
        self._cancelled = False
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None

    def cancel(self) -> None:
        self._cancelled = True
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def _check_cancel(self) -> None:
        if self._cancelled:
            raise _Cancelled

    def _base(self) -> Path:
        base = self.out_path.with_name("oneimage_base.mp4")
        with self._lock:
            self._check_cancel()
            proc = subprocess.Popen(
                oneimage.base_command(self.still, base),
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                creationflags=oneimage.CREATE_NO_WINDOW,
            )
            self._proc = proc
        started = time.monotonic()
        err_bytes = b""
        timed_out = False
        try:
            while True:
                try:
                    _, err_bytes = proc.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    if self._cancelled:
                        proc.kill()
                        proc.communicate()
                        raise _Cancelled from None
                    if time.monotonic() - started > 120:
                        proc.kill()
                        proc.communicate()
                        timed_out = True
                        break
        finally:
            if proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            with self._lock:
                if self._proc is proc:
                    self._proc = None
        self._check_cancel()
        if timed_out:
            raise oneimage.OneImageError("生成一图流基础画面超时")
        if proc.returncode != 0 or not base.is_file() or base.stat().st_size <= 0:
            err = _decode(err_bytes).strip()
            raise oneimage.OneImageError(err or "生成一图流基础画面失败")
        return base

    def _mux(self, base: Path, duration_ms: int) -> None:
        part = self.out_path.with_suffix(".part.mp4")
        seconds = max(1, duration_ms) / 1000
        cmd = oneimage.mux_command(base, self.audio, part, duration_ms)
        with self._lock:
            self._check_cancel()
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=oneimage.CREATE_NO_WINDOW,
            )
            self._proc = proc
        tail: list[str] = []
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                self._check_cancel()
                line = _decode(raw).strip()
                if not line:
                    continue
                if line.startswith("out_time_us="):
                    try:
                        us = int(line.split("=", 1)[1])
                    except ValueError:
                        continue
                    percent = 8 + int(min(1.0, (us / 1_000_000) / seconds) * 91)
                    self.progressed.emit(min(99, max(8, percent)),
                                         "正在生成一图流视频")
                    continue
                if not line.startswith(("frame=", "fps=", "stream_0_", "bitrate=",
                                        "total_size=", "out_time_ms=",
                                        "out_time=", "dup_frames=", "drop_frames=",
                                        "speed=", "progress=")):
                    tail.append(line)
                    if len(tail) > 8:
                        tail.pop(0)
            proc.wait()
        finally:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            with self._lock:
                if self._proc is proc:
                    self._proc = None
        self._check_cancel()
        if proc.returncode != 0 or not part.is_file() or part.stat().st_size <= 0:
            err = "\n".join(tail[-3:]).strip()
            raise oneimage.OneImageError(err or "封装一图流音频失败")
        os.replace(part, self.out_path)

    def run(self) -> None:  # noqa: D401
        base: Path | None = None
        part = self.out_path.with_suffix(".part.mp4")
        try:
            info = oneimage.audio_info(self.audio)
            duration_ms = int(info.get("duration_ms") or 0)
            if duration_ms <= 0:
                raise oneimage.OneImageError("音频时长读取失败")
            self._check_cancel()
            self.out_path.parent.mkdir(parents=True, exist_ok=True)
            self.progressed.emit(2, "正在生成一图流基础画面")
            base = self._base()
            self._check_cancel()
            self.progressed.emit(8, "正在生成一图流视频")
            self._mux(base, duration_ms)
            self.progressed.emit(100, "一图流生成完成")
            self.succeeded.emit({
                "video": str(self.out_path),
                "duration_ms": duration_ms,
            })
        except _Cancelled:
            self.failed.emit("已取消")
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
        finally:
            with self._lock:
                self._proc = None
            if base is not None:
                try:
                    base.unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass

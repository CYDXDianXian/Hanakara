"""③ 用音频工具：定位工程媒体、ffmpeg 抽波形、缓存。

波形用 20ms 一格的峰值，范围 0~100，足够画 1500px 宽的编辑器；
缓存写到 <project>/work/waveform.json，再次打开秒开。
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
from array import array
from pathlib import Path

from . import projects

try:  # 波形金字塔优先走 numpy，没有 numpy 时退回纯 Python。
    import numpy as _np
except Exception:  # noqa: BLE001
    _np = None  # type: ignore

CACHE_NAME = "waveform.json"
PCM_NAME = "pcm48.raw"
PCM_META = "pcm48.json"
PYRAMID_META = "pcm48.wave.json"
PYRAMID_BIN = "pcm48.wave.bin"
PYRAMID_VERSION = 2
PYRAMID_BLOCKS = (256, 2048)
PCM_RATE = 48000
SAMPLE_MS = 5
SAMPLE_RATE = 16000
CACHE_VERSION = 3
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".wmv"}
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS


def project_media(project: dict) -> Path | None:
    """按 source 记录、work 目录、工程目录顺序找能播的媒体。"""
    d = projects.project_dir(project)
    src = project.get("source") or {}
    candidates: list[Path] = []
    for key in ("video", "audio"):
        value = src.get(key)
        if value:
            p = Path(value)
            candidates.append(p if p.is_absolute() else d / p)
    work = projects.workdir(project)
    candidates += [work / "video.mp4", work / "audio.mp3", work / "audio.m4a",
                   work / "audio.wav", d / "video.mp4", d / "audio.mp3"]
    for p in candidates:
        if p.is_file():
            return p
    # 只接受工程目录里名为 video.* / audio.* 的媒体，不扫描成品或其它文件
    for p in sorted(d.iterdir()) if d.is_dir() else []:
        if (p.is_file() and p.suffix.lower() in MEDIA_EXTS
                and p.stem.lower() in ("video", "audio")):
            return p
    return None


def cache_path(project: dict) -> Path:
    return projects.workdir(project) / CACHE_NAME


def load_cache(project: dict) -> dict | None:
    f = cache_path(project)
    if not f.is_file():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("peaks"):
        return None
    if int(data.get("version", 0)) != CACHE_VERSION:
        return None
    return data


def save_cache(project: dict, data: dict) -> None:
    try:
        cache_path(project).write_text(
            json.dumps(data, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8")
    except OSError:
        pass


def extract(media: Path, sample_ms: int = SAMPLE_MS,
            rate: int = SAMPLE_RATE) -> dict:
    """ffmpeg 解码成单声道 s16le，按块取峰值。"""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    fd, tmp_name = tempfile.mkstemp(suffix=".s16le")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        cmd = [ffmpeg, "-v", "error", "-y", "-i", str(media), "-vn",
               "-ac", "1", "-ar", str(rate), "-f", "s16le", str(tmp)]
        proc = subprocess.run(cmd, capture_output=True, timeout=600,
                              creationflags=CREATE_NO_WINDOW)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
            raise RuntimeError(err[-1] if err else "ffmpeg 解码失败")
        raw = tmp.read_bytes()
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    raw = raw[: len(raw) // 2 * 2]
    samples = array("h")
    samples.frombytes(raw)
    step = max(1, rate * sample_ms // 1000)
    peaks: list[int] = []
    rms: list[int] = []
    for i in range(0, len(samples), step):
        chunk = samples[i:i + step]
        if not chunk:
            break
        peak = max(max(chunk), -min(chunk))
        peaks.append(min(100, int(peak * 100 / 32768)))
        mean_sq = sum(v * v for v in chunk) / len(chunk)
        rms.append(min(100, int(math.sqrt(mean_sq) * 100 / 32768)))
    duration_ms = int(len(samples) * 1000 / rate)
    return {"version": CACHE_VERSION, "sample_ms": sample_ms,
            "duration_ms": duration_ms, "peaks": peaks, "rms": rms}


_LOCK_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.Lock] = {}


def _lock_for(path: Path) -> threading.Lock:
    """按文件绝对路径获取进程内互斥锁，防止后台预解码与 UI 线程撞车。"""
    key = str(path.resolve())
    with _LOCK_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PATH_LOCKS[key] = lock
        return lock


# ---------------------------------------------------------------- 原始 PCM
def pcm_paths(project: dict) -> tuple[Path, Path]:
    work = projects.workdir(project)
    return work / PCM_NAME, work / PCM_META


def load_pcm(project: dict, media: Path) -> tuple[array, int]:
    """返回完整单声道 48kHz int16 PCM，带线程锁与原子磁盘缓存。"""
    raw_path, meta_path = pcm_paths(project)
    with _lock_for(raw_path):
        try:
            stat = media.stat()
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if (isinstance(meta, dict)
                    and meta.get("size") == stat.st_size
                    and meta.get("mtime") == int(stat.st_mtime)
                    and meta.get("rate") == PCM_RATE
                    and raw_path.is_file()):
                raw_bytes = raw_path.read_bytes()
                raw_bytes = raw_bytes[:len(raw_bytes) // 2 * 2]
                data = array("h")
                data.frombytes(raw_bytes)
                return data, PCM_RATE
        except (OSError, ValueError):
            pass

        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        fd, tmp_name = tempfile.mkstemp(suffix=".s16le")
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            cmd = [ffmpeg, "-v", "error", "-y", "-i", str(media), "-vn",
                   "-ac", "1", "-ar", str(PCM_RATE), "-f", "s16le", str(tmp)]
            proc = subprocess.run(cmd, capture_output=True, timeout=900,
                                  creationflags=CREATE_NO_WINDOW)
            if proc.returncode != 0:
                err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
                raise RuntimeError(err[-1] if err else "ffmpeg PCM 解码失败")
            raw_bytes = tmp.read_bytes()
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        raw_bytes = raw_bytes[:len(raw_bytes) // 2 * 2]
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_raw = raw_path.with_name(raw_path.name + ".tmp")
        tmp_raw.write_bytes(raw_bytes)
        tmp_raw.replace(raw_path)
        stat = media.stat()
        tmp_meta = meta_path.with_name(meta_path.name + ".tmp")
        tmp_meta.write_text(json.dumps({
            "rate": PCM_RATE, "channels": 1, "size": stat.st_size,
            "mtime": int(stat.st_mtime),
        }), encoding="utf-8")
        tmp_meta.replace(meta_path)
        data = array("h")
        data.frombytes(raw_bytes)
        return data, PCM_RATE


# ---------------------------------------------------------------- 波形金字塔
# ④ 编辑时轴的波形不再每次进页面都从头扫 1200 万采样，纯 Python 约 6 秒；
# 改为按块算 min/max/rms 金字塔，存进 <project>/work/pcm48.wave.*，
# 下次进页面直接读缓存约 10ms。没有缓存时用 numpy 现算约 0.13 秒。
def pyramid_paths(project: dict) -> tuple[Path, Path]:
    work = projects.workdir(project)
    return work / PYRAMID_META, work / PYRAMID_BIN


def _int16(data) -> array:
    out = array("h")
    out.frombytes(data.tobytes())
    return out


def numpy_available() -> bool:
    """波形金字塔是否走 numpy 快路径，打包后应恒为 True。"""
    return _np is not None


def _rms_of(segment) -> int:
    """一段 int16 采样的 RMS，优先用 C 速度的 audioop。"""
    try:
        import audioop  # noqa: PLC0415
        return int(audioop.rms(segment.tobytes(), 2))
    except Exception:  # noqa: BLE001  Python 3.13 已移除 audioop
        if not segment:
            return 0
        return int(math.sqrt(sum(v * v for v in segment) / len(segment)))


def _level_numpy(samples, block: int) -> dict | None:
    count = len(samples) // block
    if count <= 0:
        return None
    flat = _np.frombuffer(samples, dtype=_np.int16, count=count * block)
    rows = flat.reshape(count, block)
    mins = rows.min(axis=1)
    maxs = rows.max(axis=1)
    sums = _np.empty(count, dtype=_np.int64)
    step = max(1, (1 << 20) // block)          # 每批约 100 万采样，控制峰值内存
    for i in range(0, count, step):
        part = rows[i:i + step].astype(_np.int32)
        sums[i:i + step] = _np.add.reduce(part * part, axis=1, dtype=_np.int64)
    rms = _np.clip(_np.round(_np.sqrt(sums.astype(_np.float64) / block)),
                   0, 32767).astype(_np.int16)
    return {"block": int(block), "count": int(count),
            "mins": _int16(mins), "maxs": _int16(maxs), "rms": _int16(rms)}


def _level_python(samples, block: int) -> dict | None:
    count = len(samples) // block
    if count <= 0:
        return None
    mins = array("h")
    maxs = array("h")
    rms_vals = array("h")
    for i in range(count):
        seg = samples[i * block:(i + 1) * block]
        if not seg:
            break
        mins.append(min(seg))
        maxs.append(max(seg))
        rms_vals.append(min(32767, max(0, _rms_of(seg))))
    return {"block": int(block), "count": len(mins),
            "mins": mins, "maxs": maxs, "rms": rms_vals}


def _derive_level(prev: dict, factor: int) -> dict | None:
    """粗层直接由细层合成：min/max 取极值，rms 取平方均值再开方。"""
    factor = max(1, int(factor))
    n = prev["count"] // factor
    if n <= 0:
        return None
    if _np is not None and factor > 1:
        lo = _np.frombuffer(prev["mins"], dtype=_np.int16, count=n * factor)
        hi = _np.frombuffer(prev["maxs"], dtype=_np.int16, count=n * factor)
        rr = _np.frombuffer(prev["rms"], dtype=_np.int16,
                            count=n * factor).astype(_np.float64)
        mins = lo.reshape(n, factor).min(axis=1)
        maxs = hi.reshape(n, factor).max(axis=1)
        rms = _np.sqrt(_np.mean(rr.reshape(n, factor) ** 2, axis=1))
        return {"block": int(prev["block"]) * factor, "count": int(n),
                "mins": _int16(mins), "maxs": _int16(maxs),
                "rms": _int16(_np.clip(_np.round(rms), 0, 32767)
                              .astype(_np.int16))}
    mins = array("h")
    maxs = array("h")
    rms_vals = array("h")
    for i in range(n):
        s = i * factor
        mins.append(min(prev["mins"][s:s + factor]))
        maxs.append(max(prev["maxs"][s:s + factor]))
        rms_vals.append(min(32767, int(math.sqrt(
            sum(v * v for v in prev["rms"][s:s + factor]) / factor))))
    return {"block": int(prev["block"]) * factor, "count": n,
            "mins": mins, "maxs": maxs, "rms": rms_vals}


def build_pyramid(samples, blocks: tuple[int, ...] = PYRAMID_BLOCKS) -> list[dict]:
    """把 PCM 压成多级 min/max/rms 金字塔；首级用 numpy/audioop 扫全曲。"""
    if samples is None or len(samples) <= 0:
        return []
    builder = _level_numpy if _np is not None else _level_python
    levels: list[dict] = []
    prev: dict | None = None
    for block in blocks:
        block = max(1, int(block))
        if prev is not None and block % int(prev["block"]) == 0:
            level = _derive_level(prev, block // int(prev["block"]))
        else:
            level = builder(samples, block)
        if level is None:
            break
        levels.append(level)
        prev = level
    return levels


def _level_items(levels: list[dict]) -> list[dict]:
    return [{"block": int(lv["block"]), "count": int(lv["count"])}
            for lv in levels]


def save_pyramid(project: dict, media: Path, levels: list[dict]) -> None:
    if not levels:
        return
    meta_path, bin_path = pyramid_paths(project)
    with _lock_for(bin_path):
        try:
            bin_path.parent.mkdir(parents=True, exist_ok=True)
            stat = media.stat()
            tmp_bin = bin_path.with_name(bin_path.name + ".tmp")
            with tmp_bin.open("wb") as f:
                for lv in levels:
                    f.write(lv["mins"].tobytes())
                    f.write(lv["maxs"].tobytes())
                    f.write(lv["rms"].tobytes())
            tmp_bin.replace(bin_path)
            meta = {"version": PYRAMID_VERSION, "rate": PCM_RATE,
                    "size": stat.st_size, "mtime": int(stat.st_mtime),
                    "levels": _level_items(levels)}
            tmp_meta = meta_path.with_name(meta_path.name + ".tmp")
            tmp_meta.write_text(json.dumps(meta), encoding="utf-8")
            tmp_meta.replace(meta_path)
        except OSError:
            pass


def load_pyramid(project: dict, media: Path | None) -> list[dict] | None:
    if media is None:
        return None
    meta_path, bin_path = pyramid_paths(project)
    with _lock_for(bin_path):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                return None
            stat = media.stat()
            if int(meta.get("version", 0)) != PYRAMID_VERSION:
                return None
            if (int(meta.get("size", -1)) != stat.st_size
                    or int(meta.get("mtime", -1)) != int(stat.st_mtime)):
                return None
            raw = bin_path.read_bytes()
            levels: list[dict] = []
            offset = 0
            for item in meta.get("levels") or []:
                count = int(item.get("count", 0))
                size = count * 2
                if count <= 0 or offset + size * 3 > len(raw):
                    return None
                level = {"block": int(item.get("block", 0)), "count": count}
                for key in ("mins", "maxs", "rms"):
                    arr = array("h")
                    arr.frombytes(raw[offset:offset + size])
                    level[key] = arr
                    offset += size
                levels.append(level)
            return levels or None
        except (OSError, ValueError, KeyError, TypeError):
            return None


def ensure_pyramid(project: dict, media: Path | None,
                   samples=None) -> list[dict]:
    """热加载：优先读磁盘缓存；没有就现场算一份并写缓存。"""
    if media is None:
        return []
    levels = load_pyramid(project, media)
    if levels:
        return levels
    if samples is None:
        try:
            samples, _rate = load_pcm(project, media)
        except Exception:  # noqa: BLE001
            return []
    levels = build_pyramid(samples)
    if levels:
        save_pyramid(project, media, levels)
    return levels


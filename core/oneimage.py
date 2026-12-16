"""图片一图流：音频信息与源视频命令。

画面由界面层合成一张 1920×1080 静帧；这里把静帧编码为 2 秒循环片段，
再用 `-stream_loop` 复制拼接并封装整首音频。复制视频流不重复编码，
所以生成一首歌的源视频只需编码 2 秒画面和一次音频。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from . import preview

WIDTH = 1920
HEIGHT = 1080
FPS = 30
LOOP_SECONDS = 2
BASE_CRF = 18
AUDIO_BITRATE = "256k"

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class OneImageError(RuntimeError):
    """一图流生成失败时给用户看的错误。"""


def _ffprobe_path() -> str | None:
    found = shutil.which("ffprobe")
    if found:
        return found
    ff = preview.ffmpeg_path()
    if not ff:
        return None
    p = Path(ff)
    name = "ffprobe.exe" if p.suffix.lower() == ".exe" else "ffprobe"
    candidate = p.with_name(name)
    return str(candidate) if candidate.is_file() else None


def audio_info(audio: str | Path) -> dict:
    """读取音频时长（毫秒）与 title/artist/album 标签。"""
    audio = Path(audio)
    probe = _ffprobe_path()
    if not probe:
        raise OneImageError("找不到 ffprobe，无法读取音频")
    try:
        res = subprocess.run(
            [probe, "-v", "error", "-show_entries",
             "format=duration:format_tags=title,artist,album",
             "-of", "json", str(audio)],
            capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OneImageError(f"读取音频失败：{exc}") from exc
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", "replace").strip()
        raise OneImageError(err or "读取音频失败")
    try:
        data = json.loads(res.stdout.decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError as exc:
        raise OneImageError("音频信息格式不对") from exc
    fmt = data.get("format") or {}
    try:
        duration_ms = int(round(float(fmt.get("duration") or 0) * 1000))
    except (TypeError, ValueError):
        duration_ms = 0
    tags = {}
    for key, value in (fmt.get("tags") or {}).items():
        k = str(key).lower()
        if k in ("title", "artist", "album"):
            tags[k] = str(value or "").strip()
    return {
        "duration_ms": duration_ms,
        "title": tags.get("title", ""),
        "artist": tags.get("artist", ""),
        "album": tags.get("album", ""),
    }


def _ffmpeg() -> str:
    ff = preview.ffmpeg_path()
    if not ff:
        raise OneImageError("找不到 ffmpeg，无法生成一图流视频")
    return ff


def base_command(still: str | Path, out: str | Path) -> list[str]:
    return [
        _ffmpeg(), "-y", "-hide_banner", "-v", "error",
        "-loop", "1", "-framerate", str(FPS), "-i", str(still),
        "-frames:v", str(FPS * LOOP_SECONDS), "-an", "-sn",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
        "-crf", str(BASE_CRF), "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(out),
    ]


def mux_command(base: str | Path, audio: str | Path, out: str | Path,
                duration_ms: int) -> list[str]:
    seconds = max(1, int(duration_ms)) / 1000
    return [
        _ffmpeg(), "-y", "-hide_banner", "-v", "error", "-nostats",
        "-progress", "pipe:1",
        "-stream_loop", "-1", "-i", str(base),
        "-i", str(audio),
        "-map", "0:v:0", "-map", "1:a:0",
        "-t", f"{seconds:.3f}",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", "-shortest", str(out),
    ]

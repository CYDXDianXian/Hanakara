"""在线歌词检索与下载：优先对接 chenmozhijin/LDDC，缺失时自动回退内置多源客户端。"""
from __future__ import annotations

import base64
import hashlib
import html
import importlib
import json
import re
import sys
import urllib.parse
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import convert, settings

SOURCES: list[tuple[str, str]] = [
    ("qm", "QQ 音乐"),
    ("ne", "网易云音乐"),
    ("kg", "酷狗音乐"),
    ("lrclib", "LRCLIB"),
]
SOURCE_NAMES: dict[str, str] = dict(SOURCES)

_HEADER_TAG_RE = re.compile(
    r"^\[(?:ti|ar|al|by|offset|length|re|ve|total|sign|qq|hash|kana|id|language|tool|version)\s*:.*\]\s*$",
    re.I,
)
_TS_LINE_RE = re.compile(r"^((?:\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\])+)\s*(.*)$")
_WORD_TS_RE = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>|<\d+,\d+,\d+>|\[[0-9]+,[0-9]+\]")
_LRC_TIME_RE = re.compile(r"\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]")
_ENHANCED_TOKEN_RE = re.compile(r"<(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?>([^<\r\n]*)")
_YRC_LINE_RE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_YRC_WORD_RE = re.compile(r"\((\d+),(\d+),\d+\)([^(]*)")
_QRC_LINE_RE = re.compile(r"^\[(\d+),(\d+)\](.*)$", re.M)
_QRC_WORD_RE = re.compile(r"([^(]*?)\((\d+),(\d+)\)")
_KRC_LINE_RE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_KRC_WORD_RE = re.compile(r"<(\d+),(\d+),\d+>([^<]*)")
_ASS_EVENT_RE = re.compile(
    r"^(?:Dialogue|Comment):\s*[^,]*,([^,]*),([^,]*),(?:[^,]*,){6}(.*)$",
    re.I,
)
_ASS_K_RE = re.compile(
    r"\{[^{}]*?\\(?:kf|ko|k|K)(\d+)[^{}]*?\}"
    r"((?:[^{]|\{(?![^{}]*?\\(?:kf|ko|k|K)\d)[^{}]*\})*)"
)
_ASS_ANY_TAG_RE = re.compile(r"\{[^{}]*\}")
_KRC_KEY = (64, 71, 97, 119, 94, 50, 116, 71, 81, 54, 49, 45, 206, 210, 110, 105)
_CREDIT_RE = re.compile(
    r"^\s*(?:作[词詞曲]|編?曲|作[词詞曲]\s*/\s*編?曲|[词詞]\s*[:：]|曲\s*[:：]|"
    r"编曲|編曲|制作人?|混音|母带|母帶|和声|和聲|录音|錄音|吉他|贝斯|鼓|"
    r"弦乐|演唱者?|歌手|翻译|翻譯|校对|校對|歌词提供|OP|SP|"
    r"lyrics?\s*(?:by)?|music\s*(?:by)?|composed\s*(?:by)?|arranged\s*(?:by)?|"
    r"mixed\s*(?:by)?|vocal)\s*[:：]",
    re.I,
)


@dataclass
class SearchResult:
    source: str
    song_id: str
    title: str
    artist: str
    album: str = ""
    duration_ms: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def source_label(self) -> str:
        return SOURCE_NAMES.get(self.source, self.source.upper())

    @property
    def duration_text(self) -> str:
        if self.duration_ms <= 0:
            return "--:--"
        sec = int(round(self.duration_ms / 1000.0))
        return f"{sec // 60:02d}:{sec % 60:02d}"


@dataclass
class LyricPayload:
    original: str
    translation: str = ""
    romaji: str = ""
    source: str = ""
    has_timestamps: bool = False
    raw_info: str = ""
    verbatim_lines: list[dict[str, Any]] = field(default_factory=list)
    raw_original: str = ""

    @property
    def is_verbatim(self) -> bool:
        return bool(self.verbatim_lines)


# ------------------------------------------------------------------ LDDC 原生内核探测与适配
def _ensure_lddc_on_path(lddc_dir: str = "") -> Path | None:
    if not lddc_dir:
        return None
    p = Path(lddc_dir).expanduser()
    candidates = [p, p.parent] if p.name == "LDDC" else [p]
    for cand in candidates:
        if (cand / "LDDC" / "__init__.py").is_file():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return cand
    return None


def _load_lddc_api(lddc_dir: str = ""):
    _ensure_lddc_on_path(lddc_dir)
    models = importlib.import_module("LDDC.common.models")
    for mod_name in ("LDDC.core.api.lyrics", "LDDC.api.lyrics"):
        try:
            api = importlib.import_module(mod_name)
            if hasattr(api, "search") and hasattr(api, "get_lyrics"):
                return api, models
        except ImportError:
            continue
    raise ImportError("LDDC lyrics API not found")


_LDDC_STATUS_CACHE: dict[str, dict[str, Any]] = {}


def lddc_status(lddc_dir: str = "", force: bool = False) -> dict[str, Any]:
    """探测 chenmozhijin/LDDC 是否可用；带路径缓存，避免打开页面重复探测。"""
    key = str(lddc_dir or "").strip()
    if not force and key in _LDDC_STATUS_CACHE:
        return dict(_LDDC_STATUS_CACHE[key])
    try:
        api, _models = _load_lddc_api(key)
        pkg = importlib.import_module("LDDC")
        res = {
            "available": True,
            "path": str(Path(getattr(pkg, "__file__", "")).parent),
            "reason": f"已就绪：{api.__name__}",
        }
    except Exception as exc:  # noqa: BLE001
        res = {
            "available": False,
            "path": "",
            "reason": f"未检测到 LDDC：{type(exc).__name__}",
        }
    _LDDC_STATUS_CACHE[key] = res
    return dict(res)


def _fmt_ms_parts(ms: int) -> tuple[int, int, int]:
    cs = int(round(max(0, int(ms)) / 10.0))
    mins, rem = divmod(cs, 6000)
    secs, frac = divmod(rem, 100)
    return mins, secs, frac


def _fmt_lrc_ts(ms: int) -> str:
    mins, secs, frac = _fmt_ms_parts(ms)
    return f"[{mins:02d}:{secs:02d}.{frac:02d}]"


def _fmt_enh_ts(ms: int) -> str:
    mins, secs, frac = _fmt_ms_parts(ms)
    return f"<{mins:02d}:{secs:02d}.{frac:02d}>"


def _lddc_source_enum(models, code: str):
    enum_cls = getattr(models, "Source", None)
    if enum_cls is None:
        return None
    name = {"qm": "QM", "ne": "NE", "kg": "KG", "lrclib": "LRCLIB"}.get(code)
    return getattr(enum_cls, name, None) if name else None


def _parse_lrc_ms(mins: str, secs: str, frac: str | None) -> int:
    ms_frac = int((frac or "0").ljust(3, "0")[:3])
    return (int(mins) * 60 + int(secs)) * 1000 + ms_frac


def decode_krc_bytes(raw: bytes) -> str:
    """解密酷狗 KRC 二进制数据：krc1 头 + 16 字节 XOR + zlib；非加密则按 UTF-8 解码。"""
    if not raw:
        return ""
    if raw.startswith(b"krc1"):
        body = raw[4:]
        xored = bytes(b ^ _KRC_KEY[i & 15] for i, b in enumerate(body))
        try:
            return zlib.decompress(xored).decode("utf-8", errors="replace")
        except zlib.error:
            pass
    return raw.decode("utf-8-sig", errors="replace")


def parse_yrc_line(raw: str) -> dict[str, Any] | None:
    """解析单行网易云 YRC `[line_start,line_dur](w_start,w_dur,0)字...`。"""
    s = (raw or "").strip()
    if not s or s.startswith("{"):
        return None
    lm = _YRC_LINE_RE.match(s)
    if not lm:
        return None
    line_start = int(lm.group(1))
    line_dur = max(0, int(lm.group(2)))
    body = lm.group(3)
    words: list[dict[str, Any]] = []
    plain_parts: list[str] = []
    for wm in _YRC_WORD_RE.finditer(body):
        w_text = wm.group(3)
        if not w_text:
            continue
        w_start = int(wm.group(1))
        w_dur = max(0, int(wm.group(2)))
        words.append({"text": w_text, "start": w_start, "dur": w_dur})
        plain_parts.append(w_text)
    plain = "".join(plain_parts).strip()
    if not plain or not words:
        return None
    last_end = words[-1]["start"] + words[-1]["dur"]
    line_end = max(line_start + line_dur, last_end, line_start + 100)
    return {"plain": plain, "start": line_start, "end": line_end, "words": words}


def parse_yrc(text: str) -> list[dict[str, Any]]:
    """解析网易云 YRC 逐字歌词 `[line_start,line_dur](w_start,w_dur,0)字...`。"""
    lines: list[dict[str, Any]] = []
    for raw in (text or "").replace("\r\n", "\n").splitlines():
        item = parse_yrc_line(raw)
        if item is not None:
            lines.append(item)
    return lines


def parse_qrc_line(raw: str) -> dict[str, Any] | None:
    """解析单行 QQ 音乐 QRC `[line_start,line_dur]字(w_start,w_dur)...`。"""
    s = (raw or "").strip()
    if not s or s.startswith("<") or s.startswith("[offset"):
        return None
    lm = _QRC_LINE_RE.match(s)
    if not lm:
        return None
    line_start = int(lm.group(1))
    line_dur = max(0, int(lm.group(2)))
    body = lm.group(3)
    if _YRC_WORD_RE.search(body) or _KRC_WORD_RE.search(body):
        return None
    words: list[dict[str, Any]] = []
    plain_parts: list[str] = []
    for wm in _QRC_WORD_RE.finditer(body):
        w_text = wm.group(1)
        if not w_text:
            continue
        w_start = int(wm.group(2))
        w_dur = max(0, int(wm.group(3)))
        words.append({"text": w_text, "start": w_start, "dur": w_dur})
        plain_parts.append(w_text)
    plain = "".join(plain_parts).strip()
    if not plain or not words:
        return None
    last_end = words[-1]["start"] + words[-1]["dur"]
    line_end = max(line_start + line_dur, last_end, line_start + 100)
    return {"plain": plain, "start": line_start, "end": line_end, "words": words}


def parse_qrc(text: str) -> list[dict[str, Any]]:
    """解析 QQ 音乐 QRC 逐字歌词。"""
    lines: list[dict[str, Any]] = []
    for raw in (text or "").replace("\r\n", "\n").splitlines():
        item = parse_qrc_line(raw)
        if item is not None:
            lines.append(item)
    return lines


def parse_krc_line(raw: str) -> dict[str, Any] | None:
    """解析单行酷狗 KRC `[line_start,line_dur]<w_offset,w_dur,0>字...`。"""
    s = (raw or "").strip()
    if not s:
        return None
    lm = _KRC_LINE_RE.match(s)
    if not lm:
        return None
    line_start = int(lm.group(1))
    line_dur = max(0, int(lm.group(2)))
    body = lm.group(3)
    words: list[dict[str, Any]] = []
    plain_parts: list[str] = []
    for wm in _KRC_WORD_RE.finditer(body):
        w_text = wm.group(3)
        if not w_text:
            continue
        w_start = line_start + int(wm.group(1))
        w_dur = max(0, int(wm.group(2)))
        words.append({"text": w_text, "start": w_start, "dur": w_dur})
        plain_parts.append(w_text)
    plain = "".join(plain_parts).strip()
    if not plain or not words:
        return None
    last_end = words[-1]["start"] + words[-1]["dur"]
    line_end = max(line_start + line_dur, last_end, line_start + 100)
    return {"plain": plain, "start": line_start, "end": line_end, "words": words}


def parse_krc(text: str) -> list[dict[str, Any]]:
    """解析酷狗 KRC 逐字歌词。"""
    lines: list[dict[str, Any]] = []
    for raw in (text or "").replace("\r\n", "\n").splitlines():
        item = parse_krc_line(raw)
        if item is not None:
            lines.append(item)
    return lines


def _parse_ass_time(raw: str) -> int | None:
    m = re.match(r"^\s*(\d+):(\d{2}):(\d{2})[.:](\d{2,3})\s*$", raw or "")
    if not m:
        return None
    frac = int(m.group(4).ljust(3, "0")[:3])
    return ((int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))) * 1000) + frac


def parse_ass_karaoke_line(raw: str) -> dict[str, Any] | None:
    """解析单行 ASS Dialogue 卡拉OK事件 `{\\k...}`。"""
    s = (raw or "").strip()
    m = _ASS_EVENT_RE.match(s)
    if not m:
        return None
    start = _parse_ass_time(m.group(1))
    end = _parse_ass_time(m.group(2))
    if start is None or end is None:
        return None
    body = m.group(3)
    if not _ASS_K_RE.search(body):
        return None
    cursor = start
    words: list[dict[str, Any]] = []
    plain_parts: list[str] = []
    for wm in _ASS_K_RE.finditer(body):
        dur_ms = max(0, int(wm.group(1)) * 10)
        txt = _ASS_ANY_TAG_RE.sub("", wm.group(2) or "")
        if txt:
            words.append({"text": txt, "start": cursor, "dur": dur_ms})
            plain_parts.append(txt)
        cursor += dur_ms
    plain = "".join(plain_parts).strip()
    if not plain or not words:
        return None
    return {"plain": plain, "start": start, "end": max(end, cursor, start + 100), "words": words}


def parse_ass_karaoke(text: str) -> list[dict[str, Any]]:
    """解析 ASS 卡拉OK逐字歌词。"""
    lines: list[dict[str, Any]] = []
    for raw in (text or "").replace("\r\n", "\n").splitlines():
        item = parse_ass_karaoke_line(raw)
        if item is not None:
            lines.append(item)
    return lines


def parse_enhanced_lrc_line(raw: str, next_start: int | None = None) -> dict[str, Any] | None:
    """解析单行增强 LRC `[mm:ss.xx]<mm:ss.xx>字...`。"""
    s = (raw or "").strip()
    if not s or _HEADER_TAG_RE.match(s):
        return None
    tm = _TS_LINE_RE.match(s)
    if not tm:
        return None
    first_ts = re.match(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]", tm.group(1))
    if not first_ts:
        return None
    l_start = _parse_lrc_ms(first_ts.group(1), first_ts.group(2), first_ts.group(3))
    body = tm.group(2).strip()
    if not body:
        return None
    matches = list(_ENHANCED_TOKEN_RE.finditer(body))
    if not matches:
        return None
    prefix = body[:matches[0].start()]
    tokens: list[tuple[int, str]] = []
    if prefix:
        tokens.append((l_start, prefix))
    for m in matches:
        t_ms = _parse_lrc_ms(m.group(1), m.group(2), m.group(3))
        tokens.append((t_ms, m.group(4)))
    if not tokens:
        return None
    tail_ref = next_start if next_start is not None else (l_start + 3000)
    words: list[dict[str, Any]] = []
    for idx, (t_ms, w_txt) in enumerate(tokens):
        if not w_txt:
            continue
        end_ms = tokens[idx + 1][0] if idx + 1 < len(tokens) else max(tail_ref, t_ms + 250)
        dur = max(10, end_ms - t_ms)
        words.append({"text": w_txt, "start": t_ms, "dur": dur})
    plain = "".join(w["text"] for w in words).strip()
    if not plain:
        return None
    line_end = max(l_start + 200, words[-1]["start"] + words[-1]["dur"])
    return {"plain": plain, "start": l_start, "end": line_end, "words": words}


def parse_enhanced_lrc(text: str) -> list[dict[str, Any]]:
    """解析增强 LRC `[mm:ss.xx]<mm:ss.xx>字<mm:ss.xx>字...`；无逐字标签返回空列表。"""
    raw_lines = (text or "").replace("\r\n", "\n").splitlines()
    starts: list[int | None] = []
    for raw in raw_lines:
        s = raw.strip()
        tm = _TS_LINE_RE.match(s) if s and not _HEADER_TAG_RE.match(s) else None
        first_ts = re.match(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]", tm.group(1)) if tm else None
        starts.append(_parse_lrc_ms(first_ts.group(1), first_ts.group(2), first_ts.group(3)) if first_ts else None)

    out: list[dict[str, Any]] = []
    for i, raw in enumerate(raw_lines):
        nxt = next((st for st in starts[i + 1:] if st is not None), None)
        item = parse_enhanced_lrc_line(raw, next_start=nxt)
        if item is not None:
            out.append(item)
    return out


def parse_mixed_verbatim(text: str, *, keep_timestamps: bool = True) -> tuple[str, list[dict[str, Any]]]:
    """逐行检查文本并识别混合逐字格式：YRC / KRC / QRC / 增强 LRC / ASS \\k。

    命中的行提取逐字毫秒时间并转为标准 `[mm:ss.xx]歌词` 或纯文本，
    未命中的普通行原样保留。返回 `(converted_text, verbatim_lines)`。
    """
    raw_lines = (text or "").replace("\r\n", "\n").split("\n")
    starts: list[int | None] = []
    for raw in raw_lines:
        s = raw.strip()
        tm = _TS_LINE_RE.match(s) if s and not _HEADER_TAG_RE.match(s) else None
        first_ts = re.match(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]", tm.group(1)) if tm else None
        starts.append(_parse_lrc_ms(first_ts.group(1), first_ts.group(2), first_ts.group(3)) if first_ts else None)

    converted: list[str] = []
    vlines: list[dict[str, Any]] = []
    for i, raw in enumerate(raw_lines):
        nxt = next((st for st in starts[i + 1:] if st is not None), None)
        vl = (
            parse_yrc_line(raw)
            or parse_krc_line(raw)
            or parse_qrc_line(raw)
            or parse_enhanced_lrc_line(raw, next_start=nxt)
            or parse_ass_karaoke_line(raw)
        )
        if vl is not None:
            vl["line_index"] = len(converted)
            vlines.append(vl)
            if keep_timestamps:
                converted.append(f"{_fmt_lrc_ts(int(vl['start']))}{vl['plain']}")
            else:
                converted.append(vl["plain"])
        else:
            converted.append(raw)
    return "\n".join(converted), vlines


def count_verbatim_lines(text: str) -> int:
    if not text or not text.strip():
        return 0
    _, vlines = parse_mixed_verbatim(text, keep_timestamps=True)
    return len(vlines)


def is_verbatim_text(text: str) -> bool:
    return count_verbatim_lines(text) > 0


def verbatim_lines_to_lrc(vlines: list[dict[str, Any]], *, keep_timestamps: bool = True) -> str:
    out: list[str] = []
    for line in vlines or ():
        plain = str(line.get("plain") or "").strip()
        if not plain:
            continue
        if keep_timestamps:
            out.append(f"{_fmt_lrc_ts(int(line.get('start', 0)))}{plain}")
        else:
            out.append(plain)
    return "\n".join(out)


def filter_verbatim_lines(vlines: list[dict[str, Any]], *, filter_credits: bool = True) -> list[dict[str, Any]]:
    if not vlines:
        return []
    out: list[dict[str, Any]] = []
    for line in vlines:
        plain = str(line.get("plain") or "").strip()
        if not plain:
            continue
        if filter_credits and _CREDIT_RE.match(plain):
            continue
        out.append(line)
    return out


def _lddc_lines_to_verbatim(lines_data) -> list[dict[str, Any]]:
    vlines: list[dict[str, Any]] = []
    has_word_timing = False
    for line in lines_data or ():
        l_start = getattr(line, "start", None)
        l_end = getattr(line, "end", None)
        raw_words = getattr(line, "words", None) or ()
        if isinstance(line, dict):
            l_start = line.get("start")
            l_end = line.get("end")
            raw_words = line.get("words") or ()
        words: list[dict[str, Any]] = []
        for idx, w in enumerate(raw_words):
            if isinstance(w, dict):
                w_text = str(w.get("text") or "")
                w_start = w.get("start")
                w_end = w.get("end")
            else:
                w_text = str(getattr(w, "text", "") or "")
                w_start = getattr(w, "start", None)
                w_end = getattr(w, "end", None)
            if not w_text:
                continue
            if not isinstance(w_start, (int, float)):
                if w_text.isspace() and words:
                    prev = words[-1]
                    words.append({
                        "text": w_text,
                        "start": prev["start"] + prev["dur"],
                        "dur": 0,
                    })
                continue
            w_s = int(w_start)
            w_dur = max(10, int(w_end) - w_s) if isinstance(w_end, (int, float)) and w_end > w_s else 150
            words.append({"text": w_text, "start": w_s, "dur": w_dur})
        if len(words) > 1:
            has_word_timing = True
        plain = "".join(w["text"] for w in words).strip()
        if not plain or not words:
            continue
        start_ms = int(l_start) if isinstance(l_start, (int, float)) else words[0]["start"]
        end_ms = int(l_end) if isinstance(l_end, (int, float)) and l_end > start_ms else (
            words[-1]["start"] + words[-1]["dur"]
        )
        vlines.append({"plain": plain, "start": start_ms, "end": max(start_ms + 100, end_ms), "words": words})
    return vlines if has_word_timing else []


def _lddc_lines_to_lrc(lines_data) -> str:
    out: list[str] = []
    for line in lines_data or ():
        start = getattr(line, "start", None)
        words = getattr(line, "words", None) or ()
        if isinstance(line, dict):
            start = line.get("start")
            words = line.get("words") or ()
        text = "".join(
            str(getattr(w, "text", w.get("text", "") if isinstance(w, dict) else w))
            for w in words
        ).strip()
        if not text:
            continue
        if isinstance(start, (int, float)) and start >= 0:
            out.append(f"{_fmt_lrc_ts(int(start))}{text}")
        else:
            out.append(text)
    return "\n".join(out)


def _lddc_search(keyword: str, source_codes: list[str], limit: int,
                 lddc_dir: str) -> list[SearchResult]:
    api, models = _load_lddc_api(lddc_dir)
    search_type = getattr(getattr(models, "SearchType", None), "SONG", None)
    results: list[SearchResult] = []
    for code in source_codes:
        src_enum = _lddc_source_enum(models, code)
        if src_enum is None:
            continue
        try:
            songs = api.search(src_enum, keyword, search_type) if search_type else api.search(src_enum, keyword)
        except TypeError:
            songs = api.search(keyword, src_enum)
        for song in list(songs or [])[:limit]:
            title = str(getattr(song, "title", "") or getattr(song, "name", "") or "").strip()
            artist_val = getattr(song, "artist", "")
            if isinstance(artist_val, (list, tuple)):
                artist = " / ".join(str(a) for a in artist_val if a)
            else:
                artist = str(artist_val or "").strip()
            album = str(getattr(song, "album", "") or "").strip()
            dur = int(getattr(song, "duration", 0) or 0)
            if 0 < dur < 10000 and dur < 1200:
                dur *= 1000
            sid = str(getattr(song, "id", "") or getattr(song, "mid", "") or title)
            results.append(SearchResult(
                source=code, song_id=sid, title=title or keyword,
                artist=artist, album=album, duration_ms=dur,
                extra={"_lddc_song": song},
            ))
    return results


def _lddc_fetch(item: SearchResult, lddc_dir: str, *, prefer_verbatim: bool = True) -> LyricPayload:
    api, models = _load_lddc_api(lddc_dir)
    song = item.extra.get("_lddc_song")
    if song is not None:
        try:
            lyr = api.get_lyrics(song)
        except TypeError:
            src_enum = _lddc_source_enum(models, item.source)
            lyr = api.get_lyrics(src_enum, item.song_id)
    else:
        src_enum = _lddc_source_enum(models, item.source)
        lyr = api.get_lyrics(src_enum, item.song_id)

    orig = ""
    trans = ""
    romaji = ""
    raw_src = ""
    vlines: list[dict[str, Any]] = []
    if hasattr(lyr, "orig"):
        raw_orig = getattr(lyr, "orig", None)
        orig = _lddc_lines_to_lrc(raw_orig)
        if prefer_verbatim:
            vlines = _lddc_lines_to_verbatim(raw_orig)
    elif isinstance(lyr, dict):
        raw_orig = lyr.get("orig")
        orig = _lddc_lines_to_lrc(raw_orig)
        if prefer_verbatim:
            vlines = _lddc_lines_to_verbatim(raw_orig)
    elif isinstance(lyr, str):
        raw_src = lyr
        orig = lyr
        if prefer_verbatim:
            converted, vlines = parse_mixed_verbatim(orig, keep_timestamps=True)
            if vlines:
                orig = converted

    if not raw_src and vlines:
        raw_src = "\n".join(
            f"{_fmt_lrc_ts(int(v['start']))}"
            + "".join(
                f"{_fmt_enh_ts(int(w['start']))}{w['text']}"
                for w in (v.get("words") or [])
            )
            for v in vlines
        )

    ts_obj = getattr(lyr, "ts", None) if not isinstance(lyr, dict) else lyr.get("ts")
    if ts_obj:
        trans = _lddc_lines_to_lrc(ts_obj)
    roma_obj = getattr(lyr, "roma", None) if not isinstance(lyr, dict) else lyr.get("roma")
    if roma_obj:
        romaji = _lddc_lines_to_lrc(roma_obj)

    return LyricPayload(
        original=orig,
        translation=trans,
        romaji=romaji,
        source=item.source,
        has_timestamps=bool(_LRC_TIME_RE.search(orig)),
        raw_info="LDDC 内核",
        verbatim_lines=vlines,
        raw_original=raw_src or orig,
    )


# ------------------------------------------------------------------ 内置多源客户端，基于 httpx
def _client():
    import httpx
    return httpx.Client(
        timeout=8.0,
        follow_redirects=True,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
        },
    )


def _search_lrclib(keyword: str, limit: int) -> list[SearchResult]:
    with _client() as cli:
        resp = cli.get("https://lrclib.net/api/search", params={"q": keyword})
        resp.raise_for_status()
        items = resp.json()
    out: list[SearchResult] = []
    for row in (items if isinstance(items, list) else [])[:limit]:
        if not isinstance(row, dict):
            continue
        synced = str(row.get("syncedLyrics") or "").strip()
        plain = str(row.get("plainLyrics") or "").strip()
        if not synced and not plain:
            continue
        dur_s = float(row.get("duration") or 0.0)
        out.append(SearchResult(
            source="lrclib",
            song_id=str(row.get("id") or ""),
            title=str(row.get("trackName") or row.get("name") or keyword).strip(),
            artist=str(row.get("artistName") or "").strip(),
            album=str(row.get("albumName") or "").strip(),
            duration_ms=int(round(dur_s * 1000)) if dur_s > 0 else 0,
            extra={"synced": synced, "plain": plain},
        ))
    return out


def _fetch_lrclib(item: SearchResult) -> LyricPayload:
    synced = str(item.extra.get("synced") or "").strip()
    plain = str(item.extra.get("plain") or "").strip()
    if not synced and not plain and item.song_id:
        with _client() as cli:
            sid = urllib.parse.quote(str(item.song_id), safe="")
            resp = cli.get(f"https://lrclib.net/api/get/{sid}")
            resp.raise_for_status()
            row = resp.json()
        synced = str(row.get("syncedLyrics") or "").strip()
        plain = str(row.get("plainLyrics") or "").strip()
    text = synced or plain
    return LyricPayload(
        original=text,
        source="lrclib",
        has_timestamps=bool(synced or _LRC_TIME_RE.search(text)),
        raw_info="LRCLIB",
        verbatim_lines=parse_enhanced_lrc(text),
    )


# ------------------------------------------------------------------ 网易云 EAPI AES-128-ECB，零依赖
_AES_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_AES_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else (a << 1)


def _aes128_expand_key(key: bytes) -> list[list[int]]:
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = list(w[i - 1])
        if i % 4 == 0:
            temp = [_AES_SBOX[temp[(j + 1) % 4]] for j in range(4)]
            temp[0] ^= _AES_RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ temp[j] for j in range(4)])
    return [sum(w[r * 4:(r + 1) * 4], []) for r in range(11)]


def _aes128_ecb_encrypt(data: bytes, key: bytes) -> bytes:
    pad = 16 - (len(data) % 16)
    padded = data + bytes([pad]) * pad
    rkeys = _aes128_expand_key(key)
    out = bytearray()
    for off in range(0, len(padded), 16):
        s = [padded[off + i] ^ rkeys[0][i] for i in range(16)]
        for rnd in range(1, 11):
            s = [_AES_SBOX[b] for b in s]
            # ShiftRows：列主序
            s = [
                s[0], s[5], s[10], s[15],
                s[4], s[9], s[14], s[3],
                s[8], s[13], s[2], s[7],
                s[12], s[1], s[6], s[11],
            ]
            if rnd < 10:
                m = [0] * 16
                for c in range(4):
                    i0, i1, i2, i3 = c * 4, c * 4 + 1, c * 4 + 2, c * 4 + 3
                    a0, a1, a2, a3 = s[i0], s[i1], s[i2], s[i3]
                    t = a0 ^ a1 ^ a2 ^ a3
                    m[i0] = a0 ^ t ^ _xtime(a0 ^ a1)
                    m[i1] = a1 ^ t ^ _xtime(a1 ^ a2)
                    m[i2] = a2 ^ t ^ _xtime(a2 ^ a3)
                    m[i3] = a3 ^ t ^ _xtime(a3 ^ a0)
                s = m
            rk = rkeys[rnd]
            s = [s[i] ^ rk[i] for i in range(16)]
        out.extend(s)
    return bytes(out)


def _netease_eapi_params(api_path: str, payload: dict[str, Any]) -> str:
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.md5(f"nobody{api_path}use{text}md5forencrypt".encode("utf-8")).hexdigest()
    plain = f"{api_path}-36cd479b6b5-{text}-36cd479b6b5-{digest}".encode("utf-8")
    return _aes128_ecb_encrypt(plain, b"e82ckenh8dichen8").hex().upper()


def _search_netease(keyword: str, limit: int) -> list[SearchResult]:
    with _client() as cli:
        resp = cli.post(
            "https://music.163.com/api/cloudsearch/pc",
            data={"s": keyword, "type": 1, "offset": 0, "limit": limit},
            headers={"Referer": "https://music.163.com/"},
        )
        resp.raise_for_status()
        data = resp.json()
    res_obj = data.get("result") if isinstance(data, dict) else {}
    songs = (res_obj.get("songs") or []) if isinstance(res_obj, dict) else []
    out: list[SearchResult] = []
    for row in songs[:limit]:
        if not isinstance(row, dict):
            continue
        artists = row.get("artists") or row.get("ar") or []
        artist_str = " / ".join(
            str(a.get("name") or "") for a in artists if isinstance(a, dict) and a.get("name")
        )
        album_obj = row.get("album") or row.get("al") or {}
        album = str(album_obj.get("name") or "") if isinstance(album_obj, dict) else ""
        out.append(SearchResult(
            source="ne",
            song_id=str(row.get("id") or ""),
            title=str(row.get("name") or "").strip(),
            artist=artist_str,
            album=album,
            duration_ms=int(row.get("duration") or row.get("dt") or 0),
        ))
    return out


def _fetch_netease(item: SearchResult, *, prefer_verbatim: bool = True) -> LyricPayload:
    data: dict[str, Any] = {}
    with _client() as cli:
        if prefer_verbatim:
            try:
                params_enc = _netease_eapi_params(
                    "/api/song/lyric/v1",
                    {
                        "id": str(item.song_id),
                        "cp": False,
                        "tv": 0, "lv": 0, "rv": 0,
                        "kv": 0, "yv": 0, "ytv": 0, "yrv": 0,
                    },
                )
                resp_v1 = cli.post(
                    "https://interface3.music.163.com/eapi/song/lyric/v1",
                    data={"params": params_enc},
                    headers={"Referer": "https://music.163.com/"},
                )
                resp_v1.raise_for_status()
                cand = resp_v1.json()
                if isinstance(cand, dict) and (
                    ((cand.get("yrc") or {}).get("lyric"))
                    or ((cand.get("lrc") or {}).get("lyric"))
                ):
                    data = cand
            except Exception:  # noqa: BLE001
                data = {}
        if not data:
            resp = cli.get(
                "https://music.163.com/api/song/lyric",
                params={"id": item.song_id, "lv": 1, "tv": 1, "rv": 1, "kv": 1, "yv": 1, "ytv": 1},
                headers={"Referer": "https://music.163.com/"},
            )
            resp.raise_for_status()
            data = resp.json()
    orig = str(((data.get("lrc") or {}).get("lyric")) or "").strip()
    trans = str(((data.get("tlyric") or {}).get("lyric")) or "").strip()
    romaji = str(((data.get("romalrc") or {}).get("lyric")) or "").strip()
    yrc_raw = str(((data.get("yrc") or {}).get("lyric")) or "").strip()
    vlines = (parse_yrc(yrc_raw) if yrc_raw else parse_enhanced_lrc(orig)) if prefer_verbatim else []
    if vlines and not orig:
        orig = verbatim_lines_to_lrc(vlines, keep_timestamps=True)
    return LyricPayload(
        original=orig,
        translation=trans,
        romaji=romaji,
        source="ne",
        has_timestamps=bool(_LRC_TIME_RE.search(orig) or vlines),
        raw_info="网易云音乐",
        verbatim_lines=vlines,
        raw_original=(yrc_raw if (prefer_verbatim and yrc_raw and vlines) else orig),
    )


def _search_qq(keyword: str, limit: int) -> list[SearchResult]:
    payload = {
        "comm": {"ct": "19", "cv": "1859", "uin": "0"},
        "req": {
            "method": "DoSearchForQQMusicDesktop",
            "module": "music.search.SearchCgiService",
            "param": {
                "grp": 1,
                "num_per_page": limit,
                "page_num": 1,
                "query": keyword,
                "search_type": 0,
            },
        },
    }
    with _client() as cli:
        resp = cli.post(
            "https://u.y.qq.com/cgi-bin/musicu.fcg",
            content=json.dumps(payload, ensure_ascii=False),
            headers={"Content-Type": "application/json", "Referer": "https://y.qq.com/"},
        )
        resp.raise_for_status()
        data = resp.json()
    songs = (
        (((data.get("req") or {}).get("data") or {}).get("body") or {}).get("song") or {}
    ).get("list") or []
    out: list[SearchResult] = []
    for row in songs[:limit]:
        if not isinstance(row, dict):
            continue
        mid = str(row.get("mid") or row.get("songmid") or "").strip()
        if not mid:
            continue
        singers = row.get("singer") or []
        artist_str = " / ".join(
            str(s.get("name") or "") for s in singers if isinstance(s, dict) and s.get("name")
        )
        album_obj = row.get("album") or {}
        album = str(album_obj.get("name") or row.get("albumname") or "") if isinstance(album_obj, dict) else ""
        dur_s = int(row.get("interval") or 0)
        out.append(SearchResult(
            source="qm",
            song_id=mid,
            title=str(row.get("name") or row.get("songname") or "").strip(),
            artist=artist_str,
            album=album,
            duration_ms=dur_s * 1000 if dur_s > 0 else 0,
        ))
    return out


def _fetch_qq(item: SearchResult, *, prefer_verbatim: bool = True) -> LyricPayload:
    orig = ""
    trans = ""
    romaji = ""
    vlines: list[dict[str, Any]] = []
    qrc_src = ""
    with _client() as cli:
        if prefer_verbatim:
            try:
                q_payload = {
                    "comm": {"ct": "19", "cv": "1859", "uin": "0"},
                    "req": {
                        "method": "GetPlayLyricInfo",
                        "module": "music.musichallSong.PlayLyricInfo",
                        "param": {
                            "songMID": item.song_id,
                            "qrc": 1,
                            "trans": 1,
                            "roma": 1,
                            "crypt": 0,
                        },
                    },
                }
                q_resp = cli.post(
                    "https://u.y.qq.com/cgi-bin/musicu.fcg",
                    content=json.dumps(q_payload, ensure_ascii=False),
                    headers={"Content-Type": "application/json", "Referer": "https://y.qq.com/"},
                )
                q_resp.raise_for_status()
                q_data = ((q_resp.json().get("req") or {}).get("data") or {})
                qrc_raw = html.unescape(str(q_data.get("lyric") or "")).strip()
                if qrc_raw and "[" in qrc_raw and "(" in qrc_raw:
                    vlines = parse_qrc(qrc_raw)
                    if vlines:
                        qrc_src = qrc_raw
                        orig = verbatim_lines_to_lrc(vlines, keep_timestamps=True)
                        trans = html.unescape(str(q_data.get("trans") or "")).strip()
                        romaji = html.unescape(str(q_data.get("roma") or "")).strip()
            except Exception:  # noqa: BLE001
                vlines = []
        if not orig:
            resp = cli.get(
                "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg",
                params={"songmid": item.song_id, "format": "json", "nobase64": 1, "g_tk": 5381},
                headers={"Referer": "https://y.qq.com/"},
            )
            resp.raise_for_status()
            data = resp.json()
            orig = html.unescape(str(data.get("lyric") or "")).strip()
            trans = html.unescape(str(data.get("trans") or "")).strip()
            if prefer_verbatim:
                vlines = parse_qrc(orig) or parse_enhanced_lrc(orig)
                if vlines and _QRC_LINE_RE.search(orig):
                    qrc_src = orig
                    orig = verbatim_lines_to_lrc(vlines, keep_timestamps=True)
    return LyricPayload(
        original=orig,
        translation=trans,
        romaji=romaji,
        source="qm",
        has_timestamps=bool(_LRC_TIME_RE.search(orig) or vlines),
        raw_info="QQ 音乐",
        verbatim_lines=vlines,
        raw_original=qrc_src or orig,
    )


def _search_kugou(keyword: str, limit: int) -> list[SearchResult]:
    with _client() as cli:
        resp = cli.get(
            "http://mobilecdn.kugou.com/api/v3/search/song",
            params={"format": "json", "keyword": keyword, "page": 1, "pagesize": limit},
        )
        resp.raise_for_status()
        data = resp.json()
    songs = ((data.get("data") or {}).get("info") or []) if isinstance(data, dict) else []
    out: list[SearchResult] = []
    for row in songs[:limit]:
        if not isinstance(row, dict):
            continue
        shash = str(row.get("hash") or "").strip()
        if not shash:
            continue
        dur_s = int(row.get("duration") or 0)
        out.append(SearchResult(
            source="kg",
            song_id=shash,
            title=str(row.get("songname") or row.get("filename") or "").strip(),
            artist=str(row.get("singername") or "").strip(),
            album=str(row.get("album_name") or "").strip(),
            duration_ms=dur_s * 1000 if dur_s > 0 else 0,
        ))
    return out


def _fetch_kugou(item: SearchResult, *, prefer_verbatim: bool = True) -> LyricPayload:
    raw_text = ""
    k_raw_src = ""
    vlines: list[dict[str, Any]] = []
    with _client() as cli:
        s_resp = cli.get(
            "http://krcs.kugou.com/search",
            params={"ver": 1, "man": "yes", "client": "mobi", "hash": item.song_id},
        )
        s_resp.raise_for_status()
        cands = (s_resp.json() or {}).get("candidates") or []
        if not cands:
            return LyricPayload(original="", source="kg", raw_info="酷狗音乐")
        best = cands[0]
        if prefer_verbatim:
            try:
                k_resp = cli.get(
                    "http://lyrics.kugou.com/download",
                    params={
                        "ver": 1, "client": "pc", "id": best.get("id"),
                        "accesskey": best.get("accesskey"), "fmt": "krc", "charset": "utf8",
                    },
                )
                k_resp.raise_for_status()
                k_b64 = str((k_resp.json() or {}).get("content") or "")
                if k_b64:
                    k_text = decode_krc_bytes(base64.b64decode(k_b64)).strip()
                    vlines = parse_krc(k_text)
                    if vlines:
                        k_raw_src = k_text
                        raw_text = verbatim_lines_to_lrc(vlines, keep_timestamps=True)
            except Exception:  # noqa: BLE001
                vlines = []
        if not raw_text:
            dl_resp = cli.get(
                "http://lyrics.kugou.com/download",
                params={
                    "ver": 1, "client": "pc", "id": best.get("id"),
                    "accesskey": best.get("accesskey"), "fmt": "lrc", "charset": "utf8",
                },
            )
            dl_resp.raise_for_status()
            content_b64 = str((dl_resp.json() or {}).get("content") or "")
            if content_b64:
                raw_text = base64.b64decode(content_b64).decode("utf-8", errors="replace").strip()
                if prefer_verbatim and raw_text:
                    vlines = parse_enhanced_lrc(raw_text)
    return LyricPayload(
        original=raw_text,
        source="kg",
        has_timestamps=bool(_LRC_TIME_RE.search(raw_text) or vlines),
        raw_info="酷狗音乐",
        verbatim_lines=vlines,
        raw_original=k_raw_src or raw_text,
    )


_BUILTIN_SEARCHERS = {
    "qm": _search_qq,
    "ne": _search_netease,
    "kg": _search_kugou,
    "lrclib": _search_lrclib,
}

_BUILTIN_FETCHERS = {
    "qm": _fetch_qq,
    "ne": _fetch_netease,
    "kg": _fetch_kugou,
    "lrclib": _fetch_lrclib,
}


# ------------------------------------------------------------------ 统一对外接口
def search_songs(keyword: str, source: str = "all", *,
                 cfg: dict | None = None) -> tuple[list[SearchResult], str]:
    """按配置检索在线歌词列表，返回 (results, backend_used)。"""
    q = str(keyword or "").strip()
    if not q:
        return [], "builtin"

    conf = settings.load_lyric_search({"lyric_search": cfg}) if cfg is not None else settings.load_lyric_search()
    enabled = list(conf.get("sources") or [s[0] for s in SOURCES])
    target_sources = enabled if source == "all" else ([source] if source in _BUILTIN_SEARCHERS else enabled)
    limit = int(conf.get("limit", 10))
    engine = str(conf.get("engine") or "auto")
    lddc_dir = str(conf.get("lddc_dir") or "")

    if engine in ("auto", "lddc"):
        info = lddc_status(lddc_dir)
        if info["available"]:
            try:
                rows = _lddc_search(q, target_sources, limit, lddc_dir)
                if rows or engine == "lddc":
                    return rows, "lddc"
            except Exception:  # noqa: BLE001
                if engine == "lddc":
                    raise
        elif engine == "lddc":
            raise RuntimeError(info["reason"])

    # 内置多源并发搜索，单源超时/异常不影响其它源返回
    grouped: dict[str, list[SearchResult]] = {s: [] for s in target_sources}
    with ThreadPoolExecutor(max_workers=max(1, min(4, len(target_sources)))) as pool:
        futs = {
            pool.submit(_BUILTIN_SEARCHERS[s], q, limit): s
            for s in target_sources if s in _BUILTIN_SEARCHERS
        }
        for fut in as_completed(futs):
            src = futs[fut]
            try:
                grouped[src] = fut.result() or []
            except Exception:  # noqa: BLE001
                grouped[src] = []

    merged: list[SearchResult] = []
    max_len = max((len(v) for v in grouped.values()), default=0)
    for idx in range(max_len):
        for s in target_sources:
            items = grouped.get(s) or []
            if idx < len(items):
                merged.append(items[idx])
    return merged, "builtin"


def fetch_lyrics(item: SearchResult, *, cfg: dict | None = None) -> LyricPayload:
    conf = settings.load_lyric_search({"lyric_search": cfg}) if cfg is not None else settings.load_lyric_search()
    engine = str(conf.get("engine") or "auto")
    lddc_dir = str(conf.get("lddc_dir") or "")
    prefer_verbatim = bool(conf.get("prefer_verbatim", True))

    if item.extra.get("_lddc_song") is not None or engine == "lddc":
        info = lddc_status(lddc_dir)
        if info["available"]:
            return _lddc_fetch(item, lddc_dir, prefer_verbatim=prefer_verbatim)
        if engine == "lddc":
            raise RuntimeError(info["reason"])

    fetcher = _BUILTIN_FETCHERS.get(item.source)
    if fetcher is None:
        raise ValueError(f"未知歌词源：{item.source}")
    try:
        payload = fetcher(item, prefer_verbatim=prefer_verbatim)
    except TypeError:
        payload = fetcher(item)
    if not prefer_verbatim:
        payload.verbatim_lines = []
    return payload


def _is_json_meta_line(line: str) -> bool:
    return line.startswith("{") and line.endswith("}")


def _clean_lrc_lines(text: str, *, keep_timestamps: bool, filter_credits: bool) -> str:
    out: list[str] = []
    for raw_line in (text or "").replace("\r\n", "\n").split("\n"):
        line = raw_line.strip()
        if not line or _HEADER_TAG_RE.match(line) or _is_json_meta_line(line):
            continue
        # 剥离逐字时间标签（<mm:ss.xx> / <offset,dur,0> / [start,dur]）
        line = _WORD_TS_RE.sub("", line).strip()
        if not line:
            continue
        m = _TS_LINE_RE.match(line)
        if m:
            stamp, body = m.group(1), m.group(2).strip()
        else:
            stamp, body = "", line
        if not body:
            continue
        if filter_credits and _CREDIT_RE.match(body):
            continue
        if keep_timestamps and stamp:
            # 同一行有多个时间戳时只取首个
            first_ts = _LRC_TIME_RE.search(stamp)
            ts_str = first_ts.group(0) if first_ts else stamp
            out.append(f"{ts_str}{body}")
        else:
            out.append(body)
    return "\n".join(out)


def clean_raw_verbatim_source(text: str, *, filter_credits: bool = True) -> str:
    """保留下载源文本与逐字标签，仅剔除 JSON 元数据行、头标签与制作人信息。"""
    out: list[str] = []
    for raw_line in (text or "").replace("\r\n", "\n").split("\n"):
        line = raw_line.strip()
        if not line or _HEADER_TAG_RE.match(line) or _is_json_meta_line(line):
            continue
        plain_chk = _WORD_TS_RE.sub("", line)
        plain_chk = _YRC_WORD_RE.sub(lambda m: m.group(3), plain_chk)
        plain_chk = _QRC_WORD_RE.sub(lambda m: m.group(1), plain_chk)
        plain_chk = _TS_LINE_RE.sub(lambda m: m.group(2), plain_chk).strip()
        if not plain_chk:
            continue
        if filter_credits and _CREDIT_RE.match(plain_chk):
            continue
        out.append(line)
    return "\n".join(out)


def postprocess_lyrics(
    payload: LyricPayload,
    *,
    keep_timestamps: bool = True,
    filter_credits: bool = True,
    trans_to_simplified: bool = False,
) -> tuple[str, str]:
    """清洗 LRC 元信息/制作人行、处理时间戳与译文繁简转换，返回 (原词, 翻译)。"""
    orig = _clean_lrc_lines(
        payload.original,
        keep_timestamps=keep_timestamps,
        filter_credits=filter_credits,
    )
    trans = _clean_lrc_lines(
        payload.translation,
        keep_timestamps=keep_timestamps,
        filter_credits=filter_credits,
    )
    if trans and trans_to_simplified:
        try:
            trans = convert.to_simplified(trans)
        except Exception:  # noqa: BLE001
            pass
    return orig, trans

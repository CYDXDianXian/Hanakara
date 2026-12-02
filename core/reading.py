"""日文注音：内置 JMdict 词表 + 可按需下载的完整词表。

词表来源：JMdict（EDRDG），CC BY-SA 4.0。
内置词表只保留常见词（25k 条，约 200KB），完整词表 227k 条，首次使用时下载构建。
注音格式与歌詞_フリガナ付き 样例一致：`{漢字|かな}`。
"""
from __future__ import annotations

import gzip
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import storage

KANJI_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
KANA_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF\u30FC\u30FB]")
RUBY_RE = re.compile(r"\{([^{}|]+)\|([^{}]+)\}")

RESOURCE_DIR = Path(__file__).resolve().parent.parent / "resources"
LIGHT_PATH = RESOURCE_DIR / "dict_light.json.gz"
FULL_PATH = storage.DATA / "reading_dict_full.json.gz"

_dict_cache: dict[str, tuple[dict[str, str], str]] = {}


def _load(path: Path, label: str) -> tuple[dict[str, str], str]:
    key = str(path)
    if key in _dict_cache:
        return _dict_cache[key]
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        entries = json.load(fh)["entries"]
    _dict_cache[key] = (entries, label)
    return _dict_cache[key]


def light_dictionary() -> tuple[dict[str, str], str]:
    return _load(LIGHT_PATH, "内置词表")


def full_dictionary() -> tuple[dict[str, str], str] | None:
    if FULL_PATH.exists():
        try:
            return _load(FULL_PATH, "完整词表")
        except (OSError, ValueError, KeyError):
            return None
    return None


def active_dictionary() -> tuple[dict[str, str], str]:
    full = full_dictionary()
    return full if full else light_dictionary()


def status() -> dict:
    light_n = len(light_dictionary()[0])
    full = full_dictionary()
    return {"light": light_n, "full": len(full[0]) if full else 0,
            "full_available": bool(full)}


def clear_cache() -> None:
    _dict_cache.clear()


# ---------------------------------------------------------------- 注音
def _split_reading(surface: str, reading: str):
    """把「词形 / 读音」拆成 前假名、汉字部分、后假名、读音部分。"""
    if not KANJI_RE.search(surface):
        return None
    i = 0
    while (i < len(surface) and i < len(reading)
           and surface[i] == reading[i] and not KANJI_RE.match(surface[i])):
        i += 1
    j = 0
    while (j < len(surface) - i and j < len(reading) - i
           and surface[-1 - j] == reading[-1 - j]
           and not KANJI_RE.match(surface[-1 - j])):
        j += 1
    end = len(surface) - j if j else len(surface)
    rend = len(reading) - j if j else len(reading)
    prefix = surface[:i]
    base = surface[i:end]
    suffix = surface[end:]
    ruby = reading[i:rend]
    if not base or not KANJI_RE.search(base) or not ruby:
        return None
    return prefix, base, suffix, ruby


def annotate_line(line: str, dictionary: dict[str, str], maxlen: int = 8) -> str:
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "{":
            close = line.find("}", i)
            if close != -1:
                out.append(line[i:close + 1])
                i = close + 1
                continue
        if not KANJI_RE.match(ch):
            out.append(ch)
            i += 1
            continue
        matched = None
        for length in range(min(maxlen, n - i), 0, -1):
            candidate = line[i:i + length]
            reading = dictionary.get(candidate)
            if not reading:
                continue
            parts = _split_reading(candidate, reading)
            if parts:
                matched = (candidate, parts)
                break
        if matched:
            candidate, (prefix, base, suffix, ruby) = matched
            out.append(f"{prefix}{{{base}|{ruby}}}{suffix}")
            i += len(candidate)
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def annotate_line_strict(line: str, dictionary: dict[str, str]) -> str:
    """严格逐字回退：只给词表里有单字读音的汉字注音。

    在线注音失败回退时使用；宁可少注音，也不把多字词整体塞进一个括号。
    这样输出始终满足「汉字逐字拆分」，并可由界面标黄提醒人工核对。
    """
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "{":
            close = line.find("}", i)
            if close != -1:
                out.append(line[i:close + 1])
                i = close + 1
                continue
        if KANJI_RE.match(ch):
            # 如果这里落在一个多字词中，整词跳过：宁可少注音，也不把
            # 多字读音强行塞给单字（例如 貴方 不能变成 {貴方|あなた}）。
            compound = None
            one_word = None
            for length in range(min(8, n - i), 1, -1):
                candidate = line[i:i + length]
                reading_text = dictionary.get(candidate)
                if not reading_text or not KANJI_RE.search(candidate):
                    continue
                if len(KANJI_RE.findall(candidate)) > 1:
                    compound = candidate
                    break
                parts = _split_reading(candidate, reading_text)
                if parts:
                    one_word = (parts, length)
                    break
            if compound:
                out.append(compound)
                i += len(compound)
                continue
            if one_word is not None:
                (prefix, base, suffix, ruby), length = one_word
                out.append(f"{prefix}{{{base}|{ruby}}}{suffix}")
                i += length
                continue
            reading_text = dictionary.get(ch)
            if reading_text:
                parts = _split_reading(ch, reading_text)
                if parts:
                    prefix, base, suffix, ruby = parts
                    out.append(f"{prefix}{{{base}|{ruby}}}{suffix}")
                    i += 1
                    continue
        out.append(ch)
        i += 1
    return "".join(out)


def annotate(text: str, dictionary: dict[str, str] | None = None) -> str:
    if dictionary is None:
        dictionary = active_dictionary()[0]
    maxlen = min(8, max((len(k) for k in dictionary), default=1))
    return "\n".join(annotate_line(line, dictionary, maxlen)
                     for line in text.split("\n"))


def strip_ruby(text: str) -> str:
    return RUBY_RE.sub(r"\1", text)


def ruby_count(text: str) -> int:
    return len(RUBY_RE.findall(text))


# ---------------------------------------------------------------- 完整词表构建
def build_full_from_jmdict(jmdict_gz: Path, out_path: Path = FULL_PATH,
                           progress=None) -> int:
    """把 JMdict_e.gz 解析成 surface→reading 的完整词表并保存。"""
    entries: dict[str, str] = {}
    with gzip.open(jmdict_gz, "rb") as fh:
        for event, elem in ET.iterparse(fh, events=("end",)):
            if elem.tag != "entry":
                continue
            reading = ""
            for r_ele in elem.findall("r_ele"):
                reb = r_ele.findtext("reb")
                if reb:
                    reading = reb.strip()
                    break
            if reading:
                for k_ele in elem.findall("k_ele"):
                    keb = k_ele.findtext("keb")
                    if not keb:
                        continue
                    keb = keb.strip()
                    if KANJI_RE.search(keb):
                        entries.setdefault(keb, reading)
            elem.clear()
            if progress is not None and len(entries) % 20000 == 0:
                progress(len(entries))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_path, "wt", encoding="utf-8", compresslevel=9) as fh:
        json.dump({"v": 1, "source": "JMdict_e", "entries": entries}, fh,
                  ensure_ascii=False, separators=(",", ":"))
    clear_cache()
    return len(entries)

"""日文注音：内置 JMdict 词表 + 可按需下载的完整词表。

词表来源：EDRDG 的 JMdict，CC BY-SA 4.0。
内置词表只保留常见词，25k 条约 200KB；完整词表 227k 条，首次使用时下载构建。
注音格式与歌詞_フリガナ付き 样例一致：`{漢字|かな}`。
"""
from __future__ import annotations

import gzip
import json
import re
import xml.etree.ElementTree as ET
import zlib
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
        except (OSError, ValueError, KeyError, TypeError, EOFError, zlib.error):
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


_GODAN_A_MAP = {
    "わ": ("う",), "か": ("く",), "が": ("ぐ",), "さ": ("す",),
    "た": ("つ",), "な": ("ぬ",), "ば": ("ぶ",), "ま": ("む",), "ら": ("る",),
}
_GODAN_I_MAP = {
    "い": ("う",), "き": ("く",), "ぎ": ("ぐ",), "し": ("す",),
    "ち": ("つ",), "に": ("ぬ",), "び": ("ぶ",), "み": ("む",), "り": ("る",),
}
_GODAN_E_MAP = {
    "え": ("う",), "け": ("く",), "げ": ("ぐ",), "せ": ("す",),
    "て": ("つ",), "ね": ("ぬ",), "べ": ("ぶ",), "め": ("む",), "れ": ("る",),
}
_GODAN_O_MAP = {
    "お": ("う",), "こ": ("く",), "ご": ("ぐ",), "そ": ("す",),
    "と": ("つ",), "の": ("ぬ",), "ぼ": ("ぶ",), "も": ("む",), "ろ": ("る",),
}
_GODAN_A_FOLLOW = (
    "ない", "なく", "なかっ", "ず", "ぬ", "ん", "れ", "られ", "せ", "させ", "さ",
)
_GODAN_I_FOLLOW = (
    "ます", "まし", "ませ", "たい", "たく", "たが", "ながら", "そう",
    "続け", "つづけ", "始め", "はじめ", "終わ", "おわ", "出", "だ",
    "込", "こ", "合", "あ", "直", "なお", "すぎ", "やす", "にく",
    "方", "かた", "かけ",
)
_GODAN_E_FOLLOW = (
    "ば", "る", "て", "た", "ない", "なく", "なかっ", "ず", "ぬ",
    "ます", "たい", "ちゃう", "てる", "てた",
)
_ICHIDAN_SUFFIXES = (
    "ない", "なく", "なかっ", "ずに", "ず", "ぬ", "て", "た", "ちゃ", "ちゃう",
    "てる", "てた", "ます", "まし", "ませ", "よう", "られ", "させ", "れ", "せ",
    "たい", "たく", "たが", "ながら", "そう", "ろ", "よ",
)
_ADJ_SUFFIXES = (
    "くない", "くなく", "かった", "かって", "ければ", "けれ", "くて",
    "くは", "くも", "くなり", "くなる", "く", "かっ", "さ",
)
_HIRAGANA_RE = re.compile(r"[\u3040-\u309F]+")


def _candidate_dict_endings(tail: str, kana_len: int | None = None) -> list[str]:
    """根据紧随汉字词干后的活用词尾，推导可能的辞书形送假名列表。"""
    out: list[str] = []
    seen: set[str] = set()

    def add(ending: str) -> None:
        if ending not in seen:
            seen.add(ending)
            out.append(ending)

    max_k = min(2, (kana_len if kana_len is not None else len(tail)) - 1)
    for k in range(max_k, -1, -1):
        prefix = tail[:k]
        rest = tail[k:]
        if not rest:
            break
        c = rest[0]
        if not ("\u3040" <= c <= "\u309f"):
            continue
        after = rest[1:]

        # 1. い形容词活用：切なく / 嬉しかった / 痛ければ / 寂しさ -> 〜い
        if rest.startswith(_ADJ_SUFFIXES):
            add(prefix + "い")

        # 2. 五段音便与て/た形
        if rest.startswith(("って", "った", "っちゃ", "っち", "っと",
                            "っちゃう", "ってる", "ってて")):
            for end in ("る", "う", "つ", "く"):
                add(prefix + end)
        elif rest.startswith(("んで", "んだ", "んじゃ")):
            for end in ("む", "ぶ", "ぬ"):
                add(prefix + end)
        elif rest.startswith(("いて", "いた", "いちゃ", "いてる")):
            add(prefix + "く")
        elif rest.startswith(("いで", "いだ")):
            add(prefix + "ぐ")
        elif rest.startswith(("して", "した", "しちゃ", "してる")):
            if k == 0:
                add("する")
            add(prefix + "す")

        # 3. 一段动词活用：え段 / い段 / 语干 + る
        if rest.startswith(_ICHIDAN_SUFFIXES):
            add(prefix + "る")

        # 4. 五段动词各活用行，限定后续助动词/粒子条件以防误匹配助词
        if c in _GODAN_A_MAP and after.startswith(_GODAN_A_FOLLOW):
            for end in _GODAN_A_MAP[c]:
                add(prefix + end)
        if c in _GODAN_I_MAP and after.startswith(_GODAN_I_FOLLOW):
            for end in _GODAN_I_MAP[c]:
                add(prefix + end)
        if c in _GODAN_E_MAP and after.startswith(_GODAN_E_FOLLOW):
            for end in _GODAN_E_MAP[c]:
                add(prefix + end)
        if c in _GODAN_O_MAP and after.startswith("う"):
            for end in _GODAN_O_MAP[c]:
                add(prefix + end)

    return out


def _deconjugate_lookup(line: str, pos: int, dictionary: dict[str, str],
                        max_kanji: int = 3) -> tuple[str, str] | None:
    """当词表无活用形精确词条时，回退还原日语动词/形容词辞书形并提取汉字读音。"""
    n = len(line)
    max_k = 0
    while pos + max_k < n and max_k < max_kanji and KANJI_RE.match(line[pos + max_k]):
        max_k += 1
    if max_k <= 0:
        return None

    for k_len in range(max_k, 0, -1):
        stem = line[pos:pos + k_len]
        tail_m = _HIRAGANA_RE.match(line, pos + k_len)
        if not tail_m:
            continue
        kana_tail = tail_m.group(0)[:8]
        # 保留后续汉字（如「走り出す」「言い方」）供 _GODAN_I_FOLLOW 复合词匹配
        tail = line[pos + k_len:pos + k_len + max(8, len(kana_tail))]
        # 特例：カ变动词「来る」依后续假名定读音
        if stem == "来":
            if kana_tail.startswith(("ない", "なく", "なかっ", "よう", "られ", "させ", "い")):
                return stem, "こ"
            if kana_tail.startswith(("て", "た", "ます", "まし", "たい", "ちゃ")):
                return stem, "き"
        for ending in _candidate_dict_endings(tail, len(kana_tail)):
            candidate = stem + ending
            reading = dictionary.get(candidate)
            if not reading:
                continue
            parts = _split_reading(candidate, reading)
            if not parts:
                continue
            prefix, base, _suffix, ruby = parts
            if not prefix and base == stem:
                return base, ruby
    return None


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
        # 若未命中或仅命中不带送假名的单字名词，先尝试活用词形还原，避免把「言えない」标成「言|げん」
        if matched is None or (len(matched[0]) == 1 and i + 1 < n
                               and bool(_HIRAGANA_RE.match(line[i + 1]))):
            deconj = _deconjugate_lookup(line, i, dictionary)
            if deconj is not None:
                base, ruby = deconj
                out.append(f"{{{base}|{ruby}}}")
                i += len(base)
                continue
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
    输出始终满足「汉字逐字拆分」，并可由界面标黄提醒人工核对。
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
            # 多字读音强行塞给单字，例如 貴方 不能变成 {貴方|あなた}。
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
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=9) as fh:
        json.dump({"v": 1, "source": "JMdict_e", "entries": entries}, fh,
                  ensure_ascii=False, separators=(",", ":"))
    tmp_path.replace(out_path)
    clear_cache()
    return len(entries)

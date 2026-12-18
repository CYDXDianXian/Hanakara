"""ASS 读写与卡拉OK音节解析，③④共用。

只保留本工具需要的字段：Script Info、样式表、事件表；
行内其余未知标签原样保留。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

TIME_RE = re.compile(r"^\s*(\d+):(\d{1,2}):(\d{1,2})[.:](\d{1,3})\s*$")
TAG_RE = re.compile(r"\{([^{}]*)\}")
K_TAG_RE = re.compile(r"\\[kK]([fo]?)(\d+)")

STYLE_FIELDS = [
    "Name", "Fontname", "Fontsize", "PrimaryColour", "SecondaryColour",
    "OutlineColour", "BackColour", "Bold", "Italic", "Underline",
    "StrikeOut", "ScaleX", "ScaleY", "Spacing", "Angle", "BorderStyle",
    "Outline", "Shadow", "Alignment", "MarginL", "MarginR", "MarginV",
    "Encoding",
]
EVENT_FIELDS = ["Layer", "Start", "End", "Style", "Name", "MarginL",
                "MarginR", "MarginV", "Effect", "Text"]


def parse_time(text: str) -> int:
    match = TIME_RE.match(text)
    if not match:
        raise ValueError(f"bad ASS time: {text!r}")
    h, m, s, frac = match.groups()
    frac_ms = int(frac.ljust(3, "0")[:3])
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + frac_ms


def format_time(ms: int) -> str:
    ms = max(0, int(ms))
    total_s, milli = divmod(ms, 1000)
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}.{milli // 10:02d}"


@dataclass
class Style:
    values: dict[str, str]

    @property
    def name(self) -> str:
        return self.values.get("Name", "")

    def clone(self, new_name: str) -> "Style":
        values = dict(self.values)
        values["Name"] = new_name
        return Style(values)


@dataclass
class Event:
    layer: int = 0
    start: int = 0
    end: int = 0
    style: str = "Default"
    name: str = ""
    margin_l: int = 0
    margin_r: int = 0
    margin_v: int = 0
    effect: str = ""
    text: str = ""
    comment: bool = False


@dataclass
class AssFile:
    info: dict[str, str] = field(default_factory=dict)
    extra_info: list[str] = field(default_factory=list)
    styles: list[Style] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)

    def style(self, name: str) -> Style | None:
        for st in self.styles:
            if st.name == name:
                return st
        return None

    def ensure_style(self, name: str, template: str = "Default") -> Style:
        found = self.style(name)
        if found:
            return found
        base = self.style(template) or (self.styles[0] if self.styles else None)
        if base is None:
            raise ValueError("样式表为空")
        st = base.clone(name)
        self.styles.append(st)
        return st


# ---------------------------------------------------------------- 载入/保存
def load(path: str | Path) -> AssFile:
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    doc = AssFile()
    section = ""
    style_format: list[str] = STYLE_FIELDS
    event_format: list[str] = EVENT_FIELDS
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        stripped = line.strip()
        match = re.match(r"^\s*\[([^\]]+)\]\s*$", line)
        if match:
            section = match.group(1).strip().lower()
            continue
        if not stripped or line.lstrip().startswith(";"):
            if section == "script info" and stripped:
                doc.extra_info.append(stripped)
            continue
        # 允许 BOM / 首尾空格 / 缩进后的 Format:、Style:、Dialogue:。
        head = stripped.lower()
        if section == "script info":
            if ":" in stripped:
                key, value = stripped.split(":", 1)
                doc.info[key.strip()] = value.strip()
            continue
        if section in ("v4+ styles", "v4 styles"):
            if head.startswith("format:"):
                style_format = [p.strip() for p in
                                stripped.split(":", 1)[1].split(",")]
            elif head.startswith("style:"):
                values_text = stripped.split(":", 1)[1]
                parts = [p.strip() for p in
                         values_text.split(",", len(style_format) - 1)]
                if len(parts) == len(style_format):
                    doc.styles.append(Style(dict(zip(style_format, parts))))
            continue
        if section == "events":
            if head.startswith("format:"):
                event_format = [p.strip() for p in
                                stripped.split(":", 1)[1].split(",")]
            elif head.startswith(("dialogue:", "comment:")):
                comment = head.startswith("comment:")
                parts = stripped.split(":", 1)[1].split(
                    ",", len(event_format) - 1)
                if len(parts) != len(event_format):
                    continue
                data = dict(zip(event_format, parts))
                doc.events.append(Event(
                    layer=int(float(data.get("Layer", 0) or 0)),
                    start=parse_time(data.get("Start", "0:00:00.00")),
                    end=parse_time(data.get("End", "0:00:00.00")),
                    style=data.get("Style", "Default").strip(),
                    name=data.get("Name", "").strip(),
                    margin_l=int(float((data.get("MarginL") or "0").strip() or 0)),
                    margin_r=int(float((data.get("MarginR") or "0").strip() or 0)),
                    margin_v=int(float((data.get("MarginV") or "0").strip() or 0)),
                    effect=data.get("Effect", ""),
                    text=data.get("Text", ""),
                    comment=comment,
                ))
    return doc


def read_play_res(path: str | Path) -> tuple[int, int] | None:
    """快速读取 ASS [Script Info] 的 PlayResX / PlayResY，仅扫头部，不加载全部事件。"""
    p = Path(path)
    if not p.is_file():
        return None
    w = h = 0
    in_info = False
    try:
        with p.open("r", encoding="utf-8-sig", errors="replace") as f:
            for idx, raw in enumerate(f):
                if idx > 200:
                    break
                line = raw.strip()
                if not line or line.startswith(";"):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    sec = line[1:-1].strip().lower()
                    if sec == "script info":
                        in_info = True
                        continue
                    if in_info:
                        break
                    continue
                if not in_info or ":" not in line:
                    continue
                key, val = line.split(":", 1)
                k = key.strip().lower()
                if k == "playresx":
                    try:
                        w = int(float(val.strip()))
                    except ValueError:
                        pass
                elif k == "playresy":
                    try:
                        h = int(float(val.strip()))
                    except ValueError:
                        pass
                if w > 0 and h > 0:
                    return w, h
    except OSError:
        return None
    return (w, h) if (w > 0 and h > 0) else None


def save(doc: AssFile, path: str | Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    lines = ["[Script Info]"]
    if "ScriptType" not in doc.info:
        lines.append("ScriptType: v4.00+")
    preferred = ["ScriptType", "PlayResX", "PlayResY", "WrapStyle", "ScaledBorderAndShadow"]
    for key in preferred:
        if key in doc.info:
            lines.append(f"{key}: {doc.info[key]}")
    for key, value in doc.info.items():
        if key not in preferred:
            lines.append(f"{key}: {value}")
    lines.extend(doc.extra_info)
    lines += ["", "[V4+ Styles]",
              "Format: " + ", ".join(STYLE_FIELDS)]
    for style in doc.styles:
        values = []
        for key in STYLE_FIELDS:
            val = str(style.values.get(key, "0"))
            if key in ("Name", "Fontname"):
                val = val.replace(",", " ").replace("\r", "").replace("\n", "")
            values.append(val)
        lines.append("Style: " + ",".join(values))
    lines += ["", "[Events]",
              "Format: " + ", ".join(EVENT_FIELDS)]
    for ev in doc.events:
        prefix = "Comment" if ev.comment else "Dialogue"
        style_name = str(ev.style).replace(",", " ").replace("\r", "").replace("\n", "")
        actor_name = str(ev.name).replace(",", " ").replace("\r", "").replace("\n", "")
        effect_name = str(ev.effect).replace(",", " ").replace("\r", "").replace("\n", "")
        ev_text = str(ev.text).replace("\r\n", r"\N").replace("\r", r"\N").replace("\n", r"\N")
        lines.append(
            f"{prefix}: {ev.layer},{format_time(ev.start)},{format_time(ev.end)},"
            f"{style_name},{actor_name},{ev.margin_l},{ev.margin_r},{ev.margin_v},"
            f"{effect_name},{ev_text}")
    Path(path).write_text("\ufeff" + "\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 卡拉OK
def parse_karaoke(text: str) -> list[dict]:
    """把 ASS 文本拆成音节：dur(厘秒), text(base|furi 原文), base, furi。"""
    syllables: list[dict] = []
    current: dict | None = None
    pos = 0
    for match in TAG_RE.finditer(text):
        plain = text[pos:match.start()]
        if plain:
            if current is None:
                current = {"dur": 0, "text": ""}
            current["text"] += plain
        tag = match.group(1)
        kms = list(K_TAG_RE.finditer(tag))
        if kms:
            for km in kms:
                if current is not None:
                    syllables.append(current)
                current = {"dur": int(km.group(2)), "text": ""}
        elif current is None:
            current = {"dur": 0, "text": ""}
        pos = match.end()
    tail = text[pos:]
    if current is not None:
        current["text"] += tail
        syllables.append(current)
    elif tail:
        syllables.append({"dur": 0, "text": tail})
    for syl in syllables:
        base, sep, furi = syl["text"].partition("|")
        syl["base"] = base
        syl["furi"] = furi if sep else ""
    return syllables


def build_karaoke(syllables: list[dict]) -> str:
    out = []
    for syl in syllables:
        base = syl.get("base", "")
        furi = syl.get("furi", "")
        body = f"{base}|{furi}" if furi else base
        out.append(f"{{\\k{int(syl.get('dur', 0))}}}{body}")
    return "".join(out)


def total_k(syllables: list[dict]) -> int:
    return sum(int(s.get("dur", 0)) for s in syllables)

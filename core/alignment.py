"""③ 编辑时轴的数据模型：行 / 音节 / 时间。

对外只暴露纯 dict，方便直接存 project.json 的 artifacts.align：
{
  "created": 0.0,
  "pages": [
    {"name": "主词", "lines": [
       {"text": "{漢|かん}...",   # ② 出来的注音原文，不含时间戳
        "plain": "漢...",         # 去掉注音后的可读文本
        "start": 11630, "end": 13260,
        "units": [{"base": "漢", "furi": "かん", "dur": 16}, ...]}
    ]}
  ]
}
"""
from __future__ import annotations

import copy
import re
import time
from pathlib import Path

from . import assfile, projects, singers, timing

TS_PREFIX = re.compile(r"^\s*\[(\d{1,3}):(\d{2})(?:[.:](\d{2,3}))?\]")
ANNOT_RE = timing.ANNOT_RE


def parse_timestamp(raw: str) -> tuple[int | None, str]:
    match = TS_PREFIX.match(raw)
    if not match:
        return None, raw.strip()
    frac = (match.group(3) or "0").ljust(3, "0")[:3]
    ms = (int(match.group(1)) * 60 + int(match.group(2))) * 1000 + int(frac)
    return ms, raw[match.end():].strip()


def plain_text(text: str) -> str:
    """去掉注音标记和时间戳，得到这行真正显示的字。"""
    _, body = parse_timestamp(text)
    body = ANNOT_RE.sub(lambda m: m.group(1), body)
    return body.strip()


def unit_segment(unit: dict) -> str:
    if unit.get("marker"):
        return str(unit["marker"])
    base = unit.get("base", "")
    furi = unit.get("furi", "")
    if furi:
        return f"{base}|{furi}"
    return base


def segments_to_units(segments: list[str]) -> list[dict]:
    units: list[dict] = []
    for segment in segments:
        if segment in ("", "#|", "#"):
            units.append({"base": "", "furi": "", "marker": segment})
            continue
        base, sep, furi = segment.partition("|")
        if sep:
            furi = furi.lstrip("<")
        units.append({"base": base or "#", "furi": furi if sep else ""})
    return units or [{"base": "", "furi": ""}]


def apply_durations(units: list[dict], start: int, end: int) -> None:
    durations = timing.distribute_durations(units, start, end)
    for unit, dur in zip(units, durations):
        unit["dur"] = int(dur)


def apply_verbatim_to_units(units: list[dict], vline: dict) -> tuple[int, int]:
    """将在线检索得到的逐字毫秒时间映射到 units，units 可能已带注音；返回 (start, end)。"""
    words = vline.get("words") or []
    start = int(vline.get("start", 0))
    end = int(vline.get("end", start))
    if end <= start and words:
        start = int(words[0].get("start", 0))
        end = int(words[-1].get("start", start)) + int(words[-1].get("dur", 0))
    if end <= start:
        end = start + max(1000, len(units) * 200)
        apply_durations(units, start, end)
        return start, end

    word_chars: list[str] = []
    char_durs: list[float] = []
    char_gaps_before: list[int] = []
    prev_end: int | None = None
    for w in words:
        w_text = str(w.get("text") or "")
        if not w_text:
            continue
        w_start = int(w.get("start", start))
        w_dur = max(0, int(w.get("dur", 0)))
        gap_ms = 0
        if prev_end is not None and w_start - prev_end >= 80:
            gap_ms = w_start - prev_end
        per = float(w_dur) / len(w_text)
        for ci, ch in enumerate(w_text):
            word_chars.append(ch)
            char_durs.append(per)
            char_gaps_before.append(gap_ms if ci == 0 else 0)
        prev_end = w_start + w_dur

    pos = 0
    total_chars = len(word_chars)
    new_units: list[dict] = []
    i = 0
    while i < len(units):
        u = units[i]
        if u.get("marker"):
            u["dur"] = 0
            new_units.append(u)
            i += 1
            continue
        base = str(u.get("base") or "")
        if not base or base == "#":
            u["dur"] = 0
            new_units.append(u)
            i += 1
            continue

        group = [i]
        j = i + 1
        while j < len(units) and not units[j].get("marker") and units[j].get("base") == "#":
            group.append(j)
            j += 1

        ms_acc = 0.0
        gap_before_group = 0
        for bi, ch in enumerate(base):
            while pos < total_chars and word_chars[pos].isspace() and not ch.isspace():
                if bi == 0 and gap_before_group == 0:
                    gap_before_group = max(gap_before_group, char_gaps_before[pos])
                pos += 1
            if ch.isspace() and pos < total_chars and not word_chars[pos].isspace():
                continue
            if pos < total_chars:
                if bi == 0:
                    gap_before_group = max(gap_before_group, char_gaps_before[pos])
                ms_acc += char_durs[pos]
                pos += 1

        if gap_before_group >= 80 and new_units:
            new_units.append({
                "base": "",
                "furi": "",
                "dur": max(8, int(round(gap_before_group / 10.0))),
            })

        group_cs = max(len(group), int(round(ms_acc / 10.0))) if ms_acc > 0 else 0
        q, rem = divmod(group_cs, len(group))
        for rank, gidx in enumerate(group):
            units[gidx]["dur"] = q + (1 if rank < rem else 0)
            new_units.append(units[gidx])
        i = j

    units[:] = new_units
    total_cs = max(1, int(round((end - start) / 10.0)))
    scale_durations(units, total_cs)
    return start, end


def refresh_plain(line: dict) -> None:
    line["plain"] = "".join(
        u.get("base", "") for u in line.get("units", []) if u.get("base") != "#"
    ) or line.get("plain", "")


def line_text_from_units(line: dict) -> str:
    """把 units 还原成 ② 的 {base|furi} 形式，# 续段变成 {#|furi}。"""
    out: list[str] = []
    for unit in line.get("units", []):
        base = unit.get("base", "")
        furi = unit.get("furi", "")
        if furi:
            out.append(f"{{{base}|{furi}}}")
        else:
            out.append(base)
    return "".join(out)


def _normalize_page(page: dict) -> dict:
    lines = []
    for line in page.get("lines") or []:
        units = []
        for u in line.get("units") or []:
            unit: dict = {
                "base": str(u.get("base", "")),
                "furi": str(u.get("furi", "")),
                "dur": int(u.get("dur", 0)),
            }
            if "marker" in u and isinstance(u.get("marker"), str):
                unit["marker"] = u["marker"]
            actor = str(u.get("actor") or "").strip()
            if actor:
                unit["actor"] = actor
            for extra_key in ("issue", "issues", "confidence", "reason"):
                if extra_key in u and u.get(extra_key) is not None:
                    unit[extra_key] = copy.deepcopy(u[extra_key])
            units.append(unit)
        start = int(line.get("start", 0))
        end = int(line.get("end", start))
        if end <= start:
            end = start + max(1000, len(units) * 200)
        if not any(int(u.get("dur", 0)) for u in units):
            apply_durations(units, start, end)
        text = str(line.get("text") or "")
        plain = str(line.get("plain") or plain_text(text) or "".join(
            u.get("base", "") for u in units if u.get("base") != "#"))
        out = {"text": text, "plain": plain, "start": start,
               "end": end, "units": units}
        # ⑤ 的演唱者标注存在行上；normalize 不能把它丢掉，否则模板链路拿不到。
        for key in ("actor", "singer"):
            value = str(line.get(key) or "").strip()
            if value:
                out[key] = value
        # 翻译视图的逐字演唱者标注，与翻译字符一一对应；空串表示沿用行 actor。
        trans_actors = line.get("translation_actors")
        if isinstance(trans_actors, list) and trans_actors:
            out["translation_actors"] = [
                str(value or "").strip() for value in trans_actors]
        lines.append(out)
    return {"name": str(page.get("name") or "主词"), "lines": lines}


def normalize(artifact: dict | None) -> dict | None:
    if not isinstance(artifact, dict) or not artifact.get("pages"):
        return None
    pages = [_normalize_page(p) for p in artifact["pages"] if isinstance(p, dict)]
    if not pages:
        return None
    return {"created": float(artifact.get("created", time.time())), "pages": pages}


def _source_pages(project: dict) -> list[dict]:
    """所有导入歌词页，包括主词、对唱、和声等，空页也保留。

    ② 的注音结果只覆盖实际注音过的页；其它页直接回退到 ① 的原词，
    不能因为某一页没有注音/为空就把整页从 ④⑤ 的轨道里丢掉。
    """
    reading = (project.get("artifacts") or {}).get("reading") or {}
    read_by_name: dict[str, str] = {}
    for page in reading.get("pages") or []:
        name = str(page.get("name") or "主词")
        text = str(page.get("text") or "")
        if text.strip():
            read_by_name[name] = text
    lyrics = project.get("lyrics") or {}
    pages: list[dict] = []
    for i, page in enumerate(lyrics.get("pages") or []):
        name = str(page.get("name") or ("主词" if i == 0 else f"页{i + 1}"))
        text = read_by_name.get(name)
        if text is None:
            text = str(page.get("original") or "")
        pages.append({
            "name": name,
            "source": text,
            "verbatim": page.get("verbatim") or [],
        })
    if not pages:
        for page in reading.get("pages") or []:
            pages.append({"name": page.get("name") or "主词",
                          "source": page.get("text") or ""})
    if not pages and (lyrics.get("raw") or "").strip():
        pages.append({"name": "主词", "source": lyrics["raw"]})
    return pages


def _build_source_page(page: dict) -> dict:
    parsed: list[dict] = []
    for raw in (page["source"] or "").splitlines():
        if not raw.strip():
            continue
        start, body = parse_timestamp(raw)
        if not body:
            continue
        parsed.append({"start": start, "text": body})
    if not parsed:
        return {"name": page.get("name") or "主词", "lines": []}
    vlines = [v for v in (page.get("verbatim") or []) if isinstance(v, dict) and v.get("words")]
    by_plain: dict[str, list[tuple[int, dict]]] = {}
    for vidx, vl in enumerate(vlines):
        key = re.sub(r"\s+", "", str(vl.get("plain") or ""))
        if key:
            by_plain.setdefault(key, []).append((vidx, vl))
    used_vlines: set[int] = set()

    def _match_verbatim(idx: int, body_text: str) -> dict | None:
        key = re.sub(r"\s+", "", plain_text(body_text))
        bucket = by_plain.get(key)
        while bucket:
            vidx, vl = bucket.pop(0)
            if vidx not in used_vlines:
                used_vlines.add(vidx)
                return vl
        if len(vlines) == len(parsed) and 0 <= idx < len(vlines) and idx not in used_vlines:
            used_vlines.add(idx)
            return vlines[idx]
        return None

    if not any(item["start"] is not None for item in parsed):
        # 没有 LRC 行时间戳，但若带逐字歌词，仍可还原精准起点与每字 k 时长；否则恢复 Aegisub 默认 0:00-0:05
        lines_out = []
        for idx, item in enumerate(parsed):
            units = timing.line_to_units(item["text"])
            vl = _match_verbatim(idx, item["text"])
            if vl is not None:
                start, end = apply_verbatim_to_units(units, vl)
            else:
                start, end = 0, 5000
                apply_durations(units, start, end)
            lines_out.append({
                "text": item["text"],
                "plain": plain_text(item["text"]),
                "start": start, "end": end,
                "units": units,
            })
        return {"name": page.get("name") or "主词", "lines": lines_out}

    # 先给没有时间戳的行估一个起点
    starts: list[int] = []
    running = 0
    for item in parsed:
        if item["start"] is not None:
            running = int(item["start"])
        starts.append(running)
        plain = plain_text(item["text"])
        running += max(1400, len(plain) * 220)

    lines_out = []
    for i, item in enumerate(parsed):
        units = timing.line_to_units(item["text"])
        vl = _match_verbatim(i, item["text"])
        if vl is not None:
            start, end = apply_verbatim_to_units(units, vl)
        else:
            start = starts[i]
            if i + 1 < len(starts):
                end = max(start + 400, starts[i + 1] - 200)
            else:
                plain = plain_text(item["text"])
                end = start + max(1800, len(plain) * 240)
            apply_durations(units, start, end)
        lines_out.append({
            "text": item["text"],
            "plain": plain_text(item["text"]),
            "start": start, "end": end,
            "units": units,
        })
    return {"name": page.get("name") or "主词", "lines": lines_out}


def build(project: dict) -> dict:
    """保留已有时间轴，同时补齐后来新增的歌词页，空页也不丢。"""
    existing = normalize((project.get("artifacts") or {}).get("align"))
    existing_by_name: dict[str, dict] = {}
    if existing:
        for page in existing.get("pages") or []:
            existing_by_name[str(page.get("name") or "主词")] = page

    pages_out: list[dict] = []
    source_names: set[str] = set()
    for src_page in _source_pages(project):
        name = str(src_page.get("name") or "主词")
        source_names.add(name)
        old = existing_by_name.get(name)
        if old is None or not (old.get("lines") or []):
            pages_out.append(_build_source_page(src_page))
        else:
            pages_out.append(old)
    # 已有 align 的页面即使 ① 里暂时清空也保留，不可删除
    for page in (existing or {}).get("pages") or []:
        name = str(page.get("name") or "主词")
        if name not in source_names:
            pages_out.append(page)
    if not pages_out:
        pages_out = [{"name": "主词", "lines": []}]
    # 单演唱者工程：所有行默认该演唱者；多人行行级留空、逐音标注。
    singers.normalize_pages(pages_out, singers.default_actor(project))
    return {"created": (existing or {}).get("created", time.time()),
            "pages": pages_out}


def build_page_from_verbatim(project: dict, page_index: int = 0) -> dict | None:
    """用最新 ② 注音或 ① 原词，配合 ① verbatim 逐字轴重建指定页 align 数据。"""
    if not project:
        return None
    src_pages = _source_pages(project)
    if not (0 <= int(page_index) < len(src_pages)):
        return None
    artifact = build(project)
    pages_out = artifact.get("pages") or []
    rebuilt = _build_source_page(src_pages[int(page_index)])
    if 0 <= int(page_index) < len(pages_out):
        old_lines = pages_out[int(page_index)].get("lines") or []
        new_lines = rebuilt.get("lines") or []
        if len(old_lines) == len(new_lines):
            for old_l, new_l in zip(old_lines, new_lines):
                for key in ("actor", "singer", "translation_actors"):
                    if old_l.get(key) and not new_l.get(key):
                        new_l[key] = copy.deepcopy(old_l[key])
        pages_out[int(page_index)] = rebuilt
    else:
        pages_out.append(rebuilt)
    singers.normalize_pages(pages_out, singers.default_actor(project))
    project.setdefault("artifacts", {})["align"] = artifact
    return artifact


def reset_page_defaults(project: dict, page_index: int,
                        start: int = 0, end: int = 5000) -> bool:
    """把新建页恢复成 Aegisub 新行默认区间 0:00.00–0:05.00。

    已经是默认值时不改动工程、不写盘，避免每次进「手动补时轴」都白存一次。
    """
    artifact = build(project)
    pages = artifact.get("pages") or []
    if not (0 <= int(page_index) < len(pages)):
        return False
    page = pages[int(page_index)]
    start, end = int(start), int(end)
    changed = False
    for line in page.get("lines") or []:
        old_units = line.get("units") or []
        old_durs = tuple(int(u.get("dur", 0)) for u in old_units)
        old_start = int(line.get("start", 0))
        old_end = int(line.get("end", 0))
        units = copy.deepcopy(old_units)
        if not units:
            units = timing.line_to_units(line.get("text") or "")
            changed = True
        apply_durations(units, start, end)
        new_durs = tuple(int(u.get("dur", 0)) for u in units)
        if old_start != start or old_end != end or old_durs != new_durs:
            changed = True
        line["units"] = units
        line["start"], line["end"] = start, end
        refresh_plain(line)
    if changed:
        project.setdefault("artifacts", {})["align"] = artifact
    return changed


def clone_pages(pages: list[dict]) -> list[dict]:
    return copy.deepcopy(pages)


# ---------------------------------------------------------------- ③ 输出 ASS
TEMPLATE = Path(__file__).resolve().parent.parent / "resources" / "template_k1k2.ass"
PLAY_RES = (1920, 1080)


def _default_style() -> assfile.Style:
    try:
        doc = assfile.load(TEMPLATE)
        found = doc.style("Default")
        if found is not None:
            return assfile.Style(dict(found.values))
    except (OSError, ValueError):
        pass
    return assfile.Style({
        "Name": "Default", "Fontname": "Source Han Serif", "Fontsize": "71",
        "PrimaryColour": "&H00FFFFFF", "SecondaryColour": "&H000000FF",
        "OutlineColour": "&H00000000", "BackColour": "&H00000000",
        "Bold": "0", "Italic": "0", "Underline": "0", "StrikeOut": "0",
        "ScaleX": "100", "ScaleY": "100", "Spacing": "0", "Angle": "0",
        "BorderStyle": "1", "Outline": "1.99999", "Shadow": "1.99999",
        "Alignment": "2", "MarginL": "11", "MarginR": "11",
        "MarginV": "101", "Encoding": "1",
    })


def to_ass(artifact: dict) -> assfile.AssFile:
    """③ 原时轴 ASS：Default 单样式，逐音 \\k，base|furi，不加引导/尾随空 k。"""
    doc = assfile.AssFile()
    doc.info.update({"ScriptType": "v4.00+", "PlayResX": str(PLAY_RES[0]),
                     "PlayResY": str(PLAY_RES[1]), "WrapStyle": "0",
                     "ScaledBorderAndShadow": "yes"})
    doc.styles = [_default_style()]
    events: list[assfile.Event] = []
    for page in artifact.get("pages") or []:
        for line in page.get("lines") or []:
            units = line.get("units") or []
            durations = [max(0, int(u.get("dur", 0))) for u in units]
            if sum(durations) <= 0:
                durations = timing.distribute_durations(
                    units, int(line.get("start", 0)), int(line.get("end", 0)))
            for unit, d in zip(units, durations):
                unit["dur"] = d
            text = units_to_karaoke_text(units)
            events.append(assfile.Event(
                start=int(line.get("start", 0)), end=int(line.get("end", 0)),
                style="Default", effect="karaoke", text=text))
    events.sort(key=lambda e: (e.start, e.end))
    doc.events = events
    return doc


def write_ass(project: dict, artifact: dict, filename: str = "timing.ass") -> str:
    """把 ③ 结果写到 <project>/work/timing.ass，返回相对 work 的文件名。"""
    work = projects.workdir(project)
    path = work / filename
    assfile.save(to_ass(artifact), path)
    return path.name


# ---------------------------------------------------------------- 完整 k 文本
K_RE = re.compile(r"\{\\[kK](?:[fo]?)(\d+)\}([^{}]*)")
SEG_RE = re.compile(r"([^{}]*)(?:\\[kK](?:[fo]?)(\d+))?")
_TAG_BLOCK_RE = re.compile(r"\{([^{}]*)\}")
_K_TAG_INNER_RE = re.compile(r"\\[kK](?:[fo]?)(\d+)")
_ACTOR_TAG_INNER_RE = re.compile(r"\\-([^\\}]*)")


def units_to_karaoke_text(units: list[dict]) -> str:
    out = []
    for unit in units:
        dur = max(0, int(unit.get("dur", 0)))
        marker = unit.get("marker")
        if marker:
            out.append(f"{{\\k{dur}}}{marker}")
            continue
        base = unit.get("base", "")
        furi = unit.get("furi", "")
        body = f"{base}|{furi}" if furi else base
        out.append(f"{{\\k{dur}}}{body}")
    return "".join(out)


def line_to_karaoke_text(line: dict) -> str:
    return units_to_karaoke_text(line.get("units") or [])


def _make_parsed_unit(dur: int, body: str, actor: str) -> dict:
    if body in ("", "#|", "#"):
        unit: dict = {"base": "", "furi": "", "marker": body, "dur": int(dur)}
    else:
        base, sep, furi = body.partition("|")
        unit = {
            "base": base,
            "furi": furi.lstrip("<") if sep else "",
            "dur": int(dur),
        }
    if actor:
        unit["actor"] = actor
    return unit


def parse_karaoke_text(text: str) -> list[dict] | None:
    """把 {\\kX}base|furi... 解析回 units，兼容 \\kf/\\ko/\\K 与 \\-actor；无 k 标签返回 None。"""
    text = str(text or "")
    units: list[dict] = []
    found_k = False
    pending_actor = ""
    current_dur: int | None = None
    current_body: list[str] = []
    current_actor = ""
    pos = 0

    for match in _TAG_BLOCK_RE.finditer(text):
        plain = text[pos:match.start()]
        if plain:
            if current_dur is None:
                current_dur = 0
                current_actor = pending_actor
            current_body.append(plain)
        block = match.group(1)
        am = _ACTOR_TAG_INNER_RE.search(block)
        has_actor = am is not None
        block_actor = am.group(1).strip() if has_actor else ""
        kms = list(_K_TAG_INNER_RE.finditer(block))
        if kms:
            found_k = True
            for km_idx, km in enumerate(kms):
                if current_dur is not None:
                    units.append(_make_parsed_unit(
                        current_dur, "".join(current_body), current_actor))
                current_dur = int(km.group(1))
                current_body = []
                if has_actor and km_idx == 0:
                    current_actor = block_actor
                    pending_actor = ""
                else:
                    current_actor = pending_actor
        elif has_actor:
            if current_dur is not None and not current_body:
                current_actor = block_actor
            else:
                pending_actor = block_actor
        pos = match.end()

    if not found_k:
        return None
    tail = text[pos:]
    if current_dur is not None:
        if tail:
            current_body.append(tail)
        units.append(_make_parsed_unit(
            current_dur, "".join(current_body), current_actor))
    return units or None


def scale_durations(units: list[dict], total_cs: int) -> None:
    """行边界拖动后，按比例缩放各音时长，保留相对 k 值与 k=0 空 K。"""
    if not units:
        return
    total_cs = max(0, int(total_cs))
    old_durs = [max(0, int(u.get("dur", 0))) for u in units]
    old = sum(old_durs)
    if old <= 0:
        targets = [i for i, u in enumerate(units)
                   if not u.get("marker") and (u.get("base") or u.get("furi"))]
        if not targets:
            targets = list(range(len(units)))
        base_dur, extra = divmod(total_cs, len(targets))
        for unit in units:
            unit["dur"] = 0
        for rank, idx in enumerate(targets):
            units[idx]["dur"] = base_dur + (1 if rank < extra else 0)
        return

    scaled = [0 if d == 0 else max(0, round(d * total_cs / old))
              for d in old_durs]
    diff = total_cs - sum(scaled)
    if diff > 0:
        target_idx = next(
            (i for i in range(len(units) - 1, -1, -1) if old_durs[i] > 0),
            len(units) - 1,
        )
        scaled[target_idx] += diff
    elif diff < 0:
        for floor_val in (1, 0):
            if diff >= 0:
                break
            for i in range(len(scaled) - 1, -1, -1):
                if diff >= 0:
                    break
                if scaled[i] <= floor_val:
                    continue
                take = min(scaled[i] - floor_val, -diff)
                if take > 0:
                    scaled[i] -= take
                    diff += take
    for unit, dur in zip(units, scaled):
        unit["dur"] = int(dur)

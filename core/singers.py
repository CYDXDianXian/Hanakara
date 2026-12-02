"""演唱者配色库：本地 data/singers.json + 新建工程自动匹配。"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from pathlib import Path

from . import storage

SINGERS_PATH = storage.DATA / "singers.json"

DEFAULT_SINGERS = [
    {
        "name": "天音かなた",
        "aliases": ["天音彼方", "天音", "かなた", "Kanata"],
        "primary": "&H00E57C36&",
        "secondary": "&H000000FF&",
        "outline": "&H00000000&",
        "shadow": "&H80000000&",
    },
    {
        "name": "星街すいせい",
        "aliases": ["星街彗星", "すいせい", "Suisei"],
        "primary": "&H00ECAC7B&",
        "secondary": "&H000000FF&",
        "outline": "&H00000000&",
        "shadow": "&H80000000&",
    },
    {
        "name": "AZKi",
        "aliases": ["アズキ"],
        "primary": "&H008936FA&",
        "secondary": "&H000000FF&",
        "outline": "&H00000000&",
        "shadow": "&H80000000&",
    },
    {
        "name": "ときのそら",
        "aliases": ["时乃空", "そら", "Sora"],
        "primary": "&H00FB692A&",
        "secondary": "&H000000FF&",
        "outline": "&H00000000&",
        "shadow": "&H80000000&",
    },
]

_PUNCT_RE = re.compile(r"[\s\-_·・/\\().,，。!！?？:：;；\[\]【】『』「」]+")


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text or "")).lower()
    return _PUNCT_RE.sub("", text)


def _record(raw: dict) -> dict:
    aliases = raw.get("aliases") or []
    if isinstance(aliases, str):
        aliases = re.split(r"[,，、;；\s]+", aliases)
    aliases = [str(a).strip() for a in aliases if str(a).strip()]
    return {
        "name": str(raw.get("name") or "").strip(),
        "aliases": aliases,
        "primary": str(raw.get("primary") or "&H00FFFFFF&"),
        "secondary": str(raw.get("secondary") or "&H000000FF&"),
        "outline": str(raw.get("outline") or "&H00000000&"),
        "shadow": str(raw.get("shadow") or "&H80000000&"),
    }


def load() -> list[dict]:
    try:
        data = json.loads(SINGERS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("singers") or []
        if isinstance(data, list):
            out = [_record(x) for x in data if isinstance(x, dict)]
            if out:
                return out
    except (OSError, ValueError):
        pass
    return [_record(x) for x in DEFAULT_SINGERS]


def save(records: list[dict]) -> None:
    SINGERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {"singers": [_record(x) for x in records]}
    SINGERS_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def palette(record: dict) -> dict:
    return {
        "singer": record.get("name") or "",
        "primary": record.get("primary") or "&H00FFFFFF&",
        "secondary": record.get("secondary") or "&H000000FF&",
        "outline": record.get("outline") or "&H00000000&",
        "shadow": record.get("shadow") or "&H80000000&",
    }


def find(name: str) -> dict | None:
    text = _normalize(name)
    if not text:
        return None
    for record in load():
        if _normalize(record.get("name")) == text:
            return record
    return None


def record_from_theme(theme: dict) -> dict:
    name = str(theme.get("singer") or "未命名")
    existing = find(name)
    if existing:
        out = dict(existing)
        for key in ("primary", "secondary", "outline", "shadow"):
            if theme.get(key):
                out[key] = str(theme[key])
        return out
    return {
        "name": name,
        "aliases": [],
        "primary": str(theme.get("primary") or "&H00FFFFFF&"),
        "secondary": str(theme.get("secondary") or "&H000000FF&"),
        "outline": str(theme.get("outline") or "&H00000000&"),
        "shadow": str(theme.get("shadow") or "&H80000000&"),
    }


def project_singers(project: dict | None) -> list[dict]:
    if not project:
        return []
    raw = project.get("singers")
    if isinstance(raw, list):
        records = [_record(x) for x in raw if isinstance(x, dict)]
        if records:
            return records
    theme = project.get("theme") or {}
    if theme.get("singer"):
        return [record_from_theme(theme)]
    return []


def save_project_singers(project: dict, records: list[dict]) -> None:
    project["singers"] = [_record(x) for x in records]


def default_actor(project: dict | None) -> str:
    """工程只有一个演唱者时，整曲默认都用这个人。"""
    records = project_singers(project)
    if len(records) == 1:
        return str(records[0].get("name") or "").strip()
    return ""


def _actor_set(value: str) -> set[str]:
    return {part.strip() for part in str(value or "").split(";")
            if part.strip()}


def normalize_line_actors(line: dict, default: str = "") -> None:
    """单人行 → 行级 actor；多人行 → 行级留空，逐音写 actor。"""
    units = line.get("units") or []
    if not units:
        return
    line_actor = str(line.get("actor") or line.get("singer") or "").strip()
    effective: list[str] = []
    for unit in units:
        actor = str(unit.get("actor") or line_actor or default or "").strip()
        effective.append(actor)
    all_names: set[str] = set()
    for actor in effective:
        all_names |= _actor_set(actor)
    if not all_names:
        return
    if len(all_names) == 1:
        name = next(iter(all_names))
        line["actor"] = name
        line.pop("singer", None)
        for unit in units:
            unit.pop("actor", None)
        return
    # 多演唱者行：行级 actor 必须留空，所有人写进逐音数据。
    line.pop("actor", None)
    line.pop("singer", None)
    for unit, actor in zip(units, effective):
        if actor:
            unit["actor"] = actor
        else:
            unit.pop("actor", None)


def normalize_pages(pages: list[dict], default: str = "") -> None:
    for page in pages or []:
        for line in page.get("lines") or []:
            normalize_line_actors(line, default)


def ensure_project_actors(project: dict) -> bool:
    """打开工程时落实单人行/多人行的 actor 规则；返回是否有改动。"""
    import copy

    default = default_actor(project)
    changed = False
    for key in ("align", "autoalign"):
        artifact = (project.get("artifacts") or {}).get(key) or {}
        pages = artifact.get("pages") or []
        if not pages:
            continue
        before = copy.deepcopy(pages)
        normalize_pages(pages, default)
        if pages != before:
            changed = True
    return changed


def match(texts: list[str]) -> dict | None:
    """在标题/歌手/文件名里模糊匹配名称或别名；返回最佳记录。"""
    blob = _normalize(" ".join(str(x or "") for x in texts))
    if not blob:
        return None
    best = None
    best_score = 0.0
    for record in load():
        terms = [record.get("name") or ""] + list(record.get("aliases") or [])
        for term in terms:
            norm = _normalize(term)
            if len(norm) < 2:
                continue
            if norm in blob:
                score = 1000.0 + len(norm) * 10
            else:
                ratio = difflib.SequenceMatcher(None, norm, blob).ratio()
                if ratio < 0.58:
                    continue
                score = ratio * 100 + len(norm)
            if score > best_score:
                best_score = score
                best = record
    return best

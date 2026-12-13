"""本地全局 ASS 样式库目录：data/style_libraries/*.json。

一级「样式管理器」的“可用样式库目录”下拉框对应这里的多套库。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import storage
from .assfile import STYLE_FIELDS, load as load_ass

LIBRARY_DIR = storage.DATA / "style_libraries"
LEGACY_PATH = storage.DATA / "style_library.json"
DEFAULT_NAME = "我的样式库"

_BAD_NAME = re.compile(r'[\\/:*?"<>|\s]+')


def _safe_name(name: str) -> str:
    name = _BAD_NAME.sub("_", str(name or "").strip()).strip("_")
    return name or DEFAULT_NAME


def _path(name: str) -> Path:
    return LIBRARY_DIR / f"{_safe_name(name)}.json"


def _style(raw: dict) -> dict:
    return {key: str(raw.get(key, "0")) for key in STYLE_FIELDS}


def _builtin_styles() -> list[dict]:
    path = Path(__file__).resolve().parent.parent / "resources" / "template_k1k2.ass"
    try:
        doc = load_ass(path)
        return [_style(dict(st.values)) for st in doc.styles]
    except Exception:  # noqa: BLE001
        return []


def ensure_libraries() -> None:
    LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    if any(LIBRARY_DIR.glob("*.json")):
        return
    styles = []
    if LEGACY_PATH.is_file():
        try:
            raw = json.loads(LEGACY_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw = raw.get("styles") or []
            if isinstance(raw, list):
                styles = [_style(x) for x in raw if isinstance(x, dict)]
        except (OSError, ValueError):
            pass
    if not styles:
        styles = _builtin_styles()
    save_library(DEFAULT_NAME, styles)


def list_libraries() -> list[str]:
    ensure_libraries()
    names = []
    for path in sorted(LIBRARY_DIR.glob("*.json")):
        names.append(path.stem)
    return names or [DEFAULT_NAME]


def library_path(name: str) -> Path:
    ensure_libraries()
    return _path(name)


def load_library(name: str) -> list[dict]:
    ensure_libraries()
    path = _path(name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("styles") or []
        if isinstance(data, list):
            return [_style(x) for x in data if isinstance(x, dict)]
    except (OSError, ValueError):
        pass
    return []


def save_library(name: str, styles: list[dict]) -> Path:
    LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    path = _path(name)
    path.write_text(json.dumps(
        {"name": _safe_name(name),
         "styles": [_style(x) for x in styles]},
        ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def create_library(name: str, styles: list[dict] | None = None) -> str:
    safe = _safe_name(name)
    path = _path(safe)
    n = 2
    base = safe
    while path.exists():
        safe = f"{base}_{n}"
        n += 1
        path = _path(safe)
    save_library(safe, styles or [])
    return safe


def delete_library(name: str) -> None:
    path = _path(name)
    try:
        path.unlink()
    except OSError:
        pass
    ensure_libraries()


# 兼容旧接口：默认第一套库
def load() -> list[dict]:
    ensure_libraries()
    return load_library(list_libraries()[0])


def save(styles: list[dict]) -> None:
    ensure_libraries()
    save_library(list_libraries()[0], styles)


def add_or_replace(style: dict) -> list[dict]:
    styles = load()
    name = str(style.get("Name") or "").strip()
    for i, old in enumerate(styles):
        if old.get("Name") == name:
            styles[i] = _style(style)
            break
    else:
        styles.append(_style(style))
    save(styles)
    return styles


STYLE_CATEGORIES = ("主歌词", "和声 / 对唱", "翻译", "信息 / 辅助")


def classify_style(name: str, bindings: dict | None = None) -> str:
    """按绑定规则或样式名归类到四个标准分类。"""
    clean = str(name or "").strip()
    if not clean:
        return "信息 / 辅助"
    if bindings is None:
        from . import settings  # noqa: PLC0415
        bindings = settings.load_track_bindings()

    trans_set: set[str] = set()
    main_set: set[str] = {"K1", "K2"}
    other_set: set[str] = {"K3", "K4", "和声", "和声K1", "和声K2"}
    for key, rule in (bindings or {}).items():
        if not isinstance(rule, dict):
            continue
        for tst in rule.get("trans_styles") or []:
            if str(tst or "").strip():
                trans_set.add(str(tst).strip())
        for st in rule.get("styles") or []:
            s = str(st or "").strip()
            if not s:
                continue
            if key == "主词":
                main_set.add(s)
            else:
                other_set.add(s)

    if clean.endswith("翻译") or clean in trans_set:
        return "翻译"
    if clean in main_set:
        return "主歌词"
    if clean in other_set:
        return "和声 / 对唱"
    return "信息 / 辅助"

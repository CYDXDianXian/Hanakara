"""本地常用 ASS 模板库：data/templates/。

「应用模板」右上角的「模板管理器」用这里：
  - 导入的模板会复制到 data/templates，原文件移走也不影响工程；
  - 可重命名、设为默认、删除；
  - 没有设置默认模板时回落到内置 K1/K2 模板。
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from . import assfile, storage

LIBRARY_DIR = storage.DATA / "templates"
INDEX = LIBRARY_DIR / "index.json"
BUILTIN_ID = "builtin"
BUILTIN_NAME = "内置 K1/K2 模板"

_BAD_NAME = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def builtin_path() -> Path:
    return Path(__file__).resolve().parent.parent / "resources" / "template_k1k2.ass"


def builtin_entry() -> dict:
    path = builtin_path()
    return {"id": BUILTIN_ID, "name": BUILTIN_NAME, "path": str(path),
            "file": path.name, "builtin": True, "default": False}


def _clean_name(name: str, fallback: str = "未命名模板") -> str:
    text = _BAD_NAME.sub("_", str(name or "").strip()).strip(" ._")
    return text or fallback


def _read() -> dict:
    data = {"default": BUILTIN_ID, "items": []}
    try:
        raw = json.loads(INDEX.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if not isinstance(raw, dict):
        return data
    if isinstance(raw.get("default"), str):
        data["default"] = raw["default"]
    items = raw.get("items")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            entry_id = str(item.get("id") or "").strip()
            file_name = str(item.get("file") or "").strip()
            if (not entry_id or not file_name
                    or file_name in (".", "..")
                    or Path(file_name).name != file_name):
                continue
            data["items"].append({
                "id": entry_id,
                "name": _clean_name(item.get("name")),
                "file": file_name,
                "added": float(item.get("added") or 0),
            })
    return data


def _write(data: dict) -> None:
    LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "default": str(data.get("default") or BUILTIN_ID),
        "items": [
            {"id": str(i.get("id")), "name": _clean_name(i.get("name")),
             "file": str(i.get("file")), "added": float(i.get("added") or 0)}
            for i in data.get("items") or []
        ],
    }
    tmp = INDEX.with_name(INDEX.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(INDEX)


def _entry(item: dict, default: str) -> dict:
    path = LIBRARY_DIR / str(item.get("file") or "")
    return {"id": str(item.get("id")), "name": _clean_name(item.get("name")),
            "path": str(path), "file": str(item.get("file")),
            "builtin": False, "default": str(item.get("id")) == default}


def items() -> list[dict]:
    """按导入顺序返回仍然存在的本地模板。"""
    data = _read()
    default = str(data.get("default") or BUILTIN_ID)
    out: list[dict] = []
    for item in data.get("items") or []:
        entry = _entry(item, default)
        if Path(entry["path"]).is_file():
            out.append(entry)
    return out


def default_id() -> str:
    return str(_read().get("default") or BUILTIN_ID)


def default_template() -> dict:
    """默认模板：库里的默认项；失效/未设置时回落到内置模板。"""
    wanted = default_id()
    for entry in items():
        if entry["id"] == wanted:
            entry["default"] = True
            return entry
    entry = builtin_entry()
    entry["default"] = True
    return entry


def active_path(project: dict | None = None) -> Path:
    """当前应使用的模板：工程已选模板优先，其次模板库默认，最后内置模板。"""
    saved = ((project or {}).get("template") or {}).get("path")
    if saved:
        path = Path(str(saved))
        if path.is_file():
            return path
    entry = default_template()
    path = Path(str(entry.get("path") or builtin_path()))
    return path if path.is_file() else builtin_path()


def find(entry_id: str) -> dict | None:
    wanted = str(entry_id or "")
    if wanted == BUILTIN_ID:
        entry = builtin_entry()
        entry["default"] = default_id() == BUILTIN_ID
        return entry
    for entry in items():
        if entry["id"] == wanted:
            return entry
    return None


def find_by_path(path) -> dict | None:
    try:
        wanted = Path(path).resolve()
    except OSError:
        return None
    for entry in items():
        try:
            if Path(entry["path"]).resolve() == wanted:
                return entry
        except OSError:
            continue
    return None


def _new_id() -> str:
    LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    base = time.strftime("%Y%m%d_%H%M%S")
    entry_id, n = base, 1
    while (LIBRARY_DIR / f"{entry_id}.ass").exists():
        n += 1
        entry_id = f"{base}_{n}"
    return entry_id


def import_template(source, name: str | None = None) -> dict:
    """导入一个 .ass 模板；只接受含样式表的 ASS。"""
    src = Path(source)
    if not src.is_file():
        raise FileNotFoundError(str(src))
    doc = assfile.load(src)
    if not doc.styles:
        raise ValueError("这个 ASS 里没有样式表，不能当模板")
    LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    entry_id = _new_id()
    dest = LIBRARY_DIR / f"{entry_id}.ass"
    shutil.copyfile(src, dest)
    display = _clean_name(name or src.stem)
    data = _read()
    data.setdefault("items", []).append({
        "id": entry_id, "name": display, "file": dest.name,
        "added": time.time()})
    _write(data)
    entry = find(entry_id)
    if entry is None:
        raise OSError("模板写入后读取失败")
    return entry


def rename_template(entry_id: str, name: str) -> dict | None:
    clean = _clean_name(name)
    data = _read()
    for item in data.get("items") or []:
        if str(item.get("id")) == str(entry_id):
            item["name"] = clean
            _write(data)
            return find(entry_id)
    return None


def delete_template(entry_id: str) -> None:
    wanted = str(entry_id or "")
    data = _read()
    kept = []
    removed_file = ""
    for item in data.get("items") or []:
        if str(item.get("id")) == wanted:
            removed_file = str(item.get("file") or "")
            continue
        kept.append(item)
    data["items"] = kept
    if str(data.get("default") or "") == wanted:
        data["default"] = BUILTIN_ID
    _write(data)
    if removed_file and removed_file not in (".", "..") and Path(removed_file).name == removed_file:
        try:
            target = (LIBRARY_DIR / removed_file).resolve()
            if target.parent == LIBRARY_DIR.resolve():
                target.unlink()
        except OSError:
            pass


def set_default(entry_id: str) -> None:
    wanted = str(entry_id or BUILTIN_ID)
    if wanted != BUILTIN_ID and find(wanted) is None:
        raise FileNotFoundError("模板不存在")
    data = _read()
    data["default"] = wanted
    _write(data)

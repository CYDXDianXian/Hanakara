"""本地设置：API 配置等，存在数据目录下，不进程序目录。"""
from __future__ import annotations

import json

from . import storage

SETTINGS_PATH = storage.DATA / "settings.json"
_DEFAULTS = {
    "reading_mode": "local",
    "reading_preview_align": "left",
    "api_base": "https://api.deepseek.com/v1",
    "api_model": "deepseek-chat",
    "api_key": "",
    "milikara_dir": "",
    "align_engine": "milikara",
    "fa_kara_dir": "",
    "fa_kara_python": "",
    "fa_kara_model": "",
    "ruby_font_px": 18,
}


def load() -> dict:
    data = dict(_DEFAULTS)
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data.update({k: v for k, v in raw.items() if k in _DEFAULTS})
    except (OSError, ValueError):
        pass
    return data


def save(data: dict) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: data.get(k, v) for k, v in _DEFAULTS.items()}
    try:
        SETTINGS_PATH.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

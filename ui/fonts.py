"""ASS 字体名 → Qt 字体解析。

ASS 的 Fontname 常写成完整字面名（如 `Zen Maru Gothic Black`、
`Maruko Gothic CJKsc Medium`），而 Qt 的 QFont 只认 family + styleName；
直接把完整名传给 QFont 会静默回退（Windows 上常见 Tahoma）。
"""
from __future__ import annotations

from PySide6.QtGui import QFont, QFontDatabase

_FACE_CACHE: dict[str, tuple[str, str]] = {}


def split_ass_font(name: str) -> tuple[str, str]:
    """返回 Qt 的 (family, styleName)；无法拆分时返回 (原字体名, "")。"""
    key = str(name or "").strip()
    if key in _FACE_CACHE:
        return _FACE_CACHE[key]
    families = QFontDatabase.families()
    low = key.casefold()
    exact = next((family for family in families
                  if family.casefold() == low), None)
    if exact:
        _FACE_CACHE[key] = (exact, "")
        return _FACE_CACHE[key]
    candidates = [family for family in families
                  if low.startswith(family.casefold() + " ")]
    if candidates:
        family = max(candidates, key=len)
        style = key[len(family):].strip()
        styles = QFontDatabase.styles(family)
        real = next((value for value in styles
                     if value.casefold() == style.casefold()), None)
        if real:
            _FACE_CACHE[key] = (family, real)
            return _FACE_CACHE[key]
    _FACE_CACHE[key] = (key, "")
    return _FACE_CACHE[key]


def ass_font_base(name: str, fallback: QFont | None = None) -> QFont:
    """按 ASS 完整字体名创建 QFont（不设置大小/粗细）。"""
    key = str(name or "").strip()
    if not key:
        return QFont(fallback) if fallback is not None else QFont()
    family, style = split_ass_font(key)
    font = QFont(family)
    if style:
        font.setStyleName(style)
    return font

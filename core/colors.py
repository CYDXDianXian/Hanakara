"""ASS 颜色（&HAABBGGRR&）与 Qt QColor 的双向转换。"""
from __future__ import annotations

import re

from PySide6.QtGui import QColor

_ASS_RE = re.compile(r"^&?H([0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})&?$")


def ass_to_qcolor(value: str, fallback: str = "&H00FFFFFF&") -> QColor:
    """ASS 颜色 → QColor。6 位视为 BBGGRR + alpha=00（不透明）。"""
    text = str(value or "").strip()
    match = _ASS_RE.match(text)
    if not match:
        if text == fallback:
            return QColor(255, 255, 255, 255)
        match = _ASS_RE.match(str(fallback or ""))
        if not match:
            return QColor(255, 255, 255, 255)
    digits = match.group(1)
    if len(digits) == 6:
        alpha, bb, gg, rr = "00", digits[0:2], digits[2:4], digits[4:6]
    else:
        alpha, bb, gg, rr = digits[0:2], digits[2:4], digits[4:6], digits[6:8]
    try:
        return QColor(int(rr, 16), int(gg, 16), int(bb, 16),
                      255 - int(alpha, 16))
    except ValueError:
        return QColor(255, 255, 255, 255)


def qcolor_to_ass(color: QColor | str) -> str:
    qc = QColor(color) if not isinstance(color, QColor) else color
    if not qc.isValid():
        qc = QColor(255, 255, 255, 255)
    alpha = max(0, min(255, 255 - qc.alpha()))  # ASS 00=不透明
    return (f"&H{alpha:02X}{qc.blue():02X}{qc.green():02X}"
            f"{qc.red():02X}&")


def ass_display(value: str) -> str:
    qc = ass_to_qcolor(value)
    return f"#{qc.red():02X}{qc.green():02X}{qc.blue():02X}"


def qcolor_to_ass_rgb(color: QColor | str) -> str:
    """Aegisub 选色器里的 ASS 字段：&HBBGGRR&（不含 alpha）。"""
    qc = QColor(color) if not isinstance(color, QColor) else color
    if not qc.isValid():
        qc = QColor(255, 255, 255)
    return f"&H{qc.blue():02X}{qc.green():02X}{qc.red():02X}&"


def ass_rgb_to_qcolor(value: str) -> QColor:
    qc = ass_to_qcolor(value)
    qc.setAlpha(255)
    return qc


def qcolor_to_html(color: QColor | str) -> str:
    qc = QColor(color) if not isinstance(color, QColor) else color
    return qc.name(QColor.HexRgb).upper() if qc.isValid() else "#FFFFFF"


def parse_color(text: str, fallback: str = "#FFFFFF") -> QColor:
    text = str(text or "").strip()
    if text.startswith("&") or text.upper().startswith("H"):
        return ass_to_qcolor(text)
    qc = QColor(text)
    if not qc.isValid():
        qc = QColor(fallback)
    return qc

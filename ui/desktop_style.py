"""四个桌面工具弹窗共用的紧凑型 Aegisub/Win11 QSS。"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QListWidget, QSizePolicy

ACCENT = "#2563EB"


def _resource_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    for candidate in (base / "resources",
                      Path(__file__).resolve().parent.parent / "resources"):
        if (candidate / "chevron_down.png").is_file():
            return candidate
    return Path(__file__).resolve().parent.parent / "resources"


def dialog_qss() -> str:
    res = _resource_dir().as_posix()
    return f"""
QDialog {{
    background: #F4F5F7;
    color: #111827;
    font-size: 12px;
}}
QLabel {{
    color: #374151;
    font-size: 12px;
}}
QGroupBox {{
    background: #FFFFFF;
    border: 1px solid #DCDFE6;
    border-radius: 6px;
    margin-top: 9px;
    padding: 2px 2px 2px 2px;
    font-weight: 600;
    color: #374151;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 8px;
    padding: 0 4px;
    color: #374151;
    background: #FFFFFF;
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 4px;
    padding: 2px 6px;
    min-height: 20px;
    max-height: 24px;
    font-size: 12px;
    color: #111827;
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{
    border: 1px solid {ACCENT};
    background: #FFFFFF;
}}
QLineEdit[readOnly="true"] {{
    background: #F9FAFB;
    color: #4B5563;
}}
QComboBox {{
    padding-right: 22px;
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 18px;
    border-left: 1px solid #E5E7EB;
    background: #F9FAFB;
    border-top-right-radius: 4px;
    border-bottom-right-radius: 4px;
}}
QComboBox::down-arrow {{
    image: url("{res}/chevron_down.png");
    width: 9px;
    height: 6px;
}}
QComboBox QAbstractItemView {{
    background: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 4px;
    padding: 2px;
    outline: none;
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
}}
QSpinBox, QDoubleSpinBox {{
    padding-right: 20px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 18px;
    height: 50%;
    border-left: 1px solid #E5E7EB;
    border-bottom: 1px solid #EEF0F3;
    background: #F9FAFB;
    border-top-right-radius: 4px;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 18px;
    height: 50%;
    border-left: 1px solid #E5E7EB;
    background: #F9FAFB;
    border-bottom-right-radius: 4px;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{res}/chevron_up.png");
    width: 8px;
    height: 5px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{res}/chevron_down.png");
    width: 8px;
    height: 5px;
}}
QPushButton {{
    background: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 4px;
    padding: 2px 10px;
    min-height: 22px;
    max-height: 26px;
    font-size: 12px;
    color: #111827;
}}
QPushButton:hover {{ background: #F3F4F6; }}
QPushButton:pressed {{ background: #E5E7EB; }}
QPushButton:default {{
    background: {ACCENT};
    border-color: {ACCENT};
    color: #FFFFFF;
}}
QPushButton:disabled {{ color: #9CA3AF; background: #F3F4F6; }}
QToolButton {{
    background: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 4px;
    color: #374151;
    font-size: 10px;
}}
QToolButton:hover {{ background: #F3F4F6; border-color: #9CA3AF; }}
QToolButton:pressed {{ background: #E5E7EB; }}
QListWidget {{
    background: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 4px;
    padding: 1px;
    outline: none;
    alternate-background-color: #F9FAFB;
    font-size: 12px;
}}
QListWidget::item {{
    min-height: 22px;
    padding: 1px 6px;
    border-radius: 3px;
    color: #111827;
}}
QListWidget::item:hover:!selected {{ background: #EFF6FF; }}
QListWidget::item:selected {{
    background: {ACCENT};
    color: #FFFFFF;
}}
QCheckBox {{ spacing: 6px; font-size: 12px; color: #374151; }}
QCheckBox::indicator {{ width: 13px; height: 13px; }}
QScrollBar:vertical {{ background: transparent; width: 7px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #D1D5DB; border-radius: 3px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: #9CA3AF; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 7px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #D1D5DB; border-radius: 3px; min-width: 24px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QSlider::groove:horizontal {{ height: 4px; background: #E5E7EB; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    width: 10px; height: 10px; margin: -4px 0; border-radius: 5px;
    background: #FFFFFF; border: 1px solid {ACCENT};
}}
QMessageBox {{ background: #F4F5F7; }}
"""


def apply_desktop_style(dialog) -> None:
    dialog.setStyleSheet(dialog_qss())


def compact_list(widget: QListWidget) -> None:
    widget.setUniformItemSizes(True)
    widget.setSpacing(0)
    widget.setAlternatingRowColors(False)
    widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

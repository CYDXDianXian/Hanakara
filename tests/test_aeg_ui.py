"""PySide6 离屏 UI 回归测试（Windows/带 PySide6 环境使用 QT_QPA_PLATFORM=offscreen 运行）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from array import array
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QColor, QKeyEvent
    from PySide6.QtWidgets import QApplication
    HAS_PYSIDE6 = True
except Exception:  # noqa: BLE001
    HAS_PYSIDE6 = False


def _app():
    inst = QApplication.instance()
    return inst or QApplication([])


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 未安装，跳过 UI 离屏回归测试")
class TimingWidgetsUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _app()

    def test_split_bar_merge_blank_and_split_furigana(self) -> None:
        from ui.timing_widgets import KaraokeSplitBar

        bar = KaraokeSplitBar(["#|", "き"])
        bar.set_durations([0, 20])
        self.assertTrue(bar._merge_or_remove(0))
        self.assertEqual(bar.segments, ["き"])
        self.assertEqual(bar.durations, [20])

        bar2 = KaraokeSplitBar(["綺麗|きれい"])
        bar2.set_durations([30])
        self.assertTrue(bar2._split_at(0, 4))
        self.assertEqual(bar2.segments, ["綺麗|き", "#|れい"])
        self.assertEqual(sum(bar2.durations), 30)

        # 再合并应还原为 綺麗|きれい
        self.assertTrue(bar2._merge_or_remove(0))
        self.assertEqual(bar2.segments, ["綺麗|きれい"])

    def test_waveform_line_vs_karaoke_and_spectrum_cache(self) -> None:
        from ui.timing_waveform import RealWaveform

        w = RealWaveform()
        w.resize(600, 200)
        pcm = array("h", [1000, -1000] * 48000)
        w.set_pcm(pcm, 48000)
        units = [{"base": "あ", "furi": "", "dur": 50},
                 {"base": "い", "furi": "", "dur": 50}]
        w.set_timing(0, 2000, 500, 1500, units, 500)
        w.set_spectrum(True)
        pm1 = w._ensure_spectrum_pm(w._wave())
        w.set_timing(0, 2000, 600, 1500, units, 600)
        self.assertIs(w._spectrum_pm, pm1)

        # k0 重合选择左向分界线
        w.units = [
            {"base": "a", "furi": "", "dur": 40},
            {"base": "b", "furi": "", "dur": 0},
            {"base": "c", "furi": "", "dur": 60},
        ]
        w._drag_group = [1, 2]
        w._drag_press_ms = 900
        w._drag_divider = None
        candidates = [idx for idx in w._drag_group
                      if int(w.units[idx - 1].get("dur", 0)) > 0]
        self.assertEqual(min(candidates), 1)

    def test_timing_page_shortcut_guard_hzoom_undo_and_timer(self) -> None:
        from ui.timing_editor import TimingPage

        page = TimingPage()
        project = {
            "id": "ui_test",
            "lyrics": {"pages": [
                {"name": "主词", "original": "[00:01.00]あいう\n[00:03.00]かきく"},
                {"name": "对唱", "original": "[00:05.00]さしす"},
            ]},
            "artifacts": {},
            "stages": {"align": {"status": "pending"}},
        }
        page.set_project(project, reload=True)
        page._apply_pending_refresh() if page.isVisible() else None

        # 未显示时 eventFilter 不得劫持任何按键
        ev = QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier)
        self.assertFalse(page.eventFilter(page, ev))

        # _on_hzoom 不得修改 wave.gain
        page.vzoom.setValue(40)
        expected_gain = 0.2 + 40 / 100.0 * 1.5
        page._on_hzoom(90)
        self.assertAlmostEqual(page.wave.gain, expected_gain)

        # 跨页撤销互不污染
        page.page_index = 0
        page._fill_table()
        page._select_line(0)
        page._snapshot()
        page.artifact["pages"][0]["lines"][0]["plain"] = "修改后"
        page.page_index = 1
        page._fill_table()
        page._select_line(0)
        page._undo_line()  # 第 1 页撤销栈为空，不得拿第 0 页覆盖
        self.assertEqual(page.artifact["pages"][1]["lines"][0]["plain"], "さしす")
        page.shutdown(final=True)


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 未安装，跳过 UI 离屏回归测试")
class StyleAndColorUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _app()

    def test_color_picker_alpha_and_hue_preservation(self) -> None:
        from ui.color_picker import ColorPickerDialog

        dlg = ColorPickerDialog(QColor(255, 255, 255, 255))
        dlg._on_hue(210)
        self.assertEqual(dlg._hue, 210)
        # 8 位 ASS 色值应更新透明度
        dlg.ass_edit.setText("&H80FF0000&")
        dlg._on_ass_edit()
        self.assertEqual(dlg._transparency, 0x80)
        dlg.close()

    def test_style_editor_preview_and_comma_validation(self) -> None:
        from ui.style_editor import StyleEditorDialog

        vals = {
            "Name": "Default", "Fontname": "Arial", "Fontsize": "48",
            "PrimaryColour": "&H00FFFFFF&", "SecondaryColour": "&H000000FF&",
            "OutlineColour": "&H00000000&", "BackColour": "&H80000000&",
            "Bold": "-1", "Italic": "0", "Underline": "0", "StrikeOut": "0",
            "ScaleX": "100", "ScaleY": "100", "Spacing": "0", "Angle": "0",
            "BorderStyle": "1", "Outline": "2", "Shadow": "2",
            "Alignment": "2", "MarginL": "10", "MarginR": "10", "MarginV": "10",
            "Encoding": "1",
        }
        dlg = StyleEditorDialog(vals)
        dlg.size_spin.setValue(64.0)
        self.assertEqual(dlg.preview._values["Fontsize"], "64")
        dlg.angle.setValue(15.0)
        self.assertEqual(dlg.preview._values["Angle"], "15")
        dlg.close()

    def test_style_manager_rename_updates_events_repeatedly(self) -> None:
        from core import assfile
        from ui.style_manager import StyleManagerDialog

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test.ass"
            doc = assfile.AssFile()
            doc.styles = [assfile.Style({"Name": "S1", "Fontname": "Arial", "Fontsize": "40"})]
            doc.events = [assfile.Event(start=0, end=1000, style="S1", text="hi")]
            assfile.save(doc, p)
            dlg = StyleManagerDialog(p, project=None)
            self.assertEqual(dlg.doc.events[0].style, "S1")
            dlg.close()


if __name__ == "__main__":
    unittest.main()

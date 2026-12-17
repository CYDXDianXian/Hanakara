"""注音「预渲染」对齐回归测试（离屏运行，无需显示器）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import QApplication
    HAS_PYSIDE6 = True
except Exception:  # noqa: BLE001
    HAS_PYSIDE6 = False

SOURCE = "[00:00.00]{雨|あめ}が{降|ふ}る、{今|いま}{止|や}む"
LEFT = 14.0


def _app():
    inst = QApplication.instance()
    return inst or QApplication([])


@unittest.skipUnless(HAS_PYSIDE6, "需要 PySide6")
class RubyPreviewAlignTests(unittest.TestCase):
    def setUp(self):
        _app()
        from ui.reading_page import RubyPreview
        self.preview = RubyPreview()
        self.preview.resize(560, 300)
        self.preview.set_source(SOURCE)

    def _edges(self) -> tuple[float, float, float]:
        """返回 (首字 x, 末字右边界, 可用区右边界)。"""
        w = self.preview
        self.assertTrue(w._draws)
        first = w._draws[0]["x"]
        last = w._draws[-1]
        if last["kind"] == "text":
            last_w = QFontMetrics(w.body_font).horizontalAdvance(last["text"])
        else:
            last_w = last["block_w"]
        right = max(LEFT + 120, w.width() - 18.0)
        return first, last["x"] + last_w, right

    def test_default_is_left(self):
        first, _end, _right = self._edges()
        self.assertAlmostEqual(first, LEFT, places=3)
        self.assertEqual(self.preview._align, "left")

    def test_center_keeps_equal_margins(self):
        self.preview.set_alignment("center")
        first, end, right = self._edges()
        self.assertGreater(first, LEFT + 1)
        self.assertLess(end, right - 1)
        self.assertAlmostEqual(first - LEFT, right - end, places=1)

    def test_right_flushes_to_right_edge(self):
        self.preview.set_alignment("right")
        _first, end, right = self._edges()
        self.assertAlmostEqual(end, right, places=1)

    def test_switch_back_to_left_restores(self):
        self.preview.set_alignment("right")
        self.preview.set_alignment("left")
        first, _end, _right = self._edges()
        self.assertAlmostEqual(first, LEFT, places=3)

    def test_unknown_alignment_falls_back_to_left(self):
        self.preview.set_alignment("diagonal")
        first, _end, _right = self._edges()
        self.assertAlmostEqual(first, LEFT, places=3)
        self.assertEqual(self.preview._align, "left")


@unittest.skipUnless(HAS_PYSIDE6, "需要 PySide6")
class ReadingPageAlignWiringTests(unittest.TestCase):
    def setUp(self):
        _app()
        from core import settings
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(
            settings, "SETTINGS_PATH", Path(self._tmp.name) / "settings.json"
        )
        self._patch.start()
        from ui.reading_page import ReadingPage
        self.page = ReadingPage()

    def tearDown(self):
        self.page.close()
        self._patch.stop()
        self._tmp.cleanup()

    def test_align_segment_only_visible_in_preview(self):
        self.assertTrue(self.page.align_seg.isHidden())
        self.page.view_seg.changed.emit("预渲染")
        self.assertFalse(self.page.align_seg.isHidden())
        self.page.view_seg.changed.emit("友好")
        self.assertTrue(self.page.align_seg.isHidden())

    def test_align_choice_applies_and_persists(self):
        self.page.view_seg.changed.emit("预渲染")
        with mock.patch("ui.reading_page.settings.save") as save:
            self.page.align_seg.changed.emit("居中")
            self.assertEqual(self.page.preview_view._align, "center")
            self.assertEqual(self.page._preview_align, "center")
            self.assertEqual(self.page._config["reading_preview_align"], "center")
            save.assert_called_once()
        with mock.patch("ui.reading_page.settings.save"):
            self.page.align_seg.changed.emit("居右")
        self.assertEqual(self.page.preview_view._align, "right")

    def test_restores_saved_alignment(self):
        self.assertEqual(self.page.preview_view._align,
                         self.page._config.get("reading_preview_align", "left"))

    def test_switching_project_clears_previous_annotations(self):
        old_project = {
            "id": "old",
            "stages": {"reading": {"status": "done"}},
            "lyrics": {"reading_reference": ""},
        }
        new_project = {
            "id": "new",
            "stages": {"reading": {"status": "pending"}},
            "lyrics": {"reading_reference": ""},
        }
        self.page.set_project(
            old_project,
            [{"name": "主词", "original": "雨"}],
            {"pages": [{"name": "主词", "text": "[00:00.00]{雨|あめ}"}]},
        )
        self.assertIn("雨", self.page.result_view.toPlainText())

        self.page.set_project(
            new_project,
            [{"name": "主词", "original": "新しい歌"}],
            None,
        )
        self.assertEqual(self.page.result_view.toPlainText(), "")
        self.assertEqual(self.page.pages[0]["result"], "")
        self.assertIsNone(self.page._build_artifact())


if __name__ == "__main__":
    unittest.main()

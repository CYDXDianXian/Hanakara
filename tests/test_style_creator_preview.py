"""样式组编辑弹窗：测试文本解析、预览分块计划和界面联动回归测试（离屏）。"""
from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtWidgets import QApplication
    HAS_PYSIDE6 = True
except Exception:  # noqa: BLE001
    HAS_PYSIDE6 = False


def _app():
    inst = QApplication.instance()
    return inst or QApplication([])


class TestTextParserTests(unittest.TestCase):
    def test_furigana_groups_and_uniform_units(self):
        from ui.style_creator import _parse_test_units

        units = _parse_test_units(
            "{歌詞|かし}テスト{Dream|ドリーム}の{世界|せかい}へ2026{年|ねん}の{光|ひかり}")
        self.assertEqual(
            units,
            ["歌詞|かし", "テ", "ス", "ト", "Dream|ドリーム", "の",
             "世界|せかい", "へ", "2026", "年|ねん", "の", "光|ひかり"],
        )

    def test_space_gap_attached_to_next_unit(self):
        from ui.style_creator import _parse_test_units

        self.assertEqual(_parse_test_units("Hello World 2026"),
                         ["Hello", " World", " 2026"])

    def test_unmatched_braces_and_pipes_are_ignored(self):
        from ui.style_creator import _parse_test_units

        self.assertEqual(_parse_test_units("{漢字|かんじ}と{壊れ|"),
                         ["漢字|かんじ", "と", "壊", "れ"])

    def test_uniform_k_and_karaoke_text(self):
        from ui.style_creator import _karaoke_text, _preview_line_text, _uniform_k

        k12 = _uniform_k([12, 12])
        k6 = _uniform_k([6, 6])
        self.assertGreaterEqual(k12, 8)
        self.assertLessEqual(abs(k12 * 12 - k6 * 6), 12)
        self.assertEqual(_karaoke_text(["A", "B"], 20), "{\\k20}A{\\k20}B")
        self.assertEqual(_preview_line_text(["A", "B"], 20, 400),
                         "{\\k20}A{\\k20}B")
        self.assertEqual(_preview_line_text(["A"], 20, 600),
                         "{\\k20}A{\\k40}")

    def test_empty_text_falls_back_to_default_units(self):
        from ui.style_creator import _parse_test_units

        self.assertEqual(_parse_test_units("   "), [])
        self.assertEqual(_parse_test_units(""), [])

    def test_preview_source_is_1080p60(self):
        from ui.style_creator import _PREVIEW_FPS, _PREVIEW_H, _PREVIEW_W

        self.assertEqual((_PREVIEW_W, _PREVIEW_H, _PREVIEW_FPS), (1920, 1080, 60))

    def test_chunks_cover_all_frames(self):
        from ui.style_creator import _preview_chunks

        self.assertEqual(
            _preview_chunks(240, 240),
            [(240, 60), (300, 60), (360, 60), (420, 60)],
        )
        chunks = _preview_chunks(0, 143)
        self.assertEqual(len(chunks), 4)
        self.assertEqual(chunks[0][0], 0)
        self.assertEqual(sum(count for _, count in chunks), 143)
        self.assertEqual(chunks[-1][0] + chunks[-1][1], 143)

    def test_filter_trims_before_libass(self):
        from ui.style_creator import _preview_filter

        vf = _preview_filter(240, 60)
        self.assertTrue(vf.startswith("trim=start=4.000000:end=5.000000,"))
        self.assertLess(vf.index("trim="), vf.index("subtitles="))
        self.assertIn("subtitles=out.ass:original_size=1920x1080", vf)
        self.assertIn("setpts=PTS-STARTPTS", vf)
        self.assertTrue(vf.endswith("fps=60"))


class PreviewEventTests(unittest.TestCase):
    @staticmethod
    def _dual(*, speed=3, with_trans=True, units1=None, units2=None):
        from ui.style_creator import _build_preview_events

        units1 = list(units1 or ["甲", "乙", "丙", "丁"])
        units2 = list(units2 or ["戊", "己", "庚", "辛"])
        return _build_preview_events(
            units1, units2, "第一行翻译 ab", "第二行翻译",
            ["K1", "K2"], ["K1翻译", "K2翻译"],
            single_mode=False, k=17, speed=speed, with_trans=with_trans)

    @staticmethod
    def _lead_cs(text: str) -> int:
        match = re.match(r"^\{\\k(\d+)\}", text or "")
        return int(match.group(1)) if match else 0

    def test_dual_rows_interleave_and_sweeps_alternate(self):
        result = self._dual()
        fill = 4 * 17 * 10
        events = result["events"]
        main = [e for e in events if e.style in ("K1", "K2")]
        self.assertTrue(any(e.style == "K1" for e in main))
        self.assertTrue(any(e.style == "K2" for e in main))
        # 两行同时显示：存在 K1 与 K2 事件时间重叠
        self.assertTrue(any(
            a.style != b.style and a.start < b.end and b.start < a.end
            for a in main for b in main))
        # 窗口 [2D, 4D] 内恰好 K1 扫完接 K2 扫，互不重叠
        ws, we = result["window_start"], result["window_end"]
        self.assertEqual((ws, we), (2 * fill, 4 * fill))
        sweeps = []
        for ev in main:
            units_len = 4
            start = ev.start + self._lead_cs(ev.text) * 10
            end = start + units_len * 17 * 10
            if start < we and end > ws:
                sweeps.append((start, end, ev.style))
        sweeps.sort()
        self.assertEqual([s[2] for s in sweeps], ["K1", "K2"])
        self.assertEqual(sweeps[0][0], ws)
        self.assertEqual(sweeps[0][1], sweeps[1][0])
        self.assertEqual(sweeps[1][1], we)

    def test_translation_uses_template_k_speed_and_main_span(self):
        for speed in (3, 5):
            result = self._dual(speed=speed)
            events = result["events"]
            main_spans = {(e.style, e.start, e.end) for e in events
                          if e.style in ("K1", "K2")}
            trans = [e for e in events if e.style in ("K1翻译", "K2翻译")]
            self.assertEqual({e.style for e in trans}, {"K1翻译", "K2翻译"})
            for ev in trans:
                tags = re.findall(r"\{\\k(\d+)\}", ev.text)
                self.assertTrue(tags)
                self.assertEqual(set(tags), {str(speed)})
                base = ev.style[: -len("翻译")]
                self.assertIn((base, ev.start, ev.end), main_spans)
                body = "第一行翻译 ab" if base == "K1" else "第二行翻译"
                self.assertEqual(len(tags), len(body))
            # 翻译 k 不是主词的均 k
            self.assertNotIn(str(17), {
                tag for ev in trans
                for tag in re.findall(r"\{\\k(\d+)\}", ev.text)})

    def test_no_translation_only_main_events(self):
        result = self._dual(with_trans=False)
        events = result["events"]
        self.assertTrue(events)
        self.assertFalse(any(e.style.endswith("翻译") for e in events))
        self.assertFalse(any(e.comment for e in events))

    def test_single_mode_translation_and_exit_tail(self):
        from ui.style_creator import _build_preview_events

        result = _build_preview_events(
            ["甲", "乙"], [], "翻译 ab", "", ["K1"], ["K1翻译"],
            single_mode=True, k=20, speed=3, with_trans=True)
        events = result["events"]
        main = [e for e in events if e.style == "K1"]
        trans = [e for e in events if e.style == "K1翻译"]
        self.assertEqual(len(main), 1)
        self.assertEqual(len(trans), 1)
        self.assertEqual((main[0].start, main[0].end), (0, 800))
        self.assertEqual((trans[0].start, trans[0].end), (main[0].start, main[0].end))
        self.assertEqual(set(re.findall(r"\{\\k(\d+)\}", trans[0].text)), {"3"})
        self.assertEqual(len(re.findall(r"\{\\k3\}", trans[0].text)), len("翻译 ab"))
        # 主行 800ms + 翻译 5 字 × k3 的逐字淡出 150ms
        self.assertEqual(result["window_start"], 0)
        self.assertEqual(result["window_end"], 950)
        self.assertEqual(result["doc_end"], 950)


@unittest.skipUnless(HAS_PYSIDE6, "需要 PySide6")
class StyleCreatorTestTextTests(unittest.TestCase):
    def setUp(self):
        _app()
        from ui.style_creator import StyleCreatorDialog
        self.dlg = StyleCreatorDialog(existing_names={"K1", "K2"})
        self.dlg._preview_timer.stop()

    def tearDown(self):
        self.dlg._preview_timer.stop()
        self.dlg._stop_preview_worker()
        self.dlg.close()

    def test_defaults_and_reset(self):
        from ui.style_creator import (
            DEFAULT_TEST_MAIN_1, DEFAULT_TEST_MAIN_2,
            DEFAULT_TEST_TRANS_1, DEFAULT_TEST_TRANS_2,
        )
        self.assertEqual(self.dlg.test_main1.text(), DEFAULT_TEST_MAIN_1)
        self.assertEqual(self.dlg.test_main2.text(), DEFAULT_TEST_MAIN_2)
        self.assertEqual(self.dlg.test_trans1.text(), DEFAULT_TEST_TRANS_1)
        self.assertEqual(self.dlg.test_trans2.text(), DEFAULT_TEST_TRANS_2)
        self.dlg.test_main1.setText("テスト")
        self.dlg._preview_timer.stop()
        self.assertEqual(self.dlg._preview_texts()["main1"], "テスト")
        self.dlg._reset_test_texts()
        self.dlg._preview_timer.stop()
        self.assertEqual(self.dlg.test_main1.text(), DEFAULT_TEST_MAIN_1)

    def test_preview_template_and_translation_speed_args(self):
        from ui.style_creator import StyleCreatorDialog

        self.assertEqual(self.dlg._translation_speed, 3)
        self.assertTrue(self.dlg._template_path)
        self.assertEqual(
            self.dlg.test_hint.text(), "振假名写法 {汉字|假名}，空格为停顿")
        other = StyleCreatorDialog(
            existing_names={"K1", "K2"},
            template_path="C:/tmp/custom_template.ass",
            translation_speed=7,
        )
        other._preview_timer.stop()
        try:
            self.assertEqual(other._template_path, "C:/tmp/custom_template.ass")
            self.assertEqual(other._translation_speed, 7)
        finally:
            other._stop_preview_worker()
            other.close()

    def test_test_text_fields_are_standard_line_edits(self):
        from PySide6.QtWidgets import QLineEdit

        edits = (self.dlg.test_main1, self.dlg.test_main2,
                 self.dlg.test_trans1, self.dlg.test_trans2)
        for edit in edits:
            self.assertIsInstance(edit, QLineEdit)
            self.assertTrue(edit.isClearButtonEnabled())
        self.assertEqual(self.dlg.mode_seg.current(), "双行交错")
        self.assertEqual(self.dlg.set_seg.current(), "无翻译")
        self.assertEqual(
            self.dlg.preview_title_lbl.text(), "实时预览 · 无翻译 · 1920×1080 60fps")
        self.dlg.test_main1.setText("测试")
        self.assertEqual(self.dlg.test_main1.text(), "测试")

    def test_preview_canvas_has_double_click_viewer(self):
        self.assertEqual(self.dlg.preview_canvas.toolTip(), "双击打开独立预览")
        self.assertTrue(hasattr(self.dlg.preview_canvas, "doubleClicked"))

    def test_cleared_preview_ignores_late_video_frames(self):
        canvas = self.dlg.preview_canvas
        canvas._image = None
        canvas._video_path = ""
        canvas._on_video_frame(object())
        self.assertIsNone(canvas._image)

    def test_fields_follow_mode_and_translation(self):
        dlg = self.dlg
        # 默认双行、无翻译：原词 2 行可见，翻译字段隐藏
        self.assertFalse(dlg.test_main2.isHidden())
        self.assertTrue(dlg.test_trans1.isHidden())
        self.assertTrue(dlg.test_trans2.isHidden())

        dlg.chk_with_trans.setChecked(True)
        dlg._preview_timer.stop()
        self.assertFalse(dlg.test_trans1.isHidden())
        self.assertFalse(dlg.test_trans2.isHidden())

        dlg.set_seg.set_current("无翻译", emit=True)
        dlg._preview_timer.stop()
        self.assertTrue(dlg.test_trans1.isHidden())
        self.assertFalse(dlg.test_main1.isHidden())

        dlg.set_seg.set_current("有翻译", emit=True)
        dlg._preview_timer.stop()
        self.assertFalse(dlg.test_trans1.isHidden())

        dlg.mode_seg.set_current("单个样式", emit=True)
        dlg._preview_timer.stop()
        self.assertTrue(dlg.test_main2.isHidden())
        self.assertTrue(dlg.test_trans2.isHidden())
        self.assertFalse(dlg.test_trans1.isHidden())

    def test_edit_group_starts_with_translation_tab(self):
        from core import styles as style_lib
        from ui.style_creator import StyleCreatorDialog

        smap = {s["Name"]: s for s in style_lib.build_style_group(
            mode="pair", name1="K1", name2="K2", with_trans=True)}
        dlg = StyleCreatorDialog(
            existing_names=set(smap),
            base_main=smap.get("K1"),
            base_trans=smap.get("K1翻译"),
            edit_group={
                "track_name": "主词",
                "mode": "dual",
                "styles": ["K1", "K2"],
                "no_trans_styles": ["K1无翻译", "K2无翻译"],
                "style_map": smap,
            },
        )
        dlg._preview_timer.stop()
        try:
            self.assertTrue(dlg.chk_with_trans.isChecked())
            self.assertFalse(dlg.test_trans1.isHidden())
            self.assertFalse(dlg.test_trans2.isHidden())
        finally:
            dlg._stop_preview_worker()
            dlg.close()


if __name__ == "__main__":
    unittest.main()

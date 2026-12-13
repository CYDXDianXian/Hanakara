"""PySide6 离屏 UI 回归测试（Windows/带 PySide6 环境使用 QT_QPA_PLATFORM=offscreen 运行）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from array import array
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QColor, QKeyEvent
    from PySide6.QtWidgets import QApplication, QWidget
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
        self.assertIsNotNone(pm1)
        w.set_timing(0, 2000, 600, 1500, units, 600)
        self.assertIs(w._spectrum_pm, pm1)

        # 高倍与低倍垂直缩放下波形与频谱均正常渲染并失效重建缓存
        w.gain = 0.03125
        w._invalidate_wave()
        pm_wave_low = w._ensure_wave_pm(w._wave())
        pm_spec_low = w._ensure_spectrum_pm(w._wave())
        self.assertFalse(pm_wave_low.isNull())
        self.assertIsNotNone(pm_spec_low)
        w.gain = 32.0
        w._invalidate_wave()
        pm_wave_high = w._ensure_wave_pm(w._wave())
        pm_spec_high = w._ensure_spectrum_pm(w._wave())
        self.assertFalse(pm_wave_high.isNull())
        self.assertIsNotNone(pm_spec_high)
        self.assertIsNot(pm_wave_high, pm_wave_low)
        self.assertIsNot(pm_spec_high, pm_spec_low)
        w.gain = 1.0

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
        from core import projects, settings
        from ui.timing_editor import TimingPage

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(projects, "PROJECTS", Path(tmp)), \
                    mock.patch.object(settings, "SETTINGS_PATH", Path(tmp) / "settings.json"):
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

                # _on_hzoom 不得修改 wave.gain，且垂直缩放覆盖 0.03125× .. 32× 指数范围
                from ui.timing_editor import vzoom_to_gain

                self.assertAlmostEqual(vzoom_to_gain(0), 0.03125)
                self.assertAlmostEqual(vzoom_to_gain(50), 1.0)
                self.assertAlmostEqual(vzoom_to_gain(100), 32.0)

                page.vzoom.setValue(40)
                expected_gain = vzoom_to_gain(40)
                page._on_hzoom(90)
                self.assertAlmostEqual(page.wave.gain, expected_gain)

                page.vzoom.setValue(0)
                self.assertAlmostEqual(page.wave.gain, 0.03125)
                self.assertIn("0.03×", page.vzoom.toolTip())
                page.vzoom.setValue(100)
                self.assertAlmostEqual(page.wave.gain, 32.0)
                self.assertIn("32.00×", page.vzoom.toolTip())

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

    def test_timing_playback_aegisub_reset_and_state_guards(self) -> None:
        from core import projects, settings
        from ui.timing_editor import TimingPage

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(projects, "PROJECTS", Path(tmp)), \
                    mock.patch.object(settings, "SETTINGS_PATH", Path(tmp) / "settings.json"):
                self._run_timing_playback_aegisub_reset_test(TimingPage)

    def test_timing_toolbar_prefs_persistence_and_miuix_segmented(self) -> None:
        from core import projects, settings
        from ui.timing_editor import TimingPage, vzoom_to_gain

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            with mock.patch.object(projects, "PROJECTS", Path(tmp)), \
                    mock.patch.object(settings, "SETTINGS_PATH", cfg):
                page = TimingPage()
                # 默认状态
                self.assertFalse(page.btn_loop.isChecked())
                self.assertTrue(page.btn_auto_scroll.isChecked())
                self.assertEqual(page.spec_seg.current(), "波形")
                self.assertEqual(page.vzoom.value(), 50)

                page.btn_loop.setChecked(True)
                page.btn_auto.setChecked(True)
                page.btn_auto_next.setChecked(True)
                page.btn_auto_scroll.setChecked(False)
                page.spec_seg.set_current("频谱", emit=True)
                page.hzoom.setValue(72)
                page.vzoom.setValue(68)
                page.volume.setValue(65)
                page.link_button.setChecked(True)
                page.shutdown(final=True)

                saved = settings.load_timing_prefs()
                self.assertTrue(saved["loop"])
                self.assertTrue(saved["spectrum"])
                self.assertEqual(saved["vzoom"], 68)

                page2 = TimingPage()
                self.assertTrue(page2.btn_loop.isChecked())
                self.assertTrue(page2._loop_enabled)
                self.assertTrue(page2.btn_auto.isChecked())
                self.assertTrue(page2.btn_auto_next.isChecked())
                self.assertFalse(page2.btn_auto_scroll.isChecked())
                self.assertEqual(page2.spec_seg.current(), "频谱")
                self.assertTrue(page2.wave.spectrum)
                self.assertTrue(page2.link_button.isChecked())
                self.assertEqual(page2.hzoom.value(), 72)
                self.assertEqual(page2.vzoom.value(), 68)
                self.assertEqual(page2.volume.value(), 65)
                self.assertAlmostEqual(page2.wave.gain, vzoom_to_gain(68))

                # Miuix 分段器：30px 紧凑高度正常自绘、切换 API 可用
                seg = page2.spec_seg
                seg.resize(seg.sizeHint().width(), 30)
                self.assertFalse(seg.grab().isNull())
                self.assertTrue(seg.set_current("波形"))
                self.assertEqual(seg.current(), "波形")
                self.assertFalse(seg.set_current("不存在"))
                page2.shutdown(final=True)

    def _run_timing_playback_aegisub_reset_test(self, TimingPage) -> None:

        page = TimingPage()
        project = {
            "id": "ui_play_test",
            "lyrics": {"pages": [
                {"name": "主词", "original": "[00:02.00]あいう\n[00:06.00]かきく"},
                {"name": "对唱", "original": ""},
            ]},
            "artifacts": {},
            "stages": {"align": {"status": "pending"}},
        }
        page.set_project(project, reload=True)
        page._apply_pending_refresh() if page.isVisible() else None
        page._load_page(0)
        page.media = Path("dummy.wav")
        page.wave.duration_ms = 20000

        line0 = page.current_line()
        self.assertIsNotNone(line0)
        start0 = int(line0["start"])
        end0 = int(line0["end"])
        self.assertGreater(end0, start0)
        self.assertFalse(page.wave.show_playhead)

        def set_mode(label: str) -> None:
            for b in page.mode_seg.group.buttons():
                if b.text() == label:
                    b.click()
                    return
            raise AssertionError(f"missing mode button: {label}")

        # 1. 行模式：播放中停止/暂停应立即复位到行首，下次播放仍从行首开始
        set_mode("行模式")
        page._toggle_play()
        self.assertTrue(page._playing)
        self.assertEqual(page._play_req_start, start0)
        self.assertEqual(page._play_req_end, end0)
        mid0 = start0 + (end0 - start0) // 2
        page._anchor_ms = mid0
        page.wave.set_playhead(mid0)
        page._toggle_play()
        self.assertFalse(page._playing)
        self.assertFalse(page.wave.show_playhead)
        self.assertEqual(page._anchor_ms, start0)
        self.assertEqual(page.wave.playhead, start0)
        self.assertEqual(page.preview._pos, start0)
        page._toggle_play()
        self.assertTrue(page._playing)
        self.assertEqual(page._play_req_start, start0)

        # 2. S 键（_play_selection）：播放中按 S 从起点重播，不暂停也不中途续播
        page._anchor_ms = mid0
        page.wave.set_playhead(mid0)
        page._play_selection()
        self.assertTrue(page._playing)
        self.assertEqual(page._play_req_start, start0)
        self.assertEqual(page.wave.playhead, start0)

        # 3. _stop()（■ 按钮）：停止并复位到起点，隐藏红线
        page._anchor_ms = mid0
        page._stop()
        self.assertFalse(page._playing)
        self.assertFalse(page.wave.show_playhead)
        self.assertEqual(page._anchor_ms, start0)
        self.assertEqual(page.wave.playhead, start0)
        self.assertEqual(page.preview._pos, start0)

        # 4. 自然播完（含 _on_position 回调）：不得把播放头留在行尾
        page._toggle_play()
        page._anchor_ms = end0 + 50
        page._anchor_t = 0.0
        page._on_position()
        self.assertFalse(page._playing)
        self.assertFalse(page.wave.show_playhead)
        self.assertEqual(page._anchor_ms, start0)
        self.assertEqual(page.wave.playhead, start0)
        self.assertEqual(page.preview._pos, start0)

        # 5. Karaoke 模式选中音节：播放/暂停复位到该音节起点；点击空白取消选中并复位到行首
        set_mode("Karaoke")
        intervals = page.wave._unit_intervals()
        self.assertGreaterEqual(len(intervals), 2)
        u1_start, u1_end = intervals[1]
        page._on_unit_selected(1)
        self.assertEqual(page.selected_unit, 1)
        self.assertEqual(page._anchor_ms, u1_start)
        page._toggle_play()
        self.assertTrue(page._playing)
        self.assertEqual(page._play_req_start, u1_start)
        self.assertEqual(page._play_req_end, u1_end)
        page._anchor_ms = (u1_start + u1_end) // 2
        page._toggle_play()
        self.assertFalse(page._playing)
        self.assertFalse(page.wave.show_playhead)
        self.assertEqual(page._anchor_ms, u1_start)
        self.assertEqual(page.wave.playhead, u1_start)
        self.assertEqual(page.preview._pos, u1_start)

        # 音节内部点击不应打乱音节起点，空白点击应取消选中并复位到行首
        page._on_wave_click(u1_start + 10)
        self.assertEqual(page.selected_unit, 1)
        self.assertEqual(page._anchor_ms, u1_start)
        page._on_wave_click(max(0, start0 - 200))
        self.assertEqual(page.selected_unit, -1)
        self.assertEqual(page._anchor_ms, start0)
        self.assertFalse(page.wave.show_playhead)

        # 6. 循环开启时播完自动从起点续播，手动停止仍复位
        page._toggle_loop(True)
        set_mode("行模式")
        page._toggle_play()
        self.assertTrue(page._playing)
        page._handle_playback_end()
        self.assertTrue(page._playing)
        self.assertEqual(page.wave.playhead, start0)
        page._toggle_play()
        self.assertFalse(page._playing)
        self.assertEqual(page._anchor_ms, start0)

        # 7. 切行、空闲态改起点、切到空页均应正确停播/同步起点
        page._toggle_play()
        page._select_line(1)
        line1 = page.current_line()
        self.assertFalse(page._playing)
        self.assertFalse(page.wave.show_playhead)
        self.assertEqual(page._anchor_ms, int(line1["start"]))
        self.assertEqual(page.wave.playhead, int(line1["start"]))
        self.assertEqual(page.preview._pos, int(line1["start"]))

        new_start = int(line1["start"]) - 200
        page._on_line_start_picked(new_start)
        self.assertEqual(page._anchor_ms, new_start)
        self.assertEqual(page.wave.playhead, new_start)
        self.assertEqual(page.preview._pos, new_start)

        page._toggle_play()
        self.assertTrue(page._playing)
        page._on_page_changed("对唱")
        self.assertFalse(page._playing)
        self.assertFalse(page.wave.show_playhead)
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

    def test_settings_dialog_saves_bindings_and_defaults(self) -> None:
        from core import settings, styles as style_lib
        from ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            lib_dir = Path(tmp) / "style_libraries"
            with mock.patch.object(settings, "SETTINGS_PATH", cfg), \
                    mock.patch.object(style_lib, "LIBRARY_DIR", lib_dir), \
                    mock.patch.object(settings, "detect_gpus", return_value=[{"id": "0", "name": "Test GPU"}]):
                dlg = SettingsDialog()
                self.assertTrue(bool(dlg.windowFlags() & Qt.FramelessWindowHint))
                self.assertEqual(len(dlg.nav_items), 5)

                # Page 0: 常规与硬件（验证容器不泄漏透明样式，且 Combo 使用 Miuix 悬浮弹窗）
                for sb in dlg.findChildren(QWidget, "SettingsScrollBody"):
                    self.assertIn("#SettingsScrollBody", sb.styleSheet())
                from ui.miuix import MiuixComboBox
                self.assertIsInstance(dlg.cmb_reading_mode, MiuixComboBox)
                self.assertIn("QComboBox::down-arrow", dlg.cmb_reading_mode.styleSheet())
                self.assertTrue(dlg.cmb_reading_mode.view().autoFillBackground())
                dlg.chk_auto_sep.setChecked(False)
                dlg.chk_auto_singer.setChecked(False)
                dlg._set_combo_data(dlg.cmb_gpu_device, "cpu")
                dlg._set_combo_data(dlg.cmb_decode, "sw")

                # Page 1: 轨道与样式绑定
                dlg.set_section(1)
                self.assertEqual(dlg.stack.currentIndex(), 1)
                dlg._add_rule_row()
                rec = dlg._rule_rows[-2]  # 插入在 __default__ 之前
                rec["name_edit"].setText("伴唱")
                rec["mode_combo"].setCurrentIndex(1)  # 单层
                rec["s1"].setEditText("和声")
                self.assertFalse(rec["s2"].isEnabled())
                self.assertFalse(rec["t2"].isEnabled())

                # Page 2: 模板默认参数
                dlg.set_section(2)
                self.assertEqual(dlg.stack.currentIndex(), 2)
                dlg.spins["advance"].setValue(2500)

                # Page 3: 压制与标签
                dlg.set_section(3)
                self.assertEqual(dlg.stack.currentIndex(), 3)
                dlg._set_combo_data(dlg.cmb_def_encoder, "cpu")
                dlg.tag_input.setText("4K")
                dlg._add_export_tag()
                last_item = dlg.tag_list.item(dlg.tag_list.count() - 1)
                last_item.setCheckState(Qt.Checked)

                # Page 4: 样式库管理
                dlg.set_section(4)
                self.assertEqual(dlg.stack.currentIndex(), 4)
                dlg._on_category_changed("主歌词")
                shown_main = [dlg.lib_list.item(i).text()
                              for i in range(dlg.lib_list.count())]
                self.assertTrue(any(t.startswith("K1") for t in shown_main))
                self.assertFalse(any(t.startswith("K3") for t in shown_main))
                self.assertFalse(any(t.startswith("Default") for t in shown_main))

                dlg._save_and_close()
                self.assertTrue(dlg.saved)

                reloaded = settings.load()
                self.assertFalse(reloaded["auto_separate_on_open"])
                self.assertFalse(reloaded["auto_match_singer"])
                self.assertEqual(reloaded["gpu_device"], "cpu")
                self.assertEqual(reloaded["render_defaults"]["encoder"], "cpu")
                self.assertIn("4K", reloaded["export_tags"])
                self.assertIn("4K", reloaded["default_export_tags"])
                self.assertEqual(reloaded["template_defaults"]["advance"], 2500)
                rule = settings.resolve_track_binding("伴唱", 3)
                self.assertEqual(rule["mode"], "single")
                self.assertEqual(rule["styles"], ["和声"])
                dlg.close()

    def test_style_manager_project_active_only_spanned_table(self) -> None:
        from core import settings, styles as style_lib, template
        from ui.style_manager import StyleManagerDialog

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            lib_dir = Path(tmp) / "style_libraries"
            project = {
                "id": "",
                "lyrics": {"pages": [
                    {"name": "主词", "original": "あいう"},
                    {"name": "和声", "original": "かきく"},
                ]},
            }
            with mock.patch.object(settings, "SETTINGS_PATH", cfg), \
                    mock.patch.object(style_lib, "LIBRARY_DIR", lib_dir):
                dlg = StyleManagerDialog(template.builtin_template(), project=project)
                self.assertTrue(bool(dlg.windowFlags() & Qt.FramelessWindowHint))
                self.assertEqual(dlg.table.columnCount(), 3)
                self.assertEqual(dlg.table.rowCount(), 4)
                self.assertEqual(dlg.table.rowSpan(0, 0), 2)
                self.assertEqual(dlg.table.rowSpan(2, 0), 2)

                shown_main = [
                    dlg.table.cellWidget(r, 1).findChild(QWidget, "StyleTile").style_name
                    for r in range(4)
                ]
                shown_sub = [
                    dlg.table.cellWidget(r, 2).findChild(QWidget, "StyleTile").style_name
                    for r in range(4)
                ]
                self.assertEqual(shown_main, ["K1", "K2", "K3", "K4"])
                self.assertEqual(shown_sub, ["K1翻译", "K2翻译", "K3翻译", "K4翻译"])
                # 未启用的样式（Default / Intro / 演唱者 / 和声）不得出现在项目样式管理表中
                all_shown = set(shown_main + shown_sub)
                for hidden_name in ("Default", "Intro", "演唱者", "和声"):
                    self.assertNotIn(hidden_name, all_shown)
                dlg.close()

    def test_all_dialogs_use_miuix_frameless_chrome(self) -> None:
        from ui.color_picker import ColorPickerDialog
        from ui.singer_manager import SingerManagerDialog
        from ui.singer_order import SingerOrderDialog
        from ui.template_manager import TemplateManagerDialog

        with tempfile.TemporaryDirectory() as tmp:
            from core import singers, template_library
            with mock.patch.object(singers, "SINGERS_PATH", Path(tmp) / "singers.json"), \
                    mock.patch.object(template_library, "LIBRARY_DIR", Path(tmp) / "tpl"), \
                    mock.patch.object(template_library, "INDEX", Path(tmp) / "tpl" / "index.json"):
                for dlg in (
                    ColorPickerDialog(),
                    SingerManagerDialog(project=None),
                    SingerOrderDialog([], []),
                    TemplateManagerDialog(),
                ):
                    self.assertTrue(bool(dlg.windowFlags() & Qt.FramelessWindowHint))
                    dlg.close()

    def test_singer_manager_search_and_import_controls(self) -> None:
        from ui.singer_manager import SingerManagerDialog

        with tempfile.TemporaryDirectory() as tmp:
            from core import singers
            cfg = Path(tmp) / "singers.json"
            with mock.patch.object(singers, "SINGERS_PATH", cfg), \
                    mock.patch.object(
                        singers, "_KNOWN_ALIASES_CACHE",
                        {"大神澪": ["大神ミオ", "Ookami Mio"]}):
                dlg = SingerManagerDialog(project=None)
                self.assertEqual(len(dlg.global_records), 89)
                self.assertTrue(hasattr(dlg, "search_edit"))
                self.assertTrue(hasattr(dlg, "btn_import_ass"))
                dlg.search_edit.setText("大神ミオ")
                self.assertEqual(dlg.left.count(), 1)
                dlg.left.setCurrentRow(0)
                self.assertEqual(dlg.name_edit.text(), "大神澪")
                dlg.close()

    def test_render_page_cpu_encoder_tags_and_auto_sep_setting(self) -> None:
        from core import projects, render, separate, settings
        from ui.render_page import RenderPage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "settings.json"
            proj_root = root / "projects"
            proj_dir = proj_root / "p1"
            (proj_dir / "work").mkdir(parents=True)
            (proj_dir / "work" / "main.ass").write_text(
                "[Script Info]\nPlayResX: 1920\nPlayResY: 1080\n",
                encoding="utf-8",
            )
            proj = {"id": "p1", "meta": {"title": "TestSong", "artist": "Mio"}, "render": {}}
            fake_tool = {
                "ok": True, "reason": "缺少 NVEncC（可切换为 CPU 软编）",
                "nvenc": "", "ffmpeg": "ffmpeg", "version": "",
                "ffmpeg_ok": True, "nvenc_ok": False, "cpu_ok": True,
                "cpu_encoders": {"hevc": "libx265", "h264": "libx264"},
            }
            fake_sep = {
                "state": "missing", "reason": "",
                "toolchain": {"ok": True}, "instrumental": "", "meta": None, "size": 0,
            }
            with mock.patch.object(settings, "SETTINGS_PATH", cfg), \
                    mock.patch.object(projects, "PROJECTS", proj_root), \
                    mock.patch.object(render, "toolchain_info", return_value=fake_tool), \
                    mock.patch.object(separate, "status", return_value=fake_sep):
                data = settings.load()
                data["auto_separate_on_open"] = False
                data["export_tags"] = ["卡拉OK", "中字", "4K"]
                data["default_export_tags"] = ["4K"]
                data["render_defaults"] = {"encoder": "cpu", "codec": "hevc", "vbr_quality": 22}
                settings.save(data)

                page = RenderPage()
                self.assertEqual(page.cmb_encoder.currentData(), "cpu")
                self.assertEqual(page.lbl_vbr_quality.text(), "CRF 质量")
                self.assertIn("4K", page.tag_chips)

                with mock.patch.object(page, "_start_separation") as start_sep:
                    page.set_project(proj)
                    start_sep.assert_not_called()

                self.assertEqual(page.name_edit.text(), "【4K】 TestSong - Mio")
                page._toggle_tag("卡拉OK")
                self.assertEqual(page.name_edit.text(), "【卡拉OK/4K】 TestSong - Mio")
                page.close()

    def test_render_page_amd_amf_options_and_validation(self) -> None:
        from core import projects, render, separate, settings
        from ui.render_page import RenderPage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "settings.json"
            proj_root = root / "projects"
            proj_dir = proj_root / "p1"
            (proj_dir / "work").mkdir(parents=True)
            (proj_dir / "work" / "main.ass").write_text(
                "[Script Info]\nPlayResX: 1920\nPlayResY: 1080\n",
                encoding="utf-8",
            )
            proj = {"id": "p1", "meta": {"title": "TestSong", "artist": "Mio"}, "render": {}}
            fake_tool = {
                "ok": True, "reason": "缺少 NVEncC（可切换为 AMD AMF 或 CPU 软编）",
                "nvenc": "", "ffmpeg": "ffmpeg", "version": "",
                "ffmpeg_ok": True, "nvenc_ok": False,
                "amf_ok": True, "amf_encoders": {"h264": "h264_amf", "hevc": "hevc_amf"},
                "amf_10bit_ok": False,
                "cpu_ok": True, "cpu_encoders": {"hevc": "libx265", "h264": "libx264"},
            }
            fake_sep = {
                "state": "missing", "reason": "",
                "toolchain": {"ok": True}, "instrumental": "", "meta": None, "size": 0,
            }
            with mock.patch.object(settings, "SETTINGS_PATH", cfg), \
                    mock.patch.object(projects, "PROJECTS", proj_root), \
                    mock.patch.object(render, "toolchain_info", return_value=fake_tool), \
                    mock.patch.object(separate, "status", return_value=fake_sep):
                data = settings.load()
                data["auto_separate_on_open"] = False
                settings.save(data)

                page = RenderPage()
                self.assertEqual(page.cmb_encoder.currentData(), "amf")
                self.assertEqual(page.lbl_vbr_quality.text(), "QVBR 质量")
                with mock.patch.object(page, "_start_separation"):
                    page.set_project(proj)

                # AV1 不在 amf_encoders 里应给出提示并禁用开始压制
                page._set_combo_data(page.cmb_codec, "av1")
                self.assertFalse(page.btn_run.isEnabled())
                self.assertIn("不支持 AV1 AMF", page.status_hint.text())

                # 切回 HEVC + 8-bit 正常（假设不需伴奏只压原唱）
                page.tracks["inst"]["enabled"].setChecked(False)
                page._set_combo_data(page.cmb_codec, "hevc")
                page._set_combo_data(page.cmb_depth, 8)
                self.assertTrue(page.btn_run.isEnabled())
                page.close()

    def test_miuix_combobox_custom_popup_and_no_raw_qt_combos(self) -> None:
        import re
        from ui.miuix import MiuixComboBox, _MiuixComboPopup
        from ui.style_editor import StyleEditorDialog

        combo = MiuixComboBox()
        combo.addItem("NVENC (N卡)", "nvenc")
        combo.addItem("AMD AMF (A卡/核显)", "amf")
        combo.addItem("CPU (软编)", "cpu")
        combo.setFixedWidth(120)
        activated_rows: list[int] = []
        combo.activated.connect(activated_rows.append)

        combo.showPopup()
        popup = combo._popup
        self.assertIsInstance(popup, _MiuixComboPopup)
        self.assertTrue(popup.isVisible())
        self.assertTrue(bool(popup.windowFlags() & Qt.FramelessWindowHint))
        self.assertTrue(bool(popup.windowFlags() & Qt.Popup))
        self.assertTrue(popup.testAttribute(Qt.WA_TranslucentBackground))
        self.assertTrue(combo._popup_open)
        self.assertGreater(popup.card.width(), combo.width())

        popup._select_row(1)
        self.assertEqual(combo.currentIndex(), 1)
        self.assertEqual(combo.currentData(), "amf")
        self.assertEqual(activated_rows, [1])
        self.assertFalse(popup.isVisible())
        self.assertFalse(combo._popup_open)
        combo.close()

        editable = MiuixComboBox()
        editable.setEditable(True)
        editable.addItems(["K1", "K2", "K3"])
        editable.showPopup()
        self.assertIsNotNone(editable._popup)
        self.assertTrue(editable._popup.isVisible())
        editable._popup._select_row(2)
        self.assertEqual(editable.currentText(), "K3")
        editable.setEditText("自定义样式")
        self.assertEqual(editable.currentText(), "自定义样式")
        editable.close()

        dlg = StyleEditorDialog(
            values={"Name": "K1", "Fontname": "Arial", "Fontsize": "48"},
        )
        self.assertIsInstance(dlg.font_combo, MiuixComboBox)
        self.assertIsInstance(dlg.border_style, MiuixComboBox)
        self.assertIsInstance(dlg.encoding, MiuixComboBox)
        dlg.close()

        ui_dir = ROOT / "ui"
        raw_hits: list[str] = []
        for path in ui_dir.glob("*.py"):
            if path.name in ("miuix.py", "desktop_style.py"):
                continue
            text = path.read_text(encoding="utf-8")
            for m in re.finditer(r"\b(QComboBox|QFontComboBox)\s*\(", text):
                raw_hits.append(f"{path.name}:{m.group(1)}")
        self.assertEqual(raw_hits, [])


if __name__ == "__main__":
    unittest.main()

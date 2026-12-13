"""纯 Python 核心模块回归测试（无 Qt 依赖，可在任意平台直接运行）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from array import array
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import alignment, assfile, audio, preview, reading, render, settings, singers, styles, template, timing  # noqa: E402


class AlignmentTests(unittest.TestCase):
    def test_scale_durations_preserves_k0_and_exact_sum(self) -> None:
        units = [
            {"base": "", "furi": "", "marker": "#|", "dur": 0},
            {"base": "漢", "furi": "かん", "dur": 40},
            {"base": "#", "furi": "じ", "dur": 60},
            {"base": "", "furi": "", "marker": "", "dur": 0},
        ]
        alignment.scale_durations(units, 55)
        self.assertEqual(units[0]["dur"], 0)
        self.assertEqual(units[3]["dur"], 0)
        self.assertEqual(sum(u["dur"] for u in units), 55)
        self.assertGreater(units[1]["dur"], 0)
        self.assertGreater(units[2]["dur"], 0)

    def test_scale_durations_short_line_not_stretched(self) -> None:
        units = [{"base": "a", "furi": "", "dur": 5},
                 {"base": "b", "furi": "", "dur": 5},
                 {"base": "c", "furi": "", "dur": 5},
                 {"base": "d", "furi": "", "dur": 5}]
        alignment.scale_durations(units, 2)
        self.assertEqual(sum(u["dur"] for u in units), 2)
        self.assertTrue(all(u["dur"] >= 0 for u in units))

    def test_scale_durations_all_zero_input(self) -> None:
        units = [
            {"base": "", "furi": "", "marker": "#|", "dur": 0},
            {"base": "あ", "furi": "", "dur": 0},
            {"base": "い", "furi": "", "dur": 0},
        ]
        alignment.scale_durations(units, 30)
        self.assertEqual(units[0]["dur"], 0)
        self.assertEqual(units[1]["dur"] + units[2]["dur"], 30)

    def test_normalize_preserves_marker_and_extra_fields(self) -> None:
        artifact = {
            "created": 123.0,
            "pages": [{
                "name": "主词",
                "lines": [{
                    "text": "{漢|かん}あ",
                    "start": 100,
                    "end": 1100,
                    "actor": "SingerA",
                    "translation_actors": ["SingerA", "SingerB"],
                    "units": [
                        {"base": "", "furi": "", "marker": "#|", "dur": 0},
                        {"base": "漢", "furi": "かん", "dur": 50,
                         "actor": "SingerA", "issue": "short_unit", "confidence": 0.4},
                        {"base": "あ", "furi": "", "dur": 50},
                    ],
                }],
            }],
        }
        norm = alignment.normalize(artifact)
        self.assertIsNotNone(norm)
        u0, u1, _u2 = norm["pages"][0]["lines"][0]["units"]
        self.assertEqual(u0["marker"], "#|")
        self.assertEqual(u1["actor"], "SingerA")
        self.assertEqual(u1["issue"], "short_unit")
        self.assertAlmostEqual(u1["confidence"], 0.4)
        self.assertEqual(norm["pages"][0]["lines"][0]["actor"], "SingerA")
        self.assertEqual(
            norm["pages"][0]["lines"][0]["translation_actors"],
            ["SingerA", "SingerB"],
        )

    def test_reset_page_defaults_idempotent(self) -> None:
        project = {
            "id": "p1",
            "lyrics": {"pages": [{"name": "主词", "original": "あいう\nかきく"}]},
            "artifacts": {},
        }
        changed_first = alignment.reset_page_defaults(project, 0, start=0, end=5000)
        self.assertFalse(changed_first)  # build() 已生成 0-5000 默认时间
        project["artifacts"]["align"] = alignment.build(project)
        # 改成非默认后再重置
        project["artifacts"]["align"]["pages"][0]["lines"][0]["start"] = 1000
        project["artifacts"]["align"]["pages"][0]["lines"][0]["end"] = 3000
        self.assertTrue(alignment.reset_page_defaults(project, 0, start=0, end=5000))
        self.assertFalse(alignment.reset_page_defaults(project, 0, start=0, end=5000))

    def test_parse_karaoke_text_variants(self) -> None:
        text = r"{\-Alice\kf25}綺麗|き{\ko15}#|れ{\K10}い{\-Bob}{\k20}だよ"
        units = alignment.parse_karaoke_text(text)
        self.assertIsNotNone(units)
        self.assertEqual(len(units), 4)
        self.assertEqual(units[0], {"base": "綺麗", "furi": "き", "dur": 25, "actor": "Alice"})
        self.assertEqual(units[1], {"base": "#", "furi": "れ", "dur": 15})
        self.assertEqual(units[2], {"base": "い", "furi": "", "dur": 10})
        self.assertEqual(units[3], {"base": "だよ", "furi": "", "dur": 20, "actor": "Bob"})

        marker_units = alignment.parse_karaoke_text(r"{\k0}#|{\k10}あ")
        self.assertEqual(marker_units[0]["marker"], "#|")


class AssfileTests(unittest.TestCase):
    def test_parse_karaoke_uppercase_K(self) -> None:
        syls = assfile.parse_karaoke(r"{\K25}き{\kf15}み")
        self.assertEqual([s["dur"] for s in syls], [25, 15])
        self.assertEqual([s["base"] for s in syls], ["き", "み"])

    def test_save_sanitizes_comma_in_style_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ass"
            doc = assfile.AssFile()
            vals = {k: "0" for k in assfile.STYLE_FIELDS}
            vals["Name"] = "Bad,Name"
            vals["Fontname"] = "Font,A"
            doc.styles = [assfile.Style(vals)]
            assfile.save(doc, path)
            reloaded = assfile.load(path)
            self.assertEqual(len(reloaded.styles), 1)
            self.assertNotIn(",", reloaded.styles[0].name)


class AudioPyramidTests(unittest.TestCase):
    def test_concurrent_pyramid_save_and_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "song.wav"
            media.write_bytes(b"RIFF0000")
            work = root / "work"
            work.mkdir()
            samples = array("h", [((i * 137) % 20000) - 10000 for i in range(4096)])
            levels = audio.build_pyramid(samples, blocks=(256, 2048))
            self.assertEqual(len(levels), 2)

            errors: list[Exception] = []
            with mock.patch("core.projects.workdir", return_value=work):
                def worker():
                    try:
                        for _ in range(10):
                            audio.save_pyramid({"id": "t"}, media, levels)
                            loaded = audio.load_pyramid({"id": "t"}, media)
                            assert loaded is not None
                            assert len(loaded) == 2
                    except Exception as exc:  # noqa: BLE001
                        errors.append(exc)

                threads = [threading.Thread(target=worker) for _ in range(4)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            self.assertEqual(errors, [])


class TrackBindingAndTemplateTests(unittest.TestCase):
    def test_resolve_track_binding_defaults_and_custom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            with mock.patch.object(settings, "SETTINGS_PATH", cfg):
                main_rule = settings.resolve_track_binding("主词", 0)
                self.assertEqual(main_rule["mode"], "dual")
                self.assertEqual(main_rule["styles"], ["K1", "K2"])
                self.assertEqual(main_rule["trans_styles"], ["K1翻译", "K2翻译"])
                self.assertTrue(main_rule["countdown"])

                harmony_rule = settings.resolve_track_binding("和声", 1)
                self.assertEqual(harmony_rule["styles"], ["K3", "K4"])
                self.assertEqual(harmony_rule["trans_styles"], ["K3翻译", "K4翻译"])
                self.assertFalse(harmony_rule["countdown"])

                duet_rule = settings.resolve_track_binding("对唱", 2)
                self.assertEqual(duet_rule["styles"], ["K3", "K4"])

                fuzzy = settings.resolve_track_binding("副歌和声", 3)
                self.assertEqual(fuzzy["rule_key"], "和声")
                self.assertEqual(fuzzy["styles"], ["K3", "K4"])

                fallback = settings.resolve_track_binding("念白", 4)
                self.assertEqual(fallback["rule_key"], "__default__")
                self.assertEqual(fallback["styles"], ["K3", "K4"])

                data = settings.load()
                data["track_bindings"]["念白"] = {
                    "mode": "single",
                    "styles": ["和声"],
                    "trans_styles": [""],
                    "countdown": False,
                }
                settings.save(data)
                custom = settings.resolve_track_binding("念白", 4)
                self.assertEqual(custom["mode"], "single")
                self.assertEqual(custom["styles"], ["和声"])
                self.assertEqual(custom["trans_styles"], [""])

    def test_interleave_single_layer_and_multi_page_rows(self) -> None:
        single_rows = [
            {"start": 2000, "end": 4000, "text": r"{\k100}あ{\k100}い"},
            {"start": 4500, "end": 6000, "text": r"{\k150}う"},
            {"start": 12000, "end": 13500, "text": r"{\k150}え"},
        ]
        conv, intros = timing.interleave(
            single_rows, ["和声"], advance=1000, extend=800, sep=3000,
            countdown=True, countdown_text="●●●", countdown_style="Intro")
        self.assertEqual([r["style"] for r in conv], ["和声", "和声", "和声"])
        self.assertEqual(len(intros), 2)
        self.assertLessEqual(conv[0]["end"], conv[1]["start"])
        self.assertLessEqual(conv[1]["end"], conv[2]["start"])

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            with mock.patch.object(settings, "SETTINGS_PATH", cfg):
                rows = [
                    {"start": 2000, "end": 4000, "text": "m1", "page_index": 0, "page_name": "主词"},
                    {"start": 4200, "end": 6000, "text": "m2", "page_index": 0, "page_name": "主词"},
                    {"start": 2100, "end": 3900, "text": "h1", "page_index": 1, "page_name": "和声"},
                    {"start": 4100, "end": 5800, "text": "h2", "page_index": 1, "page_name": "和声"},
                ]
                merged, page_intros = template.interleave_rows(
                    rows, {"advance": 1000, "extend": 800, "sep": 4000,
                           "countdown": True, "countdown_text": "●●●"})
                main_ev = [e for e in merged if e["page_index"] == 0]
                harm_ev = [e for e in merged if e["page_index"] == 1]
                self.assertEqual([e["style"] for e in main_ev], ["K1", "K2"])
                self.assertEqual([e["trans_style"] for e in main_ev], ["K1翻译", "K2翻译"])
                self.assertEqual([e["style"] for e in harm_ev], ["K3", "K4"])
                self.assertEqual([e["trans_style"] for e in harm_ev], ["K3翻译", "K4翻译"])
                # 默认只有主词生成 Intro 倒计时，和声不重复生成
                self.assertEqual(len(page_intros), 1)

    def test_ensure_template_style_hooks_registers_custom_styles(self) -> None:
        doc = assfile.load(template.builtin_template())
        added = template._ensure_template_style_hooks(
            doc, {"K5", "副歌"}, {"K5翻译", "副歌翻译"})
        self.assertIn("K5", added)
        self.assertIn("K5翻译", added)
        comments = "\n".join(ev.text for ev in doc.events if ev.comment)
        self.assertIn("K5=true", comments)
        self.assertIn("副歌=true", comments)
        self.assertIn('line.styleref.name=="K5翻译"', comments)
        self.assertIn('line.styleref.name=="副歌翻译"', comments)

    def test_style_category_classification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            with mock.patch.object(settings, "SETTINGS_PATH", cfg):
                self.assertEqual(styles.classify_style("K1"), "主歌词")
                self.assertEqual(styles.classify_style("K2"), "主歌词")
                self.assertEqual(styles.classify_style("K3"), "和声 / 对唱")
                self.assertEqual(styles.classify_style("和声"), "和声 / 对唱")
                self.assertEqual(styles.classify_style("K1翻译"), "翻译")
                self.assertEqual(styles.classify_style("K3翻译"), "翻译")
                self.assertEqual(styles.classify_style("Default"), "信息 / 辅助")
                self.assertEqual(styles.classify_style("Intro"), "信息 / 辅助")
                self.assertEqual(styles.classify_style("演唱者"), "信息 / 辅助")


class OriginalSizeFilterTests(unittest.TestCase):
    def test_read_play_res_and_missing_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(assfile.read_play_res(root / "missing.ass"))

            no_res = root / "no_res.ass"
            no_res.write_text("[Script Info]\nScriptType: v4.00+\n[Events]\n",
                              encoding="utf-8")
            self.assertIsNone(assfile.read_play_res(no_res))

            valid = root / "valid.ass"
            valid.write_text(
                "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n[V4+ Styles]\n",
                encoding="utf-8-sig",
            )
            self.assertEqual(assfile.read_play_res(valid), (1920, 1080))

    def test_preview_commands_include_original_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "work"
            (workdir / "preview").mkdir(parents=True)
            main_ass = workdir / "main.ass"
            main_ass.write_text(
                "[Script Info]\nPlayResX: 1920\nPlayResY: 1080\n",
                encoding="utf-8",
            )
            still_ass = workdir / "preview" / "still.ass"
            still_ass.write_text(
                "[Script Info]\nPlayResX: 1920\nPlayResY: 1080\n",
                encoding="utf-8",
            )
            tail_ass = workdir / "preview" / "tail.ass"
            tail_ass.write_text("[Script Info]\nScriptType: v4.00+\n",
                                encoding="utf-8")
            media = workdir / "video.mp4"
            media.write_bytes(b"")

            with mock.patch.object(preview, "ffmpeg_path", return_value="ffmpeg"):
                cmd_still = preview.still_command(media, workdir, 3000, still_ass)
                vf_still = cmd_still[cmd_still.index("-vf") + 1]
                self.assertIn("subtitles=preview/still.ass:original_size=1920x1080", vf_still)

                cmd_stream = preview.stream_command(media, workdir, 3000, tail_ass)
                vf_stream = cmd_stream[cmd_stream.index("-vf") + 1]
                self.assertIn("subtitles=preview/tail.ass:original_size=1920x1080", vf_stream)

    def test_render_ffmpeg_prep_includes_original_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "work"
            workdir.mkdir(parents=True)
            (workdir / "main.ass").write_text(
                "[Script Info]\nPlayResX: 1920\nPlayResY: 1080\n",
                encoding="utf-8",
            )
            plan = render._plan({"scale": "720p", "burn": True, "decode": "sw"})
            with mock.patch("shutil.which", return_value="ffmpeg"):
                cmd = render.ffmpeg_prep_command(
                    workdir / "video.mp4", workdir, plan, {"fps": 30.0},
                )
            vf = cmd[cmd.index("-vf") + 1]
            self.assertIn("scale=1280:720:flags=lanczos,ass=main.ass:original_size=1920x1080", vf)


class SingerAssImportTests(unittest.TestCase):
    def test_parse_builtin_template_color_table_and_normalize_colors(self) -> None:
        entries = singers.parse_color_table_from_ass(template.builtin_template())
        self.assertEqual(len(entries), 89)
        by_name = {item["name"]: item for item in entries}
        self.assertEqual(by_name["大神澪"]["primary"], "&H003F23C2&")
        self.assertEqual(by_name["花园Serena"]["primary"], "&H003DA2E7&")
        self.assertEqual(by_name["阿芸达栗丝"]["primary"], "&H00CACFFF&")

    def test_import_from_ass_merges_without_duplicates_and_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "singers.json"
            cfg.write_text(
                json.dumps({"singers": singers.DEFAULT_SINGERS}, ensure_ascii=False),
                encoding="utf-8",
            )
            with mock.patch.object(singers, "SINGERS_PATH", cfg), \
                    mock.patch.object(
                        singers, "_KNOWN_ALIASES_CACHE",
                        {"大神澪": ["大神ミオ", "Ookami Mio"]}):
                merged, stats = singers.import_from_ass(template.builtin_template())
                self.assertEqual(stats, {"total": 89, "added": 85, "updated": 0, "skipped": 4})
                self.assertEqual(len(merged), 89)
                matched = singers.match(["夏宿り", "大神ミオ"])
                self.assertIsNotNone(matched)
                self.assertEqual(matched["name"], "大神澪")
                self.assertEqual(matched["primary"], "&H003F23C2&")

    def test_known_singer_aliases_loads_from_local_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "singer_aliases.json"
            p.write_text(
                json.dumps({"大神澪": ["大神ミオ", "Ookami Mio"]},
                           ensure_ascii=False),
                encoding="utf-8",
            )
            with mock.patch.object(singers, "_ALIAS_FILE", str(p)), \
                    mock.patch.object(singers, "_KNOWN_ALIASES_CACHE", None):
                table = singers._known_singer_aliases()
                self.assertEqual(table["大神澪"], ["大神ミオ", "Ookami Mio"])

    def test_known_singer_aliases_missing_file_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                    singers, "_ALIAS_FILE", str(Path(tmp) / "nope.json")), \
                    mock.patch.object(singers, "_KNOWN_ALIASES_CACHE", None):
                self.assertEqual(singers._known_singer_aliases(), {})


class SettingsGeneralAndRenderTests(unittest.TestCase):
    def test_timing_prefs_defaults_save_and_clamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            with mock.patch.object(settings, "SETTINGS_PATH", cfg):
                prefs = settings.load_timing_prefs()
                self.assertEqual(prefs, settings.DEFAULT_TIMING_PREFS)
                data = settings.load()
                data["gpu_device"] = "cpu"
                settings.save(data)
                merged = settings.save_timing_prefs(
                    {"loop": True, "spectrum": 1, "hzoom": -5, "vzoom": 999})
                self.assertTrue(merged["loop"])
                self.assertTrue(merged["spectrum"])
                self.assertEqual(merged["hzoom"], 0)
                self.assertEqual(merged["vzoom"], 100)
                self.assertEqual(merged["volume"], 80)
                reloaded = settings.load()
                self.assertEqual(reloaded["gpu_device"], "cpu")
                self.assertTrue(reloaded["timing_prefs"]["loop"])
                # 局部更新不应清掉之前保存的字段
                settings.save_timing_prefs({"volume": 40})
                again = settings.load_timing_prefs()
                self.assertTrue(again["loop"])
                self.assertEqual(again["volume"], 40)
    def test_settings_new_fields_and_gpu_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            with mock.patch.object(settings, "SETTINGS_PATH", cfg):
                data = settings.load()
                data["auto_separate_on_open"] = False
                data["auto_match_singer"] = False
                data["gpu_device"] = "1"
                data["render_defaults"] = {
                    "encoder": "cpu",
                    "codec": "h264",
                    "depth": 10,  # H.264 回落 8 bit
                    "preset": "performance",
                    "rate_mode": "vbr",
                    "bitrate": 1200,
                    "vbr_quality": 20,
                    "decode": "sw",
                    "export_cover": True,
                }
                data["export_tags"] = ["卡拉OK", "4K", "卡拉OK", "中字/字幕"]
                data["default_export_tags"] = ["4K", "不存在"]
                settings.save(data)

                reloaded = settings.load()
                self.assertFalse(reloaded["auto_separate_on_open"])
                self.assertFalse(reloaded["auto_match_singer"])
                self.assertEqual(reloaded["gpu_device"], "1")
                self.assertEqual(reloaded["render_defaults"]["encoder"], "cpu")
                self.assertEqual(reloaded["render_defaults"]["depth"], 8)
                self.assertEqual(reloaded["render_defaults"]["vbr_quality"], 20)
                self.assertTrue(reloaded["render_defaults"]["export_cover"])
                self.assertEqual(reloaded["export_tags"], ["卡拉OK", "4K", "中字字幕"])
                self.assertEqual(reloaded["default_export_tags"], ["4K"])

                env_cpu = settings.apply_gpu_env({}, device="cpu")
                self.assertEqual(env_cpu["CUDA_VISIBLE_DEVICES"], "")
                env_gpu = settings.apply_gpu_env({}, device="1")
                self.assertEqual(env_gpu["CUDA_VISIBLE_DEVICES"], "1")
                env_auto = settings.apply_gpu_env({}, device="auto")
                self.assertNotIn("CUDA_VISIBLE_DEVICES", env_auto)

    def test_cpu_render_and_gpu_selection_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            workdir = Path(tmp) / "work"
            workdir.mkdir(parents=True)
            (workdir / "main.ass").write_text(
                "[Script Info]\nPlayResX: 1920\nPlayResY: 1080\n",
                encoding="utf-8",
            )
            media = workdir / "video.mp4"
            out = workdir / "out.mkv"
            probe = {"fps": 30.0, "duration_s": 10.0}

            with mock.patch.object(settings, "SETTINGS_PATH", cfg), \
                    mock.patch.object(settings, "dxgi_device_index", return_value="1"), \
                    mock.patch("shutil.which", return_value="ffmpeg"):
                # x265 10-bit CRF
                plan_265 = render._plan({
                    "encoder": "cpu", "codec": "hevc", "depth": 10,
                    "preset": "quality", "rate_mode": "vbr", "vbr_quality": 20,
                })
                cmd_265 = render.ffmpeg_cpu_command(
                    media, workdir, plan_265, probe, out,
                    cpu_encoders={"hevc": "libx265"},
                )
                self.assertIn("libx265", cmd_265)
                self.assertIn("yuv420p10le", cmd_265)
                self.assertIn("20", cmd_265)
                self.assertIn("-progress", cmd_265)
                self.assertIn("ass=main.ass:original_size=1920x1080", cmd_265[cmd_265.index("-vf") + 1])

                # x264 CBR
                plan_264 = render._plan({
                    "encoder": "cpu", "codec": "h264", "rate_mode": "cbr", "bitrate": 1500,
                })
                cmd_264 = render.ffmpeg_cpu_command(
                    media, workdir, plan_264, probe, out,
                    cpu_encoders={"h264": "libx264"},
                )
                self.assertIn("libx264", cmd_264)
                self.assertIn("-minrate", cmd_264)
                self.assertIn("1500k", cmd_264)

                # AV1 (libsvtav1 & libaom-av1)
                plan_av1 = render._plan({
                    "encoder": "cpu", "codec": "av1", "rate_mode": "vbr", "vbr_quality": 28,
                })
                cmd_svt = render.ffmpeg_cpu_command(
                    media, workdir, plan_av1, probe, out,
                    cpu_encoders={"av1": "libsvtav1"},
                )
                self.assertIn("libsvtav1", cmd_svt)
                cmd_aom = render.ffmpeg_cpu_command(
                    media, workdir, plan_av1, probe, out,
                    cpu_encoders={"av1": "libaom-av1"},
                )
                self.assertIn("libaom-av1", cmd_aom)
                self.assertIn("-row-mt", cmd_aom)

                # GPU device selection for NVENC & ffmpeg CUDA decode
                plan_gpu1 = render._plan({"encoder": "nvenc", "gpu_device": "1", "decode": "hw"})
                prep_gpu1 = render.ffmpeg_prep_command(media, workdir, plan_gpu1, probe)
                nv_gpu1 = render.nvenc_command(plan_gpu1, out)
                self.assertIn("-hwaccel_device", prep_gpu1)
                self.assertIn("1", prep_gpu1)
                self.assertIn("--device", nv_gpu1)
                self.assertIn("1", nv_gpu1)

                plan_cpu_dev = render._plan({"encoder": "cpu", "gpu_device": "cpu", "decode": "hw"})
                self.assertEqual(plan_cpu_dev["decode"], "sw")
                prep_cpu_dev = render.ffmpeg_prep_command(media, workdir, plan_cpu_dev, probe)
                self.assertNotIn("-hwaccel", prep_cpu_dev)

    def test_amd_amf_render_and_multi_vendor_gpu_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            workdir = Path(tmp) / "work"
            workdir.mkdir(parents=True)
            (workdir / "main.ass").write_text(
                "[Script Info]\nPlayResX: 1920\nPlayResY: 1080\n",
                encoding="utf-8",
            )
            media = workdir / "video.mp4"
            out = workdir / "out.mkv"
            probe = {"fps": 30.0, "duration_s": 10.0}

            self.assertEqual(settings.parse_gpu_device("auto"), ("auto", ""))
            self.assertEqual(settings.parse_gpu_device("cpu"), ("cpu", ""))
            self.assertEqual(settings.parse_gpu_device("0"), ("nvidia", "0"))
            self.assertEqual(settings.parse_gpu_device("nvidia:1"), ("nvidia", "1"))
            self.assertEqual(settings.parse_gpu_device("amd:0"), ("amd", "0"))

            with mock.patch.object(settings, "SETTINGS_PATH", cfg), \
                    mock.patch.object(settings, "dxgi_device_index", return_value="1"), \
                    mock.patch("shutil.which", return_value="ffmpeg"):
                data = settings.load()
                data["gpu_device"] = "amd:0"
                settings.save(data)

                cands = preview.proxy_candidates()
                self.assertEqual(cands[0]["name"], "D3D11 + AMF")
                self.assertEqual(settings.apply_gpu_env({}), {})

                # hevc_amf 10-bit QVBR + d3d11va
                plan_amf = render._plan({
                    "encoder": "amf", "codec": "hevc", "depth": 10,
                    "preset": "quality", "rate_mode": "vbr", "vbr_quality": 22,
                    "gpu_device": "amd:0", "decode": "hw",
                })
                cmd_amf = render.ffmpeg_amf_command(
                    media, workdir, plan_amf, probe, out,
                    amf_encoders={"hevc": "hevc_amf"},
                )
                self.assertIn("-hwaccel", cmd_amf)
                self.assertIn("d3d11va", cmd_amf)
                self.assertIn("hevc_amf", cmd_amf)
                self.assertIn("main10", cmd_amf)
                self.assertIn("p010le", cmd_amf)
                self.assertIn("qvbr", cmd_amf)
                self.assertIn("22", cmd_amf)
                self.assertIn("ass=main.ass:original_size=1920x1080", cmd_amf[cmd_amf.index("-vf") + 1])

                # h264_amf CBR
                plan_264 = render._plan({
                    "encoder": "amf", "codec": "h264",
                    "rate_mode": "cbr", "bitrate": 1500, "decode": "sw",
                })
                cmd_264 = render.ffmpeg_amf_command(
                    media, workdir, plan_264, probe, out,
                    amf_encoders={"h264": "h264_amf"},
                )
                self.assertNotIn("-hwaccel", cmd_264)
                self.assertIn("h264_amf", cmd_264)
                self.assertIn("cbr", cmd_264)
                self.assertIn("1500k", cmd_264)

                # av1_amf VBR peak
                plan_av1 = render._plan({
                    "encoder": "amf", "codec": "av1",
                    "rate_mode": "vbr", "vbr_quality": 0, "bitrate": 900,
                })
                cmd_av1 = render.ffmpeg_amf_command(
                    media, workdir, plan_av1, probe, out,
                    amf_encoders={"av1": "av1_amf"},
                )
                self.assertIn("av1_amf", cmd_av1)
                self.assertIn("vbr_peak", cmd_av1)


class LyricSearchCoreTests(unittest.TestCase):
    def test_lyric_search_settings_and_postprocess(self) -> None:
        from core import lyric_search

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            with mock.patch.object(settings, "SETTINGS_PATH", cfg):
                defs = settings.load_lyric_search()
                self.assertEqual(defs["engine"], "auto")
                self.assertEqual(defs["sources"], ["qm", "ne", "kg", "lrclib"])
                self.assertEqual(defs["limit"], 10)

                saved = settings.save_lyric_search({
                    "engine": "builtin",
                    "sources": ["ne", "lrclib", "bad_src"],
                    "default_source": "ne",
                    "keep_timestamps": False,
                    "trans_to_simplified": True,
                    "limit": 99,
                })
                self.assertEqual(saved["engine"], "builtin")
                self.assertEqual(saved["sources"], ["ne", "lrclib"])
                self.assertEqual(saved["default_source"], "ne")
                self.assertFalse(saved["keep_timestamps"])
                self.assertTrue(saved["trans_to_simplified"])
                self.assertEqual(saved["limit"], 30)

        payload = lyric_search.LyricPayload(
            original=(
                "[ti:夏宿り]\n[ar:大神ミオ]\n"
                "[00:01.00]作词：Test\n"
                "[00:02.50][00:02.60]薄<00:02.65>紅が降った跡\n"
            ),
            translation=(
                "[00:01.00]翻譯：Test\n"
                "[00:02.50]淡紅飄落的痕跡\n"
            ),
            source="ne",
            has_timestamps=True,
        )
        orig_ts, trans_ts = lyric_search.postprocess_lyrics(
            payload, keep_timestamps=True, filter_credits=True, trans_to_simplified=True,
        )
        self.assertEqual(orig_ts, "[00:02.50]薄紅が降った跡")
        self.assertIn("痕", trans_ts)
        self.assertNotIn("翻譯", trans_ts)
        self.assertNotIn("[ti:", orig_ts)
        self.assertNotIn("作词", orig_ts)

        orig_plain, trans_plain = lyric_search.postprocess_lyrics(
            payload, keep_timestamps=False, filter_credits=False, trans_to_simplified=False,
        )
        self.assertEqual(orig_plain, "作词：Test\n薄紅が降った跡")
        self.assertIn("飄", trans_plain)

    def test_search_songs_and_fetch_fallback_and_lddc_status(self) -> None:
        from core import lyric_search

        info = lyric_search.lddc_status("")
        self.assertIn("available", info)

        fake_ne = [lyric_search.SearchResult("ne", "123", "SongA", "ArtistA", "Alb", 180000)]
        fake_qm = [lyric_search.SearchResult("qm", "mid1", "SongB", "ArtistB", "Alb2", 200000)]
        with mock.patch.dict(lyric_search._BUILTIN_SEARCHERS, {
            "ne": lambda q, limit: fake_ne,
            "qm": lambda q, limit: fake_qm,
            "kg": lambda q, limit: (_ for _ in ()).throw(RuntimeError("timeout")),
            "lrclib": lambda q, limit: [],
        }):
            items, backend = lyric_search.search_songs(
                "Song", "all", cfg={"engine": "builtin", "sources": ["qm", "ne", "kg", "lrclib"]},
            )
            self.assertEqual(backend, "builtin")
            self.assertEqual([i.song_id for i in items], ["mid1", "123"])

    def test_verbatim_yrc_and_enhanced_lrc_to_alignment_units(self) -> None:
        from core import lyric_search

        yrc = (
            '{"t":0,"c":[{"tx":"作词: Test"}]}\n'
            "[1000,1500](1000,200,0)作词：Someone\n"
            "[3000,2000](3000,400,0)薄(3400,300,0)紅(3700,200,0)が"
            "(3900,500,0)降(4400,300,0)った(4700,300,0)跡\n"
        )
        vlines = lyric_search.parse_yrc(yrc)
        self.assertEqual(len(vlines), 2)
        filtered = lyric_search.filter_verbatim_lines(vlines, filter_credits=True)
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["plain"], "薄紅が降った跡")
        self.assertEqual(filtered[0]["start"], 3000)
        self.assertEqual(filtered[0]["end"], 5000)

        enh = "[00:03.00]<00:03.00>薄<00:03.40>紅<00:03.70>が<00:03.90>降った跡\n"
        v_enh = lyric_search.parse_enhanced_lrc(enh)
        self.assertEqual(len(v_enh), 1)
        self.assertEqual(v_enh[0]["words"][0]["dur"], 400)
        self.assertEqual(v_enh[0]["words"][1]["dur"], 300)

        # 注音后带 {薄|うす}{紅|べに} 依然按逐字词长映射为 (40cs, 30cs, 20cs, 50cs, ...)
        project = {
            "id": "",
            "lyrics": {
                "pages": [{
                    "name": "主词",
                    "original": "[00:03.00]薄紅が降った跡",
                    "verbatim": filtered,
                }],
            },
            "artifacts": {
                "reading": {
                    "pages": [{
                        "name": "主词",
                        "text": "[00:03.00]{薄|うす}{紅|べに}が{降|ふ}った{跡|あと}",
                    }],
                },
            },
        }
        art = alignment.build(project)
        line = art["pages"][0]["lines"][0]
        self.assertEqual(line["start"], 3000)
        self.assertEqual(line["end"], 5000)
        durs = [u["dur"] for u in line["units"]]
        self.assertEqual(sum(durs), 200)
        self.assertEqual(durs, [20, 20, 15, 15, 20, 50, 15, 15, 15, 15])


class ReadingDeconjugationAndShiftHistoryTests(unittest.TestCase):
    def test_annotate_line_deconjugates_verbs_and_adjectives(self) -> None:
        dictionary, _ = reading.active_dictionary()
        cases = {
            "どう映ってるの": "どう{映|うつ}ってるの",
            "ふり向かない ふり向かせたい": "ふり{向|む}かない ふり{向|む}かせたい",
            "叶わないのに": "{叶|かな}わないのに",
            "思っても": "{思|おも}っても",
            "困らせちゃう 嫌われちゃう": "{困|こま}らせちゃう {嫌|きら}われちゃう",
            "泣いてばかり": "{泣|な}いてばかり",
            "想い止まらないの": "{想|おも}い{止|と}まらないの",
            "切なくなる": "{切|せつ}なくなる",
            "言えない": "{言|い}えない",
            "夜になると": "{夜|よる}になると",
        }
        for src, expected in cases.items():
            self.assertEqual(reading.annotate_line(src, dictionary), expected, src)

    def test_shift_times_history_add_dedup_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            with mock.patch.object(settings, "SETTINGS_PATH", cfg):
                self.assertEqual(settings.load_shift_times_history(), [])
                settings.add_shift_times_history({
                    "label": "主词, 0:00:00.85 提前, 开始+结束, 所选 1",
                    "mode": "time", "ms": 850, "frames": 0,
                    "direction": "backward", "affect": "selected",
                    "times": "both", "fps": 23.976,
                })
                settings.add_shift_times_history({
                    "label": "主词, 0:00:00.85 提前, 开始+结束, 所选 1",
                    "mode": "time", "ms": 850, "frames": 0,
                    "direction": "backward", "affect": "selected",
                    "times": "both", "fps": 23.976,
                })
                hist = settings.load_shift_times_history()
                self.assertEqual(len(hist), 1)
                self.assertEqual(hist[0]["ms"], 850)
                settings.clear_shift_times_history()
                self.assertEqual(settings.load_shift_times_history(), [])

    def test_singer_card_and_music_player_overlay_generation(self) -> None:
        singer_txt = template.format_singer_card_text([
            {"actor": "白上吹雪", "display": "白上フブキ"},
            {"actor": "大神澪", "display": "大神ミオ"},
            {"actor": "猫又小粥", "display": "猫又おかゆ"},
            {"actor": "戌神沁音", "display": "戌神ころね"},
        ])
        self.assertEqual(
            singer_txt,
            "{\\k1}{\\-白上吹雪}●白上フブキ● {\\k1}{\\-大神澪}●大神ミオ● "
            "{\\k1}{\\-猫又小粥}●猫又おかゆ● {\\k1}{\\-戌神沁音}●戌神ころね●",
        )
        self.assertEqual(
            template.format_player_title_text("Last|<ラスト-resort|<リゾート"),
            "{\\k100000}{\\k100000}Last|<ラスト{\\k100000}-{\\k100000}resort|<リゾート",
        )

        project = {
            "id": "ov1",
            "title": "Last|<ラスト-resort|<リゾート",
            "artist": "天音かなた",
            "singers": [{"name": "大神ミオ", "aliases": ["大神澪"]}],
            "artifacts": {
                "align": {
                    "pages": [{
                        "name": "主词",
                        "lines": [{
                            "start": 1000, "end": 5500, "actor": "大神澪",
                            "units": [{"base": "あ", "furi": "", "dur": 450}],
                        }],
                    }],
                },
            },
        }
        doc = assfile.load(template.builtin_template())
        # 测试 furigana_offset 设置边界与模板注入
        self.assertTrue(template._apply_furigana_offset(doc, {"furigana_offset": 8}, None))
        offset_comments = [ev.text for ev in doc.events if ev.comment and "furigana_offset" in ev.text]
        self.assertTrue(any('remember("furigana_offset", 8)' in txt for txt in offset_comments))
        self.assertEqual(settings.load_template_defaults({"template_defaults": {"furigana_offset": -99}})["furigana_offset"], -30)
        self.assertEqual(settings.load_template_defaults({"template_defaults": {"furigana_offset": 99}})["furigana_offset"], 40)
        self.assertTrue(settings.load_render_defaults({})["keep_audio"])
        self.assertFalse(settings.load_render_defaults({"render_defaults": {"keep_audio": False}})["keep_audio"])

        # 只有 1 位演唱者时不生成演唱者显示卡
        events = template.build_overlay_events(
            project,
            {
                "extras": {
                    "singer_card": {"enabled": True, "spec": ""},
                    "music_player": {
                        "enabled": True,
                        "title": "Last|<ラスト-resort|<リゾート",
                        "artist": "天音かなた",
                        "album": "Trigger",
                        "actor": "天音彼方",
                        "progress": "————————————",
                    },
                },
            },
            206760,
            doc=doc,
        )
        by_style = {ev.style: ev for ev in events}
        self.assertEqual(set(by_style), {"标题", "歌手", "专辑", "进度"})

        # 至少 2 位演唱者时才生成演唱者显示卡
        duet_project = {
            "id": "ov2",
            "singers": [
                {"name": "大神ミオ", "aliases": ["大神澪"]},
                {"name": "白上フブキ", "aliases": ["白上吹雪"]},
            ],
            "artifacts": {
                "align": {
                    "pages": [{
                        "name": "主词",
                        "lines": [
                            {"start": 1000, "end": 5500, "actor": "大神澪", "units": [{"base": "あ", "furi": "", "dur": 450}]},
                            {"start": 5500, "end": 9500, "actor": "白上吹雪", "units": [{"base": "い", "furi": "", "dur": 400}]},
                        ],
                    }],
                },
            },
        }
        duet_events = template.build_overlay_events(
            duet_project,
            {"extras": {"singer_card": {"enabled": True, "spec": ""}}},
            206760,
            doc=doc,
        )
        duet_by_style = {ev.style: ev for ev in duet_events}
        self.assertEqual(set(duet_by_style), {"演唱者"})
        self.assertFalse(duet_by_style["演唱者"].comment)
        self.assertEqual(duet_by_style["演唱者"].end, 206760)
        self.assertIn("{\\k1}{\\-大神澪}●大神ミオ●", duet_by_style["演唱者"].text)
        self.assertIn("{\\k1}{\\-白上吹雪}●白上フブキ●", duet_by_style["演唱者"].text)

        self.assertEqual(by_style["标题"].name, "天音彼方")
        self.assertEqual(by_style["标题"].end, 206760)
        self.assertEqual(by_style["歌手"].text, "{\\k100000}{\\k100000}天音かなた")
        self.assertEqual(by_style["专辑"].text, "{\\k100000}{\\k100000}Trigger")
        self.assertEqual(by_style["进度"].text, "————————————")


if __name__ == "__main__":
    unittest.main()

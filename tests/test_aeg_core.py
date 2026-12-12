"""纯 Python 核心模块回归测试（无 Qt 依赖，可在任意平台直接运行）。"""
from __future__ import annotations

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

from core import alignment, assfile, audio  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()

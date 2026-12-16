"""图片一图流回归测试。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import oneimage, pipeline, preview, projects, settings  # noqa: E402

try:
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    HAS_PYSIDE6 = True
except Exception:  # noqa: BLE001
    HAS_PYSIDE6 = False


def _app():
    inst = QApplication.instance()
    return inst or QApplication([])


class OneImageCoreTests(unittest.TestCase):
    def test_base_and_mux_commands(self) -> None:
        with mock.patch.object(preview, "ffmpeg_path", return_value="ffmpeg"):
            base = oneimage.base_command("still.png", "base.mp4")
            mux = oneimage.mux_command("base.mp4", "song.flac", "out.mp4", 61234)
        self.assertIn("-loop", base)
        self.assertIn("1", base)
        self.assertIn("-framerate", base)
        self.assertIn("30", base)
        self.assertIn("-frames:v", base)
        self.assertIn("60", base)
        self.assertIn("libx264", base)
        self.assertIn("-tune", base)
        self.assertIn("stillimage", base)

        self.assertIn("-stream_loop", mux)
        self.assertIn("-1", mux)
        self.assertIn("-progress", mux)
        self.assertIn("pipe:1", mux)
        self.assertIn("-c:v", mux)
        self.assertIn("copy", mux)
        self.assertIn("-c:a", mux)
        self.assertIn("aac", mux)
        self.assertIn("61.234", mux)
        self.assertIn("-shortest", mux)

    def test_audio_info_parses_tags(self) -> None:
        fake = mock.Mock(returncode=0, stderr=b"", stdout=json.dumps({
            "format": {
                "duration": "193.533",
                "tags": {"TITLE": "十万億土", "artist": "天音かなた", "ALBUM": "Trigger"},
            },
        }, ensure_ascii=False).encode("utf-8"))
        with mock.patch.object(oneimage, "_ffprobe_path", return_value="ffprobe"), \
                mock.patch("subprocess.run", return_value=fake):
            info = oneimage.audio_info("song.flac")
        self.assertEqual(info["duration_ms"], 193533)
        self.assertEqual(info["title"], "十万億土")
        self.assertEqual(info["artist"], "天音かなた")
        self.assertEqual(info["album"], "Trigger")

    def test_new_project_stores_album(self) -> None:
        p = pipeline.new_project("T", "A", "Trigger")
        self.assertEqual(p["meta"]["album"], "Trigger")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "projects"
            with mock.patch.object(projects, "PROJECTS", target), \
                    mock.patch.object(projects, "INDEX", target / "index.json"):
                created = projects.create("T", "A", {"kind": "image"}, album="Trigger")
            self.assertEqual(created["meta"]["album"], "Trigger")
            self.assertTrue((target / created["id"] / "project.json").is_file())


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 未安装，跳过 UI 离屏回归测试")
class OneImageUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _app()

    def _image(self, path: Path, color: QColor | None = None) -> None:
        img = QImage(640, 640, QImage.Format_RGB32)
        img.fill(color or QColor(190, 150, 120))
        self.assertTrue(img.save(str(path)))

    def _dialog(self):
        from ui.new_project import NewProjectDialog
        dlg = NewProjectDialog()
        return dlg

    def test_dialog_image_source_and_album_field(self) -> None:
        dlg = self._dialog()
        try:
            self.assertTrue(hasattr(dlg, "album_edit"))
            self.assertEqual(dlg.title_edit.placeholderText(), "")
            self.assertEqual(dlg.artist_edit.placeholderText(), "")
            self.assertEqual(dlg.album_edit.placeholderText(), "可选")
            self.assertFalse(dlg._is_image())
            dlg.seg.set_current("图片一图流", emit=True)
            self.assertEqual(dlg.stack.currentIndex(), 1)
            self.assertTrue(dlg._is_image())
            dlg.seg.set_current("网络视频", emit=True)
            self.assertEqual(dlg.stack.currentIndex(), 2)
            self.assertTrue(dlg._is_network())
            dlg.seg.set_current("本地视频", emit=True)
            self.assertEqual(dlg.stack.currentIndex(), 0)
        finally:
            dlg.close()

    def test_autofill_audio_meta_only_when_empty(self) -> None:
        dlg = self._dialog()
        try:
            info = {"title": "十万億土", "artist": "天音かなた", "album": "Trigger"}
            with mock.patch("ui.new_project.oneimage.audio_info", return_value=info):
                dlg._autofill_audio_meta("song.flac")
            self.assertEqual(dlg.title_edit.text(), "十万億土")
            self.assertEqual(dlg.artist_edit.text(), "天音かなた")
            self.assertEqual(dlg.album_edit.text(), "Trigger")

            dlg.title_edit.setText("手入力")
            info2 = {"title": "別の曲", "artist": "別の歌手", "album": "別盤"}
            with mock.patch("ui.new_project.oneimage.audio_info", return_value=info2):
                dlg._autofill_audio_meta("other.flac")
            self.assertEqual(dlg.title_edit.text(), "手入力")
            self.assertEqual(dlg.artist_edit.text(), "天音かなた")
            self.assertEqual(dlg.album_edit.text(), "Trigger")
        finally:
            dlg.close()

    def test_compose_still_reference_layout(self) -> None:
        from ui.oneimage import compose_still
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "cover.png"
            out = Path(tmp) / "still.png"
            self._image(src)
            compose_still(src, out)
            still = QImage(str(out))
            self.assertFalse(still.isNull())
            self.assertEqual((still.width(), still.height()), (1920, 1080))
            cover_lum = QColor(still.pixel(360, 330)).lightness()
            back_lum = QColor(still.pixel(1600, 900)).lightness()
            self.assertGreater(cover_lum, back_lum + 25)

    def test_oneimage_job_generates_complete_video(self) -> None:
        ff = shutil.which("ffmpeg")
        if not ff or not oneimage._ffprobe_path():
            self.skipTest("缺少 ffmpeg/ffprobe")
        from ui.oneimage import OneImageJob, compose_still
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            image = tmp / "cover.png"
            self._image(image)
            audio = tmp / "song.flac"
            subprocess.run(
                [ff, "-y", "-v", "error", "-f", "lavfi",
                 "-i", "sine=frequency=440:duration=1.2",
                 "-metadata", "title=Test Song",
                 "-metadata", "artist=Test Artist",
                 "-metadata", "album=Test Album",
                 "-c:a", "flac", str(audio)],
                check=True, capture_output=True, timeout=60,
            )
            still = tmp / "still.png"
            compose_still(image, still)
            out = tmp / "video.mp4"
            job = OneImageJob(still, audio, out)
            progress: list[int] = []
            ok: list[dict] = []
            failed: list[str] = []
            job.progressed.connect(lambda v, _m: progress.append(v))
            job.succeeded.connect(ok.append)
            job.failed.connect(failed.append)
            job.run()
            self.assertEqual(failed, [])
            self.assertEqual(len(ok), 1)
            self.assertTrue(out.is_file() and out.stat().st_size > 0)
            self.assertIn(100, progress)

            probe = oneimage._ffprobe_path()
            res = subprocess.run(
                [probe, "-v", "error", "-show_entries",
                 "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate",
                 "-of", "json", str(out)],
                capture_output=True, timeout=60,
            )
            data = json.loads(res.stdout.decode("utf-8", "replace"))
            streams = data["streams"]
            video = next(s for s in streams if s["codec_type"] == "video")
            aud = next(s for s in streams if s["codec_type"] == "audio")
            self.assertEqual(video["codec_name"], "h264")
            self.assertEqual(video["width"], 1920)
            self.assertEqual(video["height"], 1080)
            self.assertEqual(video["r_frame_rate"], "30/1")
            self.assertEqual(aud["codec_name"], "aac")
            self.assertAlmostEqual(float(data["format"]["duration"]), 1.2, delta=0.25)

    def test_finalize_project_creates_source_cover_and_music_player(self) -> None:
        from ui.new_project import NewProjectDialog
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            image = tmp / "cover.png"
            self._image(image)
            audio = tmp / "song.flac"
            audio.write_bytes(b"dummy")
            jobdir = tmp / "job"
            jobdir.mkdir()
            video = jobdir / "video.mp4"
            video.write_bytes(b"video")
            target = tmp / "projects"
            real_load = settings.load
            with mock.patch.object(projects, "PROJECTS", target), \
                    mock.patch.object(projects, "INDEX", target / "index.json"), \
                    mock.patch.object(
                        settings, "load",
                        side_effect=lambda: {**real_load(), "auto_match_singer": True}):
                dlg = NewProjectDialog()
                try:
                    dlg.title_edit.setText("十万億土")
                    dlg.artist_edit.setText("天音かなた")
                    dlg.album_edit.setText("Trigger")
                    dlg._oneimage_meta = {
                        "title": "十万億土", "artist": "天音かなた", "album": "Trigger"}
                    dlg._oneimage_image = image
                    dlg._oneimage_audio = audio
                    dlg._oneimage_tmp = jobdir
                    dlg._oneimage_ok({"video": str(video)})

                    project = dlg.project
                    self.assertIsNotNone(project)
                    self.assertEqual(project["meta"]["album"], "Trigger")
                    self.assertEqual(project["source"]["kind"], "image")
                    self.assertEqual(project["source"]["video"], "video.mp4")
                    self.assertEqual(project["cover"], "cover.jpg")
                    player = project["template_extras"]["music_player"]
                    self.assertTrue(player["enabled"])
                    self.assertEqual(player["title"], "十万億土")
                    self.assertEqual(player["artist"], "天音かなた")
                    self.assertEqual(player["album"], "Trigger")
                    self.assertEqual(player["actor"], "天音彼方")
                    self.assertEqual(player["progress"], "————————————")
                    pdir = projects.project_dir(project)
                    self.assertTrue((pdir / "cover.jpg").is_file())
                    self.assertEqual((pdir / "video.mp4").read_bytes(), b"video")
                    self.assertFalse(jobdir.exists())
                finally:
                    dlg.close()


if __name__ == "__main__":
    unittest.main()

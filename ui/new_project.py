"""新建项目对话框：歌名 / 歌手 / 本地或 YouTube。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QStackedWidget, QVBoxLayout, QWidget,
)

from core import downloader, projects, settings, singers
from . import theme
from .theme import C
from .widgets import Segmented, button


class NewProjectDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.resize(560, 500)

        self.project: dict | None = None
        self.job: downloader.DownloadJob | None = None
        self.matched_singer: str | None = None
        self._drag = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)
        self.card = QFrame()
        self.card.setObjectName("DialogCard")
        outer.addWidget(self.card)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)
        self._build_head(lay)
        self._build_form(lay)
        self._build_footer(lay)
        self.stack.setCurrentIndex(0)

    # ------------------------------------------------------------ UI
    def _build_head(self, lay: QVBoxLayout) -> None:
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(3)
        title = QLabel("新建项目")
        title.setObjectName("DialogTitle")
        hint = QLabel("文件夹按时间戳命名，真实名字记在 project.json 里。")
        hint.setObjectName("DialogHint")
        col.addWidget(title)
        col.addWidget(hint)
        head.addLayout(col, 1)
        close = button("✕", "Ghost")
        close.setFixedSize(30, 30)
        close.clicked.connect(self.reject)
        head.addWidget(close, 0, Qt.AlignTop)
        lay.addLayout(head)

    def _field(self, lay: QVBoxLayout, label: str, widget: QWidget) -> None:
        box = QVBoxLayout()
        box.setSpacing(4)
        lab = QLabel(label)
        lab.setStyleSheet(f"color:{C['sub']}; font-size:11.5px;")
        box.addWidget(lab)
        box.addWidget(widget)
        lay.addLayout(box)

    def _build_form(self, lay: QVBoxLayout) -> None:
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("比如：雨")
        self.artist_edit = QLineEdit()
        self.artist_edit.setPlaceholderText("比如：傘村トータ")
        self._field(lay, "歌名", self.title_edit)
        self._field(lay, "歌手", self.artist_edit)

        src_lab = QLabel("视频来源")
        src_lab.setStyleSheet(f"color:{C['sub']}; font-size:11.5px;")
        lay.addWidget(src_lab)
        self.seg = Segmented(["本地视频", "网络视频"], "本地视频")
        self.seg.changed.connect(self._on_source)
        lay.addWidget(self.seg)

        self.stack = QStackedWidget()
        self.stack.setFixedHeight(96)

        local = QWidget()
        l_lay = QVBoxLayout(local)
        l_lay.setContentsMargins(0, 0, 0, 0)
        l_lay.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.path_edit = QLineEdit()
        self.path_edit.setObjectName("PathEdit")
        self.path_edit.setReadOnly(True)
        self.path_edit.setPlaceholderText("选择 mp4 / mkv …")
        browse = button("浏览", "Secondary")
        browse.clicked.connect(self._browse)
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse)
        l_lay.addLayout(row)
        tip = QLabel("会自动复制一份到项目文件夹（大文件需要一点时间）；进入项目时抽一帧当封面。")
        tip.setObjectName("DialogHint")
        l_lay.addWidget(tip)
        l_lay.addStretch(1)
        self.stack.addWidget(local)

        net = QWidget()
        n_lay = QVBoxLayout(net)
        n_lay.setContentsMargins(0, 0, 0, 0)
        n_lay.setSpacing(6)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://www.youtube.com/watch?v=…")
        n_lay.addWidget(self.url_edit)
        tip2 = QLabel("默认 1080p 上限，NVENC 转码，同时抓最高画质封面。目前只适配 YouTube。")
        tip2.setObjectName("DialogHint")
        tip2.setWordWrap(True)
        n_lay.addWidget(tip2)
        n_lay.addStretch(1)
        self.stack.addWidget(net)

        lay.addWidget(self.stack)

        self.status = QLabel("")
        self.status.setStyleSheet(f"color:{C['sub']}; font-size:11.5px;")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.hide()
        lay.addWidget(self.status)
        lay.addWidget(self.progress)

    def _build_footer(self, lay: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        self.btn_cancel = button("取消", "Secondary")
        self.btn_create = button("创建项目", "Primary")
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_create)
        lay.addLayout(row)
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_create.clicked.connect(self._create)
        self.title_edit.returnPressed.connect(self._create)

    # ------------------------------------------------------------ 逻辑
    def _is_network(self) -> bool:
        return self.stack.currentIndex() == 1

    def _on_source(self, value: str) -> None:
        self.stack.setCurrentIndex(1 if value == "网络视频" else 0)
        self.status.setText("")

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择视频", "",
            "视频/音频 (*.mp4 *.mkv *.webm *.mov *.flv *.ts *.mp3 *.m4a *.wav *.flac *.aac *.ogg);;所有文件 (*)")
        if path:
            self.path_edit.setText(path)

    def _busy(self, busy: bool) -> None:
        for w in (self.title_edit, self.artist_edit, self.seg, self.stack,
                  self.btn_create, self.btn_cancel):
            w.setEnabled(not busy)
        self.progress.setVisible(busy)

    def _apply_singer_match(self, project: dict, *extra: str) -> None:
        if not settings.load().get("auto_match_singer", True):
            return
        title = self.title_edit.text().strip()
        artist = self.artist_edit.text().strip()
        record = singers.match([title, artist, *extra])
        if not record:
            return
        project["theme"] = singers.palette(record)
        project["singers"] = [dict(record)]
        self.matched_singer = record.get("name") or ""
        projects.save(project)

    def _create(self) -> None:
        title = self.title_edit.text().strip()
        if not title:
            self.status.setText("先填歌名")
            self.title_edit.setFocus()
            return
        artist = self.artist_edit.text().strip()

        if not self._is_network():
            path = self.path_edit.text().strip()
            if not path or not Path(path).is_file():
                self.status.setText("选择一个存在的视频文件")
                return
            p = projects.create(title, artist, {"kind": "local", "path": path, "status": "ready"})
            self._apply_singer_match(p, Path(path).name)
            name = self._copy_local(p, path)
            if not name:
                projects.delete(p["id"])
                return
            outdir = projects.project_dir(p)
            cover = downloader.grab_cover(outdir / name, outdir / "cover.jpg")
            if cover:
                p["cover"] = "cover.jpg"
            projects.save(p)
            self.project = p
            self._busy(False)
            self.accept()
            return

        url = self.url_edit.text().strip()
        if not url.lower().startswith(("http://", "https://")):
            self.status.setText("填一个 YouTube 链接")
            return
        base = downloader.find_ytdlp()
        if not base:
            self.status.setText("找不到 yt-dlp：把它放到程序目录或 data/bin 下")
            return
        p = projects.create(title, artist, {"kind": "youtube", "url": url, "status": "downloading"})
        self._apply_singer_match(p, url)
        self.project = p
        outdir = projects.project_dir(p)
        job = downloader.DownloadJob(url, outdir, base, self)
        self.job = job
        self._busy(True)
        self.status.setText("准备下载…")

        job.progressed.connect(
            lambda v, m: (self.progress.setValue(v), self.status.setText(f"{m} {v}%")))
        job.succeeded.connect(self._download_ok)
        job.failed.connect(self._download_fail)
        job.finished.connect(lambda: setattr(self, "job", None))
        job.start()

    def _copy_progress(self, done: int, total: int) -> None:
        value = int(done * 100 / max(1, total))
        if value != self.progress.value():
            self.progress.setValue(value)
            self.status.setText(f"正在复制视频到项目文件夹… {value}%")
            QApplication.processEvents()

    def _copy_local(self, project: dict, path: str) -> str | None:
        self._busy(True)
        self.progress.setValue(0)
        self.status.setText("正在复制视频到项目文件夹…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            name = projects.copy_media(project, path, self._copy_progress)
        except OSError as exc:  # 磁盘满、权限不足等
            self._busy(False)
            self.status.setText(f"复制视频失败：{exc}")
            return None
        finally:
            QApplication.restoreOverrideCursor()
        self.progress.setValue(100)
        self.status.setText(f"已复制到项目文件夹：{name}")
        return name

    def _download_ok(self, res: dict) -> None:
        p = self.project
        if not p:
            return
        outdir = projects.project_dir(p)
        cover = downloader.to_cover(Path(res["thumb"]) if res.get("thumb") else None, outdir)
        p["source"].update({
            "status": "ready",
            "video": Path(res["video"]).name,
            "cover": cover.name if cover else None,
        })
        if cover:
            p["cover"] = cover.name
        projects.save(p)
        self.status.setText("完成")
        self._busy(False)
        self.accept()

    def _download_fail(self, err: str) -> None:
        if self.project:
            self.project["source"]["status"] = "failed"
            self.project["source"]["error"] = err
            projects.save(self.project)
        self._busy(False)
        self.status.setText(f"失败：{err}")

    def _cancel(self) -> None:
        if self.job:
            self.job.cancel()
            self.job.wait(4000)
        self.reject()

    def closeEvent(self, e):  # noqa: N802
        if self.job:
            self.job.cancel()
            self.job.wait(4000)
        super().closeEvent(e)

    # ------------------------------------------------------------ 拖动
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None

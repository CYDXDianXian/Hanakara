"""直观可视化新建歌词样式弹窗：共用基础 + 套组分页 + 右下可编辑测试文本 + K1/K2 交错与翻译渐变预览。"""
from __future__ import annotations

import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, QThread, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QPainter, QPen, QPixmap, QTextCursor,
    QTextOption,
)
from PySide6.QtWidgets import (
    QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from core import (
    assfile, preview as preview_core, styles as style_lib,
    template as template_core, template_library, timing as timing_core,
)
from . import dialogs
from .miuix import MiuixCheckBox, MiuixComboBox, MiuixSpinBox
from .widgets import Card, Segmented, button


_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_ALIGN_ROWS = (
    (7, "7 左上"), (8, "8 中上"), (9, "9 右上"),
    (4, "4 左中"), (5, "5 正中"), (6, "6 右中"),
    (1, "1 左下"), (2, "2 中下"), (3, "3 右下"),
)

# 预览动画参数：按 1920×1080 设计稿等比缩小的逐音滚动画面
_PREVIEW_W = 640
_PREVIEW_H = 360
_PREVIEW_FPS = 12
_SWEEP_TARGET_MS = 2000   # 整行均 k 滚完的目标时长
_PREVIEW_TAIL_MS = 200    # 与真实交错一致的行尾 \k20（渐出用）

DEFAULT_TEST_MAIN_1 = "{歌詞|かし}テスト{Dream|ドリーム}の{世界|せかい}へ2026{年|ねん}の{光|ひかり}"
DEFAULT_TEST_MAIN_2 = "{字幕|じまく}プレビュー{Star|スター}と{未来|みらい}の123{番目|ばんめ}"
DEFAULT_TEST_TRANS_1 = "第一行完整测试翻译文本 Sample Text 2026 用于检查边距与排版效果"
DEFAULT_TEST_TRANS_2 = "第二行完整测试翻译文本 Preview Line 123 用于检查对齐与行距效果"

_FURI_GROUP_RE = re.compile(r"\{([^{}|]+)\|([^{}|]+)\}")


def _is_kana(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3041 <= code <= 0x309F
        or 0x30A0 <= code <= 0x30FF
        or 0x31F0 <= code <= 0x31FF
        or 0xFF66 <= code <= 0xFF9F
    )


def _sanitize_test_line(text: str, *, plain: bool = False) -> str:
    """清理测试文本中的换行/制表符；plain 模式把花括号换成全角避免被当成 ASS 标签。"""
    t = str(text or "").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    t = t.strip()
    if plain:
        t = t.replace("{", "｛").replace("}", "｝")
    return t[:200]


def _parse_test_units(text: str) -> list[str]:
    """把测试文本拆成均 k 单元。

    - `{汉字|假名}` 或裸写 `汉字|假名` 作为一个单元（带振假名）
    - 连续 ASCII 字母数字作为一个单元（如 2026）
    - 其余字符逐字成单元；空格保留到下一个单元前，作为停顿间隙
    """
    src = _sanitize_test_line(text)
    units: list[str] = []
    pending = ""
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch.isspace():
            pending += " "
            i += 1
            continue
        if ch == "{":
            m = _FURI_GROUP_RE.match(src, i)
            if m:
                units.append(pending + m.group(1) + "|" + m.group(2))
                pending = ""
                i = m.end()
                continue
            i += 1
            continue
        if ch in "}|":
            i += 1
            continue
        if not _is_kana(ch):
            j = i
            while (j < n and src[j] not in "{}|" and not src[j].isspace()
                   and not _is_kana(src[j])):
                j += 1
            if j < n and src[j] == "|":
                k = j + 1
                while k < n and _is_kana(src[k]):
                    k += 1
                if k > j + 1:
                    units.append(pending + src[i:k])
                    pending = ""
                    i = k
                    continue
        if ch.isascii() and ch.isalnum():
            j = i
            while j < n and src[j].isascii() and src[j].isalnum():
                j += 1
            units.append(pending + src[i:j])
            pending = ""
            i = j
            continue
        units.append(pending + ch)
        pending = ""
        i += 1
    return units


def _uniform_k(unit_counts: list[int]) -> int:
    """给整行所有单元同一个 \\k 值，使高亮均匀滚过（单位：厘秒）。"""
    top = max([c for c in unit_counts if c > 0] or [1])
    k = int(round((_SWEEP_TARGET_MS / 10.0) / top))
    return max(8, min(80, k))


def _karaoke_text(units: list[str], k: int) -> str:
    return "".join(f"{{\\k{k}}}{u}" for u in units)


def _preview_line_text(units: list[str], k: int, fill_ms: int) -> str:
    """均 k 主词文本；比最长行短时末尾补一个空 \\k，把扫字时长补到 fill_ms。"""
    text = _karaoke_text(units, k)
    gap = max(0, int(fill_ms) - len(units) * k * 10)
    if gap >= 10:
        text += f"{{\\k{gap // 10}}}"
    return text


def _build_preview_events(
        units1: list[str], units2: list[str],
        trans1: str, trans2: str,
        main_styles: list[str], trans_styles: list[str],
        *, single_mode: bool, k: int, speed: int,
        with_trans: bool) -> dict:
    """生成预览源事件（主词 + 翻译）与循环播放窗口。

    双行：按真实交错的节奏合成 5 行（K1/K2 交替），播放窗口取 [2D, 4D]，
    窗口内 K1 扫完接着 K2 扫，两行及翻译全程同屏。
    翻译：与真实管线共用 _translation_source_from_rows，每字一个 {\\k速度}，
    按指定模板的 trans 模板逐字淡入淡出（k 即渐变出入场速度）。
    返回 events / window_start / window_end / doc_end（毫秒）。
    """
    dual = not single_mode and len(main_styles) >= 2
    s1 = main_styles[0]
    s2 = main_styles[1] if dual else s1
    tr1 = trans_styles[0] if (with_trans and trans_styles) else ""
    tr2 = (trans_styles[1] if len(trans_styles) >= 2 else tr1) if tr1 else ""
    fill = max(600, len(units1) * k * 10,
               (len(units2) * k * 10) if dual else 0)
    events: list[assfile.Event] = []
    if dual:
        rows: list[dict] = []
        for index in range(5):
            first = index % 2 == 0
            units = units1 if first else units2
            rows.append({
                "start": index * fill,
                "end": (index + 1) * fill,
                "text": _preview_line_text(units, k, fill),
                "style": s1 if first else s2,
                "trans_style": tr1 if first else tr2,
                "translation": (trans1 if first else trans2) if with_trans else "",
                "actor": "",
                "translation_actors": [],
                "effect": "karaoke",
            })
        converted, _intros = timing_core.interleave(
            rows, [s1, s2], advance=0, extend=_PREVIEW_TAIL_MS,
            sep=10 ** 9, countdown=False)
        used = converted[1:]  # 第 0 行不在播放窗口内
        for row in used:
            events.append(assfile.Event(
                layer=0, start=int(row["start"]), end=int(row["end"]),
                style=str(row["style"]), name="预览", effect="karaoke",
                text=str(row["text"]), comment=False))
        if with_trans and tr1:
            events.extend(template_core._translation_source_from_rows(used, speed))
        window_start = 2 * fill
        window_end = 4 * fill
        return {"events": events, "window_start": window_start,
                "window_end": window_end, "doc_end": window_end}

    # 单行：一条主行事件 + 对应翻译；循环里让翻译的逐字淡出也完整走完
    main_text = _preview_line_text(units1, k, fill) + f"{{\\k{_PREVIEW_TAIL_MS // 10}}}"
    main_end = fill + _PREVIEW_TAIL_MS
    events.append(assfile.Event(
        layer=0, start=0, end=main_end, style=s1, name="预览",
        effect="karaoke", text=main_text, comment=False))
    row = {
        "start": 0, "end": main_end, "text": main_text, "style": s1,
        "trans_style": tr1, "translation": trans1 if with_trans else "",
        "actor": "", "translation_actors": [], "effect": "karaoke",
    }
    exit_ms = 0
    if with_trans and tr1 and str(trans1 or "").strip():
        events.extend(template_core._translation_source_from_rows([row], speed))
        exit_ms = (len(str(trans1).strip())
                   * template_core._translation_k_cs(speed) * 10)
    total = main_end + exit_ms
    return {"events": events, "window_start": 0, "window_end": total,
            "doc_end": total}


_DETACHED_WORKERS: list["_RealPreviewWorker"] = []


def _forget_worker(worker) -> None:
    try:
        _DETACHED_WORKERS.remove(worker)
    except ValueError:
        pass


class _RealPreviewWorker(QThread):
    """后台运行 aegisub-cli + ffmpeg，渲染 K1/K2 交错与翻译渐变的真实样式预览帧。"""

    rendered = Signal(int, object, str)  # seq, list[QPixmap], status_msg

    def __init__(self, seq: int, styles: list[dict], *,
                 preview_with_trans: bool, single_mode: bool,
                 test_texts: dict | None = None,
                 template_path: str | Path | None = None,
                 translation_speed: int = 3, parent=None):
        super().__init__(parent)
        self.seq = int(seq)
        self.styles = [dict(s) for s in styles]
        self.preview_with_trans = bool(preview_with_trans)
        self.single_mode = bool(single_mode)
        self.test_texts = dict(test_texts or {})
        self.template_path = str(template_path) if template_path else ""
        self.translation_speed = int(translation_speed or 3)
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        if self._cancelled:
            return
        info = template_core.toolchain_info()
        ff = preview_core.ffmpeg_path()
        if not info.get("ok") or not ff:
            self.rendered.emit(self.seq, [], "未检测到 aegisub-cli / ffmpeg，已显示排版示意图")
            return
        cli = Path(info["cli"])
        lua = Path(info["automation"]) / "autoload" / "kara-templater.lua"
        if not cli.is_file() or not lua.is_file():
            self.rendered.emit(self.seq, [], "缺少 kara-templater.lua，已显示排版示意图")
            return

        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_dir = Path(tmp)
                template_file = (
                    Path(self.template_path) if self.template_path
                    else Path(str(template_library.default_template().get("path") or ""))
                )
                warnings: list[str] = []
                if not template_file.is_file():
                    template_file = template_core.builtin_template()
                    warnings.append("指定模板不存在，改用内置模板")
                try:
                    doc = assfile.load(template_file)
                except Exception as exc:  # noqa: BLE001
                    doc = assfile.load(template_core.builtin_template())
                    warnings.append(f"指定模板读取失败，改用内置模板：{exc}")
                doc.info["PlayResX"] = "1920"
                doc.info["PlayResY"] = "1080"

                if self.preview_with_trans:
                    active_styles = [
                        s for s in self.styles
                        if not str(s.get("Name") or "").endswith("无翻译")
                    ]
                else:
                    no_trans = [
                        s for s in self.styles
                        if str(s.get("Name") or "").endswith("无翻译")
                    ]
                    active_styles = no_trans or [
                        s for s in self.styles
                        if not str(s.get("Name") or "").endswith("翻译")
                    ]

                main_names: list[str] = []
                trans_names: list[str] = []
                for st_dict in active_styles:
                    name = str(st_dict.get("Name") or "").strip()
                    if not name:
                        continue
                    existing = doc.style(name)
                    if existing is not None:
                        existing.values.update(st_dict)
                    else:
                        doc.styles.append(assfile.Style(st_dict))
                    if name.endswith("翻译") and not name.endswith("无翻译"):
                        trans_names.append(name)
                    else:
                        main_names.append(name)

                if not main_names:
                    self.rendered.emit(self.seq, [], "无可用预览样式")
                    return

                template_core._ensure_template_style_hooks(
                    doc, set(main_names), set(trans_names), None, replace=True)
                if trans_names:
                    # 与真实渲染一致：翻译样式 Spacing=0 / ScaleX=100 / Encoding=1，
                    # 保证 aegisub-cli 测量与 libass 实际字宽一致。
                    template_core._normalize_translation_metrics(
                        doc, None, set(trans_names))
                template_core._prune_unused_template_features(
                    doc,
                    has_intro=False,
                    has_trans=bool(trans_names),
                    has_progress=False,
                    has_sweep=False,
                    used_styles={"Default"} | set(main_names) | set(trans_names),
                )
                doc.events = [
                    ev for ev in doc.events
                    if ev.comment and ev.name != "line_scroll"
                ]
                if (self.preview_with_trans and trans_names
                        and not any(ev.comment and "fxgroup trans" in ev.effect
                                    for ev in doc.events)):
                    warnings.append("当前模板没有翻译模板，翻译不会显示")

                # 测试文本 → 主词均 k 单元 + 翻译纯文本（为空时回退默认示例）
                texts = self.test_texts
                m1 = _sanitize_test_line(texts.get("main1", ""))
                m2 = _sanitize_test_line(texts.get("main2", ""))
                t1 = _sanitize_test_line(texts.get("trans1", ""), plain=True)
                t2 = _sanitize_test_line(texts.get("trans2", ""), plain=True)
                units1 = _parse_test_units(m1)
                if not units1:
                    units1 = _parse_test_units(DEFAULT_TEST_MAIN_1)
                units2 = [] if self.single_mode else _parse_test_units(m2)
                if not self.single_mode and not units2:
                    units2 = _parse_test_units(DEFAULT_TEST_MAIN_2)
                if self.preview_with_trans:
                    if not t1:
                        t1 = _sanitize_test_line(DEFAULT_TEST_TRANS_1, plain=True)
                    if not self.single_mode and not t2:
                        t2 = _sanitize_test_line(DEFAULT_TEST_TRANS_2, plain=True)
                counts = [len(u) for u in (units1, units2) if u]
                k = _uniform_k(counts)
                dual = (not self.single_mode) and len(main_names) >= 2
                with_trans = self.preview_with_trans and bool(trans_names)
                built = _build_preview_events(
                    units1, units2, t1, t2,
                    main_names, trans_names,
                    single_mode=not dual, k=k,
                    speed=self.translation_speed, with_trans=with_trans)
                doc.events.extend(built["events"])
                window_start = int(built["window_start"])
                window_end = int(built["window_end"])

                src_ass = tmp_dir / "src.ass"
                out_ass = tmp_dir / "out.ass"
                frames_dir = tmp_dir / "frames"
                frames_dir.mkdir()
                assfile.save(doc, src_ass)

                res_cli = subprocess.run(
                    [str(cli), "--loglevel", "1", "--automation", str(lua),
                     str(src_ass), str(out_ass), template_core.TEMPLATE_MACRO],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    creationflags=_CREATE_NO_WINDOW, timeout=40,
                )
                if self._cancelled:
                    return
                if res_cli.returncode != 0 or not out_ass.is_file():
                    self.rendered.emit(self.seq, [], "aegisub-cli 渲染失败，显示排版示意图")
                    return

                fps = _PREVIEW_FPS
                frame_ms = 1000.0 / fps
                doc_end = int(built.get("doc_end", window_end))
                if dual and window_end > window_start:
                    start_frame = int(math.ceil(window_start / frame_ms - 1e-9))
                    n_frames = max(2, int(round((window_end - window_start) / frame_ms)))
                    trim_start = start_frame / fps
                    trim_end = (start_frame + n_frames) / fps
                    input_s = trim_end + 0.15
                    vf = (
                        "subtitles=out.ass:original_size=1920x1080,"
                        f"trim=start={trim_start:.6f}:end={trim_end:.6f},"
                        "setpts=PTS-STARTPTS")
                else:
                    total_ms = max(1200, window_end, doc_end)
                    n_frames = max(2, int(round(total_ms * fps / 1000.0)))
                    input_s = n_frames / fps + 0.15
                    vf = "subtitles=out.ass:original_size=1920x1080"
                res_ff = subprocess.run(
                    [ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                     f"color=c=#181C24:s={_PREVIEW_W}x{_PREVIEW_H}:r={fps}:d={input_s:.3f}",
                     "-vf", vf,
                     # trim 后不加 passthrough 会被默认 25fps 补帧，49 帧只能播到半段内容
                     "-fps_mode", "passthrough",
                     "-frames:v", str(n_frames), "frames/f_%04d.png"],
                    cwd=str(tmp_dir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    creationflags=_CREATE_NO_WINDOW, timeout=90,
                )
                if self._cancelled:
                    return
                if res_ff.returncode != 0:
                    self.rendered.emit(self.seq, [], "ffmpeg 渲染失败，显示排版示意图")
                    return

                frames: list[QPixmap] = []
                for frame_path in sorted(frames_dir.glob("f_*.png")):
                    pix = QPixmap(str(frame_path))
                    if not pix.isNull():
                        frames.append(pix)
                if not frames:
                    self.rendered.emit(self.seq, [], "预览帧加载失败")
                    return
                if dual:
                    mode_text = ("K1/K2 交错 + 翻译逐字 k 渐变" if with_trans
                                 else "K1/K2 交错逐音滚动")
                else:
                    mode_text = ("均 k 逐音滚动 + 翻译逐字 k 渐变" if with_trans
                                 else "均 k 逐音滚动")
                status = (f"aegisub-cli 实时渲染 · {mode_text}"
                          f"（{len(frames)} 帧循环）")
                if warnings:
                    status += "；" + "；".join(dict.fromkeys(warnings))
                self.rendered.emit(self.seq, frames, status)
        except Exception as exc:  # noqa: BLE001
            self.rendered.emit(self.seq, [], f"实时预览异常：{exc}")


class _LayoutPreviewCanvas(QWidget):
    """16:9 实时预览画布：循环播放逐音滚动帧；失败时兜底显示排版示意图。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._styles: list[dict] = []
        self._pixmap: QPixmap = QPixmap()
        self._frames: list[QPixmap] = []
        self._frame_index = 0
        self._fps = _PREVIEW_FPS
        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._advance_frame)
        self.setMinimumSize(400, 240)
        self.setFixedHeight(260)

    def set_styles(self, styles: list[dict]) -> None:
        self._styles = list(styles or [])
        self.update()

    def set_rendered_pixmap(self, pixmap: QPixmap) -> None:
        """静态单帧（兼容旧调用 / 兜底）。"""
        self._anim_timer.stop()
        self._frames = []
        self._pixmap = pixmap
        self.update()

    def set_frames(self, frames: list[QPixmap], fps: int = _PREVIEW_FPS) -> None:
        """设置逐音动画帧并循环播放。"""
        self._frames = [f for f in (frames or []) if not f.isNull()]
        self._pixmap = QPixmap()
        self._frame_index = 0
        self._fps = max(1, int(fps or _PREVIEW_FPS))
        if self._frames:
            self._anim_timer.setInterval(max(20, int(1000 / self._fps)))
            if self.isVisible():
                self._anim_timer.start()
            self.update()
        else:
            self._anim_timer.stop()
            self.update()

    def clear_frames(self) -> None:
        self._anim_timer.stop()
        self._frames = []
        self._frame_index = 0
        self._pixmap = QPixmap()
        self.update()

    def stop_animation(self) -> None:
        self._anim_timer.stop()

    def _advance_frame(self) -> None:
        if not self._frames:
            self._anim_timer.stop()
            return
        self._frame_index = (self._frame_index + 1) % len(self._frames)
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._frames and not self._anim_timer.isActive():
            self._anim_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._anim_timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        cw = min(w - 8, int((h - 8) * 16 / 9))
        ch = int(cw * 9 / 16)
        ox = (w - cw) / 2.0
        oy = (h - ch) / 2.0
        canvas = QRectF(ox, oy, cw, ch)

        frame: QPixmap | None = None
        if self._frames:
            frame = self._frames[self._frame_index % len(self._frames)]
        elif not self._pixmap.isNull():
            frame = self._pixmap
        if frame is not None:
            scaled = frame.scaled(
                int(cw), int(ch), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            px = ox + (cw - scaled.width()) / 2.0
            py = oy + (ch - scaled.height()) / 2.0
            p.drawPixmap(int(px), int(py), scaled)
            p.setPen(QPen(QColor("#D5DCE8"), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(canvas, 8, 8)
            p.end()
            return

        p.setPen(QPen(QColor("#D5DCE8"), 1.2))
        p.setBrush(QColor("#1A1F2B"))
        p.drawRoundedRect(canvas, 8, 8)

        sx = cw / 1920.0
        sy = ch / 1080.0
        p.setPen(QPen(QColor(255, 255, 255, 28), 1, Qt.DashLine))
        p.drawLine(ox + cw / 2, oy + 8, ox + cw / 2, oy + ch - 8)
        p.drawLine(ox + 8, oy + ch / 2, ox + cw - 8, oy + ch / 2)

        for st in self._styles:
            name = str(st.get("Name") or "")
            is_trans = name.endswith("翻译") and not name.endswith("无翻译")
            align = int(st.get("Alignment") or 1)
            ml = int(st.get("MarginL") or 0) * sx
            mr = int(st.get("MarginR") or 0) * sx
            mv = int(st.get("MarginV") or 0) * sy
            fsize = max(8.0, int(st.get("Fontsize") or 60) * sy * 0.9)
            box_h = max(14.0, fsize * 1.15)
            box_w = max(56.0, min(cw * 0.48, (cw - ml - mr) * 0.62))

            col = (align - 1) % 3
            row = (align - 1) // 3
            bx = ox + ml if col == 0 else (ox + cw - mr - box_w if col == 2 else ox + ml + max(0.0, (cw - ml - mr - box_w) / 2.0))
            by = oy + mv if row == 2 else (oy + ch - mv - box_h if row == 0 else oy + (ch - box_h) / 2.0)
            bx = max(ox + 4, min(ox + cw - box_w - 4, bx))
            by = max(oy + 4, min(oy + ch - box_h - 4, by))
            rect = QRectF(bx, by, box_w, box_h)

            fill = QColor(110, 175, 255, 58) if not is_trans else QColor(255, 198, 109, 55)
            border = QColor("#67A8FF") if not is_trans else QColor("#FFC46B")
            p.setPen(QPen(border, 1.2))
            p.setBrush(fill)
            p.drawRoundedRect(rect, 5, 5)

            font = QFont(self.font())
            font.setPixelSize(max(9, min(14, int(box_h * 0.62))))
            font.setBold(not is_trans)
            p.setFont(font)
            p.setPen(QColor("#F4F7FC"))
            align_flag = (
                Qt.AlignLeft if col == 0 else (Qt.AlignRight if col == 2 else Qt.AlignHCenter)
            ) | Qt.AlignVCenter
            p.drawText(rect.adjusted(6, 0, -6, 0), align_flag,
                       f"{name} ({st.get('Fontsize')}pt)")

        p.end()


class _TestTextEdit(QPlainTextEdit):
    """自动换行、按内容增高的测试文本输入框。

    长翻译/原词在窄栏里也能完整换行显示，并保留旧 QLineEdit 的
    text()/setText() 调用习惯；回车不插换行，多行只由自动换行产生。
    """

    def __init__(self, text: str = "", placeholder: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("TestTextEdit")
        self.setStyleSheet(
            "QPlainTextEdit#TestTextEdit { background:#F5F6F8;"
            " border:1px solid #F5F6F8; border-radius:12px;"
            " padding:3px 10px; font-size:13px; color:#1E2430; }"
            "QPlainTextEdit#TestTextEdit:focus { border:1px solid #D7E3FF;"
            " background:#FFFFFF; }")
        self.document().setDocumentMargin(0)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setTabChangesFocus(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setPlaceholderText(placeholder)
        self._fit_queued = False
        self.setPlainText(str(text or ""))
        self._fit_height()
        self.textChanged.connect(self._queue_fit)

    # 兼容旧 QLineEdit 调用
    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:
        self.setPlainText(str(text or ""))
        self.moveCursor(QTextCursor.Start)

    def setCursorPosition(self, _pos: int = 0) -> None:
        self.moveCursor(QTextCursor.Start)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(220, self.height() or 44)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(60, 36)

    def _queue_fit(self) -> None:
        if self._fit_queued:
            return
        self._fit_queued = True
        QTimer.singleShot(0, self._fit_height)

    def _fit_height(self) -> None:
        self._fit_queued = False
        line_h = max(14, self.fontMetrics().lineSpacing())
        lines = min(4, max(2, self.document().lineCount()))
        self.setFixedHeight(lines * line_h + 10)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._queue_fit()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.ignore()
            return
        super().keyPressEvent(event)


class StyleCreatorDialog(dialogs.MiuixDialog):
    """最直观的新建歌词样式窗口：上方共用基础 + 下方按套组分页联动右侧实时预览。"""

    def __init__(self, existing_names: set[str] | None = None,
                 base_main: dict | None = None,
                 base_trans: dict | None = None,
                 edit_group: dict | None = None,
                 template_path: str | Path | None = None,
                 translation_speed: int = 3,
                 parent=None):
        track_label = str((edit_group or {}).get("track_name") or "").strip()
        dlg_title = f"编辑样式组 · {track_label}" if edit_group else "新建歌词样式"
        super().__init__(
            parent,
            title=dlg_title,
            subtitle="左侧调字号与离底，右下改测试文本，上方实时查看 K1/K2 交错逐音滚动 + 翻译逐字渐变",
            surface="root",
            resizable=True,
        )
        self.resize(1060, 760)
        self._existing = {str(n).strip() for n in (existing_names or set()) if str(n).strip()}
        self._edit_group = dict(edit_group) if edit_group else None
        self._base_main = dict(base_main) if base_main else None
        self._base_trans = dict(base_trans) if base_trans else None
        self._template_path = (
            str(template_path) if template_path
            else str(template_library.default_template().get("path") or "")
        )
        self._translation_speed = max(1, min(50, int(translation_speed or 3)))
        self._result_styles: list[dict] = []
        self._single_align = 2
        self._preview_seq = 0
        self._worker: _RealPreviewWorker | None = None
        self._preview_pending = False
        self._render_key: tuple | None = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(450)
        self._preview_timer.timeout.connect(self._run_real_preview)

        self.mode_seg = Segmented(["双行交错（两对）", "单个样式"], "双行交错（两对）")
        self.mode_seg.changed.connect(self._on_mode_changed)
        self.body.addWidget(self.mode_seg, 0, Qt.AlignLeft)

        split = QHBoxLayout()
        split.setSpacing(14)

        # ---------------- 左侧：上下两张清爽卡片 ----------------
        left_col = QVBoxLayout()
        left_col.setSpacing(10)

        # Card 1: 共用基础（名称、字体、左右边距、套组开关与绑定）
        base_card = Card("共用基础")
        base_card.v.setContentsMargins(14, 10, 14, 12)
        base_card.v.setSpacing(8)
        base_grid = QGridLayout()
        base_grid.setHorizontalSpacing(10)
        base_grid.setVerticalSpacing(8)

        self.lbl_name1 = QLabel("第1行 (左下)")
        self.name1_edit = QLineEdit("K5")
        self.lbl_name2 = QLabel("第2行 (右下)")
        self.name2_edit = QLineEdit("K6")
        base_grid.addWidget(self.lbl_name1, 0, 0)
        base_grid.addWidget(self.name1_edit, 0, 1)
        base_grid.addWidget(self.lbl_name2, 0, 2)
        base_grid.addWidget(self.name2_edit, 0, 3)

        fonts = sorted(set(QFontDatabase.families()))
        def_main_font = str((self._base_main or {}).get("Fontname") or "Zen Maru Gothic Black")
        def_main_size = int((self._base_main or {}).get("Fontsize") or 100)
        def_trans_font = str((self._base_trans or {}).get("Fontname") or "Maruko Gothic CJKsc Medium")
        def_trans_size = int((self._base_trans or {}).get("Fontsize") or 62)

        self.font_main_combo = self._make_font_combo(fonts, def_main_font)
        self.near_spin = MiuixSpinBox()
        self.near_spin.setRange(0, 960)
        self.near_spin.setSingleStep(10)
        self.near_spin.setValue(340)
        self.far_spin = MiuixSpinBox()
        self.far_spin.setRange(0, 960)
        self.far_spin.setSingleStep(10)
        self.far_spin.setValue(30)

        base_grid.addWidget(QLabel("主词字体"), 1, 0)
        base_grid.addWidget(self.font_main_combo, 1, 1)
        margin_row = QHBoxLayout()
        margin_row.setSpacing(6)
        margin_row.addWidget(QLabel("靠边"))
        margin_row.addWidget(self.near_spin, 1)
        margin_row.addWidget(QLabel("对向"))
        margin_row.addWidget(self.far_spin, 1)
        base_grid.addWidget(QLabel("水平边距"), 1, 2)
        base_grid.addLayout(margin_row, 1, 3)

        self.chk_with_trans = MiuixCheckBox("同时配置翻译套组（共 6 套）")
        self.chk_with_trans.setChecked(False)
        self.binding_combo = MiuixComboBox()
        self.binding_combo.addItem("仅加入样式库（暂不绑定）", None)
        for track_name in ("主词", "和声", "对唱"):
            self.binding_combo.addItem(f"绑定到「{track_name}」歌词组", track_name)
        self.lbl_binding = QLabel("轨道绑定")
        base_grid.addWidget(self.chk_with_trans, 2, 0, 1, 2)
        base_grid.addWidget(self.lbl_binding, 2, 2)
        base_grid.addWidget(self.binding_combo, 2, 3)

        self.single_align_box = QWidget()
        ag_grid = QGridLayout(self.single_align_box)
        ag_grid.setContentsMargins(0, 2, 0, 0)
        ag_grid.setSpacing(4)
        self._align_group = QButtonGroup(self)
        self._align_group.setExclusive(True)
        for idx, (aval, alabel) in enumerate(_ALIGN_ROWS):
            btn = QPushButton(alabel)
            btn.setCheckable(True)
            btn.setFixedHeight(26)
            btn.setChecked(aval == self._single_align)
            btn.setStyleSheet(
                "QPushButton { background:#F5F7FA; border:1px solid #E1E5ED; border-radius:7px;"
                " font-size:11.5px; color:#2C3340; }"
                "QPushButton:checked { background:#3482FF; border-color:#3482FF; color:#FFFFFF; }")
            self._align_group.addButton(btn, aval)
            ag_grid.addWidget(btn, idx // 3, idx % 3)
        self._align_group.idClicked.connect(self._on_single_align_clicked)
        self.single_align_box.hide()
        base_grid.addWidget(self.single_align_box, 3, 0, 1, 4)

        base_grid.setColumnStretch(1, 3)
        base_grid.setColumnStretch(3, 3)
        base_card.v.addLayout(base_grid)
        left_col.addWidget(base_card)

        # Card 2: 套组独立排版（同一时间只看一套，并与右侧实时预览联动）
        set_card = Card()
        set_card.v.setContentsMargins(14, 10, 14, 12)
        set_card.v.setSpacing(10)

        set_head = QHBoxLayout()
        set_head.setSpacing(8)
        self.set_seg = Segmented(["无翻译套组", "有翻译套组"], "无翻译套组")
        self.set_seg.changed.connect(self._on_set_switched)
        set_head.addWidget(self.set_seg)
        self.set_align_hint = QLabel("位置：左下 (1) · 右下 (3)")
        self.set_align_hint.setStyleSheet("color:#7E8594; font-size:12px;")
        set_head.addStretch(1)
        set_head.addWidget(self.set_align_hint)
        set_card.v.addLayout(set_head)

        self.set_stack = QStackedWidget()
        set_card.v.addWidget(self.set_stack, 1)

        # Page 0: 无翻译套组（极简 3 框）
        page_nt = QWidget()
        nt_grid = QGridLayout(page_nt)
        nt_grid.setContentsMargins(0, 4, 0, 0)
        nt_grid.setHorizontalSpacing(10)
        nt_grid.setVerticalSpacing(10)
        self.size_main_nt_spin = MiuixSpinBox()
        self.size_main_nt_spin.setRange(12, 240)
        self.size_main_nt_spin.setValue(max(def_main_size, 110))
        self.size_main_nt_spin.setSuffix(" pt")
        self.mv1_nt_spin = MiuixSpinBox()
        self.mv1_nt_spin.setRange(0, 1000)
        self.mv1_nt_spin.setSingleStep(5)
        self.mv1_nt_spin.setValue(190)
        self.lbl_mv2_nt = QLabel("第2行离底")
        self.mv2_nt_spin = MiuixSpinBox()
        self.mv2_nt_spin.setRange(0, 1000)
        self.mv2_nt_spin.setSingleStep(5)
        self.mv2_nt_spin.setValue(40)
        nt_grid.addWidget(QLabel("主词字号"), 0, 0)
        nt_grid.addWidget(self.size_main_nt_spin, 0, 1)
        nt_grid.addWidget(QLabel("第1行离底"), 1, 0)
        nt_grid.addWidget(self.mv1_nt_spin, 1, 1)
        nt_grid.addWidget(self.lbl_mv2_nt, 1, 2)
        nt_grid.addWidget(self.mv2_nt_spin, 1, 3)
        nt_grid.setRowStretch(2, 1)
        nt_grid.setColumnStretch(1, 1)
        nt_grid.setColumnStretch(3, 1)
        self.set_stack.addWidget(page_nt)

        # Page 1: 有翻译套组
        page_tr = QWidget()
        tr_grid = QGridLayout(page_tr)
        tr_grid.setContentsMargins(0, 4, 0, 0)
        tr_grid.setHorizontalSpacing(10)
        tr_grid.setVerticalSpacing(8)
        self.size_main_spin = MiuixSpinBox()
        self.size_main_spin.setRange(12, 240)
        self.size_main_spin.setValue(def_main_size)
        self.size_main_spin.setSuffix(" pt")
        self.size_trans_spin = MiuixSpinBox()
        self.size_trans_spin.setRange(10, 180)
        self.size_trans_spin.setValue(def_trans_size)
        self.size_trans_spin.setSuffix(" pt")
        self.font_trans_combo = self._make_font_combo(fonts, def_trans_font)

        self.mv1_spin = MiuixSpinBox()
        self.mv1_spin.setRange(0, 1000)
        self.mv1_spin.setSingleStep(5)
        self.mv1_spin.setValue(285)
        self.mv1_trans_spin = MiuixSpinBox()
        self.mv1_trans_spin.setRange(0, 1000)
        self.mv1_trans_spin.setSingleStep(5)
        self.mv1_trans_spin.setValue(230)

        self.lbl_mv2 = QLabel("第2行原词离底")
        self.mv2_spin = MiuixSpinBox()
        self.mv2_spin.setRange(0, 1000)
        self.mv2_spin.setSingleStep(5)
        self.mv2_spin.setValue(40)
        self.lbl_mv2_trans = QLabel("第2行翻译离底")
        self.mv2_trans_spin = MiuixSpinBox()
        self.mv2_trans_spin.setRange(0, 1000)
        self.mv2_trans_spin.setSingleStep(5)
        self.mv2_trans_spin.setValue(170)

        tr_grid.addWidget(QLabel("主词字号"), 0, 0)
        tr_grid.addWidget(self.size_main_spin, 0, 1)
        tr_grid.addWidget(QLabel("翻译字号"), 0, 2)
        tr_grid.addWidget(self.size_trans_spin, 0, 3)
        tr_grid.addWidget(QLabel("翻译字体"), 1, 0)
        tr_grid.addWidget(self.font_trans_combo, 1, 1, 1, 3)
        tr_grid.addWidget(QLabel("第1行原词离底"), 2, 0)
        tr_grid.addWidget(self.mv1_spin, 2, 1)
        tr_grid.addWidget(QLabel("第1行翻译离底"), 2, 2)
        tr_grid.addWidget(self.mv1_trans_spin, 2, 3)
        tr_grid.addWidget(self.lbl_mv2, 3, 0)
        tr_grid.addWidget(self.mv2_spin, 3, 1)
        tr_grid.addWidget(self.lbl_mv2_trans, 3, 2)
        tr_grid.addWidget(self.mv2_trans_spin, 3, 3)
        tr_grid.setColumnStretch(1, 1)
        tr_grid.setColumnStretch(3, 1)
        self.set_stack.addWidget(page_tr)

        left_col.addWidget(set_card, 1)
        split.addLayout(left_col, 5)

        # ---------------- 右侧：真实渲染预览 ----------------
        right_card = Card()
        right_card.v.setContentsMargins(14, 12, 14, 12)
        right_card.v.setSpacing(8)

        preview_bar = QHBoxLayout()
        preview_bar.setSpacing(8)
        self.preview_title_lbl = QLabel("实时预览 · 无翻译套组 (1920 × 1080)")
        self.preview_title_lbl.setStyleSheet("color:#1E2430; font-size:13px; font-weight:600;")
        preview_bar.addWidget(self.preview_title_lbl)
        preview_bar.addStretch(1)
        self.btn_refresh_preview = button("刷新预览", "Secondary")
        self.btn_refresh_preview.setFixedHeight(26)
        self.btn_refresh_preview.clicked.connect(lambda: self._run_real_preview(force=True))
        preview_bar.addWidget(self.btn_refresh_preview)
        right_card.v.addLayout(preview_bar)

        self.preview_canvas = _LayoutPreviewCanvas()
        right_card.v.addWidget(self.preview_canvas)

        # ---------------- 右下：测试文本（可编辑，驱动上方逐音预览） ----------------
        test_head = QHBoxLayout()
        test_head.setSpacing(8)
        test_title = QLabel("测试文本（可编辑）")
        test_title.setStyleSheet("color:#1E2430; font-size:13px; font-weight:600;")
        test_head.addWidget(test_title)
        test_head.addStretch(1)
        self.btn_test_reset = button("恢复默认", "Ghost")
        self.btn_test_reset.setFixedHeight(24)
        self.btn_test_reset.clicked.connect(self._reset_test_texts)
        test_head.addWidget(self.btn_test_reset)
        right_card.v.addLayout(test_head)
        self.test_hint = QLabel(
            "用 {汉字|假名} 写振假名；空格保留为停顿；"
            f"翻译逐字 k{self._translation_speed} = 渐变出入场速度，由所选模板渲染")
        self.test_hint.setWordWrap(True)
        self.test_hint.setStyleSheet("color:#8A909B; font-size:11px;")
        right_card.v.addWidget(self.test_hint)

        self.test_main1 = _TestTextEdit(
            DEFAULT_TEST_MAIN_1, "第 1 行原词（预览第 1 行）")
        self.test_main2 = _TestTextEdit(
            DEFAULT_TEST_MAIN_2, "第 2 行原词（双行模式使用）")
        self.test_trans1 = _TestTextEdit(
            DEFAULT_TEST_TRANS_1, "第 1 行翻译（翻译套组生效）")
        self.test_trans2 = _TestTextEdit(
            DEFAULT_TEST_TRANS_2, "第 2 行翻译（双行 + 翻译套组）")
        for w in (self.test_main1, self.test_main2, self.test_trans1, self.test_trans2):
            w.setMinimumWidth(120)
            w.moveCursor(QTextCursor.Start)  # 默认显示开头，确认测试文本完整可见
        self.lbl_test_main1 = QLabel("原词 1")
        self.lbl_test_main2 = QLabel("原词 2")
        self.lbl_test_trans1 = QLabel("翻译 1")
        self.lbl_test_trans2 = QLabel("翻译 2")
        test_grid = QGridLayout()
        test_grid.setContentsMargins(0, 0, 0, 0)
        test_grid.setHorizontalSpacing(8)
        test_grid.setVerticalSpacing(6)
        test_grid.addWidget(self.lbl_test_main1, 0, 0)
        test_grid.addWidget(self.test_main1, 0, 1)
        test_grid.addWidget(self.lbl_test_main2, 1, 0)
        test_grid.addWidget(self.test_main2, 1, 1)
        test_grid.addWidget(self.lbl_test_trans1, 2, 0)
        test_grid.addWidget(self.test_trans1, 2, 1)
        test_grid.addWidget(self.lbl_test_trans2, 3, 0)
        test_grid.addWidget(self.test_trans2, 3, 1)
        self._test_clear_buttons: list[QPushButton] = []
        for row, edit in enumerate((self.test_main1, self.test_main2,
                                    self.test_trans1, self.test_trans2)):
            clear_btn = QPushButton("×")
            clear_btn.setCursor(Qt.PointingHandCursor)
            clear_btn.setFixedSize(22, 22)
            clear_btn.setToolTip("清空这一项")
            clear_btn.setStyleSheet(
                "QPushButton { background:transparent; border:none;"
                " color:#8A909B; font-size:15px; }"
                "QPushButton:hover { color:#C93A3F; }")
            clear_btn.clicked.connect(
                lambda _checked=False, w=edit: self._clear_test_edit(w))
            test_grid.addWidget(clear_btn, row, 2, Qt.AlignVCenter)
            self._test_clear_buttons.append(clear_btn)
        test_grid.setColumnStretch(1, 1)
        right_card.v.addLayout(test_grid)

        right_card.v.addStretch(1)
        split.addWidget(right_card, 4)

        self.body.addLayout(split, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        bottom.addStretch(1)
        btn_cancel = button("取消", "Ghost")
        self.btn_ok = button("保存整组" if self._edit_group else "创建样式", "Primary")
        self.btn_ok.setDefault(True)
        btn_cancel.clicked.connect(self._on_cancel)
        self.btn_ok.clicked.connect(self._on_accept)
        bottom.addWidget(btn_cancel)
        bottom.addWidget(self.btn_ok)
        self.body.addLayout(bottom)

        for w in (self.name1_edit, self.name2_edit):
            w.textChanged.connect(self._on_param_changed)
        for w in (self.font_main_combo, self.font_trans_combo):
            w.currentTextChanged.connect(self._on_param_changed)
        for sp in (self.size_main_nt_spin, self.size_main_spin, self.size_trans_spin,
                   self.near_spin, self.far_spin,
                   self.mv1_nt_spin, self.mv2_nt_spin,
                   self.mv1_spin, self.mv1_trans_spin,
                   self.mv2_spin, self.mv2_trans_spin):
            sp.valueChanged.connect(self._on_param_changed)
        for w in (self.test_main1, self.test_main2, self.test_trans1, self.test_trans2):
            w.textChanged.connect(self._on_param_changed)
        self.chk_with_trans.toggled.connect(self._on_trans_toggled)

        if self._edit_group is not None:
            self._apply_edit_group(self._edit_group)
        else:
            self._on_mode_changed("双行交错（两对）")

    def _apply_edit_group(self, grp: dict) -> None:
        self.lbl_binding.hide()
        self.binding_combo.hide()
        mode = "single" if grp.get("mode") == "single" else "dual"
        main_names = [str(s or "").strip() for s in (grp.get("styles") or []) if str(s or "").strip()]
        nt_names = [str(s or "").strip() for s in (grp.get("no_trans_styles") or []) if str(s or "").strip()]
        smap = grp.get("style_map") or {}

        n1 = main_names[0] if len(main_names) >= 1 else "K1"
        n2 = main_names[1] if len(main_names) >= 2 else (f"{n1}_2")
        # 从冲突集合中剔除本组原有样式，允许原地保存
        own_names = set(main_names) | set(nt_names) | {f"{s}翻译" for s in main_names}
        self._existing -= own_names

        self.name1_edit.setText(n1)
        self.name2_edit.setText(n2)

        st1 = smap.get(n1) or {}
        st2 = smap.get(n2) or {}
        nt1 = smap.get(nt_names[0]) if len(nt_names) >= 1 else None
        nt2 = smap.get(nt_names[1]) if len(nt_names) >= 2 else None
        tr1 = smap.get(f"{n1}翻译")
        tr2 = smap.get(f"{n2}翻译")

        if st1:
            self.font_main_combo.setCurrentText(str(st1.get("Fontname") or "Zen Maru Gothic Black"))
            self.size_main_spin.setValue(int(st1.get("Fontsize") or 100))
            self.mv1_spin.setValue(int(st1.get("MarginV") or 285))
            ml = int(st1.get("MarginL") or 340)
            mr = int(st1.get("MarginR") or 30)
            self.near_spin.setValue(max(ml, mr))
            self.far_spin.setValue(min(ml, mr))
            if mode == "single":
                self._single_align = int(st1.get("Alignment") or 2)
                btn = self._align_group.button(self._single_align)
                if btn is not None:
                    btn.setChecked(True)
        if st2:
            self.mv2_spin.setValue(int(st2.get("MarginV") or 40))

        if nt1:
            self.size_main_nt_spin.setValue(int(nt1.get("Fontsize") or 110))
            self.mv1_nt_spin.setValue(int(nt1.get("MarginV") or 190))
        elif st1:
            self.size_main_nt_spin.setValue(int(st1.get("Fontsize") or 110))
            self.mv1_nt_spin.setValue(int(st1.get("MarginV") or 190))
        if nt2:
            self.mv2_nt_spin.setValue(int(nt2.get("MarginV") or 40))
        elif st2:
            self.mv2_nt_spin.setValue(int(st2.get("MarginV") or 40))

        has_trans_set = bool(tr1 or tr2 or nt1 or nt2)
        if tr1:
            self.font_trans_combo.setCurrentText(str(tr1.get("Fontname") or "Maruko Gothic CJKsc Medium"))
            self.size_trans_spin.setValue(int(tr1.get("Fontsize") or 62))
            self.mv1_trans_spin.setValue(int(tr1.get("MarginV") or 230))
        if tr2:
            self.mv2_trans_spin.setValue(int(tr2.get("MarginV") or 170))

        self.mode_seg.set_current("单个样式" if mode == "single" else "双行交错（两对）", emit=False)
        self.chk_with_trans.setChecked(has_trans_set)
        self._on_mode_changed(self.mode_seg.current())

    @staticmethod
    def _make_font_combo(fonts: list[str], current: str) -> MiuixComboBox:
        combo = MiuixComboBox()
        combo.setEditable(True)
        combo.setMinimumWidth(175)
        if current and current not in fonts:
            combo.addItem(current)
        combo.addItems(fonts[:80] if len(fonts) > 80 else fonts)
        combo.setCurrentText(current)
        if combo.lineEdit() is not None:
            combo.lineEdit().setCursorPosition(0)
            combo.currentTextChanged.connect(
                lambda _t, c=combo: QTimer.singleShot(
                    0, lambda: c.lineEdit().setCursorPosition(0) if c.lineEdit() else None))
        return combo

    def _is_pair_mode(self) -> bool:
        return self.mode_seg.current() == "双行交错（两对）"

    def _preview_with_trans(self) -> bool:
        return self.chk_with_trans.isChecked() and self.set_seg.current() == "有翻译套组"

    def _on_mode_changed(self, _value: str) -> None:
        is_pair = self._is_pair_mode()
        self.lbl_name1.setText("第1行 (左下)" if is_pair else "样式名称")
        self.lbl_name2.setVisible(is_pair)
        self.name2_edit.setVisible(is_pair)
        self.single_align_box.setVisible(not is_pair)
        self.lbl_mv2_nt.setVisible(is_pair)
        self.mv2_nt_spin.setVisible(is_pair)
        self.lbl_mv2.setVisible(is_pair)
        self.mv2_spin.setVisible(is_pair)
        self.lbl_mv2_trans.setVisible(is_pair)
        self.mv2_trans_spin.setVisible(is_pair)
        self.chk_with_trans.setText(
            "同时配置翻译套组（共 6 套）" if is_pair else "同时配置翻译套组（共 3 套）"
        )
        self.set_align_hint.setText(
            "位置锁定：左下 (1) · 右下 (3)" if is_pair else f"当前位置：{self._single_align}"
        )
        self._sync_test_fields()
        self._on_trans_toggled(self.chk_with_trans.isChecked())

    def _on_trans_toggled(self, checked: bool) -> None:
        self.set_seg.setVisible(checked)
        if not checked:
            self.set_seg.set_current("无翻译套组", emit=False)
            self.set_stack.setCurrentIndex(0)
        else:
            self.set_seg.set_current("有翻译套组", emit=False)
            self.set_stack.setCurrentIndex(1)
        self._sync_test_fields()
        self._on_param_changed()

    def _on_set_switched(self, value: str) -> None:
        self.set_stack.setCurrentIndex(1 if value == "有翻译套组" else 0)
        self._sync_test_fields()
        self._on_param_changed()

    def _on_single_align_clicked(self, align_id: int) -> None:
        self._single_align = int(align_id)
        self.set_align_hint.setText(f"当前位置：{self._single_align}")
        self._on_param_changed()

    def _build_draft_styles(self) -> list[dict]:
        n1 = self.name1_edit.text().strip() or "新样式1"
        n2 = self.name2_edit.text().strip() or "新样式2"
        if n2 == n1:
            n2 = f"{n1}_2"
        return style_lib.build_style_group(
            mode="pair" if self._is_pair_mode() else "single",
            name1=n1,
            name2=n2,
            font_main=self.font_main_combo.currentText().strip() or "Zen Maru Gothic Black",
            size_main=self.size_main_spin.value(),
            size_main_no_trans=self.size_main_nt_spin.value(),
            with_trans=self.chk_with_trans.isChecked(),
            font_trans=self.font_trans_combo.currentText().strip() or "Maruko Gothic CJKsc Medium",
            size_trans=self.size_trans_spin.value(),
            align_single=self._single_align,
            near_margin=self.near_spin.value(),
            far_margin=self.far_spin.value(),
            margin_v1_no_trans=self.mv1_nt_spin.value(),
            margin_v2_no_trans=self.mv2_nt_spin.value(),
            margin_v1=self.mv1_spin.value(),
            margin_v1_trans=self.mv1_trans_spin.value(),
            margin_v2=self.mv2_spin.value(),
            margin_v2_trans=self.mv2_trans_spin.value(),
            base_main=self._base_main,
            base_trans=self._base_trans,
        )

    def _preview_title_text(self) -> str:
        if self._preview_with_trans():
            return "实时预览 · 有翻译套组 (1920 × 1080)"
        return "实时预览 · 无翻译套组 (1920 × 1080)"

    def _on_param_changed(self, *_args) -> None:
        draft = self._build_draft_styles()
        preview_trans = self._preview_with_trans()
        self.preview_title_lbl.setText(self._preview_title_text())
        self.preview_title_lbl.setToolTip("")
        if preview_trans:
            shown = [s for s in draft if not str(s.get("Name") or "").endswith("无翻译")]
        else:
            nt = [s for s in draft if str(s.get("Name") or "").endswith("无翻译")]
            shown = nt or draft
        self.preview_canvas.set_styles(shown)
        self._preview_timer.start()

    def _sync_test_fields(self) -> None:
        """按模式 / 翻译开关显示对应的测试文本输入框。"""
        is_pair = self._is_pair_mode()
        show_trans = (self.chk_with_trans.isChecked()
                      and self.set_seg.current() == "有翻译套组")
        self.lbl_test_main2.setVisible(is_pair)
        self.test_main2.setVisible(is_pair)
        self.lbl_test_trans1.setVisible(show_trans)
        self.test_trans1.setVisible(show_trans)
        self.lbl_test_trans2.setVisible(show_trans and is_pair)
        self.test_trans2.setVisible(show_trans and is_pair)
        for edit, btn in zip(
                (self.test_main1, self.test_main2,
                 self.test_trans1, self.test_trans2),
                self._test_clear_buttons):
            btn.setVisible(not edit.isHidden())

    def _reset_test_texts(self) -> None:
        self.test_main1.setText(DEFAULT_TEST_MAIN_1)
        self.test_main2.setText(DEFAULT_TEST_MAIN_2)
        self.test_trans1.setText(DEFAULT_TEST_TRANS_1)
        self.test_trans2.setText(DEFAULT_TEST_TRANS_2)
        self._on_param_changed()

    def _clear_test_edit(self, edit: _TestTextEdit) -> None:
        edit.setText("")
        edit.setFocus()
        self._on_param_changed()

    def _preview_texts(self) -> dict:
        return {
            "main1": self.test_main1.text(),
            "main2": self.test_main2.text(),
            "trans1": self.test_trans1.text(),
            "trans2": self.test_trans2.text(),
        }

    def _render_key_now(self, draft: list[dict]) -> tuple:
        return (
            not self._is_pair_mode(),
            self._preview_with_trans(),
            tuple(self._preview_texts().values()),
            tuple((st.get("Name"), st.get("Fontname"), st.get("Fontsize"),
                   st.get("Alignment"), st.get("MarginL"), st.get("MarginR"),
                   st.get("MarginV")) for st in draft),
        )

    def _run_real_preview(self, force: bool = False) -> None:
        """渲染逐音预览；同一时间只跑一个后台任务，期间的新改动排队等它完成。"""
        self._preview_timer.stop()
        if self._worker is not None and self._worker.isRunning():
            self._preview_pending = True
            return
        draft = self._build_draft_styles()
        key = self._render_key_now(draft)
        if not force and key == self._render_key:
            return
        self._render_key = key
        self._preview_seq += 1
        seq = self._preview_seq
        preview_trans = self._preview_with_trans()
        self.preview_title_lbl.setText(self._preview_title_text() + " · 渲染中…")
        self.preview_title_lbl.setToolTip("")
        self.btn_refresh_preview.setEnabled(False)
        self.btn_refresh_preview.setText("渲染中…")
        worker = _RealPreviewWorker(
            seq, draft,
            preview_with_trans=preview_trans,
            single_mode=not self._is_pair_mode(),
            test_texts=self._preview_texts(),
            template_path=self._template_path,
            translation_speed=self._translation_speed,
            parent=self,
        )
        worker.rendered.connect(self._on_real_preview_done)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _on_real_preview_done(self, seq: int, frames: object, status: str) -> None:
        if seq != self._preview_seq:
            return
        self._worker = None
        self.btn_refresh_preview.setEnabled(True)
        self.btn_refresh_preview.setText("刷新预览")
        self.preview_title_lbl.setText(self._preview_title_text())
        self.preview_title_lbl.setToolTip(status)
        frame_list = [f for f in (frames or [])
                      if isinstance(f, QPixmap) and not f.isNull()]
        if frame_list:
            self.preview_canvas.set_frames(frame_list, _PREVIEW_FPS)
        else:
            self.preview_canvas.clear_frames()
            self.preview_title_lbl.setText(self._preview_title_text() + " · 预览不可用")
        if self._preview_pending:
            self._preview_pending = False
            self._run_real_preview()

    def _stop_preview_worker(self) -> None:
        self._preview_timer.stop()
        self._preview_pending = False
        self._preview_seq += 1  # 让仍在路上的旧预览结果失效
        self.preview_canvas.stop_animation()
        worker = self._worker
        self._worker = None
        if worker is None or not worker.isRunning():
            return
        worker.cancel()
        if not worker.wait(2500):
            # 极端情况下（ffmpeg 卡住）不再阻塞关闭，交给后台自行收尾
            try:
                worker.rendered.disconnect()
            except (RuntimeError, TypeError):
                pass
            worker.setParent(None)
            _DETACHED_WORKERS.append(worker)
            worker.finished.connect(lambda w=worker: _forget_worker(w))
            if not worker.isRunning():
                _forget_worker(worker)

    def _on_cancel(self) -> None:
        self._stop_preview_worker()
        self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop_preview_worker()
        super().closeEvent(event)

    def _on_accept(self) -> None:
        n1 = self.name1_edit.text().strip()
        n2 = self.name2_edit.text().strip()
        is_pair = self._is_pair_mode()
        names_to_check = [n1, n2] if is_pair else [n1]
        for nm in names_to_check:
            if not nm:
                dialogs.show_warning(self, "新建样式", "样式名称不能为空")
                return
            if "," in nm or "\n" in nm or "\r" in nm:
                dialogs.show_warning(self, "新建样式", "样式名称不能包含英文逗号或换行符")
                return
            if style_lib.is_functional_style(nm):
                dialogs.show_warning(self, "新建样式", f"「{nm}」为系统功能性样式保留名称，请换一个名称")
                return
        if is_pair and n1 == n2:
            dialogs.show_warning(self, "新建样式", "双行模式下第 1 行和第 2 行样式名称不能相同")
            return
        self._result_styles = self._build_draft_styles()
        conflicts = [st["Name"] for st in self._result_styles if st["Name"] in self._existing]
        if conflicts:
            dialogs.show_warning(self, "新建样式", "以下样式已存在：" + "、".join(conflicts))
            return
        self._stop_preview_worker()
        self.accept()

    def result_styles(self) -> list[dict]:
        return list(self._result_styles)

    def binding_track(self) -> str | None:
        data = self.binding_combo.currentData()
        return str(data) if data else None

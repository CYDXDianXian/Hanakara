"""任务执行器，Qt 线程版。

产物落在 data/work/ 下；每个阶段结束后由主窗口把状态写回工程。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .pipeline import effective_lines


class Job(QThread):
    progressed = Signal(int, str)
    logged = Signal(str)
    succeeded = Signal(dict)
    failed = Signal(str)

    def __init__(self, stage: str, project: dict, workdir: Path, parent=None):
        super().__init__(parent)
        self.stage = stage
        self.project = project
        self.workdir = workdir
        self._cancel = False

    # ---------------------------------------------------------- 控制
    def cancel(self) -> None:
        self._cancel = True

    def tick(self, cur: int, total: int, msg: str) -> None:
        if self._cancel:
            raise InterruptedError
        time.sleep(0.10)
        self.progressed.emit(int(cur / max(total, 1) * 100), msg)

    def note(self, msg: str) -> None:
        self.logged.emit(msg)

    # ---------------------------------------------------------- 执行
    def run(self) -> None:  # noqa: D401
        try:
            handler = HANDLERS[self.stage]
            self.workdir.mkdir(parents=True, exist_ok=True)
            self.note(f"{self.stage} 开始")
            res = handler(self)
            self.succeeded.emit(res)
        except InterruptedError:
            self.failed.emit("已取消")
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


# ---------------------------------------------------------------- 占位实现

def _align(job: Job) -> dict:
    units = effective_lines(job.project["lyrics"]["raw"])
    total = len(units)
    job.note(f"待对齐 {total} 行 · 模式 {job.project['lyrics']['mode']}")
    if not total:
        raise RuntimeError("没有歌词，先完成「① 编辑」")
    span = 240_000 / total
    out = []
    for n, it in enumerate(units, 1):
        job.tick(n, total, f"对齐第 {n}/{total} 行")
        start = int((n - 1) * span)
        out.append({
            "line": it["line"], "text": it["text"],
            "start": start, "end": int(n * span) - 120,
            "confidence": round(0.72 + 0.2 * (n % 5) / 5, 2),
            "placeholder": True,
        })
    (job.workdir / "align.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"units": len(out), "artifact": "align.json", "placeholder": True}


def _sub(job: Job) -> dict:
    units = effective_lines(job.project["lyrics"]["raw"])
    total = len(units)
    head = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Source Han Serif,71,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,2,2,2,11,11,101,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    from . import assfile  # noqa: PLC0415
    rows = []
    for n, it in enumerate(units, 1):
        job.tick(n, total, f"生成第 {n}/{total} 行")
        st = assfile.format_time(n * 4000)
        et = assfile.format_time(n * 4000 + 3000)
        rows.append(
            f"Dialogue: 0,{st},{et},"
            f"Default,,0,0,0,karaoke,{{\\k50}}{it['text']}"
        )
    (job.workdir / "main.placeholder.ass").write_text(
        head + "\n".join(rows) + "\n", encoding="utf-8")
    job.note("注意：占位 ASS，时间与 \\k 均为假数据")
    return {"lines": total, "artifact": "main.placeholder.ass", "placeholder": True}


def _render(job: Job) -> dict:
    for n in range(1, 11):
        job.tick(n, 10, f"编码 {n * 10}%")
    (job.workdir / "render.placeholder.txt").write_text(
        "未实际编码。接入 ffmpeg 后此处生成 final.mp4 / final.mkv。\n", encoding="utf-8")
    return {"artifact": "render.placeholder.txt", "placeholder": True}


HANDLERS = {"align": _align, "sub": _sub, "render": _render}

"""④ 编辑时轴 Aegisub 风格「平移时轴」Miuix 弹窗与批量平移逻辑。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QVBoxLayout, QWidget,
)

from core import alignment, settings
from core.assfile import format_time, parse_time

from . import dialogs
from .miuix import MiuixRadioButton, MiuixSpinBox
from .widgets import button


def compute_shift_ms(mode: str, time_text: str, frames: int,
                     direction: str, fps: float = 23.976) -> int:
    """将时间/帧数与延后/提前方向折算为带符号毫秒偏移量。"""
    if mode == "frames":
        safe_fps = float(fps) if fps and float(fps) > 0 else 23.976
        mag = max(0, int(round(int(frames) * 1000.0 / safe_fps)))
    else:
        mag = max(0, int(parse_time(time_text)))
    return -mag if direction == "backward" else mag


def target_line_indices(total: int, selected_rows: list[int],
                        affect: str) -> list[int]:
    """根据应用于模式返回需要平移的行下标（升序去重）。"""
    if total <= 0:
        return []
    if affect == "all":
        return list(range(total))
    clean = sorted({r for r in selected_rows if 0 <= r < total})
    if not clean:
        return []
    if affect == "following":
        return list(range(clean[0], total))
    return clean


def apply_shift_times(lines: list[dict], indices: list[int],
                      delta_ms: int, times_mode: str = "both") -> int:
    """按 Aegisub 语义对指定行执行时间平移，返回实际修改的行数。"""
    if delta_ms == 0 or not lines or not indices:
        return 0
    changed = 0
    for idx in indices:
        if not (0 <= idx < len(lines)):
            continue
        line = lines[idx]
        old_s = max(0, int(line.get("start", 0) or 0))
        old_e = max(old_s, int(line.get("end", 0) or 0))
        units = line.get("units") or []

        if times_mode == "start":
            new_s = max(0, old_s + int(delta_ms))
            new_e = max(new_s, old_e)
            if units:
                total_cs = max(0, round((new_e - new_s) / 10.0))
                alignment.scale_durations(units, total_cs)
                new_e = new_s + sum(max(0, int(u.get("dur", 0))) for u in units) * 10
        elif times_mode == "end":
            new_s = old_s
            new_e = max(new_s, old_e + int(delta_ms))
            if units:
                total_cs = max(0, round((new_e - new_s) / 10.0))
                alignment.scale_durations(units, total_cs)
                new_e = new_s + sum(max(0, int(u.get("dur", 0))) for u in units) * 10
        else:
            new_s = max(0, old_s + int(delta_ms))
            new_e = max(new_s, old_e + int(delta_ms))
            if units and (new_e - new_s) != (old_e - old_s):
                total_cs = max(0, round((new_e - new_s) / 10.0))
                alignment.scale_durations(units, total_cs)
                new_e = new_s + sum(max(0, int(u.get("dur", 0))) for u in units) * 10

        line["start"] = int(new_s)
        line["end"] = int(new_e)
        alignment.refresh_plain(line)
        if (new_s, new_e) != (old_s, old_e):
            changed += 1
    return changed


def format_history_label(track_name: str, mode: str, ms: int, frames: int,
                         direction: str, affect: str, times_mode: str,
                         selected_rows: list[int]) -> str:
    """生成类似 Aegisub「从历史加载」的摘要行文本。"""
    dir_txt = "提前" if direction == "backward" else "延后"
    if mode == "frames":
        amt_txt = f"{max(0, int(frames))}帧"
    else:
        amt_txt = format_time(max(0, int(ms)))
    time_txt = {"both": "开始+结束", "start": "仅开始",
                "end": "仅结束"}.get(times_mode, "开始+结束")
    if affect == "all":
        sel_txt = "所有行"
    else:
        rows = sorted({r + 1 for r in selected_rows})
        if not rows:
            span = "当前行"
        elif len(rows) == 1:
            span = f"{rows[0]}"
        elif rows[-1] - rows[0] + 1 == len(rows):
            span = f"{rows[0]}-{rows[-1]}"
        else:
            span = f"{rows[0]}..{rows[-1]}"
        prefix = "所选及后续" if affect == "following" else "所选"
        sel_txt = f"{prefix} {span}"
    head = f"{track_name}, " if track_name else ""
    return f"{head}{amt_txt} {dir_txt}, {time_txt}, {sel_txt}"


class ShiftTimesDialog(dialogs.MiuixDialog):
    """Aegisub 风格「平移时轴」弹窗（全 Miuix 组件与圆角卡片风格）。"""

    def __init__(self, parent: QWidget | None = None, *,
                 track_name: str = "主词",
                 selected_rows: list[int] | None = None,
                 fps: float = 23.976):
        super().__init__(
            parent,
            title="平移时轴",
            subtitle=f"轨道「{track_name or '默认'}」· 批量延后或提前行开始/结束时间",
        )
        self.resize(680, 430)
        self._track_name = track_name or "默认"
        self._selected_rows = sorted(set(selected_rows or [0]))
        self._fps = float(fps) if fps and float(fps) > 0 else 23.976
        self._result_params: dict | None = None
        self._build_body()
        self._load_history()

    def _build_body(self) -> None:
        cols = QHBoxLayout()
        cols.setSpacing(12)

        # ---------------- 左列：平移方式 / 应用于 / 时间
        left = QVBoxLayout()
        left.setSpacing(10)

        mode_box = QGroupBox("平移方式")
        mode_lay = QVBoxLayout(mode_box)
        mode_lay.setSpacing(8)

        self._mode_group = QButtonGroup(self)
        row_t = QHBoxLayout()
        row_t.setSpacing(8)
        self.rb_time = MiuixRadioButton("时间(T):")
        self.rb_time.setChecked(True)
        self.ed_time = QLineEdit("0:00:00.00")
        self.ed_time.setAlignment(Qt.AlignCenter)
        self.ed_time.setFixedHeight(30)
        self.ed_time.setStyleSheet(
            "QLineEdit { background:#F5F6F8; border:1px solid #E5E8F0;"
            " border-radius:10px; font-family:Consolas; font-size:12.5px;"
            " color:#1E2430; padding:0 8px; }"
            "QLineEdit:focus { background:#FFFFFF; border-color:#C7D9FF; }"
            "QLineEdit:disabled { color:#A6ACB8; }")
        self._mode_group.addButton(self.rb_time, 0)
        row_t.addWidget(self.rb_time)
        row_t.addWidget(self.ed_time, 1)
        mode_lay.addLayout(row_t)

        row_f = QHBoxLayout()
        row_f.setSpacing(8)
        self.rb_frames = MiuixRadioButton("帧数(F):")
        self.sp_frames = MiuixSpinBox()
        self.sp_frames.setRange(0, 999999)
        self.sp_frames.setValue(0)
        self.sp_frames.setEnabled(False)
        self._mode_group.addButton(self.rb_frames, 1)
        row_f.addWidget(self.rb_frames)
        row_f.addWidget(self.sp_frames, 1)
        mode_lay.addLayout(row_f)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(14)
        self._dir_group = QButtonGroup(self)
        self.rb_forward = MiuixRadioButton("延后(W)")
        self.rb_backward = MiuixRadioButton("提前(B)")
        self.rb_forward.setChecked(True)
        self._dir_group.addButton(self.rb_forward, 0)
        self._dir_group.addButton(self.rb_backward, 1)
        dir_row.addWidget(self.rb_forward)
        dir_row.addWidget(self.rb_backward)
        dir_row.addStretch(1)
        mode_lay.addLayout(dir_row)
        left.addWidget(mode_box)

        affect_box = QGroupBox("应用于")
        affect_lay = QVBoxLayout(affect_box)
        affect_lay.setSpacing(6)
        self._affect_group = QButtonGroup(self)
        self.rb_all = MiuixRadioButton("所有行(A)")
        self.rb_selected = MiuixRadioButton("所选行(R)")
        self.rb_following = MiuixRadioButton("所选行及其后续(O)")
        self.rb_selected.setChecked(True)
        for idx, rb in enumerate((self.rb_all, self.rb_selected, self.rb_following)):
            self._affect_group.addButton(rb, idx)
            affect_lay.addWidget(rb)
        left.addWidget(affect_box)

        times_box = QGroupBox("时间")
        times_lay = QVBoxLayout(times_box)
        times_lay.setSpacing(6)
        self._times_group = QButtonGroup(self)
        self.rb_both = MiuixRadioButton("开始和结束时间(N)")
        self.rb_start = MiuixRadioButton("仅开始时间(S)")
        self.rb_end = MiuixRadioButton("仅结束时间(E)")
        self.rb_both.setChecked(True)
        for idx, rb in enumerate((self.rb_both, self.rb_start, self.rb_end)):
            self._times_group.addButton(rb, idx)
            times_lay.addWidget(rb)
        left.addWidget(times_box)

        cols.addLayout(left, 5)

        # ---------------- 右列：从历史加载 + 清除
        hist_box = QGroupBox("从历史加载")
        hist_lay = QVBoxLayout(hist_box)
        hist_lay.setSpacing(8)
        self.history_list = QListWidget()
        self.history_list.setMinimumWidth(320)
        self.history_list.setMinimumHeight(250)
        self.history_list.itemClicked.connect(self._on_history_clicked)
        self.history_list.itemDoubleClicked.connect(self._on_history_double_clicked)
        hist_lay.addWidget(self.history_list, 1)
        self.btn_clear = button("清除(C)", "Secondary")
        self.btn_clear.setFixedHeight(32)
        self.btn_clear.clicked.connect(self._clear_history)
        hist_lay.addWidget(self.btn_clear)
        cols.addWidget(hist_box, 6)

        self.body.addLayout(cols)

        self.rb_time.toggled.connect(self._sync_mode_enabled)
        self.rb_frames.toggled.connect(self._sync_mode_enabled)

        self.err_label = QLabel("")
        self.err_label.setStyleSheet("color:#EF555B; font-size:11.5px;")
        self.err_label.hide()
        self.body.addWidget(self.err_label)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        btn_cancel = button("取消", "Secondary")
        btn_ok = button("确认", "Primary")
        btn_cancel.clicked.connect(self.reject)
        btn_ok.clicked.connect(self._on_accept)
        btn_ok.setDefault(True)
        footer.addWidget(btn_cancel)
        footer.addWidget(btn_ok)
        self.body.addLayout(footer)

    def _sync_mode_enabled(self) -> None:
        is_time = self.rb_time.isChecked()
        self.ed_time.setEnabled(is_time)
        self.sp_frames.setEnabled(not is_time)

    def _load_history(self) -> None:
        self.history_list.clear()
        items = settings.load_shift_times_history()
        for entry in items:
            it = QListWidgetItem(entry["label"])
            it.setData(Qt.UserRole, entry)
            self.history_list.addItem(it)
        self.btn_clear.setEnabled(bool(items))

    def _clear_history(self) -> None:
        settings.clear_shift_times_history()
        self._load_history()

    def _apply_entry(self, entry: dict) -> None:
        mode = entry.get("mode", "time")
        if mode == "frames":
            self.rb_frames.setChecked(True)
            self.sp_frames.setValue(max(0, int(entry.get("frames", 0))))
        else:
            self.rb_time.setChecked(True)
            self.ed_time.setText(format_time(max(0, int(entry.get("ms", 0)))))
        if entry.get("direction") == "backward":
            self.rb_backward.setChecked(True)
        else:
            self.rb_forward.setChecked(True)
        affect = entry.get("affect", "selected")
        if affect == "all":
            self.rb_all.setChecked(True)
        elif affect == "following":
            self.rb_following.setChecked(True)
        else:
            self.rb_selected.setChecked(True)
        times_mode = entry.get("times", "both")
        if times_mode == "start":
            self.rb_start.setChecked(True)
        elif times_mode == "end":
            self.rb_end.setChecked(True)
        else:
            self.rb_both.setChecked(True)
        self._sync_mode_enabled()

    def _on_history_clicked(self, item: QListWidgetItem) -> None:
        entry = item.data(Qt.UserRole)
        if isinstance(entry, dict):
            self._apply_entry(entry)

    def _on_history_double_clicked(self, item: QListWidgetItem) -> None:
        self._on_history_clicked(item)
        self._on_accept()

    def current_params(self) -> dict:
        mode = "frames" if self.rb_frames.isChecked() else "time"
        direction = "backward" if self.rb_backward.isChecked() else "forward"
        affect = ("all" if self.rb_all.isChecked()
                  else ("following" if self.rb_following.isChecked() else "selected"))
        times_mode = ("start" if self.rb_start.isChecked()
                      else ("end" if self.rb_end.isChecked() else "both"))
        time_text = self.ed_time.text().strip() or "0:00:00.00"
        ms_mag = max(0, int(parse_time(time_text))) if mode == "time" else 0
        frames = int(self.sp_frames.value())
        delta_ms = compute_shift_ms(mode, time_text, frames, direction, self._fps)
        return {
            "mode": mode,
            "ms": ms_mag,
            "frames": frames,
            "direction": direction,
            "affect": affect,
            "times": times_mode,
            "delta_ms": delta_ms,
            "fps": self._fps,
        }

    def _on_accept(self) -> None:
        try:
            params = self.current_params()
        except ValueError:
            self.err_label.setText("时间格式应为 H:MM:SS.cc（例如 0:00:00.85）")
            self.err_label.show()
            self.ed_time.setFocus()
            return
        self.err_label.hide()
        label = format_history_label(
            self._track_name, params["mode"], params["ms"], params["frames"],
            params["direction"], params["affect"], params["times"],
            self._selected_rows,
        )
        entry = {
            "label": label,
            "mode": params["mode"],
            "ms": params["ms"],
            "frames": params["frames"],
            "direction": params["direction"],
            "affect": params["affect"],
            "times": params["times"],
            "fps": params["fps"],
        }
        settings.add_shift_times_history(entry)
        self._result_params = params
        self.accept()

    def result_params(self) -> dict | None:
        return self._result_params

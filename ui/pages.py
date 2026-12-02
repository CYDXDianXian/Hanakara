"""五个阶段的页面。"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea,
    QVBoxLayout, QWidget,
)

from .theme import C
from .widgets import Card, Chip, IssueRow, Segmented, button


def _title(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("H1")
    return lab


def _desc(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("Desc")
    lab.setWordWrap(True)
    return lab


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.deleteLater()


class EditPage(QWidget):
    edited = Signal(str)
    sampleRequested = Signal()

    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        head = QVBoxLayout()
        head.setSpacing(4)
        head.addWidget(_title("① 编辑"))
        head.addWidget(_desc("导入 LRC 或粘贴纯文本。行数在这里定型：之后每个阶段都必须保持同样多行，空行也占一行。"))
        root.addLayout(head)

        card = Card("歌词")
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_import = button("导入文件", "Secondary")
        self.btn_sample = button("载入示例", "Ghost")
        self.chip_state = Chip("等待输入", "normal")
        bar.addWidget(self.btn_import)
        bar.addWidget(self.btn_sample)
        bar.addStretch(1)
        bar.addWidget(self.chip_state)
        card.v.addLayout(bar)

        self.editor = QPlainTextEdit()
        self.editor.setObjectName("Editor")
        self.editor.setPlaceholderText("在这里粘贴歌词，或点「导入文件」…")
        self.editor.setMinimumHeight(230)
        self.editor.setTabChangesFocus(False)
        card.v.addWidget(self.editor, 1)

        self.stats_row = QHBoxLayout()
        self.stats_row.setSpacing(8)
        self.chip_total = Chip("总行 0")
        self.chip_empty = Chip("空行 0")
        self.chip_eff = Chip("有效行 0 · 冻结", "strong")
        self.chip_time = Chip("带时间 0")
        for c in (self.chip_total, self.chip_empty, self.chip_eff, self.chip_time):
            self.stats_row.addWidget(c)
        self.stats_row.addStretch(1)
        card.v.addLayout(self.stats_row)
        root.addWidget(card, 3)

        guard = Card("契约守卫", "只做客观判定：头标签、时间戳位置、括号配对、注音语法、超长行、中日混排。")
        self.issues_host = QWidget()
        self.issues_lay = QVBoxLayout(self.issues_host)
        self.issues_lay.setContentsMargins(0, 0, 6, 0)
        self.issues_lay.setSpacing(6)
        self.issues_lay.addStretch(1)
        guard.v.addWidget(self.issues_host)
        root.addWidget(guard, 2)

        self.editor.textChanged.connect(lambda: self.edited.emit(self.editor.toPlainText()))
        self.btn_sample.clicked.connect(self.sampleRequested.emit)
        self.btn_import.clicked.connect(self._import)
        self.set_stats({}, [])

    # ------------------------------------------------------------ 外部
    def set_text(self, text: str) -> None:
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)

    def text(self) -> str:
        return self.editor.toPlainText()

    def set_stats(self, stats: dict, issues: list) -> None:
        errors = sum(1 for i in issues if i.get("level") == "error")
        self.chip_state.setText(f"{errors} 个错误" if errors else "契约通过")
        self.chip_state.set_variant("bad" if errors else "ok")
        self.chip_total.setText(f"总行 {stats.get('total', 0)}")
        self.chip_empty.setText(f"空行 {stats.get('empty', 0)}")
        self.chip_eff.setText(f"有效行 {stats.get('effective', 0)} · 冻结")
        self.chip_time.setText(f"带时间 {stats.get('with_time', 0)}")
        self._fill_issues(issues)

    def _fill_issues(self, issues: list) -> None:
        _clear(self.issues_lay)
        if not issues:
            empty = QLabel("没有问题。可以进入下一步。")
            empty.setStyleSheet(f"color:{C['sub']}; padding:10px 4px;")
            self.issues_lay.addWidget(empty)
        else:
            for it in issues[:120]:
                self.issues_lay.addWidget(
                    IssueRow(it.get("line", 0), it.get("level", "info"),
                             it.get("code", ""), it.get("msg", "")))
        self.issues_lay.addStretch(1)

    # ------------------------------------------------------------ 内部
    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入歌词", "", "歌词文件 (*.lrc *.txt);;所有文件 (*)")
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self.chip_state.setText(f"读取失败：{exc}")
            self.chip_state.set_variant("bad")
            return
        self.set_text(text)
        self.edited.emit(text)


class ReadingPage(QWidget):
    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(6)
        col.addWidget(_title("② 注音"))
        col.addWidget(_desc("输入 N 行，输出必须还是 N 行——一行对一行。"))
        head.addLayout(col, 1)
        head.addWidget(Chip("规划中", "purple"), 0, Qt.AlignTop)
        root.addLayout(head)

        card = Card("实现顺序")
        steps = [
            ("1", "kuromoji 规则读音", "离线、确定性，覆盖大多数汉字词"),
            ("2", "送り仮名拆分", "降る → {降|ふ}る，括号外保留假名"),
            ("3", "存疑项外置", "人名 / 当て字 / 英文唱词，交 AI 或人工确认"),
            ("4", "反向校验", "去掉括号后必须与原文逐字相等，否则整行回退"),
        ]
        for num, name, hint in steps:
            row = QHBoxLayout()
            row.setSpacing(10)
            badge = QLabel(num)
            badge.setFixedSize(22, 22)
            badge.setAlignment(Qt.AlignCenter)
            badge.setStyleSheet(
                f"background:{C['accent_soft']}; color:{C['accent']};"
                "border-radius:11px; font-size:11px; font-weight:600;")
            row.addWidget(badge, 0, Qt.AlignTop)
            col2 = QVBoxLayout()
            col2.setSpacing(2)
            nm = QLabel(name)
            nm.setStyleSheet("font-size:13px; font-weight:600;")
            hint_l = QLabel(hint)
            hint_l.setStyleSheet(f"color:{C['sub']}; font-size:11.5px;")
            hint_l.setWordWrap(True)
            col2.addWidget(nm)
            col2.addWidget(hint_l)
            row.addLayout(col2, 1)
            card.v.addLayout(row)
        root.addWidget(card)

        sample = Card("目标格式")
        mono = QPlainTextEdit()
        mono.setObjectName("Mono")
        mono.setPlainText("{今|いま}、{雨|あめ}　{降|ふ}る、{止|や}む\n"
                          "{朝|あさ}、{夜|よる}　{手|て}を、{手|て}に")
        mono.setReadOnly(True)
        mono.setFixedHeight(76)
        sample.v.addWidget(mono)
        root.addWidget(sample)
        root.addStretch(1)


class StagePage(QWidget):
    runRequested = Signal(str)
    cancelRequested = Signal(str)
    modeChanged = Signal(str)
    openWorkRequested = Signal()

    def __init__(self, stage: str, run_text: str = "开始",
                 modes: list[str] | None = None):
        super().__init__()
        self.stage = stage
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        card = Card()
        if modes:
            self.seg = Segmented(modes, "auto")
            self.seg.changed.connect(self.modeChanged.emit)
            label = QLabel("对齐模式")
            label.setObjectName("FieldLabel")
            card.v.addWidget(label)
            card.v.addWidget(self.seg)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_run = button(run_text, "Primary")
        self.btn_cancel = button("取消", "Secondary")
        self.btn_cancel.hide()
        self.btn_open = button("打开产物目录", "Ghost")
        self.chip_status = Chip("未开始", "normal")
        row.addWidget(self.btn_run)
        row.addWidget(self.btn_cancel)
        row.addStretch(1)
        row.addWidget(self.chip_status)
        row.addWidget(self.btn_open)
        card.v.addLayout(row)

        self.bar = QWidget()
        from PySide6.QtWidgets import QProgressBar
        lay = QHBoxLayout(self.bar)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(10)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.msg = QLabel("待运行")
        self.msg.setStyleSheet(f"color:{C['sub']}; font-size:11.5px;")
        self.msg.setFixedWidth(180)
        lay.addWidget(self.progress, 1)
        lay.addWidget(self.msg)
        self.bar.hide()
        card.v.addWidget(self.bar)
        root.addWidget(card)

        out = Card("产物")
        self.mono = QPlainTextEdit()
        self.mono.setObjectName("Mono")
        self.mono.setReadOnly(True)
        self.mono.setPlaceholderText("还没有产物。")
        self.mono.setMinimumHeight(150)
        out.v.addWidget(self.mono)
        root.addWidget(out, 1)

        self.btn_run.clicked.connect(lambda: self.runRequested.emit(self.stage))
        self.btn_cancel.clicked.connect(lambda: self.cancelRequested.emit(self.stage))
        self.btn_open.clicked.connect(self.openWorkRequested.emit)
        self.set_status("pending")

    # ------------------------------------------------------------ 外部
    def set_status(self, status: str) -> None:
        text = {"pending": "未开始", "running": "运行中", "done": "完成",
                "draft": "草稿", "stale": "需重跑", "failed": "失败"}.get(status, status)
        variant = {"done": "ok", "running": "strong", "draft": "warn", "stale": "warn",
                   "failed": "bad"}.get(status, "normal")
        self.chip_status.setText(text)
        self.chip_status.set_variant(variant)

    def set_running(self, running: bool) -> None:
        self.btn_run.setEnabled(not running)
        self.btn_cancel.setVisible(running)
        self.bar.setVisible(running or self.progress.value() > 0)
        if not running:
            self.progress.setValue(0)

    def set_progress(self, value: int, msg: str) -> None:
        self.bar.show()
        self.progress.setValue(value)
        self.msg.setText(msg)

    def set_result(self, result: dict | None) -> None:
        if not result:
            self.mono.setPlainText("")
            return
        self.mono.setPlainText(json.dumps(result, ensure_ascii=False, indent=2))

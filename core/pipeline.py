"""流水线定义、工程模型与歌词校验。

设计约束：
  1. 行数在「编辑」阶段定型，之后所有阶段不得增删行；
  2. 空行保留为空行占位，用于分段；
  3. 头标签 / 署名行在导出时一次性剥离，不进歌词体。
"""
from __future__ import annotations

import copy
import re
import time

# ---------------------------------------------------------------- 阶段定义

STAGES = [
    {
        "id": "edit",
        "label": "① 导入歌词",
        "desc": "导入或粘贴歌词，单语/双语编辑；行数与空行在此定型",
        "impl": "real",
    },
    {
        "id": "reading",
        "label": "② 注音",
        "desc": "本地词表 / 在线 OpenAI 兼容 API 给汉字加注音",
        "impl": "real",
    },
    {
        "id": "autoalign",
        "label": "③ 自动打轴",
        "desc": "MiliKara 本地模型逐音对齐，先生成一版草稿时轴",
        "impl": "real",
    },
    {
        "id": "align",
        "label": "④ 编辑时轴",
        "desc": "在草稿上逐行校对时间轴：Aegisub 式波形 / 逐音 k",
        "impl": "real",
    },
    {
        "id": "sub",
        "label": "⑤ 应用模板",
        "desc": "选择 K1–K4 模板并生成 .ass",
        "impl": "mock",
    },
    {
        "id": "render",
        "label": "⑥ 压制导出",
        "desc": "ffmpeg 烧字幕 + NVEncC 编码，一次视频出「原唱 / 伴奏」两个 mkv",
        "impl": "real",
    },
]

STAGE_INDEX = {s["id"]: i for i, s in enumerate(STAGES)}


def stage_after(stage_id: str) -> list[str]:
    i = STAGE_INDEX[stage_id]
    return [s["id"] for s in STAGES[i + 1:]]


# ---------------------------------------------------------------- 工程模型

def new_project(title: str = "未命名", artist: str = "", album: str = "") -> dict:
    return {
        "schema": 2,
        "meta": {"title": title, "artist": artist, "album": album, "lang": "ja"},
        "lyrics": {"raw": "", "mode": "auto"},
        "source": {"video": None, "audio": None, "vocals": None},
        "stages": {s["id"]: {"status": "pending", "rev": 0, "at": None}
                   for s in STAGES},
        "artifacts": {},
        "updated": time.time(),
    }


def touch(project: dict) -> dict:
    project["updated"] = time.time()
    return project


def mark_stale(project: dict, from_stage: str) -> None:
    """上游变了，下游一律置 stale，不删产物；草稿也一并标记。"""
    for sid in stage_after(from_stage):
        st = project["stages"][sid]
        if st["status"] in ("done", "draft"):
            st["status"] = "stale"


def ensure_stages(project: dict) -> dict:
    """旧工程阶段表还是 5 步，补齐新阶段，避免读工程时 KeyError。"""
    stages = project.setdefault("stages", {})
    for st in STAGES:
        stages.setdefault(st["id"], {"status": "pending", "rev": 0, "at": None})
    # 老版本没有 autoalign 阶段：只要有自动打轴产物就认为它做完了
    artifacts = project.get("artifacts") or {}
    if stages["autoalign"]["status"] == "pending" and artifacts.get("autoalign"):
        stages["autoalign"] = {"status": "done", "rev": 0, "at": None}
    return project


# ---------------------------------------------------------------- 歌词校验

TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{2,3}))?\]")
HEADER_RE = re.compile(r"^\[(ti|ar|al|by|offset|length|re|ve)\s*:", re.I)
TITLE_TS_RE = re.compile(r"^\[00:00(?:[.:]00)?\]")
CREDIT_RE = re.compile(
    r"^\s*(作词|作詞|作曲|编曲|編曲|混音|母带|母帶|"
    r"lyrics?|composer|arranger|mixed\s*by)\s*[:：]", re.I)
RUBY_RE = re.compile(r"\{([^{}]*)\}")
KANA_RE = re.compile(r"^[\u3040-\u309F\u30A0-\u30FF\u30FC\u30FB]+$")
KANA_ANY_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF]")
# 只收「简体专用、日文不用」的字，避免把 来 / 国 / 云 这类共用字误判
SIMPLIFIED_ONLY = "这说时见东车马门长对开爱听话谁谢让过还进边变点电头买卖张纸书语"

MAX_LINE_CHARS = 30


def parse_line(raw: str) -> tuple[int | None, str]:
    """返回行时间 ms 或 None，以及去掉行首时间戳的正文。"""
    s = raw.strip()
    m = TS_RE.match(s)
    if not m:
        return None, s
    cs = (m.group(3) or "0").ljust(3, "0")[:3]
    t = int(m.group(1)) * 60000 + int(m.group(2)) * 1000 + int(cs)
    return t, s[m.end():].strip()


def is_non_lyric(s: str) -> bool:
    """头标签、标题行、署名行：导出时剥离，不参与对齐。"""
    if HEADER_RE.match(s):
        return True
    if TITLE_TS_RE.match(s) and " - " in s:
        return True
    return bool(CREDIT_RE.match(s))


def effective_lines(text: str) -> list[dict]:
    """所有阶段共用的「有效行」定义，保证行数口径一致。"""
    out = []
    for i, raw in enumerate(text.split("\n")):
        s = raw.strip()
        if not s or is_non_lyric(s):
            continue
        t, body = parse_line(s)
        if body:
            out.append({"line": i + 1, "t": t, "text": body})
    return out


def validate_lyrics(text: str) -> dict:
    """契约守卫：只做客观可判的检查，不猜语义。"""
    lines = text.split("\n")
    issues: list[dict] = []
    stats = {
        "total": len(lines), "empty": 0, "header": 0,
        "effective": 0, "with_time": 0, "max_chars": 0,
        "has_ruby": False, "frozen": 0,
    }

    def add(idx, level, code, msg):
        issues.append({"line": idx + 1, "level": level, "code": code, "msg": msg})

    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s:
            stats["empty"] += 1
            continue
        if is_non_lyric(s):
            stats["header"] += 1
            add(i, "info", "credit" if CREDIT_RE.match(s) else "header",
                "头标签 / 标题行 / 署名行，导出时剥离")
            continue

        t, body = parse_line(s)
        if not body:
            stats["header"] += 1
            add(i, "info", "ts_only", "只有时间戳、没有正文，视为结构行")
            continue

        stats["effective"] += 1
        if t is not None:
            stats["with_time"] += 1
        if TS_RE.search(body):
            add(i, "error", "ts_mid", "时间戳出现在行中间，会被当成正文")

        # 括号配对，只查会与注音语法冲突的三种
        for l, r in (("{", "}"), ("[", "]"), ("（", "）")):
            if body.count(l) != body.count(r):
                add(i, "error", "bracket", f"括号 {l}{r} 不配对")

        # 注音语法：{汉字|かな}
        for m in RUBY_RE.finditer(body):
            inner = m.group(1)
            stats["has_ruby"] = True
            if inner.count("|") != 1:
                add(i, "error", "ruby_pipe", f"注音 {{{inner}}} 必须恰好一个竖线")
                continue
            base, ruby = inner.split("|")
            if not base:
                add(i, "error", "ruby_empty", "注音左侧为空")
            if not KANA_RE.match(ruby):
                add(i, "warn", "ruby_not_kana", f"读音「{ruby}」不是纯假名")

        n = len(body)
        stats["max_chars"] = max(stats["max_chars"], n)
        if n > MAX_LINE_CHARS:
            add(i, "warn", "long", f"这一行 {n} 字，超过 {MAX_LINE_CHARS}，建议拆行")

        # 中日混排：假名 + 简体专用字。宁可漏报，也不误报正常日文汉字。
        if KANA_ANY_RE.search(body) and any(ch in SIMPLIFIED_ONLY for ch in body):
            add(i, "warn", "mixed_lang", "疑似中日混排，FA-Kara 会整行失败")

    stats["frozen"] = stats["effective"]
    errors = sum(1 for x in issues if x["level"] == "error")
    return {"stats": stats, "issues": issues, "ok": errors == 0, "errors": errors}


def project_summary(project: dict) -> dict:
    v = validate_lyrics(project["lyrics"]["raw"])
    return {
        "stages": [
            {**s, **project["stages"][s["id"]]} for s in STAGES
        ],
        "stats": v["stats"],
        "issues": v["issues"],
    }

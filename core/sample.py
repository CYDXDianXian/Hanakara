"""示例歌词：优先读工作区的注音稿，打包后退回内置样本。"""
from __future__ import annotations

import re
from pathlib import Path

RUBY_STRIP = re.compile(r"\{([^{}|]*)\|[^{}]*\}")

FALLBACK = """{今|いま}、{雨|あめ}　{降|ふ}る、{止|や}む
{朝|あさ}、{夜|よる}　{手|て}を、{手|て}に
{君|きみ}に{届|とど}け
{今|いま}、{雨|あめ}　{降|ふ}る、{止|や}む
{朝|あさ}、{夜|よる}　{手|て}を、{手|て}に
{愛|あい}している、と"""

CANDIDATES = [
    ("歌詞_フリガナ付き_雨.txt", "雨"),
    ("歌詞_フリガナ付き_DA-LI-LA.txt", "DA-LI-LA"),
    ("歌詞_フリガナ付き_Last-resort.txt", "Last resort"),
]


def _sources():
    """打包后优先用随包的示例，开发时优先读工作区原稿。"""
    here = Path(__file__).resolve()
    bundled = here.parents[1] / "resources" / "sample_ja.txt"
    if bundled.is_file():
        yield bundled, "雨"
    root = here.parents[2]
    for name, title in CANDIDATES:
        yield root / name, title


def build_sample() -> dict:
    text, title = FALLBACK, "示例"
    for path, t in _sources():
        if path.is_file():
            text, title = path.read_text(encoding="utf-8"), t
            break

    body = [RUBY_STRIP.sub(r"\1", line).strip() for line in text.splitlines()]
    body = [line for line in body if line]
    out = [f"[ti:{title}]", "[ar:示例]", f"[00:00.00]{title} - 示例"]
    for i, line in enumerate(body):
        sec = i * 4
        out.append(f"[{sec // 60:02d}:{sec % 60:02d}.00]{line}")
    return {"title": title, "text": "\n".join(out)}

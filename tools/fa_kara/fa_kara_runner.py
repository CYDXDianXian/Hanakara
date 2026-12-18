"""Workbench 的 FA-Kara 适配器（不是 FA-Kara 上游文件）。

调用 FA-Kara 的对齐流程（歌词注音解析 -> 非静音检测 -> MMS_FA 对齐 ->
尾音修正），把逐音节时间写成 JSON 给 ③ 自动打轴页面转换。

上游项目：https://github.com/moriwx/FA-Kara （MIT License）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time


def _parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fa-dir", required=True, help="FA-Kara 源码目录")
    ap.add_argument("--audio", required=True, help="纯人声 wav")
    ap.add_argument("--text", required=True, help="注音歌词 txt")
    ap.add_argument("--out", required=True, help="输出 result.json")
    ap.add_argument("--numba-cache", default="", help="numba 缓存目录")
    ap.add_argument("--lang", default="auto")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--sokuon-split", type=int, default=0)
    ap.add_argument("--hatsuon-split", type=int, default=1)
    ap.add_argument("--no-gpu", action="store_true")
    return ap.parse_args()


def main() -> int:
    args = _parse_args()
    # 必须在 import librosa / utils_audio 之前设置，否则 numba 会尝试写用户
    # 缓存目录；在受限沙箱里这个写入可能卡住。
    if args.numba_cache:
        os.makedirs(args.numba_cache, exist_ok=True)
        os.environ["NUMBA_CACHE_DIR"] = args.numba_cache
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

    fa_dir = os.path.abspath(args.fa_dir)
    sys.path.insert(0, fa_dir)
    started = time.monotonic()

    def log(pct: int, msg: str) -> None:
        print(f"[{pct}%] {msg}", flush=True)

    def step() -> float:
        return round(time.monotonic() - started, 2)

    log(2, "加载 FA-Kara 模块")
    import haruraw2norm as hn
    from utils_basic import non_silent_head_adjust, parse_time_to_hundredths
    from utils_audio import (func_tail_correct_v250615, non_silent_recog,
                             time_stretch_audio)

    log(8, "解析注音歌词")
    result_list: list[dict] = []
    with open(args.text, "r", encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue
            result_list.extend(hn.process_haruhi_line(
                line, args.lang, bool(args.sokuon_split),
                bool(args.hatsuon_split)))
    if not result_list:
        raise RuntimeError("FA-Kara 没有解析出任何歌词音节")
    if result_list[-1].get("orig") != "\n":
        result_list.append({"orig": "\n", "type": 0, "pron": ""})

    alignment_tokens: list[str] = []
    token_to_index: dict[int, int] = {}
    for index, item in enumerate(result_list):
        if item.get("pron"):
            token_to_index[len(alignment_tokens)] = index
            alignment_tokens.append(item["pron"])
    if not alignment_tokens:
        raise RuntimeError("歌词里没有可对齐的读音：需要 ② 注音结果")
    log(15, f"歌词 {len(alignment_tokens)} 个音节")

    log(20, "读取纯人声音频")
    import soundfile as sf
    data, sr = sf.read(args.audio, dtype="float32", always_2d=True,
                       frames=-1)
    audio = data.mean(axis=1)
    del data

    log(28, "检测非静音区间")
    non_silent_ranges = non_silent_recog(audio, sr, 0.8, 10, 0.1)

    log(38, "加载 MMS_FA 模型并对齐")
    aligned_audio = (time_stretch_audio(audio, args.speed, verbose=False)
                     if args.speed != 1.0 else audio)
    from align import align_audio_with_text
    alignment_results = align_audio_with_text(
        aligned_audio, alignment_tokens, non_silent_ranges, sr, args.speed,
        use_gpu=not args.no_gpu)
    del aligned_audio
    if not alignment_results:
        raise RuntimeError("FA-Kara 对齐没有返回结果（模型加载失败？）")

    log(82, "回填音节时间")
    for index, result in enumerate(alignment_results):
        original = token_to_index.get(index)
        if original is None:
            continue
        if result.get("start") not in (None, "[error]"):
            result_list[original]["start"] = result["start"]
        if result.get("end") not in (None, "[error]"):
            result_list[original]["end"] = result["end"]

    log(88, "修正乐句首尾时间")
    result_list = non_silent_head_adjust(result_list, non_silent_ranges)
    result_list = func_tail_correct_v250615(
        result_list, audio, sr, 10, 0.1)

    log(94, "整理对齐结果")
    lines: list[list[dict]] = []
    current: list[dict] = []
    for item in result_list:
        current.append(item)
        if item.get("type") == 0 and item.get("orig") == "\n":
            lines.append(current)
            current = []
    if current:
        lines.append(current)

    def to_ms(value) -> int | None:
        if not isinstance(value, str) or not value.startswith("["):
            return None
        try:
            return parse_time_to_hundredths(value) * 10
        except Exception:
            return None

    out_lines: list[dict] = []
    for items in lines:
        rows = []
        for item in items:
            orig = str(item.get("orig") or "")
            if item.get("type") == 0 and orig == "\n":
                continue
            rows.append({
                "orig": orig,
                "type": int(item.get("type") or 0),
                "ruby": str(item.get("ruby") or ""),
                "pron": str(item.get("pron") or ""),
                "start_ms": to_ms(item.get("start")),
                "end_ms": to_ms(item.get("end")),
            })
        starts = [row["start_ms"] for row in rows
                  if row["start_ms"] is not None]
        ends = [row["end_ms"] for row in rows
                if row["end_ms"] is not None]
        # 换行 item 的 start 是 FA-Kara 给这一行的收尾时间。
        newline_starts = [to_ms(item.get("start")) for item in items
                          if item.get("type") == 0
                          and item.get("orig") == "\n"]
        newline_starts = [v for v in newline_starts if v is not None]
        if not rows or not starts:
            out_lines.append({"items": rows, "start_ms": None, "end_ms": None})
            continue
        end_ms = max(ends + newline_starts) if (ends or newline_starts) else None
        out_lines.append({"items": rows, "start_ms": min(starts),
                          "end_ms": end_ms})

    payload = {
        "engine": "FA-Kara",
        "version": "MMS_FA",
        "sr": int(sr),
        "elapsed_s": step(),
        "lines": out_lines,
    }
    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False)
    log(100, "完成")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"FA-Kara 适配器失败：{exc}", file=sys.stderr, flush=True)
        raise

"""把一段音频分离出伴奏（由 MiliKara 运行时里的 Python 执行，不要用系统 Python）。

由工作台以子进程方式调用：
    <MiliKara>/python/python.exe tools/separate_stems.py \
        --input mix.wav --out instrumental.flac \
        --model-dir <MiliKara>/models/separation \
        --model model_mel_band_roformer_ep_3005_sdr_11.4360.ckpt

只保留伴奏分轨：人声分轨写出来后直接删除。进度由 audio-separator 的 tqdm
输出到 stderr，工作台解析其中的百分比；最后一行输出 @@RESULT@@ {json}。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
import time

import numpy as np
import soundfile as sf

from audio_separator.separator import Separator


def _find_stem(files: list[str], needle: str) -> str | None:
    for name in files:
        if needle in os.path.basename(name).lower():
            return name
    return None


def _match_length(x, data, sr: int, xsr: int):
    """把分轨对齐到原音频的采样率/声道数/长度。"""
    if int(xsr) != int(sr):
        raise RuntimeError(f"分轨采样率 {xsr} != 原音频 {sr}")
    x = np.asarray(x, dtype=np.float32)
    n = data.shape[0]
    if x.shape[1] == 1 and data.shape[1] == 2:
        x = np.repeat(x, 2, axis=1)
    if x.shape[1] != data.shape[1]:
        x = np.repeat(x[:, :1], data.shape[1], axis=1)
    if x.shape[0] < n:
        x = np.pad(x, [(0, n - x.shape[0]), (0, 0)])
    elif x.shape[0] > n:
        x = x[:n]
    return x


def _write_flac(src: str, out_path: str, data, sr: int) -> None:
    x, xsr = sf.read(src, always_2d=True)
    x = _match_length(x, data, int(sr), int(xsr))
    out = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    tmp_out = out + ".part"
    sf.write(tmp_out, x, int(sr), subtype="PCM_24", format="FLAC")
    os.replace(tmp_out, out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--vocals-out", default=None,
                    help="同时保留人声分轨（③ 自动打轴用）")
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--tmp", default=None)
    args = ap.parse_args()

    started = time.time()
    tmp = args.tmp or tempfile.mkdtemp(prefix="kara-sep-")
    os.makedirs(tmp, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)

    data, sr = sf.read(args.input, always_2d=True)
    n = data.shape[0]
    print(f"[  0.0%] 载入分离模型 {args.model}", flush=True)

    sep = Separator(model_file_dir=args.model_dir, output_dir=tmp,
                    output_format="WAV", sample_rate=int(sr),
                    log_level=logging.ERROR)
    sep.load_model(model_filename=args.model)
    print("[  0.0%] 分离中", flush=True)
    files = sep.separate(args.input)

    inst = _find_stem(files, "(instrumental)") or _find_stem(files, "instrumental")
    if not inst:
        raise RuntimeError("分离器没有输出伴奏分轨：" + ", ".join(os.path.basename(f) for f in files))
    inst_src = inst if os.path.isabs(inst) else os.path.join(tmp, os.path.basename(inst))
    _write_flac(inst_src, args.out, data, int(sr))

    vocals_out = None
    if args.vocals_out:
        voc = _find_stem(files, "(vocals)") or _find_stem(files, "vocals")
        if not voc:
            raise RuntimeError("分离器没有输出人声分轨：" +
                               ", ".join(os.path.basename(f) for f in files))
        voc_src = voc if os.path.isabs(voc) else os.path.join(tmp, os.path.basename(voc))
        _write_flac(voc_src, args.vocals_out, data, int(sr))
        vocals_out = os.path.abspath(args.vocals_out)

    # 清掉 aria 分轨源文件与临时目录；--out / --vocals-out 的两条成品保留
    for name in files:
        p = name if os.path.isabs(name) else os.path.join(tmp, os.path.basename(name))
        try:
            os.remove(p)
        except OSError:
            pass
    if args.tmp is None:
        shutil.rmtree(tmp, ignore_errors=True)

    result = {"instrumental": os.path.abspath(args.out), "samples": int(n),
              "sample_rate": int(sr),
              "elapsed_s": round(time.time() - started, 1),
              "model": args.model, "size": os.path.getsize(args.out)}
    if vocals_out:
        result["vocals"] = vocals_out
        result["vocals_size"] = os.path.getsize(vocals_out)
    print("@@" + "RESULT@@" + json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print("@@ERROR@@" + str(exc).replace("\n", " ")[:500], flush=True)
        raise SystemExit(1)

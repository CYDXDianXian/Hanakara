"""③ 自动打轴 · FA-Kara 引擎适配。

FA-Kara 是纯 Python 的对齐工具，使用 MMS_FA 模型，依赖外部 Python 环境里的
torch / torchaudio / janome / nltk / pyphen / pykakasi / pypinyin / librosa / soundfile。
这里负责：
  1. 找到内置的 FA-Kara 源码目录 + 一个可用的 Python；
  2. 把 ② 注音结果喂给 fa_kara_runner.py，拿回逐音节时间 JSON；
  3. 复用 MiliKara 的 units 映射逻辑，转成工作台 ③ artifact。

FA-Kara: https://github.com/moriwx/FA-Kara，MIT License
"""
from __future__ import annotations

import codecs
import copy
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import alignment as A
from . import assfile, mili, settings, singers, storage

ENGINE_NAME = "FA-Kara"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
PROGRESS_RE = re.compile(r"^\[\s*([0-9.]+)%\]\s*(.*)$")
_MODULES = ("torch", "torchaudio", "janome", "nltk", "pykakasi",
            "pyphen", "pypinyin", "librosa", "soundfile")


class FaKaraError(RuntimeError):
    """FA-Kara 运行时缺失 / 命令失败等可读错误。"""


class Cancelled(RuntimeError):
    """用户取消。"""


# ---------------------------------------------------------------- 运行时定位
def tool_dir() -> Path:
    return storage.program_dir() / "tools" / "fa_kara"


def _valid_dir(path: Path) -> bool:
    if not path.is_dir():
        return False
    return all((path / name).is_file() for name in
               ("fa_kara_runner.py", "align.py", "haruraw2norm.py",
                "utils_audio.py", "utils_basic.py"))


def _dir_candidates(explicit: str | Path | None = None) -> list[Path]:
    out: list[Path] = []

    def add(value) -> None:
        if value:
            out.append(Path(value).expanduser())

    add(explicit)
    add(os.environ.get("KARA_FA_KARA"))
    add(settings.load().get("fa_kara_dir"))
    add(tool_dir())
    add(storage.program_dir() / "FA-Kara")
    add(storage.program_dir().parent / "FA-Kara")
    return out


def detect_dir(explicit: str | Path | None = None) -> Path | None:
    for path in _dir_candidates(explicit):
        try:
            if _valid_dir(path):
                return path.resolve()
        except OSError:
            continue
    return None


def _decode_cmd_out(raw: bytes) -> str:
    encs = ["utf-8"]
    if os.name == "nt":
        encs.extend(["mbcs", "gb18030"])
    else:
        encs.append("gb18030")
    for enc in encs:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _python_candidates(explicit: str | Path | None = None) -> list[Path]:
    out: list[Path] = []

    def add(value) -> None:
        if value:
            path = Path(value).expanduser()
            if path.is_file():
                out.append(path)

    add(explicit)
    add(os.environ.get("KARA_FA_PYTHON"))
    add(settings.load().get("fa_kara_python"))
    if not getattr(sys, "frozen", False):
        add(sys.executable)
    # py 启动器登记的解释器，用户机器上常见
    try:
        proc = subprocess.run(
            ["py", "-0p"], capture_output=True, timeout=8,
            creationflags=CREATE_NO_WINDOW)
        if proc.returncode == 0:
            text = _decode_cmd_out(proc.stdout or b"")
            for match in re.finditer(r"([A-Za-z]:\\[^\r\n]*?python\.exe)",
                                     text, re.IGNORECASE):
                add(match.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc = subprocess.run(
            ["where", "python"], capture_output=True, timeout=8,
            creationflags=CREATE_NO_WINDOW)
        if proc.returncode == 0:
            for line in _decode_cmd_out(proc.stdout or b"").splitlines():
                add(line.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    # 常见安装位置
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for pattern in ("Programs/Python/Python3*/python.exe",
                        "Programs/Python/Python3*/python3.exe"):
            out.extend(Path(local).glob(pattern))
    for base in (os.environ.get("ProgramFiles"),
                 os.environ.get("ProgramFiles(x86)")):
        if base:
            out.extend(Path(base).glob("Python3*/python.exe"))
    # 去重、保持顺序
    seen: set[str] = set()
    unique: list[Path] = []
    for path in out:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def _probe_python(python: Path) -> dict | None:
    script = (
        "import importlib.util, json, sys\n"
        f"mods={list(_MODULES)!r}\n"
        "missing=[]\n"
        "for m in mods:\n"
        "    try:\n"
        "        if importlib.util.find_spec(m) is None: missing.append(m)\n"
        "    except Exception: missing.append(m)\n"
        "print(json.dumps({'version':'%d.%d.%d' % sys.version_info[:3],"
        "'missing':missing}))")
    env = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
        env.pop(key, None)
    try:
        proc = subprocess.run(
            [str(python), "-c", script], capture_output=True, timeout=25,
            creationflags=CREATE_NO_WINDOW, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace").strip())
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    data["python"] = str(python)
    return data


def detect_python(explicit: str | Path | None = None) -> tuple[Path | None, dict]:
    """返回 (python.exe, 探测信息)。优先选依赖齐全的；否则返回第一个可用解释器。"""
    first: tuple[Path, dict] | None = None
    for path in _python_candidates(explicit):
        info = _probe_python(path)
        if info is None:
            continue
        if first is None:
            first = (path, info)
        if not info.get("missing"):
            return path, info
    return first if first else (None, {})


def probe_python(path: str | Path) -> dict | None:
    """探测指定 python.exe，供「选择 Python」按钮校验用。"""
    try:
        return _probe_python(Path(path))
    except OSError:
        return None


def _model_path() -> Path | None:
    candidate = (settings.load().get("fa_kara_model")
                 or os.environ.get("KARA_FA_MODEL") or "")
    if candidate:
        path = Path(candidate).expanduser()
        if path.is_dir():
            path = path / "model.pt"
        if path.is_file():
            return path
    torch_home = os.environ.get("TORCH_HOME")
    if torch_home:
        path = Path(torch_home) / "hub" / "checkpoints" / "model.pt"
        if path.is_file():
            return path
    try:
        path = Path.home() / ".cache" / "torch" / "hub" / "checkpoints" / "model.pt"
        if path.is_file():
            return path
    except OSError:
        pass
    return None


def detect_runtime(explicit_dir: str | Path | None = None,
                   explicit_python: str | Path | None = None) -> tuple[Path | None, Path | None]:
    """返回 (FA-Kara 源码目录, Python 解释器)。"""
    directory = detect_dir(explicit_dir)
    python, _info = detect_python(explicit_python)
    return directory, python


def runtime_info(directory: Path | None = None,
                 python: Path | None = None) -> dict:
    info = {"ok": False, "engine": "fa_kara", "path": "", "python": "",
            "python_version": "", "version": "MMS_FA", "model": "",
            "model_ready": False, "missing": [], "error": "",
            "warning": ""}
    directory = Path(directory) if directory else detect_dir()
    probe_ok = bool(python)
    if python is None:
        python, probe = detect_python()
        probe_ok = bool(python and probe)
    else:
        probe = _probe_python(Path(python))
        probe_ok = probe is not None
        probe = probe or {}
    if directory:
        info["path"] = str(directory)
    if python:
        info["python"] = str(python)
    info["python_version"] = str(probe.get("version") or "")
    missing = [str(m) for m in (probe.get("missing") or [])]
    info["missing"] = missing
    model = _model_path()
    if model:
        info["model"] = str(model)
        info["model_ready"] = True
    if not directory:
        info["error"] = "找不到内置 FA-Kara 代码目录：tools\\fa_kara"
    elif not _valid_dir(directory):
        info["error"] = f"FA-Kara 代码目录不完整：{directory}"
    elif not python:
        info["error"] = ("未找到可用的 Python：FA-Kara 需要外部 Python 环境，"
                         "点「选择 Python」指到 python.exe")
    elif not probe_ok:
        info["error"] = "这个 Python 无法执行：路径失效或权限不足"
    elif missing:
        info["error"] = ("这个 Python 缺少 FA-Kara 依赖：" + "、".join(missing)
                         + "；需要 torch/torchaudio/janome/nltk/pyphen/"
                           "pykakasi/pypinyin/librosa/soundfile")
    else:
        info["ok"] = True
        if not info["model_ready"]:
            info["warning"] = "首次运行会自动下载 MMS_FA 模型，约 1.2GB"
    return info


# ---------------------------------------------------------------- 输入准备
def _feed_text(lines: list[dict]) -> str:
    rows: list[str] = []
    for line in lines:
        raw = str(line.get("raw") or "").strip()
        if raw:
            rows.append(raw)
    return "\n".join(rows) + "\n"


def _has_unannotated_kanji(lines: list[dict]) -> bool:
    for line in lines:
        plain = str(line.get("plain") or "")
        if "{" in str(line.get("raw") or ""):
            # 至少有注音：未注音的汉字仍可能混在正文里，逐字检查正文缺少注音
            annotated = str(line.get("raw") or "")
            # 去掉 {...} 后剩下的正文汉字就是没有振假名的
            stripped = re.sub(r"\{[^{}]*\}", "", annotated)
            if any("\u4e00" <= ch <= "\u9fff" for ch in stripped):
                return True
        elif any("\u4e00" <= ch <= "\u9fff" for ch in plain):
            return True
    return False


# ---------------------------------------------------------------- 运行
def _pump(stream, sink: queue.Queue) -> None:
    buf = ""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    try:
        while True:
            chunk = stream.read(256)
            if not chunk:
                break
            buf += decoder.decode(chunk)
            parts = re.split(r"[\r\n]", buf)
            buf = parts.pop()
            for part in parts:
                if part.strip():
                    sink.put(part)
    except (OSError, ValueError):
        pass
    finally:
        buf += decoder.decode(b"", final=True)
        if buf.strip():
            sink.put(buf)
        sink.put(None)


def _run_runner(info: dict, workdir: Path, feed: Path, audio: Path,
                result_path: Path, log, progress, cancelled,
                pct0: int, pct1: int) -> None:
    python = Path(info["python"]).resolve()
    fa_dir = Path(info["path"]).resolve()
    workdir = Path(workdir).resolve()
    feed = Path(feed).resolve()
    audio = Path(audio).resolve()
    result_path = Path(result_path).resolve()
    home = workdir / "home"
    home.mkdir(parents=True, exist_ok=True)
    numba_dir = home / "numba"
    numba_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
        env.pop(key, None)
    env.update({
        "NUMBA_CACHE_DIR": str(numba_dir),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    settings.apply_gpu_env(env)
    model_str = str(info.get("model") or "").strip()
    if model_str:
        mp = Path(model_str)
        if mp.is_file():
            env["KARA_FA_MODEL"] = str(mp)
            if (mp.parent.name == "checkpoints"
                    and mp.parent.parent.name == "hub"):
                env["TORCH_HOME"] = str(mp.parents[2])
            else:
                torch_dir = home / "torch"
                ckpt_dir = torch_dir / "hub" / "checkpoints"
                ckpt_dir.mkdir(parents=True, exist_ok=True)
                ckpt = ckpt_dir / "model.pt"
                if not ckpt.exists():
                    try:
                        os.link(mp, ckpt)
                    except OSError:
                        try:
                            os.symlink(mp, ckpt)
                        except OSError:
                            pass
                if ckpt.exists():
                    env["TORCH_HOME"] = str(torch_dir)
    cmd = [str(python), "-u", str(fa_dir / "fa_kara_runner.py"),
           "--fa-dir", str(fa_dir), "--audio", str(audio),
           "--text", str(feed), "--out", str(result_path),
           "--numba-cache", str(numba_dir)]
    log("> python fa_kara_runner.py")
    proc = subprocess.Popen(
        cmd, cwd=str(fa_dir), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
        creationflags=CREATE_NO_WINDOW)
    lines: queue.Queue = queue.Queue()
    assert proc.stdout is not None
    threading.Thread(target=_pump, args=(proc.stdout, lines),
                     daemon=True).start()
    last = -1
    tail: list[str] = []
    while True:
        if cancelled():
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise Cancelled()
        try:
            item = lines.get(timeout=0.15)
        except queue.Empty:
            if proc.poll() is not None and lines.empty():
                break
            continue
        if item is None:
            break
        text = item.strip()
        if not text:
            continue
        tail.append(text)
        tail = tail[-12:]
        match = PROGRESS_RE.match(text)
        if match:
            frac = min(1.0, float(match.group(1)) / 100.0)
            pct = int(pct0 + (pct1 - pct0) * frac)
            if pct != last:
                last = pct
                progress(pct, (match.group(2).strip() or "对齐中")[:48])
            continue
        log(text[:400])
    code = proc.wait()
    if code != 0:
        detail = next((line for line in reversed(tail)
                       if line and not line.startswith("[")), "")
        raise FaKaraError(
            f"FA-Kara 运行失败，退出码 {code}"
            + (f"：{detail[:300]}" if detail else ""))


# ---------------------------------------------------------------- 转换
def _mk_units(items: list[dict], our_units: list[dict] | None = None) -> list[dict]:
    """FA-Kara 的逐音节结果 -> mili._convert_line 需要的 reading/start/end。

    FA-Kara 有时会把「ワー / ちっ / ユー」这样的假名簇当成一个 item，
    而 ② 的 units 按更细的假名拆分。这里用我们的 reading 序列做一次
    拼接匹配，把簇时间按比例拆到对应 unit 上，避免覆盖率虚低。
    """
    ours: list[tuple[str, str]] = []
    for unit in our_units or []:
        reading = mili._unit_reading(unit)  # noqa: SLF001
        norm = mili._norm_reading(reading)  # noqa: SLF001
        if norm:
            ours.append((reading, norm))

    def split_item(reading: str, start, end) -> list[dict]:
        norm = mili._norm_reading(reading)  # noqa: SLF001
        if not norm:
            return []
        # 从当前位置找一段连续的我们的 reading，拼起来正好等于 FA-Kara 的簇
        for count in range(1, 4):
            if cursor[0] + count > len(ours):
                break
            chunk = ours[cursor[0]:cursor[0] + count]
            if "".join(item[1] for item in chunk) != norm:
                continue
            if start is not None and end is not None and count > 1:
                step = (int(end) - int(start)) / count
                rows = [{"reading": chunk[k][0],
                         "start_ms": int(round(int(start) + step * k)),
                         "end_ms": int(round(int(start) + step * (k + 1)))}
                        for k in range(count)]
            else:
                rows = [{"reading": chunk[k][0], "start_ms": start,
                         "end_ms": end} for k in range(count)]
            cursor[0] += count
            return rows
        if cursor[0] < len(ours):
            cursor[0] += 1
        return [{"reading": reading, "start_ms": start, "end_ms": end}]

    cursor = [0]
    units: list[dict] = []
    for item in items:
        kind = int(item.get("type") or 0)
        if kind == 0:
            continue
        orig = str(item.get("orig") or "")
        ruby = str(item.get("ruby") or "")
        reading = ruby if kind == 2 else (ruby or orig or
                                          str(item.get("pron") or ""))
        if not reading:
            continue
        units.extend(split_item(reading, item.get("start_ms"),
                                item.get("end_ms")))
    return units


def convert(project: dict, result: dict, selected: list[dict],
            elapsed: float) -> tuple[dict, dict]:
    """FA-Kara 结果 JSON -> 工作台 ③ artifact，按页 / 行 / 音组织。"""
    source = dict(project)
    source["artifacts"] = {k: v for k, v in (project.get("artifacts") or {}).items()
                           if k != "align"}
    base = A.build(source)
    pages = [[dict(line) for line in (page.get("lines") or [])]
             for page in base.get("pages") or []]
    if not pages:
        raise FaKaraError("没有可对齐的歌词行，先完成 ① 导入歌词")

    out_lines = result.get("lines") or []
    if len(out_lines) != len(selected):
        raise FaKaraError(
            f"FA-Kara 输出的行数与输入歌词行数不一致：输出 {len(out_lines)} 行，"
            f"输入 {len(selected)} 行")

    matched = 0
    units_total = 0
    timed_units = 0
    issues: list[dict] = []
    for index, (line_meta, output) in enumerate(zip(selected, out_lines)):
        pi = int(line_meta.get("page", -1))
        li = int(line_meta.get("line", -1))
        if not (0 <= pi < len(pages) and 0 <= li < len(pages[pi])):
            continue
        our_line = pages[pi][li]
        items = output.get("items") or []
        mk_units = _mk_units(items, our_line.get("units") or [])
        if not mk_units:
            continue
        start_ms = output.get("start_ms")
        end_ms = output.get("end_ms")
        if start_ms is None:
            start_ms = min((u["start_ms"] for u in mk_units
                            if u.get("start_ms") is not None), default=0)
        if end_ms is None or end_ms <= start_ms:
            end_ms = max((u.get("end_ms") or 0 for u in mk_units),
                         default=start_ms + 1000)
        mk_line = {"start_ms": int(start_ms), "end_ms": int(end_ms)}
        try:
            converted = mili._convert_line(our_line, mk_line, mk_units)  # noqa: SLF001
        except Exception:  # noqa: BLE001
            continue
        pages[pi][li] = converted
        matched += 1
        mapping = mili._map_line(our_line.get("units") or [], mk_units)  # noqa: SLF001
        reverse = {mk: our for our, mk in mapping.items()}
        units_total += sum(1 for unit in converted.get("units") or []
                           if mili._unit_reading(unit))  # noqa: SLF001
        timed_units += sum(1 for mk_index in mapping.values()
                           if mk_index < len(mk_units)
                           and mk_units[mk_index].get("start_ms") is not None)
        # 没拿到时间的音节，标成问题，方便 ④ 复核。
        for mk_index, unit in enumerate(mk_units):
            if (unit.get("start_ms") is not None
                    and unit.get("end_ms") is not None):
                continue
            our_index = reverse.get(mk_index)
            if our_index is None:
                continue
            our_unit = (converted.get("units") or [])[our_index] \
                if our_index < len(converted.get("units") or []) else {}
            starts = mili._unit_starts(converted)  # noqa: SLF001
            issues.append({
                "page": pi, "line": li, "unit": int(our_index),
                "line_no": li + 1,
                "plain": str(converted.get("plain") or ""),
                "base": str(our_unit.get("base") or ""),
                "furi": str(our_unit.get("furi") or ""),
                "start_ms": int(starts[int(our_index)])
                if int(our_index) < len(starts) else int(start_ms),
                "severity": "warning", "code": "FA_KARA_GAP",
                "message": "FA-Kara 没有给这个音节对齐时间",
            })

    issues.sort(key=lambda item: (item["page"], item["line"], item["unit"],
                                  item["code"]))
    artifact = {"created": time.time(),
                "pages": [{"name": page.get("name") or "主词",
                           "lines": lines}
                          for page, lines in zip(base.get("pages") or [], pages)]}
    singers.normalize_pages(artifact["pages"],
                            singers.default_actor(project))
    units_all = sum(len(line.get("units") or [])
                    for page in artifact["pages"] for line in page["lines"])
    coverage = (timed_units / max(1, units_total)) if units_total else 0.0
    meta = {
        "engine": f"{ENGINE_NAME} · {result.get('version') or 'MMS_FA'}",
        "lines": len(selected),
        "matched": matched,
        "units": units_all,
        "coverage_full": coverage >= 0.999 and matched == len(selected),
        "unit_coverage": round(coverage, 3),
        "elapsed_s": round(elapsed, 1),
        "mode": "fa_kara",
        "audio_role": "vocals",
        "issues": issues,
        "issue_count": len(issues),
        "issue_units": len({(i["page"], i["line"], i["unit"])
                            for i in issues}),
    }
    return artifact, meta


# ---------------------------------------------------------------- 主流程
def align_project(project: dict, workdir: Path, info: dict, progress, log,
                  cancelled, vocals: Path | None = None,
                  instrumental: Path | None = None) -> dict:
    """运行 FA-Kara；参数与 mili.align_project 保持同形，方便 ③ 页面复用。"""
    started = time.monotonic()
    fa_dir = Path(info["path"]) if info.get("path") else None
    fa_python = Path(info["python"]) if info.get("python") else None
    runtime = runtime_info(fa_dir, fa_python)
    if not runtime.get("ok"):
        raise FaKaraError(runtime.get("error") or "FA-Kara 运行时不可用")
    if vocals is None:
        raise FaKaraError("FA-Kara 需要纯人声分轨：先点「剥离人声」")
    vocals = Path(vocals)
    if not vocals.is_file():
        raise FaKaraError(f"人声分轨不存在：{vocals}")
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    fa_work = workdir / "fa_kara"
    if fa_work.exists():
        shutil.rmtree(fa_work, ignore_errors=True)
    fa_work.mkdir(parents=True, exist_ok=True)

    all_lines, _pages, runnable, skipped = mili._split_pages(project)  # noqa: SLF001
    if not runnable:
        raise FaKaraError("没有可对齐的歌词页：先完成 ① 导入歌词 / ② 注音")
    runnable_ids = {int(p["page"]) for p in runnable}
    lines = [line for line in all_lines if int(line["page"]) in runnable_ids]
    mode = ("lrc" if any(int(p["anchors"]) > 0 for p in runnable)
            else "plain")
    if mode == "lrc":
        by_page: dict[int, list[dict]] = {}
        for line in lines:
            by_page.setdefault(int(line["page"]), []).append(line)
        anchors = sum(mili._fill_starts(pl) for pl in by_page.values())  # noqa: SLF001
        lines.sort(key=lambda line: (int(line.get("start") or 0),
                                     int(line["page"])))
    else:
        anchors = 0
    if skipped:
        log(f"跳过无锚点歌词页：{'、'.join(skipped)}")
    log(f"FA-Kara · 歌词 {len(lines)} 行 · {len(runnable)} 页 · "
        f"锚点 {anchors} 行 · 模式 {mode.upper()}")
    if _has_unannotated_kanji(lines):
        raise FaKaraError(
            "FA-Kara 需要完整的 ② 注音结果：歌词里还有没注音的汉字，"
            "请先在 ② 注音，或改用 MiliKara 引擎")

    feed = fa_work / "lyrics.txt"
    feed.write_text(_feed_text(lines), encoding="utf-8")
    result_path = fa_work / "result.json"
    progress(2, "准备歌词与纯人声")
    _run_runner(runtime, fa_work, feed, vocals, result_path, log, progress,
                cancelled, 3, 92)
    if not result_path.is_file():
        raise FaKaraError("FA-Kara 没有输出 result.json")
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FaKaraError(f"result.json 读取失败：{exc}") from exc

    progress(94, "转换时间轴")
    artifact, meta = convert(project, result, lines,
                             time.monotonic() - started)
    if skipped:
        old_pages = {str(page.get("name") or ""): page
                     for page in (((project.get("artifacts") or {}).get("align")
                                   or {}).get("pages") or [])}
        for idx, page in enumerate(artifact["pages"]):
            name = str(page.get("name") or "")
            if name in skipped:
                old = old_pages.get(name)
                if old and old.get("lines"):
                    artifact["pages"][idx] = copy.deepcopy(old)
    meta.update({
        "mode": mode, "anchors": anchors,
        "runtime": str(runtime.get("path") or ""),
        "python": str(runtime.get("python") or ""),
        "audio_input": vocals.name,
        "elapsed_s": round(time.monotonic() - started, 1),
        "alignment": "fa_kara/result.json",
        "skipped_pages": list(skipped),
        "pages_included": [str(p["name"]) for p in runnable],
    })
    ass_path = workdir / "timing.ass"
    try:
        assfile.save(A.to_ass(artifact), ass_path)
    except Exception as exc:  # noqa: BLE001
        log(f"ASS 写出失败，不影响编辑：{exc}")
    progress(100, "完成")
    return {"artifact": artifact, "meta": meta, "ass": "timing.ass"}

"""⑥ 的前置：用 MiliKara 运行时把人声/伴奏分离出来。

- 引擎：MiliKara 1.3 便携版自带的 python + audio-separator 0.30.2，
  不额外安装任何东西；模型用 MiliKara 自带的
  ``models/separation/model_mel_band_roformer_ep_3005_sdr_11.4360.ckpt``。
- 缓存同时保留 instrumental.flac 与 vocals.flac，③ 自动打轴可直接复用。
- 进工程时后台跑一次，写入 ``work/audio/separation.json``；源视频变了自动失效。
"""
from __future__ import annotations

import codecs
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import audio, mili, projects, settings, storage

CREATE_NO_WINDOW = mili.CREATE_NO_WINDOW
MODEL = "model_mel_band_roformer_ep_3005_sdr_11.4360.ckpt"
HELPER = "separate_stems.py"
META = "separation.json"
INSTRUMENTAL = "instrumental.flac"
VOCALS = "vocals.flac"
IMPORT_META = "vocals_import.json"
CACHE_VERSION = 1

_PCT_RE = re.compile(r"(\d{1,3})%\|")
_RESULT = "@@RESULT@@"
_ERROR = "@@ERROR@@"
# ⑥ 的后台伴奏分离与 ③ 的手动人声剥离可能同时启动；串行化，避免两个
# audio-separator 进程同时写 instrumental.flac / mix.wav。
_RUN_LOCK = threading.Lock()


class SeparationError(RuntimeError):
    """人声分离不可用/失败。"""


class Cancelled(RuntimeError):
    """用户取消。"""


def work_audio(project: dict) -> Path:
    d = projects.workdir(project) / "audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def instrumental_path(project: dict) -> Path:
    return work_audio(project) / INSTRUMENTAL


def vocals_path(project: dict) -> Path:
    return work_audio(project) / VOCALS


def meta_path(project: dict) -> Path:
    return work_audio(project) / META


def helper_path() -> Path:
    return storage.program_dir() / "tools" / HELPER


def _media_stat(media: Path | None) -> dict:
    if not media:
        return {}
    try:
        st = Path(media).stat()
    except OSError:
        return {}
    return {"path": str(Path(media).resolve()), "size": st.st_size,
            "mtime": st.st_mtime_ns}


def load_meta(project: dict) -> dict | None:
    f = meta_path(project)
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _cache_ok(project: dict, meta: dict | None,
              need_vocals: bool = False) -> bool:
    if not meta or int(meta.get("version", 0)) != CACHE_VERSION:
        return False
    if meta.get("model") != MODEL:
        return False
    inst = instrumental_path(project)
    if not inst.is_file() or inst.stat().st_size < 16384:
        return False
    if need_vocals:
        voc = vocals_path(project)
        if not voc.is_file() or voc.stat().st_size < 16384:
            return False
    media = audio.project_media(project)
    return meta.get("source") == _media_stat(media)


def import_meta_path(project: dict) -> Path:
    return work_audio(project) / IMPORT_META


def imported_vocals(project: dict) -> dict | None:
    """返回「导入人声」记录；人声文件被替换或删除后自动失效。"""
    f = import_meta_path(project)
    if not f.is_file():
        return None
    try:
        meta = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    voc = vocals_path(project)
    try:
        if not voc.is_file() or voc.stat().st_size != int(meta.get("size") or 0):
            return None
    except OSError:
        return None
    return meta


def import_vocals(project: dict, source) -> dict:
    """把外部人声转成 vocals.flac，之后 ③ 直接用它对齐，不必再分离。"""
    with _RUN_LOCK:
        src = Path(source)
        if not src.is_file():
            raise SeparationError(f"人声文件不存在：{src}")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise SeparationError("PATH 里找不到 ffmpeg，无法导入人声")
        work = work_audio(project)
        voc = vocals_path(project)
        tmp = work / "vocals.import.flac"
        try:
            cmd = [ffmpeg, "-v", "error", "-y", "-i", str(src),
                   "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "44100",
                   "-c:a", "flac", str(tmp)]
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=1800,
                                      creationflags=CREATE_NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise SeparationError(f"导入人声失败：{exc}") from None
            if (proc.returncode != 0 or not tmp.is_file()
                    or tmp.stat().st_size < 1024):
                err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
                raise SeparationError(
                    "导入人声失败：" + (err[-1] if err else "未知错误"))
            tmp.replace(voc)
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        meta = {
            "version": 1,
            "source": {"path": str(src.resolve()), "name": src.name,
                       "size": src.stat().st_size},
            "size": voc.stat().st_size,
            "created": time.time(),
        }
        import_meta_path(project).write_text(
            json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        return meta


def toolchain_info() -> dict:
    """分离引擎状态，给 ⑥ 页面显示用。"""
    info = {"ok": False, "reason": "", "runtime": "", "python": "",
            "model_dir": "", "model_ok": False, "helper": str(helper_path()),
            "engine": ""}
    runtime = mili.detect_runtime()
    rinfo = mili.runtime_info(runtime)
    info["runtime"] = rinfo.get("path") or ""
    info["python"] = rinfo.get("python") or ""
    info["engine"] = "audio-separator"
    if not runtime or not rinfo.get("ok"):
        info["reason"] = "未找到 MiliKara 运行时；③ 自动打轴也需要它，可在 ③ 页面选择目录"
        return info
    model_dir = Path(runtime) / "models" / "separation"
    info["model_dir"] = str(model_dir)
    info["model_ok"] = (model_dir / MODEL).is_file()
    if not helper_path().is_file():
        info["reason"] = f"缺少分离脚本：{helper_path()}"
        return info
    if not info["model_ok"]:
        info["reason"] = f"模型不完整：{model_dir / MODEL}"
        return info
    info["ok"] = True
    return info


def vocals_status(project: dict | None) -> dict:
    """③ 自动打轴的人声输入状态。"""
    out = {"state": "missing", "reason": "", "path": "", "size": 0,
           "imported": False, "source": "", "toolchain": toolchain_info()}
    if not project:
        out["state"] = "unavailable"
        out["reason"] = "没有工程"
        return out
    media = audio.project_media(project)
    voc = vocals_path(project)
    meta = load_meta(project)
    if voc.is_file():
        out["path"] = str(voc)
        out["size"] = voc.stat().st_size
    if not media:
        out["state"] = "unavailable"
        out["reason"] = "工程里没有视频/音频"
        return out
    imported = imported_vocals(project)
    if imported:
        out["state"] = "ready"
        out["imported"] = True
        out["source"] = (imported.get("source") or {}).get("path") or ""
        return out
    if _cache_ok(project, meta, need_vocals=True):
        out["state"] = "ready"
        return out
    if meta:
        out["state"] = "stale"
        out["reason"] = "源视频或分离缓存变了，需要重新剥离人声"
    if not out["toolchain"].get("ok"):
        out["state"] = "unavailable"
        out["reason"] = out["toolchain"].get("reason") or "分离引擎不可用"
        return out
    return out


def status(project: dict | None) -> dict:
    """ready / running / missing / stale / unavailable；running 由调用方自己标记。"""
    out = {"state": "missing", "reason": "", "toolchain": toolchain_info(),
           "instrumental": "", "meta": None, "size": 0}
    if not project:
        out["state"] = "unavailable"
        out["reason"] = "没有工程"
        return out
    media = audio.project_media(project)
    meta = load_meta(project)
    out["meta"] = meta
    inst = instrumental_path(project)
    if inst.is_file():
        out["instrumental"] = str(inst)
        out["size"] = inst.stat().st_size
    if not media:
        out["state"] = "unavailable"
        out["reason"] = "工程里没有视频/音频"
        return out
    if _cache_ok(project, meta):
        out["state"] = "ready"
        return out
    if meta:
        out["state"] = "stale"
        out["reason"] = "源视频变了，需要重新分离"
    if not out["toolchain"].get("ok"):
        out["state"] = "unavailable"
        out["reason"] = out["toolchain"].get("reason") or "分离引擎不可用"
        return out
    if out["state"] == "missing" and not inst.is_file():
        out["state"] = "missing"
    return out


# ---------------------------------------------------------------- 执行
def _extract_wav(media: Path, out: Path, log) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SeparationError("PATH 里找不到 ffmpeg，无法抽取音轨")
    cmd = [ffmpeg, "-v", "error", "-y", "-i", str(media),
           "-map", "0:a:0", "-ac", "2", "-ar", "44100",
           "-c:a", "pcm_s16le", str(out)]
    log("› ffmpeg 抽取第 1 条音轨")
    proc = subprocess.run(cmd, capture_output=True, timeout=1800,
                          creationflags=CREATE_NO_WINDOW)
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size < 1024:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise SeparationError("ffmpeg 抽取音轨失败：" + (err[-1] if err else "未知错误"))


_EOF = object()


def _pump(stream, q: queue.Queue) -> None:
    """按 \\r / \\n 切行，tqdm 的进度条只回车不换行。"""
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
                    q.put(part)
    except (OSError, ValueError):
        pass
    finally:
        buf += decoder.decode(b"", final=True)
        if buf.strip():
            q.put(buf)
        q.put(_EOF)


def ensure(project: dict, progress=None, log=None, cancelled=None,
           need_vocals: bool = False) -> dict:
    """分离伴奏；始终同时保留纯人声，③ 自动打轴不再需要第二次分离。

    ⑥ 后台分离先跑时也会把人声留下，用户到 ③ 点击「剥离人声」可直接复用。
    """
    with _RUN_LOCK:
        return _ensure_locked(project, progress=progress, log=log,
                              cancelled=cancelled, need_vocals=True)


def _ensure_locked(project: dict, progress=None, log=None, cancelled=None,
                   need_vocals: bool = False) -> dict:
    progress = progress or (lambda pct, msg: None)
    log = log or (lambda line: None)
    cancelled = cancelled or (lambda: False)

    tc = toolchain_info()
    if not tc.get("ok"):
        raise SeparationError(tc.get("reason") or "分离引擎不可用")
    runtime = Path(tc["runtime"])
    media = audio.project_media(project)
    if not media:
        raise SeparationError("工程里没有视频/音频，无法分离")
    cached = load_meta(project)
    if _cache_ok(project, cached, need_vocals=need_vocals):
        progress(100, "人声已就绪" if need_vocals else "伴奏已就绪")
        log("复用已有分离缓存")
        return cached
    work = work_audio(project)
    mix = work / "mix.wav"
    inst = instrumental_path(project)
    voc = vocals_path(project)
    tmp = work / "sep_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()

    if cancelled():
        raise Cancelled()
    progress(2, "抽取音轨")
    _extract_wav(media, mix, log)

    progress(8, "载入分离模型")
    log(f"› separate_stems.py {MODEL}")
    env = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
        env.pop(key, None)
    ff_dir = runtime / "ffmpeg" / "bin"
    env["PATH"] = f"{ff_dir}{os.pathsep}{env.get('PATH', '')}"
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    settings.apply_gpu_env(env)
    cmd = [tc["python"], str(helper_path()),
           "--input", str(mix), "--out", str(inst),
           "--model-dir", tc["model_dir"], "--model", MODEL,
           "--tmp", str(tmp)]
    if need_vocals:
        cmd += ["--vocals-out", str(voc)]
    proc = subprocess.Popen(cmd, cwd=str(work), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            bufsize=0, creationflags=CREATE_NO_WINDOW)
    q: queue.Queue = queue.Queue()
    t_pump = threading.Thread(target=_pump, args=(proc.stdout, q), daemon=True)
    t_pump.start()
    last_pct = -1
    result = None
    error = ""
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
            t_pump.join(timeout=2)
            _cleanup(mix, inst, tmp, voc if need_vocals else None)
            raise Cancelled()
        try:
            item = q.get(timeout=0.1)
        except queue.Empty:
            if proc.poll() is not None and not t_pump.is_alive() and q.empty():
                break
            continue
        if item is _EOF:
            break
        text = str(item).strip()
        if text.startswith(_RESULT):
            try:
                result = json.loads(text[len(_RESULT):])
            except ValueError:
                pass
            continue
        if text.startswith(_ERROR):
            error = text[len(_ERROR):].strip()
            log(text[:300])
            continue
        match = _PCT_RE.search(text)
        if match:
            pct = int(match.group(1))
            mapped = 8 + int(pct * 0.84)
            if mapped != last_pct:
                last_pct = mapped
                progress(mapped, f"分离人声 {pct}%"
                         if need_vocals else f"分离伴奏 {pct}%")
            continue
        if text:
            log(text[:300])
    t_pump.join(timeout=2)
    while not q.empty():
        tail_item = q.get_nowait()
        if tail_item is not _EOF:
            t_str = str(tail_item).strip()
            if t_str.startswith(_RESULT):
                try:
                    result = json.loads(t_str[len(_RESULT):])
                except ValueError:
                    pass
            elif t_str.startswith(_ERROR):
                error = t_str[len(_ERROR):].strip()
    code = proc.wait()
    if cancelled():
        _cleanup(mix, inst, tmp, voc if need_vocals else None)
        raise Cancelled()
    if (code != 0 or result is None or not inst.is_file()
            or (need_vocals and not voc.is_file())):
        _cleanup(mix, inst, tmp, voc if need_vocals else None)
        tail = error or ("退出码 %s" % code)
        raise SeparationError(f"人声分离失败：{tail}")
    progress(96, "校验伴奏")
    try:
        mix.unlink()
    except OSError:
        pass
    shutil.rmtree(tmp, ignore_errors=True)
    duration = (float(result.get("samples", 0)) / max(1, int(result.get("sample_rate", 44100))))
    meta = {
        "version": CACHE_VERSION,
        "model": MODEL,
        "engine": tc.get("engine", "audio-separator"),
        "runtime": tc.get("runtime", ""),
        "source": _media_stat(media),
        "instrumental": str(inst),
        "instrumental_size": inst.stat().st_size,
        "sample_rate": int(result.get("sample_rate") or 44100),
        "duration_s": round(duration, 3),
        "elapsed_s": round(time.monotonic() - started, 1),
        "created": time.time(),
    }
    if need_vocals and voc.is_file():
        meta["vocals"] = str(voc)
        meta["vocals_size"] = voc.stat().st_size
    meta_path(project).write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        import_meta_path(project).unlink()
    except OSError:
        pass
    progress(100, "人声已就绪" if need_vocals else "伴奏已就绪")
    if need_vocals and voc.is_file():
        log(f"人声分离完成：{voc.name} {voc.stat().st_size / 1048576:.1f}MB")
    log(f"伴奏分离完成：{inst.name} {inst.stat().st_size / 1048576:.1f}MB")
    return meta


def _cleanup(mix: Path, inst: Path, tmp: Path | None = None,
             voc: Path | None = None) -> None:
    targets = [mix, inst.with_suffix(inst.suffix + ".part")]
    if voc is not None:
        targets.append(voc.with_suffix(voc.suffix + ".part"))
    for p in targets:
        try:
            p.unlink()
        except OSError:
            pass
    if tmp is not None:
        shutil.rmtree(tmp, ignore_errors=True)

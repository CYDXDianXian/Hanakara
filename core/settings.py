"""本地设置：API 配置、轨道样式绑定与模板默认参数，存在数据目录下，不进程序目录。"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess

from . import storage

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_GPU_LINE_RE = re.compile(r"DeviceId\s*#(\d+)\s*:\s*(.+?)(?:\s*\(PCI.*)?$")
_GPU_CACHE: list[dict] | None = None
_VENDOR_NAMES = {0x10DE: "nvidia", 0x1002: "amd", 0x8086: "intel"}
_GPU_DEV_RE = re.compile(r"^(nvidia|amd|intel):(\d+)$")

DEFAULT_EXPORT_TAGS = ["卡拉OK", "中字", "Live", "Hi-Res", "双版"]
DEFAULT_ACTIVE_EXPORT_TAGS = ["卡拉OK", "中字"]
DEFAULT_RENDER_PARAMS = {
    "encoder": "nvenc",      # nvenc / cpu
    "codec": "hevc",         # hevc / h264 / av1
    "depth": 8,              # 8 / 10
    "preset": "quality",     # quality / default / performance
    "rate_mode": "vbr",      # vbr / cbr
    "bitrate": 800,          # kbps
    "vbr_quality": 0,        # 0 = auto; 1-51 CRF/CQ
    "decode": "hw",          # hw / sw
    "export_cover": False,
}

SETTINGS_PATH = storage.DATA / "settings.json"

DEFAULT_TIMING_PREFS = {
    "loop": False,
    "auto_commit": False,
    "auto_next": False,
    "auto_scroll": True,
    "spectrum": False,
    "link_sliders": False,
    "hzoom": 45,
    "vzoom": 50,
    "volume": 80,
}
_TIMING_BOOL_KEYS = ("loop", "auto_commit", "auto_next", "auto_scroll",
                     "spectrum", "link_sliders")
_TIMING_INT_KEYS = ("hzoom", "vzoom", "volume")

DEFAULT_TRACK_BINDINGS = {
    "主词": {
        "mode": "dual",
        "styles": ["K1", "K2"],
        "trans_styles": ["K1翻译", "K2翻译"],
        "countdown": True,
    },
    "和声": {
        "mode": "dual",
        "styles": ["K3", "K4"],
        "trans_styles": ["K3翻译", "K4翻译"],
        "countdown": False,
    },
    "对唱": {
        "mode": "dual",
        "styles": ["K3", "K4"],
        "trans_styles": ["K3翻译", "K4翻译"],
        "countdown": False,
    },
    "__default__": {
        "mode": "dual",
        "styles": ["K3", "K4"],
        "trans_styles": ["K3翻译", "K4翻译"],
        "countdown": False,
    },
}

DEFAULT_TEMPLATE_PARAMS = {
    "advance": 3000,
    "extend": 1000,
    "sep": 4000,
    "countdown": True,
    "countdown_text": "●●●",
    "play_res": [1920, 1080],
    "singer_color": True,
}

_DEFAULTS = {
    "reading_mode": "local",
    "reading_preview_align": "left",
    "api_base": "https://api.deepseek.com/v1",
    "api_model": "deepseek-chat",
    "api_key": "",
    "milikara_dir": "",
    "align_engine": "milikara",
    "fa_kara_dir": "",
    "fa_kara_python": "",
    "fa_kara_model": "",
    "ruby_font_px": 18,
    "auto_separate_on_open": True,
    "auto_match_singer": True,
    "gpu_device": "auto",
    "render_defaults": copy.deepcopy(DEFAULT_RENDER_PARAMS),
    "export_tags": list(DEFAULT_EXPORT_TAGS),
    "default_export_tags": list(DEFAULT_ACTIVE_EXPORT_TAGS),
    "track_bindings": copy.deepcopy(DEFAULT_TRACK_BINDINGS),
    "template_defaults": copy.deepcopy(DEFAULT_TEMPLATE_PARAMS),
    "timing_prefs": copy.deepcopy(DEFAULT_TIMING_PREFS),
}


def derive_translation_style(style_name: str) -> str:
    name = str(style_name or "").strip()
    if not name:
        return ""
    if name == "Default":
        return "K1翻译"
    if name.endswith("翻译"):
        return name
    return f"{name}翻译"


def normalize_track_binding(raw: dict | None,
                            fallback: dict | None = None) -> dict:
    base = fallback or DEFAULT_TRACK_BINDINGS["__default__"]
    src = raw if isinstance(raw, dict) else {}
    mode = "single" if str(src.get("mode") or base.get("mode") or "dual").strip() == "single" else "dual"
    need = 1 if mode == "single" else 2

    fb_styles = [str(s or "").strip() for s in (base.get("styles") or ["K1", "K2"]) if str(s or "").strip()]
    if not fb_styles:
        fb_styles = ["K1", "K2"]
    while len(fb_styles) < 2:
        fb_styles.append("K2" if fb_styles[0] == "K1" else fb_styles[0])

    raw_styles = src.get("styles")
    if isinstance(raw_styles, list):
        cleaned = [str(s or "").strip() for s in raw_styles if str(s or "").strip()]
    else:
        cleaned = []
    if not cleaned:
        styles = fb_styles[:need]
    elif need == 1:
        styles = [cleaned[0]]
    else:
        s0 = cleaned[0]
        s1 = cleaned[1] if len(cleaned) >= 2 else (fb_styles[1] if fb_styles[1] != s0 else ("K2" if s0 == "K1" else s0))
        styles = [s0, s1]

    has_explicit_trans = isinstance(src.get("trans_styles"), list)
    raw_trans = list(src.get("trans_styles") or []) if has_explicit_trans else []
    trans_styles: list[str] = []
    for idx, style_name in enumerate(styles):
        if has_explicit_trans:
            val = str(raw_trans[idx] if idx < len(raw_trans) else "" or "").strip()
            trans_styles.append(val)
        else:
            fb_trans = base.get("trans_styles") or []
            if idx < len(fb_trans) and str(fb_trans[idx] or "").strip() and (
                    idx < len(fb_styles) and fb_styles[idx] == style_name):
                trans_styles.append(str(fb_trans[idx]).strip())
            else:
                trans_styles.append(derive_translation_style(style_name))

    countdown = bool(src["countdown"]) if "countdown" in src else bool(base.get("countdown", False))
    return {
        "mode": mode,
        "styles": styles,
        "trans_styles": trans_styles,
        "countdown": countdown,
    }


def load_track_bindings(data: dict | None = None) -> dict[str, dict]:
    src = data if isinstance(data, dict) else load()
    raw_map = src.get("track_bindings")
    if not isinstance(raw_map, dict) or not raw_map:
        return copy.deepcopy(DEFAULT_TRACK_BINDINGS)

    out: dict[str, dict] = {}
    for key, val in raw_map.items():
        clean_key = str(key or "").strip()
        if not clean_key or not isinstance(val, dict):
            continue
        fb = DEFAULT_TRACK_BINDINGS.get(clean_key, DEFAULT_TRACK_BINDINGS["__default__"])
        out[clean_key] = normalize_track_binding(val, fb)

    if "主词" not in out:
        out["主词"] = copy.deepcopy(DEFAULT_TRACK_BINDINGS["主词"])
    if "__default__" not in out:
        out["__default__"] = copy.deepcopy(DEFAULT_TRACK_BINDINGS["__default__"])
    return out


def resolve_track_binding(page_name: str, page_index: int = 0,
                          bindings: dict | None = None) -> dict:
    rules = (load_track_bindings({"track_bindings": bindings})
             if bindings is not None else load_track_bindings())
    name = str(page_name or "").strip() or ("主词" if int(page_index) == 0 else "")
    rule_key = "__default__"
    if name in rules:
        rule_key = name
    elif "和声" in name and "和声" in rules:
        rule_key = "和声"
    elif "对唱" in name and "对唱" in rules:
        rule_key = "对唱"
    fb = DEFAULT_TRACK_BINDINGS.get(rule_key, DEFAULT_TRACK_BINDINGS["__default__"])
    resolved = normalize_track_binding(rules.get(rule_key), fb)
    resolved["rule_key"] = rule_key
    return resolved


def load_template_defaults(data: dict | None = None) -> dict:
    src = data if isinstance(data, dict) else load()
    raw = src.get("template_defaults")
    if not isinstance(raw, dict):
        raw = {}
    out = copy.deepcopy(DEFAULT_TEMPLATE_PARAMS)
    for key in ("advance", "extend", "sep"):
        if key in raw:
            try:
                out[key] = max(0, int(raw[key]))
            except (TypeError, ValueError):
                pass
    if "countdown" in raw:
        out["countdown"] = bool(raw["countdown"])
    if "countdown_text" in raw:
        txt = str(raw["countdown_text"] or "").strip()
        out["countdown_text"] = txt or DEFAULT_TEMPLATE_PARAMS["countdown_text"]
    if "play_res" in raw and isinstance(raw["play_res"], (list, tuple)) and len(raw["play_res"]) >= 2:
        try:
            w = max(1, int(raw["play_res"][0]))
            h = max(1, int(raw["play_res"][1]))
            out["play_res"] = [w, h]
        except (TypeError, ValueError):
            pass
    if "singer_color" in raw:
        out["singer_color"] = bool(raw["singer_color"])
    return out


def parse_gpu_device(value: str | None) -> tuple[str, str]:
    raw = str(value or "auto").strip().lower()
    if raw in ("", "auto"):
        return "auto", ""
    if raw == "cpu":
        return "cpu", ""
    if raw.isdigit():
        return "nvidia", str(int(raw))
    match = _GPU_DEV_RE.match(raw)
    if match:
        return match.group(1), str(int(match.group(2)))
    return "auto", ""


def load_gpu_device(data: dict | None = None) -> str:
    src = data if isinstance(data, dict) else load()
    raw = str(src.get("gpu_device") or "auto").strip().lower()
    vendor, idx = parse_gpu_device(raw)
    if vendor == "auto":
        return "auto"
    if vendor == "cpu":
        return "cpu"
    if raw.isdigit():
        return idx
    return f"{vendor}:{idx}"


def apply_gpu_env(env: dict, device: str | None = None) -> dict:
    raw = load_gpu_device() if device is None else device
    vendor, idx = parse_gpu_device(raw)
    if vendor == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
    elif vendor == "nvidia" and idx.isdigit():
        env["CUDA_VISIBLE_DEVICES"] = idx
    return env


def _detect_dxgi_gpus() -> list[dict]:
    if os.name != "nt":
        return []
    try:
        import ctypes
        import ctypes.wintypes as wt

        class _LUID(ctypes.Structure):
            _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]

        class _DXGI_DESC1(ctypes.Structure):
            _fields_ = [
                ("Description", ctypes.c_wchar * 128),
                ("VendorId", wt.UINT), ("DeviceId", wt.UINT),
                ("SubSysId", wt.UINT), ("Revision", wt.UINT),
                ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t),
                ("SharedSystemMemory", ctypes.c_size_t),
                ("AdapterLuid", _LUID), ("Flags", wt.UINT),
            ]

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wt.DWORD), ("Data2", wt.WORD),
                ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8),
            ]

        iid = _GUID(
            0x770AAE78, 0xF26F, 0x4DBA,
            (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87),
        )
        dxgi = ctypes.windll.dxgi
        factory = ctypes.c_void_p()
        if dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0 or not factory:
            return []
        vtbl = ctypes.cast(factory, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        enum_fn = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p),
        )(vtbl[12])
        rel_fn = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(vtbl[2])

        out: list[dict] = []
        seen_adapters: set[tuple[int, int, int, str]] = set()
        vendor_counts: dict[str, int] = {}
        try:
            i = 0
            while i < 32:
                ad = ctypes.c_void_p()
                if enum_fn(factory, i, ctypes.byref(ad)) != 0 or not ad:
                    break
                try:
                    avtbl = ctypes.cast(ad, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                    get_desc1 = ctypes.WINFUNCTYPE(
                        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_DXGI_DESC1),
                    )(avtbl[10])
                    arel = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(avtbl[2])
                    try:
                        desc = _DXGI_DESC1()
                        if get_desc1(ad, ctypes.byref(desc)) == 0:
                            if not (desc.Flags & 2):  # 跳过 Microsoft Basic Render Driver
                                name = desc.Description.strip() or "GPU"
                                key = (int(desc.VendorId), int(desc.DeviceId), int(desc.SubSysId), name)
                                if key not in seen_adapters:
                                    seen_adapters.add(key)
                                    vendor = _VENDOR_NAMES.get(int(desc.VendorId), "other")
                                    vidx = vendor_counts.get(vendor, 0)
                                    vendor_counts[vendor] = vidx + 1
                                    out.append({
                                        "id": f"{vendor}:{vidx}",
                                        "vendor": vendor,
                                        "index": str(vidx),
                                        "dxgi_index": i,
                                        "name": name,
                                    })
                    finally:
                        arel(ad)
                finally:
                    i += 1
        finally:
            rel_fn(factory)
        return out
    except Exception:  # noqa: BLE001
        return []


def detect_gpus(force: bool = False) -> list[dict]:
    """检测本机可用的 NVIDIA / AMD / Intel GPU 列表。"""
    global _GPU_CACHE
    if _GPU_CACHE is not None and not force:
        return [dict(item) for item in _GPU_CACHE]

    gpus = _detect_dxgi_gpus()
    if not gpus:
        seen: set[str] = set()
        nvenc = storage.program_dir() / "tools" / "NVEncC" / "NVEncC64.exe"
        if nvenc.is_file():
            try:
                proc = subprocess.run(
                    [str(nvenc), "--check-device"],
                    capture_output=True, timeout=5, creationflags=CREATE_NO_WINDOW,
                )
                text = (proc.stdout or b"").decode("utf-8", "replace")
                for line in text.splitlines():
                    m = _GPU_LINE_RE.search(line.strip())
                    if m:
                        gid = str(int(m.group(1)))
                        if gid not in seen:
                            seen.add(gid)
                            gpus.append({
                                "id": f"nvidia:{gid}",
                                "vendor": "nvidia",
                                "index": gid,
                                "name": m.group(2).strip(),
                            })
            except (OSError, subprocess.TimeoutExpired):
                pass

    if not gpus:
        seen_smi: set[str] = set()
        smi = shutil.which("nvidia-smi")
        if smi:
            try:
                proc = subprocess.run(
                    [smi, "--query-gpu=index,name", "--format=csv,noheader"],
                    capture_output=True, timeout=5, creationflags=CREATE_NO_WINDOW,
                )
                text = (proc.stdout or b"").decode("utf-8", "replace")
                for line in text.splitlines():
                    if "," not in line:
                        continue
                    idx, name = line.split(",", 1)
                    idx = idx.strip()
                    if idx.isdigit() and idx not in seen_smi:
                        seen_smi.add(idx)
                        gpus.append({
                            "id": f"nvidia:{int(idx)}",
                            "vendor": "nvidia",
                            "index": str(int(idx)),
                            "name": name.strip(),
                        })
            except (OSError, subprocess.TimeoutExpired):
                pass

    _GPU_CACHE = gpus
    return [dict(item) for item in gpus]


def dxgi_device_index(vendor: str, index: str = "0") -> str | None:
    """按厂商和序号查找对应的 Windows DXGI 适配器索引（供 d3d11va -hwaccel_device 使用）。"""
    v = str(vendor or "").strip().lower()
    idx = str(index or "0").strip() or "0"
    for item in detect_gpus():
        if item.get("vendor") == v and str(item.get("index") or "0") == idx:
            dx = item.get("dxgi_index")
            if dx is not None:
                return str(int(dx))
    for item in detect_gpus():
        if item.get("vendor") == v:
            dx = item.get("dxgi_index")
            if dx is not None:
                return str(int(dx))
    return None


def _clean_tag(raw: str) -> str:
    txt = str(raw or "").strip()
    for ch in ("/", "／", "【", "】", "[", "]"):
        txt = txt.replace(ch, "")
    return txt.strip()


def load_export_tags(data: dict | None = None) -> list[str]:
    src = data if isinstance(data, dict) else load()
    raw = src.get("export_tags")
    if not isinstance(raw, list):
        return list(DEFAULT_EXPORT_TAGS)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        tag = _clean_tag(item)
        if not tag or tag in seen:
            continue
        seen.add(tag)
        out.append(tag)
    return out or list(DEFAULT_EXPORT_TAGS)


def load_default_export_tags(data: dict | None = None) -> list[str]:
    src = data if isinstance(data, dict) else load()
    all_tags = load_export_tags(src)
    if "default_export_tags" not in src or not isinstance(src.get("default_export_tags"), list):
        return [t for t in DEFAULT_ACTIVE_EXPORT_TAGS if t in all_tags]
    wanted = {_clean_tag(item) for item in src.get("default_export_tags") or []}
    return [t for t in all_tags if t in wanted]


def load_render_defaults(data: dict | None = None) -> dict:
    src = data if isinstance(data, dict) else load()
    raw = src.get("render_defaults")
    if not isinstance(raw, dict):
        raw = {}
    out = copy.deepcopy(DEFAULT_RENDER_PARAMS)
    enc = str(raw.get("encoder") or out["encoder"]).strip().lower()
    out["encoder"] = enc if enc in ("nvenc", "amf", "cpu") else "nvenc"
    codec = str(raw.get("codec") or out["codec"]).strip().lower()
    out["codec"] = codec if codec in ("hevc", "h264", "av1") else "hevc"
    try:
        depth = int(raw.get("depth", out["depth"]))
    except (TypeError, ValueError):
        depth = 8
    out["depth"] = 10 if (depth >= 10 and out["codec"] in ("hevc", "av1")) else 8
    preset = str(raw.get("preset") or out["preset"]).strip().lower()
    out["preset"] = preset if preset in ("quality", "default", "performance") else "quality"
    rate_mode = str(raw.get("rate_mode") or out["rate_mode"]).strip().lower()
    out["rate_mode"] = "cbr" if rate_mode == "cbr" else "vbr"
    try:
        out["bitrate"] = max(100, min(60000, int(raw.get("bitrate", out["bitrate"]))))
    except (TypeError, ValueError):
        pass
    try:
        out["vbr_quality"] = max(0, min(51, int(round(float(raw.get("vbr_quality", out["vbr_quality"]))))))
    except (TypeError, ValueError):
        pass
    decode = str(raw.get("decode") or out["decode"]).strip().lower()
    out["decode"] = "sw" if decode == "sw" else "hw"
    out["export_cover"] = bool(raw.get("export_cover", out["export_cover"]))
    return out


def load_timing_prefs(data: dict | None = None) -> dict:
    """④ 编辑时轴工具栏开关与滑杆状态。"""
    src = data if isinstance(data, dict) else load()
    raw = src.get("timing_prefs")
    if not isinstance(raw, dict):
        raw = {}
    out = copy.deepcopy(DEFAULT_TIMING_PREFS)
    for key in _TIMING_BOOL_KEYS:
        if key in raw:
            out[key] = bool(raw[key])
    for key in _TIMING_INT_KEYS:
        if key in raw:
            try:
                out[key] = max(0, min(100, int(round(float(raw[key])))))
            except (TypeError, ValueError):
                pass
    return out


def save_timing_prefs(prefs: dict | None) -> dict:
    data = load()
    merged = load_timing_prefs(
        {"timing_prefs": {**load_timing_prefs(data), **(prefs or {})}})
    data["timing_prefs"] = merged
    save(data)
    return merged


def _normalize_payload(data: dict) -> dict:
    data["auto_separate_on_open"] = bool(data.get("auto_separate_on_open", True))
    data["auto_match_singer"] = bool(data.get("auto_match_singer", True))
    data["gpu_device"] = load_gpu_device(data)
    data["render_defaults"] = load_render_defaults(data)
    data["export_tags"] = load_export_tags(data)
    data["default_export_tags"] = load_default_export_tags(data)
    data["track_bindings"] = load_track_bindings(data)
    data["template_defaults"] = load_template_defaults(data)
    data["timing_prefs"] = load_timing_prefs(data)
    return data


def load() -> dict:
    data = copy.deepcopy(_DEFAULTS)
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data.update({k: v for k, v in raw.items() if k in _DEFAULTS})
    except (OSError, ValueError):
        pass
    return _normalize_payload(data)


def save(data: dict) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = copy.deepcopy(_DEFAULTS)
    for k in _DEFAULTS:
        if k in data:
            payload[k] = data[k]
    _normalize_payload(payload)
    try:
        SETTINGS_PATH.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

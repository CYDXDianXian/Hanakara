"""数据目录：与程序分离，更新 exe 不会动到工程。

优先级：
  1. 环境变量 KARA_DATA（测试/自定义用）
  2. 便携模式：程序目录下有 portable.flag（或 KARA_PORTABLE=1）→ 程序目录/data
  3. 默认：%LOCALAPPDATA%\\Hanakara

旧版本把 data 放在程序目录里；首次启动会把这类旧工程**复制**到新位置（不删原件）。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "Hanakara"


def program_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def portable_flag() -> Path:
    return program_dir() / "portable.flag"


def is_portable() -> bool:
    return portable_flag().is_file() or os.environ.get("KARA_PORTABLE") == "1"


def set_portable(on: bool) -> None:
    flag = portable_flag()
    if on:
        flag.write_text("portable\n", encoding="utf-8")
    else:
        flag.unlink(missing_ok=True)


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


REASON = ""
DATA = program_dir() / "data"


def _resolve() -> Path:
    """按优先级找一个可写目录，并记录原因（显示在状态栏提示里）。"""
    global REASON

    custom = os.environ.get("KARA_DATA")
    if custom:
        p = Path(custom)
        if _writable(p):
            REASON = "自定义 KARA_DATA"
            return p
        REASON = "KARA_DATA 不可写，已回退"

    if is_portable():
        p = program_dir() / "data"
        if _writable(p):
            REASON = "便携模式（portable.flag）"
            return p

    local = os.environ.get("LOCALAPPDATA")
    if local:
        p = Path(local) / APP_NAME
        if _writable(p):
            REASON = "用户数据目录 %LOCALAPPDATA%"
            return p

    p = Path.home() / "Documents" / APP_NAME
    if _writable(p):
        REASON = "文档目录（LOCALAPPDATA 不可写）"
        return p

    p = program_dir() / "data"
    _writable(p)
    REASON = "程序目录（其它位置都不可写）"
    return p


DATA = _resolve()


def _legacy_dirs() -> list[Path]:
    # 旧版本：data 在程序目录；开发态：app/data
    return [program_dir() / "data"]


def _migrate(target: Path) -> None:
    """把旧位置的项目复制过来；目标已有项目就不动。"""
    tproj = target / "projects"
    if tproj.is_dir() and any(tproj.iterdir()):
        return
    for src in _legacy_dirs():
        try:
            if src.resolve() == target.resolve():
                continue
        except OSError:
            continue
        sproj = src / "projects"
        if not sproj.is_dir() or not any(sproj.iterdir()):
            continue
        target.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copytree(sproj, tproj, dirs_exist_ok=True)
            (target / ".migrated_from").write_text(str(src), encoding="utf-8")
        except OSError:
            pass
        break


_migrate(DATA)

try:
    (program_dir() / "data-location.txt").write_text(
        f"路径：{DATA}\n原因：{REASON}\n", encoding="utf-8")
except OSError:
    pass

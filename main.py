"""Hanakara · 桌面版入口。

用法：
    python main.py             正常启动
    python main.py --self-test 离屏自检（打包后用来验证运行时完整）
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _install_qt_message_filter() -> None:
    """过滤 Qt 6.10 + 像素字号 QSS 产生的无害 QFont 提示。

    Qt 6.10 / PySide6 6.10 在 Windows 上处理由样式表指定的像素字号字体时，
    可能向控制台刷出 "QFont::setPointSize: Point size <= 0 (-1)"（字号被忽略，
    不影响界面与渲染）。这里只拦这一条已知噪音，其余 Qt 消息照常输出。
    """
    from PySide6.QtCore import qInstallMessageHandler

    def _handler(_mode, context, message) -> None:
        text = str(message)
        if text.startswith("QFont::setPointSize: Point size <= 0"):
            return
        category = str(getattr(context, "category", "") or "")
        prefix = f"{category}: " if category and category != "default" else ""
        try:
            sys.stderr.write(prefix + text + "\n")
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass

    qInstallMessageHandler(_handler)


def main() -> int:
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--self-test", action="store_true", help="离屏启动并立即退出")
    ap.add_argument("--screenshot", default=None, help="离屏渲染一张界面截图到指定路径")
    ap.add_argument("--demo", action="store_true", help="截图前载入示例歌词")
    ap.add_argument("--step", default=None,
                    help="截图前切到指定步骤：edit/reading/autoalign/align/sub/render")
    args, _ = ap.parse_known_args()

    if args.self_test or args.screenshot:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow
    from ui.theme import apply_theme

    _install_qt_message_filter()
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("Hanakara")
    app.setOrganizationName("Hanakara")

    icon = ROOT / "resources" / "icon.png"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))

    apply_theme(app)
    win = MainWindow()
    win.show()
    app.processEvents()

    if args.demo:
        from core import projects
        if win.project is None:
            p = projects.create("雨", "傘村トータ", {"kind": "local", "path": ""})
            win._open_project(p["id"])
        win._load_sample()
        app.processEvents()
    if args.step:
        win.show_step(args.step)
        app.processEvents()

    if args.self_test:
        import tempfile
        import traceback
        from pathlib import Path

        log = Path(tempfile.gettempdir()) / "kara-selftest.txt"
        try:
            from array import array

            from core.convert import to_traditional
            from core.reading import annotate
            converted = to_traditional("头发和面条")
            annotated = annotate("今、雨　降る、止む")
            reading_ok = "{今|いま}" in annotated and "{雨|あめ}" in annotated
            from core import audio as audio_mod
            from core import template as tpl
            from core import preview as pv
            from core import render as rnd
            tool = tpl.toolchain_info()
            ffmpeg = pv.ffmpeg_path() or ""
            render_tool = rnd.toolchain_info()
            # ④ 波形金字塔：打包后必须走 numpy 快路径，否则进页面会慢十几倍。
            np_ok = audio_mod.numpy_available()
            levels = audio_mod.build_pyramid(
                array("h", [0, 1000, -1000, 2000, -2000, 500] * 3000))
            pyramid_ok = bool(levels) and all(lv.get("count") for lv in levels)
            log.write_text(
                f"out={converted!r}\nreading={annotated!r}\nok={reading_ok}\n"
                f"templater={tool}\nffmpeg={ffmpeg}\nrender={render_tool}\n"
                f"numpy={np_ok}\npyramid={pyramid_ok}\n",
                encoding="utf-8")
            if converted not in ("頭髮和麵條", "頭髮和麪條") or not reading_ok:
                return 2
            if not tool.get("ok"):
                return 4
            if not render_tool.get("ok"):
                return 6
            if not (np_ok and pyramid_ok):
                return 8
        except Exception:
            log.write_text(traceback.format_exc(), encoding="utf-8")
            return 3
        win.close()
        print("self-test ok")
        return 0

    if args.screenshot:
        from PySide6.QtCore import QTimer

        def shoot() -> None:
            win.grab().save(args.screenshot)
            print(f"saved {args.screenshot}")
            app.quit()

        QTimer.singleShot(700, shoot)
        app.exec()
        return 0

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

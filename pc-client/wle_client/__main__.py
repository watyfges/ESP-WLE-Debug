"""Application entry point for ``python -m wle_client`` and the packaged EXE."""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

from .version import APP_NAME, APP_ORGANIZATION, APP_TITLE, APP_VERSION


def _apply_appearance(app) -> None:
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication

    from .resources import asset_path
    from .style import STYLE_SHEET

    QApplication.setStyle("Fusion")
    families = set(QFontDatabase.families())
    preferred = next(
        (
            name
            for name in (
                "Microsoft YaHei UI",
                "Microsoft YaHei",
                "Noto Sans SC",
                "DengXian",
                "SimHei",
                "Segoe UI",
            )
            if name in families
        ),
        "Sans Serif",
    )
    font = QFont(preferred, 10)
    app.setFont(font)
    app.setStyleSheet(STYLE_SHEET)
    icon_path = asset_path("app.ico")
    if icon_path.exists():
        from PySide6.QtGui import QIcon

        app.setWindowIcon(QIcon(str(icon_path)))


def _run_smoke_test(result_path: str) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from .main_window import MainWindow, PAGE_INFO
    from .resources import asset_path

    report: dict[str, object] = {"ok": False, "version": APP_VERSION}
    app = QApplication.instance() or QApplication([sys.argv[0]])
    window = None
    try:
        _apply_appearance(app)
        window = MainWindow(auto_scan=False, use_shared_memory=False)
        window.show()
        for _ in range(4):
            app.processEvents()
        for key in PAGE_INFO:
            window.set_page(key)
            app.processEvents()
        driver = asset_path("CMSIS_DAP.dll")
        report.update(
            {
                "ok": True,
                "title": window.windowTitle(),
                "pages": window.stack.count(),
                "driver_bytes": driver.stat().st_size if driver.exists() else 0,
                "width": window.width(),
                "height": window.height(),
            }
        )
    except Exception as exc:
        report["error"] = f"{exc.__class__.__name__}: {exc}"
        report["traceback"] = traceback.format_exc()
    finally:
        if window is not None:
            window.close()
            app.processEvents()
    try:
        Path(result_path).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass
    return 0 if report.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if "--smoke-test" in arguments:
        index = arguments.index("--smoke-test")
        if index + 1 >= len(arguments):
            return 2
        return _run_smoke_test(arguments[index + 1])

    from PySide6.QtWidgets import QApplication, QMessageBox

    from .main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName(APP_ORGANIZATION)
    app.setApplicationDisplayName(APP_TITLE)
    _apply_appearance(app)

    def handle_exception(exc_type, exc_value, exc_tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            log_path = Path(os.environ.get("TEMP", str(Path.home()))) / "ESP-WLE-Client-error.log"
            log_path.write_text(text, encoding="utf-8")
        except OSError:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)
        try:
            QMessageBox.critical(
                None,
                "ESP-WLE-Debug 遇到错误",
                f"客户端出现未处理的错误：\n{exc_value}\n\n详细信息已尝试写入临时目录。",
            )
        except Exception:
            pass

    sys.excepthook = handle_exception
    window = MainWindow(auto_scan=True)
    window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())

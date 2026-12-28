"""Entry point for 星穹瞬行 · StarRail FlashCUA."""

from __future__ import annotations

import ctypes
import sys

from starrail_cua.win32_input import enable_dpi_awareness


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "1232RvE.StarRailFlashCUA.Desktop.1"
        )
    except Exception:
        pass


def main() -> int:
    # Must set Per-Monitor V2 DPI awareness BEFORE creating QApplication!
    enable_dpi_awareness()
    _set_windows_app_id()

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from starrail_cua.config import AppConfig, get_asset_path
    from starrail_cua.prompts import PromptLibrary
    from starrail_cua.ui.studio_window import StudioWindow

    app = QApplication(sys.argv)
    app.setApplicationName("StarRailFlashCUA")
    icon_path = get_asset_path("assets/icon.ico")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    config = AppConfig.load()
    prompts = PromptLibrary()

    win = StudioWindow(config, prompts)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

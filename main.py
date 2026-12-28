"""Entry point for 星穹瞬行 · StarRail FlashCUA."""

from __future__ import annotations

import sys

from starrail_cua.win32_input import enable_dpi_awareness


def main() -> int:
    # Must set Per-Monitor V2 DPI awareness BEFORE creating QApplication!
    enable_dpi_awareness()

    from PySide6.QtWidgets import QApplication
    from starrail_cua.config import AppConfig
    from starrail_cua.prompts import PromptLibrary
    from starrail_cua.ui.studio_window import StudioWindow

    app = QApplication(sys.argv)
    app.setApplicationName("StarRailFlashCUA")

    config = AppConfig.load()
    prompts = PromptLibrary()

    win = StudioWindow(config, prompts)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

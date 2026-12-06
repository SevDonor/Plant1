"""Entry point for Smart Plant Companion (A.Plant Desktop v2)."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from aplant.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Smart Plant Companion")
    app.setOrganizationName("A.Plant")

    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

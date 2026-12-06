"""Entrypoint for A.Plant Soil Moisture & Two-Point Calibration Desktop UI."""

from __future__ import annotations

import argparse
import ctypes
import sys

from app.main_window import SoilMoistureApp


def _enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A.Plant Soil Moisture & Calibration UI")
    parser.add_argument(
        "--no-sim",
        action="store_true",
        help="Khởi động ở chế độ chờ kết nối COM thật, tắt Giả lập mặc định.",
    )
    args = parser.parse_args(argv)

    _enable_windows_dpi_awareness()
    app = SoilMoistureApp(start_simulator=not args.no_sim)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

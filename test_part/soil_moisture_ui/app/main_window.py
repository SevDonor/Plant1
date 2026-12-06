"""Main Tkinter application window for A.Plant Soil Moisture & Two-Point Calibration UI."""

from __future__ import annotations

import collections
import csv
import json
import queue
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Optional

from .calibration_manager import (
    CalibrationProfileStore,
    StabilityAnalyzer,
    evaluate_calibration_quality,
)
from .constants import (
    ACCENT_AMBER,
    ACCENT_GREEN,
    ACCENT_PURPLE,
    ACCENT_RED,
    ACCENT_WATER,
    ADC_MAX,
    ADC_MIN,
    BAUD_OPTIONS,
    BG_CARD,
    BG_DARK_WELL,
    BG_INP,
    BG_ROOT,
    BG_SURFACE,
    BORDER,
    DEFAULT_BAUD,
    DEFAULT_DRY_ADC,
    DEFAULT_TEL_MS,
    DEFAULT_THRESHOLD_PCT,
    DEFAULT_WET_ADC,
    FG_DIM,
    FG_MAIN,
    FG_SUB,
    SIM_PRESETS,
    SOIL_ADC_PIN,
    TEL_MS_PRESETS,
    THRESHOLD_MAX,
    THRESHOLD_MIN,
)
from .models import (
    CalibrationProfile,
    SoilTelemetry,
    StabilityStats,
    adc_to_estimated_mv,
    compute_soil_pct,
    evaluate_sensor_health,
)
from .serial_client import SerialWorker, SimulatorEngine, telemetry_from_dict
from .widgets import (
    CalibrationCurveCanvas,
    LiveSoilChartCanvas,
    SoilMoistureGaugeCanvas,
    StabilityBarCanvas,
)


class SoilMoistureApp(tk.Tk):
    """Dedicated Desktop UI for ESP32-S3 Capacitive Soil Moisture Sensor & Calibration."""

    AUTO_CALIB_TARGET_SAMPLES = 15

    def __init__(self, start_simulator: bool = True) -> None:
        super().__init__()
        self.title("A.Plant · Cảm Biến Độ Ẩm Đất & Hiệu Chuẩn 2 Điểm (ESP32-S3 GPIO 3)")
        self.geometry("1360x820")
        self.minsize(1160, 720)
        self.configure(bg=BG_ROOT)

        self.base_dir = Path(__file__).resolve().parent.parent
        self.profile_store = CalibrationProfileStore(self.base_dir / "profiles.json")
        self.stability = StabilityAnalyzer()

        self.rx_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self.worker = SerialWorker(self.rx_queue)
        self.simulator = SimulatorEngine()

        self.sim_enabled: bool = bool(start_simulator)
        self.chart_paused: bool = False
        self.fast_cal_mode: bool = False
        self.compare_profile_enabled: bool = True

        self.tel_interval_ms: int = DEFAULT_TEL_MS
        self._last_sim_tick: float = 0.0
        self._poll_job: Optional[str] = None
        self._sim_job: Optional[str] = None
        self._closed: bool = False

        # Wizard state
        self._dry_captured: bool = False
        self._wet_captured: bool = False
        self._auto_calib_mode: Optional[str] = None  # None | "DRY" | "WET"
        self._auto_calib_samples: list[int] = []

        # History for CSV export
        self.csv_rows: collections.deque[SoilTelemetry] = collections.deque(maxlen=3600)

        # Latest telemetry snapshot
        self.latest_tel = SoilTelemetry(
            timestamp=time.time(),
            soil_pct=55.0,
            soil_adc=2045,
            soil_mv=1648,
            soil_dry_adc=DEFAULT_DRY_ADC,
            soil_wet_adc=DEFAULT_WET_ADC,
            threshold_pct=DEFAULT_THRESHOLD_PCT,
            tank_ok=True,
            pump_on=False,
            pump_phase="IDLE",
            pump_mode="AUTO",
            consecutive_cycles=0,
            daily_cycles=0,
            err_codes=0,
            uptime_ms=0,
            source="SIMULATOR" if start_simulator else "OFFLINE",
        )

        # Tk variables
        self.var_port = tk.StringVar()
        self.var_baud = tk.StringVar(value=str(DEFAULT_BAUD))
        self.var_tel_ms = tk.StringVar(value=TEL_MS_PRESETS[2][0])
        self.var_sim_adc = tk.IntVar(value=2050)
        self.var_sim_noise = tk.StringVar(value="Vừa (6)")
        self.var_threshold = tk.IntVar(value=DEFAULT_THRESHOLD_PCT)
        self.var_compare_profile = tk.BooleanVar(value=True)
        self.var_calc_dry = tk.StringVar(value=str(DEFAULT_DRY_ADC))
        self.var_calc_wet = tk.StringVar(value=str(DEFAULT_WET_ADC))
        self.var_calc_adc = tk.StringVar(value="2050")
        self.var_cmd_entry = tk.StringVar()

        self._configure_ttk_style()
        self._build_ui()
        self._refresh_ports()
        self._reload_profile_list()
        self._update_simulator_banner_visibility()
        self._sync_threshold_controls(self.latest_tel.threshold_pct)
        self._apply_telemetry(self.latest_tel, append_chart=False)
        self._recompute_quick_calc()

        if self.sim_enabled:
            self._log_line("SYS", "Khởi động ở chế độ Giả lập (Simulator). Bạn có thể kéo thanh ADC để thử hiệu chuẩn ngay.")
        else:
            self._log_line("SYS", "Sẵn sàng. Chọn cổng COM của ESP32-S3 và nhấn Kết nối.")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_job = self.after(60, self._poll_rx_queue)
        self._sim_job = self.after(50, self._sim_loop)

    # ------------------------------------------------------------------
    # Styling & Small Widget Builders
    # ------------------------------------------------------------------
    def _configure_ttk_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "TCombobox",
            fieldbackground=BG_INP,
            background=BG_INP,
            foreground=FG_MAIN,
            bordercolor=BORDER,
            arrowcolor=FG_MAIN,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", BG_INP)],
            foreground=[("readonly", FG_MAIN)],
        )
        style.configure("Dark.TNotebook", background=BG_CARD, borderwidth=0, tabmargins=[2, 2, 2, 0])
        style.configure(
            "Dark.TNotebook.Tab",
            background=BG_INP,
            foreground=FG_DIM,
            padding=[10, 6],
            font=("Segoe UI", 9, "bold"),
            borderwidth=0,
        )
        style.map(
            "Dark.TNotebook.Tab",
            background=[("selected", BG_SURFACE)],
            foreground=[("selected", ACCENT_WATER)],
        )
        style.configure(
            "Soil.Horizontal.TProgressbar",
            troughcolor=BG_DARK_WELL,
            background=ACCENT_WATER,
            bordercolor=BORDER,
            lightcolor=ACCENT_WATER,
            darkcolor=ACCENT_WATER,
        )

    def _make_card(self, parent: tk.Widget, title: str, accent: str = ACCENT_WATER) -> tk.Frame:
        outer = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        header = tk.Frame(outer, bg=BG_CARD)
        header.pack(fill="x", padx=12, pady=(9, 6))
        tk.Frame(header, bg=accent, width=4, height=15).pack(side="left", padx=(0, 8))
        tk.Label(
            header,
            text=title,
            bg=BG_CARD,
            fg=FG_MAIN,
            font=("Segoe UI", 10, "bold"),
        ).pack(side="left")
        body = tk.Frame(outer, bg=BG_CARD)
        body.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        outer.header = header  # type: ignore[attr-defined]
        outer.body = body  # type: ignore[attr-defined]
        return outer

    def _btn(
        self,
        parent: tk.Widget,
        text: str,
        cmd,
        bg: str = BG_INP,
        fg: str = FG_MAIN,
        font=("Segoe UI", 9, "bold"),
        padx: int = 10,
        pady: int = 5,
    ) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg=fg,
            activebackground=bg,
            activeforeground=fg,
            relief="flat",
            bd=0,
            padx=padx,
            pady=pady,
            cursor="hand2",
            font=font,
            highlightbackground=BORDER,
            highlightthickness=1,
        )

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self._build_top_bar()
        self._build_simulator_bar()

        main = tk.Frame(self, bg=BG_ROOT)
        main.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        main.grid_columnconfigure(0, minsize=330, weight=0)
        main.grid_columnconfigure(1, weight=1)
        main.grid_columnconfigure(2, minsize=420, weight=0)
        main.grid_rowconfigure(0, weight=1)

        left_col = tk.Frame(main, bg=BG_ROOT)
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        center_col = tk.Frame(main, bg=BG_ROOT)
        center_col.grid(row=0, column=1, sticky="nsew", padx=(0, 8))

        right_col = tk.Frame(main, bg=BG_ROOT)
        right_col.grid(row=0, column=2, sticky="nsew")

        self._build_left_column(left_col)
        self._build_center_column(center_col)
        self._build_right_column(right_col)

    def _build_top_bar(self) -> None:
        bar = tk.Frame(self, bg=BG_SURFACE, highlightbackground=BORDER, highlightthickness=1)
        bar.pack(fill="x", padx=10, pady=(10, 6))

        inner = tk.Frame(bar, bg=BG_SURFACE)
        inner.pack(fill="x", padx=12, pady=8)

        # Left brand
        brand = tk.Frame(inner, bg=BG_SURFACE)
        brand.pack(side="left")
        tk.Label(
            brand,
            text="A.PLANT · CẢM BIẾN ĐỘ ẨM ĐẤT & HIỆU CHUẨN",
            bg=BG_SURFACE,
            fg=FG_MAIN,
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor="w")
        tk.Label(
            brand,
            text=f"Capacitive Soil v1.0 · GPIO {SOIL_ADC_PIN} (ADC1) · Chuẩn APLANT_UNIFIED_v2.0",
            bg=BG_SURFACE,
            fg=FG_DIM,
            font=("Segoe UI", 8),
        ).pack(anchor="w")

        # Right controls
        ctrl = tk.Frame(inner, bg=BG_SURFACE)
        ctrl.pack(side="right")

        self.cmb_port = ttk.Combobox(ctrl, textvariable=self.var_port, state="readonly", width=22)
        self.cmb_port.pack(side="left", padx=(0, 4))

        self.btn_refresh_ports = self._btn(ctrl, "↻", self._refresh_ports, padx=8, pady=4)
        self.btn_refresh_ports.pack(side="left", padx=(0, 4))

        self.cmb_baud = ttk.Combobox(
            ctrl,
            textvariable=self.var_baud,
            values=[str(b) for b in BAUD_OPTIONS],
            state="readonly",
            width=8,
        )
        self.cmb_baud.pack(side="left", padx=(0, 6))

        self.btn_connect = self._btn(
            ctrl, "Kết nối", self._toggle_serial_connection, bg="#0369A1", fg=FG_MAIN, padx=10, pady=4
        )
        self.btn_connect.pack(side="left", padx=(0, 6))

        self.btn_sim_toggle = self._btn(
            ctrl, "Giả lập", self._toggle_simulator, bg=ACCENT_PURPLE, fg=FG_MAIN, padx=10, pady=4
        )
        self.btn_sim_toggle.pack(side="left", padx=(0, 10))

        tk.Label(ctrl, text="Chu kỳ:", bg=BG_SURFACE, fg=FG_DIM, font=("Segoe UI", 8)).pack(side="left", padx=(0, 4))
        self.cmb_tel_ms = ttk.Combobox(
            ctrl,
            textvariable=self.var_tel_ms,
            values=[label for label, _ in TEL_MS_PRESETS],
            state="readonly",
            width=18,
        )
        self.cmb_tel_ms.bind("<<ComboboxSelected>>", self._on_tel_ms_selected)
        self.cmb_tel_ms.pack(side="left", padx=(0, 6))

        self.btn_tel_now = self._btn(ctrl, "Đọc ngay", lambda: self._send_command("TEL_NOW"), padx=8, pady=4)
        self.btn_tel_now.pack(side="left", padx=(0, 4))

        self.btn_info = self._btn(ctrl, "INFO", lambda: self._send_command("INFO"), padx=8, pady=4)
        self.btn_info.pack(side="left", padx=(0, 8))

        self.lbl_source_pill = tk.Label(
            ctrl,
            text="SIMULATOR",
            bg="#2E1065",
            fg="#E9D5FF",
            font=("Consolas", 9, "bold"),
            padx=10,
            pady=4,
            highlightbackground=ACCENT_PURPLE,
            highlightthickness=1,
        )
        self.lbl_source_pill.pack(side="left")

    def _build_simulator_bar(self) -> None:
        self.sim_bar = tk.Frame(self, bg="#17152B", highlightbackground=ACCENT_PURPLE, highlightthickness=1)
        row = tk.Frame(self.sim_bar, bg="#17152B")
        row.pack(fill="x", padx=12, pady=6)

        tk.Label(
            row,
            text="MÔ PHỎNG CẢM BIẾN:",
            bg="#17152B",
            fg="#D8B4FE",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=(0, 8))

        self.sld_sim_adc = tk.Scale(
            row,
            from_=ADC_MIN,
            to=ADC_MAX,
            orient="horizontal",
            variable=self.var_sim_adc,
            command=self._on_sim_slider_changed,
            bg="#17152B",
            fg=FG_MAIN,
            troughcolor=BG_DARK_WELL,
            activebackground=ACCENT_PURPLE,
            highlightthickness=0,
            length=220,
            showvalue=False,
        )
        self.sld_sim_adc.pack(side="left", padx=(0, 6))

        self.lbl_sim_adc = tk.Label(
            row,
            text="ADC 2050",
            bg="#17152B",
            fg=ACCENT_WATER,
            font=("Consolas", 9, "bold"),
            width=9,
        )
        self.lbl_sim_adc.pack(side="left", padx=(0, 8))

        for label, adc_val in SIM_PRESETS:
            b = self._btn(
                row,
                label,
                lambda v=adc_val: self._apply_sim_preset(v),
                bg=BG_INP,
                fg=FG_SUB,
                font=("Segoe UI", 8, "bold"),
                padx=7,
                pady=3,
            )
            b.pack(side="left", padx=2)

        tk.Label(row, text="Nhiễu:", bg="#17152B", fg=FG_DIM, font=("Segoe UI", 8)).pack(side="left", padx=(10, 4))
        self.cmb_sim_noise = ttk.Combobox(
            row,
            textvariable=self.var_sim_noise,
            values=["Thấp (2)", "Vừa (6)", "Cao (22)"],
            state="readonly",
            width=9,
        )
        self.cmb_sim_noise.bind("<<ComboboxSelected>>", self._on_sim_noise_selected)
        self.cmb_sim_noise.pack(side="left")

    def _build_left_column(self, parent: tk.Frame) -> None:
        # Card 1: Gauge + Sensor Health
        card_gauge = self._make_card(parent, "ĐỘ ẨM ĐẤT HIỆN TẠI", ACCENT_WATER)
        card_gauge.pack(fill="x", pady=(0, 8))

        self.gauge = SoilMoistureGaugeCanvas(card_gauge.body, width=290, height=205)  # type: ignore[attr-defined]
        self.gauge.pack(fill="x")

        self.lbl_health_banner = tk.Label(
            card_gauge.body,  # type: ignore[attr-defined]
            text="● Cảm biến hoạt động ổn định trong dải hiệu chuẩn",
            bg="#112B22",
            fg=ACCENT_GREEN,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
            justify="left",
            wraplength=290,
            padx=8,
            pady=6,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.lbl_health_banner.pack(fill="x", pady=(6, 0))

        # Card 2: 6 Live Metrics + Stability Bar
        card_metrics = self._make_card(parent, "THÔNG SỐ CẢM BIẾN & ĐỘ ỔN ĐỊNH", ACCENT_GREEN)
        card_metrics.pack(fill="x", pady=(0, 8))

        grid = tk.Frame(card_metrics.body, bg=BG_CARD)  # type: ignore[attr-defined]
        grid.pack(fill="x", pady=(0, 6))
        grid.grid_columnconfigure(0, weight=1)
        grid.grid_columnconfigure(1, weight=1)

        self.metric_labels: dict[str, tk.Label] = {}
        metric_defs = [
            ("adc", "Raw ADC (MA16)", "2045"),
            ("mv", "Điện áp (mV)", "1648 mV"),
            ("dry", "Mốc Khô 0%", "3200"),
            ("wet", "Mốc Ướt 100%", "1100"),
            ("span", "Biên độ Span", "2100 ADC"),
            ("res", "Độ mịn quy đổi", "21.0 ADC/%"),
        ]
        for idx, (key, title, default_val) in enumerate(metric_defs):
            box = tk.Frame(grid, bg=BG_DARK_WELL, highlightbackground=BORDER, highlightthickness=1)
            box.grid(row=idx // 2, column=idx % 2, sticky="ew", padx=3, pady=3)
            tk.Label(box, text=title, bg=BG_DARK_WELL, fg=FG_DIM, font=("Segoe UI", 8)).pack(anchor="w", padx=7, pady=(4, 0))
            lbl_val = tk.Label(box, text=default_val, bg=BG_DARK_WELL, fg=FG_MAIN, font=("Consolas", 10, "bold"))
            lbl_val.pack(anchor="w", padx=7, pady=(0, 4))
            self.metric_labels[key] = lbl_val

        self.stability_bar = StabilityBarCanvas(card_metrics.body, height=48)  # type: ignore[attr-defined]
        self.stability_bar.pack(fill="x", pady=(2, 0))

        # Card 3: Watering Threshold & P3 summary
        card_thr = self._make_card(parent, "NGƯỠNG TỰ TƯỚI & THỦY LỢI P3", ACCENT_AMBER)
        card_thr.pack(fill="both", expand=True)

        thr_row = tk.Frame(card_thr.body, bg=BG_CARD)  # type: ignore[attr-defined]
        thr_row.pack(fill="x", pady=(0, 6))
        tk.Label(thr_row, text="Ngưỡng kích tưới (%):", bg=BG_CARD, fg=FG_SUB, font=("Segoe UI", 9)).pack(side="left")

        self.spn_threshold = tk.Spinbox(
            thr_row,
            from_=THRESHOLD_MIN,
            to=THRESHOLD_MAX,
            textvariable=self.var_threshold,
            width=5,
            bg=BG_INP,
            fg=ACCENT_AMBER,
            buttonbackground=BG_INP,
            insertbackground=FG_MAIN,
            font=("Consolas", 10, "bold"),
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.spn_threshold.pack(side="right")

        self.sld_threshold = tk.Scale(
            card_thr.body,  # type: ignore[attr-defined]
            from_=THRESHOLD_MIN,
            to=THRESHOLD_MAX,
            orient="horizontal",
            variable=self.var_threshold,
            bg=BG_CARD,
            fg=FG_MAIN,
            troughcolor=BG_DARK_WELL,
            activebackground=ACCENT_AMBER,
            highlightthickness=0,
            showvalue=False,
        )
        self.sld_threshold.pack(fill="x", pady=(0, 6))

        self.btn_save_threshold = self._btn(
            card_thr.body,  # type: ignore[attr-defined]
            "Lưu Ngưỡng xuống ESP32 (THRESH)",
            self._apply_threshold_to_device,
            bg="#B45309",
            fg=FG_MAIN,
            pady=6,
        )
        self.btn_save_threshold.pack(fill="x", pady=(0, 8))

        self.lbl_p3_summary = tk.Label(
            card_thr.body,  # type: ignore[attr-defined]
            text="Bơm: TẮT (IDLE) · Bình XKC: ĐỦ NƯỚC · Chu kỳ lỗi: 0/5",
            bg=BG_DARK_WELL,
            fg=FG_SUB,
            font=("Consolas", 8),
            anchor="w",
            justify="left",
            wraplength=290,
            padx=8,
            pady=6,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.lbl_p3_summary.pack(fill="x")

    def _build_center_column(self, parent: tk.Frame) -> None:
        parent.grid_rowconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)
        parent.grid_columnconfigure(0, weight=1)

        # Card 4: Characteristic Curve
        card_curve = self._make_card(parent, "ĐƯỜNG ĐẶC TUYẾN NGƯỢC (ADC ↔ ĐỘ ẨM %)", ACCENT_WATER)
        card_curve.grid(row=0, column=0, sticky="nsew", pady=(0, 8))

        legend_row = tk.Frame(card_curve.body, bg=BG_CARD)  # type: ignore[attr-defined]
        legend_row.pack(fill="x", pady=(0, 6))
        tk.Label(legend_row, text="━ ESP32 hiện tại", bg=BG_CARD, fg=ACCENT_WATER, font=("Segoe UI", 8, "bold")).pack(
            side="left", padx=(0, 10)
        )
        tk.Label(legend_row, text="╍ Hồ sơ so sánh", bg=BG_CARD, fg=ACCENT_PURPLE, font=("Segoe UI", 8, "bold")).pack(
            side="left", padx=(0, 10)
        )
        tk.Label(legend_row, text="● Điểm LIVE", bg=BG_CARD, fg=ACCENT_GREEN, font=("Segoe UI", 8, "bold")).pack(
            side="left"
        )
        self.chk_compare_profile = tk.Checkbutton(
            legend_row,
            text="So sánh hồ sơ đang chọn",
            variable=self.var_compare_profile,
            command=self._on_compare_toggle,
            bg=BG_CARD,
            fg=FG_SUB,
            selectcolor=BG_INP,
            activebackground=BG_CARD,
            activeforeground=FG_MAIN,
            font=("Segoe UI", 8),
        )
        self.chk_compare_profile.pack(side="right")

        self.curve_canvas = CalibrationCurveCanvas(card_curve.body, height=230)  # type: ignore[attr-defined]
        self.curve_canvas.pack(fill="both", expand=True)

        # Card 5: Live Time-Series Chart
        card_chart = self._make_card(parent, "BIỂU ĐỒ TÍN HIỆU THỜI GIAN THỰC", ACCENT_GREEN)
        card_chart.grid(row=1, column=0, sticky="nsew")

        toolbar = tk.Frame(card_chart.body, bg=BG_CARD)  # type: ignore[attr-defined]
        toolbar.pack(fill="x", pady=(0, 6))

        self.channel_btns: dict[str, tk.Button] = {}
        for ch_key, ch_label in (("pct", "Độ ẩm %"), ("adc", "Raw ADC"), ("mv", "Điện áp mV")):
            b = self._btn(
                toolbar,
                ch_label,
                lambda k=ch_key: self._set_chart_channel(k),
                padx=8,
                pady=3,
                font=("Segoe UI", 8, "bold"),
            )
            b.pack(side="left", padx=(0, 4))
            self.channel_btns[ch_key] = b

        self.btn_export_csv = self._btn(
            toolbar, "💾 Xuất CSV", self._export_csv, padx=8, pady=3, font=("Segoe UI", 8, "bold")
        )
        self.btn_export_csv.pack(side="right")

        self.btn_clear_chart = self._btn(
            toolbar, "🗑 Xóa", self._clear_chart, padx=8, pady=3, font=("Segoe UI", 8, "bold")
        )
        self.btn_clear_chart.pack(side="right", padx=(0, 4))

        self.btn_pause_chart = self._btn(
            toolbar, "⏸ Tạm dừng", self._toggle_chart_pause, padx=8, pady=3, font=("Segoe UI", 8, "bold")
        )
        self.btn_pause_chart.pack(side="right", padx=(0, 4))

        self.live_chart = LiveSoilChartCanvas(card_chart.body, height=230)  # type: ignore[attr-defined]
        self.live_chart.pack(fill="both", expand=True)
        self._set_chart_channel("pct")

    def _build_right_column(self, parent: tk.Frame) -> None:
        card = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="both", expand=True)

        self.notebook = ttk.Notebook(card, style="Dark.TNotebook")
        self.notebook.pack(fill="both", expand=True, padx=6, pady=6)

        self.tab_wizard = tk.Frame(self.notebook, bg=BG_SURFACE)
        self.tab_profiles = tk.Frame(self.notebook, bg=BG_SURFACE)
        self.tab_serial = tk.Frame(self.notebook, bg=BG_SURFACE)

        self.notebook.add(self.tab_wizard, text="Hiệu chuẩn 2 điểm (Wizard)")
        self.notebook.add(self.tab_profiles, text="Hồ sơ & Mô phỏng")
        self.notebook.add(self.tab_serial, text="Nhật ký Serial")

        self._build_wizard_tab(self.tab_wizard)
        self._build_profiles_tab(self.tab_profiles)
        self._build_serial_tab(self.tab_serial)

    def _build_wizard_tab(self, parent: tk.Frame) -> None:
        wrap = tk.Frame(parent, bg=BG_SURFACE)
        wrap.pack(fill="both", expand=True, padx=10, pady=10)

        # Step indicator row
        step_row = tk.Frame(wrap, bg=BG_SURFACE)
        step_row.pack(fill="x", pady=(0, 8))
        self.lbl_step1_pill = self._make_step_pill(step_row, "1. Khô 0%")
        self.lbl_step2_pill = self._make_step_pill(step_row, "2. Ướt 100%")
        self.lbl_step3_pill = self._make_step_pill(step_row, "3. Kiểm chứng")

        # Fast calibration sampling bar
        fast_box = tk.Frame(wrap, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        fast_box.pack(fill="x", pady=(0, 8))
        fast_in = tk.Frame(fast_box, bg=BG_CARD)
        fast_in.pack(fill="x", padx=9, pady=7)
        tk.Label(
            fast_in,
            text="Tốc độ lấy mẫu hiệu chuẩn:",
            bg=BG_CARD,
            fg=FG_SUB,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")
        self.btn_fast_cal = self._btn(
            fast_in,
            "⚡ Bật nhanh 100 ms",
            self._toggle_fast_cal_mode,
            bg="#1E3A5F",
            fg=ACCENT_WATER,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=3,
        )
        self.btn_fast_cal.pack(side="right")

        # Step 1: DRY 0%
        s1 = tk.Frame(wrap, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        s1.pack(fill="x", pady=(0, 8))
        s1_in = tk.Frame(s1, bg=BG_CARD)
        s1_in.pack(fill="x", padx=10, pady=8)
        tk.Label(
            s1_in,
            text="Bước 1 — Chốt mốc KHÔ 0% (CAL_DRY)",
            bg=BG_CARD,
            fg=ACCENT_RED,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w")
        tk.Label(
            s1_in,
            text="Lau thật khô đầu dò hoặc để ngoài không khí sạch. Chờ độ lệch chuẩn σ ổn định rồi chốt mốc 0%.",
            bg=BG_CARD,
            fg=FG_DIM,
            font=("Segoe UI", 8),
            wraplength=360,
            justify="left",
        ).pack(anchor="w", pady=(2, 5))
        self.lbl_wiz_dry_live = tk.Label(
            s1_in,
            text="Hiện tại: ADC 2045 · Mốc Dry đang lưu: 3200",
            bg=BG_DARK_WELL,
            fg=FG_MAIN,
            font=("Consolas", 8, "bold"),
            padx=6,
            pady=4,
            anchor="w",
        )
        self.lbl_wiz_dry_live.pack(fill="x", pady=(0, 6))
        s1_btns = tk.Frame(s1_in, bg=BG_CARD)
        s1_btns.pack(fill="x")
        self.btn_wait_dry = self._btn(
            s1_btns,
            "Chờ ổn định & Chốt Khô 0%",
            lambda: self._start_auto_calib("DRY"),
            bg="#991B1B",
            fg=FG_MAIN,
            font=("Segoe UI", 8, "bold"),
        )
        self.btn_wait_dry.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.btn_now_dry = self._btn(
            s1_btns,
            "Chốt ngay CAL_DRY",
            self._capture_dry_now,
            bg=BG_INP,
            fg=FG_SUB,
            font=("Segoe UI", 8, "bold"),
        )
        self.btn_now_dry.pack(side="left")

        # Step 2: WET 100%
        s2 = tk.Frame(wrap, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        s2.pack(fill="x", pady=(0, 8))
        s2_in = tk.Frame(s2, bg=BG_CARD)
        s2_in.pack(fill="x", padx=10, pady=8)
        tk.Label(
            s2_in,
            text="Bước 2 — Chốt mốc ƯỚT 100% (CAL_WET)",
            bg=BG_CARD,
            fg=ACCENT_WATER,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w")
        tk.Label(
            s2_in,
            text="Nhúng phần bản đo vào cốc nước hoặc đất bão hòa nước tới vạch cảnh báo (KHÔNG ngập phần linh kiện điện tử ở đầu board).",
            bg=BG_CARD,
            fg=FG_DIM,
            font=("Segoe UI", 8),
            wraplength=360,
            justify="left",
        ).pack(anchor="w", pady=(2, 5))
        self.lbl_wiz_wet_live = tk.Label(
            s2_in,
            text="Hiện tại: ADC 2045 · Mốc Wet đang lưu: 1100",
            bg=BG_DARK_WELL,
            fg=FG_MAIN,
            font=("Consolas", 8, "bold"),
            padx=6,
            pady=4,
            anchor="w",
        )
        self.lbl_wiz_wet_live.pack(fill="x", pady=(0, 6))
        s2_btns = tk.Frame(s2_in, bg=BG_CARD)
        s2_btns.pack(fill="x")
        self.btn_wait_wet = self._btn(
            s2_btns,
            "Chờ ổn định & Chốt Ướt 100%",
            lambda: self._start_auto_calib("WET"),
            bg="#0369A1",
            fg=FG_MAIN,
            font=("Segoe UI", 8, "bold"),
        )
        self.btn_wait_wet.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.btn_now_wet = self._btn(
            s2_btns,
            "Chốt ngay CAL_WET",
            self._capture_wet_now,
            bg=BG_INP,
            fg=FG_SUB,
            font=("Segoe UI", 8, "bold"),
        )
        self.btn_now_wet.pack(side="left")

        # Auto-calibration capture progress row
        prog_box = tk.Frame(wrap, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        prog_box.pack(fill="x", pady=(0, 8))
        prog_in = tk.Frame(prog_box, bg=BG_CARD)
        prog_in.pack(fill="x", padx=10, pady=6)
        prog_top = tk.Frame(prog_in, bg=BG_CARD)
        prog_top.pack(fill="x", pady=(0, 4))
        self.lbl_auto_calib = tk.Label(
            prog_top,
            text="Tiến trình gom mẫu ổn định: Sẵn sàng",
            bg=BG_CARD,
            fg=FG_SUB,
            font=("Segoe UI", 8, "bold"),
        )
        self.lbl_auto_calib.pack(side="left")
        self.btn_cancel_auto = self._btn(
            prog_top,
            "Hủy",
            self._cancel_auto_calib,
            bg=BG_INP,
            fg=ACCENT_RED,
            font=("Segoe UI", 7, "bold"),
            padx=6,
            pady=2,
        )
        self.btn_cancel_auto.pack(side="right")
        self.btn_cancel_auto.configure(state="disabled")
        self.bar_auto_calib = ttk.Progressbar(
            prog_in, style="Soil.Horizontal.TProgressbar", maximum=self.AUTO_CALIB_TARGET_SAMPLES, value=0
        )
        self.bar_auto_calib.pack(fill="x")

        # Step 3: Verification & Quality
        s3 = tk.Frame(wrap, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        s3.pack(fill="x", pady=(0, 8))
        s3_in = tk.Frame(s3, bg=BG_CARD)
        s3_in.pack(fill="x", padx=10, pady=8)
        tk.Label(
            s3_in,
            text="Bước 3 — Kiểm chứng & Chấm điểm chất lượng dải đo",
            bg=BG_CARD,
            fg=ACCENT_GREEN,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w")
        self.lbl_cal_quality_title = tk.Label(
            s3_in,
            text="● Rất tốt · Span 2100 ADC (21.0 ADC / 1%)",
            bg=BG_CARD,
            fg=ACCENT_GREEN,
            font=("Consolas", 9, "bold"),
        )
        self.lbl_cal_quality_title.pack(anchor="w", pady=(3, 2))
        self.lbl_cal_quality_advice = tk.Label(
            s3_in,
            text="",
            bg=BG_CARD,
            fg=FG_DIM,
            font=("Segoe UI", 8),
            wraplength=360,
            justify="left",
        )
        self.lbl_cal_quality_advice.pack(anchor="w", pady=(0, 6))
        self.bar_verify = ttk.Progressbar(s3_in, style="Soil.Horizontal.TProgressbar", maximum=100, value=55)
        self.bar_verify.pack(fill="x")
        self.lbl_verify_pct = tk.Label(
            s3_in,
            text="Kiểm chứng trực tiếp: 55.0%",
            bg=BG_CARD,
            fg=FG_SUB,
            font=("Consolas", 8),
        )
        self.lbl_verify_pct.pack(anchor="e", pady=(3, 0))

        # NVS Reset
        self.btn_nvs_reset = self._btn(
            wrap,
            "↺ Khôi phục Mặc định NVS (NVS_RESET)",
            self._confirm_nvs_reset,
            bg="#3B161B",
            fg="#FCA5A5",
            font=("Segoe UI", 9, "bold"),
            pady=6,
        )
        self.btn_nvs_reset.pack(fill="x")

    def _make_step_pill(self, parent: tk.Frame, text: str) -> tk.Label:
        lbl = tk.Label(
            parent,
            text=text,
            bg=BG_INP,
            fg=FG_DIM,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=4,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        lbl.pack(side="left", fill="x", expand=True, padx=2)
        return lbl

    def _build_profiles_tab(self, parent: tk.Frame) -> None:
        wrap = tk.Frame(parent, bg=BG_SURFACE)
        wrap.pack(fill="both", expand=True, padx=10, pady=10)

        tk.Label(
            wrap,
            text="HỒ SƠ HIỆU CHUẨN THEO LOẠI ĐẤT (profiles.json)",
            bg=BG_SURFACE,
            fg=FG_MAIN,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", pady=(0, 4))

        list_frame = tk.Frame(wrap, bg=BG_DARK_WELL, highlightbackground=BORDER, highlightthickness=1)
        list_frame.pack(fill="x", pady=(0, 8))
        self.lst_profiles = tk.Listbox(
            list_frame,
            height=5,
            bg=BG_DARK_WELL,
            fg=FG_MAIN,
            selectbackground="#0369A1",
            selectforeground=FG_MAIN,
            borderwidth=0,
            highlightthickness=0,
            font=("Segoe UI", 9),
        )
        self.lst_profiles.pack(fill="x", padx=4, pady=4)
        self.lst_profiles.bind("<<ListboxSelect>>", lambda _e: self._on_profile_selected())

        self.lbl_profile_detail = tk.Label(
            wrap,
            text="Chọn một hồ sơ để xem chi tiết và so sánh đường đặc tuyến.",
            bg=BG_CARD,
            fg=FG_SUB,
            font=("Consolas", 8),
            anchor="w",
            justify="left",
            wraplength=370,
            padx=8,
            pady=7,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.lbl_profile_detail.pack(fill="x", pady=(0, 8))

        btn_grid = tk.Frame(wrap, bg=BG_SURFACE)
        btn_grid.pack(fill="x", pady=(0, 10))
        btn_grid.grid_columnconfigure(0, weight=1)
        btn_grid.grid_columnconfigure(1, weight=1)

        self._btn(
            btn_grid, "💾 Lưu mốc hiện tại", self._save_current_as_profile, bg="#166534", fg=FG_MAIN, font=("Segoe UI", 8, "bold")
        ).grid(row=0, column=0, sticky="ew", padx=(0, 4), pady=2)
        self._btn(
            btn_grid, "🎯 Áp dụng Ngưỡng tưới", self._apply_profile_threshold, bg="#B45309", fg=FG_MAIN, font=("Segoe UI", 8, "bold")
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0), pady=2)
        self._btn(
            btn_grid, "📤 Xuất JSON", self._export_profiles_json, font=("Segoe UI", 8, "bold")
        ).grid(row=1, column=0, sticky="ew", padx=(0, 4), pady=2)
        self._btn(
            btn_grid, "📥 Nhập JSON", self._import_profiles_json, font=("Segoe UI", 8, "bold")
        ).grid(row=1, column=1, sticky="ew", padx=(4, 0), pady=2)
        self._btn(
            btn_grid, "🗑 Xóa hồ sơ đang chọn", self._delete_selected_profile, bg="#3B161B", fg="#FCA5A5", font=("Segoe UI", 8, "bold")
        ).grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))

        # Quick Converter Calculator
        calc_box = tk.Frame(wrap, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        calc_box.pack(fill="both", expand=True)
        c_in = tk.Frame(calc_box, bg=BG_CARD)
        c_in.pack(fill="both", expand=True, padx=10, pady=8)
        tk.Label(
            c_in,
            text="BỘ TÍNH QUY ĐỔI ADC ↔ % NHANH (CÔNG THỨC FIRMWARE)",
            bg=BG_CARD,
            fg=ACCENT_WATER,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        form = tk.Frame(c_in, bg=BG_CARD)
        form.pack(fill="x", pady=(0, 6))
        for col, (lbl, var) in enumerate(
            (("Dry (0%):", self.var_calc_dry), ("Wet (100%):", self.var_calc_wet), ("ADC thử:", self.var_calc_adc))
        ):
            form.grid_columnconfigure(col, weight=1)
            tk.Label(form, text=lbl, bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).grid(row=0, column=col, sticky="w", padx=3)
            ent = tk.Entry(
                form,
                textvariable=var,
                bg=BG_INP,
                fg=FG_MAIN,
                insertbackground=FG_MAIN,
                relief="flat",
                font=("Consolas", 9, "bold"),
                highlightbackground=BORDER,
                highlightthickness=1,
            )
            ent.grid(row=1, column=col, sticky="ew", padx=3, pady=(2, 0))
            ent.bind("<KeyRelease>", lambda _e: self._recompute_quick_calc())

        self._btn(
            c_in,
            "Lấy thông số hiện tại của ESP32 vào bộ tính",
            self._fill_calc_from_live,
            font=("Segoe UI", 8, "bold"),
            pady=4,
        ).pack(fill="x", pady=(0, 6))

        self.lbl_calc_result = tk.Label(
            c_in,
            text="Kết quả: 54.8% · ~1652 mV · Span 2100 ADC",
            bg=BG_DARK_WELL,
            fg=ACCENT_GREEN,
            font=("Consolas", 9, "bold"),
            anchor="w",
            padx=8,
            pady=8,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.lbl_calc_result.pack(fill="x")

    def _build_serial_tab(self, parent: tk.Frame) -> None:
        wrap = tk.Frame(parent, bg=BG_SURFACE)
        wrap.pack(fill="both", expand=True, padx=10, pady=10)

        quick = tk.Frame(wrap, bg=BG_SURFACE)
        quick.pack(fill="x", pady=(0, 6))
        for cmd in ("PING", "INFO", "TEL_NOW", "CAL_DRY", "CAL_WET"):
            self._btn(
                quick,
                cmd,
                lambda c=cmd: self._send_command(c),
                font=("Consolas", 8, "bold"),
                padx=7,
                pady=3,
            ).pack(side="left", padx=(0, 4))

        log_frame = tk.Frame(wrap, bg=BG_DARK_WELL, highlightbackground=BORDER, highlightthickness=1)
        log_frame.pack(fill="both", expand=True, pady=(0, 6))

        self.txt_log = tk.Text(
            log_frame,
            bg=BG_DARK_WELL,
            fg=FG_SUB,
            font=("Consolas", 8),
            wrap="word",
            borderwidth=0,
            highlightthickness=0,
            state="disabled",
        )
        scroll = tk.Scrollbar(log_frame, command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.txt_log.pack(side="left", fill="both", expand=True, padx=6, pady=6)

        self.txt_log.tag_configure("TX", foreground=ACCENT_WATER)
        self.txt_log.tag_configure("ACK", foreground=ACCENT_GREEN)
        self.txt_log.tag_configure("EVT", foreground=ACCENT_AMBER)
        self.txt_log.tag_configure("ERR", foreground=ACCENT_RED)
        self.txt_log.tag_configure("SYS", foreground=ACCENT_PURPLE)
        self.txt_log.tag_configure("RAW", foreground=FG_DIM)

        cmd_row = tk.Frame(wrap, bg=BG_SURFACE)
        cmd_row.pack(fill="x")
        self.ent_cmd = tk.Entry(
            cmd_row,
            textvariable=self.var_cmd_entry,
            bg=BG_INP,
            fg=FG_MAIN,
            insertbackground=FG_MAIN,
            relief="flat",
            font=("Consolas", 9),
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.ent_cmd.pack(side="left", fill="x", expand=True, padx=(0, 6), ipady=4)
        self.ent_cmd.bind("<Return>", lambda _e: self._send_manual_command())
        self._btn(cmd_row, "Gửi lệnh", self._send_manual_command, bg="#0369A1", fg=FG_MAIN, padx=12, pady=4).pack(side="right")

    # ------------------------------------------------------------------
    # Serial & Simulator Control
    # ------------------------------------------------------------------
    def _refresh_ports(self) -> None:
        ports = SerialWorker.list_ports()
        if not ports:
            self.cmb_port["values"] = ["(Không tìm thấy cổng COM)"]
            self.var_port.set("(Không tìm thấy cổng COM)")
        else:
            vals = [f"{p['device']} — {p['description']}" for p in ports]
            self.cmb_port["values"] = vals
            if self.var_port.get() not in vals:
                self.var_port.set(vals[0])

    def _toggle_serial_connection(self) -> None:
        if self.worker.connected:
            self.worker.disconnect()
            self.btn_connect.configure(text="Kết nối", bg="#0369A1")
            self._log_line("SYS", "Đã ngắt kết nối cổng Serial.")
            self._update_source_pill()
            return

        selected = self.var_port.get().strip()
        if not selected or selected.startswith("("):
            messagebox.showwarning("Chưa chọn cổng COM", "Không có cổng COM hợp lệ. Bạn có thể bật Giả lập để trải nghiệm UI.")
            return

        port = selected.split("—", 1)[0].strip()
        try:
            baud = int(self.var_baud.get())
        except ValueError:
            baud = DEFAULT_BAUD

        try:
            self.worker.connect(port, baud)
        except Exception as exc:
            messagebox.showerror("Lỗi kết nối Serial", f"Không thể mở {port} @ {baud}:\n{exc}")
            self._log_line("ERR", f"Mở cổng {port} thất bại: {exc}")
            return

        # Automatically switch off simulator when real COM connects
        if self.sim_enabled:
            self.sim_enabled = False
            self._update_simulator_banner_visibility()

        self.stability.reset()
        self.btn_connect.configure(text="Ngắt COM", bg="#991B1B")
        self._log_line("SYS", f"Đã kết nối {port} @ {baud} baud.")
        self._update_source_pill()
        self._send_command("INFO")
        self._send_command("TEL_NOW")

    def _toggle_simulator(self) -> None:
        if self.worker.connected and not self.sim_enabled:
            self.worker.disconnect()
            self.btn_connect.configure(text="Kết nối", bg="#0369A1")
            self._log_line("SYS", "Đã ngắt COM để chuyển sang chế độ Giả lập.")

        self.sim_enabled = not self.sim_enabled
        self.stability.reset()
        self._update_simulator_banner_visibility()
        self._update_source_pill()
        self._log_line("SYS", "Đã BẬT chế độ Giả lập." if self.sim_enabled else "Đã TẮT chế độ Giả lập.")

    def _update_simulator_banner_visibility(self) -> None:
        if self.sim_enabled:
            if not self.sim_bar.winfo_ismapped():
                self.sim_bar.pack(fill="x", padx=10, pady=(0, 4))
            self.btn_sim_toggle.configure(bg=ACCENT_PURPLE, text="Giả lập: BẬT")
        else:
            if self.sim_bar.winfo_ismapped():
                self.sim_bar.pack_forget()
            self.btn_sim_toggle.configure(bg=BG_INP, text="Giả lập: TẮT")
        self._update_source_pill()

    def _update_source_pill(self) -> None:
        if self.worker.connected:
            self.lbl_source_pill.configure(
                text=f"LIVE · {self.worker.port_name}",
                bg="#052E16",
                fg="#86EFAC",
                highlightbackground=ACCENT_GREEN,
            )
        elif self.sim_enabled:
            self.lbl_source_pill.configure(
                text="SIMULATOR",
                bg="#2E1065",
                fg="#E9D5FF",
                highlightbackground=ACCENT_PURPLE,
            )
        else:
            self.lbl_source_pill.configure(
                text="OFFLINE",
                bg=BG_INP,
                fg=FG_DIM,
                highlightbackground=BORDER,
            )

    def _on_sim_slider_changed(self, value: str) -> None:
        adc = int(float(value))
        self.simulator.set_target_adc(adc)
        self.lbl_sim_adc.configure(text=f"ADC {adc}")

    def _apply_sim_preset(self, adc_val: int) -> None:
        self.var_sim_adc.set(adc_val)
        self.simulator.set_target_adc(adc_val)
        self.lbl_sim_adc.configure(text=f"ADC {adc_val}")

    def _on_sim_noise_selected(self, _event=None) -> None:
        txt = self.var_sim_noise.get()
        amp = 2.0 if "2" in txt else (22.0 if "22" in txt else 6.0)
        self.simulator.set_noise_amp(amp)

    def _on_tel_ms_selected(self, _event=None) -> None:
        chosen = self.var_tel_ms.get()
        for label, ms in TEL_MS_PRESETS:
            if label == chosen:
                self.tel_interval_ms = ms
                self.fast_cal_mode = ms <= 150
                self._refresh_fast_cal_button()
                self._send_command(f"TEL_MS:{ms}")
                break

    def _send_command(self, cmd: str) -> bool:
        clean = cmd.strip()
        if not clean:
            return False

        self._log_line("TX", clean)
        if self.worker.connected:
            ok = self.worker.send(clean)
            if not ok:
                self._log_line("ERR", f"Không thể gửi lệnh '{clean}' qua Serial.")
            return ok

        if self.sim_enabled:
            for pkt in self.simulator.handle_command(clean):
                self._handle_packet(pkt, source="SIMULATOR")
            return True

        self._log_line("ERR", f"Chưa kết nối Serial hoặc Giả lập — lệnh '{clean}' không được gửi.")
        return False

    def _send_manual_command(self) -> None:
        cmd = self.var_cmd_entry.get().strip()
        if cmd:
            self.var_cmd_entry.set("")
            self._send_command(cmd)

    # ------------------------------------------------------------------
    # Telemetry Polling & Simulator Tick
    # ------------------------------------------------------------------
    def _poll_rx_queue(self) -> None:
        if self._closed:
            return
        processed = 0
        while processed < 60:
            try:
                pkt = self.rx_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_packet(pkt, source="SERIAL")
            processed += 1
        self._poll_job = self.after(50, self._poll_rx_queue)

    def _sim_loop(self) -> None:
        if self._closed:
            return
        now = time.monotonic()
        if self.sim_enabled and not self.worker.connected:
            if (now - self._last_sim_tick) * 1000.0 >= self.simulator.tel_ms:
                self._last_sim_tick = now
                for pkt in self.simulator.tick():
                    self._handle_packet(pkt, source="SIMULATOR")
        self._sim_job = self.after(40, self._sim_loop)

    def run_simulator_step(self) -> None:
        """Advance simulator by one deterministic step (useful for tests & stepping)."""
        if self.sim_enabled and not self.worker.connected:
            for pkt in self.simulator.tick():
                self._handle_packet(pkt, source="SIMULATOR")

    def _handle_packet(self, pkt: dict[str, Any], source: str) -> None:
        kind = pkt.get("kind", "raw")
        if kind == "tel":
            tel = telemetry_from_dict(pkt.get("data", {}), source=source)
            self._apply_telemetry(tel, append_chart=not self.chart_paused)
        elif kind == "evt":
            data = pkt.get("data", {})
            ev = str(data.get("event", "EVENT"))
            detail = str(data.get("detail", ""))
            self._log_line("EVT", f"{ev}: {detail}")
            if ev in ("SOIL_DRY", "WATERING_FAULT_ERROR", "TANK_EMPTY"):
                self.live_chart.add_marker(time.time(), ev, ACCENT_RED)
        elif kind == "ack":
            data = pkt.get("data", {})
            cmd = str(data.get("cmd", ""))
            self._log_line("ACK", json.dumps(data, ensure_ascii=False))
            if cmd == "CAL_DRY":
                self._dry_captured = True
                self.live_chart.add_marker(time.time(), "CAL_DRY", ACCENT_RED)
                self._update_wizard_step_pills()
            elif cmd == "CAL_WET":
                self._wet_captured = True
                self.live_chart.add_marker(time.time(), "CAL_WET", ACCENT_WATER)
                self._update_wizard_step_pills()
            elif cmd == "NVS_RESET":
                self._dry_captured = False
                self._wet_captured = False
                self._update_wizard_step_pills()
        elif kind == "_disconnect":
            self._log_line("ERR", str(pkt.get("msg", "Mất kết nối Serial")))
            self.worker.disconnect()
            self.btn_connect.configure(text="Kết nối", bg="#0369A1")
            self._update_source_pill()
        elif kind == "_error":
            self._log_line("ERR", str(pkt.get("msg", "Lỗi Serial")))
        else:
            msg = str(pkt.get("msg", "")).strip()
            if msg:
                self._log_line("RAW", msg)

    def _apply_telemetry(self, tel: SoilTelemetry, append_chart: bool = True) -> None:
        self.latest_tel = tel
        stats = self.stability.push(tel.soil_adc, tel.soil_mv)

        # Update Gauge & Health
        self.gauge.update_values(tel.soil_pct, tel.soil_adc, tel.soil_mv, tel.threshold_pct)
        h_code, h_msg, h_col = evaluate_sensor_health(tel.soil_adc, tel.soil_dry_adc, tel.soil_wet_adc)
        h_bg = "#112B22" if h_code == "OK" else ("#3B161B" if h_col == ACCENT_RED else "#332510")
        self.lbl_health_banner.configure(text=f"● {h_msg}", bg=h_bg, fg=h_col)

        # Update 6 Metric Tiles
        span = tel.soil_dry_adc - tel.soil_wet_adc
        res = span / 100.0 if span > 0 else 0.0
        self.metric_labels["adc"].configure(text=str(tel.soil_adc))
        self.metric_labels["mv"].configure(text=f"{tel.soil_mv} mV")
        self.metric_labels["dry"].configure(text=str(tel.soil_dry_adc))
        self.metric_labels["wet"].configure(text=str(tel.soil_wet_adc))
        self.metric_labels["span"].configure(
            text=f"{span} ADC",
            fg=ACCENT_GREEN if span >= 1000 else (ACCENT_AMBER if span >= 500 else ACCENT_RED),
        )
        self.metric_labels["res"].configure(text=f"{res:.1f} ADC/%")
        self.stability_bar.update_stats(stats)

        # Update P3 summary
        tank_txt = "ĐỦ NƯỚC" if tel.tank_ok else "CẠN BÌNH"
        pump_txt = f"BẬT ({tel.pump_phase})" if tel.pump_on else f"TẮT ({tel.pump_phase})"
        self.lbl_p3_summary.configure(
            text=f"Bơm: {pump_txt} · Bình XKC: {tank_txt} · Chế độ: {tel.pump_mode} · Chu kỳ: {tel.consecutive_cycles}/5"
        )

        # Update Curves & Charts
        preview = self._get_selected_profile() if self.compare_profile_enabled else None
        self.curve_canvas.update_curve(
            live_adc=tel.soil_adc,
            live_pct=tel.soil_pct,
            dry_adc=tel.soil_dry_adc,
            wet_adc=tel.soil_wet_adc,
            threshold_pct=tel.threshold_pct,
            preview_dry=preview.dry_adc if preview else None,
            preview_wet=preview.wet_adc if preview else None,
            preview_name=preview.name if preview else "",
        )
        self.live_chart.set_threshold(tel.threshold_pct)
        if append_chart:
            self.live_chart.append_sample(tel.timestamp, tel.soil_pct, tel.soil_adc, tel.soil_mv)
            self.csv_rows.append(tel)

        # Update Wizard readouts
        self.lbl_wiz_dry_live.configure(
            text=f"Hiện tại: ADC {tel.soil_adc} (σ={stats.std_adc:.1f}) · Mốc Dry: {tel.soil_dry_adc}"
        )
        self.lbl_wiz_wet_live.configure(
            text=f"Hiện tại: ADC {tel.soil_adc} (σ={stats.std_adc:.1f}) · Mốc Wet: {tel.soil_wet_adc}"
        )
        q = evaluate_calibration_quality(tel.soil_dry_adc, tel.soil_wet_adc)
        self.lbl_cal_quality_title.configure(
            text=f"● {q['label']} · Span {q['span']} ADC ({q['adc_per_pct']:.1f} ADC/1%)",
            fg=str(q["color"]),
        )
        self.lbl_cal_quality_advice.configure(text=str(q["advice"]))
        self.bar_verify.configure(value=int(round(tel.soil_pct)))
        self.lbl_verify_pct.configure(text=f"Kiểm chứng trực tiếp: {tel.soil_pct:.1f}%  (ADC {tel.soil_adc} · {tel.soil_mv} mV)")

        # Handle Auto-Calib Stability Sampling
        if self._auto_calib_mode is not None:
            self._step_auto_calib(tel, stats)

        # Refresh profile comparison readout
        self._update_profile_comparison_label()

    # ------------------------------------------------------------------
    # Threshold & Chart Actions
    # ------------------------------------------------------------------
    def _sync_threshold_controls(self, threshold_pct: int) -> None:
        clamped = max(THRESHOLD_MIN, min(THRESHOLD_MAX, int(threshold_pct)))
        self.var_threshold.set(clamped)

    def _apply_threshold_to_device(self) -> None:
        try:
            val = int(self.var_threshold.get())
        except Exception:
            val = DEFAULT_THRESHOLD_PCT
        val = max(THRESHOLD_MIN, min(THRESHOLD_MAX, val))
        self.var_threshold.set(val)
        self._send_command(f"THRESH:{val}")

    def _set_chart_channel(self, channel: str) -> None:
        self.live_chart.set_channel(channel)
        for key, btn in self.channel_btns.items():
            if key == channel:
                btn.configure(bg="#0369A1", fg=FG_MAIN)
            else:
                btn.configure(bg=BG_INP, fg=FG_DIM)

    def _toggle_chart_pause(self) -> None:
        self.chart_paused = not self.chart_paused
        self.btn_pause_chart.configure(
            text="▶ Tiếp tục" if self.chart_paused else "⏸ Tạm dừng",
            bg="#B45309" if self.chart_paused else BG_INP,
        )

    def _clear_chart(self) -> None:
        self.live_chart.clear()
        self.csv_rows.clear()

    def _export_csv(self) -> None:
        if not self.csv_rows:
            messagebox.showinfo("Chưa có dữ liệu", "Biểu đồ chưa có mẫu nào để xuất CSV.")
            return
        path = filedialog.asksaveasfilename(
            title="Xuất dữ liệu cảm biến đất (.csv)",
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile=f"soil_telemetry_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "timestamp",
                    "soil_pct",
                    "soil_adc",
                    "soil_mv",
                    "soil_dry_adc",
                    "soil_wet_adc",
                    "threshold_pct",
                    "source",
                ]
            )
            for row in self.csv_rows:
                writer.writerow(
                    [
                        datetime.fromtimestamp(row.timestamp).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                        f"{row.soil_pct:.1f}",
                        row.soil_adc,
                        row.soil_mv,
                        row.soil_dry_adc,
                        row.soil_wet_adc,
                        row.threshold_pct,
                        row.source,
                    ]
                )
        self._log_line("SYS", f"Đã xuất {len(self.csv_rows)} dòng CSV ra: {path}")

    # ------------------------------------------------------------------
    # Two-Point Calibration Wizard
    # ------------------------------------------------------------------
    def _refresh_fast_cal_button(self) -> None:
        if self.fast_cal_mode:
            self.btn_fast_cal.configure(text="✓ Đang lấy mẫu 100 ms (Trả về 500 ms)", bg="#166534", fg=FG_MAIN)
        else:
            self.btn_fast_cal.configure(text="⚡ Bật nhanh 100 ms", bg="#1E3A5F", fg=ACCENT_WATER)

    def _toggle_fast_cal_mode(self) -> None:
        target_ms = 500 if self.fast_cal_mode else 100
        self.fast_cal_mode = not self.fast_cal_mode
        self.tel_interval_ms = target_ms
        for label, ms in TEL_MS_PRESETS:
            if ms == target_ms:
                self.var_tel_ms.set(label)
                break
        self._refresh_fast_cal_button()
        self._send_command(f"TEL_MS:{target_ms}")

    def _update_wizard_step_pills(self) -> None:
        if self._dry_captured:
            self.lbl_step1_pill.configure(bg="#052E16", fg=ACCENT_GREEN, highlightbackground=ACCENT_GREEN)
        else:
            self.lbl_step1_pill.configure(bg=BG_INP, fg=FG_DIM, highlightbackground=BORDER)

        if self._wet_captured:
            self.lbl_step2_pill.configure(bg="#052E16", fg=ACCENT_GREEN, highlightbackground=ACCENT_GREEN)
        else:
            self.lbl_step2_pill.configure(bg=BG_INP, fg=FG_DIM, highlightbackground=BORDER)

        if self._dry_captured and self._wet_captured:
            self.lbl_step3_pill.configure(bg="#082F49", fg=ACCENT_WATER, highlightbackground=ACCENT_WATER)
        else:
            self.lbl_step3_pill.configure(bg=BG_INP, fg=FG_DIM, highlightbackground=BORDER)

    def _capture_dry_now(self) -> None:
        self._cancel_auto_calib()
        self._send_command("CAL_DRY")

    def _capture_wet_now(self) -> None:
        self._cancel_auto_calib()
        if self._confirm_wet_bounds(self.latest_tel.soil_adc, self.latest_tel.soil_dry_adc):
            self._send_command("CAL_WET")

    def _confirm_wet_bounds(self, wet_candidate: int, dry_adc: int) -> bool:
        if wet_candidate >= dry_adc - 150:
            return bool(
                messagebox.askyesno(
                    "Cảnh báo mốc Ướt 100%",
                    f"ADC hiện tại ({wet_candidate}) đang lớn hơn hoặc quá gần mốc Khô ({dry_adc}).\n"
                    "Với cảm biến điện dung, mốc Ướt phải NHỎ hơn mốc Khô ít nhất 150–500 ADC.\n\n"
                    "Bạn có chắc chắn vẫn muốn gửi lệnh CAL_WET không?",
                )
            )
        return True

    def _start_auto_calib(self, mode: str) -> None:
        if not self.worker.connected and not self.sim_enabled:
            messagebox.showwarning("Chưa có dữ liệu", "Hãy kết nối COM hoặc bật Giả lập trước khi hiệu chuẩn.")
            return
        self._auto_calib_mode = mode
        self._auto_calib_samples = []
        self.bar_auto_calib.configure(value=0)
        self.btn_cancel_auto.configure(state="normal")
        label = "Khô 0%" if mode == "DRY" else "Ướt 100%"
        self.lbl_auto_calib.configure(text=f"Đang gom mẫu ổn định cho mốc {label}...", fg=ACCENT_WATER)

    def _cancel_auto_calib(self) -> None:
        self._auto_calib_mode = None
        self._auto_calib_samples = []
        self.bar_auto_calib.configure(value=0)
        self.btn_cancel_auto.configure(state="disabled")
        self.lbl_auto_calib.configure(text="Tiến trình gom mẫu ổn định: Sẵn sàng", fg=FG_SUB)

    def _step_auto_calib(self, tel: SoilTelemetry, stats: StabilityStats) -> None:
        mode = self._auto_calib_mode
        if mode is None:
            return

        if not stats.ready:
            self.lbl_auto_calib.configure(
                text=f"Đang chờ tín hiệu ổn định (σ={stats.std_adc:.1f} ADC, n={stats.count})...",
                fg=ACCENT_AMBER,
            )
            return

        self._auto_calib_samples.append(tel.soil_adc)
        count = len(self._auto_calib_samples)
        self.bar_auto_calib.configure(value=min(self.AUTO_CALIB_TARGET_SAMPLES, count))
        self.lbl_auto_calib.configure(
            text=f"Đang gom mẫu {mode}: {count}/{self.AUTO_CALIB_TARGET_SAMPLES} (σ={stats.std_adc:.1f})",
            fg=ACCENT_GREEN,
        )

        if count >= self.AUTO_CALIB_TARGET_SAMPLES:
            avg_adc = int(round(sum(self._auto_calib_samples) / count))
            self._cancel_auto_calib()
            if mode == "DRY":
                self._send_command("CAL_DRY")
                self.lbl_auto_calib.configure(text=f"✓ Đã chốt CAL_DRY (~{avg_adc} ADC)", fg=ACCENT_GREEN)
            else:
                if self._confirm_wet_bounds(avg_adc, tel.soil_dry_adc):
                    self._send_command("CAL_WET")
                    self.lbl_auto_calib.configure(text=f"✓ Đã chốt CAL_WET (~{avg_adc} ADC)", fg=ACCENT_GREEN)

    def _confirm_nvs_reset(self) -> None:
        ok = messagebox.askyesno(
            "Xác nhận NVS_RESET",
            "Lệnh NVS_RESET sẽ khôi phục mốc đất về mặc định (Khô 3200 / Ướt 1100) "
            "VÀ đồng thời xóa cả offset hiệu chuẩn góc nghiêng của MPU6050 trong bộ nhớ Flash NVS.\n\n"
            "Bạn có muốn tiếp tục gửi NVS_RESET không?",
        )
        if ok:
            self._send_command("NVS_RESET")

    # ------------------------------------------------------------------
    # Profiles & Quick Calculator
    # ------------------------------------------------------------------
    def _reload_profile_list(self, select_name: str | None = None) -> None:
        profiles = self.profile_store.list_profiles()
        self.lst_profiles.delete(0, tk.END)
        for p in profiles:
            self.lst_profiles.insert(tk.END, p.name)
        if profiles:
            target_idx = 0
            if select_name:
                for i, p in enumerate(profiles):
                    if p.name == select_name:
                        target_idx = i
                        break
            self.lst_profiles.selection_set(target_idx)
            self._on_profile_selected()

    def _get_selected_profile(self) -> Optional[CalibrationProfile]:
        sel = self.lst_profiles.curselection()
        if not sel:
            return None
        name = self.lst_profiles.get(sel[0])
        return self.profile_store.get(name)

    def _on_profile_selected(self) -> None:
        self._update_profile_comparison_label()
        self._apply_telemetry(self.latest_tel, append_chart=False)

    def _on_compare_toggle(self) -> None:
        self.compare_profile_enabled = bool(self.var_compare_profile.get())
        self._apply_telemetry(self.latest_tel, append_chart=False)

    def _update_profile_comparison_label(self) -> None:
        p = self._get_selected_profile()
        if p is None:
            self.lbl_profile_detail.configure(text="Chưa chọn hồ sơ.")
            return
        prof_pct = compute_soil_pct(self.latest_tel.soil_adc, p.dry_adc, p.wet_adc)
        self.lbl_profile_detail.configure(
            text=(
                f"Loại đất: {p.soil_type}\n"
                f"Mốc Khô 0%: {p.dry_adc}  |  Mốc Ướt 100%: {p.wet_adc}  |  Ngưỡng tưới: {p.threshold_pct}%\n"
                f"So sánh tại ADC {self.latest_tel.soil_adc}: ESP32={self.latest_tel.soil_pct:.1f}%  vs  Hồ sơ={prof_pct:.1f}%\n"
                f"Ghi chú: {p.notes or '—'}"
            )
        )

    def _save_current_as_profile(self) -> None:
        name = simpledialog.askstring("Lưu Hồ sơ Hiệu chuẩn", "Tên hồ sơ đất / chậu cây:", parent=self)
        if not name or not name.strip():
            return
        soil_type = simpledialog.askstring("Loại giá thể", "Loại đất / giá thể:", initialvalue="Đất trồng tùy chỉnh", parent=self)
        if soil_type is None:
            return
        notes = simpledialog.askstring("Ghi chú", "Ghi chú thêm (tùy chọn):", initialvalue="", parent=self)
        if notes is None:
            notes = ""

        prof = CalibrationProfile(
            name=name.strip(),
            soil_type=soil_type.strip() or "Tùy chỉnh",
            dry_adc=self.latest_tel.soil_dry_adc,
            wet_adc=self.latest_tel.soil_wet_adc,
            threshold_pct=int(self.var_threshold.get()),
            notes=notes.strip(),
            updated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        self.profile_store.upsert(prof)
        self._reload_profile_list(select_name=prof.name)
        self._log_line("SYS", f"Đã lưu hồ sơ '{prof.name}' (Dry={prof.dry_adc}, Wet={prof.wet_adc}).")

    def _apply_profile_threshold(self) -> None:
        p = self._get_selected_profile()
        if p is None:
            return
        self._sync_threshold_controls(p.threshold_pct)
        self._apply_threshold_to_device()

    def _delete_selected_profile(self) -> None:
        p = self._get_selected_profile()
        if p is None:
            return
        if messagebox.askyesno("Xóa hồ sơ", f"Xóa hồ sơ '{p.name}' khỏi profiles.json?"):
            self.profile_store.delete(p.name)
            self._reload_profile_list()

    def _export_profiles_json(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Xuất hồ sơ hiệu chuẩn (.json)",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json")],
            initialfile="soil_profiles_export.json",
        )
        if path:
            self.profile_store.export_to(path)
            self._log_line("SYS", f"Đã xuất hồ sơ JSON ra {path}")

    def _import_profiles_json(self) -> None:
        path = filedialog.askopenfilename(
            title="Nhập hồ sơ hiệu chuẩn (.json)",
            filetypes=[("JSON files", "*.json")],
        )
        if not path:
            return
        try:
            cnt = self.profile_store.import_from(path)
            self._reload_profile_list()
            self._log_line("SYS", f"Đã nhập {cnt} hồ sơ từ {path}")
        except Exception as exc:
            messagebox.showerror("Lỗi nhập JSON", str(exc))

    def _fill_calc_from_live(self) -> None:
        self.var_calc_dry.set(str(self.latest_tel.soil_dry_adc))
        self.var_calc_wet.set(str(self.latest_tel.soil_wet_adc))
        self.var_calc_adc.set(str(self.latest_tel.soil_adc))
        self._recompute_quick_calc()

    def _recompute_quick_calc(self) -> None:
        try:
            dry = int(self.var_calc_dry.get().strip())
            wet = int(self.var_calc_wet.get().strip())
            adc = int(self.var_calc_adc.get().strip())
        except ValueError:
            self.lbl_calc_result.configure(text="Vui lòng nhập số nguyên hợp lệ (0..4095).", fg=ACCENT_AMBER)
            return

        pct = compute_soil_pct(adc, dry, wet)
        mv = adc_to_estimated_mv(adc)
        span = dry - wet
        self.lbl_calc_result.configure(
            text=f"Kết quả: {pct:.1f}%  ·  ~{mv} mV  ·  Span {span} ADC",
            fg=ACCENT_GREEN if span >= 500 else ACCENT_AMBER,
        )

    # ------------------------------------------------------------------
    # Logging & Lifecycle
    # ------------------------------------------------------------------
    def _log_line(self, tag: str, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.txt_log.configure(state="normal")
        self.txt_log.insert(tk.END, f"[{ts}] [{tag}] {message}\n", tag)
        line_count = int(self.txt_log.index("end-1c").split(".")[0])
        if line_count > 400:
            self.txt_log.delete("1.0", f"{line_count - 350}.0")
        self.txt_log.see(tk.END)
        self.txt_log.configure(state="disabled")

    def _on_close(self) -> None:
        self._closed = True
        for job in (self._poll_job, self._sim_job):
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
        self._poll_job = None
        self._sim_job = None
        self.worker.disconnect()
        self.destroy()

"""Specialized Dark Botanical IoT Canvas widgets for Soil Moisture & Calibration."""

from __future__ import annotations

import collections
import math
import tkinter as tk
from typing import Optional

from .constants import (
    ACCENT_AMBER,
    ACCENT_GREEN,
    ACCENT_PURPLE,
    ACCENT_RED,
    ACCENT_WATER,
    ADC_MAX,
    ADC_VREF_MV,
    BG_CARD,
    BG_DARK_WELL,
    BG_INP,
    BORDER,
    BORDER_LIGHT,
    DEFAULT_DRY_ADC,
    DEFAULT_THRESHOLD_PCT,
    DEFAULT_WET_ADC,
    FG_DIM,
    FG_MAIN,
    FG_SUB,
    STABILITY_STD_GOOD,
    STABILITY_STD_WARN,
)
from .models import StabilityStats, classify_moisture_level, compute_soil_pct


class SoilMoistureGaugeCanvas(tk.Canvas):
    """240-degree arc gauge showing live soil moisture %, threshold marker, and ADC/mV."""

    def __init__(self, parent: tk.Widget, width: int = 290, height: int = 215) -> None:
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=BG_CARD,
            highlightthickness=0,
            bd=0,
        )
        self._pct: float = 55.0
        self._adc: int = 2045
        self._mv: int = 1648
        self._threshold_pct: int = DEFAULT_THRESHOLD_PCT
        self.bind("<Configure>", lambda _e: self.redraw())
        self.redraw()

    def update_values(self, pct: float, adc: int, mv: int, threshold_pct: int) -> None:
        self._pct = max(0.0, min(100.0, float(pct)))
        self._adc = int(adc)
        self._mv = int(mv)
        self._threshold_pct = int(threshold_pct)
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        w = max(200, self.winfo_width() if self.winfo_width() > 10 else int(self["width"]))
        h = max(165, self.winfo_height() if self.winfo_height() > 10 else int(self["height"]))

        cx = w / 2.0
        cy = h * 0.53
        radius = min(w * 0.37, h * 0.42)
        thickness = max(12.0, radius * 0.16)

        x0, y0 = cx - radius, cy - radius
        x1, y1 = cx + radius, cy + radius

        # Background 240-deg arc (210 deg -> -30 deg clockwise)
        self.create_arc(
            x0,
            y0,
            x1,
            y1,
            start=210,
            extent=-240,
            style="arc",
            outline=BG_INP,
            width=thickness,
        )

        # Active arc
        _, level_label, level_color = classify_moisture_level(self._pct, self._threshold_pct)
        if self._pct > 0.2:
            self.create_arc(
                x0,
                y0,
                x1,
                y1,
                start=210,
                extent=-240.0 * (self._pct / 100.0),
                style="arc",
                outline=level_color,
                width=thickness,
            )

        # Threshold marker tick
        thr_clamped = max(0.0, min(100.0, float(self._threshold_pct)))
        thr_deg = 210.0 - 240.0 * (thr_clamped / 100.0)
        thr_rad = math.radians(thr_deg)
        r_in = radius - thickness * 0.72
        r_out = radius + thickness * 0.72
        tx0 = cx + r_in * math.cos(thr_rad)
        ty0 = cy - r_in * math.sin(thr_rad)
        tx1 = cx + r_out * math.cos(thr_rad)
        ty1 = cy - r_out * math.sin(thr_rad)
        self.create_line(tx0, ty0, tx1, ty1, fill=ACCENT_AMBER, width=3)

        # Threshold badge near marker
        lbl_r = radius + thickness * 1.15
        lx = cx + lbl_r * math.cos(thr_rad)
        ly = cy - lbl_r * math.sin(thr_rad)
        self.create_text(
            lx,
            ly,
            text=f"Ngưỡng {self._threshold_pct}%",
            fill=ACCENT_AMBER,
            font=("Segoe UI", 8, "bold"),
        )

        # Scale endpoints 0% and 100%
        for val, txt in ((0.0, "0%"), (100.0, "100%")):
            ang = math.radians(210.0 - 240.0 * (val / 100.0))
            sx = cx + (radius + thickness * 0.9) * math.cos(ang)
            sy = cy - (radius + thickness * 0.9) * math.sin(ang) + 8
            self.create_text(sx, sy, text=txt, fill=FG_DIM, font=("Consolas", 8))

        # Center percentage readout
        self.create_text(
            cx,
            cy - 8,
            text=f"{self._pct:.1f}%",
            fill=FG_MAIN,
            font=("Consolas", 25, "bold"),
        )
        self.create_text(
            cx,
            cy + 22,
            text=level_label,
            fill=level_color,
            font=("Segoe UI", 9, "bold"),
        )
        self.create_text(
            cx,
            h - 14,
            text=f"ADC {self._adc}  ·  {self._mv} mV",
            fill=FG_SUB,
            font=("Consolas", 10, "bold"),
        )


class StabilityBarCanvas(tk.Canvas):
    """Horizontal signal-jitter indicator showing rolling ADC standard deviation (sigma)."""

    MAX_SIGMA = 50.0

    def __init__(self, parent: tk.Widget, height: int = 50) -> None:
        super().__init__(
            parent,
            height=height,
            bg=BG_CARD,
            highlightthickness=0,
            bd=0,
        )
        self._stats = StabilityStats(0, 0.0, 0.0, 0, 0, 0.0, "WAIT", False)
        self.bind("<Configure>", lambda _e: self.redraw())
        self.redraw()

    def update_stats(self, stats: StabilityStats) -> None:
        self._stats = stats
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        w = max(180, self.winfo_width() if self.winfo_width() > 10 else 280)
        h = max(44, self.winfo_height() if self.winfo_height() > 10 else 50)

        pad_x = 8
        bar_x0 = pad_x
        bar_x1 = w - pad_x
        bar_w = max(40.0, bar_x1 - bar_x0)
        bar_y0 = 24
        bar_y1 = 36

        # Header status
        status_map = {
            "WAIT": ("Đang gom mẫu...", FG_DIM),
            "STABLE": ("ỔN ĐỊNH (Sẵn sàng chốt)", ACCENT_GREEN),
            "NOISY": ("NHIỄU NHẸ (Chấp nhận được)", ACCENT_AMBER),
            "UNSTABLE": ("DAO ĐỘNG MẠNH (Chờ thêm)", ACCENT_RED),
        }
        status_text, status_color = status_map.get(self._stats.status, ("...", FG_DIM))
        self.create_text(
            bar_x0,
            11,
            anchor="w",
            text=f"σ = {self._stats.std_adc:.1f} ADC  (n={self._stats.count})",
            fill=FG_SUB,
            font=("Consolas", 9, "bold"),
        )
        self.create_text(
            bar_x1,
            11,
            anchor="e",
            text=status_text,
            fill=status_color,
            font=("Segoe UI", 8, "bold"),
        )

        # Zone segments: 0..12 green, 12..30 amber, 30..50 red
        x_good = bar_x0 + bar_w * (STABILITY_STD_GOOD / self.MAX_SIGMA)
        x_warn = bar_x0 + bar_w * (STABILITY_STD_WARN / self.MAX_SIGMA)

        self.create_rectangle(bar_x0, bar_y0, x_good, bar_y1, fill="#133326", outline="")
        self.create_rectangle(x_good, bar_y0, x_warn, bar_y1, fill="#3B2911", outline="")
        self.create_rectangle(x_warn, bar_y0, bar_x1, bar_y1, fill="#3B161B", outline="")
        self.create_rectangle(bar_x0, bar_y0, bar_x1, bar_y1, outline=BORDER, width=1)

        # Pointer
        clamped = max(0.0, min(self.MAX_SIGMA, self._stats.std_adc))
        px = bar_x0 + bar_w * (clamped / self.MAX_SIGMA)
        self.create_line(px, bar_y0 - 3, px, bar_y1 + 3, fill=FG_MAIN, width=2)
        self.create_oval(px - 4, (bar_y0 + bar_y1) / 2 - 4, px + 4, (bar_y0 + bar_y1) / 2 + 4, fill=status_color, outline=FG_MAIN)


class CalibrationCurveCanvas(tk.Canvas):
    """Inverse characteristic curve ADC (0..4095) -> Moisture % (0..100%) with profile overlay."""

    def __init__(self, parent: tk.Widget, height: int = 230) -> None:
        super().__init__(
            parent,
            height=height,
            bg=BG_DARK_WELL,
            highlightbackground=BORDER,
            highlightthickness=1,
            bd=0,
        )
        self._live_adc: int = 2045
        self._live_pct: float = 55.0
        self._dry_adc: int = DEFAULT_DRY_ADC
        self._wet_adc: int = DEFAULT_WET_ADC
        self._threshold_pct: int = DEFAULT_THRESHOLD_PCT
        self._preview_dry: Optional[int] = None
        self._preview_wet: Optional[int] = None
        self._preview_name: str = ""
        self.bind("<Configure>", lambda _e: self.redraw())
        self.redraw()

    def update_curve(
        self,
        live_adc: int,
        live_pct: float,
        dry_adc: int,
        wet_adc: int,
        threshold_pct: int,
        preview_dry: Optional[int] = None,
        preview_wet: Optional[int] = None,
        preview_name: str = "",
    ) -> None:
        self._live_adc = int(live_adc)
        self._live_pct = max(0.0, min(100.0, float(live_pct)))
        self._dry_adc = int(dry_adc)
        self._wet_adc = int(wet_adc)
        self._threshold_pct = int(threshold_pct)
        self._preview_dry = preview_dry
        self._preview_wet = preview_wet
        self._preview_name = preview_name
        self.redraw()

    def _curve_points(self, dry_adc: int, wet_adc: int, to_x, to_y) -> list[float]:
        dry_c = max(0, min(ADC_MAX, int(dry_adc)))
        wet_c = max(0, min(ADC_MAX, int(wet_adc)))
        pts: list[float] = []
        if dry_c <= wet_c:
            for adc in (0, ADC_MAX):
                pts.extend([to_x(adc), to_y(compute_soil_pct(adc, dry_c, wet_c))])
            return pts

        pts.extend([to_x(0), to_y(100.0)])
        pts.extend([to_x(wet_c), to_y(100.0)])
        pts.extend([to_x(dry_c), to_y(0.0)])
        pts.extend([to_x(ADC_MAX), to_y(0.0)])
        return pts

    def redraw(self) -> None:
        self.delete("all")
        w = max(320, self.winfo_width() if self.winfo_width() > 10 else 520)
        h = max(180, self.winfo_height() if self.winfo_height() > 10 else 230)

        pad_l, pad_r, pad_t, pad_b = 48, 22, 22, 32
        pw = max(60.0, w - pad_l - pad_r)
        ph = max(60.0, h - pad_t - pad_b)

        def to_x(adc: float) -> float:
            return pad_l + (max(0.0, min(float(ADC_MAX), float(adc))) / float(ADC_MAX)) * pw

        def to_y(pct: float) -> float:
            return pad_t + (1.0 - max(0.0, min(100.0, float(pct))) / 100.0) * ph

        # Saturation clipping regions
        wet_clamped = max(0, min(ADC_MAX, self._wet_adc))
        dry_clamped = max(0, min(ADC_MAX, self._dry_adc))
        if wet_clamped > 0:
            self.create_rectangle(pad_l, pad_t, to_x(wet_clamped), pad_t + ph, fill="#0D1D2C", outline="")
        if dry_clamped < ADC_MAX:
            self.create_rectangle(to_x(dry_clamped), pad_t, pad_l + pw, pad_t + ph, fill="#1E1418", outline="")

        # Grid lines
        for pct in (0, 25, 50, 75, 100):
            y = to_y(pct)
            self.create_line(pad_l, y, pad_l + pw, y, fill="#172033", width=1)
            self.create_text(pad_l - 8, y, anchor="e", text=f"{pct}%", fill=FG_DIM, font=("Consolas", 8))

        for adc in (0, 1024, 2048, 3072, 4095):
            x = to_x(adc)
            self.create_line(x, pad_t, x, pad_t + ph, fill="#172033", width=1)
            self.create_text(x, pad_t + ph + 14, text=str(adc), fill=FG_DIM, font=("Consolas", 8))

        self.create_rectangle(pad_l, pad_t, pad_l + pw, pad_t + ph, outline=BORDER, width=1)

        # Threshold horizontal dashed line
        y_thr = to_y(self._threshold_pct)
        self.create_line(pad_l, y_thr, pad_l + pw, y_thr, fill=ACCENT_AMBER, width=1, dash=(5, 4))
        self.create_text(
            pad_l + 6,
            y_thr - 8,
            anchor="w",
            text=f"Ngưỡng tự tưới {self._threshold_pct}%",
            fill=ACCENT_AMBER,
            font=("Segoe UI", 8, "bold"),
        )

        # Optional comparison profile curve
        if self._preview_dry is not None and self._preview_wet is not None:
            p_pts = self._curve_points(self._preview_dry, self._preview_wet, to_x, to_y)
            self.create_line(*p_pts, fill=ACCENT_PURPLE, width=2, dash=(6, 4))

        # Active ESP32 curve
        esp_pts = self._curve_points(self._dry_adc, self._wet_adc, to_x, to_y)
        self.create_line(*esp_pts, fill=ACCENT_WATER, width=2.5)

        # WET 100% and DRY 0% anchor markers
        wx, wy = to_x(wet_clamped), to_y(100.0)
        dx, dy = to_x(dry_clamped), to_y(0.0)
        self.create_oval(wx - 5, wy - 5, wx + 5, wy + 5, fill=ACCENT_WATER, outline=FG_MAIN, width=1.5)
        self.create_text(
            wx + 8,
            wy + 10,
            anchor="w",
            text=f"WET 100% ({self._wet_adc})",
            fill=ACCENT_WATER,
            font=("Consolas", 8, "bold"),
        )
        self.create_oval(dx - 5, dy - 5, dx + 5, dy + 5, fill=ACCENT_RED, outline=FG_MAIN, width=1.5)
        self.create_text(
            dx - 8,
            dy - 10,
            anchor="e",
            text=f"DRY 0% ({self._dry_adc})",
            fill=ACCENT_RED,
            font=("Consolas", 8, "bold"),
        )

        # Live point + crosshair
        lx = to_x(self._live_adc)
        ly = to_y(self._live_pct)
        self.create_line(lx, pad_t, lx, pad_t + ph, fill=BORDER_LIGHT, width=1, dash=(3, 3))
        self.create_line(pad_l, ly, pad_l + pw, ly, fill=BORDER_LIGHT, width=1, dash=(3, 3))
        self.create_oval(lx - 9, ly - 9, lx + 9, ly + 9, fill="", outline=ACCENT_GREEN, width=1.5)
        self.create_oval(lx - 4, ly - 4, lx + 4, ly + 4, fill=ACCENT_GREEN, outline=FG_MAIN, width=1.5)

        lbl_anchor = "w" if lx < pad_l + pw * 0.65 else "e"
        lbl_dx = 12 if lbl_anchor == "w" else -12
        self.create_text(
            lx + lbl_dx,
            max(pad_t + 12, ly - 10),
            anchor=lbl_anchor,
            text=f"LIVE: {self._live_adc} ADC → {self._live_pct:.1f}%",
            fill=ACCENT_GREEN,
            font=("Consolas", 9, "bold"),
        )

        # Axis title
        self.create_text(
            pad_l + pw / 2.0,
            h - 6,
            text="Raw ADC (12-bit: 0 = Rất ướt · 4095 = Khô/Hở mạch)",
            fill=FG_DIM,
            font=("Segoe UI", 8),
        )


class LiveSoilChartCanvas(tk.Canvas):
    """Scrolling time-series chart supporting %, raw ADC, and mV channels with event markers."""

    MAX_POINTS = 300

    def __init__(self, parent: tk.Widget, height: int = 230) -> None:
        super().__init__(
            parent,
            height=height,
            bg=BG_DARK_WELL,
            highlightbackground=BORDER,
            highlightthickness=1,
            bd=0,
        )
        # Each sample: (timestamp, pct, adc, mv)
        self._samples: collections.deque[tuple[float, float, int, int]] = collections.deque(maxlen=self.MAX_POINTS)
        # Each marker: (timestamp, label, color)
        self._markers: collections.deque[tuple[float, str, str]] = collections.deque(maxlen=40)
        self._channel: str = "pct"  # "pct" | "adc" | "mv"
        self._threshold_pct: int = DEFAULT_THRESHOLD_PCT
        self.bind("<Configure>", lambda _e: self.redraw())
        self.redraw()

    def set_channel(self, channel: str) -> None:
        if channel in ("pct", "adc", "mv"):
            self._channel = channel
            self.redraw()

    def set_threshold(self, threshold_pct: int) -> None:
        self._threshold_pct = int(threshold_pct)
        self.redraw()

    def append_sample(self, ts: float, pct: float, adc: int, mv: int) -> None:
        self._samples.append((float(ts), float(pct), int(adc), int(mv)))
        self.redraw()

    def add_marker(self, ts: float, label: str, color: str = ACCENT_PURPLE) -> None:
        self._markers.append((float(ts), label, color))
        self.redraw()

    def clear(self) -> None:
        self._samples.clear()
        self._markers.clear()
        self.redraw()

    def _channel_meta(self) -> tuple[str, float, float, str, str]:
        if self._channel == "adc":
            return ("Raw ADC (MA16)", 0.0, float(ADC_MAX), ACCENT_PURPLE, "#1F1733")
        if self._channel == "mv":
            return ("Điện áp (mV)", 0.0, float(ADC_VREF_MV), ACCENT_AMBER, "#2A2011")
        return ("Độ ẩm đất (%)", 0.0, 100.0, ACCENT_WATER, "#102838")

    def redraw(self) -> None:
        self.delete("all")
        w = max(320, self.winfo_width() if self.winfo_width() > 10 else 520)
        h = max(180, self.winfo_height() if self.winfo_height() > 10 else 230)

        pad_l, pad_r, pad_t, pad_b = 50, 16, 26, 24
        pw = max(60.0, w - pad_l - pad_r)
        ph = max(60.0, h - pad_t - pad_b)

        title, y_min, y_max, line_color, fill_color = self._channel_meta()

        # Horizontal grid
        for i in range(5):
            frac = i / 4.0
            y = pad_t + ph * (1.0 - frac)
            val = y_min + (y_max - y_min) * frac
            self.create_line(pad_l, y, pad_l + pw, y, fill="#172033", width=1)
            lbl = f"{val:.0f}%" if self._channel == "pct" else f"{val:.0f}"
            self.create_text(pad_l - 6, y, anchor="e", text=lbl, fill=FG_DIM, font=("Consolas", 8))

        self.create_rectangle(pad_l, pad_t, pad_l + pw, pad_t + ph, outline=BORDER, width=1)

        if self._channel == "pct":
            y_thr = pad_t + ph * (1.0 - max(0.0, min(100.0, float(self._threshold_pct))) / 100.0)
            self.create_line(pad_l, y_thr, pad_l + pw, y_thr, fill=ACCENT_AMBER, width=1, dash=(5, 4))

        samples = list(self._samples)
        if not samples:
            self.create_text(
                pad_l + pw / 2.0,
                pad_t + ph / 2.0,
                text="Đang chờ dữ liệu cảm biến đất...",
                fill=FG_DIM,
                font=("Segoe UI", 10),
            )
            return

        vals = [
            s[1] if self._channel == "pct" else (float(s[2]) if self._channel == "adc" else float(s[3]))
            for s in samples
        ]
        n = len(vals)
        v_min, v_max = min(vals), max(vals)
        v_avg = sum(vals) / n

        def idx_to_x(idx: int) -> float:
            if n <= 1:
                return pad_l + pw
            return pad_l + (idx / float(n - 1)) * pw

        def val_to_y(val: float) -> float:
            span = max(1e-6, y_max - y_min)
            norm = max(0.0, min(1.0, (val - y_min) / span))
            return pad_t + ph * (1.0 - norm)

        # Area polygon + line
        coords: list[float] = []
        for idx, val in enumerate(vals):
            coords.extend([idx_to_x(idx), val_to_y(val)])

        if n >= 2:
            poly = [idx_to_x(0), pad_t + ph, *coords, idx_to_x(n - 1), pad_t + ph]
            self.create_polygon(*poly, fill=fill_color, outline="")
            self.create_line(*coords, fill=line_color, width=2, smooth=False)
        else:
            cx, cy = coords[0], coords[1]
            self.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, fill=line_color, outline=FG_MAIN)

        # Event markers mapped by nearest timestamp
        t0, t1 = samples[0][0], samples[-1][0]
        if n >= 2 and t1 > t0:
            for mts, mlabel, mcolor in self._markers:
                if t0 <= mts <= t1:
                    mx = pad_l + ((mts - t0) / (t1 - t0)) * pw
                    self.create_line(mx, pad_t, mx, pad_t + ph, fill=mcolor, width=1.5, dash=(3, 3))
                    self.create_text(mx + 3, pad_t + 9, anchor="w", text=mlabel, fill=mcolor, font=("Segoe UI", 7, "bold"))

        # Top stats bar
        unit = "%" if self._channel == "pct" else (" ADC" if self._channel == "adc" else " mV")
        self.create_text(
            pad_l + 4,
            12,
            anchor="w",
            text=title,
            fill=FG_MAIN,
            font=("Segoe UI", 9, "bold"),
        )
        self.create_text(
            pad_l + pw - 2,
            12,
            anchor="e",
            text=f"Min {v_min:.1f}{unit} · Avg {v_avg:.1f}{unit} · Max {v_max:.1f}{unit}  (n={n})",
            fill=FG_SUB,
            font=("Consolas", 8, "bold"),
        )
        self.create_text(
            pad_l + pw - 2,
            pad_t + ph + 12,
            anchor="e",
            text=f"Mới nhất: {vals[-1]:.1f}{unit}",
            fill=line_color,
            font=("Consolas", 8, "bold"),
        )

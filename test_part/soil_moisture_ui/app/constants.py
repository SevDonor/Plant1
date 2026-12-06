"""Hardware, firmware protocol, calibration, and Dark Botanical IoT UI constants."""

from __future__ import annotations

FW_EXPECTED = "APLANT_UNIFIED_v2.0"

DEFAULT_BAUD = 115200
BAUD_OPTIONS = (115200, 460800, 921600)

SOIL_ADC_PIN = 3
ADC_MIN = 0
ADC_MAX = 4095
ADC_VREF_MV = 3300

DEFAULT_DRY_ADC = 3200
DEFAULT_WET_ADC = 1100
DEFAULT_THRESHOLD_PCT = 30
THRESHOLD_MIN = 10
THRESHOLD_MAX = 85
SOIL_HYSTERESIS_PCT = 5

TEL_MS_MIN = 100
TEL_MS_MAX = 10000
DEFAULT_TEL_MS = 500
TEL_MS_PRESETS = [
    ("100 ms (Hiệu chuẩn)", 100),
    ("250 ms (Nhanh)", 250),
    ("500 ms (Mặc định)", 500),
    ("1000 ms (Tiết kiệm)", 1000),
]

MIN_VALID_SPAN = 100
RECOMMENDED_SPAN_GOOD = 1000
RECOMMENDED_SPAN_OK = 500

STABILITY_WINDOW = 20
STABILITY_STD_GOOD = 12.0
STABILITY_STD_WARN = 30.0

# Dark Botanical IoT Palette
BG_ROOT = "#0B1120"
BG_SURFACE = "#0F172A"
BG_CARD = "#1B2336"
BG_INP = "#1E293B"
BG_DARK_WELL = "#05070B"

BORDER = "#334155"
BORDER_LIGHT = "#475569"

FG_MAIN = "#F8FAFC"
FG_SUB = "#CBD5E1"
FG_DIM = "#94A3B8"

ACCENT_GREEN = "#22C55E"
ACCENT_WATER = "#38BDF8"
ACCENT_AMBER = "#F59E0B"
ACCENT_RED = "#EF4444"
ACCENT_PURPLE = "#A855F7"

SIM_PRESETS = [
    ("Không khí khô (0%)", 3200),
    ("Đất rất khô (~15%)", 2885),
    ("Đất lý tưởng (~55%)", 2045),
    ("Đất ẩm (~80%)", 1520),
    ("Ngâm nước (100%)", 1100),
    ("Lỗi hở mạch", 4090),
]

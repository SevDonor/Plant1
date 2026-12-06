"""Data models and firmware-matched calculations for Capacitive Soil Moisture Sensor."""

from __future__ import annotations

from dataclasses import dataclass

from .constants import (
    ACCENT_AMBER,
    ACCENT_GREEN,
    ACCENT_RED,
    ACCENT_WATER,
    ADC_MAX,
    ADC_MIN,
    ADC_VREF_MV,
    MIN_VALID_SPAN,
)


def compute_soil_pct(adc: int, dry_adc: int, wet_adc: int) -> float:
    """Convert raw ADC to soil moisture percentage using the exact firmware formula."""
    span = max(MIN_VALID_SPAN, int(dry_adc) - int(wet_adc))
    pct = (int(dry_adc) - int(adc)) * 100.0 / float(span)
    return max(0.0, min(100.0, pct))


def adc_to_estimated_mv(adc: int) -> int:
    """Estimate sensor voltage (mV) from 12-bit ADC value assuming 3.3V reference."""
    clamped = max(ADC_MIN, min(ADC_MAX, int(adc)))
    return int(round(clamped * ADC_VREF_MV / float(ADC_MAX)))


def classify_moisture_level(pct: float, threshold_pct: int) -> tuple[str, str, str]:
    """Classify soil moisture level relative to threshold into (code, label_vi, color_hex)."""
    if pct < float(threshold_pct):
        return ("DRY", "Cần tưới (Dưới ngưỡng)", ACCENT_RED)
    if pct < float(threshold_pct + 15):
        return ("LOW", "Hơi khô", ACCENT_AMBER)
    if pct <= 80.0:
        return ("IDEAL", "Độ ẩm lý tưởng", ACCENT_GREEN)
    return ("WET", "Rất ẩm / Bão hòa", ACCENT_WATER)


def evaluate_sensor_health(adc: int, dry_adc: int, wet_adc: int) -> tuple[str, str, str]:
    """Evaluate soil probe wiring and calibration bounds into (status_code, message_vi, color_hex)."""
    if adc <= 120:
        return ("SHORT", "Nghi ngờ chập mass / lỗi chân ADC (ADC quá thấp)", ACCENT_RED)
    if adc >= 4050:
        return ("OPEN", "Nghi ngờ đứt dây / hở mạch ADC (ADC chạm trần)", ACCENT_RED)
    if dry_adc <= wet_adc or (dry_adc - wet_adc) < 200:
        return ("BAD_CAL", "Mốc Khô/Ướt bị ngược hoặc dải quá hẹp (<200 ADC)", ACCENT_AMBER)
    if adc > dry_adc + 150:
        return ("OVER_DRY", "ADC cao hơn mốc Khô 0% đã lưu — nên hiệu chuẩn lại", ACCENT_AMBER)
    if adc < wet_adc - 150:
        return ("OVER_WET", "ADC thấp hơn mốc Ướt 100% đã lưu — nên hiệu chuẩn lại", ACCENT_AMBER)
    return ("OK", "Cảm biến hoạt động ổn định trong dải hiệu chuẩn", ACCENT_GREEN)


@dataclass
class SoilTelemetry:
    """Normalized telemetry snapshot for soil moisture and irrigation interlock."""

    timestamp: float
    soil_pct: float
    soil_adc: int
    soil_mv: int
    soil_dry_adc: int
    soil_wet_adc: int
    threshold_pct: int
    tank_ok: bool
    pump_on: bool
    pump_phase: str
    pump_mode: str
    consecutive_cycles: int
    daily_cycles: int
    err_codes: int
    uptime_ms: int
    source: str = "SERIAL"


@dataclass
class StabilityStats:
    """Rolling signal stability summary over recent ADC/mV samples."""

    count: int
    mean_adc: float
    std_adc: float
    min_adc: int
    max_adc: int
    mean_mv: float
    status: str
    ready: bool


@dataclass
class CalibrationProfile:
    """Saved soil calibration profile for a specific substrate or plant type."""

    name: str
    soil_type: str
    dry_adc: int
    wet_adc: int
    threshold_pct: int
    notes: str
    updated_at: str

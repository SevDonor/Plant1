"""Rolling signal stability analyzer, calibration quality evaluator, and JSON profile store."""

from __future__ import annotations

import collections
import json
import math
from datetime import datetime
from pathlib import Path

from .constants import (
    ACCENT_AMBER,
    ACCENT_GREEN,
    ACCENT_RED,
    ACCENT_WATER,
    MIN_VALID_SPAN,
    RECOMMENDED_SPAN_GOOD,
    RECOMMENDED_SPAN_OK,
    STABILITY_STD_GOOD,
    STABILITY_STD_WARN,
    STABILITY_WINDOW,
)
from .models import CalibrationProfile, StabilityStats


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def default_profiles() -> list[CalibrationProfile]:
    """Return the 4 starter soil calibration profiles for A.Plant."""
    stamp = _now_iso()
    return [
        CalibrationProfile(
            name="Mặc định ESP32-S3 (APLANT_UNIFIED_v2.0)",
            soil_type="Mặc định Firmware",
            dry_adc=3200,
            wet_adc=1100,
            threshold_pct=30,
            notes="Mốc gốc trong NVS của firmware hợp nhất APLANT_UNIFIED_v2.0.",
            updated_at=stamp,
        ),
        CalibrationProfile(
            name="Đất trộn Perlite / Cây để bàn",
            soil_type="Đất tơi xốp",
            dry_adc=2950,
            wet_adc=1250,
            threshold_pct=35,
            notes="Phù hợp cây cảnh để bàn trong nhà (Trầu bà, Kim ngân, Lưỡi hổ).",
            updated_at=stamp,
        ),
        CalibrationProfile(
            name="Sen đá / Xương rồng (Ưa khô)",
            soil_type="Đất thoát nước nhanh",
            dry_adc=3100,
            wet_adc=1300,
            threshold_pct=20,
            notes="Ngưỡng tưới thấp để tránh úng rễ cây mọng nước.",
            updated_at=stamp,
        ),
        CalibrationProfile(
            name="Giá thể Xơ dừa (Giữ ẩm cao)",
            soil_type="Xơ dừa / Mùn ẩm",
            dry_adc=2850,
            wet_adc=1150,
            threshold_pct=40,
            notes="Mốc ướt/khô dịch chuyển nhẹ do điện dung nền giá thể ẩm.",
            updated_at=stamp,
        ),
    ]


class StabilityAnalyzer:
    """Measure rolling ADC/mV stability to guide two-point calibration."""

    def __init__(self, window: int = STABILITY_WINDOW) -> None:
        self.window = max(5, int(window))
        self._adc_buf: collections.deque[int] = collections.deque(maxlen=self.window)
        self._mv_buf: collections.deque[int] = collections.deque(maxlen=self.window)

    def reset(self) -> None:
        self._adc_buf.clear()
        self._mv_buf.clear()

    def current_stats(self) -> StabilityStats:
        cnt = len(self._adc_buf)
        if cnt == 0:
            return StabilityStats(
                count=0,
                mean_adc=0.0,
                std_adc=0.0,
                min_adc=0,
                max_adc=0,
                mean_mv=0.0,
                status="WAIT",
                ready=False,
            )

        vals = list(self._adc_buf)
        mean_adc = sum(vals) / cnt
        mean_mv = sum(self._mv_buf) / cnt
        min_adc = min(vals)
        max_adc = max(vals)

        if cnt < 5:
            std_adc = 0.0
            if cnt > 1:
                var = sum((v - mean_adc) ** 2 for v in vals) / (cnt - 1)
                std_adc = math.sqrt(var)
            return StabilityStats(
                count=cnt,
                mean_adc=mean_adc,
                std_adc=std_adc,
                min_adc=min_adc,
                max_adc=max_adc,
                mean_mv=mean_mv,
                status="WAIT",
                ready=False,
            )

        var = sum((v - mean_adc) ** 2 for v in vals) / (cnt - 1)
        std_adc = math.sqrt(var)

        if std_adc <= STABILITY_STD_GOOD:
            status, ready = "STABLE", True
        elif std_adc <= STABILITY_STD_WARN:
            status, ready = "NOISY", True
        else:
            status, ready = "UNSTABLE", False

        return StabilityStats(
            count=cnt,
            mean_adc=mean_adc,
            std_adc=std_adc,
            min_adc=min_adc,
            max_adc=max_adc,
            mean_mv=mean_mv,
            status=status,
            ready=ready,
        )

    def push(self, adc: int, mv: int) -> StabilityStats:
        self._adc_buf.append(int(adc))
        self._mv_buf.append(int(mv))
        return self.current_stats()


def evaluate_calibration_quality(dry_adc: int, wet_adc: int) -> dict[str, object]:
    """Score two-point calibration quality based on effective ADC span and resolution."""
    raw_span = int(dry_adc) - int(wet_adc)
    if raw_span < MIN_VALID_SPAN:
        return {
            "span": raw_span,
            "adc_per_pct": 0.0,
            "grade": "INVALID",
            "label": "Không hợp lệ (Mốc ngược hoặc Span < 100)",
            "color": ACCENT_RED,
            "advice": "Mốc Khô 0% phải lớn hơn mốc Ướt 100% ít nhất 500 ADC. Hãy hiệu chuẩn lại cả 2 bước.",
        }

    adc_per_pct = round(raw_span / 100.0, 2)
    if raw_span >= RECOMMENDED_SPAN_GOOD:
        return {
            "span": raw_span,
            "adc_per_pct": adc_per_pct,
            "grade": "EXCELLENT",
            "label": "Rất tốt (Dải đo rộng, độ phân giải cao)",
            "color": ACCENT_GREEN,
            "advice": f"Biên độ {raw_span} ADC ({adc_per_pct:.1f} ADC / 1%) cho độ mịn rất tốt khi bám ngưỡng tưới.",
        }
    if raw_span >= RECOMMENDED_SPAN_OK:
        return {
            "span": raw_span,
            "adc_per_pct": adc_per_pct,
            "grade": "OK",
            "label": "Chấp nhận được",
            "color": ACCENT_WATER,
            "advice": f"Biên độ {raw_span} ADC dùng ổn định. Nếu có thể, nhúng sâu hơn tới vạch cảnh báo khi chốt mốc Ướt.",
        }
    return {
        "span": raw_span,
        "adc_per_pct": adc_per_pct,
        "grade": "POOR",
        "label": "Dải đo hẹp (Nhạy nhiễu)",
        "color": ACCENT_AMBER,
        "advice": f"Biên độ chỉ {raw_span} ADC (<500). Kiểm tra lại nguồn 3.3V, lau khô đầu dò trước khi chốt Khô 0%.",
    }


class CalibrationProfileStore:
    """Persistent JSON store for soil calibration profiles."""

    def __init__(self, file_path: str | Path) -> None:
        self.file_path = Path(file_path)
        self._profiles: list[CalibrationProfile] = []
        self._load_or_init()

    def _load_or_init(self) -> None:
        if not self.file_path.exists():
            self._profiles = default_profiles()
            self.save()
            return

        try:
            raw = json.loads(self.file_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                loaded = [self._from_dict(item) for item in raw if isinstance(item, dict)]
                if loaded:
                    self._profiles = loaded
                    return
        except Exception:
            pass

        self._profiles = default_profiles()
        self.save()

    @staticmethod
    def _from_dict(item: dict) -> CalibrationProfile:
        return CalibrationProfile(
            name=str(item.get("name", "Hồ sơ mới")).strip() or "Hồ sơ mới",
            soil_type=str(item.get("soil_type", "Tùy chỉnh")).strip() or "Tùy chỉnh",
            dry_adc=int(item.get("dry_adc", 3200)),
            wet_adc=int(item.get("wet_adc", 1100)),
            threshold_pct=int(item.get("threshold_pct", 30)),
            notes=str(item.get("notes", "")),
            updated_at=str(item.get("updated_at", _now_iso())),
        )

    @staticmethod
    def _to_dict(profile: CalibrationProfile) -> dict:
        return {
            "name": profile.name,
            "soil_type": profile.soil_type,
            "dry_adc": int(profile.dry_adc),
            "wet_adc": int(profile.wet_adc),
            "threshold_pct": int(profile.threshold_pct),
            "notes": profile.notes,
            "updated_at": profile.updated_at,
        }

    def save(self) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [self._to_dict(p) for p in self._profiles]
        self.file_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_profiles(self) -> list[CalibrationProfile]:
        return list(self._profiles)

    def get(self, name: str) -> CalibrationProfile | None:
        for p in self._profiles:
            if p.name == name:
                return p
        return None

    def upsert(self, profile: CalibrationProfile) -> None:
        updated = CalibrationProfile(
            name=profile.name.strip() or "Hồ sơ mới",
            soil_type=profile.soil_type.strip() or "Tùy chỉnh",
            dry_adc=int(profile.dry_adc),
            wet_adc=int(profile.wet_adc),
            threshold_pct=int(profile.threshold_pct),
            notes=profile.notes,
            updated_at=profile.updated_at or _now_iso(),
        )
        for idx, existing in enumerate(self._profiles):
            if existing.name == updated.name:
                self._profiles[idx] = updated
                self.save()
                return
        self._profiles.append(updated)
        self.save()

    def delete(self, name: str) -> bool:
        before = len(self._profiles)
        self._profiles = [p for p in self._profiles if p.name != name]
        if len(self._profiles) != before:
            self.save()
            return True
        return False

    def export_to(self, path: str | Path) -> None:
        target = Path(path)
        payload = [self._to_dict(p) for p in self._profiles]
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def import_from(self, path: str | Path) -> int:
        source = Path(path)
        raw = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("File JSON không phải danh sách hồ sơ hợp lệ.")
        count = 0
        for item in raw:
            if isinstance(item, dict) and "name" in item:
                self.upsert(self._from_dict(item))
                count += 1
        return count

"""Serial protocol parser, background serial worker, and firmware-faithful simulator."""

from __future__ import annotations

import collections
import json
import queue
import random
import threading
import time
from typing import Any

try:
    import serial
    import serial.tools.list_ports
except ImportError as exc:  # pragma: no cover
    raise SystemExit("Thiếu thư viện 'pyserial'. Hãy chạy: pip install pyserial") from exc

from .constants import (
    ADC_MAX,
    ADC_MIN,
    DEFAULT_BAUD,
    DEFAULT_DRY_ADC,
    DEFAULT_TEL_MS,
    DEFAULT_THRESHOLD_PCT,
    DEFAULT_WET_ADC,
    FW_EXPECTED,
    SOIL_ADC_PIN,
    SOIL_HYSTERESIS_PCT,
    TEL_MS_MAX,
    TEL_MS_MIN,
    THRESHOLD_MAX,
    THRESHOLD_MIN,
)
from .models import SoilTelemetry, adc_to_estimated_mv, compute_soil_pct


def parse_serial_line(line: str) -> dict[str, Any]:
    """Parse one line from ESP32-S3 APLANT_UNIFIED_v2.0 serial output."""
    text = line.strip()
    if not text:
        return {"kind": "raw", "msg": ""}

    for prefix, kind in (("TEL:", "tel"), ("EVT:", "evt"), ("ACK:", "ack")):
        if text.startswith(prefix):
            payload = text[len(prefix) :].strip()
            try:
                obj = json.loads(payload)
                if isinstance(obj, dict):
                    return {"kind": kind, "data": obj}
            except json.JSONDecodeError:
                return {"kind": "raw", "msg": text}

    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict) and ("soil_adc" in obj or "soil_pct" in obj):
                return {"kind": "tel", "data": obj}
        except json.JSONDecodeError:
            pass

    return {"kind": "raw", "msg": text}


def telemetry_from_dict(data: dict[str, Any], source: str = "SERIAL") -> SoilTelemetry:
    """Safely map a parsed TEL dictionary into a SoilTelemetry dataclass."""
    dry_adc = int(data.get("soil_dry_adc", DEFAULT_DRY_ADC))
    wet_adc = int(data.get("soil_wet_adc", DEFAULT_WET_ADC))
    soil_adc = int(data.get("soil_adc", data.get("adc", 0)))
    soil_mv = int(data.get("soil_mv", adc_to_estimated_mv(soil_adc)))
    if "soil_pct" in data:
        soil_pct = float(data["soil_pct"])
    else:
        soil_pct = compute_soil_pct(soil_adc, dry_adc, wet_adc)

    return SoilTelemetry(
        timestamp=float(data.get("timestamp", time.time())),
        soil_pct=max(0.0, min(100.0, soil_pct)),
        soil_adc=soil_adc,
        soil_mv=soil_mv,
        soil_dry_adc=dry_adc,
        soil_wet_adc=wet_adc,
        threshold_pct=int(data.get("threshold_pct", DEFAULT_THRESHOLD_PCT)),
        tank_ok=bool(data.get("tank_ok", True)),
        pump_on=bool(data.get("pump_on", False)),
        pump_phase=str(data.get("pump_phase", "IDLE")),
        pump_mode=str(data.get("pump_mode", "AUTO")),
        consecutive_cycles=int(data.get("consecutive_cycles", 0)),
        daily_cycles=int(data.get("daily_cycles", 0)),
        err_codes=int(data.get("err_codes", 0)),
        uptime_ms=int(data.get("uptime_ms", 0)),
        source=source,
    )


class SerialWorker:
    """Non-blocking Serial reader/writer thread for Tkinter UI."""

    def __init__(self, rx_queue: queue.Queue[dict[str, Any]]) -> None:
        self.rx_queue = rx_queue
        self._ser: serial.Serial | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.port_name: str = ""
        self.baudrate: int = DEFAULT_BAUD

    @property
    def connected(self) -> bool:
        return self._ser is not None and self._ser.is_open

    @staticmethod
    def list_ports() -> list[dict[str, str]]:
        return [
            {"device": p.device, "description": p.description or p.device}
            for p in serial.tools.list_ports.comports()
        ]

    def connect(self, port: str, baud: int = DEFAULT_BAUD) -> None:
        self.disconnect()
        ser = serial.Serial(port=port, baudrate=baud, timeout=0.1, write_timeout=0.5)
        try:
            ser.dtr = False
            ser.rts = False
        except Exception:
            pass
        self._ser = ser
        self.port_name = port
        self.baudrate = baud
        self._stop.clear()
        self._thread = threading.Thread(target=self._reader_loop, name="SoilSerialReader", daemon=True)
        self._thread.start()

    def disconnect(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None
        self.port_name = ""

    def send(self, cmd: str) -> bool:
        with self._lock:
            if not self.connected or self._ser is None:
                return False
            try:
                payload = (cmd.strip() + "\n").encode("utf-8")
                self._ser.write(payload)
                self._ser.flush()
                return True
            except Exception as exc:
                self.rx_queue.put({"kind": "_error", "msg": f"Lỗi gửi Serial: {exc}"})
                return False

    def _reader_loop(self) -> None:
        buf = bytearray()
        while not self._stop.is_set():
            ser = self._ser
            if ser is None or not ser.is_open:
                break
            try:
                waiting = ser.in_waiting
                chunk = ser.read(waiting if waiting > 0 else 64)
                if not chunk:
                    continue
                buf.extend(chunk)
                while b"\n" in buf:
                    raw_line, _, rest = buf.partition(b"\n")
                    buf = bytearray(rest)
                    text = raw_line.decode("utf-8", errors="replace").strip()
                    if text:
                        self.rx_queue.put(parse_serial_line(text))
                if len(buf) > 8192:
                    buf.clear()
            except Exception as exc:
                if not self._stop.is_set():
                    self.rx_queue.put({"kind": "_disconnect", "msg": f"Mất kết nối Serial: {exc}"})
                break


class SimulatorEngine:
    """Firmware-faithful software simulator for soil sensor & 2-point calibration."""

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        self.target_adc: int = 2050
        self.noise_amp: float = 6.0
        self.dry_adc: int = DEFAULT_DRY_ADC
        self.wet_adc: int = DEFAULT_WET_ADC
        self.threshold_pct: int = DEFAULT_THRESHOLD_PCT
        self.tel_ms: int = DEFAULT_TEL_MS
        self.ma_buf: collections.deque[int] = collections.deque([self.target_adc] * 16, maxlen=16)
        self.soil_dry_sent: bool = False
        self.uptime_start: float = time.monotonic()
        self.tank_ok: bool = True
        self.pump_on: bool = False
        self.pump_phase: str = "IDLE"
        self.pump_mode: str = "AUTO"
        self.consecutive_cycles: int = 0
        self.daily_cycles: int = 0
        self.err_codes: int = 0

    def set_target_adc(self, adc: int) -> None:
        self.target_adc = max(ADC_MIN, min(ADC_MAX, int(adc)))

    def set_noise_amp(self, amp: float) -> None:
        self.noise_amp = max(0.0, float(amp))

    def _current_ma_adc(self) -> int:
        if not self.ma_buf:
            return self.target_adc
        return int(round(sum(self.ma_buf) / len(self.ma_buf)))

    def _build_tel_packet(self) -> dict[str, Any]:
        soil_adc = self._current_ma_adc()
        soil_mv = adc_to_estimated_mv(soil_adc)
        soil_pct = round(compute_soil_pct(soil_adc, self.dry_adc, self.wet_adc), 1)
        uptime_ms = int((time.monotonic() - self.uptime_start) * 1000)
        return {
            "kind": "tel",
            "data": {
                "soil_pct": soil_pct,
                "soil_adc": soil_adc,
                "soil_mv": soil_mv,
                "soil_dry_adc": self.dry_adc,
                "soil_wet_adc": self.wet_adc,
                "tank_ok": self.tank_ok,
                "pump_on": self.pump_on,
                "pump_phase": self.pump_phase,
                "pump_mode": self.pump_mode,
                "threshold_pct": self.threshold_pct,
                "consecutive_cycles": self.consecutive_cycles,
                "daily_cycles": self.daily_cycles,
                "err_codes": self.err_codes,
                "uptime_ms": uptime_ms,
            },
        }

    def tick(self) -> list[dict[str, Any]]:
        """Advance simulator by one telemetry cycle and return emitted packets."""
        sample = int(round(self.target_adc + self._rng.gauss(0.0, self.noise_amp)))
        sample = max(ADC_MIN, min(ADC_MAX, sample))
        self.ma_buf.append(sample)

        tel_pkt = self._build_tel_packet()
        packets: list[dict[str, Any]] = [tel_pkt]

        soil_pct = float(tel_pkt["data"]["soil_pct"])
        if soil_pct < float(self.threshold_pct) and not self.soil_dry_sent:
            self.soil_dry_sent = True
            packets.append(
                {
                    "kind": "evt",
                    "data": {"event": "SOIL_DRY", "detail": "Do am dat xuong duoi nguong"},
                }
            )
        elif soil_pct >= float(self.threshold_pct + SOIL_HYSTERESIS_PCT) and self.soil_dry_sent:
            self.soil_dry_sent = False

        return packets

    def handle_command(self, cmd: str) -> list[dict[str, Any]]:
        """Process a downlink serial command matching APLANT_UNIFIED_v2.0."""
        c = cmd.strip()
        if not c:
            return []

        if c == "PING":
            return [{"kind": "ack", "data": {"cmd": "PING", "pong": True, "sim": True}}]

        if c in ("INFO", "STATUS"):
            return [
                {
                    "kind": "ack",
                    "data": {
                        "cmd": "INFO",
                        "fw": FW_EXPECTED,
                        "sim": True,
                        "tel_ms": self.tel_ms,
                        "pins": {"soil": SOIL_ADC_PIN},
                    },
                }
            ]

        if c == "TEL_NOW":
            return [self._build_tel_packet()]

        if c.startswith("TEL_MS:"):
            try:
                val = int(c.split(":", 1)[1])
            except ValueError:
                val = DEFAULT_TEL_MS
            self.tel_ms = max(TEL_MS_MIN, min(TEL_MS_MAX, val))
            return [{"kind": "ack", "data": {"cmd": "TEL_MS", "ms": self.tel_ms}}]

        if c == "CAL_DRY":
            self.dry_adc = self._current_ma_adc()
            return [
                {"kind": "ack", "data": {"cmd": "CAL_DRY", "adc": self.dry_adc}},
                self._build_tel_packet(),
            ]

        if c == "CAL_WET":
            self.wet_adc = self._current_ma_adc()
            return [
                {"kind": "ack", "data": {"cmd": "CAL_WET", "adc": self.wet_adc}},
                self._build_tel_packet(),
            ]

        if c.startswith("THRESH:"):
            try:
                val = int(c.split(":", 1)[1])
            except ValueError:
                val = DEFAULT_THRESHOLD_PCT
            self.threshold_pct = max(THRESHOLD_MIN, min(THRESHOLD_MAX, val))
            return [
                {"kind": "ack", "data": {"cmd": "THRESH", "val": self.threshold_pct}},
                self._build_tel_packet(),
            ]

        if c == "NVS_RESET":
            self.dry_adc = DEFAULT_DRY_ADC
            self.wet_adc = DEFAULT_WET_ADC
            self.threshold_pct = DEFAULT_THRESHOLD_PCT
            self.soil_dry_sent = False
            return [
                {"kind": "ack", "data": {"cmd": "NVS_RESET", "ok": True}},
                self._build_tel_packet(),
            ]

        return [{"kind": "ack", "data": {"cmd": c, "ok": True, "sim": True}}]

"""Hardware coordinator: Simulator, USB Serial, Wi-Fi Hotspot TCP (:9000), MQTT, and P3 Safety."""

from __future__ import annotations

import base64
import json
import math
import random
import socket
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, QTimer, Signal

from .database import PlantDatabase
from .models import AppSettings, I2CDeviceInfo, TelemetryState
from .oled_engine import get_oled_library, map_emotion_to_expr

try:
    import serial
    import serial.tools.list_ports
except Exception:  # pragma: no cover
    serial = None

try:
    import paho.mqtt.client as mqtt
except Exception:  # pragma: no cover
    mqtt = None


class HardwareService(QObject):
    """Manages telemetry streaming, P3 watering safety, MPU-6050 pose, and device links."""

    telemetry_updated = Signal(object)  # TelemetryState
    event_occurred = Signal(dict)
    packet_logged = Signal(str, dict)  # channel ("UPLINK" | "EVENT" | "ACK"), payload
    i2c_scanned = Signal(list)
    alerts_changed = Signal(list)
    connection_changed = Signal(str)
    esp32_pcm_utterance = Signal(bytes)
    esp32_pcm_chunk = Signal(bytes)

    def __init__(self, config: AppSettings, db: PlantDatabase, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.db = db
        self.state = TelemetryState(
            soil_dry_adc=config.soil_dry_adc,
            soil_wet_adc=config.soil_wet_adc,
            soil_dry_mv=config.soil_dry_mv,
            soil_wet_mv=config.soil_wet_mv,
            speaker_vol=config.speaker_vol,
            mic_source="INMP441" if config.audio_input == "esp32_mic" else "MIC_PC",
            conn_kind=config.conn_mode,
        )
        self._alerts: List[Dict[str, Any]] = []
        self._i2c_devices: List[I2CDeviceInfo] = self._default_i2c()

        self._ser: Any = None
        self._serial_stop = threading.Event()
        self._serial_thread: Optional[threading.Thread] = None
        self._write_lock = threading.Lock()

        self._tcp_stop = threading.Event()
        self._tcp_server: Optional[socket.socket] = None
        self._tcp_client: Optional[socket.socket] = None
        self._tcp_thread: Optional[threading.Thread] = None
        self._tcp_client_addr = ""

        self._mqtt_client: Any = None

        self._sim_pump_end = 0.0
        self._sim_soak_end = 0.0
        self._sim_measure_end = 0.0
        self._sim_shake_until = 0.0
        self._sim_wake_until = 0.0
        self._sim_tilt_unlock_end = 0.0
        self._sim_emo_until = 0.0
        self._sim_emo = ""
        self._last_db_write = 0.0
        self._last_auto_water = 0.0
        self._tick = 0
        self._pcm_chunks: List[bytes] = []
        self._pcm_receiving = False

        self._oled_style: str = config.oled_style
        self._oled_expr: str = "normal"
        self._oled_frame_idx: int = 0
        self._oled_last_send: float = 0.0
        self._oled_last_payload: bytes = b""
        self._oled_last_emo_sent: str = ""
        self._oled_force_resend: bool = True
        self._night_sleep_triggered_key: Optional[str] = None

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start()

        self.apply_connection_mode(config.conn_mode)

    @staticmethod
    def _default_i2c() -> List[I2CDeviceInfo]:
        return [
            I2CDeviceInfo("0x23", "BH1750", "Cảm biến ánh sáng (Lux)", True, 1.4, 0),
            I2CDeviceInfo("0x38", "AHT20", "Nhiệt độ & Ẩm không khí", True, 2.1, 0),
            I2CDeviceInfo("0x76", "BMP280", "Áp suất khí quyển (hPa)", True, 1.8, 0),
            I2CDeviceInfo("0x68", "MPU-6050", "Gia tốc & Góc nghiêng 6 trục", True, 0.9, 0),
            I2CDeviceInfo("0x3C", "OLED Trái", "SSD1309 Mắt Trái (Wire)", True, 2.4, 0),
            I2CDeviceInfo("0x3D", "OLED Phải", "SSD1309 Mắt Phải (Wire1)", True, 2.5, 0),
        ]

    @staticmethod
    def list_serial_ports() -> List[str]:
        if serial is None:
            return []
        return [p.device for p in serial.tools.list_ports.comports()]

    def get_alerts(self) -> List[Dict[str, Any]]:
        return list(self._alerts)

    def clear_alerts(self) -> None:
        self._alerts.clear()
        self.alerts_changed.emit([])

    def _push_alert(self, severity: str, code: str, title: str, detail: str, action: str = "") -> None:
        now_str = datetime.now().strftime("%H:%M:%S")
        for a in self._alerts:
            if a["code"] == code:
                a["time"] = now_str
                a["detail"] = detail
                self.alerts_changed.emit(self.get_alerts())
                return
        self._alerts.insert(0, {
            "severity": severity,
            "code": code,
            "time": now_str,
            "title": title,
            "detail": detail,
            "action": action,
        })
        self._alerts = self._alerts[:20]
        self.alerts_changed.emit(self.get_alerts())

    def _clear_alert(self, code: str) -> None:
        before = len(self._alerts)
        self._alerts = [a for a in self._alerts if a["code"] != code]
        if len(self._alerts) != before:
            self.alerts_changed.emit(self.get_alerts())

    # ------------------------------------------------------------------
    # Connection management (SIMULATOR | USB_SERIAL | WIFI_TCP | MQTT)
    # ------------------------------------------------------------------
    def apply_connection_mode(self, mode: str) -> None:
        self.config.conn_mode = mode
        self.state.conn_kind = mode
        self._stop_serial()
        self._stop_tcp()
        self._stop_mqtt()

        if mode == "SIMULATOR":
            self.state.source_label = "Giả lập · Trực tiếp"
            self.connection_changed.emit(self.state.source_label)
        elif mode == "USB_SERIAL":
            ok = self._start_serial(self.config.com_port, self.config.baudrate)
            self.state.source_label = f"USB {self.config.com_port}" if ok else f"USB {self.config.com_port} (Chờ)"
            self.connection_changed.emit(self.state.source_label)
        elif mode == "WIFI_TCP":
            ok = self._start_tcp(self.config.tcp_host, self.config.tcp_port)
            self.state.source_label = f"Hotspot :{self.config.tcp_port}" if ok else "TCP Lỗi"
            self.connection_changed.emit(self.state.source_label)
        elif mode == "MQTT":
            ok = self._start_mqtt(self.config.mqtt_host, self.config.mqtt_port, self.config.mqtt_topic)
            self.state.source_label = f"MQTT {self.config.mqtt_host}" if ok else "MQTT Lỗi"
            self.connection_changed.emit(self.state.source_label)

        self.telemetry_updated.emit(self.state)

    def _start_serial(self, port: str, baudrate: int) -> bool:
        if serial is None or not port:
            return False
        try:
            self._ser = serial.Serial(port, baudrate=baudrate, timeout=0.25)
            self._serial_stop.clear()
            self._serial_thread = threading.Thread(target=self._serial_reader_loop, daemon=True)
            self._serial_thread.start()
            self._oled_force_resend = True
            self.send_raw_line("INFO")
            self.send_raw_line("TEL_NOW")
            self.send_sleep_config()
            self.send_oled_config()
            self.send_raw_line("ISLAND_SYNC:ON" if self.config.island_sync_enabled else "ISLAND_SYNC:OFF")
            return True
        except Exception as exc:
            self._ser = None
            self._push_alert("warn", "USB_ERR", "Không mở được cổng USB", str(exc))
            return False

    def _stop_serial(self) -> None:
        self._serial_stop.set()
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None

    def _serial_reader_loop(self) -> None:
        while not self._serial_stop.is_set() and self._ser is not None:
            try:
                raw = self._ser.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="ignore").strip()
                if line:
                    self._handle_protocol_line(line, "USB Serial")
            except Exception:
                time.sleep(0.2)

    def _start_tcp(self, host: str, port: int) -> bool:
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((host, int(port)))
            srv.listen(2)
            srv.settimeout(0.5)
            self._tcp_server = srv
            self._tcp_stop.clear()
            self._tcp_thread = threading.Thread(target=self._tcp_accept_loop, daemon=True)
            self._tcp_thread.start()
            return True
        except Exception as exc:
            self._push_alert("warn", "TCP_ERR", f"Không mở được TCP :{port}", str(exc))
            return False

    def _stop_tcp(self) -> None:
        self._tcp_stop.set()
        for s in (self._tcp_client, self._tcp_server):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass
        self._tcp_client = None
        self._tcp_server = None
        self._tcp_client_addr = ""

    def _tcp_accept_loop(self) -> None:
        while not self._tcp_stop.is_set() and self._tcp_server is not None:
            try:
                client, addr = self._tcp_server.accept()
            except socket.timeout:
                continue
            except Exception:
                break
            if self._tcp_client is not None:
                try:
                    self._tcp_client.close()
                except Exception:
                    pass
            self._tcp_client = client
            self._tcp_client_addr = f"{addr[0]}:{addr[1]}"
            self.state.source_label = f"Wi-Fi · {addr[0]}"
            self.connection_changed.emit(self.state.source_label)
            self._oled_force_resend = True
            self.send_raw_line("INFO")
            self.send_raw_line("TEL_NOW")
            self.send_sleep_config()
            self.send_oled_config()
            self.send_raw_line("ISLAND_SYNC:ON" if self.config.island_sync_enabled else "ISLAND_SYNC:OFF")
            client.settimeout(0.5)
            buf = ""
            while not self._tcp_stop.is_set():
                try:
                    chunk = client.recv(4096)
                    if not chunk:
                        break
                    buf += chunk.decode("utf-8", errors="ignore")
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        line = line.strip()
                        if line:
                            self._handle_protocol_line(line, f"Wi-Fi {addr[0]}")
                except socket.timeout:
                    continue
                except Exception:
                    break
            self._tcp_client = None
            self._tcp_client_addr = ""
            self.state.source_label = f"Hotspot :{self.config.tcp_port} (Chờ ESP32)"
            self.connection_changed.emit(self.state.source_label)

    def _start_mqtt(self, host: str, port: int, topic: str) -> bool:
        if mqtt is None:
            return False
        try:
            cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)

            def _on_msg(_c: Any, _u: Any, msg: Any) -> None:
                text = msg.payload.decode("utf-8", errors="ignore").strip()
                if text:
                    self._handle_protocol_line(f"TEL:{text}" if text.startswith("{") else text, "MQTT")

            cli.on_message = _on_msg
            cli.connect_async(host, int(port), 60)
            cli.subscribe(topic)
            cli.loop_start()
            self._mqtt_client = cli
            return True
        except Exception:
            return False

    def _stop_mqtt(self) -> None:
        if self._mqtt_client is not None:
            try:
                self._mqtt_client.loop_stop()
                self._mqtt_client.disconnect()
            except Exception:
                pass
            self._mqtt_client = None

    @property
    def is_device_connected(self) -> bool:
        return (self._ser is not None) or (self._tcp_client is not None)

    def send_raw_fast(self, cmd: str) -> bool:
        """Send command to ESP32 over USB/TCP without logging every PCM chunk to UI console."""
        line = cmd.strip()
        if not line:
            return False
        payload = (line + "\n").encode("utf-8")
        sent = False
        with self._write_lock:
            if self._ser is not None:
                try:
                    self._ser.write(payload)
                    sent = True
                except Exception:
                    pass
            if self._tcp_client is not None:
                try:
                    self._tcp_client.sendall(payload)
                    sent = True
                except Exception:
                    pass
        return sent

    def send_raw_line(self, cmd: str) -> bool:
        line = cmd.strip()
        if not line:
            return False
        payload = (line + "\n").encode("utf-8")
        sent = False
        with self._write_lock:
            if self._ser is not None:
                try:
                    self._ser.write(payload)
                    sent = True
                except Exception:
                    pass
            if self._tcp_client is not None:
                try:
                    self._tcp_client.sendall(payload)
                    sent = True
                except Exception:
                    pass
            if self._mqtt_client is not None:
                try:
                    self._mqtt_client.publish(f"{self.config.mqtt_topic}/cmd", line)
                    sent = True
                except Exception:
                    pass
        self.packet_logged.emit("ACK", {"cmd": line, "sent": sent, "ts": datetime.now().strftime("%H:%M:%S")})
        return sent

    def send_lip_level(self, level: int) -> None:
        lvl = max(0, min(100, int(level)))
        self.state.lip_level = lvl
        payload = f"LIP:{lvl}\n".encode("utf-8")
        with self._write_lock:
            if self._ser is not None:
                try:
                    self._ser.write(payload)
                except Exception:
                    pass
            if self._tcp_client is not None:
                try:
                    self._tcp_client.sendall(payload)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Protocol parsing (TEL:{...}, EVT:{...}, ACK:{...}, PCM_*, MIC_WAVE)
    # ------------------------------------------------------------------
    def _handle_protocol_line(self, line: str, src_label: str) -> None:
        if line.startswith("TEL:"):
            try:
                data = json.loads(line[4:])
            except Exception:
                return
            self._apply_telemetry_dict(data, src_label)
            self.packet_logged.emit("UPLINK", data)
        elif line.startswith("EVT:"):
            try:
                ev = json.loads(line[4:])
            except Exception:
                ev = {"event": "RAW", "detail": line[4:]}
            self.packet_logged.emit("EVENT", ev)
            self._apply_remote_event(ev)
        elif line.startswith("ACK:"):
            try:
                ack = json.loads(line[4:])
            except Exception:
                ack = {"raw": line[4:]}
            self.packet_logged.emit("ACK", ack)
            cmd_name = str(ack.get("cmd", "")).upper()
            if cmd_name == "I2C_SCAN":
                bus0 = set(ack.get("bus0", []))
                bus1 = set(ack.get("bus1", []))
                both = bus0 | bus1
                updated = [
                    I2CDeviceInfo("0x23", "BH1750", "Cảm biến ánh sáng (Lux)", ("0x23" in both or "0x5C" in both), 1.4, 0),
                    I2CDeviceInfo("0x38", "AHT20", "Nhiệt độ & Ẩm không khí", ("0x38" in both), 2.1, 0),
                    I2CDeviceInfo("0x76", "BMP280", "Áp suất khí quyển (hPa)", ("0x76" in both or "0x77" in both), 1.8, 0),
                    I2CDeviceInfo("0x68", "MPU-6050", "Gia tốc & Góc nghiêng 6 trục", ("0x68" in both or "0x69" in both), 0.9, 0),
                    I2CDeviceInfo("0x3C", "OLED Trái", "SSD1309 Mắt Trái (Wire)", ("0x3C" in bus0 or "0x3D" in bus0), 2.4, 0),
                    I2CDeviceInfo("0x3D", "OLED Phải", "SSD1309 Mắt Phải (Wire1)", ("0x3C" in bus1 or "0x3D" in bus1), 2.5, 1),
                ]
                self._i2c_devices = updated
                self.i2c_scanned.emit(list(updated))
            elif cmd_name == "INFO" and "fw" in ack:
                self.config.firmware_version = str(ack["fw"])
        elif line.startswith("PCM_START:"):
            self._pcm_chunks.clear()
            self._pcm_receiving = True
            raw = line.split(":", 1)[1]
            try:
                meta = json.loads(raw)
            except Exception:
                meta = {"raw": raw}
            meta["type"] = "PCM_START"
            self.packet_logged.emit("EVENT", meta)
        elif line.startswith("PCM_B64:"):
            if self._pcm_receiving:
                parts = line.split(":", 2)
                if len(parts) == 3:
                    try:
                        self._pcm_chunks.append(base64.b64decode(parts[2]))
                    except Exception:
                        pass
        elif line.startswith("PCM_END:"):
            self._pcm_receiving = False
            raw_bytes = b"".join(self._pcm_chunks)
            self._pcm_chunks.clear()
            raw = line.split(":", 1)[1]
            try:
                meta = json.loads(raw)
            except Exception:
                meta = {"raw": raw}
            meta["type"] = "PCM_END"
            self.packet_logged.emit("EVENT", meta)
            if raw_bytes:
                self.esp32_pcm_utterance.emit(raw_bytes)
        elif line.startswith("AUD:"):
            try:
                pcm = base64.b64decode(line[4:].strip())
                if pcm:
                    self.esp32_pcm_chunk.emit(pcm)
            except Exception:
                pass
        elif line.startswith("MIC_WAVE:"):
            try:
                w = json.loads(line[9:])
            except Exception:
                return
            rms_pct = float(w.get("rms", 0.0))
            self.state.mic_rms = rms_pct / 100.0 if rms_pct > 1.0 else rms_pct

    def _apply_telemetry_dict(self, d: Dict[str, Any], src_label: str) -> None:
        s = self.state
        s.source_label = src_label
        s.timestamp = time.time()
        for k in (
            "soil_pct", "soil_adc", "soil_mv", "soil_dry_adc", "soil_wet_adc",
            "soil_dry_mv", "soil_wet_mv", "temp_c", "air_hum_pct", "light_lux", "press_hpa",
            "tank_ok", "pump_on", "pump_phase", "pump_mode", "threshold_pct", "consecutive_cycles",
            "daily_cycles", "roll", "pitch", "dyn_g", "ax", "ay", "az", "gx", "gy", "gz",
            "emotion", "power_state", "rssi",
        ):
            if k in d:
                setattr(s, k, d[k])
        if "roll" in d:
            s.tilt_lr = float(d["roll"])
        if "pitch" in d:
            s.tilt_fb = float(d["pitch"])
        if "mic_rms_norm" in d:
            s.mic_rms = float(d["mic_rms_norm"])
        elif "mic_rms" in d:
            val = float(d["mic_rms"])
            s.mic_rms = val / 100.0 if val > 1.0 else val
        if "mic_db" in d:
            s.mic_db = float(d["mic_db"])
        elif "mic_dbfs" in d:
            s.mic_db = float(d["mic_dbfs"])
        if "pump_rem_ms" in d:
            s.pump_phase_remaining = max(0.0, float(d["pump_rem_ms"]) / 1000.0)
        if "err_codes" in d:
            ec = d["err_codes"]
            s.err_codes = f"0x{int(ec):04X}" if isinstance(ec, int) else str(ec)
        if "uptime_ms" in d:
            s.uptime_sec = int(d["uptime_ms"] // 1000)
        self._update_pose_from_angles()
        self._refresh_speech_and_emotion()
        self.telemetry_updated.emit(s)

    def _apply_remote_event(self, ev: Dict[str, Any]) -> None:
        name = str(ev.get("event", "")).upper()
        detail = str(ev.get("detail", ""))
        s = self.state
        s.last_event = name
        now_hm = datetime.now().strftime("%H:%M")
        if name == "TANK_EMPTY":
            s.tank_ok = False
            self._push_alert("danger", "TANK_EMPTY", "Cạn bình nước XKC-Y25", detail or "Đã khóa bơm chống cháy", "refill")
        elif name == "TANK_REFILLED":
            s.tank_ok = True
            self._clear_alert("TANK_EMPTY")
            self._clear_alert("PUMP_LOCKED")
        elif name == "SOIL_OVERWATER":
            self._push_alert("warn", "OVERWATER", "Đất >= 80% — Chống úng", detail or "Đã khóa bơm chống úng rễ")
        elif name == "WATERING_FAULT_ERROR":
            s.consecutive_cycles = 5
            self._push_alert("danger", "WATER_5_5", "Khóa tràn 5/5 chu kỳ", detail or "Độ ẩm không tăng sau 5 lần bơm", "unlock")
        elif name == "CRITICAL_TILT":
            self._push_alert("danger", "TILT", "Chậu bị ngã nghiêm trọng", detail, "tare")
        elif name == "TILT_NORMAL":
            self._clear_alert("TILT")
        elif name == "TAP":
            self.set_temporary_emotion("HAPPY", 2.4, "Hehe nhột quá Sen ơi, xoa đầu thích ghê!")
        elif name == "DOUBLE_TAP":
            self.set_temporary_emotion("LOVE", 2.6, "Chạm kép luôn nè, tui vui lắm á!")
        elif name == "SHAKE_PANIC":
            self._sim_shake_until = time.time() + 2.5
            self.set_temporary_emotion("DIZZY", 2.6, "Á chóng mặt quá Sen ơi, đừng lắc mạnh nữa!")
        elif name == "SLEEP_ENTER":
            s.power_state = "SLEEPING"
            s.emotion = "SLEEP"
            s.speech_text = detail or "Chúc Sen ngủ ngon nha..."
            s.speech_time = now_hm
            self._oled_last_payload = b""
            self.send_raw_line("OLED_POWER:0")
        elif name == "WAKE_UP":
            s.power_state = "ACTIVE"
            self._sim_wake_until = time.time() + 1.6
            s.emotion = "WAKING"
            s.speech_text = detail or "Tui tỉnh giấc rồi nè Sen ơi!"
            s.speech_time = now_hm
            self._oled_last_payload = b""
            self._oled_force_resend = True
            self.send_raw_line("OLED_POWER:1")
        self.db.insert_event("HARDWARE", name, name, detail, s.source_label)
        self.event_occurred.emit(ev)
        self.telemetry_updated.emit(s)

    # ------------------------------------------------------------------
    # User / AI Commands & P3 Safety Engine
    # ------------------------------------------------------------------
    def trigger_water_pulse(self, origin: str = "Người dùng") -> bool:
        s = self.state
        if s.is_pump_locked:
            self._push_alert("danger", "PUMP_LOCKED", "Không thể tưới", s.lock_reason)
            self.db.insert_event("ERROR", "WATER_DENIED", "Từ chối lệnh tưới", s.lock_reason, origin, "DENIED")
            return False

        self.send_raw_line(f"WATER:{int(self.config.pulse_sec)}")
        now = time.time()
        s.pump_on = True
        s.pump_phase = "PUMPING_3S"
        s.pump_phase_remaining = self.config.pulse_sec
        s.sys_state = "WATERING"
        s.consecutive_cycles = min(5, s.consecutive_cycles + 1)
        s.daily_cycles += 1
        s.est_pulses_left = max(0, s.est_pulses_left - 1)
        s.last_watered_at = datetime.now().strftime("%H:%M")
        s.speech_text = f"Đang bơm 1 xung {self.config.pulse_sec:.0f}s cho mát rễ nè Sen!"
        s.speech_time = s.last_watered_at

        self._sim_pump_end = now + self.config.pulse_sec
        self._sim_soak_end = self._sim_pump_end + self.config.soak_sec
        self._sim_measure_end = self._sim_soak_end + 1.0

        self.db.insert_event("WATERING", "PUMP_3S", f"Tưới xung {self.config.pulse_sec:.0f}s", f"Kích hoạt bởi {origin}", origin)
        self.db.insert_telemetry(s, event_tag="WATERING", detail={"origin": origin})
        self.telemetry_updated.emit(s)
        return True

    def trigger_estop(self, origin: str = "Người dùng") -> None:
        self.send_raw_line("ESTOP")
        s = self.state
        s.pump_on = False
        s.pump_phase = "IDLE"
        s.pump_phase_remaining = 0.0
        s.sys_state = "RUNNING"
        self._sim_pump_end = 0.0
        self._sim_soak_end = 0.0
        self._sim_measure_end = 0.0
        s.speech_text = "Đã dừng bơm khẩn cấp ngay lập tức!"
        s.speech_time = datetime.now().strftime("%H:%M")
        self.db.insert_event("WATERING", "ESTOP", "Dừng bơm khẩn cấp", f"Bởi {origin}", origin)
        self.telemetry_updated.emit(s)

    def mark_tank_refilled(self) -> None:
        s = self.state
        s.tank_ok = True
        s.est_pulses_left = 10
        self._clear_alert("TANK_EMPTY")
        self._clear_alert("PUMP_LOCKED")
        s.speech_text = "Cảm ơn Sen đã châm đầy bình nước! Sẵn sàng 10 xung tưới."
        s.speech_time = datetime.now().strftime("%H:%M")
        self.db.insert_event("WATERING", "TANK_REFILLED", "Đã châm đầy bình nước", "XKC-Y25 báo Đủ nước", "UI")
        self.telemetry_updated.emit(s)

    def unlock_pump_fault(self) -> None:
        self.send_raw_line("WATER_RESET")
        s = self.state
        s.consecutive_cycles = 0
        s.sys_state = "RUNNING"
        self._clear_alert("WATER_5_5")
        self._clear_alert("PUMP_LOCKED")
        self.db.insert_event("WATERING", "WATER_RESET", "Mở khóa an toàn 5/5", "Người dùng xác nhận cảm biến", "UI")
        self.telemetry_updated.emit(s)

    def set_pump_mode(self, mode: str) -> None:
        m = "MANUAL" if mode == "MANUAL" else "AUTO"
        self.state.pump_mode = m
        self.send_raw_line(f"MODE:{m}")
        self.telemetry_updated.emit(self.state)

    def set_threshold(self, pct: int) -> None:
        val = max(10, min(80, int(pct)))
        self.state.threshold_pct = val
        self.config.threshold_pct = val
        self.send_raw_line(f"THRESH:{val}")
        self.telemetry_updated.emit(self.state)

    def set_sleep(self, sleeping: bool) -> None:
        s = self.state
        if sleeping:
            self._sim_emo = ""
            self._sim_emo_until = 0.0
            self.send_raw_line("SLEEP")
            self.send_raw_line("OLED_POWER:0")
            self._oled_last_payload = b""
            s.power_state = "SLEEPING"
            s.emotion = "SLEEP"
            s.speech_text = "Chúc Sen ngủ ngon nha, tui nhắm mắt khò đây..."
        else:
            self.send_raw_line("OLED_POWER:1")
            self.send_raw_line("WAKE")
            self._oled_last_payload = b""
            self._oled_force_resend = True
            s.power_state = "ACTIVE"
            s.emotion = "WAKING"
            self._sim_wake_until = time.time() + 1.8
            s.speech_text = "Tui tỉnh giấc rồi nè Sen ơi!"
        s.speech_time = datetime.now().strftime("%H:%M")
        self.db.insert_event("POWER", "SLEEP" if sleeping else "WAKE", "Chế độ ngủ" if sleeping else "Đánh thức", "", "UI")
        self.telemetry_updated.emit(s)

    def set_speaker(self, vol: Optional[int] = None, muted: Optional[bool] = None, mode: Optional[str] = None) -> None:
        s = self.state
        if vol is not None:
            s.speaker_vol = max(0, min(100, int(vol)))
            self.config.speaker_vol = s.speaker_vol
            self.send_raw_line(f"SPK_VOL:{s.speaker_vol}")
        if muted is not None:
            s.speaker_muted = bool(muted)
            self.send_raw_line("SPK_SD:LOW" if s.speaker_muted else "SPK_SD:HIGH")
        if mode is not None:
            s.speaker_mode = mode
        self.telemetry_updated.emit(s)

    def test_speaker_tone(self) -> None:
        self.send_raw_line("SPK_SD:HIGH")
        self.send_raw_line("SPK_TONE:880:250")
        self.state.speech_text = "Bíp! Loa trên chậu cây hoạt động tốt!"
        self.state.speech_time = datetime.now().strftime("%H:%M")
        self.telemetry_updated.emit(self.state)

    def set_mic(self, source: Optional[str] = None, enabled: Optional[bool] = None) -> None:
        s = self.state
        if source is not None:
            s.mic_source = source
            self.config.audio_input = "esp32_mic" if source == "INMP441" else "pc_mic"
        if enabled is not None:
            s.mic_enabled = bool(enabled)
        self.telemetry_updated.emit(s)

    def set_temporary_emotion(self, emo: str, duration: float = 2.6, speech: Optional[str] = None) -> None:
        if self.state.power_state == "SLEEPING" and emo not in ("SLEEP", "WAKING"):
            if speech:
                self.state.speech_text = speech
                self.state.speech_time = datetime.now().strftime("%H:%M")
                self.telemetry_updated.emit(self.state)
            return
        self._sim_emo = emo
        self._sim_emo_until = time.time() + duration
        self.state.emotion = emo
        self._oled_force_resend = True
        if not get_oled_library().available:
            self.send_raw_line(f"EMO:{emo}")
        if speech:
            self.state.speech_text = speech
            self.state.speech_time = datetime.now().strftime("%H:%M")
        self.telemetry_updated.emit(self.state)

    def simulate_tap(self, double_tap: bool = False) -> None:
        s = self.state
        if s.power_state == "SLEEPING":
            self.set_sleep(False)
            return
        s.dyn_g = 0.48 if not double_tap else 0.72
        msg = "Hehe nhột quá Sen ơi, xoa đầu thích ghê!" if not double_tap else "Chạm kép luôn nè, tui vui lắm á!"
        self.set_temporary_emotion("LOVE" if double_tap else "HAPPY", 2.8, msg)
        self.db.insert_event("MPU", "DOUBLE_TAP" if double_tap else "TAP", "Chạm nhẹ chậu cây", msg, "MPU-6050")

    def simulate_shake(self) -> None:
        s = self.state
        if s.power_state == "SLEEPING":
            self.set_sleep(False)
        s.dyn_g = 1.65
        self._sim_shake_until = time.time() + 2.5
        self.set_temporary_emotion("DIZZY", 2.8, "Á chóng mặt quá Sen ơi, đừng lắc mạnh nữa!")
        self.db.insert_event("MPU", "SHAKE_PANIC", "Rung lắc mạnh", f"Gia tốc {s.dyn_g:.2f}g", "MPU-6050")

    def simulate_tilt(self, lr: float, fb: float) -> None:
        s = self.state
        s.tilt_lr = float(lr)
        s.tilt_fb = float(fb)
        s.roll = s.tilt_lr
        s.pitch = s.tilt_fb
        self._update_pose_from_angles()
        self._refresh_speech_and_emotion()
        self.telemetry_updated.emit(s)

    def calibrate_soil(self, dry_or_wet: str) -> None:
        s = self.state
        if dry_or_wet == "DRY":
            self.send_raw_line("CAL_DRY")
            s.soil_dry_adc = s.soil_adc
            s.soil_dry_mv = s.soil_mv
            self.config.soil_dry_adc = s.soil_adc
            self.config.soil_dry_mv = s.soil_mv
        else:
            self.send_raw_line("CAL_WET")
            s.soil_wet_adc = s.soil_adc
            s.soil_wet_mv = s.soil_mv
            self.config.soil_wet_adc = s.soil_adc
            self.config.soil_wet_mv = s.soil_mv
        self.config.save()

    def reset_soil_calibration(
        self,
        dry_adc: int = 3200,
        wet_adc: int = 1100,
        dry_mv: int = 2579,
        wet_mv: int = 886,
    ) -> None:
        """Reset soil moisture calibration bounds to factory defaults."""
        s = self.state
        s.soil_dry_adc = dry_adc
        s.soil_wet_adc = wet_adc
        s.soil_dry_mv = dry_mv
        s.soil_wet_mv = wet_mv
        self.config.soil_dry_adc = dry_adc
        self.config.soil_wet_adc = wet_adc
        self.config.soil_dry_mv = dry_mv
        self.config.soil_wet_mv = wet_mv
        self.config.save()
        self.send_raw_line(f"CAL_RESET:{dry_adc}:{wet_adc}")
        self.telemetry_updated.emit(s)

    def tare_mpu(self) -> None:
        self.send_raw_line("CAL_MPU")
        self.simulate_tilt(0.0, 0.0)
        self._clear_alert("TILT")
        self.state.tilt_lock_countdown = 0.0
        self.state.speech_text = "Đã cân bằng lại góc chuẩn 0° cho chậu rồi nhé!"
        self.state.speech_time = datetime.now().strftime("%H:%M")
        self.telemetry_updated.emit(self.state)

    def scan_i2c(self) -> List[I2CDeviceInfo]:
        self.send_raw_line("I2C_SCAN")
        for dev in self._i2c_devices:
            dev.latency_ms = round(random.uniform(0.7, 2.6), 1)
        self.i2c_scanned.emit(list(self._i2c_devices))
        return list(self._i2c_devices)

    @staticmethod
    def _compute_oled_flip(rot_l: int, rot_r: int) -> Tuple[int, int]:
        pair = (int(rot_l) % 360, int(rot_r) % 360)
        if pair in ((270, 90), (180, 180)):
            return 1, 1
        return 0, 0

    def send_sleep_config(self) -> None:
        """Push auto dark/night sleep & MPU wake sensitivity to ESP32."""
        c = self.config
        self.send_raw_line(f"SLEEP_CFG:{1 if c.auto_sleep_dark else 0}:{c.dark_lux_threshold}:{c.wake_sensitivity}")

    def sync_device_config(self) -> None:
        """Push watering P3, sleep/wake sensitivity, OLED, and speaker settings to connected ESP32."""
        c = self.config
        self.state.threshold_pct = max(10, min(80, int(c.threshold_pct)))
        self.send_raw_line(f"THRESH:{self.state.threshold_pct}")
        self.send_raw_line(f"WATER_CFG:{int(c.pulse_sec * 1000)}:{int(c.soak_sec * 1000)}:{int(c.max_cycles)}")
        self.send_raw_line(f"PUMP_PWM:{int(c.pump_pwm_pct)}:{int(c.cooldown_min)}:{int(c.overwater_lock_pct)}")
        self.send_sleep_config()
        self.send_raw_line(f"SPK_BUF_MS:{int(c.psram_buffer_ms)}")
        self.send_raw_line(f"SPK_VOL:{c.speaker_vol}")
        self.send_oled_config()
        self.send_raw_line("ISLAND_SYNC:ON" if c.island_sync_enabled else "ISLAND_SYNC:OFF")
        self.telemetry_updated.emit(self.state)

    def send_oled_config(self) -> None:
        """Push Dual OLED contrast, flip, invert, and mode to ESP32 using firmware protocol."""
        c = self.config
        contrast = max(1, min(255, round(int(c.oled_brightness) * 2.55)))
        self.send_raw_line(f"OLED_CONTRAST:{contrast}")
        flip_l, flip_r = self._compute_oled_flip(int(c.oled_rot_l), int(c.oled_rot_r))
        self.send_raw_line(f"OLED_FLIP:{flip_l}:{flip_r}")
        self.send_raw_line(f"OLED_INVERT:{1 if c.oled_invert else 0}")

        mode = (self.state.oled_mode or "NORMAL").strip().upper()
        if mode == "TEST":
            self.send_raw_line("OLED_POWER:1")
            self.send_raw_line("OLED_TEST")
            self._oled_last_payload = b""
        elif mode == "CLEAR":
            self.send_raw_line("OLED_CLEAR")
            self.send_raw_line("OLED_POWER:0")
            self._oled_last_payload = b""
        else:
            if self.state.power_state != "SLEEPING":
                self.send_raw_line("OLED_POWER:1")
            self._oled_force_resend = True
            self._oled_last_payload = b""
            if get_oled_library().available:
                if self.is_device_connected:
                    self.sync_oled_visual(c.oled_style, self._oled_expr, self.state.power_state, force=True)
            else:
                self.send_raw_line("OLED_MODE:AUTO")

    def sync_oled_visual(self, style: str, expr: str, power_state: str, force: bool = False) -> None:
        """Stream 1:1 OLED framebuffers (OLED_PAIR:<b64>) or fallback EMO: to connected ESP32."""
        target_style = style or self.config.oled_style
        target_expr = expr or map_emotion_to_expr(self.state.emotion, power_state)
        changed = (target_style != self._oled_style) or (target_expr != self._oled_expr)
        self._oled_style = target_style
        self._oled_expr = target_expr
        if changed:
            self._oled_frame_idx = 0

        if not self.is_device_connected:
            return
        if power_state == "SLEEPING" or (self.state.oled_mode or "NORMAL").strip().upper() in ("TEST", "CLEAR"):
            return

        now = time.monotonic()
        min_interval = 0.18 if self._tcp_client is not None else 0.35
        lib = get_oled_library()

        if lib.available:
            frames, frame_ms = lib.get_ssd1309_frames(
                target_style,
                target_expr,
                animated=bool(self.config.oled_animate),
                rot_l=int(self.config.oled_rot_l),
                rot_r=int(self.config.oled_rot_r),
            )
            if frames:
                if changed or force or self._oled_force_resend:
                    eff_interval = 0.06
                elif self.config.oled_animate and len(frames) > 1:
                    eff_interval = max(min_interval, frame_ms / 1000.0)
                else:
                    eff_interval = min_interval

                if not force and self._oled_last_payload and (now - self._oled_last_send) < eff_interval:
                    return

                payload = frames[self._oled_frame_idx % len(frames)]
                if force or self._oled_force_resend or payload != self._oled_last_payload:
                    b64 = base64.b64encode(payload).decode("ascii")
                    if self.send_raw_fast("OLED_PAIR:" + b64):
                        self._oled_last_payload = payload
                        self._oled_last_send = now
                        self._oled_force_resend = False
                        if self.config.oled_animate and len(frames) > 1:
                            self._oled_frame_idx = (self._oled_frame_idx + 1) % len(frames)
                elif self.config.oled_animate and len(frames) > 1:
                    self._oled_frame_idx = (self._oled_frame_idx + 1) % len(frames)
                return

        # Fallback to built-in firmware vector eye expressions when oled_assets is missing
        expr_to_emo = {
            "normal": "HAPPY",
            "happy": "HAPPY",
            "wink": "WAKING",
            "love": "LOVE",
            "starry": "HAPPY",
            "listening": "HAPPY",
            "thinking": "HAPPY",
            "thirsty": "THIRSTY",
            "sad": "SAD",
            "angry": "SAD",
            "dizzy": "DIZZY",
            "sleep": "SLEEPY",
        }
        emo_cmd = expr_to_emo.get(target_expr, (self.state.emotion or "HAPPY").upper())
        if force or self._oled_force_resend or emo_cmd != self._oled_last_emo_sent:
            if self.send_raw_line(f"EMO:{emo_cmd}"):
                self._oled_last_emo_sent = emo_cmd
                self._oled_last_send = now
                self._oled_force_resend = False

    def reboot_device(self) -> bool:
        ok = self.send_raw_line("REBOOT")
        self.db.insert_event("SYS", "REBOOT", "Gửi lệnh khởi động lại ESP32", "Từ Cài đặt Hệ thống", "UI")
        return ok

    def factory_reset_nvs(self) -> bool:
        ok = self.send_raw_line("NVS_RESET")
        self.db.insert_event("SYS", "NVS_RESET", "Xóa bộ nhớ NVS ESP32 về gốc", "Từ Cài đặt Hệ thống", "UI")
        return ok

    def provision_wifi_to_device(self, ssid: str, password: str, host: str = "AUTO", port: int = 9000) -> bool:
        """Flash Wi-Fi Hotspot + TCP settings to ESP32 NVS over active link or temporary USB Serial."""
        cmd = f"WIFI_CFG:{ssid.strip()}|{password}|{host.strip() or 'AUTO'}|{int(port)}"
        if self.send_raw_line(cmd):
            return True
        if serial is None or not self.config.com_port:
            return False
        try:
            with serial.Serial(self.config.com_port, baudrate=self.config.baudrate, timeout=0.5) as tmp_ser:
                tmp_ser.write((cmd + "\n").encode("utf-8"))
                tmp_ser.flush()
            self.packet_logged.emit("ACK", {"cmd": "WIFI_CFG", "sent_usb": self.config.com_port})
            return True
        except Exception as exc:
            self._push_alert("warn", "USB_WIFI_ERR", "Không gửi được Wi-Fi qua USB", str(exc))
            return False

    # ------------------------------------------------------------------
    # Periodic 200ms simulation & state-machine tick
    # ------------------------------------------------------------------
    def _update_pose_from_angles(self) -> None:
        s = self.state
        total = min(180.0, math.hypot(s.tilt_lr, s.tilt_fb))
        s.tilt_total = round(total, 1)
        if total >= 135.0:
            s.pose_state = "UPSIDE_DOWN"
            s.tilt_label = f"Lật ngược {total:.0f}°"
            self._push_alert("danger", "TILT", "Chậu bị lật ngược 180°", "Đã ngắt & khóa bơm khẩn cấp")
            if s.pump_on:
                self.trigger_estop("An toàn nghiêng")
        elif total > 50.0:
            s.pose_state = "TIPPED_VERTICAL"
            side = "phải" if s.tilt_lr > 15 else ("trái" if s.tilt_lr < -15 else "nghiêng")
            s.tilt_label = f"Bị ngã {side} · {total:.0f}°"
            self._push_alert("danger", "TILT", f"Chậu bị ngã ({total:.0f}°)", "Đã tự động khóa bơm an toàn")
            if s.pump_on:
                self.trigger_estop("An toàn nghiêng")
        elif total > 15.0:
            self._clear_alert("TILT")
            if abs(s.tilt_lr) >= abs(s.tilt_fb):
                s.pose_state = "TILT_LR"
                s.tilt_label = f"Nghiêng {'phải' if s.tilt_lr > 0 else 'trái'} {abs(s.tilt_lr):.0f}°"
            else:
                s.pose_state = "TILT_FB"
                s.tilt_label = f"Nghiêng {'trước' if s.tilt_fb > 0 else 'sau'} {abs(s.tilt_fb):.0f}°"
        else:
            self._clear_alert("TILT")
            s.pose_state = "UPRIGHT"
            s.tilt_label = f"Cân bằng · {total:.0f}°"

    def _refresh_speech_and_emotion(self) -> None:
        s = self.state
        now = time.time()
        if s.power_state == "SLEEPING":
            s.emotion = "SLEEP"
            return
        if now < self._sim_emo_until and self._sim_emo:
            s.emotion = self._sim_emo
            return
        if now < self._sim_wake_until:
            s.emotion = "WAKING"
            return
        if now < self._sim_shake_until or s.pose_state == "UPSIDE_DOWN":
            s.emotion = "DIZZY"
        elif s.pose_state == "TIPPED_VERTICAL":
            s.emotion = "SAD"
        elif s.pump_phase in ("PUMPING_3S", "SOAKING_2S"):
            s.emotion = "LOVE"
        elif not s.tank_ok or s.soil_pct < s.threshold_pct:
            s.emotion = "THIRSTY"
        elif s.light_lux < self.config.dark_lux_threshold and self.config.auto_sleep_dark:
            s.emotion = "SLEEPY"
        else:
            s.emotion = "NORMAL"

    def _on_tick(self) -> None:
        self._tick += 1
        now = time.time()
        s = self.state
        s.uptime_sec += 1 if self._tick % 5 == 0 else 0
        s.timestamp = now

        # Watering pulse state machine: full simulation in SIMULATOR mode, smooth countdown only when live
        if self.config.conn_mode == "SIMULATOR":
            if s.pump_phase == "PUMPING_3S":
                rem = max(0.0, self._sim_pump_end - now)
                s.pump_phase_remaining = rem
                s.soil_pct = min(88.0, s.soil_pct + 0.9)
                if rem <= 0.0:
                    s.pump_on = False
                    s.pump_phase = "SOAKING_2S"
                    s.pump_phase_remaining = max(0.0, self._sim_soak_end - now)
            elif s.pump_phase == "SOAKING_2S":
                rem = max(0.0, self._sim_soak_end - now)
                s.pump_phase_remaining = rem
                if rem <= 0.0:
                    s.pump_phase = "MEASURING"
                    s.pump_phase_remaining = max(0.0, self._sim_measure_end - now)
            elif s.pump_phase == "MEASURING":
                rem = max(0.0, self._sim_measure_end - now)
                s.pump_phase_remaining = rem
                if rem <= 0.0:
                    s.pump_phase = "IDLE"
                    s.sys_state = "RUNNING"
                    if s.soil_pct >= s.threshold_pct + 5:
                        s.consecutive_cycles = 0
                        s.speech_text = f"Đất lên {s.soil_pct:.0f}% rồi, mát rễ quá Sen ơi!"
                        s.speech_time = datetime.now().strftime("%H:%M")
                    elif s.consecutive_cycles >= 5:
                        self._push_alert("danger", "WATER_5_5", "Khóa tràn 5/5 chu kỳ", "Kiểm tra đầu dò độ ẩm trước khi mở khóa", "unlock")
        elif s.pump_phase != "IDLE" and s.pump_phase_remaining > 0.0:
            s.pump_phase_remaining = max(0.0, s.pump_phase_remaining - 0.2)

        if self.config.conn_mode == "SIMULATOR":
            # Gentle realistic sensor drift
            if self._tick % 5 == 0:
                if s.pump_phase == "IDLE":
                    s.soil_pct = max(12.0, min(95.0, s.soil_pct - 0.02 + random.uniform(-0.04, 0.04)))
                s.temp_c = round(max(18.0, min(38.0, s.temp_c + random.uniform(-0.05, 0.05))), 1)
                s.air_hum_pct = round(max(35.0, min(88.0, s.air_hum_pct + random.uniform(-0.1, 0.1))), 1)
                s.light_lux = round(max(5.0, min(1200.0, s.light_lux + random.uniform(-3.0, 3.0))), 0)
                s.press_hpa = round(1008.2 + 0.6 * math.sin(now * 0.01), 1)
                s.soil_adc = int(s.soil_dry_adc - (s.soil_pct / 100.0) * (s.soil_dry_adc - s.soil_wet_adc))
                s.soil_mv = int(s.soil_adc * 3300 / 4095)
            s.dyn_g = 0.02 if now >= self._sim_shake_until else 1.45
            s.mic_rms = round(0.025 + random.uniform(0.0, 0.03), 3) if s.mic_enabled else 0.0
            s.mic_db = round(-34.0 + random.uniform(-2.0, 3.0), 1) if s.mic_enabled else -60.0

            # Auto watering trigger in simulator
            if (
                s.pump_mode == "AUTO"
                and s.pump_phase == "IDLE"
                and not s.is_pump_locked
                and s.soil_pct < s.threshold_pct
                and (now - self._last_auto_water) > 12.0
            ):
                self._last_auto_water = now
                self.trigger_water_pulse("Tự động P3")

        self._refresh_speech_and_emotion()

        # Night schedule sleep check (23:00 -> 06:00) every ~5s
        if self.config.auto_sleep_dark and (self._tick % 25 == 1):
            now_dt = datetime.now()
            if now_dt.hour >= 23 or now_dt.hour < 6:
                cycle_key = (
                    now_dt.strftime("%Y-%m-%d")
                    if now_dt.hour >= 23
                    else (now_dt - timedelta(days=1)).strftime("%Y-%m-%d")
                )
                if self._night_sleep_triggered_key != cycle_key:
                    self._night_sleep_triggered_key = cycle_key
                    if s.power_state != "SLEEPING" and s.pump_phase == "IDLE":
                        self.set_sleep(True)
            else:
                self._night_sleep_triggered_key = None

        # Persist to SQLite every 10s (smart downsampling)
        if now - self._last_db_write >= 10.0:
            self._last_db_write = now
            self.db.insert_telemetry(s, event_tag="PERIODIC")

        if self._tick % 5 == 0 and self.config.conn_mode == "SIMULATOR":
            self.packet_logged.emit("UPLINK", {
                "soil_pct": round(s.soil_pct, 1),
                "temp_c": s.temp_c,
                "air_hum_pct": s.air_hum_pct,
                "light_lux": s.light_lux,
                "press_hpa": s.press_hpa,
                "tank_ok": s.tank_ok,
                "pump_phase": s.pump_phase,
                "pose": s.pose_state,
                "emotion": s.emotion,
            })

        self.telemetry_updated.emit(s)

    def shutdown(self) -> None:
        self._timer.stop()
        self._stop_serial()
        self._stop_tcp()
        self._stop_mqtt()

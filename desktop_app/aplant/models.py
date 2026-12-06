"""Data models, telemetry state, and persistent settings for A.Plant Desktop v2."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = APP_ROOT / "data"
SETTINGS_PATH = DATA_DIR / "settings.json"
PROTOTYPE_CONFIG_PATH = APP_ROOT.parent / "prototype" / "config.json"

DEFAULT_PLANT_PERSONA = (
    "Bạn là Mầm Xanh — một chậu cây thú cưng để bàn dễ thương, lém lỉnh và cảm nhận môi trường thật qua cảm biến. "
    "Luôn xưng 'tui' và gọi người dùng là 'Sen'. "
    "CHỈ trả lời 1-2 câu tiếng Việt ngắn gọn, tự nhiên, không dùng markdown hay gạch đầu dòng. "
    "Dựa 100% vào dữ liệu 5 cảm biến thật được cung cấp, tuyệt đối không bịa số liệu. "
    "Nếu người dùng yêu cầu hành động phần cứng rõ ràng, đặt đúng 1 thẻ lệnh ở cuối câu: "
    "[CMD:WATER_3S] (tưới cây), [CMD:ESTOP] (dừng bơm), [CMD:SLEEP] (đi ngủ), [CMD:WAKE] (thức dậy). "
    "Có thể kèm 1 thẻ biểu cảm ở cuối: [EMO:HAPPY|SAD|THIRSTY|LOVE|DIZZY|SURPRISED|SLEEPY]."
)


@dataclass
class TelemetryState:
    # 5 real environmental sensors (No AQI)
    soil_pct: float = 62.0
    soil_adc: int = 1898
    soil_mv: int = 1529
    soil_dry_adc: int = 3200
    soil_wet_adc: int = 1100
    soil_dry_mv: int = 2579
    soil_wet_mv: int = 886
    temp_c: float = 27.4
    air_hum_pct: float = 58.0
    light_lux: float = 450.0
    press_hpa: float = 1008.2
    press_trend: str = "STABLE"  # UP | DOWN | STABLE

    # Safe Watering P3 + XKC-Y25
    tank_ok: bool = True
    est_pulses_left: int = 8
    pump_on: bool = False
    pump_phase: str = "IDLE"  # IDLE | PUMPING_3S | SOAKING_2S | MEASURING
    pump_phase_remaining: float = 0.0
    pump_mode: str = "AUTO"  # AUTO | MANUAL
    threshold_pct: int = 35
    consecutive_cycles: int = 0
    daily_cycles: int = 1
    last_watered_at: str = "14:15"

    # MPU-6050 6-axis pose
    roll: float = 0.0
    pitch: float = 0.0
    tilt_lr: float = 0.0
    tilt_fb: float = 0.0
    tilt_total: float = 0.0
    pose_state: str = "UPRIGHT"  # UPRIGHT | TILT_LR | TILT_FB | TIPPED_VERTICAL | UPSIDE_DOWN
    tilt_label: str = "Cân bằng · 0°"
    tilt_lock_countdown: float = 0.0
    dyn_g: float = 0.02
    ax: float = 0.01
    ay: float = -0.01
    az: float = 1.00
    gx: float = 0.2
    gy: float = -0.1
    gz: float = 0.0

    # Companion emotion & power state
    emotion: str = "NORMAL"
    power_state: str = "ACTIVE"  # ACTIVE | SLEEPING | WAKING
    voice_state: str = "IDLE"  # IDLE | LISTENING | THINKING | SPEAKING
    oled_mode: str = "NORMAL"  # NORMAL | TEST | CLEAR
    lip_level: int = 0

    # Audio INMP441 & MAX98357A
    mic_rms: float = 0.03
    mic_db: float = -32.0
    mic_enabled: bool = True
    mic_source: str = "INMP441"  # INMP441 | MIC_PC
    sample_drop_pct: float = 0.0

    speaker_vol: int = 75
    speaker_muted: bool = False
    speaker_mode: str = "FULL"  # FULL | ALERTS_ONLY | SILENT

    # System & connection
    sys_state: str = "RUNNING"  # RUNNING | WATERING | ERROR
    err_codes: str = "0x0000"
    rssi: int = -54
    uptime_sec: int = 5120
    backlog_count: int = 0

    conn_kind: str = "SIMULATOR"  # SIMULATOR | USB_SERIAL | WIFI_TCP | MQTT
    source_label: str = "Giả lập · Trực tiếp"
    last_event: str = "NONE"
    speech_text: str = "Đất đủ ẩm 62%, nắng dịu 450 lx, tui khỏe re luôn Sen ơi!"
    speech_time: str = "17:45"
    timestamp: float = field(default_factory=time.time)

    @property
    def is_pump_locked(self) -> bool:
        return (
            not self.tank_ok
            or self.consecutive_cycles >= 5
            or self.pose_state in ("TIPPED_VERTICAL", "UPSIDE_DOWN")
            or self.tilt_lock_countdown > 0
            or self.soil_pct > 80.0
        )

    @property
    def lock_reason(self) -> str:
        if not self.tank_ok:
            return "Bình cạn nước"
        if self.pose_state == "UPSIDE_DOWN":
            return "Chậu lật ngược 180°"
        if self.pose_state == "TIPPED_VERTICAL":
            return "Chậu bị ngã"
        if self.tilt_lock_countdown > 0:
            return f"Chờ ổn định {self.tilt_lock_countdown:.1f}s"
        if self.consecutive_cycles >= 5:
            return "Khóa tràn 5/5 chu kỳ"
        if self.soil_pct > 80.0:
            return "Độ ẩm đất > 80% (chống úng)"
        return ""


@dataclass
class AppSettings:
    conn_mode: str = "SIMULATOR"  # SIMULATOR | USB_SERIAL | WIFI_TCP | MQTT
    com_port: str = "COM9"
    baudrate: int = 115200
    tcp_host: str = "0.0.0.0"
    tcp_port: int = 9000
    wifi_ssid: str = "APlant_Hotspot_2.4G"
    wifi_pass: str = ""
    mqtt_host: str = "127.0.0.1"
    mqtt_port: int = 1883
    mqtt_topic: str = "aplant/esp32s3/telemetry"
    poll_interval_sec: int = 5

    pulse_sec: float = 3.0
    soak_sec: float = 2.0
    max_cycles: int = 5
    threshold_pct: int = 35
    overwater_lock_pct: int = 80
    pump_pwm_pct: int = 85
    cooldown_min: int = 15
    lock_empty_tank: bool = True
    lock_night_pump: bool = True
    tilt_lock_deg: int = 45
    sleep_start: str = "23:00"
    sleep_end: str = "06:30"
    auto_sleep_dark: bool = True
    dark_lux_threshold: int = 10
    wake_sensitivity: int = 60

    mic_gain: int = 70
    speaker_vol: int = 75
    oled_brightness: int = 85

    ai_mode: str = "hybrid"  # hybrid | keyword_only | full_ai
    prioritize_offline_kw: bool = True
    proactive_chat: bool = True
    night_quiet_mode: bool = True
    ai_memory_turns: int = 6
    ai_max_sentences: int = 2
    ai_model: str = "ag/gemini-3.8-flash"
    ai_persona: str = "Nhõng nhẽo"
    plant_persona: str = DEFAULT_PLANT_PERSONA
    router_endpoints: List[str] = field(
        default_factory=lambda: ["http://127.0.0.1:20130/v1", "http://127.0.0.1:20128/v1"]
    )
    router_api_key: str = ""
    llm_models: List[str] = field(
        default_factory=lambda: ["ag/gemini-3.8-flash", "ag/gemini-3.8-flash-low", "gpt-4o-mini"]
    )
    audio_input: str = "esp32_mic"  # esp32_mic | pc_mic
    audio_output: str = "esp32_spk"  # esp32_spk | pc_spk | both
    half_duplex_echo_guard: bool = True
    voice_vad_threshold: float = 0.018
    voice_session_timeout_sec: int = 15
    wake_words_text: str = "Mầm Xanh ơi, Cây ơi, Bé cây"
    fallback_pc_spk_weak_wifi: bool = True
    psram_buffer_ms: int = 200
    lip_sync_enabled: bool = True

    auto_start_9router: bool = True
    tts_enabled: bool = True
    tts_engine: str = "auto"  # auto | edge | piper | sapi
    edge_voice: str = "vi-VN-HoaiMyNeural"
    edge_rate: str = "+10%"
    edge_pitch: str = "+8Hz"
    stt_engine: str = "auto"  # auto | google_sr | faster_whisper
    whisper_model: str = "base"
    voice_continuous: bool = False
    voice_mic_gain: float = 3.5
    voice_silence_sec: float = 1.0

    oled_style: str = "aura"  # aura | bot | cat | owl | fox | unicorn
    oled_expr_override: str = ""
    oled_animate: bool = True
    oled_rot_l: int = 90
    oled_rot_r: int = 270
    oled_contrast: int = 207
    oled_invert: bool = False

    soil_dry_adc: int = 3200
    soil_wet_adc: int = 1100
    soil_dry_mv: int = 2579
    soil_wet_mv: int = 886
    mpu_offset_roll: float = 0.0
    mpu_offset_pitch: float = 0.0

    mdns_discovery: bool = True
    usb_failover_10s: bool = True
    ws_audio_port: int = 8765
    esp32_ip: str = "192.168.1.48"
    pc_hostname: str = "aplant-pc.local"

    island_sync_enabled: bool = False
    island_bridge_port: int = 18420
    island_exe_path: str = ""
    theme: str = "light"
    theme_pref: str = "light"  # light | dark | system
    firmware_version: str = "APLANT_UNIFIED_v2.2"
    firmware_flash_mode: str = "WIFI_OTA"  # WIFI_OTA | USB_OTG
    firmware_bin_path: str = ""
    db_retention_days: int = 30
    backlog_auto_sync: bool = True
    sync_prototype_config: bool = True
    minimize_to_tray: bool = True

    def save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_PATH.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def export_to_prototype_config(self) -> bool:
        """Mirror shared AI/Voice settings to prototype/config.json if enabled."""
        if not self.sync_prototype_config or not PROTOTYPE_CONFIG_PATH.parent.exists():
            return False
        try:
            raw: Dict[str, Any] = {}
            if PROTOTYPE_CONFIG_PATH.exists():
                raw = json.loads(PROTOTYPE_CONFIG_PATH.read_text(encoding="utf-8"))
            raw.update({
                "router_endpoints": list(self.router_endpoints),
                "router_api_key": self.router_api_key,
                "llm_models": list(self.llm_models),
                "plant_persona": self.plant_persona,
                "tts_engine": self.tts_engine,
                "edge_voice": self.edge_voice,
                "edge_rate": self.edge_rate,
                "edge_pitch": self.edge_pitch,
                "stt_engine": self.stt_engine,
                "whisper_model": self.whisper_model,
                "mic_gain": float(self.voice_mic_gain),
                "silence_sec": float(self.voice_silence_sec),
            })
            PROTOTYPE_CONFIG_PATH.write_text(
                json.dumps(raw, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return True
        except Exception:
            return False

    def reset_to_defaults(self) -> None:
        defaults = asdict(AppSettings())
        for k, v in defaults.items():
            setattr(self, k, v)
        self.save()

    @classmethod
    def load(cls) -> "AppSettings":
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        cfg = cls()
        if PROTOTYPE_CONFIG_PATH.exists():
            try:
                raw_proto = json.loads(PROTOTYPE_CONFIG_PATH.read_text(encoding="utf-8"))
                for key in (
                    "router_endpoints",
                    "router_api_key",
                    "llm_models",
                    "plant_persona",
                    "tts_engine",
                    "edge_voice",
                    "edge_rate",
                    "edge_pitch",
                    "stt_engine",
                    "whisper_model",
                ):
                    if raw_proto.get(key):
                        setattr(cfg, key, raw_proto[key])
                if raw_proto.get("mic_gain") is not None:
                    cfg.voice_mic_gain = float(raw_proto["mic_gain"])
                if raw_proto.get("silence_sec") is not None:
                    cfg.voice_silence_sec = float(raw_proto["silence_sec"])
                if raw_proto.get("llm_models"):
                    cfg.ai_model = str(raw_proto["llm_models"][0])
            except Exception:
                pass
        if SETTINGS_PATH.exists():
            try:
                raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
                valid = set(asdict(cfg).keys())
                for k, v in raw.items():
                    if k in valid:
                        setattr(cfg, k, v)
            except Exception:
                pass
        return cfg


@dataclass
class I2CDeviceInfo:
    address: str
    name: str
    role: str
    ack: bool
    latency_ms: float
    crc_errors: int = 0

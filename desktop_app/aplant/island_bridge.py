"""Local HTTP Bridge (127.0.0.1:18420) for 3-point Tri-Sync with Island Dynamic Notch."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from .models import TelemetryState
from .oled_engine import map_emotion_to_island_mood


class IslandBridgeServer(QObject):
    """Exposes /state, /island-theme.css, /theme-rules (GET) & /cmd (POST) for Island."""

    command_received = Signal(str)  # WATER_3S | ESTOP | SLEEP | WAKE | FOCUS_APP
    client_connection_changed = Signal(bool)

    def __init__(self, port: int = 18420, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.port = int(port)
        self._lock = threading.Lock()
        self._last_client_poll = 0.0
        self._client_connected = False
        self._theme_engine: Optional[Any] = None
        self._payload: Dict[str, Any] = {
            "sync_enabled": False,
            "petType": "aura",
            "mood": "idle",
            "dx": 0.0,
            "dy": 0.0,
            "soil_pct": 62.0,
            "temp_c": 27.4,
            "air_hum_pct": 58.0,
            "light_lux": 450.0,
            "threshold_pct": 35,
            "tank_ok": True,
            "est_pulses_left": 8,
            "pump_phase": "IDLE",
            "pump_remaining": 0.0,
            "pose_state": "UPRIGHT",
            "is_pump_locked": False,
            "lock_reason": "",
            "sys_state": "RUNNING",
            "emotion": "NORMAL",
            "power_state": "ACTIVE",
            "speech": "",
            "theme": {
                "rule_id": "default",
                "rule_name": "Island Aura Mặc định",
                "expression": "normal",
                "eye_color": "#FFFFFF",
                "glow_color": "#38BDF8",
                "aurora_left": "#14B8FF",
                "aurora_mid": "#2563EB",
                "aurora_right": "#6D28D9",
                "glow_intensity": 1.0,
                "glow_up": True,
                "glow_up_seq": 0,
                "badge_icon": "",
                "badge_text": "",
            },
            "theme_css_ver": 1,
            "timestamp": time.time(),
        }
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

        self._watchdog = QTimer(self)
        self._watchdog.setInterval(800)
        self._watchdog.timeout.connect(self._check_client_alive)
        self._watchdog.start()

    def attach_theme_engine(self, engine: Any) -> None:
        self._theme_engine = engine

    @property
    def is_client_connected(self) -> bool:
        return self._client_connected

    def update_state(
        self,
        state: TelemetryState,
        pet_style: str,
        sync_enabled: bool,
        visual: Optional[Any] = None,
    ) -> None:
        dx = max(-4.5, min(4.5, (state.tilt_lr / 45.0) * 4.5))
        dy = max(-2.2, min(2.2, (state.tilt_fb / 45.0) * 2.2))
        theme_dict = visual.to_dict() if visual is not None and hasattr(visual, "to_dict") else self._payload.get("theme", {})
        expr_or_emo = visual.expression if visual is not None else state.emotion
        css_ver = self._theme_engine.get_css_version() if self._theme_engine is not None else 1
        with self._lock:
            self._payload = {
                "sync_enabled": bool(sync_enabled),
                "petType": pet_style or "aura",
                "mood": map_emotion_to_island_mood(expr_or_emo, state.power_state),
                "dx": round(dx, 2),
                "dy": round(dy, 2),
                "soil_pct": round(state.soil_pct, 1),
                "temp_c": round(state.temp_c, 1),
                "air_hum_pct": round(state.air_hum_pct, 1),
                "light_lux": round(state.light_lux, 0),
                "threshold_pct": int(state.threshold_pct),
                "tank_ok": bool(state.tank_ok),
                "est_pulses_left": int(state.est_pulses_left),
                "pump_phase": state.pump_phase,
                "pump_remaining": round(state.pump_phase_remaining, 1),
                "pose_state": state.pose_state,
                "is_pump_locked": bool(state.is_pump_locked),
                "lock_reason": state.lock_reason,
                "sys_state": state.sys_state,
                "emotion": state.emotion,
                "power_state": state.power_state,
                "speech": state.speech_text,
                "theme": theme_dict,
                "theme_css_ver": css_ver,
                "timestamp": time.time(),
            }

    def start(self) -> bool:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_cors(self, status: int = 200, content_type: str = "application/json; charset=utf-8") -> None:
                self.send_response(status)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Type", content_type)
                self.end_headers()

            def do_OPTIONS(self) -> None:
                self._send_cors(204)

            def do_GET(self) -> None:
                if self.path.startswith("/state"):
                    css_ver = bridge._theme_engine.get_css_version() if bridge._theme_engine is not None else 1
                    with bridge._lock:
                        bridge._last_client_poll = time.time()
                        bridge._payload["theme_css_ver"] = css_ver
                        body = json.dumps(bridge._payload, ensure_ascii=False).encode("utf-8")
                    self._send_cors(200)
                    self.wfile.write(body)
                elif self.path.startswith("/island-theme.css"):
                    css_text = bridge._theme_engine.read_island_css() if bridge._theme_engine is not None else ""
                    self._send_cors(200, "text/css; charset=utf-8")
                    self.wfile.write(css_text.encode("utf-8"))
                elif self.path.startswith("/theme-rules"):
                    if bridge._theme_engine is not None:
                        data = {
                            "default_style": bridge._theme_engine.get_default_style(),
                            "rules": bridge._theme_engine.get_rules(),
                        }
                    else:
                        data = {"default_style": {}, "rules": []}
                    self._send_cors(200)
                    self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
                else:
                    self._send_cors(404)
                    self.wfile.write(b'{"error":"not_found"}')

            def do_POST(self) -> None:
                if self.path.startswith("/cmd"):
                    length = int(self.headers.get("Content-Length", "0") or "0")
                    raw = self.rfile.read(length) if length > 0 else b"{}"
                    try:
                        data = json.loads(raw.decode("utf-8"))
                        cmd = str(data.get("cmd", "")).strip().upper()
                    except Exception:
                        cmd = ""
                    if cmd:
                        bridge.command_received.emit(cmd)
                    self._send_cors(200)
                    self.wfile.write(b'{"ok":true}')
                else:
                    self._send_cors(404)
                    self.wfile.write(b'{"error":"not_found"}')

        try:
            self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            return True
        except Exception:
            self._server = None
            return False

    def _check_client_alive(self) -> None:
        alive = (time.time() - self._last_client_poll) < 2.2
        if alive != self._client_connected:
            self._client_connected = alive
            self.client_connection_changed.emit(alive)

    def stop(self) -> None:
        self._watchdog.stop()
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None

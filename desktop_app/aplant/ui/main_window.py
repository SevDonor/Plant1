"""Main application window wiring Top Bar, Sidebar Rail, 3 Pages, Simulator, AI Engine, and Island Tri-Sync Bridge."""

from __future__ import annotations

import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QHBoxLayout,
    QWidget,
)

from ..ai_engine import AIEngine
from ..database import PlantDatabase
from ..eye_theme_engine import EyeThemeEngine
from ..hardware_service import HardwareService
from ..island_bridge import IslandBridgeServer
from ..models import APP_ROOT, AppSettings, TelemetryState
from ..router_service import RouterService
from ..theme import build_qss
from ..voice_service import VoiceService
from .eye_studio_dialog import EyeThemeStudioDialog
from .page_history import HistoryPage
from .page_home import HomePage
from .page_settings import SettingsPage
from .services_dialogs import VoiceControlDialog
from .shell_bars import EmergencyBanner, SidebarRail, SmartTopBar
from .sim_dialog import SimulatorDialog


class MainWindow(QMainWindow):
    """Smart Plant Companion (A.Plant Desktop v2) main window."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Smart Plant Companion — A.Plant Desktop v2")
        self.setMinimumSize(1120, 640)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            w = min(1440, max(1120, avail.width() - 24))
            h = min(900, max(640, avail.height() - 40))
            self.resize(w, h)
        else:
            self.resize(1366, 768)

        self.config = AppSettings.load()
        self.db = PlantDatabase()
        self.hw = HardwareService(self.config, self.db, self)
        self.ai = AIEngine(self.config, self)
        self.eye_themes = EyeThemeEngine(self)
        self.router = RouterService(self.config, self)
        self.voice = VoiceService(self.config, self)
        self.voice.attach_esp32_transport(
            is_connected_fn=lambda: self.hw.is_device_connected,
            get_rssi_fn=lambda: self.hw.state.rssi,
            send_fast_fn=self.hw.send_raw_fast,
            conn_mode_fn=lambda: self.hw.state.conn_kind,
        )
        self.bridge = IslandBridgeServer(self.config.island_bridge_port, self)
        self.bridge.attach_theme_engine(self.eye_themes)
        self.bridge.start()

        self._sim_dialog: Optional[SimulatorDialog] = None
        self._eye_studio_dialog: Optional[EyeThemeStudioDialog] = None
        self._voice_dialog: Optional[VoiceControlDialog] = None
        self._last_island_launch_ts: float = 0.0

        root = QWidget()
        root.setObjectName("AppRoot")
        self.setCentralWidget(root)

        root_lay = QVBoxLayout(root)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # Global Top Bar & Emergency Banner
        self.top_bar = SmartTopBar()
        self.banner = EmergencyBanner()
        root_lay.addWidget(self.top_bar)
        root_lay.addWidget(self.banner)

        # Workspace Body: Sidebar + Stacked Pages
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.sidebar = SidebarRail()
        body.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        self.page_home = HomePage(self.db, self.config)
        self.page_history = HistoryPage(self.db)
        self.page_settings = SettingsPage(
            self.config,
            self.hw,
            self.db,
            self.voice,
            self.router,
            self.ai,
            self.bridge,
            self.eye_themes,
        )

        self._pages: Dict[str, tuple[QWidget, str]] = {
            "home": (self.page_home, "Trang chủ"),
            "history": (self.page_history, "Lịch sử"),
            "settings": (self.page_settings, "Cài đặt"),
        }
        for w, _ in self._pages.values():
            self.stack.addWidget(w)

        body.addWidget(self.stack, 1)
        root_lay.addLayout(body, 1)

        self._wire_signals()
        self._apply_theme(self.config.theme)
        self.hw.telemetry_updated.emit(self.hw.state)
        self.voice.update_audio_state(
            vol=self.hw.state.speaker_vol,
            muted=self.hw.state.speaker_muted,
            mode=self.hw.state.speaker_mode,
            mic_source=self.hw.state.mic_source,
            mic_enabled=self.hw.state.mic_enabled,
        )
        self.router.start_if_enabled()
        if self.config.voice_continuous:
            self.voice.set_continuous_listening(True)

    def _wire_signals(self) -> None:
        # Navigation
        self.sidebar.page_selected.connect(self.switch_page)
        self.sidebar.eye_studio_clicked.connect(self._open_eye_studio)
        self.sidebar.voice_clicked.connect(self._open_voice_dialog)
        self.sidebar.simulator_clicked.connect(self._open_simulator)

        # Top Bar actions
        self.top_bar.connection_clicked.connect(lambda: self.switch_page("settings"))
        self.top_bar.island_sync_toggled.connect(self._toggle_island_sync)
        self.top_bar.sleep_toggled.connect(self._toggle_sleep)
        self.top_bar.theme_toggled.connect(self._toggle_theme)
        self.top_bar.alerts_clicked.connect(self._show_alerts)

        # Emergency Banner
        self.banner.action_clicked.connect(self._on_banner_action)

        # Home Page actions
        self.page_home.island_sync_clicked.connect(self._toggle_island_sync)
        self.page_home.water_pulse_clicked.connect(lambda: self.hw.trigger_water_pulse("Trang chủ"))
        self.page_home.estop_clicked.connect(lambda: self.hw.trigger_estop("Nút Dừng khẩn"))
        self.page_home.tank_refilled_clicked.connect(self.hw.mark_tank_refilled)
        self.page_home.pump_unlock_clicked.connect(self.hw.unlock_pump_fault)
        self.page_home.pump_mode_toggled.connect(self.hw.set_pump_mode)
        self.page_home.threshold_changed.connect(self._on_home_threshold_changed)
        self.page_home.speaker_changed.connect(self._on_speaker_changed)
        self.page_home.test_speaker_clicked.connect(self._on_test_speaker)
        self.page_home.mic_changed.connect(self._on_mic_changed)
        self.page_home.pet_clicked.connect(lambda: self.hw.simulate_tap(False))
        self.page_home.ptt_pressed.connect(self._on_ptt)
        self.page_home.ai_send_requested.connect(lambda txt: self.ai.ask_async(txt, self.hw.state))

        # AI Engine replies
        self.ai.reply_ready.connect(self._on_ai_reply)

        # Background Voice <-> Hardware & AI
        self.hw.esp32_pcm_utterance.connect(self.voice.feed_esp32_utterance)
        self.hw.esp32_pcm_chunk.connect(self.voice.feed_esp32_chunk)
        self.voice.esp32_command_requested.connect(self.hw.send_raw_line)
        self.voice.transcript_ready.connect(self._on_voice_transcript)
        self.voice.voice_state_changed.connect(self._on_voice_state)
        self.voice.mic_level_changed.connect(self._on_mic_level)
        self.voice.lip_sync_changed.connect(self.hw.send_lip_level)

        # Hardware -> UI & Bridge
        self.hw.telemetry_updated.connect(self._on_telemetry)
        self.hw.alerts_changed.connect(lambda _: self._refresh_top_bar())
        self.eye_themes.theme_changed.connect(self._on_theme_rules_changed)

        # Settings saved & live actions
        self.page_settings.settings_saved.connect(self._on_settings_saved)
        self.page_settings.theme_changed.connect(self._on_settings_theme_changed)
        self.page_settings.island_sync_requested.connect(self._set_island_sync_enabled)
        self.page_settings.open_eye_studio_requested.connect(self._open_eye_studio)

        # Island Bridge incoming commands
        self.bridge.command_received.connect(self._on_island_command)
        self.bridge.client_connection_changed.connect(lambda _: self._refresh_top_bar())

        # Shortcuts (Esc = E-STOP, F2 = Voice quick ask)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=lambda: self.hw.trigger_estop("Phím Esc"))
        QShortcut(QKeySequence(Qt.Key_F2), self, activated=self.voice.trigger_quick_voice)

    def switch_page(self, key: str) -> None:
        if key not in self._pages:
            return
        widget, title = self._pages[key]
        self.stack.setCurrentWidget(widget)
        self.sidebar.set_active(key)
        self.top_bar.set_page_title(title)
        if key == "history":
            self.page_history.refresh_data()

    def _apply_theme(self, mode: str) -> None:
        self.config.theme = mode
        self.setStyleSheet(build_qss(mode))
        self.top_bar.set_theme(mode)
        self.page_home.set_theme(mode)
        self.page_history.set_theme(mode)
        self.page_settings.set_theme(mode)

    def _toggle_theme(self) -> None:
        nxt = "dark" if self.config.theme == "light" else "light"
        self.config.theme_pref = nxt
        self._apply_theme(nxt)
        self.config.save()

    @staticmethod
    def _detect_windows_theme() -> str:
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(val) == 1 else "dark"
        except Exception:
            return "light"

    def _on_settings_theme_changed(self, pref: str) -> None:
        self.config.theme_pref = pref
        actual = self._detect_windows_theme() if pref == "system" else ("dark" if pref == "dark" else "light")
        self._apply_theme(actual)
        self.config.save()

    def _on_home_threshold_changed(self, pct: int) -> None:
        self.hw.set_threshold(pct)
        self.page_settings.sync_external_state(threshold_pct=pct)

    def _find_island_exe(self) -> Optional[Path]:
        candidates = []
        if self.config.island_exe_path:
            candidates.append(Path(self.config.island_exe_path))
        candidates.extend([
            APP_ROOT.parent / "Island" / "src-tauri" / "target" / "release" / "island.exe",
            APP_ROOT.parent / "Island" / "src-tauri" / "target" / "debug" / "island.exe",
            Path(r"C:\Program Files\Island\island.exe"),
            Path(r"C:\Program Files\Island\Island.exe"),
            Path.home() / "AppData" / "Local" / "Programs" / "Island" / "island.exe",
        ])
        for p in candidates:
            if p.is_file():
                return p
        return None

    def _launch_island_if_needed(self) -> None:
        if self.bridge.is_client_connected:
            return
        if time.time() - self._last_island_launch_ts < 6.0:
            return
        exe = self._find_island_exe()
        if exe is None:
            return
        self._last_island_launch_ts = time.time()
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            subprocess.Popen([str(exe)], cwd=str(exe.parent), creationflags=flags)
        except Exception:
            pass

    def _toggle_island_sync(self) -> None:
        self._set_island_sync_enabled(not self.config.island_sync_enabled)

    def _set_island_sync_enabled(self, enabled: bool) -> None:
        self.config.island_sync_enabled = bool(enabled)
        self.config.save()
        self.page_home.set_island_sync(self.config.island_sync_enabled)
        self.page_settings.sync_external_state(island_sync=self.config.island_sync_enabled)
        self.hw.send_raw_line("ISLAND_SYNC:ON" if self.config.island_sync_enabled else "ISLAND_SYNC:OFF")
        self._refresh_top_bar()
        visual = self.eye_themes.evaluate(self.hw.state)
        self.bridge.update_state(self.hw.state, self.config.oled_style, self.config.island_sync_enabled, visual=visual)
        self.hw.sync_oled_visual(self.config.oled_style, visual.expression, self.hw.state.power_state, force=True)
        if self.config.island_sync_enabled:
            self._launch_island_if_needed()

    def _toggle_sleep(self) -> None:
        sleeping = self.hw.state.power_state != "SLEEPING"
        self.hw.set_sleep(sleeping)

    def _on_banner_action(self, action_key: str) -> None:
        if action_key == "tare":
            self.hw.tare_mpu()
        elif action_key == "refill":
            self.hw.mark_tank_refilled()
        elif action_key == "unlock":
            self.hw.unlock_pump_fault()

    def _on_telemetry(self, s: TelemetryState) -> None:
        visual = self.eye_themes.evaluate(s)
        self.page_home.update_state(s, visual=visual)
        self.page_settings.update_state(s, visual=visual)
        self.banner.update_from_state(s)
        self.bridge.update_state(s, self.config.oled_style, self.config.island_sync_enabled, visual=visual)
        self.hw.sync_oled_visual(self.config.oled_style, visual.expression, s.power_state)
        self._refresh_top_bar()

    def _on_theme_rules_changed(self) -> None:
        self.hw._oled_force_resend = True
        self._on_telemetry(self.hw.state)

    def _refresh_top_bar(self) -> None:
        self.top_bar.update_state(
            self.hw.state,
            self.config.island_sync_enabled,
            self.bridge.is_client_connected,
            len(self.hw.get_alerts()),
        )

    def _on_ai_reply(self, payload: dict) -> None:
        self.page_home.on_ai_reply(payload)
        reply_text = str(payload.get("text", "")).strip()
        cmds = list(payload.get("commands", []) or [])
        for cmd in cmds:
            if cmd == "WATER_3S":
                ok = self.hw.trigger_water_pulse("AI Mầm Xanh")
                if not ok:
                    reason = self.hw.state.lock_reason or "Đang bị khóa an toàn"
                    self.page_home.add_chat_message(
                        False,
                        f"Không thể tưới: {reason}",
                        datetime.now().strftime("%H:%M"),
                        "⚠ Khóa an toàn",
                    )
            elif cmd == "ESTOP":
                self.hw.trigger_estop("AI Mầm Xanh")
            elif cmd == "SLEEP":
                self.hw.set_sleep(True)
            elif cmd == "WAKE":
                self.hw.set_sleep(False)
        emo = str(payload.get("emotion", ""))
        if emo and "SLEEP" not in cmds and self.hw.state.power_state != "SLEEPING":
            self.hw.set_temporary_emotion(emo, 3.0, reply_text)
        if reply_text:
            self.voice.speak(reply_text)

    def _on_ptt(self, pressed: bool) -> None:
        if pressed:
            self.hw.set_temporary_emotion("AI_LISTENING", 2.0, "Đang lắng nghe Sen nói...")
            self.voice.start_ptt()
        else:
            self.voice.stop_ptt()

    def _on_speaker_changed(self, vol: object, muted: object, mode: object) -> None:
        self.hw.set_speaker(vol, muted, mode)
        self.voice.update_audio_state(
            vol=self.hw.state.speaker_vol,
            muted=self.hw.state.speaker_muted,
            mode=self.hw.state.speaker_mode,
        )

    def _on_test_speaker(self) -> None:
        self.hw.test_speaker_tone()
        self.voice.play_sfx("wake_ting", force=True)

    def _on_mic_changed(self, source: object, enabled: object) -> None:
        self.hw.set_mic(source, enabled)
        self.voice.update_audio_state(
            mic_source=self.hw.state.mic_source,
            mic_enabled=self.hw.state.mic_enabled,
        )

    def _on_voice_transcript(self, text: str, _engine: str) -> None:
        now_s = datetime.now().strftime("%H:%M")
        self.page_home.add_chat_message(True, text, now_s)
        self.page_home.lbl_ai_status.setText("◐ Mầm Xanh đang nghĩ...")
        self.ai.ask_async(text, self.hw.state)

    def _on_voice_state(self, vstate: str) -> None:
        self.hw.state.voice_state = vstate
        if vstate == "LISTENING":
            self.page_home.lbl_ai_status.setText("🎙️ Đang lắng nghe...")
            self.hw.set_temporary_emotion("AI_LISTENING", 2.5)
        elif vstate == "THINKING":
            self.page_home.lbl_ai_status.setText("◐ Đang nhận diện giọng nói...")
            self.hw.set_temporary_emotion("AI_THINKING", 2.5)
        elif vstate == "SPEAKING":
            self.page_home.lbl_ai_status.setText("🔊 Mầm Xanh đang nói...")
            self.hw.set_temporary_emotion("AI_SPEAKING", 2.5)
        else:
            self.page_home.lbl_ai_status.setText("● Sẵn sàng")

    def _on_mic_level(self, rms_norm: float, db: float) -> None:
        if self.hw.state.mic_source == "MIC_PC":
            self.hw.state.mic_rms = round(rms_norm * 0.1, 3)
            self.hw.state.mic_db = db

    def _on_island_command(self, cmd: str) -> None:
        if cmd == "WATER_3S":
            self.hw.trigger_water_pulse("Island Notch")
        elif cmd == "ESTOP":
            self.hw.trigger_estop("Island Notch")
        elif cmd == "SLEEP":
            self.hw.set_sleep(True)
        elif cmd == "WAKE":
            self.hw.set_sleep(False)
        elif cmd == "FOCUS_APP":
            self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
            self.show()
            self.raise_()
            self.activateWindow()

    def _on_settings_saved(self, _cfg: AppSettings) -> None:
        visual = self.eye_themes.evaluate(self.hw.state)
        self.page_home.oled_widget.update_visual(
            self.config.oled_style,
            self.hw.state.emotion,
            self.hw.state.power_state,
            self.hw.state.tilt_lr,
            self.hw.state.tilt_fb,
            self.hw.state.pose_state,
            visual=visual,
        )

    def _show_alerts(self) -> None:
        alerts = self.hw.get_alerts()
        if not alerts:
            QMessageBox.information(self, "Trung tâm cảnh báo", "Hệ thống đang hoạt động bình thường, không có cảnh báo nào.")
            return
        lines = [f"[{a['time']}] {a['title']}: {a['detail']}" for a in alerts[:10]]
        QMessageBox.warning(self, f"Cảnh báo ({len(alerts)})", "\n".join(lines))

    def _open_simulator(self) -> None:
        if self._sim_dialog is None:
            self._sim_dialog = SimulatorDialog(self.hw, self)
        self._sim_dialog.show()
        self._sim_dialog.raise_()
        self._sim_dialog.activateWindow()

    def _open_eye_studio(self) -> None:
        if self._eye_studio_dialog is None:
            self._eye_studio_dialog = EyeThemeStudioDialog(self.eye_themes, self.hw.state, self)
        self._eye_studio_dialog.show()
        self._eye_studio_dialog.raise_()
        self._eye_studio_dialog.activateWindow()

    def _open_voice_dialog(self) -> None:
        if self._voice_dialog is None:
            self._voice_dialog = VoiceControlDialog(self.voice, self.hw, self.config, self)
        self._voice_dialog.show()
        self._voice_dialog.raise_()
        self._voice_dialog.activateWindow()

    def closeEvent(self, event: object) -> None:
        self.config.save()
        self.voice.shutdown()
        self.router.shutdown()
        self.hw.shutdown()
        self.bridge.stop()
        super().closeEvent(event)

"""Dedicated control dialogs for background 9Router Server & Voice (STT / TTS / SFX)."""

from __future__ import annotations

from typing import Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..hardware_service import HardwareService
from ..models import AppSettings
from ..router_service import RouterService
from ..voice_service import VoiceService
from .widgets import VuMeterWidget, make_slot, repolish


class RouterControlDialog(QDialog):
    """Control UI for managing local 9Router AI Server in the background."""

    def __init__(self, router: RouterService, config: AppSettings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.router = router
        self.config = config
        self.setWindowTitle("Quản lý 9Router AI Server")
        self.setMinimumWidth(540)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)

        # 1. Status & Auto-start card
        st_slot = make_slot()
        stl = QVBoxLayout(st_slot)
        stl.setContentsMargins(12, 10, 12, 10)
        stl.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        hdr.addWidget(QLabel("TRẠNG THÁI 9ROUTER"))
        hdr.addStretch(1)
        self.lbl_badge = QLabel("○ Đang kiểm tra...")
        self.lbl_badge.setProperty("pill", "true")
        self.lbl_badge.setProperty("variant", "neutral")
        hdr.addWidget(self.lbl_badge)
        stl.addLayout(hdr)

        self.lbl_base_url = QLabel("Base URL: http://127.0.0.1:20128/v1")
        self.lbl_base_url.setProperty("mono", "true")
        self.lbl_base_url.setStyleSheet("font-size: 11px;")
        stl.addWidget(self.lbl_base_url)

        self.chk_auto = QCheckBox("Tự động khởi chạy 9Router ở nền khi mở A.Plant")
        self.chk_auto.setChecked(self.config.auto_start_9router)
        self.chk_auto.toggled.connect(self._on_auto_toggled)
        stl.addWidget(self.chk_auto)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.btn_start = QPushButton("▶ Khởi động")
        self.btn_start.setProperty("variant", "botanical-tint")
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.clicked.connect(self.router.start_router)

        self.btn_stop = QPushButton("■ Dừng")
        self.btn_stop.setProperty("variant", "danger-tint")
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.clicked.connect(self.router.stop_router)

        self.btn_restart = QPushButton("↻ Khởi động lại")
        self.btn_restart.setCursor(Qt.PointingHandCursor)
        self.btn_restart.clicked.connect(self.router.restart_router)

        self.btn_dash = QPushButton("🌐 Mở Dashboard")
        self.btn_dash.setProperty("variant", "water-tint")
        self.btn_dash.setCursor(Qt.PointingHandCursor)
        self.btn_dash.clicked.connect(self.router.open_dashboard)

        self.btn_models = QPushButton("🔍 Kiểm tra Models")
        self.btn_models.setCursor(Qt.PointingHandCursor)
        self.btn_models.clicked.connect(self._on_check_models)

        for b in (self.btn_start, self.btn_stop, self.btn_restart, self.btn_dash, self.btn_models):
            btn_row.addWidget(b)
        stl.addLayout(btn_row)

        self.lbl_models = QLabel("Models: Chưa kiểm tra")
        self.lbl_models.setWordWrap(True)
        self.lbl_models.setProperty("secondary", "true")
        self.lbl_models.setStyleSheet("font-size: 11px;")
        stl.addWidget(self.lbl_models)
        lay.addWidget(st_slot)

        # 2. Live Log console
        log_slot = make_slot()
        ll = QVBoxLayout(log_slot)
        ll.setContentsMargins(12, 10, 12, 10)
        ll.setSpacing(6)
        ll.addWidget(QLabel("NHẬT KÝ 9ROUTER (LIVE LOG)"))
        self.txt_logs = QPlainTextEdit()
        self.txt_logs.setReadOnly(True)
        self.txt_logs.setMaximumBlockCount(200)
        self.txt_logs.setMinimumHeight(210)
        self.txt_logs.setStyleSheet("font-family: 'JetBrains Mono', Consolas, monospace; font-size: 10.5px;")
        ll.addWidget(self.txt_logs)
        lay.addWidget(log_slot)

        self.txt_logs.setPlainText("\n".join(self.router.get_logs()))
        self._apply_status(self.router.is_running, self.router.active_port, self.router.status_text)

        self.router.status_changed.connect(self._apply_status)
        self.router.log_line.connect(self.txt_logs.appendPlainText)
        self.router.models_checked.connect(self._on_models_checked)

    def _on_auto_toggled(self, checked: bool) -> None:
        self.config.auto_start_9router = bool(checked)
        self.config.save()

    def _on_check_models(self) -> None:
        self.lbl_models.setText("Models: Đang kiểm tra /v1/models...")
        self.router.check_models_async()

    def _on_models_checked(self, ok: bool, summary: str) -> None:
        self.lbl_models.setText(("✓ " if ok else "⚠ ") + summary)

    def _apply_status(self, running: bool, port: int, status_text: str) -> None:
        if running and port:
            self.lbl_badge.setText(f"● Đang chạy · :{port}")
            self.lbl_badge.setProperty("variant", "botanical-tint")
            self.lbl_base_url.setText(f"Base URL: http://127.0.0.1:{port}/v1 · {status_text}")
        else:
            self.lbl_badge.setText(f"○ Chưa chạy")
            self.lbl_badge.setProperty("variant", "neutral")
            ep = self.config.router_endpoints[0] if self.config.router_endpoints else "http://127.0.0.1:20128/v1"
            self.lbl_base_url.setText(f"Base URL: {ep} · {status_text}")
        repolish(self.lbl_badge)


class VoiceControlDialog(QDialog):
    """Control UI for background STT, TTS, and SFX migrated from prototype."""

    _SFX_ITEMS = (
        ("giggle", "😊 Cười khúc khích"),
        ("water_gulp", "💧 Uống nước"),
        ("wake_ting", "☀️ Tỉnh dậy"),
        ("sleep_chime", "🌙 Đi ngủ"),
        ("dizzy_alarm", "💫 Chóng mặt"),
        ("error_buzz", "⚠ Báo lỗi"),
    )

    def __init__(
        self,
        voice: VoiceService,
        hw: HardwareService,
        config: AppSettings,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.voice = voice
        self.hw = hw
        self.config = config
        self.setWindowTitle("Giọng nói & Âm thanh nền (STT / TTS)")
        self.setMinimumWidth(520)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)

        # 1. STT Section
        stt_slot = make_slot()
        sl = QVBoxLayout(stt_slot)
        sl.setContentsMargins(12, 10, 12, 10)
        sl.setSpacing(8)
        sl.addWidget(QLabel("1. NHẬN DIỆN GIỌNG NÓI (STT)"))

        top_btns = QHBoxLayout()
        top_btns.setSpacing(8)
        self.btn_vad = QPushButton("🎙️ Nghe liên tục (VAD): TẮT")
        self.btn_vad.setProperty("variant", "neutral")
        self.btn_vad.setCursor(Qt.PointingHandCursor)
        self.btn_vad.clicked.connect(self._toggle_continuous)

        self.btn_ptt = QPushButton("🎤 Nhấn giữ nói thử (PTT)")
        self.btn_ptt.setProperty("variant", "ai-tint")
        self.btn_ptt.setCursor(Qt.PointingHandCursor)
        self.btn_ptt.pressed.connect(self.voice.start_ptt)
        self.btn_ptt.released.connect(self.voice.stop_ptt)
        top_btns.addWidget(self.btn_vad, 1)
        top_btns.addWidget(self.btn_ptt, 1)
        sl.addLayout(top_btns)

        g1 = QGridLayout()
        g1.setSpacing(8)
        g1.addWidget(QLabel("Nguồn Mic:"), 0, 0)
        self.cmb_mic = QComboBox()
        self.cmb_mic.addItem("Mic Máy Tính (PC)", "MIC_PC")
        self.cmb_mic.addItem("Mic Chậu ESP32 (INMP441)", "INMP441")
        self.cmb_mic.setCurrentIndex(max(0, self.cmb_mic.findData(self.hw.state.mic_source)))
        self.cmb_mic.currentIndexChanged.connect(self._on_mic_source_changed)
        g1.addWidget(self.cmb_mic, 0, 1)

        g1.addWidget(QLabel("STT Engine:"), 0, 2)
        self.cmb_stt = QComboBox()
        for val, lbl in (
            ("auto", "Tự động (Google → Whisper)"),
            ("google_sr", "Google Speech (Online)"),
            ("faster_whisper", "Faster-Whisper (Offline)"),
        ):
            self.cmb_stt.addItem(lbl, val)
        self.cmb_stt.setCurrentIndex(max(0, self.cmb_stt.findData(self.config.stt_engine)))
        self.cmb_stt.currentIndexChanged.connect(self._on_stt_changed)
        g1.addWidget(self.cmb_stt, 0, 3)

        g1.addWidget(QLabel("Mic Gain:"), 1, 0)
        self.sl_gain = QSlider(Qt.Horizontal)
        self.sl_gain.setRange(10, 80)  # 1.0x .. 8.0x
        self.sl_gain.setValue(int(round(self.config.voice_mic_gain * 10)))
        self.sl_gain.valueChanged.connect(self._on_gain_changed)
        g1.addWidget(self.sl_gain, 1, 1)

        self.lbl_gain = QLabel(f"{self.config.voice_mic_gain:.1f}x")
        self.lbl_gain.setProperty("mono", "true")
        g1.addWidget(self.lbl_gain, 1, 2)

        vu_wrap = QHBoxLayout()
        self.vu = VuMeterWidget()
        self.lbl_db = QLabel("-60 dB")
        self.lbl_db.setProperty("mono", "true")
        vu_wrap.addWidget(self.vu)
        vu_wrap.addWidget(self.lbl_db)
        g1.addLayout(vu_wrap, 1, 3)
        sl.addLayout(g1)

        self.lbl_last_txt = QLabel("Câu vừa nhận: (Chưa có)")
        self.lbl_last_txt.setWordWrap(True)
        self.lbl_last_txt.setProperty("secondary", "true")
        self.lbl_last_txt.setStyleSheet("font-size: 11px;")
        sl.addWidget(self.lbl_last_txt)
        lay.addWidget(stt_slot)

        # 2. TTS & SFX Section
        tts_slot = make_slot()
        tl = QVBoxLayout(tts_slot)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(8)
        tl.addWidget(QLabel("2. PHÁT GIỌNG NÓI & HIỆU ỨNG ÂM THANH (TTS / SFX)"))

        self.chk_tts = QCheckBox("Tự động đọc câu trả lời AI (TTS)")
        self.chk_tts.setChecked(self.config.tts_enabled)
        self.chk_tts.toggled.connect(self._on_tts_enabled)
        tl.addWidget(self.chk_tts)

        g2 = QGridLayout()
        g2.setSpacing(8)
        g2.addWidget(QLabel("TTS Engine:"), 0, 0)
        self.cmb_tts = QComboBox()
        for val, lbl in (
            ("auto", "Tự động (Edge → Piper → SAPI)"),
            ("edge", "Edge-TTS (Online)"),
            ("piper", "Piper Vietnamese (Offline)"),
            ("sapi", "Windows SAPI (Offline)"),
        ):
            self.cmb_tts.addItem(lbl, val)
        self.cmb_tts.setCurrentIndex(max(0, self.cmb_tts.findData(self.config.tts_engine)))
        self.cmb_tts.currentIndexChanged.connect(self._on_tts_engine_changed)
        g2.addWidget(self.cmb_tts, 0, 1)

        g2.addWidget(QLabel("Giọng Edge:"), 0, 2)
        self.cmb_voice = QComboBox()
        for val, lbl in (
            ("vi-VN-HoaiMyNeural", "Hoài My (Nữ)"),
            ("vi-VN-NamMinhNeural", "Nam Minh (Nam)"),
        ):
            self.cmb_voice.addItem(lbl, val)
        self.cmb_voice.setCurrentIndex(max(0, self.cmb_voice.findData(self.config.edge_voice)))
        self.cmb_voice.currentIndexChanged.connect(self._on_edge_voice_changed)
        g2.addWidget(self.cmb_voice, 0, 3)
        tl.addLayout(g2)

        tts_row = QHBoxLayout()
        tts_row.setSpacing(6)
        self.txt_tts = QLineEdit("Chào Sen, Mầm Xanh đã sẵn sàng trò chuyện rồi nè!")
        btn_speak = QPushButton("🔊 Đọc thử")
        btn_speak.setProperty("variant", "water-tint")
        btn_speak.setCursor(Qt.PointingHandCursor)
        btn_speak.clicked.connect(lambda: self.voice.speak(self.txt_tts.text(), interrupt=True, force=True))
        btn_stop_tts = QPushButton("⏹ Dừng đọc")
        btn_stop_tts.setCursor(Qt.PointingHandCursor)
        btn_stop_tts.clicked.connect(self.voice.stop_speaking)
        tts_row.addWidget(self.txt_tts, 1)
        tts_row.addWidget(btn_speak)
        tts_row.addWidget(btn_stop_tts)
        tl.addLayout(tts_row)

        sfx_grid = QGridLayout()
        sfx_grid.setSpacing(6)
        for idx, (key, label) in enumerate(self._SFX_ITEMS):
            b = QPushButton(label)
            b.setProperty("pill", "true")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=key: self.voice.play_sfx(k, force=True))
            sfx_grid.addWidget(b, idx // 3, idx % 3)
        tl.addLayout(sfx_grid)
        lay.addWidget(tts_slot)

        # 3. Footer status
        self.lbl_footer = QLabel("Trạng thái: IDLE")
        self.lbl_footer.setProperty("mono", "true")
        self.lbl_footer.setProperty("secondary", "true")
        self.lbl_footer.setStyleSheet("font-size: 10.5px;")
        lay.addWidget(self.lbl_footer)

        self._refresh_listening_btn(self.voice.is_listening)
        self.voice.listening_changed.connect(self._refresh_listening_btn)
        self.voice.mic_level_changed.connect(self._on_mic_level)
        self.voice.transcript_ready.connect(self._on_transcript)
        self.voice.voice_state_changed.connect(self._on_voice_state)
        self.voice.status_message.connect(self._on_status_msg)

    def _toggle_continuous(self) -> None:
        self.voice.set_continuous_listening(not self.voice.is_listening)
        self.config.save()

    def _refresh_listening_btn(self, listening: bool) -> None:
        if listening:
            self.btn_vad.setText("🎙️ Nghe liên tục (VAD): BẬT")
            self.btn_vad.setProperty("variant", "botanical-tint")
        else:
            self.btn_vad.setText("🎙️ Nghe liên tục (VAD): TẮT")
            self.btn_vad.setProperty("variant", "neutral")
        repolish(self.btn_vad)

    def _on_mic_source_changed(self) -> None:
        src = str(self.cmb_mic.currentData())
        self.hw.set_mic(source=src, enabled=True)
        self.voice.update_audio_state(mic_source=src, mic_enabled=True)
        self.config.save()

    def _on_stt_changed(self) -> None:
        self.config.stt_engine = str(self.cmb_stt.currentData())
        self.config.save()

    def _on_gain_changed(self, val: int) -> None:
        gain = round(val / 10.0, 1)
        self.config.voice_mic_gain = gain
        self.lbl_gain.setText(f"{gain:.1f}x")
        self.config.save()

    def _on_tts_enabled(self, checked: bool) -> None:
        self.config.tts_enabled = bool(checked)
        self.config.save()

    def _on_tts_engine_changed(self) -> None:
        self.config.tts_engine = str(self.cmb_tts.currentData())
        self.config.save()

    def _on_edge_voice_changed(self) -> None:
        self.config.edge_voice = str(self.cmb_voice.currentData())
        self.config.save()

    def _on_mic_level(self, rms_norm: float, db: float) -> None:
        self.vu.set_rms(rms_norm * 0.1)
        self.lbl_db.setText(f"{db:.0f} dB")

    def _on_transcript(self, text: str, engine: str) -> None:
        self.lbl_last_txt.setText(f"Câu vừa nhận ({engine}): “{text}”")

    def _on_voice_state(self, state: str) -> None:
        self.lbl_footer.setText(f"Trạng thái: {state}")

    def _on_status_msg(self, msg: str) -> None:
        self.lbl_footer.setText(f"Trạng thái: {self.hw.state.voice_state} · {msg}")

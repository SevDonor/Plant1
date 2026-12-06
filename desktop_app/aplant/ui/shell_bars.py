"""Figma v2 Shell Chrome: Smart Top Bar (with Center Island Safe Zone), Sidebar Rail, and Emergency Banner."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..models import TelemetryState
from ..theme import get_tokens


class SmartTopBar(QFrame):
    """Global 56px Top Bar preserving a clear center Safe Zone for Island Dynamic Notch."""

    connection_clicked = Signal()
    island_sync_toggled = Signal()
    sleep_toggled = Signal()
    theme_toggled = Signal()
    alerts_clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("SmartTopBar")
        self.setFixedHeight(56)
        self.theme_mode = "light"

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 0, 16, 0)
        lay.setSpacing(8)

        # Left Brand & Page Pill (No Mini-Pill clutter)
        self.lbl_logo = QLabel("🌱 A.PLANT COMPANION")
        self.lbl_logo.setStyleSheet("font-size: 13.5px; font-weight: 800; letter-spacing: 0.2px;")
        lay.addWidget(self.lbl_logo)

        self.lbl_page = QLabel("Trang chủ")
        self.lbl_page.setStyleSheet("font-size: 11px; font-weight: 600; padding: 4px 10px; border-radius: 12px;")
        lay.addWidget(self.lbl_page)

        # CENTER SAFE ZONE (Reserved empty space >= 240px for Island Notch)
        lay.addStretch(1)

        # Right Consolidated 5-Item Cluster (No duplicate COM/E-STOP)
        self.btn_conn = QPushButton("● Giả lập")
        self.btn_conn.setProperty("pill", "true")
        self.btn_conn.setProperty("variant", "botanical-tint")
        self.btn_conn.setCursor(Qt.PointingHandCursor)
        self.btn_conn.clicked.connect(self.connection_clicked.emit)
        lay.addWidget(self.btn_conn)

        self.btn_island = QPushButton("🔗 Island · Tắt")
        self.btn_island.setProperty("pill", "true")
        self.btn_island.setProperty("variant", "neutral")
        self.btn_island.setCursor(Qt.PointingHandCursor)
        self.btn_island.clicked.connect(self.island_sync_toggled.emit)
        lay.addWidget(self.btn_island)

        self.btn_sleep = QPushButton("🌙 Ngủ")
        self.btn_sleep.setProperty("pill", "true")
        self.btn_sleep.setCursor(Qt.PointingHandCursor)
        self.btn_sleep.clicked.connect(self.sleep_toggled.emit)
        lay.addWidget(self.btn_sleep)

        self.btn_theme = QPushButton("☀️")
        self.btn_theme.setProperty("pill", "true")
        self.btn_theme.setFixedWidth(36)
        self.btn_theme.setCursor(Qt.PointingHandCursor)
        self.btn_theme.setToolTip("Chuyển Giao diện Sáng / Tối")
        self.btn_theme.clicked.connect(self.theme_toggled.emit)
        lay.addWidget(self.btn_theme)

        self.btn_bell = QPushButton("🔔 0")
        self.btn_bell.setProperty("pill", "true")
        self.btn_bell.setCursor(Qt.PointingHandCursor)
        self.btn_bell.clicked.connect(self.alerts_clicked.emit)
        lay.addWidget(self.btn_bell)

        self.lbl_clock = QLabel(datetime.now().strftime("%H:%M"))
        self.lbl_clock.setProperty("mono", "true")
        self.lbl_clock.setStyleSheet("font-size: 13.5px; font-weight: 700; padding-left: 4px;")
        lay.addWidget(self.lbl_clock)

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(lambda: self.lbl_clock.setText(datetime.now().strftime("%H:%M")))
        self._clock_timer.start()

        self.set_theme("light")

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        t = get_tokens(mode)
        self.btn_theme.setText("🌙" if mode == "dark" else "☀️")
        self.lbl_page.setStyleSheet(
            f"background-color: {t['bg_slot']}; border: 1px solid {t['border_subtle']}; "
            f"color: {t['text_secondary']}; font-size: 11px; font-weight: 600; padding: 4px 10px; border-radius: 12px;"
        )

    def set_page_title(self, title: str) -> None:
        self.lbl_page.setText(title)

    def update_state(self, s: TelemetryState, island_sync: bool, island_alive: bool, alert_count: int) -> None:
        if s.conn_kind == "WIFI_TCP":
            self.btn_conn.setText(f"📶 Wi-Fi · {s.rssi}dBm")
        elif s.conn_kind == "USB_SERIAL":
            self.btn_conn.setText(f"🔌 {s.source_label}")
        elif s.conn_kind == "MQTT":
            self.btn_conn.setText(f"☁️ {s.source_label}")
        else:
            self.btn_conn.setText("● Giả lập · Trực tiếp")

        if island_sync:
            self.btn_island.setText("● Island · 1:1" if island_alive else "● Island · Chờ app")
            self.btn_island.setProperty("variant", "ai-tint")
        else:
            self.btn_island.setText("🔗 Island · Tắt")
            self.btn_island.setProperty("variant", "neutral")

        self.btn_sleep.setText("☀️ Đánh thức" if s.power_state == "SLEEPING" else "🌙 Ngủ")
        self.btn_bell.setText(f"🔔 {alert_count}")
        self.btn_bell.setProperty("variant", "danger-tint" if alert_count > 0 else "neutral")

        for w in (self.btn_island, self.btn_bell):
            w.style().unpolish(w)
            w.style().polish(w)


class SidebarRail(QFrame):
    """76px Sidebar Rail matching Figma v2 (Trang chủ, Lịch sử, Cài đặt + Mắt & Màu, Giọng nói, Giả lập)."""

    page_selected = Signal(str)
    eye_studio_clicked = Signal()
    voice_clicked = Signal()
    simulator_clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("SidebarRail")
        self.setFixedWidth(76)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 10, 6, 10)
        lay.setSpacing(6)

        self._nav_buttons: Dict[str, QPushButton] = {}
        nav_items = [
            ("home", "🏠\nTrang chủ"),
            ("history", "📈\nLịch sử"),
            ("settings", "🎛️\nCài đặt"),
        ]
        for key, label in nav_items:
            btn = QPushButton(label)
            btn.setProperty("navBtn", "true")
            btn.setFixedSize(64, 48)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self.page_selected.emit(k))
            lay.addWidget(btn)
            self._nav_buttons[key] = btn

        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet("background-color: rgba(148, 163, 184, 0.25);")
        lay.addWidget(div)

        self.btn_eye_studio = QPushButton("🎨\nMắt & Màu")
        self.btn_eye_studio.setProperty("navBtn", "true")
        self.btn_eye_studio.setFixedSize(64, 48)
        self.btn_eye_studio.setCursor(Qt.PointingHandCursor)
        self.btn_eye_studio.clicked.connect(self.eye_studio_clicked.emit)
        lay.addWidget(self.btn_eye_studio)

        self.btn_voice = QPushButton("🎙️\nGiọng nói")
        self.btn_voice.setProperty("navBtn", "true")
        self.btn_voice.setFixedSize(64, 48)
        self.btn_voice.setCursor(Qt.PointingHandCursor)
        self.btn_voice.clicked.connect(self.voice_clicked.emit)
        lay.addWidget(self.btn_voice)

        lay.addStretch(1)

        self.btn_sim = QPushButton("🧪\nGiả lập")
        self.btn_sim.setProperty("navBtn", "true")
        self.btn_sim.setFixedSize(64, 48)
        self.btn_sim.setCursor(Qt.PointingHandCursor)
        self.btn_sim.clicked.connect(self.simulator_clicked.emit)
        lay.addWidget(self.btn_sim)

        self.set_active("home")

    def set_active(self, key: str) -> None:
        for k, btn in self._nav_buttons.items():
            btn.setProperty("active", "true" if k == key else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)


class EmergencyBanner(QFrame):
    """Contextual top alert banner shown ONLY during real safety faults."""

    action_clicked = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("EmergencyBanner")
        self.setProperty("severity", "danger")
        self.setFixedHeight(42)
        self._action_key = ""

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 4, 16, 4)
        lay.setSpacing(10)

        self.lbl_msg = QLabel("⚠ Cảnh báo an toàn")
        self.lbl_msg.setStyleSheet("font-size: 12px; font-weight: 700;")
        lay.addWidget(self.lbl_msg)
        lay.addStretch(1)

        self.btn_fix = QPushButton("Xử lý ngay")
        self.btn_fix.setProperty("pill", "true")
        self.btn_fix.setProperty("variant", "danger-solid")
        self.btn_fix.setCursor(Qt.PointingHandCursor)
        self.btn_fix.clicked.connect(lambda: self.action_clicked.emit(self._action_key))
        lay.addWidget(self.btn_fix)

        self.hide()

    def update_from_state(self, s: TelemetryState) -> None:
        if s.pose_state == "UPSIDE_DOWN":
            self._action_key = "tare"
            self.lbl_msg.setText("🚨 CHẬU CÂY BỊ LẬT NGƯỢC 180° — Đã ngắt & khóa bơm khẩn cấp")
            self.btn_fix.setText("Cân bằng lại 0°")
            self.btn_fix.show()
            self.show()
        elif s.pose_state == "TIPPED_VERTICAL":
            self._action_key = "tare"
            self.lbl_msg.setText(f"⚠ CHẬU CÂY BỊ NGÃ ({s.tilt_label}) — Đã khóa bơm an toàn")
            self.btn_fix.setText("Đã dựng thẳng (Tare 0°)")
            self.btn_fix.show()
            self.show()
        elif not s.tank_ok:
            self._action_key = "refill"
            self.lbl_msg.setText("💧 BÌNH CHỨA NƯỚC ĐÃ CẠN — Đã khóa bơm chống cháy")
            self.btn_fix.setText("Đã châm đầy nước")
            self.btn_fix.show()
            self.show()
        elif s.consecutive_cycles >= 5:
            self._action_key = "unlock"
            self.lbl_msg.setText("⚠ KHÓA TRÀN 5/5 CHU KỲ — Tưới 5 lần liên tiếp chưa tăng ẩm đất")
            self.btn_fix.setText("Đã kiểm tra · Mở khóa")
            self.btn_fix.show()
            self.show()
        else:
            self.hide()

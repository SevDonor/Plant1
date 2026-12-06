"""Trang 3 — Cài Đặt Hệ Thống v2 (5 Sub-Tab chuẩn Figma 04A–04F)."""

from __future__ import annotations

import collections
import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ai_engine import AIEngine
from ..database import PlantDatabase
from ..eye_theme_engine import EyeThemeEngine, ResolvedEyeVisual
from ..hardware_service import HardwareService
from ..island_bridge import IslandBridgeServer
from ..models import AppSettings, TelemetryState
from ..router_service import RouterService
from ..theme import get_tokens
from ..voice_service import VoiceService
from .settings_widgets import (
    BadgeLabel,
    JsonConsoleDialog,
    SegmentedPillBar,
    SettingsSubTabButton,
    StepperSlot,
    ToggleSwitch,
)
from .widgets import DualOledWidget, SegmentedBar, make_card, make_slot, repolish

_ROT_PRESETS: Tuple[Tuple[int, int], ...] = ((90, 270), (0, 0), (180, 180), (270, 90))


class SettingsPage(QWidget):
    """Figma v2 3-column Settings Page with 5 Sub-Tabs (04A–04F) replacing standalone Debug & service popups."""

    settings_saved = Signal(object)
    theme_changed = Signal(str)
    island_sync_requested = Signal(bool)
    open_eye_studio_requested = Signal()

    def __init__(
        self,
        config: AppSettings,
        hw: HardwareService,
        db: PlantDatabase,
        voice: VoiceService,
        router: RouterService,
        ai: AIEngine,
        bridge: IslandBridgeServer,
        eye_themes: EyeThemeEngine,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.hw = hw
        self.db = db
        self.voice = voice
        self.router = router
        self.ai = ai
        self.bridge = bridge
        self.eye_themes = eye_themes
        self.theme_mode = config.theme

        self._toggles: List[ToggleSwitch] = []
        self._sub_tabs: List[SettingsSubTabButton] = []
        self._json_dialog: Optional[JsonConsoleDialog] = None
        self._last_visual: Optional[ResolvedEyeVisual] = None
        self._last_state: TelemetryState = hw.state

        # Sliding windows for sensor stability detection (Figma 04E -> 04F)
        self._sensor_hist: Dict[str, Deque[float]] = {
            "soil": collections.deque(maxlen=8),
            "temp": collections.deque(maxlen=8),
            "lux": collections.deque(maxlen=8),
            "press": collections.deque(maxlen=8),
            "tilt": collections.deque(maxlen=8),
        }

        self._fw_timer = QTimer(self)
        self._fw_timer.setInterval(120)
        self._fw_timer.timeout.connect(self._on_fw_tick)
        self._fw_progress = 0

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(14)

        root.addWidget(self._build_nav_column())

        self.tab_stack = QStackedWidget()
        self.tab_stack.addWidget(self._wrap_scroll(self._build_tab_watering()))
        self.tab_stack.addWidget(self._wrap_scroll(self._build_tab_voice()))
        self.tab_stack.addWidget(self._wrap_scroll(self._build_tab_ai()))
        self.tab_stack.addWidget(self._wrap_scroll(self._build_tab_wifi_oled()))
        self.tab_stack.addWidget(self._wrap_scroll(self._build_tab_sensors_sys()))
        root.addWidget(self.tab_stack, 1)

        self._wire_live_signals()
        self._load_from_config()
        self.set_sub_tab(0)
        self.set_theme(self.theme_mode)

    # ------------------------------------------------------------------
    # Shared UI Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _wrap_scroll(inner: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setWidget(inner)
        return sc

    @staticmethod
    def _card_header(icon: str, title: str, badge_text: str, badge_variant: str = "neutral") -> tuple[QHBoxLayout, BadgeLabel]:
        row = QHBoxLayout()
        row.setSpacing(8)
        lt = QLabel(f"{icon}  {title}")
        lt.setProperty("sectionTitle", "true")
        badge = BadgeLabel(badge_text, badge_variant)
        row.addWidget(lt)
        row.addStretch(1)
        row.addWidget(badge)
        return row, badge

    def _make_toggle_row(
        self, title: str, subtitle: str, checked: bool = False, accent: str = ""
    ) -> tuple[QFrame, ToggleSwitch]:
        slot = make_slot(accent)
        lay = QHBoxLayout(slot)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(10)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        lt = QLabel(title)
        lt.setStyleSheet("font-size: 11.5px; font-weight: 700;")
        lt.setWordWrap(True)
        ls = QLabel(subtitle)
        ls.setProperty("muted", "true")
        ls.setStyleSheet("font-size: 10.5px;")
        ls.setWordWrap(True)
        col.addWidget(lt)
        col.addWidget(ls)

        sw = ToggleSwitch(checked)
        self._toggles.append(sw)
        lay.addLayout(col, 1)
        lay.addWidget(sw, 0, Qt.AlignVCenter)
        return slot, sw

    @staticmethod
    def _make_mini_kpi(title: str, value: str, color_css: str = "") -> tuple[QFrame, QLabel]:
        slot = make_slot()
        lay = QVBoxLayout(slot)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(3)
        lt = QLabel(title)
        lt.setProperty("muted", "true")
        lt.setStyleSheet("font-size: 10px; font-weight: 600;")
        lv = QLabel(value)
        lv.setProperty("mono", "true")
        lv.setStyleSheet(f"font-size: 12.5px; font-weight: 800; {color_css}")
        lay.addWidget(lt)
        lay.addWidget(lv)
        return slot, lv

    @staticmethod
    def _make_two_col_page() -> tuple[QWidget, QVBoxLayout, QVBoxLayout]:
        page = QWidget()
        page.setMinimumWidth(0)
        cols = QHBoxLayout(page)
        cols.setContentsMargins(0, 0, 2, 0)
        cols.setSpacing(14)

        left_w = QWidget()
        left_w.setMinimumWidth(0)
        left_w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        left = QVBoxLayout(left_w)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(12)

        right_w = QWidget()
        right_w.setMinimumWidth(0)
        right_w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        right = QVBoxLayout(right_w)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)

        cols.addWidget(left_w, 1)
        cols.addWidget(right_w, 1)
        return page, left, right

    # ------------------------------------------------------------------
    # Column 1: Settings Category Rail (Fixed 248px)
    # ------------------------------------------------------------------
    def _build_nav_column(self) -> QFrame:
        card = make_card()
        card.setFixedWidth(248)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)

        lbl_h = QLabel("DANH MỤC CÀI ĐẶT")
        lbl_h.setProperty("sectionTitle", "true")
        lbl_sub = QLabel("Phân nhóm theo tần suất sử dụng")
        lbl_sub.setProperty("muted", "true")
        lbl_sub.setStyleSheet("font-size: 10.5px;")
        lay.addWidget(lbl_h)
        lay.addWidget(lbl_sub)
        lay.addSpacing(4)

        items = (
            ("Tưới & Hiệu chuẩn", "Xung bơm · Đất · MPU"),
            ("Giọng nói (STT & TTS)", "Mic INMP441 · Loa I2S"),
            ("Trí tuệ AI & 9Router", "Hybrid · Persona · Ngủ"),
            ("Wi-Fi, OLED & Island", "MQTT · WS · 2× Mắt"),
            ("Cảm biến & Hệ thống", "Độ ổn định · SQLite · OTA"),
        )
        for idx, (title, sub) in enumerate(items):
            btn = SettingsSubTabButton(idx, title, sub)
            btn.clicked.connect(self.set_sub_tab)
            lay.addWidget(btn)
            self._sub_tabs.append(btn)

        lay.addStretch(1)

        status_slot = make_slot()
        sl = QVBoxLayout(status_slot)
        sl.setContentsMargins(10, 8, 10, 8)
        sl.setSpacing(4)
        self.lbl_pc_save_status = QLabel("● Cấu hình PC: Đã lưu tự động")
        self.lbl_pc_save_status.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #15803D;")
        self.lbl_nvs_sync_status = QLabel("● Bộ nhớ NVS ESP32: ✓ Đã đồng bộ")
        self.lbl_nvs_sync_status.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #0369A1;")
        sl.addWidget(self.lbl_pc_save_status)
        sl.addWidget(self.lbl_nvs_sync_status)
        lay.addWidget(status_slot)

        btn_save = QPushButton("Lưu && Ghi xuống ESP32")
        btn_save.setProperty("variant", "botanical")
        btn_save.setFixedHeight(38)
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.clicked.connect(self._save_all)
        lay.addWidget(btn_save)

        btn_reset = QPushButton("Khôi phục mặc định")
        btn_reset.setFixedHeight(34)
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(self._reset_defaults)
        lay.addWidget(btn_reset)
        return card

    # ------------------------------------------------------------------
    # Tab 1 (04A): Tưới & Hiệu chuẩn
    # ------------------------------------------------------------------
    def _build_tab_watering(self) -> QWidget:
        page, left, right = self._make_two_col_page()

        # Left-top: Safe Watering P3
        c_p3 = make_card()
        p3l = QVBoxLayout(c_p3)
        p3l.setContentsMargins(16, 14, 16, 14)
        p3l.setSpacing(10)
        hdr, _ = self._card_header("💧", "CHU TRÌNH TƯỚI AN TOÀN P3", "Lưu trực tiếp NVS ESP32", "botanical")
        p3l.addLayout(hdr)

        thresh_slot = make_slot()
        tl = QVBoxLayout(thresh_slot)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(6)
        th_top = QHBoxLayout()
        lbl_th_t = QLabel("Ngưỡng độ ẩm tự kích hoạt bơm")
        lbl_th_t.setStyleSheet("font-size: 11.5px; font-weight: 700;")
        self.lbl_thresh_badge = BadgeLabel("35%", "water")
        th_top.addWidget(lbl_th_t)
        th_top.addStretch(1)
        th_top.addWidget(self.lbl_thresh_badge)
        tl.addLayout(th_top)

        sl_row = QHBoxLayout()
        l10 = QLabel("10%")
        l10.setProperty("mono", "true")
        l10.setProperty("muted", "true")
        l10.setStyleSheet("font-size: 10px;")
        self.sl_thresh = QSlider(Qt.Horizontal)
        self.sl_thresh.setRange(10, 80)
        self.sl_thresh.valueChanged.connect(self._on_thresh_changed)
        l80 = QLabel("80%")
        l80.setProperty("mono", "true")
        l80.setProperty("muted", "true")
        l80.setStyleSheet("font-size: 10px;")
        sl_row.addWidget(l10)
        sl_row.addWidget(self.sl_thresh, 1)
        sl_row.addWidget(l80)
        tl.addLayout(sl_row)
        p3l.addWidget(thresh_slot)

        cap_slot = make_slot("warn")
        cl = QHBoxLayout(cap_slot)
        cl.setContentsMargins(12, 9, 12, 9)
        lbl_cap = QLabel("Trần khóa chống úng rễ (Khóa bơm & tưới tay)")
        lbl_cap.setStyleSheet("font-size: 11.5px; font-weight: 700;")
        self.lbl_overwater_badge = BadgeLabel("> 80%", "warn")
        cl.addWidget(lbl_cap)
        cl.addStretch(1)
        cl.addWidget(self.lbl_overwater_badge)
        p3l.addWidget(cap_slot)

        p3_grid = QGridLayout()
        p3_grid.setSpacing(8)
        self.stp_pulse = StepperSlot(
            "Thời lượng 1 xung bơm", 3.0, 1.0, 10.0, 0.5, lambda v: f"{v:.1f} giây", is_float=True
        )
        self.stp_pwm = StepperSlot("Công suất PWM bơm", 85, 30, 100, 5, lambda v: f"{v} %")
        self.stp_soak = StepperSlot(
            "Chờ ngấm giữa 2 xung", 2.0, 1.0, 10.0, 0.5, lambda v: f"{v:.1f} giây", is_float=True
        )
        self.stp_cooldown = StepperSlot("Nghỉ thấm sâu (Cooldown)", 15, 1, 60, 1, lambda v: f"{v} phút")
        p3_grid.addWidget(self.stp_pulse, 0, 0)
        p3_grid.addWidget(self.stp_pwm, 0, 1)
        p3_grid.addWidget(self.stp_soak, 1, 0)
        p3_grid.addWidget(self.stp_cooldown, 1, 1)
        p3l.addLayout(p3_grid)

        cyc_slot = make_slot()
        cyl = QHBoxLayout(cyc_slot)
        cyl.setContentsMargins(12, 9, 12, 9)
        lbl_cyc = QLabel("Giới hạn chu kỳ chống tràn liên tiếp")
        lbl_cyc.setStyleSheet("font-size: 11.5px; font-weight: 700;")
        self.lbl_max_cycles_badge = BadgeLabel("5 xung (Khóa lỗi)", "neutral")
        cyl.addWidget(lbl_cyc)
        cyl.addStretch(1)
        cyl.addWidget(self.lbl_max_cycles_badge)
        p3l.addWidget(cyc_slot)
        left.addWidget(c_p3)

        # Left-bottom: Tank & Night Protection
        c_prot = make_card()
        prl = QVBoxLayout(c_prot)
        prl.setContentsMargins(16, 14, 16, 14)
        prl.setSpacing(10)
        phdr, _ = self._card_header("🛡️", "BẢO VỆ BÌNH NƯỚC & KHÓA BAN ĐÊM", "An toàn phần cứng", "botanical")
        prl.addLayout(phdr)

        r_tank, self.sw_lock_empty = self._make_toggle_row(
            "Khóa chống cháy bơm khi cạn bình XKC-Y25",
            "Lọc nhiễu quang 150ms, chỉ mở khóa khi bấm [Đã châm đầy].",
            True,
        )
        r_night, self.sw_lock_night = self._make_toggle_row(
            "Khóa bơm tự động trong Giờ Ngủ (23:00 – 06:30)",
            "Tránh tiếng ồn ban đêm; chỉ tưới cứu nguy khi đất khô < 15%.",
            True,
        )
        prl.addWidget(r_tank)
        prl.addWidget(r_night)
        prl.addStretch(1)
        left.addWidget(c_prot, 1)

        # Right-top: Soil Calibration
        c_soil = make_card()
        sl = QVBoxLayout(c_soil)
        sl.setContentsMargins(16, 14, 16, 14)
        sl.setSpacing(10)
        shdr, _ = self._card_header("↕️", "HIỆU CHUẨN ĐỘ ẨM ĐẤT (0% – 100%)", "● Đọc sống GPIO3", "water")
        sl.addLayout(shdr)

        live_slot = make_slot("water")
        lsl = QVBoxLayout(live_slot)
        lsl.setContentsMargins(12, 10, 12, 10)
        lsl.setSpacing(6)
        lv_top = QHBoxLayout()
        self.lbl_soil_live = QLabel("1529 mV  ·  ADC 1898  →  62.0%")
        self.lbl_soil_live.setProperty("mono", "true")
        self.lbl_soil_live.setStyleSheet("font-size: 13px; font-weight: 800;")
        lv_top.addWidget(self.lbl_soil_live)
        lv_top.addStretch(1)
        lv_top.addWidget(BadgeLabel("LIVE", "water"))
        lsl.addLayout(lv_top)

        lbl_tip = QLabel("Nhúng đầu dò và chờ số mV đứng yên (±5 mV) rồi bấm chốt mốc.")
        lbl_tip.setProperty("secondary", "true")
        lbl_tip.setStyleSheet("font-size: 10.5px;")
        lsl.addWidget(lbl_tip)

        bar_row = QHBoxLayout()
        self.lbl_soil_dry_hint = QLabel("Khô 2579 mV")
        self.lbl_soil_dry_hint.setProperty("mono", "true")
        self.lbl_soil_dry_hint.setStyleSheet("font-size: 10px; font-weight: 700; color: #B45309;")
        self.prog_soil_live = QProgressBar()
        self.prog_soil_live.setRange(0, 100)
        self.prog_soil_live.setValue(62)
        self.prog_soil_live.setTextVisible(False)
        self.lbl_soil_wet_hint = QLabel("Ướt 886 mV")
        self.lbl_soil_wet_hint.setProperty("mono", "true")
        self.lbl_soil_wet_hint.setStyleSheet("font-size: 10px; font-weight: 700; color: #0369A1;")
        bar_row.addWidget(self.lbl_soil_dry_hint)
        bar_row.addWidget(self.prog_soil_live, 1)
        bar_row.addWidget(self.lbl_soil_wet_hint)
        lsl.addLayout(bar_row)
        sl.addWidget(live_slot)

        cal_row = QHBoxLayout()
        cal_row.setSpacing(8)
        dry_slot = make_slot()
        dl = QVBoxLayout(dry_slot)
        dl.setContentsMargins(12, 10, 12, 10)
        dl.setSpacing(6)
        dl.addWidget(QLabel("Mốc Đất Khô (0%)"))
        self.lbl_dry_bound = QLabel("ADC 3200 (2579 mV)")
        self.lbl_dry_bound.setProperty("mono", "true")
        self.lbl_dry_bound.setStyleSheet("font-size: 11px; font-weight: 700; color: #B45309;")
        btn_cal_dry = QPushButton("Chốt mẫu Khô hiện tại")
        btn_cal_dry.setProperty("variant", "warn-tint")
        btn_cal_dry.setCursor(Qt.PointingHandCursor)
        btn_cal_dry.clicked.connect(lambda: self._cal_soil("DRY"))
        dl.addWidget(self.lbl_dry_bound)
        dl.addWidget(btn_cal_dry)

        wet_slot = make_slot()
        wl = QVBoxLayout(wet_slot)
        wl.setContentsMargins(12, 10, 12, 10)
        wl.setSpacing(6)
        wl.addWidget(QLabel("Mốc Ngâm Nước (100%)"))
        self.lbl_wet_bound = QLabel("ADC 1100 (886 mV)")
        self.lbl_wet_bound.setProperty("mono", "true")
        self.lbl_wet_bound.setStyleSheet("font-size: 11px; font-weight: 700; color: #0369A1;")
        btn_cal_wet = QPushButton("Chốt mẫu Ướt hiện tại")
        btn_cal_wet.setProperty("variant", "water-tint")
        btn_cal_wet.setCursor(Qt.PointingHandCursor)
        btn_cal_wet.clicked.connect(lambda: self._cal_soil("WET"))
        wl.addWidget(self.lbl_wet_bound)
        wl.addWidget(btn_cal_wet)

        cal_row.addWidget(dry_slot, 1)
        cal_row.addWidget(wet_slot, 1)
        sl.addLayout(cal_row)

        delta_row = QHBoxLayout()
        self.lbl_soil_delta = QLabel("✓ Độ phân giải hợp lệ Δ = 2100 ADC (> 100)")
        self.lbl_soil_delta.setWordWrap(True)
        self.lbl_soil_delta.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #15803D;")
        btn_reset_soil = QPushButton("Đặt lại 3200 / 1100")
        btn_reset_soil.setProperty("pill", "true")
        btn_reset_soil.setCursor(Qt.PointingHandCursor)
        btn_reset_soil.clicked.connect(self._reset_soil_bounds)
        delta_row.addWidget(self.lbl_soil_delta, 1)
        delta_row.addWidget(btn_reset_soil)
        sl.addLayout(delta_row)
        right.addWidget(c_soil)

        # Right-bottom: MPU-6050 Calibration
        c_mpu = make_card()
        ml = QVBoxLayout(c_mpu)
        ml.setContentsMargins(16, 14, 16, 14)
        ml.setSpacing(10)
        mhdr, self.lbl_mpu_badge = self._card_header("🧭", "HIỆU CHUẨN TƯ THẾ & XÚC GIÁC MPU-6050", "● Đã cân bằng", "botanical")
        ml.addLayout(mhdr)

        tare_slot = make_slot()
        trl = QHBoxLayout(tare_slot)
        trl.setContentsMargins(12, 10, 12, 10)
        tr_col = QVBoxLayout()
        tr_col.setSpacing(2)
        self.lbl_mpu_pose = QLabel("Roll +0.0°  ·  Pitch +0.0°")
        self.lbl_mpu_pose.setProperty("mono", "true")
        self.lbl_mpu_pose.setStyleSheet("font-size: 12px; font-weight: 800;")
        lbl_tr_sub = QLabel("Đặt chậu trên mặt bàn phẳng trước khi Tare")
        lbl_tr_sub.setProperty("muted", "true")
        lbl_tr_sub.setStyleSheet("font-size: 10.5px;")
        tr_col.addWidget(self.lbl_mpu_pose)
        tr_col.addWidget(lbl_tr_sub)
        btn_tare = QPushButton("Đặt chuẩn 0° (Tare)")
        btn_tare.setProperty("variant", "water")
        btn_tare.setCursor(Qt.PointingHandCursor)
        btn_tare.clicked.connect(self._tare_mpu)
        trl.addLayout(tr_col, 1)
        trl.addWidget(btn_tare)
        ml.addWidget(tare_slot)

        mpu_row = QHBoxLayout()
        mpu_row.setSpacing(8)
        self.stp_wake_sens = StepperSlot("Độ nhạy gõ / đánh thức", 60, 10, 100, 5, lambda v: f"{v} %")
        self.stp_tilt_lock = StepperSlot("Góc nghiêng khóa bơm", 45, 20, 80, 5, lambda v: f"> {v}°")
        mpu_row.addWidget(self.stp_wake_sens, 1)
        mpu_row.addWidget(self.stp_tilt_lock, 1)
        ml.addLayout(mpu_row)
        ml.addStretch(1)
        right.addWidget(c_mpu, 1)
        return page

    # ------------------------------------------------------------------
    # Tab 2 (04B): Giọng nói (STT & TTS)
    # ------------------------------------------------------------------
    def _build_tab_voice(self) -> QWidget:
        page, left, right = self._make_two_col_page()

        # Left: Listen / STT
        c_stt = make_card()
        sl = QVBoxLayout(c_stt)
        sl.setContentsMargins(16, 14, 16, 14)
        sl.setSpacing(10)
        hdr_l, self.lbl_stt_badge = self._card_header(
            "🎙️", "CHIỀU NGHE · MICRO & NHẬN DIỆN GIỌNG (STT)", "● Auto-VAD Lossless", "botanical"
        )
        sl.addLayout(hdr_l)

        mic_src_slot = make_slot()
        msl = QVBoxLayout(mic_src_slot)
        msl.setContentsMargins(12, 9, 12, 9)
        msl.setSpacing(6)
        msl.addWidget(QLabel("Nguồn thu giọng nói (audio_input)"))
        self.seg_mic_src = SegmentedPillBar(
            (("esp32_mic", "Micro chậu INMP441 (Wi-Fi)"), ("pc_mic", "Micro Máy tính (PC)")),
            tone="botanical",
        )
        self.seg_mic_src.selection_changed.connect(self._on_mic_src_changed)
        msl.addWidget(self.seg_mic_src)
        sl.addWidget(mic_src_slot)

        gain_slot = make_slot()
        gl = QVBoxLayout(gain_slot)
        gl.setContentsMargins(12, 9, 12, 9)
        gl.setSpacing(6)
        g_top = QHBoxLayout()
        self.lbl_mic_gain_info = QLabel("Khuếch đại Mic Gain: 3.5×  ·  Mức thu: -32 dBFS")
        self.lbl_mic_gain_info.setProperty("mono", "true")
        self.lbl_mic_gain_info.setStyleSheet("font-size: 11px; font-weight: 700;")
        self.lbl_vad_thresh = QLabel("Ngưỡng VAD: 0.018")
        self.lbl_vad_thresh.setProperty("mono", "true")
        self.lbl_vad_thresh.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #15803D;")
        g_top.addWidget(self.lbl_mic_gain_info)
        g_top.addStretch(1)
        g_top.addWidget(self.lbl_vad_thresh)
        gl.addLayout(g_top)

        self.mic_seg_bar = SegmentedBar(20, height=8)
        self.mic_seg_bar.set_value(8, "accent_botanical")
        gl.addWidget(self.mic_seg_bar)

        self.sl_mic_gain = QSlider(Qt.Horizontal)
        self.sl_mic_gain.setRange(10, 80)
        self.sl_mic_gain.valueChanged.connect(self._on_mic_gain_changed)
        gl.addWidget(self.sl_mic_gain)
        sl.addWidget(gain_slot)

        r_hd, self.sw_half_duplex = self._make_toggle_row(
            "Chống vọng âm Half-Duplex (Tự ngắt Mic khi Loa nói +300ms)",
            "Ngăn tiếng từ loa 3W vọng ngược vào micro gây AI tự hỏi đáp vô tận.",
            True,
            accent="botanical",
        )
        sl.addWidget(r_hd)

        stt_eng_slot = make_slot()
        sel = QVBoxLayout(stt_eng_slot)
        sel.setContentsMargins(12, 9, 12, 9)
        sel.setSpacing(6)
        sel.addWidget(QLabel("Bộ máy nhận diện giọng nói (STT Engine)"))
        self.seg_stt_eng = SegmentedPillBar(
            (("auto", "Tự động Hybrid"), ("faster_whisper", "Whisper Base (Offline)"), ("google_sr", "Google SR")),
            tone="water",
        )
        sel.addWidget(self.seg_stt_eng)
        sl.addWidget(stt_eng_slot)

        vad_row = QHBoxLayout()
        vad_row.setSpacing(8)
        self.stp_silence_sec = StepperSlot(
            "Ngắt câu sau im lặng", 1.0, 0.4, 3.0, 0.2, lambda v: f"{v:.1f} giây", is_float=True
        )
        self.stp_session_sec = StepperSlot("Hết phiên nói liên tiếp", 15, 5, 60, 5, lambda v: f"{v} giây")
        vad_row.addWidget(self.stp_silence_sec, 1)
        vad_row.addWidget(self.stp_session_sec, 1)
        sl.addLayout(vad_row)

        kw_slot = make_slot()
        kwl = QHBoxLayout(kw_slot)
        kwl.setContentsMargins(12, 8, 12, 8)
        kwl.setSpacing(8)
        kwl.addWidget(QLabel("Từ khóa gọi:"))
        self.txt_wake_words = QLineEdit()
        kwl.addWidget(self.txt_wake_words, 1)
        self.btn_vad_toggle = QPushButton("VAD: Tắt")
        self.btn_vad_toggle.setProperty("pill", "true")
        self.btn_vad_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_vad_toggle.clicked.connect(self._toggle_vad)
        self.btn_ptt_hold = QPushButton("Giữ F2")
        self.btn_ptt_hold.setProperty("pill", "true")
        self.btn_ptt_hold.setProperty("variant", "ai-tint")
        self.btn_ptt_hold.setCursor(Qt.PointingHandCursor)
        self.btn_ptt_hold.pressed.connect(self.voice.start_ptt)
        self.btn_ptt_hold.released.connect(self.voice.stop_ptt)
        kwl.addWidget(self.btn_vad_toggle)
        kwl.addWidget(self.btn_ptt_hold)
        sl.addWidget(kw_slot)

        sl.addStretch(1)

        stt_foot = make_slot("water")
        sfl = QHBoxLayout(stt_foot)
        sfl.setContentsMargins(12, 9, 12, 9)
        sfl.setSpacing(10)
        btn_quick_rec = QPushButton("Thu thử 3s (Wi-Fi)")
        btn_quick_rec.setProperty("variant", "water")
        btn_quick_rec.setCursor(Qt.PointingHandCursor)
        btn_quick_rec.clicked.connect(self.voice.trigger_quick_voice)
        self.lbl_last_stt = QLabel('✓ "Hôm nay đất có khô không?"')
        self.lbl_last_stt.setStyleSheet("font-size: 11px; font-weight: 700; color: #0369A1;")
        self.lbl_last_stt.setWordWrap(True)
        sfl.addWidget(btn_quick_rec)
        sfl.addWidget(self.lbl_last_stt, 1)
        sl.addWidget(stt_foot)
        left.addWidget(c_stt, 1)

        # Right: Speak / TTS
        c_tts = make_card()
        tl = QVBoxLayout(c_tts)
        tl.setContentsMargins(16, 14, 16, 14)
        tl.setSpacing(10)
        hdr_r, _ = self._card_header(
            "🔊", "CHIỀU NÓI · TỔNG HỢP GIỌNG (TTS) & LOA PHÁT", "● PSRAM Ring Buffer", "water"
        )
        tl.addLayout(hdr_r)

        out_slot = make_slot()
        ol = QVBoxLayout(out_slot)
        ol.setContentsMargins(12, 9, 12, 9)
        ol.setSpacing(6)
        ol.addWidget(QLabel("Đầu ra âm thanh (audio_output)"))
        self.seg_audio_out = SegmentedPillBar(
            (("esp32_spk", "Loa chậu MAX98357A"), ("pc_spk", "Loa Máy tính (PC)"), ("both", "Cả hai")),
            tone="water",
        )
        self.seg_audio_out.selection_changed.connect(self._on_audio_out_changed)
        ol.addWidget(self.seg_audio_out)
        tl.addWidget(out_slot)

        r_weak, self.sw_fallback_pc_spk = self._make_toggle_row(
            "Tự phát qua Loa Máy tính khi Wi-Fi yếu (RSSI < -78 dBm)",
            "Giữ giọng nói mượt khi demo ở nơi sóng Wi-Fi đông người hoặc nhiễu.",
            True,
        )
        tl.addWidget(r_weak)

        spk_row = QHBoxLayout()
        spk_row.setSpacing(8)
        self.stp_psram_ms = StepperSlot("Bộ đệm chống giật PSRAM", 200, 50, 500, 50, lambda v: f"{v} ms")
        self.stp_psram_ms.value_changed.connect(self._on_psram_buf_changed)
        self.stp_spk_vol = StepperSlot("Âm lượng loa chậu", 75, 0, 100, 5, lambda v: f"{v} %")
        self.stp_spk_vol.value_changed.connect(self._on_spk_vol_changed)
        spk_row.addWidget(self.stp_psram_ms, 1)
        spk_row.addWidget(self.stp_spk_vol, 1)
        tl.addLayout(spk_row)

        tts_eng_slot = make_slot()
        tel = QVBoxLayout(tts_eng_slot)
        tel.setContentsMargins(12, 9, 12, 9)
        tel.setSpacing(6)
        tel.addWidget(QLabel("Bộ đọc giọng nói (TTS Engine)"))
        self.seg_tts_eng = SegmentedPillBar(
            (("auto", "Edge TTS + Dự phòng Piper"), ("piper", "Chỉ Piper Offline")),
            tone="ai",
        )
        self.seg_tts_eng.selection_changed.connect(lambda k: setattr(self.config, "tts_engine", k))
        tel.addWidget(self.seg_tts_eng)
        tl.addWidget(tts_eng_slot)

        voice_slot = make_slot()
        vl = QHBoxLayout(voice_slot)
        vl.setContentsMargins(12, 8, 12, 8)
        vl.setSpacing(8)
        vl.addWidget(QLabel("Giọng:"))
        self.cmb_edge_voice = QComboBox()
        self.cmb_edge_voice.addItem("vi-VN-HoaiMyNeural (Nữ)", "vi-VN-HoaiMyNeural")
        self.cmb_edge_voice.addItem("vi-VN-NamMinhNeural (Nam)", "vi-VN-NamMinhNeural")
        self.cmb_edge_voice.currentIndexChanged.connect(
            lambda _i: setattr(self.config, "edge_voice", str(self.cmb_edge_voice.currentData() or "vi-VN-HoaiMyNeural"))
        )
        vl.addWidget(self.cmb_edge_voice, 1)
        self.lbl_voice_prosody = BadgeLabel("Tốc độ +10% · Cao độ +8Hz", "neutral")
        vl.addWidget(self.lbl_voice_prosody)
        tl.addWidget(voice_slot)

        r_lip, self.sw_lip_sync = self._make_toggle_row(
            "Đồng bộ nhịp nhép mắt (LIP 0..100) lên 2× OLED & Island",
            "Cập nhật theo biên độ âm thanh thời gian thực khi cây đang trả lời.",
            True,
        )
        tl.addWidget(r_lip)

        tl.addStretch(1)

        tts_foot = make_slot()
        tfl = QHBoxLayout(tts_foot)
        tfl.setContentsMargins(12, 9, 12, 9)
        tfl.setSpacing(8)
        self.txt_tts_test = QLineEdit("Đất đang ẩm 62% mát rượi luôn Sen ơi!")
        btn_tts_play = QPushButton("Phát thử ra Loa")
        btn_tts_play.setProperty("variant", "water")
        btn_tts_play.setCursor(Qt.PointingHandCursor)
        btn_tts_play.clicked.connect(
            lambda: self.voice.speak(self.txt_tts_test.text(), interrupt=True, force=True)
        )
        btn_tts_stop = QPushButton("Dừng")
        btn_tts_stop.setCursor(Qt.PointingHandCursor)
        btn_tts_stop.clicked.connect(self.voice.stop_speaking)
        tfl.addWidget(self.txt_tts_test, 1)
        tfl.addWidget(btn_tts_play)
        tfl.addWidget(btn_tts_stop)
        tl.addWidget(tts_foot)
        right.addWidget(c_tts, 1)
        return page

    # ------------------------------------------------------------------
    # Tab 3 (04C): Trí tuệ AI & 9Router
    # ------------------------------------------------------------------
    def _build_tab_ai(self) -> QWidget:
        page, left, right = self._make_two_col_page()

        # Left: Hybrid Brain & 9Router Server
        c_ai = make_card()
        al = QVBoxLayout(c_ai)
        al.setContentsMargins(16, 14, 16, 14)
        al.setSpacing(10)
        hdr, self.lbl_router_badge = self._card_header(
            "✨", "BỘ NÃO HYBRID & SERVER 9ROUTER TRÊN PC", "○ Đang kiểm tra...", "neutral"
        )
        al.addLayout(hdr)

        mode_slot = make_slot()
        ml = QVBoxLayout(mode_slot)
        ml.setContentsMargins(12, 9, 12, 9)
        ml.setSpacing(6)
        ml.addWidget(QLabel("Chế độ phản hồi AI"))
        self.seg_ai_mode = SegmentedPillBar(
            (("hybrid", "Hybrid (KW + 9Router)"), ("keyword_only", "Chỉ Keyword"), ("full_ai", "Full AI")),
            tone="ai",
        )
        ml.addWidget(self.seg_ai_mode)
        al.addWidget(mode_slot)

        rtr_slot = make_slot()
        rl = QVBoxLayout(rtr_slot)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.setSpacing(7)
        rh = QHBoxLayout()
        lbl_rt = QLabel("Cấu hình Server 9Router nội bộ")
        lbl_rt.setStyleSheet("font-size: 11.5px; font-weight: 700;")
        self.btn_router_toggle = QPushButton("▶ Bật")
        self.btn_router_toggle.setProperty("pill", "true")
        self.btn_router_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_router_toggle.clicked.connect(self._toggle_router_proc)
        btn_dash = QPushButton("🌐")
        btn_dash.setProperty("pill", "true")
        btn_dash.setToolTip("Mở 9Router Dashboard")
        btn_dash.setCursor(Qt.PointingHandCursor)
        btn_dash.clicked.connect(self._open_router_dashboard)
        btn_ping_rtr = QPushButton("⚡ Test Ping && Quota")
        btn_ping_rtr.setProperty("pill", "true")
        btn_ping_rtr.setProperty("variant", "ai-tint")
        btn_ping_rtr.setCursor(Qt.PointingHandCursor)
        btn_ping_rtr.clicked.connect(self._ping_router)
        rh.addWidget(lbl_rt)
        rh.addStretch(1)
        rh.addWidget(self.btn_router_toggle)
        rh.addWidget(btn_dash)
        rh.addWidget(btn_ping_rtr)
        rl.addLayout(rh)

        rgrid = QGridLayout()
        rgrid.setSpacing(6)
        rgrid.addWidget(QLabel("Endpoint chính / phụ"), 0, 0)
        self.txt_router_eps = QLineEdit()
        rgrid.addWidget(self.txt_router_eps, 0, 1)

        rgrid.addWidget(QLabel("API Key (9Router)"), 1, 0)
        self.txt_router_key = QLineEdit()
        self.txt_router_key.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        self.txt_router_key.setPlaceholderText("sk-9r-••••••••••••••••")
        rgrid.addWidget(self.txt_router_key, 1, 1)

        rgrid.addWidget(QLabel("Xoay vòng Model"), 2, 0)
        self.txt_llm_models = QLineEdit()
        rgrid.addWidget(self.txt_llm_models, 2, 1)
        rl.addLayout(rgrid)

        self.lbl_router_models = QLabel("Trạng thái: Sẵn sàng kiểm tra /v1/models")
        self.lbl_router_models.setProperty("muted", "true")
        self.lbl_router_models.setStyleSheet("font-size: 10.5px;")
        self.lbl_router_models.setWordWrap(True)
        rl.addWidget(self.lbl_router_models)
        al.addWidget(rtr_slot)

        per_slot = make_slot()
        pl = QVBoxLayout(per_slot)
        pl.setContentsMargins(12, 9, 12, 9)
        pl.setSpacing(6)
        pl.addWidget(QLabel("Tính cách nhân vật (Persona)"))
        self.seg_persona = SegmentedPillBar(
            (("Nhõng nhẽo", "Nhõng nhẽo (Tui – Sen)"), ("Điềm tĩnh", "Điềm tĩnh"), ("Hài hước", "Hài hước")),
            tone="ai",
        )
        pl.addWidget(self.seg_persona)
        al.addWidget(per_slot)

        prm_slot = make_slot()
        prml = QVBoxLayout(prm_slot)
        prml.setContentsMargins(12, 8, 12, 8)
        prml.setSpacing(4)
        prml.addWidget(QLabel("System Prompt (Ràng buộc dữ liệu thật)"))
        self.txt_prompt = QPlainTextEdit()
        self.txt_prompt.setFixedHeight(62)
        self.txt_prompt.setStyleSheet("font-size: 11px;")
        prml.addWidget(self.txt_prompt)
        al.addWidget(prm_slot)

        r_pro, self.sw_proactive = self._make_toggle_row(
            "Chủ động bắt chuyện khi khát nước / cạn bình",
            "Tối đa 1 lần / 2 giờ để nhắc nhở tự nhiên mà không gây phiền.",
            True,
        )
        r_quiet, self.sw_night_quiet = self._make_toggle_row(
            "Giờ Im Lặng Ban Đêm (23:00 – 06:30)",
            "Tự động tắt tiếng TTS và tắt đen 2 màn OLED 0mA trong khung giờ ngủ.",
            True,
            accent="warn",
        )
        al.addWidget(r_pro)
        al.addWidget(r_quiet)
        al.addStretch(1)
        left.addWidget(c_ai, 1)

        # Right-top: Offline Keywords (<5ms)
        c_kw = make_card()
        kwl = QVBoxLayout(c_kw)
        kwl.setContentsMargins(16, 14, 16, 14)
        kwl.setSpacing(8)
        kwhdr, _ = self._card_header("⚡", "BỘ TỪ KHÓA LỆNH TỨC THÌ (OFFLINE < 5ms)", "● 0 Token · Không cần mạng", "botanical")
        kwl.addLayout(kwhdr)

        kw_rows = (
            ('"tưới nước", "uống nước", "tưới 1 xung"', "WATER:3", "water"),
            ('"dừng lại", "tắt bơm", "ngừng tưới"', "ESTOP", "danger"),
            ('"đi ngủ", "ngủ đi", "tắt mắt"', "SLEEP", "ai"),
            ('"thức dậy", "dậy đi", "mở mắt"', "WAKE", "botanical"),
            ('"báo cáo", "mấy độ", "độ ẩm bao nhiêu"', "Đọc 5 cảm biến", "neutral"),
        )
        for phrases, cmd_tag, variant in kw_rows:
            row_s = make_slot()
            rsl = QHBoxLayout(row_s)
            rsl.setContentsMargins(12, 7, 12, 7)
            lp = QLabel(phrases)
            lp.setStyleSheet("font-size: 11px; font-weight: 600;")
            rsl.addWidget(lp, 1)
            rsl.addWidget(BadgeLabel(cmd_tag, variant))
            kwl.addWidget(row_s)

        r_kw_prio, self.sw_prioritize_kw = self._make_toggle_row(
            "Ưu tiên bắt lệnh Offline trước khi gọi 9Router",
            "Các lệnh điều khiển phần cứng chạy tức thì <5ms mà không tiêu tốn hạn mức AI.",
            True,
            accent="botanical",
        )
        kwl.addWidget(r_kw_prio)
        right.addWidget(c_kw)

        # Right-bottom: Conversation Memory & Token Monitor
        c_mem = make_card()
        meml = QVBoxLayout(c_mem)
        meml.setContentsMargins(16, 14, 16, 14)
        meml.setSpacing(10)
        mhdr, _ = self._card_header("🕒", "BỘ NHỚ HỘI THOẠI & GIÁM SÁT TOKEN", "● Đang hoạt động", "ai")
        meml.addLayout(mhdr)

        mem_step_row = QHBoxLayout()
        mem_step_row.setSpacing(8)
        self.stp_mem_turns = StepperSlot("Số lượt hội thoại nhớ ngữ cảnh", 6, 2, 20, 1, lambda v: f"{v} lượt")
        self.stp_max_sents = StepperSlot("Giới hạn câu trả lời (cho TTS)", 2, 1, 5, 1, lambda v: f"{v} câu ngắn")
        mem_step_row.addWidget(self.stp_mem_turns, 1)
        mem_step_row.addWidget(self.stp_max_sents, 1)
        meml.addLayout(mem_step_row)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(8)
        k1, self.lbl_ai_total_turns = self._make_mini_kpi("Tổng lượt hôm nay", "0 lượt")
        k2, self.lbl_ai_kw_turns = self._make_mini_kpi("Keyword Offline", "0 (0 tok)", "color: #15803D;")
        k3, self.lbl_ai_llm_turns = self._make_mini_kpi("Gọi 9Router LLM", "0 (~0 tok)", "color: #7C3AED;")
        kpi_row.addWidget(k1, 1)
        kpi_row.addWidget(k2, 1)
        kpi_row.addWidget(k3, 1)
        meml.addLayout(kpi_row)

        mem_foot = QHBoxLayout()
        lbl_ram = QLabel("Ngữ cảnh lưu trong RAM (không làm nặng DB)")
        lbl_ram.setProperty("muted", "true")
        lbl_ram.setStyleSheet("font-size: 10.5px;")
        btn_clear_ram = QPushButton("Xóa ngữ cảnh RAM")
        btn_clear_ram.setProperty("pill", "true")
        btn_clear_ram.setCursor(Qt.PointingHandCursor)
        btn_clear_ram.clicked.connect(self._clear_ai_ram)
        mem_foot.addWidget(lbl_ram, 1)
        mem_foot.addWidget(btn_clear_ram)
        meml.addStretch(1)
        meml.addLayout(mem_foot)
        right.addWidget(c_mem, 1)
        return page

    # ------------------------------------------------------------------
    # Tab 4 (04D): Wi-Fi, OLED & Island
    # ------------------------------------------------------------------
    def _build_tab_wifi_oled(self) -> QWidget:
        page, left, right = self._make_two_col_page()

        # Left-top: Dual-Lane Wi-Fi
        c_wifi = make_card()
        wl = QVBoxLayout(c_wifi)
        wl.setContentsMargins(16, 14, 16, 14)
        wl.setSpacing(10)
        whdr, self.lbl_wifi_badge = self._card_header(
            "📶", "WI-FI SONG KÊNH (MQTT + WS AUDIO)", "● Hotspot · -54 dBm", "botanical"
        )
        wl.addLayout(whdr)

        mode_slot = make_slot()
        ml = QVBoxLayout(mode_slot)
        ml.setContentsMargins(12, 9, 12, 9)
        ml.setSpacing(6)
        ml.addWidget(QLabel("Kênh giao tiếp chính với chậu cây"))
        self.seg_conn_mode = SegmentedPillBar(
            (("WIFI_TCP", "Wi-Fi Song Kênh"), ("USB_SERIAL", "Cáp USB Serial"), ("SIMULATOR", "Giả lập")),
            tone="water",
        )
        ml.addWidget(self.seg_conn_mode)
        wl.addWidget(mode_slot)

        lanes = QHBoxLayout()
        lanes.setSpacing(8)
        lane1 = make_slot("botanical")
        l1 = QVBoxLayout(lane1)
        l1.setContentsMargins(12, 9, 12, 9)
        l1.setSpacing(3)
        lt1 = QLabel("Làn 1 · Cảm biến & Lệnh")
        lt1.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #15803D;")
        self.lbl_lane1 = QLabel("TCP :9000 / MQTT :1883")
        self.lbl_lane1.setProperty("mono", "true")
        self.lbl_lane1.setStyleSheet("font-size: 11.5px; font-weight: 800;")
        ls1 = QLabel("Chu kỳ 1.0s · Lưu SQLite DB")
        ls1.setProperty("muted", "true")
        ls1.setStyleSheet("font-size: 10px;")
        l1.addWidget(lt1)
        l1.addWidget(self.lbl_lane1)
        l1.addWidget(ls1)

        lane2 = make_slot("water")
        l2 = QVBoxLayout(lane2)
        l2.setContentsMargins(12, 9, 12, 9)
        l2.setSpacing(3)
        lt2 = QLabel("Làn 2 · Giọng nói Mic/Loa")
        lt2.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #0369A1;")
        self.lbl_lane2 = QLabel("WS :8765 (PCM Binary)")
        self.lbl_lane2.setProperty("mono", "true")
        self.lbl_lane2.setStyleSheet("font-size: 11.5px; font-weight: 800;")
        ls2 = QLabel("RAM ↔ RAM · Không qua DB")
        ls2.setProperty("muted", "true")
        ls2.setStyleSheet("font-size: 10px;")
        l2.addWidget(lt2)
        l2.addWidget(self.lbl_lane2)
        l2.addWidget(ls2)
        lanes.addWidget(lane1, 1)
        lanes.addWidget(lane2, 1)
        wl.addLayout(lanes)

        ip_slot = make_slot()
        ipl = QHBoxLayout(ip_slot)
        ipl.setContentsMargins(12, 8, 12, 8)
        self.lbl_net_addr = QLabel("Chậu: 192.168.1.48  ·  PC: aplant-pc.local")
        self.lbl_net_addr.setProperty("mono", "true")
        self.lbl_net_addr.setStyleSheet("font-size: 11px; font-weight: 700;")
        self.btn_ping_esp = QPushButton("⚡ Ping")
        self.btn_ping_esp.setProperty("pill", "true")
        self.btn_ping_esp.setProperty("variant", "water-tint")
        self.btn_ping_esp.setCursor(Qt.PointingHandCursor)
        self.btn_ping_esp.clicked.connect(self._ping_esp32)
        ipl.addWidget(self.lbl_net_addr, 1)
        ipl.addWidget(self.btn_ping_esp)
        wl.addWidget(ip_slot)

        r_mdns, self.sw_mdns = self._make_toggle_row(
            "Tự tìm IP Máy tính qua mDNS / UDP Discovery",
            "Không fix cứng IP trong firmware; đổi mạng Wi-Fi vẫn tự bắt tay đúng Laptop.",
            True,
        )
        wl.addWidget(r_mdns)
        left.addWidget(c_wifi)

        # Left-bottom: Demo NVS Wi-Fi & Backup USB
        c_nvs = make_card()
        nl = QVBoxLayout(c_nvs)
        nl.setContentsMargins(16, 14, 16, 14)
        nl.setSpacing(10)
        nhdr, _ = self._card_header("📲", "ĐỔI MẠNG KHI DEMO & CỔNG USB DỰ PHÒNG", "Cắm USB 5s", "water")
        nl.addLayout(nhdr)

        nvs_slot = make_slot()
        nvl = QVBoxLayout(nvs_slot)
        nvl.setContentsMargins(12, 9, 12, 9)
        nvl.setSpacing(7)
        nvl.addWidget(QLabel("Nạp nhanh SSID / Mật khẩu Hotspot 4G vào Flash NVS (không cần build lại)"))
        nvs_row = QHBoxLayout()
        nvs_row.setSpacing(6)
        self.txt_wifi_ssid = QLineEdit()
        self.txt_wifi_ssid.setPlaceholderText("SSID Wi-Fi 2.4GHz")
        self.txt_wifi_pass = QLineEdit()
        self.txt_wifi_pass.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        self.txt_wifi_pass.setPlaceholderText("Mật khẩu (nếu có)")
        btn_nvs = QPushButton("Ghi vào NVS")
        btn_nvs.setProperty("variant", "water")
        btn_nvs.setCursor(Qt.PointingHandCursor)
        btn_nvs.clicked.connect(self._push_wifi_nvs)
        nvs_row.addWidget(self.txt_wifi_ssid, 3)
        nvs_row.addWidget(self.txt_wifi_pass, 2)
        nvs_row.addWidget(btn_nvs)
        nvl.addLayout(nvs_row)
        nl.addWidget(nvs_slot)

        com_slot = make_slot()
        cml = QHBoxLayout(com_slot)
        cml.setContentsMargins(12, 8, 12, 8)
        cml.setSpacing(8)
        cml.addWidget(QLabel("USB Dự phòng:"))
        self.cmb_com = QComboBox()
        cml.addWidget(self.cmb_com, 1)
        btn_scan_com = QPushButton("Quét COM")
        btn_scan_com.setProperty("pill", "true")
        btn_scan_com.setCursor(Qt.PointingHandCursor)
        btn_scan_com.clicked.connect(self._refresh_com_ports)
        cml.addWidget(btn_scan_com)
        nl.addWidget(com_slot)

        r_fail, self.sw_usb_failover = self._make_toggle_row(
            "Tự chuyển sang cáp USB nếu mất sóng Wi-Fi > 10s",
            "Đảm bảo phiên chấm bài không bị gián đoạn khi mạng Wi-Fi hội trường chập chờn.",
            True,
        )
        nl.addWidget(r_fail)
        nl.addStretch(1)
        left.addWidget(c_nvs, 1)

        # Right-top: Dual OLED Studio
        c_oled = make_card()
        ol = QVBoxLayout(c_oled)
        ol.setContentsMargins(16, 14, 16, 14)
        ol.setSpacing(10)
        ohdr, self.lbl_oled_badge = self._card_header("👁️", "STUDIO MÀN MẮT ĐÔI 2× OLED SSD1309", "● aura / normal", "ai")
        b_studio = QPushButton("🎨 Màu && CSS")
        b_studio.setProperty("pill", "true")
        b_studio.setProperty("variant", "ai-tint")
        b_studio.setCursor(Qt.PointingHandCursor)
        b_studio.clicked.connect(self.open_eye_studio_requested.emit)
        ohdr.addWidget(b_studio)
        ol.addLayout(ohdr)

        self.oled_preview = DualOledWidget()
        self.oled_preview.setMinimumHeight(148)
        self.oled_preview.setMaximumHeight(156)
        ol.addWidget(self.oled_preview)

        sty_slot = make_slot()
        stl = QVBoxLayout(sty_slot)
        stl.setContentsMargins(12, 8, 12, 8)
        stl.setSpacing(6)
        stl.addWidget(QLabel("Chọn nhân vật đồng bộ (2× OLED + Island)"))
        self.seg_oled_style = SegmentedPillBar(
            (("aura", "Aura"), ("bot", "Bot"), ("cat", "Neko"), ("owl", "Owl"), ("fox", "Fox"), ("unicorn", "Unicorn")),
            tone="ai",
        )
        self.seg_oled_style.selection_changed.connect(self._on_oled_style_changed)
        stl.addWidget(self.seg_oled_style)
        ol.addWidget(sty_slot)

        oled_step_row = QHBoxLayout()
        oled_step_row.setSpacing(8)
        self.stp_oled_bright = StepperSlot("Độ sáng OLED", 85, 10, 100, 5, lambda v: f"{v} %")
        self.stp_oled_bright.value_changed.connect(self._on_oled_bright_changed)

        rot_slot = make_slot()
        rotl = QVBoxLayout(rot_slot)
        rotl.setContentsMargins(12, 8, 12, 8)
        rotl.setSpacing(6)
        lbl_rt = QLabel("Xoay màn Trái / Phải")
        lbl_rt.setProperty("secondary", "true")
        lbl_rt.setStyleSheet("font-size: 11px; font-weight: 600;")
        rotl.addWidget(lbl_rt)
        rot_row = QHBoxLayout()
        btn_rot_prev = QPushButton("−")
        btn_rot_prev.setProperty("stepper", "true")
        btn_rot_prev.setCursor(Qt.PointingHandCursor)
        btn_rot_prev.clicked.connect(lambda: self._cycle_oled_rot(-1))
        self.lbl_oled_rot = QLabel("90° / 270°")
        self.lbl_oled_rot.setProperty("mono", "true")
        self.lbl_oled_rot.setAlignment(Qt.AlignCenter)
        self.lbl_oled_rot.setStyleSheet("font-size: 12px; font-weight: 700;")
        btn_rot_next = QPushButton("+")
        btn_rot_next.setProperty("stepper", "true")
        btn_rot_next.setCursor(Qt.PointingHandCursor)
        btn_rot_next.clicked.connect(lambda: self._cycle_oled_rot(1))
        rot_row.addWidget(btn_rot_prev)
        rot_row.addWidget(self.lbl_oled_rot, 1)
        rot_row.addWidget(btn_rot_next)
        rotl.addLayout(rot_row)

        oled_step_row.addWidget(self.stp_oled_bright, 1)
        oled_step_row.addWidget(rot_slot, 1)
        ol.addLayout(oled_step_row)

        oled_btns = QHBoxLayout()
        oled_btns.setSpacing(6)
        b_test_lr = QPushButton("Test khung L/R")
        b_test_lr.setCursor(Qt.PointingHandCursor)
        b_test_lr.clicked.connect(lambda: self._set_oled_mode("TEST"))
        b_inv = QPushButton("Đảo màu")
        b_inv.setCursor(Qt.PointingHandCursor)
        b_inv.clicked.connect(self._toggle_oled_invert)
        self.btn_oled_anim = QPushButton("Tự sống: Bật")
        self.btn_oled_anim.setProperty("variant", "botanical-tint")
        self.btn_oled_anim.setCursor(Qt.PointingHandCursor)
        self.btn_oled_anim.clicked.connect(self._toggle_oled_anim)
        b_off = QPushButton("Tắt đen")
        b_off.setProperty("variant", "danger-tint")
        b_off.setCursor(Qt.PointingHandCursor)
        b_off.clicked.connect(lambda: self._set_oled_mode("CLEAR"))
        for b in (b_test_lr, b_inv, self.btn_oled_anim, b_off):
            b.setMinimumWidth(0)
            oled_btns.addWidget(b, 1)
        ol.addLayout(oled_btns)
        right.addWidget(c_oled)

        # Right-bottom: Island Tri-Sync & Sleep Schedule
        c_isl = make_card()
        il = QVBoxLayout(c_isl)
        il.setContentsMargins(16, 14, 16, 14)
        il.setSpacing(10)
        ihdr, self.lbl_island_badge = self._card_header("🔗", "CẦU NỐI ISLAND TRI-SYNC & LỊCH NGỦ MẮT", "○ Chờ Island", "ai")
        il.addLayout(ihdr)

        r_isl, self.sw_island_sync = self._make_toggle_row(
            f"Đồng bộ Mắt & Cảm xúc 1:1 sang Island (ws://127.0.0.1:{self.config.island_bridge_port})",
            "Tự ẩn khung mắt lặp lại trên Trang chủ A.Plant và hiển thị đôi mắt trên tai thỏ Island.",
            False,
            accent="ai",
        )
        self.sw_island_sync.toggled.connect(self._on_island_switch_toggled)
        r_slp, self.sw_auto_sleep = self._make_toggle_row(
            "Tự tắt mắt ngủ khi phòng tối (< 10 lux) hoặc đến 23:00",
            "2× OLED về 0 mA và tai thỏ Island khép mắt; chạm/gõ chậu MPU-6050 để đánh thức.",
            True,
        )
        self.sw_auto_sleep.toggled.connect(self._on_auto_sleep_toggled)
        il.addWidget(r_isl)
        il.addWidget(r_slp)
        il.addStretch(1)
        right.addWidget(c_isl, 1)
        return page

    # ------------------------------------------------------------------
    # Tab 5 (04E / 04F): Cảm biến & Hệ thống
    # ------------------------------------------------------------------
    def _build_tab_sensors_sys(self) -> QWidget:
        page, left, right = self._make_two_col_page()

        # Left-top: 6 Hardware Sensors Health (04E <-> 04F)
        self.card_sensors = make_card()
        sl = QVBoxLayout(self.card_sensors)
        sl.setContentsMargins(16, 14, 16, 14)
        sl.setSpacing(8)
        shdr, self.lbl_sensors_badge = self._card_header(
            "📈", "TRẠNG THÁI 6 CẢM BIẾN PHẦN CỨNG", "● 6/6 Ổn định", "botanical"
        )
        sl.addLayout(shdr)

        lbl_sdesc = QLabel("Đánh giá tự động theo nhịp gửi & độ mượt dữ liệu (lọc bỏ bật đèn và lúc tưới).")
        lbl_sdesc.setProperty("muted", "true")
        lbl_sdesc.setStyleSheet("font-size: 10.5px;")
        sl.addWidget(lbl_sdesc)

        sensor_defs = (
            ("soil", "Độ ẩm đất", "Cảm biến điện dung v1.0 · ADC1 GPIO 3"),
            ("temp", "Nhiệt độ & Ẩm không khí", "AHT20 (0x38) · I2C1 GPIO 1 (SDA) / GPIO 2 (SCL)"),
            ("lux", "Cường độ ánh sáng", "BH1750 (0x23) · I2C1 GPIO 1 (SDA) / GPIO 2 (SCL)"),
            ("press", "Áp suất khí quyển", "BMP280 (0x76) · I2C1 GPIO 1 (SDA) / GPIO 2 (SCL)"),
            ("mpu", "Gia tốc & Nghiêng chậu", "MPU-6050 (0x68) · I2C0 GPIO 11 / 12 · INT GPIO 10"),
            ("tank", "Mực nước bình chứa", "XKC-Y25-NPN · Digital GPIO 7"),
        )
        self._sensor_rows: Dict[str, Tuple[QFrame, QLabel, BadgeLabel]] = {}
        for skey, sname, sbus in sensor_defs:
            row_f = make_slot()
            rl = QHBoxLayout(row_f)
            rl.setContentsMargins(12, 7, 12, 7)
            rl.setSpacing(8)
            dot = QLabel("●")
            dot.setFixedWidth(12)
            dot.setStyleSheet("color: #15803D; font-size: 10px;")
            tcol = QVBoxLayout()
            tcol.setSpacing(1)
            ln = QLabel(sname)
            ln.setStyleSheet("font-size: 11.5px; font-weight: 700;")
            lb = QLabel(sbus)
            lb.setProperty("mono", "true")
            lb.setProperty("muted", "true")
            lb.setStyleSheet("font-size: 10px;")
            tcol.addWidget(ln)
            tcol.addWidget(lb)
            b_stat = BadgeLabel("Ổn định", "botanical")
            rl.addWidget(dot)
            rl.addLayout(tcol, 1)
            rl.addWidget(b_stat)
            sl.addWidget(row_f)
            self._sensor_rows[skey] = (row_f, dot, b_stat)

        self.sensor_footer_slot = make_slot("botanical")
        sfl = QHBoxLayout(self.sensor_footer_slot)
        sfl.setContentsMargins(12, 8, 12, 8)
        sfl.setSpacing(6)
        self.lbl_sensor_lock = QLabel("✓ Tự khóa bơm nếu Đất / Bình báo Đỏ")
        self.lbl_sensor_lock.setStyleSheet("font-size: 11px; font-weight: 700; color: #15803D;")
        btn_reset_samples = QPushButton("Đặt lại mẫu")
        btn_reset_samples.setProperty("pill", "true")
        btn_reset_samples.setCursor(Qt.PointingHandCursor)
        btn_reset_samples.clicked.connect(self._reset_sensor_samples)
        btn_json = QPushButton(">_ Console JSON")
        btn_json.setProperty("pill", "true")
        btn_json.setProperty("variant", "water-tint")
        btn_json.setCursor(Qt.PointingHandCursor)
        btn_json.clicked.connect(self._open_json_console)
        sfl.addWidget(self.lbl_sensor_lock, 1)
        sfl.addWidget(btn_reset_samples)
        sfl.addWidget(btn_json)
        sl.addWidget(self.sensor_footer_slot)
        left.addWidget(self.card_sensors)

        # Left-bottom: Firmware OTA / USB
        c_fw = make_card()
        fwl = QVBoxLayout(c_fw)
        fwl.setContentsMargins(16, 14, 16, 14)
        fwl.setSpacing(10)
        fwhdr, _ = self._card_header(
            "🧩", "CẬP NHẬT FIRMWARE ESP32-S3 (.BIN)", f"FW: {self.config.firmware_version}", "water"
        )
        fwl.addLayout(fwhdr)

        fw_top = QHBoxLayout()
        fw_top.setSpacing(8)
        fw_mode_slot = make_slot()
        fml = QVBoxLayout(fw_mode_slot)
        fml.setContentsMargins(10, 8, 10, 8)
        fml.setSpacing(6)
        fml.addWidget(QLabel("Phương thức nạp"))
        self.seg_fw_mode = SegmentedPillBar(
            (("WIFI_OTA", "Wi-Fi OTA"), ("USB_OTG", "Cáp USB OTG")),
            tone="water",
        )
        fml.addWidget(self.seg_fw_mode)

        fw_file_slot = make_slot()
        ffl = QVBoxLayout(fw_file_slot)
        ffl.setContentsMargins(10, 8, 10, 8)
        ffl.setSpacing(6)
        ffl.addWidget(QLabel("Tệp Firmware (.bin)"))
        ff_row = QHBoxLayout()
        self.lbl_fw_file = QLabel("aplant_v2.2_s3.bin")
        self.lbl_fw_file.setProperty("mono", "true")
        self.lbl_fw_file.setStyleSheet("font-size: 11px; font-weight: 700;")
        btn_pick_bin = QPushButton("Chọn .bin")
        btn_pick_bin.setProperty("pill", "true")
        btn_pick_bin.setCursor(Qt.PointingHandCursor)
        btn_pick_bin.clicked.connect(self._pick_bin)
        ff_row.addWidget(self.lbl_fw_file, 1)
        ff_row.addWidget(btn_pick_bin)
        ffl.addLayout(ff_row)

        fw_top.addWidget(fw_mode_slot, 1)
        fw_top.addWidget(fw_file_slot, 1)
        fwl.addLayout(fw_top)

        self.prog_fw = QProgressBar()
        self.prog_fw.setRange(0, 100)
        self.prog_fw.setValue(0)
        self.prog_fw.setTextVisible(False)
        fwl.addWidget(self.prog_fw)

        fw_foot = QHBoxLayout()
        self.lbl_fw_status = QLabel("✓ Tự ngắt bơm (GPIO47) & tắt loa khi nạp · 0%")
        self.lbl_fw_status.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #15803D;")
        btn_flash = QPushButton("⚡ Nạp Firmware")
        btn_flash.setProperty("variant", "water")
        btn_flash.setCursor(Qt.PointingHandCursor)
        btn_flash.clicked.connect(self._flash_bin)
        fw_foot.addWidget(self.lbl_fw_status, 1)
        fw_foot.addWidget(btn_flash)
        fwl.addLayout(fw_foot)
        fwl.addStretch(1)
        left.addWidget(c_fw, 1)

        # Right-top: SQLite & Sync History
        c_db = make_card()
        dl = QVBoxLayout(c_db)
        dl.setContentsMargins(16, 14, 16, 14)
        dl.setSpacing(10)
        dhdr, self.lbl_db_badge = self._card_header(
            "🗄️", "KHO DỮ LIỆU SQLITE & ĐỒNG BỘ LỊCH SỬ", "plant_history.db · 0.00 MB", "water"
        )
        dl.addLayout(dhdr)

        db_kpis = QHBoxLayout()
        db_kpis.setSpacing(8)
        dk1, self.lbl_db_samples = self._make_mini_kpi("Mẫu cảm biến", "0 bản ghi")
        dk2, self.lbl_db_events = self._make_mini_kpi("Nhật ký tưới & AI", "0 sự kiện", "color: #0369A1;")
        dk3, self.lbl_db_backlog = self._make_mini_kpi("Đệm chưa đồng bộ", "0 gói tồn", "color: #15803D;")
        db_kpis.addWidget(dk1, 1)
        db_kpis.addWidget(dk2, 1)
        db_kpis.addWidget(dk3, 1)
        dl.addLayout(db_kpis)

        db_step_row = QHBoxLayout()
        db_step_row.setSpacing(8)
        self.stp_retention = StepperSlot("Lưu chi tiết tối đa", 30, 7, 365, 7, lambda v: f"{v} ngày")
        self.stp_poll_sec = StepperSlot("Chu kỳ ghi Telemetry", 5, 1, 60, 1, lambda v: f"{v} giây")
        db_step_row.addWidget(self.stp_retention, 1)
        db_step_row.addWidget(self.stp_poll_sec, 1)
        dl.addLayout(db_step_row)

        r_bl, self.sw_backlog_sync = self._make_toggle_row(
            "Tự động tải bù gói đệm (Backlog) khi có Wi-Fi lại",
            "Đồng bộ đủ các bản ghi lúc mất mạng mà không tạo dòng trùng lặp.",
            True,
        )
        dl.addWidget(r_bl)

        db_btns = QHBoxLayout()
        db_btns.setSpacing(8)
        btn_exp_data = QPushButton("Xuất CSV / JSON")
        btn_exp_data.setProperty("variant", "water-tint")
        btn_exp_data.setCursor(Qt.PointingHandCursor)
        btn_exp_data.clicked.connect(self._export_db_data)
        btn_vacuum = QPushButton("Nén && Dọn DB cũ (VACUUM)")
        btn_vacuum.setCursor(Qt.PointingHandCursor)
        btn_vacuum.clicked.connect(self._vacuum_db)
        db_btns.addWidget(btn_exp_data, 1)
        db_btns.addWidget(btn_vacuum, 1)
        dl.addLayout(db_btns)
        right.addWidget(c_db)

        # Right-bottom: Backup Config & Desktop App
        c_bk = make_card()
        bl = QVBoxLayout(c_bk)
        bl.setContentsMargins(16, 14, 16, 14)
        bl.setSpacing(10)
        bhdr, _ = self._card_header("💾", "SAO LƯU CẤU HÌNH & ỨNG DỤNG MÁY TÍNH", "● Auto-Save JSON", "botanical")
        bl.addLayout(bhdr)

        cfg_btns = QHBoxLayout()
        cfg_btns.setSpacing(8)
        btn_exp_cfg = QPushButton("Xuất settings.json")
        btn_exp_cfg.setCursor(Qt.PointingHandCursor)
        btn_exp_cfg.clicked.connect(self._export_settings_json)
        btn_imp_cfg = QPushButton("Nhập settings.json")
        btn_imp_cfg.setCursor(Qt.PointingHandCursor)
        btn_imp_cfg.clicked.connect(self._import_settings_json)
        cfg_btns.addWidget(btn_exp_cfg, 1)
        cfg_btns.addWidget(btn_imp_cfg, 1)
        bl.addLayout(cfg_btns)

        thm_slot = make_slot()
        thl = QVBoxLayout(thm_slot)
        thl.setContentsMargins(12, 9, 12, 9)
        thl.setSpacing(6)
        thl.addWidget(QLabel("Giao diện ứng dụng Desktop"))
        self.seg_theme_pref = SegmentedPillBar(
            (("light", "Sáng (Botanical)"), ("dark", "Tối (Nordic)"), ("system", "Theo Windows")),
            tone="botanical",
        )
        self.seg_theme_pref.selection_changed.connect(self._on_theme_pref_selected)
        thl.addWidget(self.seg_theme_pref)
        bl.addWidget(thm_slot)

        r_proto, self.sw_sync_proto = self._make_toggle_row(
            "Đồng bộ ngược cấu hình sang prototype/config.json",
            "Giữ chung cấu hình 9Router & Giọng nói giữa bản Desktop và Prototype.",
            True,
        )
        r_tray, self.sw_tray = self._make_toggle_row(
            "Thu xuống khay hệ thống (System Tray) khi đóng cửa sổ",
            "Tiếp tục giữ kết nối MQTT, cầu nối Island và server giọng nói chạy nền.",
            True,
        )
        bl.addWidget(r_proto)
        bl.addWidget(r_tray)

        sys_btns = QHBoxLayout()
        sys_btns.setSpacing(8)
        btn_reboot = QPushButton("↻ Khởi động lại chậu")
        btn_reboot.setCursor(Qt.PointingHandCursor)
        btn_reboot.clicked.connect(self._reboot_esp32)
        btn_nvs_wipe = QPushButton("⚠ Xóa NVS về gốc")
        btn_nvs_wipe.setProperty("variant", "danger-tint")
        btn_nvs_wipe.setCursor(Qt.PointingHandCursor)
        btn_nvs_wipe.clicked.connect(self._wipe_nvs)
        sys_btns.addWidget(btn_reboot, 1)
        sys_btns.addWidget(btn_nvs_wipe, 1)
        bl.addStretch(1)
        bl.addLayout(sys_btns)
        right.addWidget(c_bk, 1)
        return page

    # ------------------------------------------------------------------
    # Signal Wiring & Config Binding
    # ------------------------------------------------------------------
    def _wire_live_signals(self) -> None:
        self.voice.listening_changed.connect(self._on_vad_listening_changed)
        self.voice.mic_level_changed.connect(self._on_mic_level)
        self.voice.transcript_ready.connect(self._on_voice_transcript)
        self.router.status_changed.connect(self._on_router_status)
        self.router.models_checked.connect(self._on_router_models)
        self.bridge.client_connection_changed.connect(self._on_island_client_changed)

    def _load_from_config(self) -> None:
        c = self.config
        # Tab 1
        self.sl_thresh.blockSignals(True)
        self.sl_thresh.setValue(max(10, min(80, int(c.threshold_pct))))
        self.sl_thresh.blockSignals(False)
        self.lbl_thresh_badge.setText(f"{c.threshold_pct}%")
        self.lbl_overwater_badge.setText(f"> {c.overwater_lock_pct}%")
        self.lbl_max_cycles_badge.setText(f"{c.max_cycles} xung (Khóa lỗi)")
        self.stp_pulse.set_value(c.pulse_sec)
        self.stp_pwm.set_value(c.pump_pwm_pct)
        self.stp_soak.set_value(c.soak_sec)
        self.stp_cooldown.set_value(c.cooldown_min)
        self.sw_lock_empty.setChecked(c.lock_empty_tank)
        self.sw_lock_night.setChecked(c.lock_night_pump)
        self.stp_wake_sens.set_value(c.wake_sensitivity)
        self.stp_tilt_lock.set_value(c.tilt_lock_deg)

        # Tab 2
        self.seg_mic_src.set_selected(c.audio_input)
        self.sl_mic_gain.blockSignals(True)
        self.sl_mic_gain.setValue(max(10, min(80, int(round(c.voice_mic_gain * 10)))))
        self.sl_mic_gain.blockSignals(False)
        self.lbl_mic_gain_info.setText(f"Khuếch đại Mic Gain: {c.voice_mic_gain:.1f}×  ·  Mức thu: -32 dBFS")
        self.lbl_vad_thresh.setText(f"Ngưỡng VAD: {c.voice_vad_threshold:.3f}")
        self.sw_half_duplex.setChecked(c.half_duplex_echo_guard)
        self.seg_stt_eng.set_selected(c.stt_engine)
        self.stp_silence_sec.set_value(c.voice_silence_sec)
        self.stp_session_sec.set_value(c.voice_session_timeout_sec)
        self.txt_wake_words.setText(c.wake_words_text)
        self.seg_audio_out.set_selected(c.audio_output)
        self.sw_fallback_pc_spk.setChecked(c.fallback_pc_spk_weak_wifi)
        self.stp_psram_ms.set_value(c.psram_buffer_ms)
        self.stp_spk_vol.set_value(c.speaker_vol)
        self.seg_tts_eng.set_selected("piper" if c.tts_engine == "piper" else "auto")
        idx_v = self.cmb_edge_voice.findData(c.edge_voice)
        self.cmb_edge_voice.setCurrentIndex(max(0, idx_v))
        self.lbl_voice_prosody.setText(f"Tốc độ {c.edge_rate} · Cao độ {c.edge_pitch}")
        self.sw_lip_sync.setChecked(c.lip_sync_enabled)
        self._on_vad_listening_changed(self.voice.is_listening)

        # Tab 3
        self.seg_ai_mode.set_selected(c.ai_mode)
        self.txt_router_eps.setText(", ".join(c.router_endpoints))
        self.txt_router_key.setText(c.router_api_key)
        self.txt_llm_models.setText(", ".join(c.llm_models))
        self.seg_persona.set_selected(c.ai_persona)
        self.txt_prompt.setPlainText(c.plant_persona)
        self.sw_proactive.setChecked(c.proactive_chat)
        self.sw_night_quiet.setChecked(c.night_quiet_mode)
        self.sw_prioritize_kw.setChecked(c.prioritize_offline_kw)
        self.stp_mem_turns.set_value(c.ai_memory_turns)
        self.stp_max_sents.set_value(c.ai_max_sentences)
        self._on_router_status(self.router.is_running, self.router.active_port, self.router.status_text)
        self._refresh_ai_stats()

        # Tab 4
        self.seg_conn_mode.set_selected(c.conn_mode)
        self.lbl_lane1.setText(f"TCP :{c.tcp_port} / MQTT :{c.mqtt_port}")
        self.lbl_lane2.setText(f"WS :{c.ws_audio_port} (PCM Binary)")
        self.lbl_net_addr.setText(f"Chậu: {c.esp32_ip}  ·  PC: {c.pc_hostname}")
        self.sw_mdns.setChecked(c.mdns_discovery)
        self.txt_wifi_ssid.setText(c.wifi_ssid)
        self.txt_wifi_pass.setText(c.wifi_pass)
        self._refresh_com_ports()
        self.sw_usb_failover.setChecked(c.usb_failover_10s)
        self.seg_oled_style.set_selected(c.oled_style)
        self.stp_oled_bright.set_value(c.oled_brightness)
        self.lbl_oled_rot.setText(f"{c.oled_rot_l}° / {c.oled_rot_r}°")
        self.oled_preview.animated = c.oled_animate
        self.btn_oled_anim.setText(f"Tự sống: {'Bật' if c.oled_animate else 'Tắt'}")
        self.sw_island_sync.blockSignals(True)
        self.sw_island_sync.setChecked(c.island_sync_enabled)
        self.sw_island_sync.blockSignals(False)
        self.sw_auto_sleep.blockSignals(True)
        self.sw_auto_sleep.setChecked(c.auto_sleep_dark)
        self.sw_auto_sleep.blockSignals(False)
        self._on_island_client_changed(self.bridge.is_client_connected)

        # Tab 5
        self.seg_fw_mode.set_selected(c.firmware_flash_mode)
        if c.firmware_bin_path:
            self.lbl_fw_file.setText(Path(c.firmware_bin_path).name)
        self.stp_retention.set_value(c.db_retention_days)
        self.stp_poll_sec.set_value(c.poll_interval_sec)
        self.sw_backlog_sync.setChecked(c.backlog_auto_sync)
        self.seg_theme_pref.set_selected(c.theme_pref or c.theme)
        self.sw_sync_proto.setChecked(c.sync_prototype_config)
        self.sw_tray.setChecked(c.minimize_to_tray)
        self._refresh_db_stats()

    # ------------------------------------------------------------------
    # Public API called by MainWindow
    # ------------------------------------------------------------------
    def set_sub_tab(self, index: int) -> None:
        idx = max(0, min(self.tab_stack.count() - 1, int(index)))
        self.tab_stack.setCurrentIndex(idx)
        for i, btn in enumerate(self._sub_tabs):
            btn.set_active(i == idx)
        if idx == 2:
            self._refresh_ai_stats()
        elif idx == 4:
            self._refresh_db_stats()

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        for btn in self._sub_tabs:
            btn.set_theme(mode)
        for sw in self._toggles:
            sw.set_theme(mode)
        self.mic_seg_bar.set_theme(mode)
        self.oled_preview.set_theme(mode)
        expected = self.config.theme_pref if self.config.theme_pref == "system" else mode
        self.seg_theme_pref.set_selected(expected)

    def sync_external_state(self, threshold_pct: Optional[int] = None, island_sync: Optional[bool] = None) -> None:
        """Keep controls in sync when changed from HomePage or SmartTopBar."""
        if threshold_pct is not None:
            v = max(10, min(80, int(threshold_pct)))
            self.sl_thresh.blockSignals(True)
            self.sl_thresh.setValue(v)
            self.sl_thresh.blockSignals(False)
            self.lbl_thresh_badge.setText(f"{v}%")
        if island_sync is not None:
            self.sw_island_sync.blockSignals(True)
            self.sw_island_sync.setChecked(bool(island_sync))
            self.sw_island_sync.blockSignals(False)
            self._on_island_client_changed(self.bridge.is_client_connected)

    def update_state(self, s: TelemetryState, visual: Optional[ResolvedEyeVisual] = None) -> None:
        self._last_state = s
        if visual is not None:
            self._last_visual = visual

        # Tab 1 live soil & MPU
        self.lbl_soil_live.setText(f"{s.soil_mv} mV  ·  ADC {s.soil_adc}  →  {s.soil_pct:.1f}%")
        self.prog_soil_live.setValue(max(0, min(100, int(round(s.soil_pct)))))
        self.lbl_soil_dry_hint.setText(f"Khô {s.soil_dry_mv} mV")
        self.lbl_soil_wet_hint.setText(f"Ướt {s.soil_wet_mv} mV")
        self.lbl_dry_bound.setText(f"ADC {s.soil_dry_adc} ({s.soil_dry_mv} mV)")
        self.lbl_wet_bound.setText(f"ADC {s.soil_wet_adc} ({s.soil_wet_mv} mV)")
        delta = abs(int(s.soil_dry_adc) - int(s.soil_wet_adc))
        if delta > 100:
            self.lbl_soil_delta.setText(f"✓ Độ phân giải hợp lệ Δ = {delta} ADC (> 100)")
            self.lbl_soil_delta.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #15803D;")
        else:
            self.lbl_soil_delta.setText(f"⚠ Độ phân giải thấp Δ = {delta} ADC (cần > 100)")
            self.lbl_soil_delta.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #DC2626;")

        self.lbl_mpu_pose.setText(f"Roll {s.roll:+.1f}°  ·  Pitch {s.pitch:+.1f}°")
        if s.pose_state in ("TIPPED_VERTICAL", "UPSIDE_DOWN"):
            self.lbl_mpu_badge.set_variant("danger", f"⚠ {s.tilt_label}")
        else:
            self.lbl_mpu_badge.set_variant("botanical", "● Đã cân bằng")

        # Tab 4 live Wi-Fi & Dual OLED preview
        self.lbl_wifi_badge.set_variant("botanical", f"● {self.config.wifi_ssid} · {s.rssi} dBm")
        self._apply_oled_preview_live()

        # Tab 5 live sensor health (04E / 04F)
        self._evaluate_sensor_health(s)
        self.lbl_db_backlog.setText(f"{s.backlog_count} gói tồn")

    # ------------------------------------------------------------------
    # Interactive Slots
    # ------------------------------------------------------------------
    def _on_thresh_changed(self, val: int) -> None:
        self.lbl_thresh_badge.setText(f"{val}%")
        self.config.threshold_pct = int(val)
        self.hw.set_threshold(val)

    def _cal_soil(self, kind: str) -> None:
        self.hw.calibrate_soil(kind)
        self.update_state(self.hw.state, visual=self._last_visual)
        self.lbl_nvs_sync_status.setText("● Bộ nhớ NVS ESP32: ✓ Đã chốt mốc")
        QMessageBox.information(
            self,
            "Hiệu chuẩn thành công",
            f"Đã chốt mốc {'Khô 0%' if kind == 'DRY' else 'Ướt 100%'} xuống cấu hình!",
        )

    def _reset_soil_bounds(self) -> None:
        self.hw.reset_soil_calibration()
        self.update_state(self.hw.state, visual=self._last_visual)
        self.lbl_nvs_sync_status.setText("● Bộ nhớ NVS ESP32: ✓ Đặt lại mốc đất")

    def _tare_mpu(self) -> None:
        self.hw.tare_mpu()
        self.lbl_nvs_sync_status.setText("● Bộ nhớ NVS ESP32: ✓ Đã cân bằng 0°")

    def _on_mic_src_changed(self, key: str) -> None:
        src = "INMP441" if key == "esp32_mic" else "MIC_PC"
        self.config.audio_input = key
        self.hw.set_mic(source=src, enabled=True)
        self.voice.update_audio_state(mic_source=src, mic_enabled=True)

    def _on_mic_gain_changed(self, val: int) -> None:
        gain = round(val / 10.0, 1)
        self.config.voice_mic_gain = gain
        self.lbl_mic_gain_info.setText(f"Khuếch đại Mic Gain: {gain:.1f}×  ·  Mức thu: {self._last_state.mic_db:.0f} dBFS")

    def _on_mic_level(self, rms_norm: float, db: float) -> None:
        filled = max(0, min(20, int(round(rms_norm * 20))))
        self.mic_seg_bar.set_value(filled, "accent_botanical" if filled < 16 else "status_warn")
        self.lbl_mic_gain_info.setText(
            f"Khuếch đại Mic Gain: {self.config.voice_mic_gain:.1f}×  ·  Mức thu: {db:.0f} dBFS"
        )

    def _toggle_vad(self) -> None:
        self.voice.set_continuous_listening(not self.voice.is_listening)
        self.config.voice_continuous = self.voice.is_listening
        self.config.save()

    def _on_vad_listening_changed(self, listening: bool) -> None:
        self.btn_vad_toggle.setText("VAD: Bật" if listening else "VAD: Tắt")
        self.btn_vad_toggle.setProperty("variant", "botanical-tint" if listening else "neutral")
        repolish(self.btn_vad_toggle)

    def _on_voice_transcript(self, text: str, engine: str) -> None:
        self.lbl_last_stt.setText(f'✓ "{text}" ({engine})')

    def _on_audio_out_changed(self, key: str) -> None:
        self.config.audio_output = key
        if key in ("esp32_spk", "both"):
            self.hw.send_raw_line("SPK_SD:HIGH")

    def _on_psram_buf_changed(self, val: object) -> None:
        ms = int(val)
        self.config.psram_buffer_ms = ms
        self.hw.send_raw_line(f"SPK_BUF_MS:{ms}")

    def _on_spk_vol_changed(self, val: object) -> None:
        vol = int(val)
        self.hw.set_speaker(vol=vol)
        self.voice.update_audio_state(vol=vol)

    def _sync_router_inputs_to_config(self) -> List[str]:
        eps = [e.strip() for e in self.txt_router_eps.text().split(",") if e.strip()]
        if eps:
            self.config.router_endpoints = eps
        self.config.router_api_key = self.txt_router_key.text().strip()
        return eps or list(self.config.router_endpoints)

    def _toggle_router_proc(self) -> None:
        self._sync_router_inputs_to_config()
        if self.router.is_running:
            self.router.stop_router()
        else:
            self.router.start_router()

    def _open_router_dashboard(self) -> None:
        self._sync_router_inputs_to_config()
        self.router.open_dashboard()

    def _ping_router(self) -> None:
        eps = self._sync_router_inputs_to_config()
        self.lbl_router_models.setText("Đang kiểm tra /v1/models trên 9Router...")
        self.router.check_models_async(endpoints=eps, api_key=self.config.router_api_key)

    def _on_router_status(self, running: bool, port: int, status_text: str) -> None:
        if running and port:
            self.lbl_router_badge.set_variant("botanical", f"● 9Router Online · :{port}")
            self.btn_router_toggle.setText("■ Dừng")
        else:
            self.lbl_router_badge.set_variant("neutral", "○ 9Router Tắt")
            self.btn_router_toggle.setText("▶ Bật")
        self.lbl_router_models.setText(status_text)

    def _on_router_models(self, ok: bool, summary: str) -> None:
        self.lbl_router_models.setText(("✓ " if ok else "⚠ ") + summary)

    def _clear_ai_ram(self) -> None:
        self.ai.clear_history()
        self._refresh_ai_stats()
        QMessageBox.information(self, "Bộ nhớ AI", "Đã xóa ngữ cảnh hội thoại trong RAM.")

    def _refresh_ai_stats(self) -> None:
        st = self.ai.get_stats()
        self.lbl_ai_total_turns.setText(f"{st['total_turns_today']} lượt")
        self.lbl_ai_kw_turns.setText(f"{st['offline_kw_count']} (0 tok)")
        self.lbl_ai_llm_turns.setText(f"{st['llm_call_count']} (~{st['est_tokens_today']})")

    def _ping_esp32(self) -> None:
        t0 = time.perf_counter()
        ok = self.hw.send_raw_line("TEL_NOW")
        ms = max(2, int((time.perf_counter() - t0) * 1000))
        self.btn_ping_esp.setText(f"⚡ Ping {ms}ms" if ok else "⚡ Sim")

    def _refresh_com_ports(self) -> None:
        ports = self.hw.list_serial_ports() or [self.config.com_port]
        cur = self.config.com_port
        self.cmb_com.clear()
        self.cmb_com.addItems(ports)
        if cur in ports:
            self.cmb_com.setCurrentText(cur)

    def _push_wifi_nvs(self) -> None:
        ssid = self.txt_wifi_ssid.text().strip()
        pwd = self.txt_wifi_pass.text()
        self.config.wifi_ssid = ssid
        self.config.wifi_pass = pwd
        self.config.com_port = self.cmb_com.currentText().strip()
        self.config.save()
        ok = self.hw.provision_wifi_to_device(ssid, pwd, "AUTO", self.config.tcp_port)
        if ok:
            self.lbl_nvs_sync_status.setText(f"● Bộ nhớ NVS ESP32: ✓ Đã ghi Wi-Fi '{ssid}'")
            QMessageBox.information(self, "Ghi NVS thành công", f"Đã ghi Wi-Fi '{ssid}' xuống ESP32!")
        else:
            QMessageBox.warning(self, "Chưa gửi được tới ESP32", "Hãy cắm cáp USB đúng cổng COM hoặc kết nối Wi-Fi trước.")

    def _on_oled_style_changed(self, style_key: str) -> None:
        self.config.oled_style = style_key
        self.hw.state.oled_mode = "NORMAL"
        self._apply_oled_preview_live()
        self.hw.send_oled_config()
        self.settings_saved.emit(self.config)

    def _on_oled_bright_changed(self, val: object) -> None:
        self.config.oled_brightness = int(val)
        self._apply_oled_preview_live()
        self.hw.send_oled_config()

    def _on_auto_sleep_toggled(self, checked: bool) -> None:
        self.config.auto_sleep_dark = bool(checked)
        self.config.save()
        self.hw.send_sleep_config()

    def _cycle_oled_rot(self, delta: int) -> None:
        pair = (int(self.config.oled_rot_l), int(self.config.oled_rot_r))
        idx = _ROT_PRESETS.index(pair) if pair in _ROT_PRESETS else 0
        nxt = _ROT_PRESETS[(idx + delta) % len(_ROT_PRESETS)]
        self.config.oled_rot_l, self.config.oled_rot_r = nxt
        self.lbl_oled_rot.setText(f"{nxt[0]}° / {nxt[1]}°")
        self.hw.send_oled_config()

    def _toggle_oled_invert(self) -> None:
        self.config.oled_invert = not self.config.oled_invert
        self.hw.send_oled_config()

    def _toggle_oled_anim(self) -> None:
        self.config.oled_animate = not self.config.oled_animate
        self.oled_preview.animated = self.config.oled_animate
        self.btn_oled_anim.setText(f"Tự sống: {'Bật' if self.config.oled_animate else 'Tắt'}")
        self.btn_oled_anim.setProperty("variant", "botanical-tint" if self.config.oled_animate else "neutral")
        repolish(self.btn_oled_anim)
        self.hw._oled_force_resend = True
        expr = self._last_visual.expression if self._last_visual else ""
        self.hw.sync_oled_visual(self.config.oled_style, expr, self._last_state.power_state, force=True)

    def _set_oled_mode(self, mode: str) -> None:
        if self.hw.state.oled_mode == mode and mode in ("TEST", "CLEAR"):
            mode = "NORMAL"
        self.hw.state.oled_mode = mode
        self.hw.send_oled_config()
        if mode == "CLEAR":
            self.oled_preview.update_visual(self.config.oled_style, "SLEEP", "SLEEPING", 0.0, 0.0, "UPRIGHT")
        else:
            self._apply_oled_preview_live()

    def _apply_oled_preview_live(self) -> None:
        s = self._last_state
        self.oled_preview.update_visual(
            self.config.oled_style,
            s.emotion,
            s.power_state,
            s.tilt_lr,
            s.tilt_fb,
            s.pose_state,
            visual=self._last_visual,
        )
        expr = self._last_visual.expression if self._last_visual else s.emotion.lower()
        self.lbl_oled_badge.set_variant("ai", f"● {self.config.oled_style} / {expr}")

    def _on_island_switch_toggled(self, checked: bool) -> None:
        self.island_sync_requested.emit(bool(checked))

    def _on_island_client_changed(self, alive: bool) -> None:
        if self.sw_island_sync.isChecked():
            txt = "● Đã nối 1:1" if alive else "● Đang chờ Island"
            self.lbl_island_badge.set_variant("botanical" if alive else "ai", txt)
        else:
            self.lbl_island_badge.set_variant("neutral", "○ Tạm tắt")

    # ------------------------------------------------------------------
    # Tab 5: Sensor Health (04E / 04F), Firmware & SQLite
    # ------------------------------------------------------------------
    def _evaluate_sensor_health(self, s: TelemetryState) -> None:
        self._sensor_hist["soil"].append(float(s.soil_pct))
        self._sensor_hist["temp"].append(float(s.temp_c))
        self._sensor_hist["lux"].append(float(s.light_lux))
        self._sensor_hist["press"].append(float(s.press_hpa))
        self._sensor_hist["tilt"].append(float(s.tilt_total))

        def _jitter(vals: Deque[float], step_lim: float) -> bool:
            if len(vals) < 4:
                return False
            arr = list(vals)
            diffs = [abs(arr[i] - arr[i - 1]) for i in range(1, len(arr))]
            return sum(1 for d in diffs if d > step_lim) >= 2

        statuses: Dict[str, str] = {
            "soil": "OK",
            "temp": "OK",
            "lux": "OK",
            "press": "OK",
            "mpu": "OK",
            "tank": "OK",
        }
        if s.soil_adc <= 50 or s.soil_adc >= 4080 or _jitter(self._sensor_hist["soil"], 18.0):
            statuses["soil"] = "ERR"
        if not (-10.0 <= s.temp_c <= 65.0) or _jitter(self._sensor_hist["temp"], 6.0):
            statuses["temp"] = "WARN"
        if s.light_lux < 0 or _jitter(self._sensor_hist["lux"], 2500.0):
            statuses["lux"] = "WARN"
        if not (850.0 <= s.press_hpa <= 1100.0) or _jitter(self._sensor_hist["press"], 15.0):
            statuses["press"] = "WARN"
        if s.err_codes != "0x0000" or _jitter(self._sensor_hist["tilt"], 45.0):
            statuses["mpu"] = "WARN"
        if not s.tank_ok:
            statuses["tank"] = "ERR"

        t = get_tokens(self.theme_mode)
        err_cnt = 0
        warn_cnt = 0
        for skey, (row_f, dot, badge) in self._sensor_rows.items():
            st = statuses[skey]
            if st == "ERR":
                err_cnt += 1
                row_f.setProperty("accent", "danger")
                dot.setStyleSheet(f"color: {t['status_danger']}; font-size: 10px;")
                badge.set_variant("danger", "Không ổn")
            elif st == "WARN":
                warn_cnt += 1
                row_f.setProperty("accent", "warn")
                dot.setStyleSheet(f"color: {t['status_warn']}; font-size: 10px;")
                badge.set_variant("warn", "Chập chờn")
            else:
                row_f.setProperty("accent", "")
                dot.setStyleSheet(f"color: {t['accent_botanical']}; font-size: 10px;")
                badge.set_variant("botanical", "Ổn định")
            repolish(row_f)

        if err_cnt > 0 or warn_cnt > 0:
            self.card_sensors.setProperty("accent", "danger")
            parts = []
            if err_cnt:
                parts.append(f"{err_cnt} Không ổn")
            if warn_cnt:
                parts.append(f"{warn_cnt} Chập chờn")
            self.lbl_sensors_badge.set_variant("danger", "⚠ " + " · ".join(parts))
            self.sensor_footer_slot.setProperty("accent", "danger")
            self.lbl_sensor_lock.setText(
                f"● Đã khóa Bơm ({s.lock_reason or 'Cảm biến bất ổn'})"
                if (s.is_pump_locked or err_cnt > 0)
                else "⚠ Phát hiện nhiễu cảm biến — theo dõi tự động"
            )
            self.lbl_sensor_lock.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {t['status_danger']};")
        else:
            self.card_sensors.setProperty("accent", "")
            self.lbl_sensors_badge.set_variant("botanical", "● 6/6 Ổn định")
            self.sensor_footer_slot.setProperty("accent", "botanical")
            self.lbl_sensor_lock.setText("✓ Tự khóa bơm nếu Đất / Bình báo Đỏ")
            self.lbl_sensor_lock.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {t['accent_botanical']};")
        repolish(self.card_sensors)
        repolish(self.sensor_footer_slot)

    def _reset_sensor_samples(self) -> None:
        for buf in self._sensor_hist.values():
            buf.clear()
        self.hw.scan_i2c()
        self._evaluate_sensor_health(self.hw.state)

    def _open_json_console(self) -> None:
        if self._json_dialog is None:
            self._json_dialog = JsonConsoleDialog(self.hw, self)
        self._json_dialog.show()
        self._json_dialog.raise_()
        self._json_dialog.activateWindow()

    def _pick_bin(self) -> None:
        default_dir = Path("D:/A.Plant/firmware/.pio/build/esp32s3_usb_cdc")
        start_dir = str(default_dir) if default_dir.exists() else ""
        p, _ = QFileDialog.getOpenFileName(self, "Chọn Firmware ESP32-S3", start_dir, "Firmware (*.bin)")
        if p:
            self.config.firmware_bin_path = p
            self.lbl_fw_file.setText(Path(p).name)

    def _flash_bin(self) -> None:
        self.hw.trigger_estop("Chuẩn bị nạp Firmware")
        self._fw_progress = 0
        self.prog_fw.setValue(0)
        self._fw_timer.start()

    def _on_fw_tick(self) -> None:
        self._fw_progress += 10
        self.prog_fw.setValue(min(100, self._fw_progress))
        self.lbl_fw_status.setText(f"✓ Tự ngắt bơm (GPIO47) & tắt loa khi nạp · {min(100, self._fw_progress)}%")
        if self._fw_progress >= 100:
            self._fw_timer.stop()
            QMessageBox.information(
                self,
                "Nạp Firmware",
                "Đã khóa bơm an toàn (GPIO47). Sẵn sàng nạp tệp .bin qua PlatformIO / OTA / esptool.",
            )

    def _refresh_db_stats(self) -> None:
        st = self.db.get_storage_stats()
        self.lbl_db_badge.set_variant("water", f"{st['db_name']} · {st['size_mb']:.2f} MB")
        self.lbl_db_samples.setText(f"{st['telemetry_count']:,} bản ghi".replace(",", "."))
        self.lbl_db_events.setText(f"{st['event_count']:,} sự kiện".replace(",", "."))
        self.lbl_db_backlog.setText(f"{self.hw.state.backlog_count} gói tồn")

    def _export_db_data(self) -> None:
        path, filt = QFileDialog.getSaveFileName(
            self, "Xuất dữ liệu SQLite", "aplant_history.csv", "CSV (*.csv);;JSON (*.json)"
        )
        if not path:
            return
        out = Path(path)
        if out.suffix.lower() == ".json" or "JSON" in filt:
            cnt = self.db.export_json(out, hours=None)
        else:
            cnt = self.db.export_csv(out, hours=None)
        QMessageBox.information(self, "Xuất dữ liệu", f"Đã xuất {cnt} bản ghi ra {out.name}.")

    def _vacuum_db(self) -> None:
        days = int(self.stp_retention.value())
        deleted = self.db.vacuum_and_prune(days)
        self._refresh_db_stats()
        QMessageBox.information(self, "Dọn & Nén SQLite", f"Đã xóa {deleted} bản ghi cũ (>{days} ngày) và chạy VACUUM.")

    def _export_settings_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Xuất cấu hình JSON", "aplant_settings.json", "JSON (*.json)")
        if not path:
            return
        self._collect_to_config()
        Path(path).write_text(json.dumps(asdict(self.config), ensure_ascii=False, indent=2), encoding="utf-8")
        QMessageBox.information(self, "Xuất cấu hình", f"Đã lưu cấu hình ra {Path(path).name}.")

    def _import_settings_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập cấu hình JSON", "", "JSON (*.json)")
        if not path:
            return
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            valid = set(asdict(self.config).keys())
            for k, v in raw.items():
                if k in valid:
                    setattr(self.config, k, v)
            self.config.save()
            self._load_from_config()
            self.theme_changed.emit(self.config.theme_pref or self.config.theme)
            self.settings_saved.emit(self.config)
            QMessageBox.information(self, "Nhập cấu hình", "Đã nạp cấu hình mới thành công!")
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi đọc JSON", f"Không thể nhập file cấu hình: {exc}")

    def _on_theme_pref_selected(self, pref: str) -> None:
        self.config.theme_pref = pref
        self.theme_changed.emit(pref)

    def _reboot_esp32(self) -> None:
        self.hw.reboot_device()
        self.lbl_nvs_sync_status.setText("● Bộ nhớ NVS ESP32: ↻ Đang khởi động lại")

    def _wipe_nvs(self) -> None:
        ans = QMessageBox.question(
            self,
            "Xóa bộ nhớ NVS ESP32",
            "Bạn có chắc muốn xóa toàn bộ cấu hình Wi-Fi & hiệu chuẩn trong NVS của ESP32 về gốc?",
        )
        if ans == QMessageBox.Yes:
            self.hw.factory_reset_nvs()
            self.lbl_nvs_sync_status.setText("● Bộ nhớ NVS ESP32: ⚠ Đã xóa về gốc")

    # ------------------------------------------------------------------
    # Save & Reset All
    # ------------------------------------------------------------------
    def _collect_to_config(self) -> None:
        c = self.config
        # Tab 1
        c.threshold_pct = int(self.sl_thresh.value())
        c.pulse_sec = float(self.stp_pulse.value())
        c.pump_pwm_pct = int(self.stp_pwm.value())
        c.soak_sec = float(self.stp_soak.value())
        c.cooldown_min = int(self.stp_cooldown.value())
        c.lock_empty_tank = self.sw_lock_empty.isChecked()
        c.lock_night_pump = self.sw_lock_night.isChecked()
        c.wake_sensitivity = int(self.stp_wake_sens.value())
        c.tilt_lock_deg = int(self.stp_tilt_lock.value())

        # Tab 2
        c.audio_input = self.seg_mic_src.current_key()
        c.voice_mic_gain = round(self.sl_mic_gain.value() / 10.0, 1)
        c.half_duplex_echo_guard = self.sw_half_duplex.isChecked()
        c.stt_engine = self.seg_stt_eng.current_key()
        c.voice_silence_sec = float(self.stp_silence_sec.value())
        c.voice_session_timeout_sec = int(self.stp_session_sec.value())
        c.wake_words_text = self.txt_wake_words.text().strip() or c.wake_words_text
        c.audio_output = self.seg_audio_out.current_key()
        c.fallback_pc_spk_weak_wifi = self.sw_fallback_pc_spk.isChecked()
        c.psram_buffer_ms = int(self.stp_psram_ms.value())
        c.speaker_vol = int(self.stp_spk_vol.value())
        c.tts_engine = self.seg_tts_eng.current_key()
        c.edge_voice = str(self.cmb_edge_voice.currentData())
        c.lip_sync_enabled = self.sw_lip_sync.isChecked()

        # Tab 3
        c.ai_mode = self.seg_ai_mode.current_key()
        eps = [e.strip() for e in self.txt_router_eps.text().split(",") if e.strip()]
        if eps:
            c.router_endpoints = eps
        c.router_api_key = self.txt_router_key.text().strip()
        models = [m.strip() for m in self.txt_llm_models.text().split(",") if m.strip()]
        if models:
            c.llm_models = models
            c.ai_model = models[0]
        c.ai_persona = self.seg_persona.current_key()
        c.plant_persona = self.txt_prompt.toPlainText().strip() or c.plant_persona
        c.proactive_chat = self.sw_proactive.isChecked()
        c.night_quiet_mode = self.sw_night_quiet.isChecked()
        c.prioritize_offline_kw = self.sw_prioritize_kw.isChecked()
        c.ai_memory_turns = int(self.stp_mem_turns.value())
        c.ai_max_sentences = int(self.stp_max_sents.value())

        # Tab 4
        c.conn_mode = self.seg_conn_mode.current_key()
        c.mdns_discovery = self.sw_mdns.isChecked()
        c.wifi_ssid = self.txt_wifi_ssid.text().strip()
        c.wifi_pass = self.txt_wifi_pass.text()
        c.com_port = self.cmb_com.currentText().strip() or c.com_port
        c.usb_failover_10s = self.sw_usb_failover.isChecked()
        c.oled_style = self.seg_oled_style.current_key()
        c.oled_brightness = int(self.stp_oled_bright.value())
        c.auto_sleep_dark = self.sw_auto_sleep.isChecked()

        # Tab 5
        c.firmware_flash_mode = self.seg_fw_mode.current_key()
        c.db_retention_days = int(self.stp_retention.value())
        c.poll_interval_sec = int(self.stp_poll_sec.value())
        c.backlog_auto_sync = self.sw_backlog_sync.isChecked()
        c.theme_pref = self.seg_theme_pref.current_key()
        c.sync_prototype_config = self.sw_sync_proto.isChecked()
        c.minimize_to_tray = self.sw_tray.isChecked()

    def _save_all(self) -> None:
        self._collect_to_config()
        c = self.config
        c.save()
        c.export_to_prototype_config()

        self.hw.apply_connection_mode(c.conn_mode)
        self.hw.sync_device_config()
        self.router.apply_config_change()
        self.voice.update_audio_state(
            vol=c.speaker_vol,
            mic_source="INMP441" if c.audio_input == "esp32_mic" else "MIC_PC",
        )
        self.settings_saved.emit(c)
        self.lbl_pc_save_status.setText("● Cấu hình PC: ✓ Đã lưu JSON")
        self.lbl_nvs_sync_status.setText("● Bộ nhớ NVS ESP32: ✓ Đã đồng bộ")

    def _reset_defaults(self) -> None:
        ans = QMessageBox.question(
            self,
            "Khôi phục mặc định",
            "Đặt lại toàn bộ cài đặt ứng dụng về thông số mặc định ban đầu?",
        )
        if ans != QMessageBox.Yes:
            return
        self.config.reset_to_defaults()
        self._load_from_config()
        self.theme_changed.emit(self.config.theme_pref)
        self.hw.sync_device_config()
        self.settings_saved.emit(self.config)
        self.lbl_pc_save_status.setText("● Cấu hình PC: Đã khôi phục mặc định")
        self.lbl_nvs_sync_status.setText("● Bộ nhớ NVS ESP32: ✓ Đã đồng bộ")

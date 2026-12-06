"""Trang 1 — Home Dashboard v2 matching Figma Page 02 (02A Standalone <-> 02B Island Tri-Sync <-> 02C Watering)."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..database import PlantDatabase
from ..models import AppSettings, TelemetryState
from ..theme import get_tokens
from .widgets import (
    DualOledWidget,
    KpiSensorCard,
    LiveHistoryChart,
    MpuTiltBarWidget,
    SegmentedBar,
    VuMeterWidget,
    make_card,
    make_slot,
    repolish,
)


class HomePage(QWidget):
    """Home Dashboard implementing 02A (Standalone) <-> 02B (Island Tri-Sync) <-> 02C (Active Watering)."""

    island_sync_clicked = Signal()
    water_pulse_clicked = Signal()
    estop_clicked = Signal()
    tank_refilled_clicked = Signal()
    pump_unlock_clicked = Signal()
    pump_mode_toggled = Signal(str)
    threshold_changed = Signal(int)
    speaker_changed = Signal(object, object, object)
    test_speaker_clicked = Signal()
    mic_changed = Signal(object, object)
    ptt_pressed = Signal(bool)
    pet_clicked = Signal()
    ai_send_requested = Signal(str)

    def __init__(self, db: PlantDatabase, config: AppSettings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.config = config
        self.theme_mode = config.theme
        self.island_sync = config.island_sync_enabled
        self.selected_metric = "soil_pct"
        self.chart_hours: Optional[float] = 4.0
        self.chart_paused = False
        self.ai_expanded = True
        self.context_expanded = True
        self._last_state = TelemetryState()

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(14)

        # --- LEFT COLUMN (360px scroll wrapper -> prevents tall stacking from clipping window) ---
        self.left_scroll = QScrollArea()
        self.left_scroll.setFixedWidth(360)
        self.left_scroll.setWidgetResizable(True)
        self.left_scroll.setFrameShape(QFrame.NoFrame)
        self.left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.left_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; } "
            "QScrollArea > QWidget > QWidget { background: transparent; }"
        )

        self.left_wrap = QWidget()
        self.left_col = QVBoxLayout(self.left_wrap)
        self.left_col.setContentsMargins(0, 0, 2, 0)
        self.left_col.setSpacing(10)
        self.left_scroll.setWidget(self.left_wrap)
        root.addWidget(self.left_scroll)

        self._build_companion_card(self.left_col)
        self._build_watering_card(self.left_col)
        self._build_audio_card(self.left_col)

        # --- CENTER COLUMN (stretch) ---
        center_col = QVBoxLayout()
        center_col.setSpacing(14)
        root.addLayout(center_col, 1)
        self._build_kpi_card(center_col)
        self._build_chart_card(center_col)

        # --- RIGHT COLUMN (316px collapsible) ---
        self._build_ai_panel(root)

        self._apply_island_layout_mode()
        self.refresh_chart()

    # =========================================================================
    # KHỐI 1 · MẦM XANH (Companion Card: Dual OLED <-> Tri-Sync Collapsed)
    # =========================================================================
    def _build_companion_card(self, parent_lay: QVBoxLayout) -> None:
        self.companion_card = make_card()
        lay = QVBoxLayout(self.companion_card)
        lay.setContentsMargins(13, 10, 13, 10)
        lay.setSpacing(7)
        self.companion_lay = lay

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.lbl_comp_title = QLabel("MẦM XANH · GƯƠNG MẶT")
        self.lbl_comp_title.setProperty("sectionTitle", "true")
        hdr.addWidget(self.lbl_comp_title)
        hdr.addStretch(1)

        self.btn_sync_island = QPushButton("🔗 Đưa lên Island")
        self.btn_sync_island.setProperty("pill", "true")
        self.btn_sync_island.setProperty("variant", "water-tint")
        self.btn_sync_island.setCursor(Qt.PointingHandCursor)
        self.btn_sync_island.clicked.connect(self.island_sync_clicked.emit)
        hdr.addWidget(self.btn_sync_island)
        lay.addLayout(hdr)

        # Speech Bubble with timestamp
        speech_slot = make_slot()
        sp_lay = QVBoxLayout(speech_slot)
        sp_lay.setContentsMargins(10, 7, 10, 7)
        sp_lay.setSpacing(3)
        self.lbl_speech = QLabel("“Đất đủ ẩm 62%, nắng dịu 450 lx, tui khỏe re luôn Sen ơi!”")
        self.lbl_speech.setWordWrap(True)
        self.lbl_speech.setStyleSheet("font-size: 11.5px; font-weight: 600;")
        self.lbl_speech_meta = QLabel("Vừa xong · 17:45 · Đồng bộ cảm biến thật")
        self.lbl_speech_meta.setProperty("muted", "true")
        self.lbl_speech_meta.setStyleSheet("font-size: 10px; font-weight: 500;")
        sp_lay.addWidget(self.lbl_speech)
        sp_lay.addWidget(self.lbl_speech_meta)
        lay.addWidget(speech_slot)

        # Standalone mode: Dual OLED eyes
        self.oled_widget = DualOledWidget()
        self.oled_widget.pet_clicked.connect(self.pet_clicked.emit)
        lay.addWidget(self.oled_widget)

        # Synced mode: Single Presence Tri-Sync strip
        self.tri_sync_strip = make_slot("ai")
        tri_lay = QHBoxLayout(self.tri_sync_strip)
        tri_lay.setContentsMargins(10, 8, 10, 8)
        tri_lay.setSpacing(6)
        self.lbl_tri_left = QLabel("2× OLED Chậu  ⟷  A.Plant  ⟷  Island")
        self.lbl_tri_left.setStyleSheet("font-size: 11px; font-weight: 700;")
        self.lbl_tri_right = QLabel("4ms")
        self.lbl_tri_right.setProperty("mono", "true")
        self.lbl_tri_right.setStyleSheet("font-size: 10.5px; font-weight: 700;")
        tri_lay.addWidget(self.lbl_tri_left)
        tri_lay.addStretch(1)
        tri_lay.addWidget(self.lbl_tri_right)
        lay.addWidget(self.tri_sync_strip)

        # MPU-6050 Tilt Bar
        self.tilt_bar = MpuTiltBarWidget()
        lay.addWidget(self.tilt_bar)

        parent_lay.addWidget(self.companion_card)

    # =========================================================================
    # KHỐI 2 · TRẠM TƯỚI AN TOÀN (Zero clipping, Context-aware Red E-STOP)
    # =========================================================================
    def _build_watering_card(self, parent_lay: QVBoxLayout) -> None:
        self.water_card = make_card()
        lay = QVBoxLayout(self.water_card)
        lay.setContentsMargins(13, 10, 13, 10)
        lay.setSpacing(6)
        self.water_lay = lay

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        lbl_w = QLabel("💧 TRẠM TƯỚI AN TOÀN")
        lbl_w.setProperty("sectionTitle", "true")
        hdr.addWidget(lbl_w)
        hdr.addStretch(1)

        self.btn_pump_mode = QPushButton("TỰ ĐỘNG · BẬT")
        self.btn_pump_mode.setProperty("pill", "true")
        self.btn_pump_mode.setProperty("variant", "botanical-tint")
        self.btn_pump_mode.setCursor(Qt.PointingHandCursor)
        self.btn_pump_mode.clicked.connect(self._toggle_pump_mode)
        hdr.addWidget(self.btn_pump_mode)
        lay.addLayout(hdr)

        # Sub-box 1: Tank Level (XKC-Y25 binary + estimated pulses)
        tank_slot = make_slot()
        t_lay = QVBoxLayout(tank_slot)
        t_lay.setContentsMargins(10, 6, 10, 6)
        t_lay.setSpacing(4)
        t_top = QHBoxLayout()
        lbl_tk = QLabel("Mực nước bình chứa")
        lbl_tk.setStyleSheet("font-size: 11px; font-weight: 600;")
        self.lbl_tank_badge = QLabel("● ĐỦ NƯỚC")
        self.lbl_tank_badge.setFixedHeight(20)
        self.lbl_tank_badge.setStyleSheet("font-size: 10px; font-weight: 700; padding: 1px 8px; border-radius: 10px;")
        t_top.addWidget(lbl_tk)
        t_top.addStretch(1)
        t_top.addWidget(self.lbl_tank_badge)
        t_lay.addLayout(t_top)

        t_mid = QHBoxLayout()
        t_mid.setSpacing(8)
        self.tank_bar = SegmentedBar(10, height=7)
        self.tank_bar.set_value(8, "accent_water")
        self.lbl_pulses = QLabel("~8 lần")
        self.lbl_pulses.setProperty("mono", "true")
        self.lbl_pulses.setStyleSheet("font-size: 10.5px; font-weight: 700;")
        t_mid.addWidget(self.tank_bar, 1)
        t_mid.addWidget(self.lbl_pulses)
        t_lay.addLayout(t_mid)

        t_bot = QHBoxLayout()
        lbl_xkc_note = QLabel("Cảm biến ngoài thành · Khóa khi cạn")
        lbl_xkc_note.setProperty("muted", "true")
        lbl_xkc_note.setStyleSheet("font-size: 10px;")
        self.btn_refill = QPushButton("Đã châm đầy")
        self.btn_refill.setProperty("pill", "true")
        self.btn_refill.setCursor(Qt.PointingHandCursor)
        self.btn_refill.clicked.connect(self.tank_refilled_clicked.emit)
        t_bot.addWidget(lbl_xkc_note)
        t_bot.addStretch(1)
        t_bot.addWidget(self.btn_refill)
        t_lay.addLayout(t_bot)
        lay.addWidget(tank_slot)

        # Sub-box 2: Overflow Safety 0/5 & 3-Step Pulse
        safe_slot = make_slot()
        s_lay = QVBoxLayout(safe_slot)
        s_lay.setContentsMargins(10, 6, 10, 6)
        s_lay.setSpacing(4)
        s_top = QHBoxLayout()
        lbl_sf = QLabel("Chu kỳ an toàn liên tiếp")
        lbl_sf.setStyleSheet("font-size: 11px; font-weight: 600;")
        self.lbl_cycles = QLabel("0 / 5 · Đang nghỉ")
        self.lbl_cycles.setProperty("mono", "true")
        self.lbl_cycles.setStyleSheet("font-size: 10.5px; font-weight: 700;")
        s_top.addWidget(lbl_sf)
        s_top.addStretch(1)
        s_top.addWidget(self.lbl_cycles)
        s_lay.addLayout(s_top)

        self.safety_bar = SegmentedBar(5, height=7)
        s_lay.addWidget(self.safety_bar)

        steps_row = QHBoxLayout()
        steps_row.setSpacing(4)
        self._step_labels: List[QLabel] = []
        for idx, text in enumerate(("1. Bơm 3s", "2. Ngấm 2s", "3. Đo lại %")):
            if idx > 0:
                arr = QLabel("→")
                arr.setProperty("muted", "true")
                arr.setAlignment(Qt.AlignCenter)
                steps_row.addWidget(arr)
            st = QLabel(text)
            st.setAlignment(Qt.AlignCenter)
            st.setStyleSheet("font-size: 10px; font-weight: 600; padding: 3px 6px; border-radius: 8px;")
            steps_row.addWidget(st, 1)
            self._step_labels.append(st)
        s_lay.addLayout(steps_row)

        self.btn_unlock_5 = QPushButton("Đã kiểm tra cảm biến · Mở khóa")
        self.btn_unlock_5.setProperty("variant", "danger-tint")
        self.btn_unlock_5.setCursor(Qt.PointingHandCursor)
        self.btn_unlock_5.clicked.connect(self.pump_unlock_clicked.emit)
        self.btn_unlock_5.hide()
        s_lay.addWidget(self.btn_unlock_5)
        lay.addWidget(safe_slot)

        # Sub-box 3: Auto Threshold Slider
        thr_slot = make_slot()
        r_lay = QVBoxLayout(thr_slot)
        r_lay.setContentsMargins(10, 6, 10, 6)
        r_lay.setSpacing(3)
        r_top = QHBoxLayout()
        lbl_tr = QLabel("Ngưỡng kích hoạt tự tưới")
        lbl_tr.setStyleSheet("font-size: 11px; font-weight: 600;")
        self.lbl_thr_val = QLabel("35%")
        self.lbl_thr_val.setProperty("mono", "true")
        self.lbl_thr_val.setStyleSheet("font-size: 11.5px; font-weight: 700;")
        r_top.addWidget(lbl_tr)
        r_top.addStretch(1)
        r_top.addWidget(self.lbl_thr_val)
        r_lay.addLayout(r_top)

        sl_row = QHBoxLayout()
        sl_row.setSpacing(6)
        l_min = QLabel("10%")
        l_min.setProperty("mono", "true")
        l_min.setProperty("muted", "true")
        l_min.setStyleSheet("font-size: 9.5px;")
        self.slider_thr = QSlider(Qt.Horizontal)
        self.slider_thr.setRange(10, 80)
        self.slider_thr.setValue(35)
        self.slider_thr.valueChanged.connect(self._on_thr_slider)
        l_max = QLabel("80%")
        l_max.setProperty("mono", "true")
        l_max.setProperty("muted", "true")
        l_max.setStyleSheet("font-size: 9.5px;")
        sl_row.addWidget(l_min)
        sl_row.addWidget(self.slider_thr, 1)
        sl_row.addWidget(l_max)
        r_lay.addLayout(sl_row)

        self.lbl_thr_foot = QLabel("Tưới gần nhất: 14:15 · Tự khóa >80%")
        self.lbl_thr_foot.setProperty("muted", "true")
        self.lbl_thr_foot.setStyleSheet("font-size: 10px;")
        r_lay.addWidget(self.lbl_thr_foot)
        lay.addWidget(thr_slot)

        self.water_spacer = QWidget()
        lay.addWidget(self.water_spacer, 1)

        # Action Buttons (Height 34px)
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_water = QPushButton("▶ Tưới 1 xung (3s)")
        self.btn_water.setFixedHeight(34)
        self.btn_water.setProperty("variant", "water")
        self.btn_water.setCursor(Qt.PointingHandCursor)
        self.btn_water.clicked.connect(self.water_pulse_clicked.emit)

        self.btn_estop = QPushButton("■ Dừng khẩn · Esc")
        self.btn_estop.setFixedHeight(34)
        self.btn_estop.setProperty("variant", "neutral")
        self.btn_estop.setCursor(Qt.PointingHandCursor)
        self.btn_estop.clicked.connect(self.estop_clicked.emit)

        act_row.addWidget(self.btn_water, 1)
        act_row.addWidget(self.btn_estop, 1)
        lay.addLayout(act_row)

        parent_lay.addWidget(self.water_card)

    # =========================================================================
    # KHỐI 3 · ÂM THANH CHẬU CÂY (Visible when Island Tri-Sync frees space)
    # =========================================================================
    def _build_audio_card(self, parent_lay: QVBoxLayout) -> None:
        self.audio_card = make_card()
        lay = QVBoxLayout(self.audio_card)
        lay.setContentsMargins(13, 9, 13, 9)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        lbl = QLabel("🔊 ÂM THANH CHẬU CÂY")
        lbl.setProperty("sectionTitle", "true")
        self.lbl_mic_ready = QLabel("● MIC SẴN SÀNG")
        self.lbl_mic_ready.setFixedHeight(20)
        self.lbl_mic_ready.setStyleSheet("font-size: 9.5px; font-weight: 700; padding: 1px 8px; border-radius: 10px;")
        hdr.addWidget(lbl)
        hdr.addStretch(1)
        hdr.addWidget(self.lbl_mic_ready)
        lay.addLayout(hdr)

        # Speaker sub-box
        spk_slot = make_slot()
        sl = QVBoxLayout(spk_slot)
        sl.setContentsMargins(10, 6, 10, 6)
        sl.setSpacing(4)
        s_top = QHBoxLayout()
        s_top.setSpacing(6)
        s_lbl = QLabel("Loa phát giọng nói")
        s_lbl.setStyleSheet("font-size: 11px; font-weight: 600;")
        self.btn_test_spk = QPushButton("Thử loa")
        self.btn_test_spk.setProperty("pill", "true")
        self.btn_test_spk.setCursor(Qt.PointingHandCursor)
        self.btn_test_spk.clicked.connect(self.test_speaker_clicked.emit)
        self.btn_mute = QPushButton("Tắt tiếng")
        self.btn_mute.setProperty("pill", "true")
        self.btn_mute.setCursor(Qt.PointingHandCursor)
        self.btn_mute.clicked.connect(self._toggle_mute)
        s_top.addWidget(s_lbl)
        s_top.addStretch(1)
        s_top.addWidget(self.btn_test_spk)
        s_top.addWidget(self.btn_mute)
        sl.addLayout(s_top)

        vol_row = QHBoxLayout()
        vol_row.setSpacing(8)
        vl = QLabel("Âm lượng")
        vl.setProperty("secondary", "true")
        vl.setStyleSheet("font-size: 10.5px;")
        self.slider_vol = QSlider(Qt.Horizontal)
        self.slider_vol.setRange(0, 100)
        self.slider_vol.setValue(self.config.speaker_vol)
        self.slider_vol.valueChanged.connect(lambda v: self.speaker_changed.emit(v, None, None))
        self.lbl_vol = QLabel(f"{self.config.speaker_vol}%")
        self.lbl_vol.setProperty("mono", "true")
        self.lbl_vol.setStyleSheet("font-size: 10.5px; font-weight: 700;")
        vol_row.addWidget(vl)
        vol_row.addWidget(self.slider_vol, 1)
        vol_row.addWidget(self.lbl_vol)
        sl.addLayout(vol_row)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(5)
        self._spk_mode_btns: Dict[str, QPushButton] = {}
        for mkey, mlabel in (("FULL", "Đầy đủ"), ("ALERTS_ONLY", "Chỉ báo lỗi"), ("SILENT", "Im lặng")):
            b = QPushButton(mlabel)
            b.setProperty("pill", "true")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, mk=mkey: self.speaker_changed.emit(None, None, mk))
            mode_row.addWidget(b, 1)
            self._spk_mode_btns[mkey] = b
        sl.addLayout(mode_row)
        lay.addWidget(spk_slot)

        # Mic sub-box
        mic_slot = make_slot()
        ml = QVBoxLayout(mic_slot)
        ml.setContentsMargins(10, 6, 10, 6)
        ml.setSpacing(4)
        m_top = QHBoxLayout()
        ml_lbl = QLabel("Micro thu giọng")
        ml_lbl.setStyleSheet("font-size: 11px; font-weight: 600;")
        self.lbl_mic_db = QLabel("-32 dB")
        self.lbl_mic_db.setProperty("mono", "true")
        self.lbl_mic_db.setStyleSheet("font-size: 10.5px; font-weight: 700;")
        m_top.addWidget(ml_lbl)
        m_top.addStretch(1)
        m_top.addWidget(self.lbl_mic_db)
        ml.addLayout(m_top)

        m_bot = QHBoxLayout()
        m_bot.setSpacing(8)
        self.vu_meter = VuMeterWidget()
        m_bot.addWidget(self.vu_meter)
        m_bot.addStretch(1)
        self.btn_mic_pot = QPushButton("Mic chậu")
        self.btn_mic_pot.setProperty("pill", "true")
        self.btn_mic_pot.setCursor(Qt.PointingHandCursor)
        self.btn_mic_pot.clicked.connect(lambda: self.mic_changed.emit("INMP441", True))
        self.btn_mic_pc = QPushButton("Mic PC")
        self.btn_mic_pc.setProperty("pill", "true")
        self.btn_mic_pc.setCursor(Qt.PointingHandCursor)
        self.btn_mic_pc.clicked.connect(lambda: self.mic_changed.emit("MIC_PC", True))
        m_bot.addWidget(self.btn_mic_pot)
        m_bot.addWidget(self.btn_mic_pc)
        ml.addLayout(m_bot)
        lay.addWidget(mic_slot)

        parent_lay.addWidget(self.audio_card)

    # =========================================================================
    # KHỐI 4 & 5 · CỘT GIỮA (5 KPI Cards + Live Chart)
    # =========================================================================
    def _build_kpi_card(self, parent_lay: QVBoxLayout) -> None:
        card = make_card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        lbl = QLabel("MÔI TRƯỜNG HIỆN TẠI")
        lbl.setProperty("sectionTitle", "true")
        sub = QLabel("Nhấn thẻ để chuyển biểu đồ")
        sub.setProperty("muted", "true")
        sub.setStyleSheet("font-size: 11px;")
        hdr.addWidget(lbl)
        hdr.addStretch(1)
        hdr.addWidget(sub)
        lay.addLayout(hdr)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.kpi_cards: Dict[str, KpiSensorCard] = {}
        for key, title in (
            ("soil_pct", "Độ ẩm đất"),
            ("temp_c", "Nhiệt độ"),
            ("air_hum_pct", "Ẩm không khí"),
            ("light_lux", "Ánh sáng"),
            ("press_hpa", "Áp suất"),
        ):
            kc = KpiSensorCard(key, title)
            kc.clicked.connect(self._on_kpi_selected)
            kc.set_selected(key == self.selected_metric)
            row.addWidget(kc, 1)
            self.kpi_cards[key] = kc
        lay.addLayout(row)
        parent_lay.addWidget(card)

    def _build_chart_card(self, parent_lay: QVBoxLayout) -> None:
        card = make_card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.lbl_chart_title = QLabel("DIỄN BIẾN ĐỘ ẨM ĐẤT (%)")
        self.lbl_chart_title.setProperty("sectionTitle", "true")
        hdr.addWidget(self.lbl_chart_title)
        hdr.addStretch(1)

        self._range_btns: Dict[str, QPushButton] = {}
        for rkey, rlabel, hrs in (
            ("LIVE", "Trực tiếp", 4.0),
            ("1H", "1 giờ", 1.0),
            ("24H", "24 giờ", 24.0),
            ("7D", "7 ngày", 168.0),
        ):
            b = QPushButton(rlabel)
            b.setProperty("pill", "true")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=rkey, h=hrs: self._set_chart_range(k, h))
            hdr.addWidget(b)
            self._range_btns[rkey] = b

        self.btn_pause_chart = QPushButton("⏸ Tạm dừng")
        self.btn_pause_chart.setProperty("pill", "true")
        self.btn_pause_chart.setCursor(Qt.PointingHandCursor)
        self.btn_pause_chart.clicked.connect(self._toggle_chart_pause)
        hdr.addWidget(self.btn_pause_chart)
        lay.addLayout(hdr)

        self.chart = LiveHistoryChart()
        lay.addWidget(self.chart, 1)
        parent_lay.addWidget(card, 1)

    # =========================================================================
    # KHỐI 6 · CỘT PHẢI — TRÒ CHUYỆN CÙNG CÂY (No title clipping, F2 PTT)
    # =========================================================================
    def _build_ai_panel(self, root_lay: QHBoxLayout) -> None:
        self.ai_card = make_card()
        self.ai_card.setFixedWidth(316)
        lay = QVBoxLayout(self.ai_card)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(9)

        # Header
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.lbl_ai_title = QLabel("✨ TRÒ CHUYỆN CÙNG CÂY")
        self.lbl_ai_title.setProperty("sectionTitle", "true")
        self.btn_ai_collapse = QPushButton("Thu gọn ›")
        self.btn_ai_collapse.setProperty("pill", "true")
        self.btn_ai_collapse.setCursor(Qt.PointingHandCursor)
        self.btn_ai_collapse.clicked.connect(self._toggle_ai_panel)
        hdr.addWidget(self.lbl_ai_title)
        hdr.addStretch(1)
        hdr.addWidget(self.btn_ai_collapse)
        lay.addLayout(hdr)

        self.ai_body = QWidget()
        body_lay = QVBoxLayout(self.ai_body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(9)

        # Voice & Audio summary strip
        ai_strip = make_slot("ai")
        st_lay = QHBoxLayout(ai_strip)
        st_lay.setContentsMargins(9, 6, 9, 6)
        self.lbl_ai_status = QLabel("● Sẵn sàng · 180ms")
        self.lbl_ai_status.setStyleSheet("font-size: 10.5px; font-weight: 700;")
        self.lbl_ai_audio_mini = QLabel("🔊 75% · Mic chậu")
        self.lbl_ai_audio_mini.setProperty("secondary", "true")
        self.lbl_ai_audio_mini.setStyleSheet("font-size: 10px; font-weight: 600;")
        st_lay.addWidget(self.lbl_ai_status)
        st_lay.addStretch(1)
        st_lay.addWidget(self.lbl_ai_audio_mini)
        body_lay.addWidget(ai_strip)

        # Collapsible Live Context Card
        ctx_slot = make_slot()
        ctx_lay = QVBoxLayout(ctx_slot)
        ctx_lay.setContentsMargins(10, 7, 10, 7)
        ctx_lay.setSpacing(4)
        ctx_hdr = QHBoxLayout()
        lbl_ctx_t = QLabel("Ngữ cảnh cảm biến gửi AI")
        lbl_ctx_t.setProperty("secondary", "true")
        lbl_ctx_t.setStyleSheet("font-size: 10.5px; font-weight: 700;")
        self.btn_ctx_toggle = QPushButton("Trực tiếp ▾")
        self.btn_ctx_toggle.setFlat(True)
        self.btn_ctx_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_ctx_toggle.setStyleSheet("border: none; padding: 0; font-size: 10px; font-weight: 700;")
        self.btn_ctx_toggle.clicked.connect(self._toggle_context)
        ctx_hdr.addWidget(lbl_ctx_t)
        ctx_hdr.addStretch(1)
        ctx_hdr.addWidget(self.btn_ctx_toggle)
        ctx_lay.addLayout(ctx_hdr)

        self.lbl_ai_ctx = QLabel("Đất 62% · 27.4°C · 58% · 450 lx · Bình đầy · 0°")
        self.lbl_ai_ctx.setProperty("mono", "true")
        self.lbl_ai_ctx.setWordWrap(True)
        self.lbl_ai_ctx.setStyleSheet("font-size: 10.5px;")
        ctx_lay.addWidget(self.lbl_ai_ctx)
        body_lay.addWidget(ctx_slot)

        # Scrollable Chat Thread
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chat_container = QWidget()
        self.chat_lay = QVBoxLayout(self.chat_container)
        self.chat_lay.setContentsMargins(0, 2, 4, 2)
        self.chat_lay.setSpacing(9)
        self.chat_lay.addStretch(1)
        self.chat_scroll.setWidget(self.chat_container)
        body_lay.addWidget(self.chat_scroll, 1)

        # Seed initial synced conversation
        self.add_chat_message(True, "Hôm nay mày thấy trong người thế nào?", "17:42")
        self.add_chat_message(
            False,
            "Phòng mát 27.4°C, ánh sáng 450 lx dịu mắt lắm Sen! Hồi 14:15 đất xuống 34% nên tui tự tưới 1 xung, giờ lên 62% khỏe re rồi!",
            "17:42",
            "Đọc từ 5 cảm biến trực tiếp",
        )

        # Quick Prompts
        qp_row = QHBoxLayout()
        qp_row.setSpacing(5)
        for qtext in ("Hôm nay sao rồi?", "Tưới 1 xung", "Đi ngủ đi"):
            qb = QPushButton(qtext)
            qb.setProperty("pill", "true")
            qb.setCursor(Qt.PointingHandCursor)
            qb.clicked.connect(lambda _c=False, t=qtext: self._send_text(t))
            qp_row.addWidget(qb)
        body_lay.addLayout(qp_row)

        # Input + Send + F2 PTT
        inp_row = QHBoxLayout()
        inp_row.setSpacing(6)
        self.txt_chat = QLineEdit()
        self.txt_chat.setPlaceholderText("Nhắn cho Mầm Xanh...")
        self.txt_chat.setFixedHeight(34)
        self.txt_chat.returnPressed.connect(self._on_chat_submit)

        self.btn_send = QPushButton("➤")
        self.btn_send.setFixedSize(34, 34)
        self.btn_send.setProperty("variant", "water")
        self.btn_send.setCursor(Qt.PointingHandCursor)
        self.btn_send.clicked.connect(self._on_chat_submit)

        self.btn_ptt = QPushButton("🎙 F2")
        self.btn_ptt.setFixedHeight(34)
        self.btn_ptt.setProperty("variant", "ai-tint")
        self.btn_ptt.setCursor(Qt.PointingHandCursor)
        self.btn_ptt.setToolTip("Nhấn giữ nút hoặc phím F2 để nói (tránh xung đột phím Space)")
        self.btn_ptt.pressed.connect(lambda: self.ptt_pressed.emit(True))
        self.btn_ptt.released.connect(lambda: self.ptt_pressed.emit(False))

        inp_row.addWidget(self.txt_chat, 1)
        inp_row.addWidget(self.btn_send)
        inp_row.addWidget(self.btn_ptt)
        body_lay.addLayout(inp_row)

        lay.addWidget(self.ai_body, 1)
        root_lay.addWidget(self.ai_card)

    # =========================================================================
    # State Sync & Interactions
    # =========================================================================
    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        self.oled_widget.set_theme(mode)
        self.tilt_bar.set_theme(mode)
        self.tank_bar.set_theme(mode)
        self.safety_bar.set_theme(mode)
        self.vu_meter.set_theme(mode)
        self.chart.set_theme(mode)
        for kc in self.kpi_cards.values():
            kc.set_theme(mode)
        self._apply_island_layout_mode()
        self._set_chart_range("LIVE" if self.chart_hours == 4.0 else ("1H" if self.chart_hours == 1.0 else ("24H" if self.chart_hours == 24.0 else "7D")), self.chart_hours or 4.0)

    def set_island_sync(self, enabled: bool) -> None:
        self.island_sync = bool(enabled)
        self._apply_island_layout_mode()

    def _apply_island_layout_mode(self) -> None:
        t = get_tokens(self.theme_mode)
        if self.island_sync:
            self.lbl_comp_title.setText("MẦM XANH · TRÊN ISLAND")
            self.btn_sync_island.setText("🔗 Thu hồi mắt")
            self.btn_sync_island.setProperty("variant", "ai-tint")
            self.companion_card.setProperty("accent", "ai")
            self.oled_widget.hide()
            self.tri_sync_strip.show()
            self.lbl_tri_left.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {t['accent_ai']};")
            self.lbl_tri_right.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {t['accent_ai']};")
            self.water_spacer.hide()
            self.audio_card.show()
            self.lbl_ai_audio_mini.hide()
        else:
            self.lbl_comp_title.setText("MẦM XANH · GƯƠNG MẶT")
            self.btn_sync_island.setText("🔗 Đưa lên Island")
            self.btn_sync_island.setProperty("variant", "water-tint")
            self.companion_card.setProperty("accent", "")
            self.oled_widget.show()
            self.tri_sync_strip.hide()
            self.water_spacer.show()
            self.audio_card.hide()
            self.lbl_ai_audio_mini.show()
        repolish(self.companion_card)
        repolish(self.btn_sync_island)

    def update_state(self, s: TelemetryState, visual: object = None) -> None:
        self._last_state = s
        t = get_tokens(self.theme_mode)

        # Companion Card
        self.lbl_speech.setText(f"“{s.speech_text}”")
        self.lbl_speech_meta.setText(f"Vừa xong · {s.speech_time} · Đồng bộ cảm biến thật")
        self.oled_widget.update_visual(
            self.config.oled_style,
            s.emotion,
            s.power_state,
            s.tilt_lr,
            s.tilt_fb,
            s.pose_state,
            visual=visual,
        )
        self.tilt_bar.update_pose(s.pose_state, s.tilt_label, s.tilt_lr, s.tilt_fb)

        # Watering Card
        if s.pump_mode == "AUTO":
            self.btn_pump_mode.setText("TỰ ĐỘNG · BẬT")
            self.btn_pump_mode.setProperty("variant", "botanical-tint")
        else:
            self.btn_pump_mode.setText("THỦ CÔNG")
            self.btn_pump_mode.setProperty("variant", "neutral")
        repolish(self.btn_pump_mode)

        if s.tank_ok:
            self.lbl_tank_badge.setText("● ĐỦ NƯỚC")
            self.lbl_tank_badge.setStyleSheet(
                f"background-color: {t['botanical_tint']}; color: {t['accent_botanical']}; border: 1px solid {t['accent_botanical']}; "
                "font-size: 10px; font-weight: 700; padding: 2px 8px; border-radius: 10px;"
            )
            self.tank_bar.set_value(s.est_pulses_left, "accent_water")
            self.lbl_pulses.setText(f"~{s.est_pulses_left} lần")
        else:
            self.lbl_tank_badge.setText("● CẠN BÌNH")
            self.lbl_tank_badge.setStyleSheet(
                f"background-color: {t['danger_tint']}; color: {t['status_danger']}; border: 1px solid {t['status_danger']}; "
                "font-size: 10px; font-weight: 700; padding: 2px 8px; border-radius: 10px;"
            )
            self.tank_bar.set_value(0, "status_danger")
            self.lbl_pulses.setText("0 lần")

        phase_vi = {
            "IDLE": "Đang nghỉ",
            "PUMPING_3S": f"Đang bơm ({s.pump_phase_remaining:.1f}s)",
            "SOAKING_2S": f"Chờ ngấm ({s.pump_phase_remaining:.1f}s)",
            "MEASURING": "Đang đo lại",
        }.get(s.pump_phase, s.pump_phase)
        self.lbl_cycles.setText(f"{s.consecutive_cycles} / 5 · {phase_vi}")
        self.safety_bar.set_value(s.consecutive_cycles, "status_danger" if s.consecutive_cycles >= 5 else "accent_water")
        self.btn_unlock_5.setVisible(s.consecutive_cycles >= 5)

        active_step = {"PUMPING_3S": 0, "SOAKING_2S": 1, "MEASURING": 2}.get(s.pump_phase, -1)
        for idx, lbl in enumerate(self._step_labels):
            if idx == active_step:
                lbl.setStyleSheet(
                    f"background-color: {t['water_tint']}; color: {t['accent_water']}; border: 1px solid {t['accent_water']}; "
                    "font-size: 10px; font-weight: 700; padding: 3px 6px; border-radius: 8px;"
                )
            else:
                lbl.setStyleSheet(
                    f"background-color: {t['bg_card']}; color: {t['text_secondary']}; border: 1px solid {t['border_subtle']}; "
                    "font-size: 10px; font-weight: 600; padding: 3px 6px; border-radius: 8px;"
                )

        if not self.slider_thr.isSliderDown():
            self.slider_thr.blockSignals(True)
            self.slider_thr.setValue(s.threshold_pct)
            self.slider_thr.blockSignals(False)
        self.lbl_thr_val.setText(f"{s.threshold_pct}%")
        self.lbl_thr_foot.setText(f"Tưới gần nhất: {s.last_watered_at} · Tự khóa >80%")

        # Context-aware Action Buttons (Solid Red E-STOP ONLY when pump is running!)
        is_pumping = s.pump_on or s.pump_phase == "PUMPING_3S"
        if is_pumping:
            self.water_card.setProperty("accent", "water")
            self.btn_water.setText(f"⏳ Đang bơm {s.pump_phase_remaining:.1f}s")
            self.btn_water.setProperty("variant", "water-tint")
            self.btn_water.setEnabled(False)
            self.btn_estop.setText("■ DỪNG KHẨN CẤP · Esc")
            self.btn_estop.setProperty("variant", "danger-solid")
        elif s.is_pump_locked:
            self.water_card.setProperty("accent", "")
            self.btn_water.setText(f"🔒 {s.lock_reason}")
            self.btn_water.setProperty("variant", "neutral")
            self.btn_water.setEnabled(False)
            self.btn_estop.setText("■ Dừng khẩn · Esc")
            self.btn_estop.setProperty("variant", "neutral")
        else:
            self.water_card.setProperty("accent", "")
            self.btn_water.setText("▶ Tưới 1 xung (3s)")
            self.btn_water.setProperty("variant", "water")
            self.btn_water.setEnabled(True)
            self.btn_estop.setText("■ Dừng khẩn · Esc")
            self.btn_estop.setProperty("variant", "neutral")
        repolish(self.water_card)
        repolish(self.btn_water)
        repolish(self.btn_estop)

        # Audio Card & AI strip
        if not self.slider_vol.isSliderDown():
            self.slider_vol.blockSignals(True)
            self.slider_vol.setValue(s.speaker_vol)
            self.slider_vol.blockSignals(False)
        self.lbl_vol.setText(f"{s.speaker_vol}%")
        self.btn_mute.setText("Bật loa" if s.speaker_muted else "Tắt tiếng")
        for mkey, mb in self._spk_mode_btns.items():
            mb.setProperty("variant", "water-tint" if s.speaker_mode == mkey else "neutral")
            repolish(mb)
        self.lbl_mic_db.setText(f"{s.mic_db:.0f} dB")
        self.vu_meter.set_rms(s.mic_rms)
        self.btn_mic_pot.setProperty("variant", "water-tint" if s.mic_source == "INMP441" else "neutral")
        self.btn_mic_pc.setProperty("variant", "water-tint" if s.mic_source == "MIC_PC" else "neutral")
        repolish(self.btn_mic_pot)
        repolish(self.btn_mic_pc)

        self.lbl_mic_ready.setText("● MIC SẴN SÀNG" if s.mic_enabled else "● MIC TẮT")
        self.lbl_mic_ready.setStyleSheet(
            f"background-color: {t['botanical_tint']}; color: {t['accent_botanical']}; border: 1px solid {t['accent_botanical']}; "
            "font-size: 9.5px; font-weight: 700; padding: 2px 8px; border-radius: 10px;"
        )
        mic_short = "Mic chậu" if s.mic_source == "INMP441" else "Mic PC"
        self.lbl_ai_audio_mini.setText(f"🔊 {'Tắt' if s.speaker_muted else f'{s.speaker_vol}%'} · {mic_short}")

        # 5 KPI Cards (5 real sensors, no AQI)
        soil_tone = "danger" if s.soil_pct > 80 or s.soil_pct < s.threshold_pct else "good"
        soil_note = (
            f"Quá ẩm (>80%) · Đã khóa tưới" if s.soil_pct > 80
            else (f"Dưới ngưỡng {s.threshold_pct}% · Cần tưới" if s.soil_pct < s.threshold_pct
                  else f"Ngưỡng {s.threshold_pct}% · Tốt (+{s.soil_pct - s.threshold_pct:.0f}%)")
        )
        self.kpi_cards["soil_pct"].set_data(f"{s.soil_pct:.0f}%", soil_note, soil_tone)
        temp_note = "Nóng" if s.temp_c >= 31 else ("Lạnh" if s.temp_c <= 18 else "Mát mẻ")
        self.kpi_cards["temp_c"].set_data(f"{s.temp_c:.1f}°C", temp_note, "warn" if s.temp_c >= 31 else "normal")
        self.kpi_cards["air_hum_pct"].set_data(f"{s.air_hum_pct:.0f}%", "Cân bằng" if 45 <= s.air_hum_pct <= 75 else "Khô/Ẩm")
        lux_note = "Tối (<10 lx)" if s.light_lux < 10 else ("Nắng nhẹ" if s.light_lux >= 250 else "Đèn phòng")
        self.kpi_cards["light_lux"].set_data(f"{s.light_lux:.0f} lx", lux_note)
        self.kpi_cards["press_hpa"].set_data(f"{s.press_hpa:.0f} hPa", "Ổn định" if s.press_trend == "STABLE" else s.press_trend)

        tank_str = "Bình đầy" if s.tank_ok else "Cạn bình"
        self.lbl_ai_ctx.setText(
            f"Đất {s.soil_pct:.0f}% · {s.temp_c:.1f}°C · {s.air_hum_pct:.0f}% · {s.light_lux:.0f} lx · {tank_str} · {s.tilt_total:.0f}°"
        )
        self.lbl_ai_status.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {t['accent_ai']};")

        if not self.chart_paused:
            self.refresh_chart()

    def refresh_chart(self) -> None:
        pts = self.db.query_telemetry(hours=self.chart_hours, limit=260)
        self.chart.set_series(pts, self.selected_metric, self._last_state.threshold_pct)

    def _on_kpi_selected(self, metric_key: str) -> None:
        self.selected_metric = metric_key
        for k, kc in self.kpi_cards.items():
            kc.set_selected(k == metric_key)
        titles = {
            "soil_pct": "DIỄN BIẾN ĐỘ ẨM ĐẤT (%)",
            "temp_c": "DIỄN BIẾN NHIỆT ĐỘ (°C)",
            "air_hum_pct": "DIỄN BIẾN ĐỘ ẨM KHÔNG KHÍ (%)",
            "light_lux": "DIỄN BIẾN CƯỜNG ĐỘ ÁNH SÁNG (LX)",
            "press_hpa": "DIỄN BIẾN ÁP SUẤT KHÍ QUYỂN (HPA)",
        }
        self.lbl_chart_title.setText(titles.get(metric_key, "DIỄN BIẾN CẢM BIẾN"))
        self.refresh_chart()

    def _set_chart_range(self, active_key: str, hours: float) -> None:
        self.chart_hours = hours
        for k, b in self._range_btns.items():
            b.setProperty("variant", "water-tint" if k == active_key else "neutral")
            repolish(b)
        self.refresh_chart()

    def _toggle_chart_pause(self) -> None:
        self.chart_paused = not self.chart_paused
        self.btn_pause_chart.setText("▶ Tiếp tục" if self.chart_paused else "⏸ Tạm dừng")
        self.btn_pause_chart.setProperty("variant", "water-tint" if self.chart_paused else "neutral")
        repolish(self.btn_pause_chart)

    def _toggle_pump_mode(self) -> None:
        nxt = "MANUAL" if self._last_state.pump_mode == "AUTO" else "AUTO"
        self.pump_mode_toggled.emit(nxt)

    def _on_thr_slider(self, val: int) -> None:
        self.lbl_thr_val.setText(f"{val}%")
        self.threshold_changed.emit(val)

    def _toggle_mute(self) -> None:
        self.speaker_changed.emit(None, not self._last_state.speaker_muted, None)

    def _toggle_ai_panel(self) -> None:
        self.ai_expanded = not self.ai_expanded
        if self.ai_expanded:
            self.ai_card.setFixedWidth(316)
            self.lbl_ai_title.show()
            self.ai_body.show()
            self.btn_ai_collapse.setText("Thu gọn ›")
        else:
            self.ai_card.setFixedWidth(74)
            self.lbl_ai_title.hide()
            self.ai_body.hide()
            self.btn_ai_collapse.setText("‹ AI")

    def _toggle_context(self) -> None:
        self.context_expanded = not self.context_expanded
        self.lbl_ai_ctx.setVisible(self.context_expanded)
        self.btn_ctx_toggle.setText("Trực tiếp ▾" if self.context_expanded else "Trực tiếp ▸")

    def _on_chat_submit(self) -> None:
        txt = self.txt_chat.text().strip()
        if not txt:
            return
        self.txt_chat.clear()
        self._send_text(txt)

    def _send_text(self, text: str) -> None:
        now_s = datetime.now().strftime("%H:%M")
        self.add_chat_message(True, text, now_s)
        self.lbl_ai_status.setText("◐ Mầm Xanh đang nghĩ...")
        self.ai_send_requested.emit(text)

    def on_ai_reply(self, payload: Dict[str, object]) -> None:
        ms = int(payload.get("latency_ms", 120))
        self.lbl_ai_status.setText(f"● Sẵn sàng · {ms}ms")
        self.add_chat_message(
            False,
            str(payload.get("text", "")),
            datetime.now().strftime("%H:%M"),
            str(payload.get("tool_chip", "")),
        )

    def add_chat_message(self, is_user: bool, text: str, ts_str: str, chip: str = "") -> None:
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(3)

        bubble = make_slot("water" if is_user else "")
        bl = QVBoxLayout(bubble)
        bl.setContentsMargins(10, 8, 10, 8)
        bl.setSpacing(5)
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("font-size: 11.5px;")
        bl.addWidget(lbl)

        if not is_user and chip:
            ch = QLabel(chip)
            ch.setStyleSheet("font-size: 9.5px; font-weight: 700; padding: 3px 8px; border-radius: 10px;")
            t = get_tokens(self.theme_mode)
            ch.setStyleSheet(
                f"background-color: {t['botanical_tint']}; color: {t['accent_botanical']}; "
                f"border: 1px solid {t['accent_botanical']}; font-size: 9.5px; font-weight: 700; padding: 3px 8px; border-radius: 10px;"
            )
            bl.addWidget(ch, 0, Qt.AlignLeft)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if is_user:
            row.addStretch(1)
            bubble.setMaximumWidth(240)
            row.addWidget(bubble)
        else:
            row.addWidget(bubble, 1)
        wl.addLayout(row)

        meta = QLabel(f"{'Bạn' if is_user else 'Mầm Xanh'} · {ts_str}")
        meta.setProperty("mono", "true")
        meta.setProperty("muted", "true")
        meta.setStyleSheet("font-size: 9.5px;")
        meta.setAlignment(Qt.AlignRight if is_user else Qt.AlignLeft)
        wl.addWidget(meta)

        self.chat_lay.insertWidget(self.chat_lay.count() - 1, wrap)
        self.chat_scroll.verticalScrollBar().setValue(self.chat_scroll.verticalScrollBar().maximum())

"""Dedicated Simulator Drawer/Dialog (keeps developer test controls off the Home Dashboard)."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..hardware_service import HardwareService
from ..oled_engine import ALL_EXPRS, EXPR_LABELS, STYLE_NAMES, STYLE_ORDER
from .widgets import make_slot


class SimulatorDialog(QDialog):
    """Demo & QA Simulator for testing soil dryness, tank empty, pot tilt 90°/180°, tap/shake, and OLED styles."""

    def __init__(self, hw: HardwareService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.hw = hw
        self.setWindowTitle("Bảng Giả Lập Kịch Bản Demo (A.Plant)")
        self.setFixedWidth(480)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)

        # 1. Sensors & Watering
        s_slot = make_slot()
        sl = QVBoxLayout(s_slot)
        sl.setContentsMargins(12, 10, 12, 10)
        sl.setSpacing(8)
        sl.addWidget(QLabel("1. GIẢ LẬP CẢM BIẾN & BÌNH NƯỚC"))

        g1 = QGridLayout()
        g1.addWidget(QLabel("Độ ẩm đất (%):"), 0, 0)
        self.sl_soil = QSlider(Qt.Horizontal)
        self.sl_soil.setRange(5, 95)
        self.sl_soil.setValue(int(hw.state.soil_pct))
        self.sl_soil.valueChanged.connect(lambda v: setattr(self.hw.state, "soil_pct", float(v)))
        g1.addWidget(self.sl_soil, 0, 1)

        g1.addWidget(QLabel("Nhiệt độ (°C):"), 1, 0)
        self.sl_temp = QSlider(Qt.Horizontal)
        self.sl_temp.setRange(15, 40)
        self.sl_temp.setValue(int(hw.state.temp_c))
        self.sl_temp.valueChanged.connect(lambda v: setattr(self.hw.state, "temp_c", float(v)))
        g1.addWidget(self.sl_temp, 1, 1)

        g1.addWidget(QLabel("Ánh sáng (Lux):"), 2, 0)
        self.sl_lux = QSlider(Qt.Horizontal)
        self.sl_lux.setRange(0, 1000)
        self.sl_lux.setValue(int(hw.state.light_lux))
        self.sl_lux.valueChanged.connect(lambda v: setattr(self.hw.state, "light_lux", float(v)))
        g1.addWidget(self.sl_lux, 2, 1)
        sl.addLayout(g1)

        btn_row1 = QHBoxLayout()
        b_dry = QPushButton("Giả lập Đất khô (28%)")
        b_dry.clicked.connect(lambda: self._set_soil(28))
        b_wet = QPushButton("Giả lập Úng (88%)")
        b_wet.clicked.connect(lambda: self._set_soil(88))
        b_empty = QPushButton("Báo Cạn bình")
        b_empty.setProperty("variant", "danger-tint")
        b_empty.clicked.connect(self._toggle_empty)
        btn_row1.addWidget(b_dry)
        btn_row1.addWidget(b_wet)
        btn_row1.addWidget(b_empty)
        sl.addLayout(btn_row1)
        lay.addWidget(s_slot)

        # 2. MPU-6050 Motion & Tilt
        m_slot = make_slot()
        ml = QVBoxLayout(m_slot)
        ml.setContentsMargins(12, 10, 12, 10)
        ml.setSpacing(8)
        ml.addWidget(QLabel("2. GIẢ LẬP CHUYỂN ĐỘNG & TƯ THẾ MPU-6050"))

        r_mpu1 = QHBoxLayout()
        b_tap = QPushButton("👆 Gõ nhẹ (Tap)")
        b_tap.clicked.connect(lambda: self.hw.simulate_tap(False))
        b_dtap = QPushButton("💖 Xoa đầu (Double)")
        b_dtap.clicked.connect(lambda: self.hw.simulate_tap(True))
        b_shake = QPushButton("💫 Lắc mạnh (Dizzy)")
        b_shake.clicked.connect(self.hw.simulate_shake)
        r_mpu1.addWidget(b_tap)
        r_mpu1.addWidget(b_dtap)
        r_mpu1.addWidget(b_shake)
        ml.addLayout(r_mpu1)

        r_mpu2 = QHBoxLayout()
        b_up = QPushButton("↑ Thẳng 0°")
        b_up.clicked.connect(self.hw.tare_mpu)
        b_tilt = QPushButton("↙ Nghiêng 24°")
        b_tilt.clicked.connect(lambda: self.hw.simulate_tilt(-24.0, 4.0))
        b_fall = QPushButton("⚠ Ngã 88°")
        b_fall.setProperty("variant", "danger-tint")
        b_fall.clicked.connect(lambda: self.hw.simulate_tilt(88.0, 0.0))
        b_flip = QPushButton("🙃 Lật 180°")
        b_flip.setProperty("variant", "danger-solid")
        b_flip.clicked.connect(lambda: self.hw.simulate_tilt(178.0, 0.0))
        r_mpu2.addWidget(b_up)
        r_mpu2.addWidget(b_tilt)
        r_mpu2.addWidget(b_fall)
        r_mpu2.addWidget(b_flip)
        ml.addLayout(r_mpu2)
        lay.addWidget(m_slot)

        # 3. OLED Style & Expression Override
        o_slot = make_slot()
        ol = QVBoxLayout(o_slot)
        ol.setContentsMargins(12, 10, 12, 10)
        ol.setSpacing(8)
        ol.addWidget(QLabel("3. THỬ NGHIỆM KIỂU MẮT & BIỂU CẢM (ĐỒNG BỘ ISLAND)"))
        og = QGridLayout()
        og.addWidget(QLabel("Loài linh vật:"), 0, 0)
        self.cmb_style = QComboBox()
        for sk in STYLE_ORDER:
            self.cmb_style.addItem(STYLE_NAMES.get(sk, sk.upper()), sk)
        self.cmb_style.setCurrentIndex(max(0, self.cmb_style.findData(hw.config.oled_style)))
        self.cmb_style.currentIndexChanged.connect(self._on_style_change)
        og.addWidget(self.cmb_style, 0, 1)

        og.addWidget(QLabel("Thử biểu cảm:"), 1, 0)
        self.cmb_expr = QComboBox()
        for ex in ALL_EXPRS:
            self.cmb_expr.addItem(EXPR_LABELS[ex], ex)
        self.cmb_expr.currentIndexChanged.connect(self._on_expr_test)
        og.addWidget(self.cmb_expr, 1, 1)
        ol.addLayout(og)
        lay.addWidget(o_slot)

    def _set_soil(self, pct: int) -> None:
        self.sl_soil.setValue(pct)
        self.hw.state.soil_pct = float(pct)

    def _toggle_empty(self) -> None:
        self.hw.state.tank_ok = False
        self.hw.state.est_pulses_left = 0

    def _on_style_change(self) -> None:
        self.hw.config.oled_style = str(self.cmb_style.currentData())
        self.hw.config.save()

    def _on_expr_test(self) -> None:
        ex = str(self.cmb_expr.currentData()).upper()
        self.hw.set_temporary_emotion(ex, 4.0)

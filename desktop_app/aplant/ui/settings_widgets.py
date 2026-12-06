"""Reusable Figma v2 Settings widgets (ToggleSwitch, StepperSlot, SegmentedPillBar, SubTabButton, JsonConsoleDialog)."""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..hardware_service import HardwareService
from ..models import I2CDeviceInfo
from ..theme import get_tokens
from .widgets import make_slot, repolish


class ToggleSwitch(QAbstractButton):
    """44x24 pill toggle switch matching Figma v2 Settings."""

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.theme_mode = "light"
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(44, 24)
        self.setCursor(Qt.PointingHandCursor)

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        self.update()

    def sizeHint(self):  # type: ignore[override]
        return self.minimumSize()

    def paintEvent(self, event: Any) -> None:
        t = get_tokens(self.theme_mode)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        track_col = t["accent_botanical"] if self.isChecked() else t["border_slot"]
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(track_col))
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2.0, h / 2.0)

        knob_d = h - 6
        knob_x = (w - knob_d - 3) if self.isChecked() else 3
        p.setBrush(QColor(t["bg_card"] if self.theme_mode == "light" else "#FFFFFF"))
        p.drawEllipse(QRectF(knob_x, 3, knob_d, knob_d))


class BadgeLabel(QLabel):
    """Rounded pill badge for card headers and status indicators."""

    def __init__(self, text: str = "", variant: str = "neutral", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self.setProperty("badge", "true")
        self.setProperty("variant", variant)
        self.setAlignment(Qt.AlignCenter)

    def set_variant(self, variant: str, text: Optional[str] = None) -> None:
        if text is not None:
            self.setText(text)
        self.setProperty("variant", variant)
        repolish(self)


class StepperSlot(QFrame):
    """Slot card with title label and [-] value [+] stepper row."""

    value_changed = Signal(object)

    def __init__(
        self,
        title: str,
        value: float | int,
        min_val: float | int,
        max_val: float | int,
        step: float | int = 1,
        formatter: Optional[Callable[[Any], str]] = None,
        is_float: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("slot", "true")
        self._is_float = is_float
        self._min = float(min_val) if is_float else int(min_val)
        self._max = float(max_val) if is_float else int(max_val)
        self._step = float(step) if is_float else int(step)
        self._value: float | int = float(value) if is_float else int(value)
        self._formatter = formatter or (lambda v: f"{v:.1f}" if is_float else str(v))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(6)

        self.lbl_title = QLabel(title)
        self.lbl_title.setProperty("secondary", "true")
        self.lbl_title.setStyleSheet("font-size: 11px; font-weight: 600;")
        lay.addWidget(self.lbl_title)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_minus = QPushButton("−")
        self.btn_minus.setProperty("stepper", "true")
        self.btn_minus.setCursor(Qt.PointingHandCursor)
        self.btn_minus.clicked.connect(lambda: self._nudge(-1))

        self.lbl_val = QLabel()
        self.lbl_val.setProperty("mono", "true")
        self.lbl_val.setAlignment(Qt.AlignCenter)
        self.lbl_val.setStyleSheet("font-size: 12.5px; font-weight: 700;")

        self.btn_plus = QPushButton("+")
        self.btn_plus.setProperty("stepper", "true")
        self.btn_plus.setCursor(Qt.PointingHandCursor)
        self.btn_plus.clicked.connect(lambda: self._nudge(1))

        row.addWidget(self.btn_minus)
        row.addWidget(self.lbl_val, 1)
        row.addWidget(self.btn_plus)
        lay.addLayout(row)

        self._refresh_label()

    def value(self) -> float | int:
        return self._value

    def set_value(self, val: float | int, emit: bool = False) -> None:
        if self._is_float:
            clamped: float | int = round(max(float(self._min), min(float(self._max), float(val))), 2)
        else:
            clamped = int(max(int(self._min), min(int(self._max), round(float(val)))))
        self._value = clamped
        self._refresh_label()
        if emit:
            self.value_changed.emit(self._value)

    def _nudge(self, direction: int) -> None:
        nxt = self._value + direction * self._step
        self.set_value(nxt, emit=True)

    def _refresh_label(self) -> None:
        self.lbl_val.setText(self._formatter(self._value))


class SegmentedPillBar(QWidget):
    """Horizontal segmented pill selector matching Figma v2 option groups."""

    selection_changed = Signal(str)

    def __init__(
        self,
        options: Sequence[Tuple[str, str]],
        tone: str = "botanical",
        selected: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._tone = tone
        self._buttons: Dict[str, QPushButton] = {}
        self._labels: Dict[str, str] = {}
        self._selected = selected or (options[0][0] if options else "")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        for key, label in options:
            self._labels[key] = label
            btn = QPushButton(label)
            btn.setProperty("segBtn", "true")
            btn.setProperty("tone", tone)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            btn.clicked.connect(lambda _c=False, k=key: self.set_selected(k, emit=True))
            lay.addWidget(btn, 1)
            self._buttons[key] = btn

        self.set_selected(self._selected, emit=False)

    def current_key(self) -> str:
        return self._selected

    def set_selected(self, key: str, emit: bool = False) -> None:
        if key not in self._buttons and self._buttons:
            key = next(iter(self._buttons.keys()))
        self._selected = key
        for k, btn in self._buttons.items():
            active = k == key
            btn.setText(f"● {self._labels[k]}" if active else self._labels[k])
            btn.setProperty("active", "true" if active else "false")
            repolish(btn)
        if emit:
            self.selection_changed.emit(key)


class SettingsSubTabButton(QFrame):
    """Left column sub-tab navigation item for Settings Page."""

    clicked = Signal(int)

    def __init__(self, index: int, title: str, subtitle: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.index = index
        self.theme_mode = "light"
        self._active = False
        self.setProperty("subTab", "true")
        self.setProperty("active", "false")
        self.setCursor(Qt.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(10)

        self.lbl_dot = QLabel("●")
        self.lbl_dot.setFixedWidth(12)
        self.lbl_dot.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        lay.addWidget(self.lbl_dot)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet("font-size: 12px; font-weight: 700;")
        self.lbl_sub = QLabel(subtitle)
        self.lbl_sub.setProperty("muted", "true")
        self.lbl_sub.setStyleSheet("font-size: 10.5px;")
        text_col.addWidget(self.lbl_title)
        text_col.addWidget(self.lbl_sub)
        lay.addLayout(text_col, 1)

        self._refresh_colors()

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        self._refresh_colors()

    def set_active(self, active: bool) -> None:
        self._active = active
        self.setProperty("active", "true" if active else "false")
        repolish(self)
        self._refresh_colors()

    def _refresh_colors(self) -> None:
        t = get_tokens(self.theme_mode)
        if self._active:
            self.lbl_dot.setStyleSheet(f"color: {t['accent_botanical']}; font-size: 10px; padding-top: 2px;")
            self.lbl_title.setStyleSheet(f"color: {t['accent_botanical']}; font-size: 12px; font-weight: 700;")
        else:
            self.lbl_dot.setStyleSheet(f"color: {t['border_slot']}; font-size: 9px; padding-top: 2px;")
            self.lbl_title.setStyleSheet(f"color: {t['text_primary']}; font-size: 12px; font-weight: 700;")

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.index)
        super().mousePressEvent(event)


class JsonConsoleDialog(QDialog):
    """Lightweight Live JSON Inspector, Command Console & I2C quick scanner opened from Settings Tab 5."""

    def __init__(self, hw: HardwareService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.hw = hw
        self.active_channel = "UPLINK"
        self.paused = False
        self._logs: Dict[str, List[str]] = {"UPLINK": [], "EVENT": [], "ACK": []}

        self.setWindowTitle("Console JSON & Chẩn đoán Bus I2C")
        self.resize(780, 560)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # Quick I2C health bar
        i2c_slot = make_slot()
        il = QVBoxLayout(i2c_slot)
        il.setContentsMargins(12, 10, 12, 10)
        il.setSpacing(6)
        ih = QHBoxLayout()
        lbl_i2c = QLabel("BUS I2C PHẦN CỨNG (6 ĐỊA CHỈ)")
        lbl_i2c.setProperty("sectionTitle", "true")
        btn_scan = QPushButton("🔍 Quét lại I2C")
        btn_scan.setProperty("pill", "true")
        btn_scan.setProperty("variant", "water-tint")
        btn_scan.setCursor(Qt.PointingHandCursor)
        btn_scan.clicked.connect(self.hw.scan_i2c)
        ih.addWidget(lbl_i2c)
        ih.addStretch(1)
        ih.addWidget(btn_scan)
        il.addLayout(ih)

        self.i2c_grid = QGridLayout()
        self.i2c_grid.setSpacing(6)
        self._i2c_labels: List[QLabel] = []
        for idx, dev in enumerate(self.hw._default_i2c()):
            lbl = QLabel(self._format_dev(dev))
            lbl.setProperty("mono", "true")
            lbl.setStyleSheet("font-size: 10.5px;")
            self.i2c_grid.addWidget(lbl, idx // 2, idx % 2)
            self._i2c_labels.append(lbl)
        il.addLayout(self.i2c_grid)
        lay.addWidget(i2c_slot)

        # Channel pills + pause
        ch_row = QHBoxLayout()
        ch_row.setSpacing(6)
        self._ch_btns: Dict[str, QPushButton] = {}
        for ch, lbl in (("UPLINK", "Uplink Telemetry"), ("EVENT", "Event Push"), ("ACK", "Downlink ACK")):
            b = QPushButton(lbl)
            b.setProperty("pill", "true")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, c=ch: self._set_channel(c))
            ch_row.addWidget(b)
            self._ch_btns[ch] = b
        ch_row.addStretch(1)
        self.btn_pause = QPushButton("⏸ Tạm dừng")
        self.btn_pause.setProperty("pill", "true")
        self.btn_pause.setCursor(Qt.PointingHandCursor)
        self.btn_pause.clicked.connect(self._toggle_pause)
        ch_row.addWidget(self.btn_pause)
        lay.addLayout(ch_row)

        self.txt_console = QPlainTextEdit()
        self.txt_console.setReadOnly(True)
        self.txt_console.setMaximumBlockCount(150)
        self.txt_console.setStyleSheet("font-family: 'JetBrains Mono', Consolas, monospace; font-size: 10.5px;")
        lay.addWidget(self.txt_console, 1)

        cmd_row = QHBoxLayout()
        cmd_row.setSpacing(8)
        self.txt_cmd = QLineEdit()
        self.txt_cmd.setPlaceholderText("Gửi lệnh Serial/TCP (ví dụ: TEL_NOW, I2C_SCAN, WATER:3)...")
        self.txt_cmd.returnPressed.connect(self._send_cmd)
        btn_send = QPushButton("Gửi lệnh")
        btn_send.setProperty("variant", "water")
        btn_send.setCursor(Qt.PointingHandCursor)
        btn_send.clicked.connect(self._send_cmd)
        cmd_row.addWidget(self.txt_cmd, 1)
        cmd_row.addWidget(btn_send)
        lay.addLayout(cmd_row)

        self.hw.packet_logged.connect(self._on_packet)
        self.hw.i2c_scanned.connect(self._on_i2c_scanned)
        self._set_channel("UPLINK")

    @staticmethod
    def _format_dev(dev: I2CDeviceInfo) -> str:
        mark = "● ACK" if dev.ack else "✕ NACK"
        return f"{dev.address} · {dev.name} ({mark} · {dev.latency_ms:.1f}ms)"

    def _on_i2c_scanned(self, devices: List[I2CDeviceInfo]) -> None:
        for idx, dev in enumerate(devices[: len(self._i2c_labels)]):
            self._i2c_labels[idx].setText(self._format_dev(dev))

    def _on_packet(self, channel: str, payload: Dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False)
        buf = self._logs.setdefault(channel, [])
        buf.append(line)
        if len(buf) > 100:
            del buf[:-100]
        if channel == self.active_channel and not self.paused:
            self.txt_console.appendPlainText(line)

    def _set_channel(self, ch: str) -> None:
        self.active_channel = ch
        for k, b in self._ch_btns.items():
            b.setProperty("variant", "water-tint" if k == ch else "neutral")
            repolish(b)
        self.txt_console.setPlainText("\n".join(self._logs.get(ch, [])))

    def _toggle_pause(self) -> None:
        self.paused = not self.paused
        self.btn_pause.setText("▶ Tiếp tục" if self.paused else "⏸ Tạm dừng")

    def _send_cmd(self) -> None:
        cmd = self.txt_cmd.text().strip()
        if not cmd:
            return
        self.txt_cmd.clear()
        self.hw.send_raw_line(cmd)

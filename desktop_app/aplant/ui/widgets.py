"""Custom Figma-matched PySide6 widgets: Dual OLED, MPU Tilt Bar, KPI Card, Live Chart, VU Meter, 3D Cube."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..eye_theme_engine import ResolvedEyeVisual
from ..oled_engine import get_oled_library, map_emotion_to_expr
from ..theme import get_tokens


def _safe_color(hex_str: str, fallback: str = "#FFFFFF") -> QColor:
    c = QColor(str(hex_str or "").strip())
    return c if c.isValid() else QColor(fallback)


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def make_card(accent: str = "") -> QFrame:
    f = QFrame()
    f.setProperty("card", "true")
    if accent:
        f.setProperty("accent", accent)
    return f


def make_slot(accent: str = "") -> QFrame:
    f = QFrame()
    f.setProperty("slot", "true")
    if accent:
        f.setProperty("accent", accent)
    return f


class DualOledWidget(QFrame):
    """Displays 2x OLED (64x128) eyes matching Island Aura style with bottom Aurora & Glow-Up."""

    pet_clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.theme_mode = "light"
        self.style_key = "aura"
        self.expr_key = "normal"
        self.tilt_lr = 0.0
        self.tilt_fb = 0.0
        self.pose_state = "UPRIGHT"
        self.animated = True
        self._frame_idx = 0
        self._blink_phase = 0
        self._visual: Optional[ResolvedEyeVisual] = None
        self._last_glow_seq = 0
        self._glow_up_amp = 0.0

        self.setMinimumHeight(208)
        self.setMaximumHeight(216)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Nhấn vào mặt để cưng nựng Mầm Xanh")

        self._timer = QTimer(self)
        self._timer.setInterval(95)
        self._timer.timeout.connect(self._advance)
        self._timer.start()

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        self.update()

    def trigger_glow_up(self) -> None:
        self._glow_up_amp = 1.0
        self.update()

    def update_visual(
        self,
        style: str,
        emotion: str,
        power_state: str,
        tilt_lr: float,
        tilt_fb: float,
        pose_state: str,
        visual: Optional[ResolvedEyeVisual] = None,
    ) -> None:
        if visual is not None:
            self._visual = visual
            new_expr = visual.expression
            if visual.glow_up_seq != self._last_glow_seq:
                self._last_glow_seq = visual.glow_up_seq
                if visual.glow_up and new_expr != "sleep":
                    self._glow_up_amp = 1.0
        else:
            new_expr = map_emotion_to_expr(emotion, power_state)

        if new_expr != self.expr_key or style != self.style_key:
            self._frame_idx = 0
        self.style_key = style or "aura"
        self.expr_key = new_expr
        self.tilt_lr = tilt_lr
        self.tilt_fb = tilt_fb
        self.pose_state = pose_state
        self.update()

    def _advance(self) -> None:
        self._frame_idx += 1
        self._blink_phase = (self._blink_phase + 1) % 42
        if self._glow_up_amp > 0.0:
            self._glow_up_amp = max(0.0, self._glow_up_amp - 0.10)
        self.update()

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.LeftButton:
            self.pet_clicked.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event: Any) -> None:
        t = get_tokens(self.theme_mode)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        w, h = self.width(), self.height()
        gap = 12
        panel_w = (w - gap) / 2.0
        panel_h = float(h)

        vis = self._visual or ResolvedEyeVisual(expression=self.expr_key)
        eye_col = _safe_color(vis.eye_color, "#FFFFFF")
        glow_col = _safe_color(vis.glow_color, "#38BDF8")
        aur_l = _safe_color(vis.aurora_left, "#14B8FF")
        aur_m = _safe_color(vis.aurora_mid, "#2563EB")
        aur_r = _safe_color(vis.aurora_right, "#6D28D9")
        glow_int = max(0.1, min(1.6, float(vis.glow_intensity)))
        amp = self._glow_up_amp

        dx = max(-8.0, min(8.0, (self.tilt_lr / 45.0) * 8.0))
        dy = max(-6.0, min(6.0, (self.tilt_fb / 45.0) * 6.0))
        lib = get_oled_library()
        fl, fr, _ = lib.get_frames(self.style_key, self.expr_key, animated=self.animated)

        for idx, (px, label) in enumerate([(0.0, "MẮT TRÁI"), (panel_w + gap, "MẮT PHẢI")]):
            rect = QRectF(px + 1.5, 1.5, panel_w - 3.0, panel_h - 3.0)
            clip_path = QPainterPath()
            clip_path.addRoundedRect(rect, 14, 14)

            # 1. Deep OLED black base + bottom-up 3-stop Aurora gradient
            p.save()
            p.setClipPath(clip_path)
            p.fillRect(rect, QColor("#02050B"))

            if self.expr_key != "sleep":
                aur_alpha = int(min(255, max(28, (glow_int + 0.55 * amp) * 215)))
                c_l = QColor(aur_l.red(), aur_l.green(), aur_l.blue(), aur_alpha)
                c_m = QColor(aur_m.red(), aur_m.green(), aur_m.blue(), aur_alpha)
                c_r = QColor(aur_r.red(), aur_r.green(), aur_r.blue(), aur_alpha)

                aur_grad = QLinearGradient(rect.bottomLeft(), rect.bottomRight())
                aur_grad.setColorAt(0.0, c_l)
                aur_grad.setColorAt(0.5, c_m)
                aur_grad.setColorAt(1.0, c_r)
                p.fillRect(rect, aur_grad)

                # Smooth top-to-bottom dark vignette mask matching Island Aurora
                fade = QLinearGradient(rect.topLeft(), rect.bottomLeft())
                fade.setColorAt(0.0, QColor(2, 5, 11, 255))
                fade.setColorAt(0.42, QColor(2, 5, 11, 224))
                fade.setColorAt(0.75, QColor(3, 7, 18, 92))
                fade.setColorAt(1.0, QColor(3, 7, 18, 10))
                p.fillRect(rect, fade)
            p.restore()

            # 2. Panel border with Glow-Up pulse
            if self.pose_state in ("TIPPED_VERTICAL", "UPSIDE_DOWN"):
                border_col = QColor(t["status_danger"])
            elif amp > 0.05:
                border_col = glow_col
            else:
                border_col = QColor(t["border_active"])
            p.setPen(QPen(border_col, 1.6 + 1.6 * amp))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect, 14, 14)

            eye_rect = QRectF(rect.x() + 14, rect.y() + 14, rect.width() - 28, rect.height() - 44)
            frames = fl if idx == 0 else fr
            use_img = lib.available and frames and self.style_key != "aura"

            p.save()
            if self.pose_state == "UPSIDE_DOWN":
                p.translate(eye_rect.center())
                p.rotate(180)
                p.translate(-eye_rect.center())
            elif abs(self.tilt_lr) > 4:
                p.translate(eye_rect.center())
                p.rotate(max(-22.0, min(22.0, self.tilt_lr * 0.45)))
                p.translate(-eye_rect.center())

            if amp > 0.01 and self.expr_key != "sleep":
                pop = 1.0 + 0.14 * math.sin(math.pi * amp)
                p.translate(eye_rect.center())
                p.scale(pop, pop)
                p.translate(-eye_rect.center())

                bloom = QRadialGradient(eye_rect.center(), max(eye_rect.width(), eye_rect.height()) * 0.65)
                bloom.setColorAt(0.0, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), int(145 * amp)))
                bloom.setColorAt(1.0, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), 0))
                p.setBrush(bloom)
                p.setPen(Qt.NoPen)
                p.drawEllipse(eye_rect)

            if self.expr_key == "sleep":
                p.setPen(QPen(QColor("#334155"), 3, Qt.SolidLine, Qt.RoundCap))
                cy = eye_rect.center().y()
                p.drawLine(QPointF(eye_rect.x() + 24, cy), QPointF(eye_rect.right() - 24, cy))
            elif use_img:
                img = frames[self._frame_idx % len(frames)]
                target = QRectF(
                    eye_rect.center().x() - 32 + dx,
                    eye_rect.center().y() - 64 + dy,
                    64,
                    128,
                )
                p.drawImage(target, img)
            else:
                self._draw_vector_eye(p, eye_rect, idx == 0, dx, dy, eye_col, glow_col, glow_int + 0.45 * amp)
            p.restore()

            p.setPen(QColor(t["oled_label"]))
            p.setFont(QFont("JetBrains Mono", 9, QFont.Bold))
            p.drawText(QRectF(rect.x(), rect.bottom() - 24, rect.width(), 18), Qt.AlignCenter, label)

    @staticmethod
    def _stroke_glow(p: QPainter, path: QPainterPath, eye_col: QColor, glow_col: QColor, width: float, glow_int: float) -> None:
        a1 = int(min(130, 52 * glow_int))
        a2 = int(min(180, 105 * glow_int))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(glow_col.red(), glow_col.green(), glow_col.blue(), a1), width + 10.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)
        p.setPen(QPen(QColor(glow_col.red(), glow_col.green(), glow_col.blue(), a2), width + 4.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)
        p.setPen(QPen(eye_col, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)

    @staticmethod
    def _draw_capsule_eye(p: QPainter, cx: float, cy: float, w: float, h: float, eye_col: QColor, glow_col: QColor, glow_int: float) -> None:
        rad = min(w, h) * 0.5
        halo_r = max(w, h) * 0.95
        rg = QRadialGradient(QPointF(cx, cy), halo_r)
        rg.setColorAt(0.0, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), int(min(200, 120 * glow_int))))
        rg.setColorAt(0.55, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), int(min(110, 48 * glow_int))))
        rg.setColorAt(1.0, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), 0))
        p.setPen(Qt.NoPen)
        p.setBrush(rg)
        p.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

        p.setBrush(eye_col)
        p.drawRoundedRect(QRectF(cx - w / 2.0, cy - h / 2.0, w, h), rad, rad)

    def _draw_vector_eye(
        self,
        p: QPainter,
        r: QRectF,
        is_left: bool,
        dx: float,
        dy: float,
        eye_col: QColor,
        glow_col: QColor,
        glow_int: float,
    ) -> None:
        cx, cy = r.center().x() + dx, r.center().y() + dy

        if self.expr_key == "happy":
            path = QPainterPath()
            path.moveTo(cx - 18, cy + 7)
            path.quadTo(cx, cy - 20, cx + 18, cy + 7)
            self._stroke_glow(p, path, eye_col, glow_col, 7.0, glow_int)
        elif self.expr_key == "wink":
            if is_left:
                self._draw_capsule_eye(p, cx, cy, 26.0, 42.0, eye_col, glow_col, glow_int)
            else:
                path = QPainterPath()
                path.moveTo(cx - 18, cy + 5)
                path.quadTo(cx, cy - 16, cx + 18, cy + 5)
                self._stroke_glow(p, path, eye_col, glow_col, 6.5, glow_int)
        elif self.expr_key == "love":
            scale = 1.0 + 0.08 * math.sin(self._frame_idx * 0.45)
            s = 19 * scale
            hp = QPainterPath()
            hp.moveTo(cx, cy + s * 0.85)
            hp.cubicTo(cx - s * 1.4, cy - s * 0.1, cx - s * 0.8, cy - s * 1.15, cx, cy - s * 0.35)
            hp.cubicTo(cx + s * 0.8, cy - s * 1.15, cx + s * 1.4, cy - s * 0.1, cx, cy + s * 0.85)
            rg = QRadialGradient(QPointF(cx, cy), s * 1.9)
            rg.setColorAt(0.0, QColor(244, 63, 94, int(min(180, 125 * glow_int))))
            rg.setColorAt(1.0, QColor(244, 63, 94, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(rg)
            p.drawEllipse(QPointF(cx, cy), s * 1.9, s * 1.9)
            p.setBrush(QColor("#F43F5E"))
            p.drawPath(hp)
        elif self.expr_key == "starry":
            s = 20.0 + 1.8 * math.sin(self._frame_idx * 0.4)
            sp = QPainterPath()
            sp.moveTo(cx, cy - s)
            sp.quadTo(cx, cy, cx + s, cy)
            sp.quadTo(cx, cy, cx, cy + s)
            sp.quadTo(cx, cy, cx - s, cy)
            sp.quadTo(cx, cy, cx, cy - s)
            rg = QRadialGradient(QPointF(cx, cy), s * 1.8)
            rg.setColorAt(0.0, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), 135))
            rg.setColorAt(1.0, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), 0))
            p.setPen(Qt.NoPen)
            p.setBrush(rg)
            p.drawEllipse(QPointF(cx, cy), s * 1.8, s * 1.8)
            p.setBrush(eye_col)
            p.drawPath(sp)
        elif self.expr_key == "thinking":
            self._draw_capsule_eye(p, cx, cy, 28.0, 12.0, eye_col, glow_col, glow_int)
            dot_idx = (self._frame_idx // 3) % 3
            for di in range(3):
                alpha = 230 if di == dot_idx else 80
                p.setBrush(QColor(glow_col.red(), glow_col.green(), glow_col.blue(), alpha))
                p.drawEllipse(QPointF(cx - 12 + di * 12, cy + 20), 2.8, 2.8)
        elif self.expr_key == "thirsty":
            path = QPainterPath()
            if is_left:
                path.moveTo(cx - 15, cy - 13)
                path.quadTo(cx + 10, cy, cx - 15, cy + 13)
            else:
                path.moveTo(cx + 15, cy - 13)
                path.quadTo(cx - 10, cy, cx + 15, cy + 13)
            self._stroke_glow(p, path, eye_col, glow_col, 6.0, glow_int)
        elif self.expr_key == "dizzy":
            p.setPen(QPen(QColor(glow_col.red(), glow_col.green(), glow_col.blue(), 170), 4.2, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), 20, 20)
            ang = self._frame_idx * 0.45 * (1 if is_left else -1)
            p.setPen(Qt.NoPen)
            p.setBrush(eye_col)
            p.drawEllipse(QPointF(cx + 8 * math.cos(ang), cy + 8 * math.sin(ang)), 6.5, 6.5)
        elif self.expr_key == "sad":
            self._draw_capsule_eye(p, cx, cy - 4, 28.0, 24.0, eye_col, glow_col, glow_int)
            p.setBrush(QColor("#38BDF8"))
            drop_y = cy + 16 + (self._frame_idx % 8) * 2
            p.drawEllipse(QPointF(cx - 6 if is_left else cx + 6, drop_y), 4.0, 5.5)
        elif self.expr_key == "angry":
            self._draw_capsule_eye(p, cx, cy + 3, 28.0, 26.0, eye_col, glow_col, glow_int)
            brow = QPainterPath()
            if is_left:
                brow.moveTo(cx - 18, cy - 18)
                brow.lineTo(cx + 16, cy - 7)
            else:
                brow.moveTo(cx + 18, cy - 18)
                brow.lineTo(cx - 16, cy - 7)
            p.setPen(QPen(QColor("#02050B"), 7.0, Qt.SolidLine, Qt.RoundCap))
            p.drawPath(brow)
        else:
            # Normal / Listening Island Aura glowing pill eye with natural blink
            is_blink = self._blink_phase in (40, 41)
            eh = 6.0 if is_blink else 42.0
            self._draw_capsule_eye(p, cx, cy, 26.0, eh, eye_col, glow_col, glow_int)


class MpuTiltBarWidget(QFrame):
    """Displays pose badge + horizontal/vertical balance bars matching Figma 147:794."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.theme_mode = "light"
        self.tilt_lr = 0.0
        self.tilt_fb = 0.0
        self.pose_state = "UPRIGHT"
        self.setFixedHeight(40)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(10)

        self.lbl_badge = QLabel("↑ Cân bằng · 0°")
        self.lbl_badge.setProperty("mono", "true")
        lay.addWidget(self.lbl_badge)
        lay.addStretch(1)

        bars_col = QVBoxLayout()
        bars_col.setSpacing(3)
        self.axis_lr = _AxisLineWidget("Ngang")
        self.axis_fb = _AxisLineWidget("Dọc")
        bars_col.addWidget(self.axis_lr)
        bars_col.addWidget(self.axis_fb)
        lay.addLayout(bars_col)
        self.set_theme("light")

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        t = get_tokens(mode)
        self.setStyleSheet(
            f"MpuTiltBarWidget {{ background-color: {t['bg_elevated']}; border-radius: 10px; }}"
        )
        self.axis_lr.set_theme(mode)
        self.axis_fb.set_theme(mode)
        self._apply_badge_style()

    def update_pose(self, pose_state: str, tilt_label: str, tilt_lr: float, tilt_fb: float) -> None:
        self.pose_state = pose_state
        self.tilt_lr = tilt_lr
        self.tilt_fb = tilt_fb
        prefix = "⚠ " if pose_state in ("TIPPED_VERTICAL", "UPSIDE_DOWN") else ("↙ " if pose_state != "UPRIGHT" else "↑ ")
        self.lbl_badge.setText(f"{prefix}{tilt_label}")
        self.axis_lr.set_value(tilt_lr, pose_state)
        self.axis_fb.set_value(tilt_fb, pose_state)
        self._apply_badge_style()

    def _apply_badge_style(self) -> None:
        t = get_tokens(self.theme_mode)
        if self.pose_state in ("TIPPED_VERTICAL", "UPSIDE_DOWN"):
            bg, fg, bd = t["danger_tint"], t["status_danger"], t["status_danger"]
        elif self.pose_state in ("TILT_LR", "TILT_FB"):
            bg, fg, bd = t["warn_tint"], t["status_warn"], t["status_warn"]
        else:
            bg, fg, bd = t["botanical_tint"], t["accent_botanical"], t["accent_botanical"]
        self.lbl_badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {bd}; "
            f"border-radius: 11px; padding: 3px 9px; font-size: 10.5px; font-weight: 700;"
        )


class _AxisLineWidget(QWidget):
    def __init__(self, label: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.label = label
        self.val = 0.0
        self.pose = "UPRIGHT"
        self.theme_mode = "light"
        self.setFixedSize(134, 13)

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        self.update()

    def set_value(self, val: float, pose: str) -> None:
        self.val = val
        self.pose = pose
        self.update()

    def paintEvent(self, event: Any) -> None:
        t = get_tokens(self.theme_mode)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        p.setFont(QFont("JetBrains Mono", 8, QFont.Medium))
        p.setPen(QColor(t["text_secondary"]))
        p.drawText(QRectF(0, 0, 34, 13), Qt.AlignVCenter | Qt.AlignLeft, self.label)

        track = QRectF(36, 4.5, 66, 4)
        p.setBrush(QColor(t["border_subtle"]))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(track, 2, 2)

        dot_col = t["status_danger"] if self.pose in ("TIPPED_VERTICAL", "UPSIDE_DOWN") else (
            t["status_warn"] if abs(self.val) > 15 else t["accent_botanical"]
        )
        ratio = max(-1.0, min(1.0, self.val / 90.0))
        dx = track.center().x() + ratio * (track.width() / 2 - 4)
        p.setBrush(QColor(dot_col))
        p.drawEllipse(QPointF(dx, track.center().y()), 4, 4)

        p.setFont(QFont("JetBrains Mono", 8, QFont.Bold))
        p.setPen(QColor(dot_col))
        p.drawText(QRectF(104, 0, 30, 13), Qt.AlignVCenter | Qt.AlignRight, f"{self.val:.0f}°")


class KpiSensorCard(QFrame):
    """Clickable KPI card (no raw numbering or chip names on Home)."""

    clicked = Signal(str)

    def __init__(self, metric_key: str, title: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.metric_key = metric_key
        self.selected = False
        self.theme_mode = "light"
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(102)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)

        self.lbl_title = QLabel(title)
        self.lbl_value = QLabel("--")
        self.lbl_value.setProperty("mono", "true")
        self.lbl_note = QLabel("--")
        self.lbl_note.setWordWrap(True)

        lay.addWidget(self.lbl_title)
        lay.addWidget(self.lbl_value)
        lay.addStretch(1)
        lay.addWidget(self.lbl_note)
        self.set_theme("light")

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.metric_key)
        super().mousePressEvent(event)

    def set_selected(self, selected: bool) -> None:
        self.selected = selected
        self._update_style()

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        self._update_style()

    def set_data(self, value: str, note: str, tone: str = "normal") -> None:
        self.lbl_value.setText(value)
        self.lbl_note.setText(note)
        t = get_tokens(self.theme_mode)
        note_col = {
            "good": t["accent_botanical"],
            "warn": t["status_warn"],
            "danger": t["status_danger"],
        }.get(tone, t["text_secondary"])
        self.lbl_note.setStyleSheet(f"font-size: 10.5px; font-weight: 600; color: {note_col};")

    def _update_style(self) -> None:
        t = get_tokens(self.theme_mode)
        bd = t["border_active"] if self.selected else t["border_subtle"]
        bw = "1.5px" if self.selected else "1px"
        bg = t["bg_card"]
        self.setStyleSheet(
            f"KpiSensorCard {{ background-color: {bg}; border: {bw} solid {bd}; border-radius: 12px; }}"
        )
        title_col = t["accent_water"] if self.selected else t["text_secondary"]
        self.lbl_title.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {title_col};")
        self.lbl_value.setStyleSheet(f"font-size: 18px; font-weight: 700; color: {t['text_primary']};")


class LiveHistoryChart(QFrame):
    """Interactive streaming area chart with ideal biological band, threshold line, and hover tooltip."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.theme_mode = "light"
        self.metric_key = "soil_pct"
        self.threshold_pct = 35
        self.points: List[Dict[str, Any]] = []
        self._hover_idx: Optional[int] = None
        self.setMouseTracking(True)
        self.setMinimumHeight(240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.set_theme("light")

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        t = get_tokens(mode)
        self.setStyleSheet(
            f"LiveHistoryChart {{ background-color: {t['bg_slot']}; border: 1px solid {t['border_subtle']}; border-radius: 12px; }}"
        )
        self.update()

    def set_series(self, points: List[Dict[str, Any]], metric: str, threshold_pct: int) -> None:
        self.points = points
        self.metric_key = metric
        self.threshold_pct = threshold_pct
        self.update()

    def mouseMoveEvent(self, event: Any) -> None:
        if not self.points:
            return
        plot = self._plot_rect()
        x = event.position().x()
        if plot.left() <= x <= plot.right() and len(self.points) > 1:
            ratio = (x - plot.left()) / max(1.0, plot.width())
            idx = max(0, min(len(self.points) - 1, round(ratio * (len(self.points) - 1))))
            self._hover_idx = idx
        else:
            self._hover_idx = None
        self.update()

    def leaveEvent(self, event: Any) -> None:
        self._hover_idx = None
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(42, 30, max(60, self.width() - 62), max(80, self.height() - 62))

    def _bounds(self) -> Tuple[float, float, Optional[Tuple[float, float]]]:
        if self.metric_key == "soil_pct":
            return 0.0, 100.0, (40.0, 75.0)
        if self.metric_key == "temp_c":
            return 15.0, 42.0, (20.0, 30.0)
        if self.metric_key == "air_hum_pct":
            return 20.0, 95.0, (45.0, 75.0)
        if self.metric_key == "light_lux":
            return 0.0, 1200.0, (250.0, 900.0)
        return 995.0, 1020.0, None

    def paintEvent(self, event: Any) -> None:
        super().paintEvent(event)
        t = get_tokens(self.theme_mode)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        plot = self._plot_rect()
        ymin, ymax, ideal = self._bounds()

        def y_for(val: float) -> float:
            clamped = max(ymin, min(ymax, val))
            return plot.bottom() - ((clamped - ymin) / max(1e-6, ymax - ymin)) * plot.height()

        # Ideal growth band
        if ideal:
            y_top = y_for(ideal[1])
            y_bot = y_for(ideal[0])
            band_rect = QRectF(plot.left(), y_top, plot.width(), max(4.0, y_bot - y_top))
            p.fillRect(band_rect, QColor(t["safe_band"]))
            p.setPen(QColor(t["accent_botanical"]))
            p.setFont(QFont("Plus Jakarta Sans", 9, QFont.Bold))
            p.drawText(
                QRectF(band_rect.left() + 10, band_rect.top() + 5, band_rect.width() - 20, 16),
                Qt.AlignLeft | Qt.AlignVCenter,
                f"VÙNG LÝ TƯỞNG ({ideal[0]:.0f}–{ideal[1]:.0f})",
            )

        # Horizontal dashed grid
        p.setPen(QPen(QColor(t["border_subtle"]), 1, Qt.DashLine))
        for step in (0.25, 0.5, 0.75, 1.0):
            val = ymin + (ymax - ymin) * step
            yy = y_for(val)
            p.drawLine(QPointF(plot.left(), yy), QPointF(plot.right(), yy))
            p.setPen(QColor(t["text_muted"]))
            p.setFont(QFont("JetBrains Mono", 8.5))
            p.drawText(QRectF(4, yy - 8, 34, 16), Qt.AlignRight | Qt.AlignVCenter, f"{val:.0f}")
            p.setPen(QPen(QColor(t["border_subtle"]), 1, Qt.DashLine))

        # Watering threshold line for soil_pct
        if self.metric_key == "soil_pct":
            ty = y_for(float(self.threshold_pct))
            p.setPen(QPen(QColor(t["status_warn"]), 1.5, Qt.DashLine))
            p.drawLine(QPointF(plot.left(), ty), QPointF(plot.right(), ty))
            p.setPen(QColor(t["status_warn"]))
            p.setFont(QFont("Plus Jakarta Sans", 9, QFont.Bold))
            p.drawText(
                QRectF(plot.left() + 8, ty - 18, 240, 16),
                Qt.AlignLeft | Qt.AlignVCenter,
                f"Ngưỡng tự tưới {self.threshold_pct}%",
            )

        if not self.points:
            return

        coords: List[QPointF] = []
        n = len(self.points)
        for i, row in enumerate(self.points):
            x = plot.left() + (i / max(1, n - 1)) * plot.width()
            val = float(row.get(self.metric_key, 0.0))
            coords.append(QPointF(x, y_for(val)))

        # Area gradient
        area = QPainterPath()
        area.moveTo(coords[0].x(), plot.bottom())
        for pt in coords:
            area.lineTo(pt)
        area.lineTo(coords[-1].x(), plot.bottom())
        area.closeSubpath()
        grad = QLinearGradient(0, plot.top(), 0, plot.bottom())
        c_top = QColor(t["border_active"])
        c_top.setAlpha(85)
        c_bot = QColor(t["border_active"])
        c_bot.setAlpha(8)
        grad.setColorAt(0.0, c_top)
        grad.setColorAt(1.0, c_bot)
        p.fillPath(area, grad)

        # Smooth line
        line_path = QPainterPath()
        line_path.moveTo(coords[0])
        for pt in coords[1:]:
            line_path.lineTo(pt)
        p.setPen(QPen(QColor(t["accent_water"]), 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(line_path)

        # Event markers (watering)
        for pt, row in zip(coords, self.points):
            if row.get("event_tag") == "WATERING":
                p.setBrush(QColor(t["accent_botanical"]))
                p.setPen(QPen(QColor(t["bg_card"]), 1.5))
                p.drawEllipse(pt, 4.5, 4.5)

        # Latest endpoint
        last_pt = coords[-1]
        halo = QColor(t["border_active"])
        halo.setAlpha(70)
        p.setBrush(halo)
        p.setPen(Qt.NoPen)
        p.drawEllipse(last_pt, 9, 9)
        p.setBrush(QColor(t["accent_water"]))
        p.setPen(QPen(QColor(t["bg_card"]), 2))
        p.drawEllipse(last_pt, 5, 5)

        # X axis timestamps
        p.setPen(QColor(t["text_muted"]))
        p.setFont(QFont("JetBrains Mono", 8.5))
        ticks = [0, n // 4, n // 2, (3 * n) // 4, n - 1]
        for idx in dict.fromkeys(ticks):
            ts_str = datetime.fromtimestamp(float(self.points[idx]["ts"])).strftime("%H:%M")
            tx = coords[idx].x()
            p.drawText(QRectF(tx - 24, plot.bottom() + 6, 48, 16), Qt.AlignCenter, ts_str)

        # Hover tooltip
        if self._hover_idx is not None and 0 <= self._hover_idx < len(coords):
            hpt = coords[self._hover_idx]
            hrow = self.points[self._hover_idx]
            p.setPen(QPen(QColor(t["border_slot"]), 1, Qt.DashLine))
            p.drawLine(QPointF(hpt.x(), plot.top()), QPointF(hpt.x(), plot.bottom()))
            p.setBrush(QColor(t["accent_water"]))
            p.setPen(QPen(QColor(t["bg_card"]), 2))
            p.drawEllipse(hpt, 5, 5)

            ts_s = datetime.fromtimestamp(float(hrow["ts"])).strftime("%H:%M:%S")
            val_s = f"{float(hrow.get(self.metric_key, 0.0)):.1f}"
            tip = f"{ts_s} · {val_s}"
            bx = min(plot.right() - 122, max(plot.left(), hpt.x() - 60))
            by = max(plot.top() + 4, hpt.y() - 32)
            box = QRectF(bx, by, 120, 24)
            p.setBrush(QColor(t["bg_card"]))
            p.setPen(QPen(QColor(t["border_active"]), 1.2))
            p.drawRoundedRect(box, 8, 8)
            p.setPen(QColor(t["text_primary"]))
            p.setFont(QFont("JetBrains Mono", 9, QFont.Bold))
            p.drawText(box, Qt.AlignCenter, tip)


class SegmentedBar(QWidget):
    """Reusable horizontal segmented progress bar (water tank 10x or safety cycles 5x)."""

    def __init__(self, total: int, height: int = 8, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.total = total
        self.filled = 0
        self.fill_color_key = "accent_water"
        self.theme_mode = "light"
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        self.update()

    def set_value(self, filled: int, color_key: str = "accent_water") -> None:
        self.filled = max(0, min(self.total, int(filled)))
        self.fill_color_key = color_key
        self.update()

    def paintEvent(self, event: Any) -> None:
        t = get_tokens(self.theme_mode)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        gap = 4
        seg_w = (self.width() - gap * (self.total - 1)) / max(1, self.total)
        for i in range(self.total):
            col = t[self.fill_color_key] if i < self.filled else t["bg_elevated"]
            p.setBrush(QColor(col))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(i * (seg_w + gap), 0, seg_w, self.height()), 3, 3)


class VuMeterWidget(QWidget):
    """10-bar live audio VU meter."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.level = 0.0
        self.theme_mode = "light"
        self.setFixedSize(94, 14)

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        self.update()

    def set_rms(self, rms: float) -> None:
        self.level = max(0.0, min(1.0, rms * 10.0))
        self.update()

    def paintEvent(self, event: Any) -> None:
        t = get_tokens(self.theme_mode)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        active = round(self.level * 10)
        for i in range(10):
            col = t["accent_botanical"] if i < active else t["bg_elevated"]
            if i >= 8 and i < active:
                col = t["status_warn"]
            p.setBrush(QColor(col))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(i * 9.2, 1, 6.2, 12), 2, 2)


class Cube3DWidget(QFrame):
    """3D wireframe pot visualization for MPU-6050 orientation on Debug page."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.theme_mode = "light"
        self.roll = 0.0
        self.pitch = 0.0
        self.pose_state = "UPRIGHT"
        self.setMinimumHeight(170)
        self.set_theme("light")

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        t = get_tokens(mode)
        self.setStyleSheet(
            f"Cube3DWidget {{ background-color: {t['bg_slot']}; border: 1px solid {t['border_subtle']}; border-radius: 12px; }}"
        )
        self.update()

    def set_angles(self, roll: float, pitch: float, pose_state: str) -> None:
        self.roll = roll
        self.pitch = pitch
        self.pose_state = pose_state
        self.update()

    def paintEvent(self, event: Any) -> None:
        super().paintEvent(event)
        t = get_tokens(self.theme_mode)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        cx, cy = self.width() / 2.0, self.height() / 2.0 + 4
        rx = math.radians(self.pitch)
        rz = math.radians(self.roll)
        ry = math.radians(24.0)

        verts = [
            (-1.0, -0.7, -1.0), (1.0, -0.7, -1.0), (1.0, 0.7, -1.0), (-1.0, 0.7, -1.0),
            (-1.0, -0.7, 1.0), (1.0, -0.7, 1.0), (1.0, 0.7, 1.0), (-1.0, 0.7, 1.0),
        ]
        proj: List[QPointF] = []
        scale = min(self.width(), self.height()) * 0.24
        for x, y, z in verts:
            # Rotate X (pitch), Z (roll), Y (isometric view)
            y1, z1 = y * math.cos(rx) - z * math.sin(rx), y * math.sin(rx) + z * math.cos(rx)
            x2, y2 = x * math.cos(rz) - y1 * math.sin(rz), x * math.sin(rz) + y1 * math.cos(rz)
            x3, z3 = x2 * math.cos(ry) + z1 * math.sin(ry), -x2 * math.sin(ry) + z1 * math.cos(ry)
            fov = 4.2 / (4.2 + z3)
            proj.append(QPointF(cx + x3 * scale * fov, cy + y2 * scale * fov))

        col = t["status_danger"] if self.pose_state in ("TIPPED_VERTICAL", "UPSIDE_DOWN") else (
            t["status_warn"] if self.pose_state in ("TILT_LR", "TILT_FB") else t["accent_botanical"]
        )
        top_poly = QPolygonF([proj[0], proj[1], proj[5], proj[4]])
        fill_c = QColor(col)
        fill_c.setAlpha(45)
        p.setBrush(fill_c)
        p.setPen(Qt.NoPen)
        p.drawPolygon(top_poly)

        edges = [
            (0, 1), (1, 2), (2, 3), (3, 0),
            (4, 5), (5, 6), (6, 7), (7, 4),
            (0, 4), (1, 5), (2, 6), (3, 7),
        ]
        p.setPen(QPen(QColor(col), 2.0))
        for a, b in edges:
            p.drawLine(proj[a], proj[b])

        p.setPen(QColor(t["text_muted"]))
        p.setFont(QFont("JetBrains Mono", 9, QFont.Bold))
        p.drawText(QRectF(10, 6, self.width() - 20, 18), Qt.AlignLeft | Qt.AlignVCenter, f"Tư thế 3D: {self.pose_state}")

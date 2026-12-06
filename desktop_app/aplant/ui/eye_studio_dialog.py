"""Eye & Glow Studio dialog for editing external eye_themes/rules.json and island_theme.css."""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..eye_theme_engine import EYE_THEMES_DIR, EyeThemeEngine
from ..models import TelemetryState
from ..oled_engine import ALL_EXPRS, EXPR_LABELS
from .widgets import DualOledWidget, make_slot

_METRICS = (
    ("temp_c", "Nhiệt độ (°C)"),
    ("air_hum_pct", "Ẩm không khí (%)"),
    ("soil_pct", "Độ ẩm đất (%)"),
    ("light_lux", "Ánh sáng (Lux)"),
    ("press_hpa", "Áp suất (hPa)"),
    ("tank_ok", "Bình nước (true/false)"),
    ("pump_phase", "Pha bơm (IDLE/PUMPING_3S)"),
    ("pose_state", "Tư thế chậu (UPRIGHT/TIPPED_VERTICAL/UPSIDE_DOWN)"),
)
_OPS = ("<", "<=", ">", ">=", "==", "!=")

_PRESETS = (
    ("Island Cực quang", "#FFFFFF", "#38BDF8", "#14B8FF", "#2563EB", "#6D28D9"),
    ("❄️ Xanh băng", "#E0F9FF", "#38BDF8", "#A5F3FC", "#38BDF8", "#1D4ED8"),
    ("🔥 Cam lửa", "#FEF3C7", "#FB923C", "#F59E0B", "#F97316", "#E11D48"),
    ("🌿 Xanh ngọc", "#ECFDF5", "#10B981", "#10B981", "#06B6D4", "#2563EB"),
    ("🌸 Hồng tím", "#FFF1F2", "#EC4899", "#F472B6", "#EC4899", "#8B5CF6"),
    ("🚨 Đỏ cảnh báo", "#FEE2E2", "#EF4444", "#EF4444", "#F97316", "#B91C1C"),
)


def _color_dot_icon(hex_col: str) -> QIcon:
    pix = QPixmap(14, 14)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(hex_col)
    p.setBrush(c if c.isValid() else QColor("#38BDF8"))
    p.setPen(Qt.NoPen)
    p.drawEllipse(1, 1, 12, 12)
    p.end()
    return QIcon(pix)


class EyeThemeStudioDialog(QDialog):
    """Studio UI for customizing sensor-driven Eye/Glow rules and external Island CSS."""

    def __init__(
        self,
        engine: EyeThemeEngine,
        state: TelemetryState,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self._state = state
        self._current_rule_id = ""
        self._colors: Dict[str, str] = {
            "eye_color": "#FFFFFF",
            "glow_color": "#38BDF8",
            "aurora_left": "#14B8FF",
            "aurora_mid": "#2563EB",
            "aurora_right": "#6D28D9",
        }
        self._color_btns: Dict[str, QPushButton] = {}
        self._loading_form = False

        self.setWindowTitle("Studio Mắt & Màu Glow-Up (Đồng bộ Ngoài cho A.Plant & Island)")
        self.resize(860, 740)
        self.setMinimumSize(780, 680)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # 1. Live Preview Top Strip
        prev_slot = make_slot()
        pl = QVBoxLayout(prev_slot)
        pl.setContentsMargins(12, 10, 12, 10)
        pl.setSpacing(8)

        phdr = QHBoxLayout()
        phdr.setSpacing(8)
        phdr.addWidget(QLabel("XEM TRƯỚC TRỰC TIẾP (CÙNG MẪU ISLAND AURA)"))
        phdr.addStretch(1)
        btn_test_glow = QPushButton("✨ Test Glow-Up")
        btn_test_glow.setProperty("variant", "ai-tint")
        btn_test_glow.setCursor(Qt.PointingHandCursor)
        btn_test_glow.clicked.connect(self._on_test_glow)

        btn_open_dir = QPushButton("📂 Mở thư mục eye_themes")
        btn_open_dir.setCursor(Qt.PointingHandCursor)
        btn_open_dir.clicked.connect(self._open_themes_dir)
        phdr.addWidget(btn_test_glow)
        phdr.addWidget(btn_open_dir)
        pl.addLayout(phdr)

        self.preview_oled = DualOledWidget()
        self.preview_oled.setMinimumHeight(180)
        self.preview_oled.setMaximumHeight(186)
        pl.addWidget(self.preview_oled)
        root.addWidget(prev_slot)

        # 2. Tabs: Rules Editor vs External CSS
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_rules_tab()
        self._build_css_tab()

        self._reload_rules_list(select_idx=0)
        self._refresh_css_editor()

    # ------------------------------------------------------------------
    # Tab 1: Rules & Colors
    # ------------------------------------------------------------------
    def _build_rules_tab(self) -> None:
        tab = QWidget()
        lay = QHBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(12)

        # Left column: rule list + add/delete/reset
        left_col = QVBoxLayout()
        left_col.setSpacing(8)
        self.lst_rules = QListWidget()
        self.lst_rules.setMinimumWidth(250)
        self.lst_rules.setMaximumWidth(285)
        self.lst_rules.currentRowChanged.connect(self._on_rule_selected)
        left_col.addWidget(self.lst_rules, 1)

        l_btns = QHBoxLayout()
        l_btns.setSpacing(6)
        btn_add = QPushButton("+ Thêm quy tắc")
        btn_add.setProperty("variant", "water-tint")
        btn_add.setCursor(Qt.PointingHandCursor)
        btn_add.clicked.connect(self._add_rule)

        btn_del = QPushButton("Xóa")
        btn_del.setProperty("variant", "danger-tint")
        btn_del.setCursor(Qt.PointingHandCursor)
        btn_del.clicked.connect(self._delete_rule)

        btn_reset = QPushButton("↺ Mặc định")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(self._reset_rules)

        l_btns.addWidget(btn_add)
        l_btns.addWidget(btn_del)
        l_btns.addWidget(btn_reset)
        left_col.addLayout(l_btns)
        lay.addLayout(left_col)

        # Right column: form editor
        right_slot = make_slot()
        rl = QVBoxLayout(right_slot)
        rl.setContentsMargins(14, 12, 14, 12)
        rl.setSpacing(8)

        g_top = QGridLayout()
        g_top.setSpacing(8)
        g_top.addWidget(QLabel("Tên quy tắc:"), 0, 0)
        self.txt_name = QLineEdit()
        self.txt_name.textChanged.connect(self._update_preview)
        g_top.addWidget(self.txt_name, 0, 1, 1, 3)

        g_top.addWidget(QLabel("Độ ưu tiên:"), 1, 0)
        self.spn_prio = QSpinBox()
        self.spn_prio.setRange(1, 100)
        g_top.addWidget(self.spn_prio, 1, 1)

        self.chk_enabled = QCheckBox("Bật quy tắc")
        self.chk_enabled.setChecked(True)
        g_top.addWidget(self.chk_enabled, 1, 2)

        self.chk_glow_up = QCheckBox("Glow-Up khi đổi sang")
        self.chk_glow_up.setChecked(True)
        self.chk_glow_up.toggled.connect(self._update_preview)
        g_top.addWidget(self.chk_glow_up, 1, 3)
        rl.addLayout(g_top)

        # Conditions
        c_box = make_slot()
        cl = QVBoxLayout(c_box)
        cl.setContentsMargins(10, 8, 10, 8)
        cl.setSpacing(6)
        cl.addWidget(QLabel("ĐIỀU KIỆN KÍCH HOẠT (KẾT HỢP VÀ)"))

        r1 = QHBoxLayout()
        self.cmb_m1, self.cmb_op1, self.txt_v1 = self._make_cond_row()
        r1.addWidget(self.cmb_m1, 2)
        r1.addWidget(self.cmb_op1)
        r1.addWidget(self.txt_v1, 1)
        cl.addLayout(r1)

        self.chk_cond2 = QCheckBox("Thêm điều kiện 2 (VÀ)")
        self.chk_cond2.toggled.connect(self._toggle_cond2_ui)
        cl.addWidget(self.chk_cond2)

        r2 = QHBoxLayout()
        self.cmb_m2, self.cmb_op2, self.txt_v2 = self._make_cond_row()
        r2.addWidget(self.cmb_m2, 2)
        r2.addWidget(self.cmb_op2)
        r2.addWidget(self.txt_v2, 1)
        cl.addLayout(r2)
        rl.addWidget(c_box)

        # Expression + Badge
        g_expr = QGridLayout()
        g_expr.setSpacing(8)
        g_expr.addWidget(QLabel("Biểu cảm mắt:"), 0, 0)
        self.cmb_expr = QComboBox()
        for ex in ALL_EXPRS:
            self.cmb_expr.addItem(EXPR_LABELS[ex], ex)
        self.cmb_expr.currentIndexChanged.connect(self._update_preview)
        g_expr.addWidget(self.cmb_expr, 0, 1)

        g_expr.addWidget(QLabel("Nhãn Island:"), 0, 2)
        badge_row = QHBoxLayout()
        self.txt_badge_ico = QLineEdit()
        self.txt_badge_ico.setMaximumWidth(44)
        self.txt_badge_ico.setPlaceholderText("❄️")
        self.txt_badge_txt = QLineEdit()
        self.txt_badge_txt.setPlaceholderText("Lạnh")
        badge_row.addWidget(self.txt_badge_ico)
        badge_row.addWidget(self.txt_badge_txt, 1)
        g_expr.addLayout(badge_row, 0, 3)
        rl.addLayout(g_expr)

        # Color Pickers + Intensity
        col_row = QHBoxLayout()
        col_row.setSpacing(6)
        for ckey, clabel in (
            ("eye_color", "Màu mắt"),
            ("glow_color", "Màu Glow"),
            ("aurora_left", "Cực quang Trái"),
            ("aurora_mid", "Cực quang Giữa"),
            ("aurora_right", "Cực quang Phải"),
        ):
            vb = QVBoxLayout()
            vb.setSpacing(3)
            lbl = QLabel(clabel)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("font-size: 10px;")
            btn = QPushButton("#FFFFFF")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(28)
            btn.clicked.connect(lambda _c=False, k=ckey: self._pick_color(k))
            self._color_btns[ckey] = btn
            vb.addWidget(lbl)
            vb.addWidget(btn)
            col_row.addLayout(vb, 1)
        rl.addLayout(col_row)

        # Presets
        p_row = QHBoxLayout()
        p_row.setSpacing(5)
        for pname, eye_c, glow_c, al, am, ar in _PRESETS:
            pb = QPushButton(pname)
            pb.setProperty("pill", "true")
            pb.setCursor(Qt.PointingHandCursor)
            pb.clicked.connect(
                lambda _c=False, ec=eye_c, gc=glow_c, l=al, m=am, r=ar: self._apply_preset(ec, gc, l, m, r)
            )
            p_row.addWidget(pb)
        rl.addLayout(p_row)

        # Intensity Slider
        int_row = QHBoxLayout()
        int_row.addWidget(QLabel("Độ rực Glow:"))
        self.sl_int = QSlider(Qt.Horizontal)
        self.sl_int.setRange(20, 150)
        self.sl_int.setValue(100)
        self.sl_int.valueChanged.connect(self._on_int_changed)
        self.lbl_int = QLabel("1.00x")
        self.lbl_int.setProperty("mono", "true")
        int_row.addWidget(self.sl_int, 1)
        int_row.addWidget(self.lbl_int)
        rl.addLayout(int_row)

        rl.addStretch(1)

        btn_save = QPushButton("✓ Lưu & Áp dụng ngay (Đồng bộ Island)")
        btn_save.setProperty("variant", "botanical")
        btn_save.setFixedHeight(34)
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.clicked.connect(self._save_current_rule)
        rl.addWidget(btn_save)

        lay.addWidget(right_slot, 1)
        self.tabs.addTab(tab, "Quy tắc Trạng thái & Màu sắc (rules.json)")

    def _make_cond_row(self) -> tuple[QComboBox, QComboBox, QLineEdit]:
        cm = QComboBox()
        for mkey, mlabel in _METRICS:
            cm.addItem(mlabel, mkey)
        cop = QComboBox()
        for op in _OPS:
            cop.addItem(op, op)
        val = QLineEdit()
        val.setPlaceholderText("Giá trị (vd: 20)")
        return cm, cop, val

    def _toggle_cond2_ui(self, enabled: bool) -> None:
        self.cmb_m2.setEnabled(enabled)
        self.cmb_op2.setEnabled(enabled)
        self.txt_v2.setEnabled(enabled)

    # ------------------------------------------------------------------
    # Tab 2: External Island CSS
    # ------------------------------------------------------------------
    def _build_css_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        note = QLabel(
            "Chỉnh sửa trực tiếp tệp d:\\A.Plant\\eye_themes\\island_theme.css. "
            "Island sẽ tự nạp lại CSS qua cầu nối nội bộ mà KHÔNG cần build lại island.exe."
        )
        note.setWordWrap(True)
        note.setProperty("secondary", "true")
        note.setStyleSheet("font-size: 11px;")
        lay.addWidget(note)

        self.txt_css = QPlainTextEdit()
        self.txt_css.setStyleSheet("font-family: 'JetBrains Mono', Consolas, monospace; font-size: 11px;")
        lay.addWidget(self.txt_css, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_rst_css = QPushButton("↺ Khôi phục CSS gốc")
        btn_rst_css.setCursor(Qt.PointingHandCursor)
        btn_rst_css.clicked.connect(self._reset_css)
        btn_save_css = QPushButton("✓ Lưu CSS (Hot-Reload Island ngay)")
        btn_save_css.setProperty("variant", "botanical")
        btn_save_css.setCursor(Qt.PointingHandCursor)
        btn_save_css.clicked.connect(self._save_css)
        row.addWidget(btn_rst_css)
        row.addWidget(btn_save_css)
        lay.addLayout(row)

        self.tabs.addTab(tab, "CSS Ngoài cho Island (island_theme.css)")

    # ------------------------------------------------------------------
    # Data & Interactions
    # ------------------------------------------------------------------
    def _reload_rules_list(self, select_idx: int = 0) -> None:
        rules = self.engine.get_rules()
        self.lst_rules.blockSignals(True)
        self.lst_rules.clear()
        for r in rules:
            cond_parts = [f"{c.get('metric')} {c.get('op')} {c.get('value')}" for c in r.get("conditions", [])]
            cond_str = " & ".join(cond_parts) or "Không có điều kiện"
            prefix = "●" if r.get("enabled", True) else "○"
            item = QListWidgetItem(
                _color_dot_icon(str(r.get("aurora_left", "#38BDF8"))),
                f"{prefix} [{r.get('priority', 50)}] {r.get('name', r.get('id'))}\n    {cond_str}",
            )
            item.setData(Qt.UserRole, r)
            self.lst_rules.addItem(item)
        self.lst_rules.blockSignals(False)

        if self.lst_rules.count() > 0:
            row = max(0, min(select_idx, self.lst_rules.count() - 1))
            self.lst_rules.setCurrentRow(row)
            self._on_rule_selected(row)

    def _on_rule_selected(self, row: int) -> None:
        item = self.lst_rules.item(row)
        if item is None:
            return
        r = item.data(Qt.UserRole) or {}
        self._loading_form = True
        self._current_rule_id = str(r.get("id", ""))
        self.txt_name.setText(str(r.get("name", "")))
        self.spn_prio.setValue(int(r.get("priority", 50)))
        self.chk_enabled.setChecked(bool(r.get("enabled", True)))
        self.chk_glow_up.setChecked(bool(r.get("glow_up", True)))

        conds: List[Dict[str, Any]] = list(r.get("conditions", []))
        c1 = conds[0] if len(conds) >= 1 else {"metric": "temp_c", "op": "<", "value": "20"}
        self.cmb_m1.setCurrentIndex(max(0, self.cmb_m1.findData(c1.get("metric", "temp_c"))))
        self.cmb_op1.setCurrentIndex(max(0, self.cmb_op1.findData(c1.get("op", "<"))))
        self.txt_v1.setText(str(c1.get("value", "")))

        if len(conds) >= 2:
            c2 = conds[1]
            self.chk_cond2.setChecked(True)
            self._toggle_cond2_ui(True)
            self.cmb_m2.setCurrentIndex(max(0, self.cmb_m2.findData(c2.get("metric", "air_hum_pct"))))
            self.cmb_op2.setCurrentIndex(max(0, self.cmb_op2.findData(c2.get("op", "<"))))
            self.txt_v2.setText(str(c2.get("value", "")))
        else:
            self.chk_cond2.setChecked(False)
            self._toggle_cond2_ui(False)
            self.cmb_m2.setCurrentIndex(1)
            self.cmb_op2.setCurrentIndex(0)
            self.txt_v2.setText("60")

        self.cmb_expr.setCurrentIndex(max(0, self.cmb_expr.findData(str(r.get("expression", "normal")).lower())))
        self.txt_badge_ico.setText(str(r.get("badge_icon", "")))
        self.txt_badge_txt.setText(str(r.get("badge_text", "")))

        for k, dflt in (
            ("eye_color", "#FFFFFF"),
            ("glow_color", "#38BDF8"),
            ("aurora_left", "#14B8FF"),
            ("aurora_mid", "#2563EB"),
            ("aurora_right", "#6D28D9"),
        ):
            self._set_swatch(k, str(r.get(k, dflt)))

        iv = int(round(float(r.get("glow_intensity", 1.0)) * 100))
        self.sl_int.setValue(max(20, min(150, iv)))
        self.lbl_int.setText(f"{self.sl_int.value() / 100.0:.2f}x")
        self._loading_form = False
        self._update_preview()

    def _set_swatch(self, key: str, hex_str: str) -> None:
        self._colors[key] = hex_str
        btn = self._color_btns.get(key)
        if btn is not None:
            c = QColor(hex_str)
            fg = "#0F172A" if c.isValid() and c.lightness() > 145 else "#F8FAFC"
            btn.setText(hex_str.upper())
            btn.setStyleSheet(f"background-color: {hex_str}; color: {fg}; font-family: 'JetBrains Mono', monospace; font-size: 10px; font-weight: 700; border-radius: 6px;")

    def _pick_color(self, key: str) -> None:
        cur = QColor(self._colors.get(key, "#FFFFFF"))
        chosen = QColorDialog.getColor(cur, self, "Chọn màu")
        if chosen.isValid():
            self._set_swatch(key, chosen.name().upper())
            self._update_preview()

    def _apply_preset(self, eye_c: str, glow_c: str, al: str, am: str, ar: str) -> None:
        self._set_swatch("eye_color", eye_c)
        self._set_swatch("glow_color", glow_c)
        self._set_swatch("aurora_left", al)
        self._set_swatch("aurora_mid", am)
        self._set_swatch("aurora_right", ar)
        self._update_preview()
        self.preview_oled.trigger_glow_up()

    def _on_int_changed(self, val: int) -> None:
        self.lbl_int.setText(f"{val / 100.0:.2f}x")
        self._update_preview()

    def _collect_rule_dict(self) -> Dict[str, Any]:
        def _parse_val(raw: str) -> Any:
            s = raw.strip()
            try:
                return int(s) if "." not in s else float(s)
            except ValueError:
                return s

        conds: List[Dict[str, Any]] = [
            {
                "metric": str(self.cmb_m1.currentData()),
                "op": str(self.cmb_op1.currentData()),
                "value": _parse_val(self.txt_v1.text()),
            }
        ]
        if self.chk_cond2.isChecked() and self.txt_v2.text().strip():
            conds.append(
                {
                    "metric": str(self.cmb_m2.currentData()),
                    "op": str(self.cmb_op2.currentData()),
                    "value": _parse_val(self.txt_v2.text()),
                }
            )

        return {
            "id": self._current_rule_id or f"custom_{int(time.time())}",
            "name": self.txt_name.text().strip() or "Quy tắc mới",
            "enabled": self.chk_enabled.isChecked(),
            "priority": self.spn_prio.value(),
            "conditions": conds,
            "expression": str(self.cmb_expr.currentData()),
            "eye_color": self._colors["eye_color"],
            "glow_color": self._colors["glow_color"],
            "aurora_left": self._colors["aurora_left"],
            "aurora_mid": self._colors["aurora_mid"],
            "aurora_right": self._colors["aurora_right"],
            "glow_intensity": round(self.sl_int.value() / 100.0, 2),
            "glow_up": self.chk_glow_up.isChecked(),
            "badge_icon": self.txt_badge_ico.text().strip(),
            "badge_text": self.txt_badge_txt.text().strip(),
        }

    def _update_preview(self) -> None:
        if self._loading_form:
            return
        rule_dict = self._collect_rule_dict()
        vis = self.engine.evaluate(self._state, preview_rule=rule_dict)
        self.preview_oled.update_visual(
            "aura",
            vis.expression,
            "ACTIVE",
            self._state.tilt_lr,
            self._state.tilt_fb,
            self._state.pose_state,
            visual=vis,
        )

    def _on_test_glow(self) -> None:
        self.preview_oled.trigger_glow_up()
        self.engine.force_glow_up()
        self.engine.theme_changed.emit()

    def _add_rule(self) -> None:
        rid = f"custom_{int(time.time())}"
        new_rule = {
            "id": rid,
            "name": "Quy tắc mới (Tùy chỉnh)",
            "enabled": True,
            "priority": 75,
            "conditions": [{"metric": "temp_c", "op": "<", "value": 20}],
            "expression": "normal",
            "eye_color": "#E0F9FF",
            "glow_color": "#38BDF8",
            "aurora_left": "#A5F3FC",
            "aurora_mid": "#38BDF8",
            "aurora_right": "#1D4ED8",
            "glow_intensity": 1.15,
            "glow_up": True,
            "badge_icon": "✨",
            "badge_text": "Mới",
        }
        self.engine.upsert_rule(new_rule)
        self._reload_rules_list(select_idx=0)
        for i in range(self.lst_rules.count()):
            data = self.lst_rules.item(i).data(Qt.UserRole) or {}
            if data.get("id") == rid:
                self.lst_rules.setCurrentRow(i)
                break

    def _delete_rule(self) -> None:
        if not self._current_rule_id:
            return
        self.engine.delete_rule(self._current_rule_id)
        self._reload_rules_list(select_idx=0)

    def _reset_rules(self) -> None:
        self.engine.reset_defaults()
        self._reload_rules_list(select_idx=0)

    def _save_current_rule(self) -> None:
        rule_dict = self._collect_rule_dict()
        self.engine.upsert_rule(rule_dict)
        self.preview_oled.trigger_glow_up()
        self._reload_rules_list()
        for i in range(self.lst_rules.count()):
            data = self.lst_rules.item(i).data(Qt.UserRole) or {}
            if data.get("id") == rule_dict["id"]:
                self.lst_rules.setCurrentRow(i)
                break

    def _refresh_css_editor(self) -> None:
        self.txt_css.setPlainText(self.engine.read_island_css())

    def _save_css(self) -> None:
        self.engine.write_island_css(self.txt_css.toPlainText())
        QMessageBox.information(self, "Đã lưu CSS", "Đã cập nhật island_theme.css và đồng bộ trực tiếp sang Island!")

    def _reset_css(self) -> None:
        self.engine.reset_island_css()
        self._refresh_css_editor()

    @staticmethod
    def _open_themes_dir() -> None:
        try:
            os.startfile(str(EYE_THEMES_DIR))
        except Exception:
            pass

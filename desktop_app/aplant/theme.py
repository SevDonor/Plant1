"""Figma Smart Plant Tokens & Qt Stylesheet generator (Light / Dark)."""

from __future__ import annotations

from typing import Dict

TOKENS: Dict[str, Dict[str, str]] = {
    "light": {
        "name": "Fresh Botanical Light",
        "bg_app": "#F1F7F4",
        "bg_shell": "#FFFFFF",
        "bg_card": "#FFFFFF",
        "bg_slot": "#F6FAF8",
        "bg_elevated": "#E7F1EC",
        "bg_oled": "#0B1320",
        "border_subtle": "#CBD5E1",
        "border_slot": "#94A3B8",
        "border_active": "#0EA5E9",
        "text_primary": "#0F172A",
        "text_secondary": "#475569",
        "text_muted": "#52627A",
        "text_on_solid": "#FFFFFF",
        "accent_botanical": "#15803D",
        "accent_water": "#0369A1",
        "accent_ai": "#7C3AED",
        "status_warn": "#B45309",
        "status_danger": "#DC2626",
        "oled_glow_cyan": "#38BDF8",
        "oled_glow_warn": "#FBBF24",
        "oled_label": "#B8C7DB",
        "danger_tint": "#FDEDED",
        "safe_band": "#EEF9F2",
        "warn_tint": "#FEF4E3",
        "botanical_tint": "#DCFCE7",
        "water_tint": "#E0F2FE",
        "ai_tint": "#F3E8FF",
    },
    "dark": {
        "name": "Nordic Botanical Dark",
        "bg_app": "#0B0F0E",
        "bg_shell": "#101614",
        "bg_card": "#141C1A",
        "bg_slot": "#1B2522",
        "bg_elevated": "#1E2925",
        "bg_oled": "#050708",
        "border_subtle": "#23302C",
        "border_slot": "#2E3F3A",
        "border_active": "#4DA8E8",
        "text_primary": "#E6EFEA",
        "text_secondary": "#9AB0A7",
        "text_muted": "#6C827A",
        "text_on_solid": "#F4FAF7",
        "accent_botanical": "#38C98F",
        "accent_water": "#4DA8E8",
        "accent_ai": "#A78BFA",
        "status_warn": "#EAB354",
        "status_danger": "#EE6363",
        "oled_glow_cyan": "#67E8F9",
        "oled_glow_warn": "#FCD34D",
        "oled_label": "#8EA3B8",
        "danger_tint": "#2B1416",
        "safe_band": "#1C2F28",
        "warn_tint": "#2B2212",
        "botanical_tint": "#162E24",
        "water_tint": "#132B3E",
        "ai_tint": "#241C38",
    },
}

UI_FONT = '"Plus Jakarta Sans", "Segoe UI", Arial, sans-serif'
MONO_FONT = '"JetBrains Mono", "Cascadia Mono", Consolas, monospace'


def get_tokens(mode: str) -> Dict[str, str]:
    return TOKENS["dark"] if mode == "dark" else TOKENS["light"]


def build_qss(mode: str) -> str:
    t = get_tokens(mode)
    return f"""
    * {{
        font-family: {UI_FONT};
        color: {t["text_primary"]};
    }}
    QMainWindow, QWidget#AppRoot {{
        background-color: {t["bg_app"]};
    }}
    QScrollArea, QScrollArea > QWidget > QWidget {{
        background-color: transparent;
        border: none;
    }}
    QFrame#SmartTopBar {{
        background-color: {t["bg_shell"]};
        border-bottom: 1px solid {t["border_subtle"]};
    }}
    QFrame#SidebarRail {{
        background-color: {t["bg_shell"]};
        border-right: 1px solid {t["border_subtle"]};
    }}
    QFrame#EmergencyBanner[severity="danger"] {{
        background-color: {t["danger_tint"]};
        border-bottom: 1px solid {t["status_danger"]};
    }}
    QFrame#EmergencyBanner[severity="warn"] {{
        background-color: {t["warn_tint"]};
        border-bottom: 1px solid {t["status_warn"]};
    }}
    QFrame[card="true"] {{
        background-color: {t["bg_card"]};
        border: 1px solid {t["border_subtle"]};
        border-radius: 16px;
    }}
    QFrame[card="true"][accent="ai"] {{
        border: 1.5px solid {t["accent_ai"]};
    }}
    QFrame[card="true"][accent="water"] {{
        border: 1.5px solid {t["accent_water"]};
    }}
    QFrame[card="true"][accent="danger"] {{
        border: 1.5px solid {t["status_danger"]};
    }}
    QFrame[card="true"][accent="botanical"] {{
        border: 1.5px solid {t["accent_botanical"]};
    }}
    QFrame[slot="true"] {{
        background-color: {t["bg_slot"]};
        border: 1px solid {t["border_subtle"]};
        border-radius: 12px;
    }}
    QFrame[slot="true"][accent="ai"] {{
        background-color: {t["ai_tint"]};
        border: 1px solid {t["accent_ai"]};
    }}
    QFrame[slot="true"][accent="water"] {{
        background-color: {t["water_tint"]};
        border: 1px solid {t["accent_water"]};
    }}
    QFrame[slot="true"][accent="botanical"] {{
        background-color: {t["botanical_tint"]};
        border: 1px solid {t["accent_botanical"]};
    }}
    QFrame[slot="true"][accent="warn"] {{
        background-color: {t["warn_tint"]};
        border: 1px solid {t["status_warn"]};
    }}
    QFrame[slot="true"][accent="danger"] {{
        background-color: {t["danger_tint"]};
        border: 1px solid {t["status_danger"]};
    }}
    QLabel[muted="true"] {{
        color: {t["text_muted"]};
    }}
    QLabel[secondary="true"] {{
        color: {t["text_secondary"]};
    }}
    QLabel[mono="true"] {{
        font-family: {MONO_FONT};
    }}
    QLabel[sectionTitle="true"] {{
        font-size: 12px;
        font-weight: 700;
        color: {t["text_primary"]};
        letter-spacing: 0.3px;
    }}
    QPushButton {{
        background-color: {t["bg_slot"]};
        border: 1px solid {t["border_subtle"]};
        border-radius: 10px;
        padding: 6px 12px;
        font-size: 11.5px;
        font-weight: 600;
        color: {t["text_primary"]};
        min-height: 22px;
    }}
    QPushButton:hover {{
        background-color: {t["bg_elevated"]};
        border-color: {t["border_slot"]};
    }}
    QPushButton:disabled {{
        opacity: 0.55;
        color: {t["text_muted"]};
    }}
    QPushButton[pill="true"] {{
        border-radius: 12px;
        padding: 3px 9px;
        min-height: 16px;
        font-size: 10.5px;
    }}
    QPushButton[variant="water"] {{
        background-color: {t["accent_water"]};
        border: 1px solid {t["accent_water"]};
        color: {t["text_on_solid"]};
        font-weight: 700;
    }}
    QPushButton[variant="water"]:hover {{
        background-color: {t["border_active"]};
    }}
    QPushButton[variant="water-tint"] {{
        background-color: {t["water_tint"]};
        border: 1px solid {t["accent_water"]};
        color: {t["accent_water"]};
        font-weight: 700;
    }}
    QPushButton[variant="botanical"] {{
        background-color: {t["accent_botanical"]};
        border: 1px solid {t["accent_botanical"]};
        color: {t["text_on_solid"]};
        font-weight: 700;
    }}
    QPushButton[variant="botanical-tint"] {{
        background-color: {t["botanical_tint"]};
        border: 1px solid {t["accent_botanical"]};
        color: {t["accent_botanical"]};
        font-weight: 700;
    }}
    QPushButton[variant="ai-tint"] {{
        background-color: {t["ai_tint"]};
        border: 1px solid {t["accent_ai"]};
        color: {t["accent_ai"]};
        font-weight: 700;
    }}
    QPushButton[variant="danger-solid"] {{
        background-color: {t["status_danger"]};
        border: 1px solid {t["status_danger"]};
        color: {t["text_on_solid"]};
        font-weight: 700;
    }}
    QPushButton[variant="danger-tint"] {{
        background-color: {t["danger_tint"]};
        border: 1px solid {t["status_danger"]};
        color: {t["status_danger"]};
        font-weight: 700;
    }}
    QPushButton[variant="warn-tint"] {{
        background-color: {t["warn_tint"]};
        border: 1px solid {t["status_warn"]};
        color: {t["status_warn"]};
        font-weight: 700;
    }}
    QPushButton[stepper="true"] {{
        background-color: {t["bg_card"]};
        border: 1px solid {t["border_subtle"]};
        border-radius: 13px;
        min-width: 26px;
        max-width: 26px;
        min-height: 26px;
        max-height: 26px;
        padding: 0px;
        font-size: 13px;
        font-weight: 700;
        color: {t["text_primary"]};
    }}
    QPushButton[stepper="true"]:hover {{
        background-color: {t["bg_elevated"]};
        border-color: {t["border_slot"]};
    }}
    QLabel[badge="true"] {{
        background-color: {t["bg_slot"]};
        border: 1px solid {t["border_subtle"]};
        color: {t["text_secondary"]};
        border-radius: 11px;
        padding: 3px 10px;
        font-size: 10.5px;
        font-weight: 700;
    }}
    QLabel[badge="true"][variant="botanical"] {{
        background-color: {t["botanical_tint"]};
        border: 1px solid {t["accent_botanical"]};
        color: {t["accent_botanical"]};
    }}
    QLabel[badge="true"][variant="water"] {{
        background-color: {t["water_tint"]};
        border: 1px solid {t["accent_water"]};
        color: {t["accent_water"]};
    }}
    QLabel[badge="true"][variant="ai"] {{
        background-color: {t["ai_tint"]};
        border: 1px solid {t["accent_ai"]};
        color: {t["accent_ai"]};
    }}
    QLabel[badge="true"][variant="warn"] {{
        background-color: {t["warn_tint"]};
        border: 1px solid {t["status_warn"]};
        color: {t["status_warn"]};
    }}
    QLabel[badge="true"][variant="danger"] {{
        background-color: {t["danger_tint"]};
        border: 1px solid {t["status_danger"]};
        color: {t["status_danger"]};
    }}
    QLabel[badge="true"][variant="neutral"] {{
        background-color: {t["bg_slot"]};
        border: 1px solid {t["border_subtle"]};
        color: {t["text_secondary"]};
    }}
    QFrame[subTab="true"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 12px;
    }}
    QFrame[subTab="true"]:hover {{
        background-color: {t["bg_slot"]};
        border: 1px solid {t["border_subtle"]};
    }}
    QFrame[subTab="true"][active="true"] {{
        background-color: {t["botanical_tint"]};
        border: 1px solid {t["accent_botanical"]};
    }}
    QPushButton[segBtn="true"] {{
        background-color: {t["bg_card"]};
        border: 1px solid {t["border_subtle"]};
        border-radius: 12px;
        padding: 4px 6px;
        min-height: 20px;
        min-width: 0px;
        font-size: 10.5px;
        font-weight: 600;
        color: {t["text_secondary"]};
    }}
    QPushButton[segBtn="true"]:hover {{
        background-color: {t["bg_elevated"]};
        color: {t["text_primary"]};
    }}
    QPushButton[segBtn="true"][active="true"][tone="botanical"] {{
        background-color: {t["botanical_tint"]};
        border: 1.5px solid {t["accent_botanical"]};
        color: {t["accent_botanical"]};
        font-weight: 700;
    }}
    QPushButton[segBtn="true"][active="true"][tone="water"] {{
        background-color: {t["water_tint"]};
        border: 1.5px solid {t["accent_water"]};
        color: {t["accent_water"]};
        font-weight: 700;
    }}
    QPushButton[segBtn="true"][active="true"][tone="ai"] {{
        background-color: {t["ai_tint"]};
        border: 1.5px solid {t["accent_ai"]};
        color: {t["accent_ai"]};
        font-weight: 700;
    }}
    QPushButton[segBtn="true"][active="true"][tone="danger"] {{
        background-color: {t["danger_tint"]};
        border: 1.5px solid {t["status_danger"]};
        color: {t["status_danger"]};
        font-weight: 700;
    }}
    QProgressBar {{
        background-color: {t["bg_elevated"]};
        border: none;
        border-radius: 4px;
        height: 7px;
        text-align: center;
        font-size: 0px;
    }}
    QProgressBar::chunk {{
        background-color: {t["accent_water"]};
        border-radius: 4px;
    }}
    QPushButton[variant="neutral"] {{
        background-color: {t["bg_slot"]};
        border: 1px solid {t["border_slot"]};
        color: {t["text_secondary"]};
        font-weight: 600;
    }}
    QPushButton[navBtn="true"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 12px;
        padding: 6px 4px;
        font-size: 10.5px;
        font-weight: 600;
        color: {t["text_secondary"]};
    }}
    QPushButton[navBtn="true"]:hover {{
        background-color: {t["bg_elevated"]};
        color: {t["text_primary"]};
    }}
    QPushButton[navBtn="true"][active="true"] {{
        background-color: {t["botanical_tint"]};
        border: 1px solid {t["accent_botanical"]};
        color: {t["accent_botanical"]};
        font-weight: 700;
    }}
    QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
        background-color: {t["bg_slot"]};
        border: 1px solid {t["border_subtle"]};
        border-radius: 10px;
        padding: 6px 10px;
        font-size: 11.5px;
        color: {t["text_primary"]};
        selection-background-color: {t["accent_water"]};
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
        border: 1.5px solid {t["border_active"]};
    }}
    QSlider::groove:horizontal {{
        height: 6px;
        background: {t["bg_elevated"]};
        border-radius: 3px;
    }}
    QSlider::sub-page:horizontal {{
        background: {t["accent_water"]};
        border-radius: 3px;
    }}
    QSlider::handle:horizontal {{
        width: 14px;
        height: 14px;
        margin: -4px 0;
        border-radius: 7px;
        background: {t["bg_card"]};
        border: 2.5px solid {t["accent_water"]};
    }}
    QTableWidget {{
        background-color: {t["bg_card"]};
        border: 1px solid {t["border_subtle"]};
        border-radius: 12px;
        gridline-color: {t["border_subtle"]};
        font-size: 11.5px;
    }}
    QHeaderView::section {{
        background-color: {t["bg_slot"]};
        color: {t["text_secondary"]};
        border: none;
        border-bottom: 1px solid {t["border_subtle"]};
        padding: 7px 10px;
        font-size: 11px;
        font-weight: 700;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {t["border_slot"]};
        border-radius: 4px;
        min-height: 24px;
    }}
    """

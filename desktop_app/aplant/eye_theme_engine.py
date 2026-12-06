"""External hot-reloadable Eye & Glow Theme engine shared by A.Plant Desktop and Island."""

from __future__ import annotations

import copy
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, Signal

from .models import APP_ROOT, TelemetryState
from .oled_engine import map_emotion_to_expr

EYE_THEMES_DIR = APP_ROOT.parent / "eye_themes"
RULES_PATH = EYE_THEMES_DIR / "rules.json"
ISLAND_CSS_PATH = EYE_THEMES_DIR / "island_theme.css"

DEFAULT_STYLE_DATA: Dict[str, Any] = {
    "name": "Island Aura Mặc định",
    "expression": "normal",
    "eye_color": "#FFFFFF",
    "glow_color": "#38BDF8",
    "aurora_left": "#14B8FF",
    "aurora_mid": "#2563EB",
    "aurora_right": "#6D28D9",
    "glow_intensity": 1.0,
    "glow_up": True,
    "badge_icon": "",
    "badge_text": "",
}

DEFAULT_RULES_LIST: List[Dict[str, Any]] = [
    {
        "id": "pose_upside_down",
        "name": "Lật ngược 180° (Đỏ khẩn cấp)",
        "enabled": True,
        "priority": 100,
        "conditions": [{"metric": "pose_state", "op": "==", "value": "UPSIDE_DOWN"}],
        "expression": "dizzy",
        "eye_color": "#FEE2E2",
        "glow_color": "#EF4444",
        "aurora_left": "#EF4444",
        "aurora_mid": "#F97316",
        "aurora_right": "#B91C1C",
        "glow_intensity": 1.3,
        "glow_up": True,
        "badge_icon": "🚨",
        "badge_text": "Lật",
    },
    {
        "id": "pose_tipped",
        "name": "Chậu bị ngã (Cam đỏ cảnh báo)",
        "enabled": True,
        "priority": 95,
        "conditions": [{"metric": "pose_state", "op": "==", "value": "TIPPED_VERTICAL"}],
        "expression": "sad",
        "eye_color": "#FFEDD5",
        "glow_color": "#F97316",
        "aurora_left": "#F97316",
        "aurora_mid": "#EF4444",
        "aurora_right": "#DC2626",
        "glow_intensity": 1.25,
        "glow_up": True,
        "badge_icon": "⚠",
        "badge_text": "Ngã",
    },
    {
        "id": "watering_love",
        "name": "Đang tưới nước (Hồng tím yêu thích)",
        "enabled": True,
        "priority": 90,
        "conditions": [{"metric": "pump_phase", "op": "==", "value": "PUMPING_3S"}],
        "expression": "love",
        "eye_color": "#FFF1F2",
        "glow_color": "#F43F5E",
        "aurora_left": "#38BDF8",
        "aurora_mid": "#EC4899",
        "aurora_right": "#8B5CF6",
        "glow_intensity": 1.25,
        "glow_up": True,
        "badge_icon": "💧",
        "badge_text": "Tưới",
    },
    {
        "id": "tank_empty",
        "name": "Cạn bình nước (Vàng cam)",
        "enabled": True,
        "priority": 85,
        "conditions": [{"metric": "tank_ok", "op": "==", "value": "false"}],
        "expression": "thirsty",
        "eye_color": "#FEF3C7",
        "glow_color": "#F59E0B",
        "aurora_left": "#F59E0B",
        "aurora_mid": "#EF4444",
        "aurora_right": "#B91C1C",
        "glow_intensity": 1.15,
        "glow_up": True,
        "badge_icon": "⚠️",
        "badge_text": "Cạn",
    },
    {
        "id": "soil_dry",
        "name": "Đất khô (< 35% · Vàng hổ phách)",
        "enabled": True,
        "priority": 80,
        "conditions": [{"metric": "soil_pct", "op": "<", "value": 35}],
        "expression": "thirsty",
        "eye_color": "#FEF9C3",
        "glow_color": "#F59E0B",
        "aurora_left": "#FBBF24",
        "aurora_mid": "#F59E0B",
        "aurora_right": "#EA580C",
        "glow_intensity": 1.1,
        "glow_up": True,
        "badge_icon": "🏜️",
        "badge_text": "Khô",
    },
    {
        "id": "cold_dry_ice",
        "name": "Lạnh & Khô (< 20°C & < 60% · Xanh băng)",
        "enabled": True,
        "priority": 70,
        "conditions": [
            {"metric": "temp_c", "op": "<", "value": 20},
            {"metric": "air_hum_pct", "op": "<", "value": 60},
        ],
        "expression": "normal",
        "eye_color": "#E0F9FF",
        "glow_color": "#38BDF8",
        "aurora_left": "#A5F3FC",
        "aurora_mid": "#38BDF8",
        "aurora_right": "#1D4ED8",
        "glow_intensity": 1.2,
        "glow_up": True,
        "badge_icon": "❄️",
        "badge_text": "Lạnh",
    },
    {
        "id": "hot_sunset",
        "name": "Nóng (>= 33°C · Cam đỏ hoàng hôn)",
        "enabled": True,
        "priority": 65,
        "conditions": [{"metric": "temp_c", "op": ">=", "value": 33}],
        "expression": "thirsty",
        "eye_color": "#FEF3C7",
        "glow_color": "#FB923C",
        "aurora_left": "#F59E0B",
        "aurora_mid": "#F97316",
        "aurora_right": "#E11D48",
        "glow_intensity": 1.15,
        "glow_up": True,
        "badge_icon": "🔥",
        "badge_text": "Nóng",
    },
    {
        "id": "dark_night",
        "name": "Trời tối (< 10 Lux · Tím đêm dịu)",
        "enabled": True,
        "priority": 55,
        "conditions": [{"metric": "light_lux", "op": "<", "value": 10}],
        "expression": "sleep",
        "eye_color": "#C7D2FE",
        "glow_color": "#818CF8",
        "aurora_left": "#312E81",
        "aurora_mid": "#4F46E5",
        "aurora_right": "#1E1B4B",
        "glow_intensity": 0.75,
        "glow_up": False,
        "badge_icon": "🌙",
        "badge_text": "Tối",
    },
]

DEFAULT_ISLAND_CSS = """/* External Hot-Reloadable Theme for Island Dynamic Notch (served from d:\\A.Plant\\eye_themes\\island_theme.css) */

.mn.aplant-themed[data-pet] :is(.l-pet, .l-both) .ambient {
  height: 100% !important;
  opacity: clamp(0.15, var(--aplant-glow-int, 1), 1) !important;
  background: linear-gradient(
    90deg,
    var(--aplant-aurora-l, #14B8FF) 0%,
    var(--aplant-aurora-m, #2563EB) 50%,
    var(--aplant-aurora-r, #6D28D9) 100%
  ) !important;
  -webkit-mask: linear-gradient(
    to top,
    rgba(0, 0, 0, 0.96) 0%,
    rgba(0, 0, 0, 0.62) 28%,
    rgba(0, 0, 0, 0.16) 62%,
    transparent 88%
  ) !important;
  mask: linear-gradient(
    to top,
    rgba(0, 0, 0, 0.96) 0%,
    rgba(0, 0, 0, 0.62) 28%,
    rgba(0, 0, 0, 0.16) 62%,
    transparent 88%
  ) !important;
  transition: background 0.45s ease, opacity 0.35s ease, filter 0.35s ease !important;
}

.mn.aplant-themed[data-pet] :is(.l-pet .eye, .mp-face .mp-eye, .hdr-live .mp-eye) {
  background: var(--aplant-eye, #FFFFFF) !important;
  box-shadow:
    0 0 7px 1px var(--aplant-eye, #FFFFFF),
    0 0 16px 3px var(--aplant-glow, #38BDF8) !important;
  transition: background 0.35s ease, box-shadow 0.35s ease, transform 0.25s ease !important;
}

.mn.aplant-themed[data-mood="sleep"][data-pet] :is(.l-pet, .l-both) .ambient {
  opacity: 0.12 !important;
}

@keyframes aplant-glow-up-eyes {
  0% { transform: scale(1); filter: brightness(1); }
  32% { transform: scale(1.22); filter: brightness(1.6) drop-shadow(0 0 10px var(--aplant-glow, #38BDF8)); }
  100% { transform: scale(1); filter: brightness(1); }
}

@keyframes aplant-glow-up-ambient {
  0% { filter: brightness(1) saturate(1); opacity: clamp(0.15, var(--aplant-glow-int, 1), 1); }
  30% { filter: brightness(1.65) saturate(1.45); opacity: 1; }
  100% { filter: brightness(1) saturate(1); opacity: clamp(0.15, var(--aplant-glow-int, 1), 1); }
}

@keyframes aplant-glow-up-shell {
  0% { box-shadow: 0 0 0 0 rgba(56, 189, 248, 0); }
  35% { box-shadow: 0 0 22px 3px var(--aplant-glow, #38BDF8); }
  100% { box-shadow: 0 0 0 0 rgba(56, 189, 248, 0); }
}

.mn.aplant-themed.aplant-glow-up {
  animation: aplant-glow-up-shell 0.95s cubic-bezier(0.22, 1, 0.36, 1) !important;
}

.mn.aplant-themed.aplant-glow-up :is(.l-pet, .l-both) .ambient {
  animation: aplant-glow-up-ambient 0.95s cubic-bezier(0.22, 1, 0.36, 1) !important;
}

.mn.aplant-themed.aplant-glow-up :is(.l-pet .eye, .mp-face .mp-eye) {
  animation: aplant-glow-up-eyes 0.95s cubic-bezier(0.22, 1, 0.36, 1) !important;
}
"""

_INTERACTIVE_EMOTIONS = {
    "WAKING",
    "AI_LISTENING",
    "AI_THINKING",
    "AI_SPEAKING",
    "HAPPY",
    "WINK",
    "STARRY",
    "ANGRY",
    "LOVE",
    "DIZZY",
    "SURPRISED",
    "SAD",
}
_PASSIVE_EMOTIONS = {"NORMAL", "THIRSTY", "SLEEPY"}


@dataclass
class ResolvedEyeVisual:
    rule_id: str = "default"
    rule_name: str = "Island Aura Mặc định"
    expression: str = "normal"
    eye_color: str = "#FFFFFF"
    glow_color: str = "#38BDF8"
    aurora_left: str = "#14B8FF"
    aurora_mid: str = "#2563EB"
    aurora_right: str = "#6D28D9"
    glow_intensity: float = 1.0
    glow_up: bool = True
    glow_up_seq: int = 0
    badge_icon: str = ""
    badge_text: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _match_condition(state: TelemetryState, cond: Dict[str, Any]) -> bool:
    metric = str(cond.get("metric", "")).strip()
    op = str(cond.get("op", "==")).strip()
    raw_val = cond.get("value", "")
    if not metric or not hasattr(state, metric):
        return False

    actual = getattr(state, metric)
    if isinstance(actual, bool):
        expected = str(raw_val).strip().lower() in ("true", "1", "yes", "on") if not isinstance(raw_val, bool) else raw_val
        return actual == expected if op == "==" else (actual != expected if op == "!=" else False)

    if isinstance(actual, (int, float)):
        try:
            target = float(raw_val)
        except (TypeError, ValueError):
            return False
        val = float(actual)
        if op == "<":
            return val < target
        if op == "<=":
            return val <= target
        if op == ">":
            return val > target
        if op == ">=":
            return val >= target
        if op == "==":
            return abs(val - target) < 1e-6
        if op == "!=":
            return abs(val - target) >= 1e-6
        return False

    actual_s = str(actual).strip().upper()
    target_s = str(raw_val).strip().upper()
    if op == "==":
        return actual_s == target_s
    if op == "!=":
        return actual_s != target_s
    return False


class EyeThemeEngine(QObject):
    """Loads, hot-reloads, and evaluates external eye/glow rules for Desktop & Island."""

    theme_changed = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._data: Dict[str, Any] = {}
        self._rules_mtime_ns: int = 0
        self._css_mtime_ns: int = 0
        self._css_ver: int = 1
        self._glow_up_seq: int = 0
        self._last_sig: Optional[tuple[str, str]] = None
        self._ensure_files()
        self.reload(emit=False)

    def _ensure_files(self) -> None:
        EYE_THEMES_DIR.mkdir(parents=True, exist_ok=True)
        if not RULES_PATH.exists():
            payload = {
                "version": 1,
                "default_style": copy.deepcopy(DEFAULT_STYLE_DATA),
                "rules": copy.deepcopy(DEFAULT_RULES_LIST),
            }
            RULES_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if not ISLAND_CSS_PATH.exists():
            ISLAND_CSS_PATH.write_text(DEFAULT_ISLAND_CSS, encoding="utf-8")

    def reload(self, emit: bool = True) -> None:
        self._ensure_files()
        try:
            st = RULES_PATH.stat()
            self._rules_mtime_ns = st.st_mtime_ns
            raw = json.loads(RULES_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = raw
        except Exception:
            if not self._data:
                self._data = {
                    "version": 1,
                    "default_style": copy.deepcopy(DEFAULT_STYLE_DATA),
                    "rules": copy.deepcopy(DEFAULT_RULES_LIST),
                }
        self._data.setdefault("default_style", copy.deepcopy(DEFAULT_STYLE_DATA))
        self._data.setdefault("rules", [])
        if emit:
            self.theme_changed.emit()

    def _hot_check_rules(self) -> None:
        try:
            st = RULES_PATH.stat()
            if st.st_mtime_ns != self._rules_mtime_ns:
                self.reload(emit=True)
        except Exception:
            pass

    def get_default_style(self) -> Dict[str, Any]:
        base = copy.deepcopy(DEFAULT_STYLE_DATA)
        base.update(self._data.get("default_style", {}))
        return base

    def set_default_style(self, style: Dict[str, Any]) -> None:
        cur = self.get_default_style()
        cur.update(style)
        self._data["default_style"] = cur
        self.save()

    def get_rules(self) -> List[Dict[str, Any]]:
        self._hot_check_rules()
        rules = [copy.deepcopy(r) for r in self._data.get("rules", []) if isinstance(r, dict)]
        rules.sort(key=lambda r: int(r.get("priority", 0)), reverse=True)
        return rules

    def upsert_rule(self, rule: Dict[str, Any]) -> None:
        rid = str(rule.get("id", "")).strip()
        if not rid:
            return
        rules = [r for r in self._data.get("rules", []) if isinstance(r, dict)]
        replaced = False
        for idx, existing in enumerate(rules):
            if str(existing.get("id", "")) == rid:
                rules[idx] = copy.deepcopy(rule)
                replaced = True
                break
        if not replaced:
            rules.append(copy.deepcopy(rule))
        self._data["rules"] = rules
        self.save()

    def delete_rule(self, rule_id: str) -> None:
        self._data["rules"] = [
            r for r in self._data.get("rules", []) if isinstance(r, dict) and str(r.get("id", "")) != rule_id
        ]
        self.save()

    def reset_defaults(self) -> None:
        self._data = {
            "version": 1,
            "default_style": copy.deepcopy(DEFAULT_STYLE_DATA),
            "rules": copy.deepcopy(DEFAULT_RULES_LIST),
        }
        self.save()

    def save(self) -> None:
        EYE_THEMES_DIR.mkdir(parents=True, exist_ok=True)
        RULES_PATH.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            self._rules_mtime_ns = RULES_PATH.stat().st_mtime_ns
        except Exception:
            pass
        self._glow_up_seq += 1
        self.theme_changed.emit()

    def force_glow_up(self) -> int:
        self._glow_up_seq += 1
        return self._glow_up_seq

    def read_island_css(self) -> str:
        self._ensure_files()
        try:
            return ISLAND_CSS_PATH.read_text(encoding="utf-8")
        except Exception:
            return DEFAULT_ISLAND_CSS

    def write_island_css(self, css_text: str) -> None:
        EYE_THEMES_DIR.mkdir(parents=True, exist_ok=True)
        ISLAND_CSS_PATH.write_text(css_text, encoding="utf-8")
        try:
            self._css_mtime_ns = ISLAND_CSS_PATH.stat().st_mtime_ns
        except Exception:
            pass
        self._css_ver += 1
        self.theme_changed.emit()

    def reset_island_css(self) -> None:
        self.write_island_css(DEFAULT_ISLAND_CSS)

    def get_css_version(self) -> int:
        try:
            st = ISLAND_CSS_PATH.stat()
            if st.st_mtime_ns != self._css_mtime_ns:
                self._css_mtime_ns = st.st_mtime_ns
                self._css_ver += 1
        except Exception:
            pass
        return self._css_ver

    def evaluate(
        self,
        state: TelemetryState,
        preview_rule: Optional[Dict[str, Any]] = None,
    ) -> ResolvedEyeVisual:
        if preview_rule is not None:
            base = self.get_default_style()
            base.update(preview_rule)
            return ResolvedEyeVisual(
                rule_id=str(base.get("id", "preview")),
                rule_name=str(base.get("name", "Xem trước")),
                expression=str(base.get("expression", "normal")).lower(),
                eye_color=str(base.get("eye_color", "#FFFFFF")),
                glow_color=str(base.get("glow_color", "#38BDF8")),
                aurora_left=str(base.get("aurora_left", "#14B8FF")),
                aurora_mid=str(base.get("aurora_mid", "#2563EB")),
                aurora_right=str(base.get("aurora_right", "#6D28D9")),
                glow_intensity=float(base.get("glow_intensity", 1.0)),
                glow_up=bool(base.get("glow_up", True)),
                glow_up_seq=self._glow_up_seq,
                badge_icon=str(base.get("badge_icon", "")),
                badge_text=str(base.get("badge_text", "")),
            )

        self._hot_check_rules()
        style = self.get_default_style()
        matched_id = "default"
        matched_name = str(style.get("name", "Island Aura Mặc định"))

        rules = [r for r in self._data.get("rules", []) if isinstance(r, dict) and r.get("enabled", True)]
        rules.sort(key=lambda r: int(r.get("priority", 0)), reverse=True)

        for rule in rules:
            conds = rule.get("conditions", [])
            if isinstance(conds, list) and conds and all(_match_condition(state, c) for c in conds if isinstance(c, dict)):
                style.update(rule)
                matched_id = str(rule.get("id", "rule"))
                matched_name = str(rule.get("name", matched_id))
                break

        expr = str(style.get("expression", "normal")).lower()
        glow_int = float(style.get("glow_intensity", 1.0))

        emo_u = (state.emotion or "NORMAL").strip().upper()
        if state.power_state == "SLEEPING":
            expr = "sleep"
            glow_int = min(glow_int, 0.15)
        elif emo_u in ("WAKING", "AI_LISTENING", "AI_THINKING", "AI_SPEAKING", "HAPPY", "WINK", "STARRY", "ANGRY"):
            expr = map_emotion_to_expr(emo_u, state.power_state)
        elif emo_u in _INTERACTIVE_EMOTIONS and matched_id == "default":
            expr = map_emotion_to_expr(emo_u, state.power_state)
        elif emo_u in ("LOVE", "DIZZY") and matched_id not in ("watering_love", "pose_upside_down"):
            expr = map_emotion_to_expr(emo_u, state.power_state)
        elif matched_id == "default" and emo_u not in _PASSIVE_EMOTIONS:
            expr = map_emotion_to_expr(emo_u, state.power_state)

        glow_up = bool(style.get("glow_up", True))
        sig = (matched_id, expr)
        if self._last_sig is None:
            self._last_sig = sig
        elif sig != self._last_sig:
            self._last_sig = sig
            if glow_up and expr != "sleep":
                self._glow_up_seq += 1

        return ResolvedEyeVisual(
            rule_id=matched_id,
            rule_name=matched_name,
            expression=expr,
            eye_color=str(style.get("eye_color", "#FFFFFF")),
            glow_color=str(style.get("glow_color", "#38BDF8")),
            aurora_left=str(style.get("aurora_left", "#14B8FF")),
            aurora_mid=str(style.get("aurora_mid", "#2563EB")),
            aurora_right=str(style.get("aurora_right", "#6D28D9")),
            glow_intensity=max(0.1, min(1.6, glow_int)),
            glow_up=glow_up,
            glow_up_seq=self._glow_up_seq,
            badge_icon=str(style.get("badge_icon", "")),
            badge_text=str(style.get("badge_text", "")),
        )

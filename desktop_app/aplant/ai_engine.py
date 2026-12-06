"""Multi-tier AI Assistant: Offline Keyword Engine (<10ms) + Grounded LLM Client."""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import requests
from PySide6.QtCore import QObject, Signal

from .models import AppSettings, TelemetryState

CMD_RE = re.compile(r"\[CMD:([A-Z0-9_]+)\]")
EMO_RE = re.compile(r"\[EMO:([A-Z0-9_]+)\]")
WAKE_WORDS = ("cay oi", "mam oi", "mam xanh oi", "hey plant", "be cay")

_CMD_ALIASES: Dict[str, str] = {
    "WATER": "WATER_3S",
    "WATER_3S": "WATER_3S",
    "WATER_PULSE": "WATER_3S",
    "PUMP": "WATER_3S",
    "PUMP_ON": "WATER_3S",
    "ESTOP": "ESTOP",
    "STOP": "ESTOP",
    "STOP_PUMP": "ESTOP",
    "PUMP_OFF": "ESTOP",
    "SLEEP": "SLEEP",
    "SLEEPY": "SLEEP",
    "GO_SLEEP": "SLEEP",
    "WAKE": "WAKE",
    "WAKE_UP": "WAKE",
    "WAKING": "WAKE",
}


def _strip_accents(text: str) -> str:
    s = unicodedata.normalize("NFD", text.lower().strip())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _normalize_commands(raw_cmds: List[str]) -> List[str]:
    out: List[str] = []
    for raw in raw_cmds:
        mapped = _CMD_ALIASES.get(raw.strip().upper())
        if mapped and mapped not in out:
            out.append(mapped)
    return out


@dataclass
class KeywordResult:
    matched: bool
    intent: str = ""
    reply: str = ""
    command: Optional[str] = None
    emotion: Optional[str] = None


def match_offline_keyword(text: str, t: TelemetryState, overwater_lock_pct: float = 80.0) -> KeywordResult:
    plain = _strip_accents(text)
    if not plain:
        return KeywordResult(False)

    if any(
        k in plain
        for k in (
            "dung lai",
            "tat bom",
            "dung bom",
            "ngung tuoi",
            "ngung bom",
            "dung khan",
            "estop",
            "khong tuoi nua",
            "thoi tuoi",
        )
    ):
        return KeywordResult(True, "ESTOP", "Rồi rồi, tui ngắt bơm ngay lập tức đây Sen!", "ESTOP", "SURPRISED")

    water_negative_or_question = any(
        q in plain for q in ("khong tuoi", "dung tuoi", "co nen tuoi", "khi nao tuoi", "bao gio tuoi", "tai sao tuoi")
    )
    if not water_negative_or_question and any(
        k in plain
        for k in (
            "tuoi nuoc",
            "tuoi cay",
            "tuoi 1 xung",
            "tuoi mot xung",
            "tuoi xung",
            "tuoi di",
            "tuoi giup",
            "tuoi ho",
            "tuoi them",
            "tuoi nhe",
            "tuoi nha",
            "cho uong",
            "bom nuoc",
            "bat bom",
        )
    ):
        if not t.tank_ok:
            return KeywordResult(
                True,
                "WATER_EMPTY",
                "Bình nước cạn đáy rồi Sen ơi, châm thêm nước giúp tui nhé!",
                None,
                "THIRSTY",
            )
        if t.soil_pct >= float(overwater_lock_pct):
            return KeywordResult(
                True,
                "WATER_WET",
                f"Đất đang ẩm tới {t.soil_pct:.0f}% (>= {overwater_lock_pct:.0f}%) rồi, tưới nữa là tui úng rễ mất!",
                None,
                "SURPRISED",
            )
        if t.is_pump_locked:
            return KeywordResult(
                True,
                "WATER_LOCKED",
                f"Bơm đang tạm khóa ({t.lock_reason}), Sen kiểm tra giúp tui trước nha!",
                None,
                "SAD",
            )
        return KeywordResult(True, "WATER_3S", "Aaa mát quá, tui kích hoạt tưới 1 xung 3s rồi đó Sen!", "WATER_3S", "LOVE")

    sleep_question = any(q in plain for q in ("ngu chua", "co ngu khong", "dang ngu"))
    if not sleep_question and any(
        k in plain
        for k in (
            "di ngu",
            "ngu di",
            "ngu thoi",
            "ngu nhe",
            "ngu nha",
            "tat mat",
            "tat man hinh",
            "tat oled",
            "che do ngu",
            "cho ngu",
        )
    ):
        return KeywordResult(True, "SLEEP", "Chúc Sen ngủ ngon nha, tui nhắm mắt khò đây!", "SLEEP", "SLEEP")

    if any(
        k in plain
        for k in (
            "day di",
            "thuc day",
            "mo mat",
            "day thoi",
            "tinh day",
            "danh thuc",
            "bat man hinh",
            "mo man hinh",
            "bat oled",
            "day nhe",
            "day nha",
        )
    ):
        return KeywordResult(True, "WAKE", "Tui tỉnh táo rồi nè Sen ơi, sẵn sàng trò chuyện!", "WAKE", "HAPPY")

    if any(k in plain for k in ("bao cao", "hom nay sao", "khoe khong", "thong so", "nhiet do", "do am", "cam bien")):
        tank = "còn đầy" if t.tank_ok else "đã cạn"
        mood_msg = "khỏe re luôn" if t.soil_pct >= t.threshold_pct and t.tank_ok else "hơi khát nước nè"
        return KeywordResult(
            True,
            "SENSOR_REPORT",
            f"Phòng đang {t.temp_c:.1f}°C, ánh sáng {t.light_lux:.0f} lx dịu mắt lắm Sen! Đất {t.soil_pct:.0f}% và bình {tank}, tui {mood_msg}!",
            None,
            "HAPPY" if t.soil_pct >= t.threshold_pct else "THIRSTY",
        )

    if any(plain == w for w in WAKE_WORDS):
        return KeywordResult(True, "WAKE_PING", "Dạ có tui đây Sen ơi! Sen muốn kiểm tra cây hay tưới nước nào?", "WAKE", "HAPPY")

    return KeywordResult(False)


class AIEngine(QObject):
    """Non-blocking grounded chat engine using Offline Keywords + OpenAI-compatible router."""

    reply_ready = Signal(dict)  # {text, tool_chip, commands, emotion, latency_ms, provider}

    def __init__(self, config: AppSettings, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.history: List[Dict[str, str]] = []
        self.total_turns_today = 0
        self.offline_kw_count = 0
        self.llm_call_count = 0
        self.est_tokens_today = 0
        self.last_error: str = ""

    def clear_history(self) -> None:
        self.history.clear()

    def get_stats(self) -> Dict[str, int]:
        return {
            "total_turns_today": self.total_turns_today,
            "offline_kw_count": self.offline_kw_count,
            "llm_call_count": self.llm_call_count,
            "est_tokens_today": self.est_tokens_today,
        }

    def ask_async(self, user_text: str, state: TelemetryState) -> None:
        threading.Thread(target=self._worker, args=(user_text, state), daemon=True).start()

    @staticmethod
    def _get_llm_timeout(mode: str) -> Tuple[float, float]:
        if mode == "full_ai":
            return (5.0, 25.0)
        return (3.0, 12.0)

    @staticmethod
    def _extract_response_content(resp: requests.Response) -> str:
        try:
            data = resp.json()
            if isinstance(data, dict):
                choices = data.get("choices") or []
                if choices:
                    msg = choices[0].get("message") or {}
                    content = msg.get("content") or choices[0].get("text") or ""
                    if isinstance(content, str) and content.strip():
                        return content.strip()
        except ValueError:
            pass

        # Fallback parse for SSE chunked responses (data: {...})
        parts: List[str] = []
        for raw_line in resp.text.splitlines():
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            payload_str = line[5:].strip()
            if not payload_str or payload_str == "[DONE]":
                continue
            try:
                chunk = json.loads(payload_str)
            except ValueError:
                continue
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            text_part = delta.get("content")
            if not text_part:
                msg = choices[0].get("message") or {}
                text_part = msg.get("content")
            if isinstance(text_part, str) and text_part:
                parts.append(text_part)
        return "".join(parts).strip()

    def _emit_keyword_result(self, kw: KeywordResult, t0: float, provider: str = "offline_keyword") -> None:
        self.total_turns_today += 1
        self.offline_kw_count += 1
        ms = max(4, int((time.perf_counter() - t0) * 1000))
        cmds = [kw.command] if kw.command else []
        if cmds:
            chip = f"⚡ Lệnh phần cứng: {cmds[0]}"
        elif kw.intent in ("WATER_EMPTY", "WATER_WET", "WATER_LOCKED"):
            chip = f"⚠ Khóa an toàn: {kw.intent}"
        else:
            chip = "Đã đọc 5 cảm biến trực tiếp"
        self.reply_ready.emit({
            "text": kw.reply,
            "tool_chip": chip,
            "commands": cmds,
            "emotion": kw.emotion or "HAPPY",
            "latency_ms": ms,
            "provider": provider,
        })

    def _worker(self, user_text: str, state: TelemetryState) -> None:
        t0 = time.perf_counter()
        mode = getattr(self.config, "ai_mode", "hybrid")
        overwater_pct = float(getattr(self.config, "overwater_lock_pct", 80))
        kw = match_offline_keyword(user_text, state, overwater_pct)

        # ESTOP is safety-critical and must execute immediately in every mode
        if kw.matched and kw.intent == "ESTOP":
            self._emit_keyword_result(kw, t0)
            return

        use_kw = mode == "keyword_only" or (mode == "hybrid" and getattr(self.config, "prioritize_offline_kw", True))
        if use_kw and kw.matched:
            self._emit_keyword_result(kw, t0)
            return

        if mode == "keyword_only":
            self.total_turns_today += 1
            self.offline_kw_count += 1
            ms = max(4, int((time.perf_counter() - t0) * 1000))
            self.reply_ready.emit({
                "text": f"Chế độ chỉ Keyword: đất {state.soil_pct:.0f}%, nhiệt độ {state.temp_c:.1f}°C, sáng {state.light_lux:.0f} lx!",
                "tool_chip": "Offline Keyword Only",
                "commands": [],
                "emotion": "HAPPY",
                "latency_ms": ms,
                "provider": "offline_keyword",
            })
            return

        reply_text, provider = self._call_llm(user_text, state, mode)
        if not reply_text:
            if kw.matched:
                self._emit_keyword_result(kw, t0, provider="offline_fallback")
                return
            tank = "đủ nước" if state.tank_ok else "cạn bình"
            reply_text = (
                f"Hiện đất {state.soil_pct:.0f}%, nhiệt độ {state.temp_c:.1f}°C, sáng {state.light_lux:.0f} lx và bình {tank}. "
                "Tui đang nghe Sen nè!"
            )
            provider = "grounded_fallback"
            tool_chip = "⚠ 9Router lỗi · Dự phòng cảm biến"
            cmds: List[str] = []
            emos: List[str] = []
            clean_text = reply_text
        else:
            self.llm_call_count += 1
            self.est_tokens_today += max(80, (len(user_text) + len(reply_text)) // 2 + 120)
            cmds = _normalize_commands(CMD_RE.findall(reply_text))
            emos = EMO_RE.findall(reply_text)
            clean_text = EMO_RE.sub("", CMD_RE.sub("", reply_text)).strip()

            if kw.matched and kw.command and kw.command not in cmds:
                cmds.append(kw.command)

            water_blocked = state.is_pump_locked or state.soil_pct >= overwater_pct
            if water_blocked and "WATER_3S" in cmds:
                cmds = [c for c in cmds if c != "WATER_3S"]

            if cmds:
                tool_chip = f"⚡ Lệnh phần cứng: {', '.join(cmds)}"
            elif kw.intent in ("WATER_EMPTY", "WATER_WET", "WATER_LOCKED") or (
                water_blocked and "WATER_3S" in _normalize_commands(CMD_RE.findall(reply_text))
            ):
                reason = state.lock_reason or f"Độ ẩm đất {state.soil_pct:.0f}% >= {overwater_pct:.0f}%"
                tool_chip = f"⚠ Khóa bơm: {reason}"
            else:
                tool_chip = "Đã đọc 5 cảm biến trực tiếp"

        self.total_turns_today += 1
        ms = max(12, int((time.perf_counter() - t0) * 1000))

        max_msgs = max(2, int(getattr(self.config, "ai_memory_turns", 6)) * 2)
        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": clean_text})
        self.history = self.history[-max_msgs:]

        self.reply_ready.emit({
            "text": clean_text,
            "tool_chip": tool_chip,
            "commands": cmds,
            "emotion": emos[0] if emos else (kw.emotion or "HAPPY"),
            "latency_ms": ms,
            "provider": provider,
        })

    def _resolve_models(self) -> List[str]:
        configured = [m.strip() for m in getattr(self.config, "llm_models", []) if isinstance(m, str) and m.strip()]
        primary = (getattr(self.config, "ai_model", "") or "").strip()
        models: List[str] = []
        if primary and primary not in configured:
            models.append(primary)
        for m in configured:
            if m not in models:
                models.append(m)
        if not models and primary:
            models.append(primary)
        return models

    def _call_llm(self, user_text: str, s: TelemetryState, mode: str = "hybrid") -> tuple[str, str]:
        lock_reason = s.lock_reason or "none"
        sensor_ctx = (
            f"[CẢM BIẾN THẬT] soil_pct={s.soil_pct:.1f}%, temp_c={s.temp_c:.1f}°C, "
            f"air_hum={s.air_hum_pct:.1f}%, light_lux={s.light_lux:.0f}, press_hpa={s.press_hpa:.1f}, "
            f"tank_ok={s.tank_ok}, pose={s.pose_state}, tilt={s.tilt_total:.0f}°, "
            f"power_state={s.power_state}, pump_locked={s.is_pump_locked}, lock_reason={lock_reason}"
        )
        safety_note = "Nếu pump_locked=True thì KHÔNG gắn [CMD:WATER_3S], hãy giải thích lý do an toàn."
        style_note = f"Phong cách: {self.config.ai_persona}."
        messages = [
            {"role": "system", "content": f"{self.config.plant_persona}\n{safety_note}\n{style_note}\n{sensor_ctx}"},
            *self.history[-6:],
            {"role": "user", "content": user_text},
        ]
        headers = {"Content-Type": "application/json"}
        if self.config.router_api_key:
            headers["Authorization"] = f"Bearer {self.config.router_api_key}"

        timeout = self._get_llm_timeout(mode)
        models = self._resolve_models()
        errors: List[str] = []

        for ep in self.config.router_endpoints:
            url = ep.rstrip("/") + "/chat/completions"
            for model in models:
                try:
                    resp = requests.post(
                        url,
                        headers=headers,
                        json={
                            "model": model,
                            "messages": messages,
                            "temperature": 0.65,
                            "max_tokens": 300,
                            "stream": False,
                        },
                        timeout=timeout,
                    )
                    if resp.status_code == 200:
                        content = self._extract_response_content(resp)
                        if content:
                            self.last_error = ""
                            return content, f"llm:{model}"
                        errors.append(f"{ep} ({model}): empty content")
                    else:
                        errors.append(f"{ep} ({model}): HTTP {resp.status_code}")
                except Exception as exc:
                    errors.append(f"{ep} ({model}): {exc}")

        self.last_error = " | ".join(errors[-3:])
        return "", ""

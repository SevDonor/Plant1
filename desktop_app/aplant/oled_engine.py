"""Dual-OLED (64x128) pixel-art loader & vector fallback renderer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from .models import APP_ROOT

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None

OLED_ASSETS_DIR = APP_ROOT.parent / "prototype" / "oled_assets"

EXPR_LABELS: Dict[str, str] = {
    "normal": "Bình thường",
    "happy": "Vui vẻ (^ ‿ ^)",
    "wink": "Nháy mắt",
    "love": "Yêu thích (♥_♥)",
    "starry": "Lấp lánh (✦_✦)",
    "listening": "Đang nghe (o_o)",
    "thinking": "AI Suy nghĩ (-_-)",
    "thirsty": "Khát / Cạn (><)",
    "sad": "Buồn khóc (T_T)",
    "angry": "Giận dữ",
    "dizzy": "Chóng mặt (@_@)",
    "sleep": "Đang ngủ (0mA)",
}

STYLE_NAMES: Dict[str, str] = {
    "aura": "Mắt Tinh Linh",
    "bot": "Robot Cyber",
    "cat": "Mèo Neko",
    "owl": "Cú Đêm",
    "fox": "Cáo Lửa",
    "unicorn": "Kỳ Lân",
}

STYLE_ORDER: List[str] = ["aura", "bot", "cat", "owl", "fox", "unicorn"]
ALL_EXPRS: List[str] = list(EXPR_LABELS.keys())


def map_emotion_to_expr(emotion: str, power_state: str = "ACTIVE") -> str:
    if power_state == "SLEEPING":
        return "sleep"
    e = (emotion or "HAPPY").strip().upper()
    mapping = {
        "SLEEP": "sleep",
        "SLEEPY": "sleep",
        "WAKING": "wink",
        "PLAYFUL": "happy",
        "WATERING": "love",
        "LOVE": "love",
        "THIRSTY": "thirsty",
        "TIPPED_VERTICAL": "sad",
        "SAD": "sad",
        "SURPRISED": "thirsty",
        "UPSIDE_DOWN": "dizzy",
        "SHAKE_PANIC": "dizzy",
        "DIZZY": "dizzy",
        "AI_LISTENING": "listening",
        "AI_THINKING": "thinking",
        "AI_SPEAKING": "happy",
        "HAPPY": "happy",
        "NORMAL": "normal",
    }
    if e in mapping:
        return mapping[e]
    low = e.lower()
    return low if low in EXPR_LABELS else "normal"


def map_emotion_to_island_mood(emotion: str, power_state: str = "ACTIVE") -> str:
    if power_state == "SLEEPING":
        return "sleep"
    expr = map_emotion_to_expr(emotion, power_state)
    return {
        "normal": "idle",
        "happy": "happy",
        "wink": "wink",
        "love": "love",
        "starry": "starry",
        "listening": "focused",
        "thinking": "relaxed",
        "thirsty": "thirsty",
        "sad": "cry",
        "angry": "angry",
        "dizzy": "dizzy",
        "sleep": "sleep",
    }.get(expr, "idle")


def make_clear_images() -> Tuple[QImage, QImage]:
    def _blk() -> QImage:
        img = QImage(64, 128, QImage.Format_ARGB32)
        img.fill(QColor(0, 0, 0))
        return img

    return _blk(), _blk()


def pack_qimage_to_ssd1309(img: QImage, rot_deg: int = 90) -> bytes:
    """Pack a QImage (typically 64x128) into 1024-byte SSD1309 page-addressed format (128x64)."""
    rot = int(rot_deg) % 360
    if img.isNull():
        return bytes(1024)

    if rot in (90, 270):
        src_img = img if (img.width() == 64 and img.height() == 128) else img.scaled(
            64, 128, Qt.IgnoreAspectRatio, Qt.FastTransformation
        )
    else:
        canvas = QImage(128, 64, QImage.Format_ARGB32)
        canvas.fill(QColor(0, 0, 0))
        scaled = img.scaled(128, 64, Qt.KeepAspectRatio, Qt.FastTransformation)
        painter = QPainter(canvas)
        painter.drawImage((128 - scaled.width()) // 2, (64 - scaled.height()) // 2, scaled)
        painter.end()
        src_img = canvas

    gray = src_img.convertToFormat(QImage.Format_Grayscale8)
    w, h = gray.width(), gray.height()
    bpl = gray.bytesPerLine()

    if np is not None:
        raw_bytes = bytes(gray.constBits())
        arr2d = np.frombuffer(raw_bytes, dtype=np.uint8).reshape((h, bpl))[:, :w]
        bits = (arr2d > 80).astype(np.uint8)
        if rot == 90:
            phys = np.flipud(bits.T)
        elif rot == 270:
            phys = np.fliplr(bits.T)
        elif rot == 180:
            phys = bits[::-1, ::-1]
        else:
            phys = bits
        buf = bytearray(1024)
        weights = (1 << np.arange(8, dtype=np.uint8))[:, None]
        for page in range(8):
            slice_8 = phys[page * 8 : (page + 1) * 8, :]
            buf[page * 128 : (page + 1) * 128] = np.sum(slice_8 * weights, axis=0, dtype=np.uint8).tobytes()
        return bytes(buf)

    # Pure-Python fallback if numpy is unavailable
    phys_rows = [[0] * 128 for _ in range(64)]
    for y in range(h):
        line = bytes(gray.scanLine(y))
        for x in range(w):
            val = 1 if line[x] > 80 else 0
            if rot == 90:
                px, py = y, 63 - x
            elif rot == 270:
                px, py = 127 - y, x
            elif rot == 180:
                px, py = 127 - x, 63 - y
            else:
                px, py = x, y
            if 0 <= px < 128 and 0 <= py < 64:
                phys_rows[py][px] = val
    buf = bytearray(1024)
    for page in range(8):
        base_y = page * 8
        for col in range(128):
            byte_val = 0
            for bit in range(8):
                if phys_rows[base_y + bit][col]:
                    byte_val |= 1 << bit
            buf[page * 128 + col] = byte_val
    return bytes(buf)


class OledLibrary:
    """Loads 64x128 dual-OLED GIF/PNG assets if available."""

    def __init__(self, assets_dir: Path = OLED_ASSETS_DIR) -> None:
        self.assets_dir = assets_dir
        self.manifest: Dict[str, Any] = {}
        self.available = False
        self._cache: Dict[Tuple[str, str, bool], Tuple[List[QImage], List[QImage], int]] = {}
        self._ssd_cache: Dict[Tuple[str, str, bool, int, int], Tuple[List[bytes], int]] = {}
        self._load()

    def _load(self) -> None:
        mpath = self.assets_dir / "manifest.json"
        if not mpath.is_file():
            return
        try:
            self.manifest = json.loads(mpath.read_text(encoding="utf-8"))
            self.available = bool(self.manifest.get("styles"))
        except Exception:
            self.available = False

    def _read_frames(self, rel_path: str) -> List[QImage]:
        p = self.assets_dir / rel_path
        if not p.is_file():
            return []
        reader = QImageReader(str(p))
        frames: List[QImage] = []
        while True:
            img = reader.read()
            if img.isNull():
                break
            frames.append(img.convertToFormat(QImage.Format_ARGB32))
            if not reader.jumpToNextImage():
                break
        return frames

    def get_frames(self, style: str, expr: str, animated: bool = True) -> Tuple[List[QImage], List[QImage], int]:
        if not self.available:
            bl, br = make_clear_images()
            return [bl], [br], 120
        styles = self.manifest.get("styles", {})
        s = style if style in styles else "aura"
        exps = styles.get(s, {}).get("expressions", {})
        e = expr if expr in exps else ("normal" if "normal" in exps else next(iter(exps), ""))
        key = (s, e, bool(animated))
        if key in self._cache:
            return self._cache[key]
        entry = exps.get(e, {})
        ms = int(entry.get("frame_ms", 90))
        if animated and entry.get("gif_L") and entry.get("gif_R"):
            fl = self._read_frames(entry["gif_L"])
            fr = self._read_frames(entry["gif_R"])
        else:
            fl = self._read_frames(entry.get("png_L", "")) if entry.get("png_L") else []
            fr = self._read_frames(entry.get("png_R", "")) if entry.get("png_R") else []
        if not fl or not fr:
            bl, br = make_clear_images()
            fl, fr = [bl], [br]
        res = (fl, fr, ms)
        self._cache[key] = res
        return res

    def _resolve_entry(self, style: str, expr: str) -> Tuple[str, str, Dict[str, Any]]:
        styles = self.manifest.get("styles", {})
        s = style if style in styles else ("aura" if "aura" in styles else next(iter(styles), ""))
        exps = styles.get(s, {}).get("expressions", {})
        if expr in exps:
            return s, expr, exps[expr]
        if "aura" in styles:
            aura_exps = styles["aura"].get("expressions", {})
            if expr in aura_exps:
                return "aura", expr, aura_exps[expr]
        fallback_e = "normal" if "normal" in exps else next(iter(exps), "")
        return s, fallback_e, exps.get(fallback_e, {})

    def get_ssd1309_frames(
        self,
        style: str,
        expr: str,
        animated: bool = True,
        rot_l: int = 90,
        rot_r: int = 270,
    ) -> Tuple[List[bytes], int]:
        """Return (list_of_2048B_frames, frame_ms) ready to send via OLED_PAIR:."""
        if not self.available:
            return [], 120
        rl = int(rot_l) % 360
        rr = int(rot_r) % 360
        s, e, entry = self._resolve_entry(style, expr)
        key = (s, e, bool(animated), rl, rr)
        if key in self._ssd_cache:
            return self._ssd_cache[key]

        ms = int(entry.get("frame_ms", 90))
        frames: List[bytes] = []

        if (rl, rr) in ((90, 270), (270, 90)):
            if animated and entry.get("anim_2048"):
                apath = self.assets_dir / entry["anim_2048"]
                if apath.is_file():
                    raw = apath.read_bytes()
                    usable = len(raw) - (len(raw) % 2048)
                    frames = [raw[i : i + 2048] for i in range(0, usable, 2048)]
            if not frames and entry.get("pair_2048"):
                ppath = self.assets_dir / entry["pair_2048"]
                if ppath.is_file():
                    raw = ppath.read_bytes()
                    if len(raw) >= 2048:
                        frames = [raw[:2048]]
            if not frames and entry.get("ssd1309_L") and entry.get("ssd1309_R"):
                lp = self.assets_dir / entry["ssd1309_L"]
                rp = self.assets_dir / entry["ssd1309_R"]
                if lp.is_file() and rp.is_file():
                    lb = lp.read_bytes()
                    rb = rp.read_bytes()
                    if len(lb) >= 1024 and len(rb) >= 1024:
                        frames = [lb[:1024] + rb[:1024]]

        if not frames:
            fl, fr, ms = self.get_frames(s, e, animated=animated)
            pack_l = 0 if (rl, rr) in ((0, 0), (180, 180)) else rl
            pack_r = 0 if (rl, rr) in ((0, 0), (180, 180)) else rr
            cnt = min(len(fl), len(fr))
            for i in range(cnt):
                frames.append(pack_qimage_to_ssd1309(fl[i], pack_l) + pack_qimage_to_ssd1309(fr[i], pack_r))

        res = (frames, ms)
        self._ssd_cache[key] = res
        return res


_LIB: Optional[OledLibrary] = None


def get_oled_library() -> OledLibrary:
    global _LIB
    if _LIB is None:
        _LIB = OledLibrary()
    return _LIB

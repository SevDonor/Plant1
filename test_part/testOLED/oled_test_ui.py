#!/usr/bin/env python3
"""
Standalone PC UI Server & Real-Time Animation Serial Streamer for A.Plant Dual-OLED Tester (ESP32 30-pin).
Streams 12-frame 1-bit monochrome animations smoothly over 460800-baud Serial to 2x SSD1309/SSD1306 OLEDs.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
import serial
import serial.tools.list_ports
from PIL import Image, ImageSequence

ROOT_DIR = Path(__file__).resolve().parent
UI_DIR = ROOT_DIR / "ui"
ASSETS_DIR = ROOT_DIR.parent / "prototype" / "oled_assets"


def pack_ssd1309_from_img(img_1bit: Image.Image, rotation_deg: int) -> bytes:
    """Pack a 64x128 1-bit PIL Image into 1024B SSD1309 page-addressed framebuffer."""
    src = np.array(img_1bit.convert("1"), dtype=np.uint8)  # (128, 64)
    if rotation_deg == 90:
        phys = np.flipud(src.T)
    elif rotation_deg == 270:
        phys = np.fliplr(src.T)
    else:
        phys = np.flipud(src.T)

    buf = bytearray(1024)
    weights = (1 << np.arange(8, dtype=np.uint8))[:, None]
    for page in range(8):
        slice_8 = phys[page * 8 : (page + 1) * 8, :]
        buf[page * 128 : (page + 1) * 128] = np.sum(slice_8 * weights, axis=0, dtype=np.uint8).tobytes()
    return bytes(buf)


class OledTesterState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ser: serial.Serial | None = None
        self.port: str = ""
        self.baud: int = 460800
        self.hw_info: dict[str, Any] = {}
        self.last_error: str = ""
        self.current_style: str = "aura"
        self.current_expr: str = "normal"
        self.rot_l: int = 90
        self.rot_r: int = 270
        self.contrast: int = 207
        self.invert: bool = False

        # Animation state
        self.animate: bool = True
        self.speed: float = 1.0
        self.paused_for_raw_cmd: bool = False
        self._frame_idx: int = 0
        self._last_sent_bytes: bytes | None = None
        self._frames_cache: dict[tuple[str, str, int, int], list[bytes]] = {}
        self._wake_evt = threading.Event()
        self._running = True

        self.manifest: dict[str, Any] = json.loads((ASSETS_DIR / "manifest.json").read_text(encoding="utf-8"))
        self._anim_thread = threading.Thread(target=self._anim_loop, name="OLEDAnimStreamer", daemon=True)
        self._anim_thread.start()

    def reload_manifest(self) -> None:
        self.manifest = json.loads((ASSETS_DIR / "manifest.json").read_text(encoding="utf-8"))
        self._frames_cache.clear()

    def list_ports(self) -> list[dict[str, str]]:
        return [
            {"device": p.device, "description": p.description or p.device}
            for p in serial.tools.list_ports.comports()
        ]

    def connect(self, port: str, baud: int = 460800) -> dict[str, Any]:
        self.disconnect()
        with self.lock:
            try:
                ser = serial.Serial(port, baudrate=baud, timeout=0.6, write_timeout=1.0)
                time.sleep(0.35)
                ser.reset_input_buffer()
                self.ser = ser
                self.port = port
                self.baud = baud
                self.last_error = ""
                pong = self._send_and_read_locked("PING")
                if pong.startswith("PONG:"):
                    try:
                        self.hw_info = json.loads(pong[5:])
                    except Exception:
                        self.hw_info = {"raw": pong}
                self._frame_idx = 0
                self.paused_for_raw_cmd = False
                self._wake_evt.set()
                return {"ok": True, "port": port, "baud": baud, "hw": self.hw_info, "reply": pong}
            except Exception as exc:
                self.last_error = str(exc)
                self.ser = None
                return {"ok": False, "error": str(exc)}

    def disconnect(self) -> None:
        with self.lock:
            if self.ser is not None:
                try:
                    self.ser.close()
                except Exception:
                    pass
                self.ser = None
            self.port = ""
            self.hw_info = {}

    def _send_and_read_locked(self, cmd: str) -> str:
        if not self.ser or not self.ser.is_open:
            raise RuntimeError("Chưa kết nối ESP32 (hãy chọn cổng COM và bấm Kết nối)")
        self.ser.reset_input_buffer()
        self.ser.write((cmd + "\n").encode("ascii"))
        self.ser.flush()
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            line = self.ser.readline().decode("utf-8", errors="ignore").strip()
            if line:
                return line
        return ""

    def resolve_asset(self, style: str, expr: str) -> tuple[str, str, dict[str, Any]]:
        styles = self.manifest["styles"]
        fb = self.manifest["spec"]["fallback_style"]
        s = style.lower().strip()
        e = expr.lower().strip()
        if s not in styles:
            s = fb
        if e in styles[s]["expressions"]:
            return s, e, styles[s]["expressions"][e]
        if e in styles[fb]["expressions"]:
            return fb, e, styles[fb]["expressions"][e]
        raise KeyError(f"Unknown expression: {style}/{expr}")

    def _get_frames(self, res_style: str, res_expr: str, entry: dict[str, Any], rot_l: int, rot_r: int) -> list[bytes]:
        key = (res_style, res_expr, rot_l, rot_r)
        if key in self._frames_cache:
            return self._frames_cache[key]

        frames: list[bytes] = []
        anim_rel = entry.get("anim_2048")
        if rot_l == 90 and rot_r == 270 and anim_rel and (ASSETS_DIR / anim_rel).is_file():
            raw = (ASSETS_DIR / anim_rel).read_bytes()
            for i in range(0, len(raw), 2048):
                if i + 2048 <= len(raw):
                    frames.append(raw[i : i + 2048])
        elif "gif_L" in entry and (ASSETS_DIR / entry["gif_L"]).is_file():
            gif_l = Image.open(ASSETS_DIR / entry["gif_L"])
            gif_r = Image.open(ASSETS_DIR / entry["gif_R"])
            fl = [f.copy() for f in ImageSequence.Iterator(gif_l)]
            fr = [f.copy() for f in ImageSequence.Iterator(gif_r)]
            for il, ir in zip(fl, fr):
                frames.append(pack_ssd1309_from_img(il, rot_l) + pack_ssd1309_from_img(ir, rot_r))
        else:
            il = Image.open(ASSETS_DIR / entry["png_L"])
            ir = Image.open(ASSETS_DIR / entry["png_R"])
            frames.append(pack_ssd1309_from_img(il, rot_l) + pack_ssd1309_from_img(ir, rot_r))

        self._frames_cache[key] = frames
        return frames

    def _stream_single_frame_locked(self, pair_bytes: bytes, force: bool = False) -> str:
        if not self.ser or not self.ser.is_open:
            return ""
        if not force and self._last_sent_bytes == pair_bytes:
            return "OK:SKIP"
        b64 = base64.b64encode(pair_bytes).decode("ascii")
        reply = self._send_and_read_locked("OLED_PAIR:" + b64)
        if reply.startswith("OK:"):
            self._last_sent_bytes = pair_bytes
        return reply

    def _anim_loop(self) -> None:
        while self._running:
            if not self.animate or self.paused_for_raw_cmd or not (self.ser and self.ser.is_open):
                self._wake_evt.wait(timeout=0.15)
                self._wake_evt.clear()
                continue

            t0 = time.monotonic()
            frame_ms = 90
            try:
                res_style, res_expr, entry = self.resolve_asset(self.current_style, self.current_expr)
                frames = self._get_frames(res_style, res_expr, entry, self.rot_l, self.rot_r)
                frame_ms = int(entry.get("frame_ms", 90))
                if len(frames) <= 1:
                    # Single-frame expression (e.g. sleep): send once then wait
                    with self.lock:
                        if self.ser and self.ser.is_open and self._frame_idx == 0:
                            self._stream_single_frame_locked(frames[0])
                            self._frame_idx = 1
                    self._wake_evt.wait(timeout=0.2)
                    self._wake_evt.clear()
                    continue

                idx = self._frame_idx % len(frames)
                self._frame_idx = (idx + 1) % len(frames)
                with self.lock:
                    if self.ser and self.ser.is_open and not self.paused_for_raw_cmd:
                        self._stream_single_frame_locked(frames[idx])
            except Exception as exc:
                self.last_error = str(exc)

            target_dt = max(0.035, (frame_ms / 1000.0) / max(0.25, self.speed))
            elapsed = time.monotonic() - t0
            remain = max(0.005, target_dt - elapsed)
            self._wake_evt.wait(timeout=remain)
            self._wake_evt.clear()

    def show_expression(self, style: str, expr: str, rot_l: int | None = None, rot_r: int | None = None) -> dict[str, Any]:
        if rot_l in (90, 270):
            self.rot_l = rot_l
        if rot_r in (90, 270):
            self.rot_r = rot_r

        res_style, res_expr, entry = self.resolve_asset(style, expr)
        self.current_style = style
        self.current_expr = expr
        self.paused_for_raw_cmd = False
        self._frame_idx = 0

        frames = self._get_frames(res_style, res_expr, entry, self.rot_l, self.rot_r)
        sent = False
        reply = ""
        with self.lock:
            if self.ser and self.ser.is_open:
                reply = self._stream_single_frame_locked(frames[0], force=True)
                sent = reply.startswith("OK:")
                self._frame_idx = 1 % max(1, len(frames))

        self._wake_evt.set()
        return {
            "ok": True,
            "streamed": sent,
            "animate": self.animate,
            "frame_count": len(frames),
            "reply": reply,
            "requested": {"style": style, "expr": expr},
            "resolved": {"style": res_style, "expr": res_expr},
            "rot": {"l": self.rot_l, "r": self.rot_r},
            "png_L": "/assets/" + entry["png_L"],
            "png_R": "/assets/" + entry["png_R"],
            "gif_L": "/assets/" + entry.get("gif_L", entry["png_L"]),
            "gif_R": "/assets/" + entry.get("gif_R", entry["png_R"]),
        }

    def set_animation(self, animate: bool, speed: float = 1.0) -> dict[str, Any]:
        self.animate = bool(animate)
        self.speed = max(0.25, min(3.0, float(speed)))
        self.paused_for_raw_cmd = False
        self._frame_idx = 0
        self._wake_evt.set()
        if not self.animate:
            # Snap back to static keyframe 0 on hardware
            self.show_expression(self.current_style, self.current_expr)
        return {"ok": True, "animate": self.animate, "speed": self.speed}

    def send_raw_cmd(self, cmd: str) -> dict[str, Any]:
        with self.lock:
            if cmd in ("TEST", "CLEAR"):
                self.paused_for_raw_cmd = True
            if not self.ser or not self.ser.is_open:
                return {"ok": False, "error": "Chưa kết nối cổng COM"}
            reply = self._send_and_read_locked(cmd)
            return {"ok": True, "reply": reply}

    def status(self) -> dict[str, Any]:
        return {
            "connected": bool(self.ser and self.ser.is_open),
            "port": self.port,
            "baud": self.baud,
            "hw": self.hw_info,
            "last_error": self.last_error,
            "current_style": self.current_style,
            "current_expr": self.current_expr,
            "rot_l": self.rot_l,
            "rot_r": self.rot_r,
            "contrast": self.contrast,
            "invert": self.invert,
            "animate": self.animate,
            "speed": self.speed,
            "ports": self.list_ports(),
        }


STATE = OledTesterState()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send_json(self, data: Any, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, path: Path) -> None:
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        data = path.read_bytes()
        ctype, _ = mimetypes.guess_type(str(path))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send_file(UI_DIR / "index.html")
        elif path == "/api/manifest":
            STATE.reload_manifest()
            self._send_json(STATE.manifest)
        elif path == "/api/status":
            self._send_json(STATE.status())
        elif path.startswith("/assets/"):
            rel = path[len("/assets/") :].lstrip("/")
            target = (ASSETS_DIR / rel).resolve()
            if ASSETS_DIR.resolve() in target.parents:
                self._send_file(target)
            else:
                self.send_error(HTTPStatus.FORBIDDEN)
        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            body = self._read_json()
            if path == "/api/connect":
                res = STATE.connect(str(body.get("port", "")), int(body.get("baud", 460800)))
                self._send_json(res)
            elif path == "/api/disconnect":
                STATE.disconnect()
                self._send_json({"ok": True})
            elif path == "/api/show":
                res = STATE.show_expression(
                    str(body.get("style", STATE.current_style)),
                    str(body.get("expr", STATE.current_expr)),
                    body.get("rot_l"),
                    body.get("rot_r"),
                )
                self._send_json(res)
            elif path == "/api/anim":
                res = STATE.set_animation(
                    bool(body.get("animate", STATE.animate)),
                    float(body.get("speed", STATE.speed)),
                )
                self._send_json(res)
            elif path == "/api/cmd":
                cmd = str(body.get("cmd", "")).strip()
                if cmd.startswith("CONTRAST:"):
                    STATE.contrast = int(cmd.split(":", 1)[1])
                elif cmd.startswith("INVERT:"):
                    STATE.invert = cmd.split(":", 1)[1] == "1"
                res = STATE.send_raw_cmd(cmd)
                self._send_json(res)
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=500)


def main() -> None:
    parser = argparse.ArgumentParser(description="A.Plant Dual-OLED Standalone Tester UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    candidate_ports = [args.port, 18765, 18888, 28765, 38765, 0]
    server = None
    last_err: Exception | None = None
    for p in candidate_ports:
        try:
            server = ThreadingHTTPServer((args.host, p), Handler)
            break
        except OSError as exc:
            last_err = exc
    if server is None:
        raise RuntimeError(f"Could not bind any local port: {last_err}")

    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}"
    print(f"A.Plant OLED Tester UI (with 12-Frame Live Motion) running at {url}")
    print(f"Assets directory: {ASSETS_DIR}")
    print("Press Ctrl+C to stop.")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STATE._running = False
        STATE._wake_evt.set()
        STATE.disconnect()
        server.server_close()


if __name__ == "__main__":
    main()

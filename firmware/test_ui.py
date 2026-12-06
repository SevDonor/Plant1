#!/usr/bin/env python3
r"""
A.PLANT — Full Hardware USB Test UI Backend (v2.1)
Chay kem firmware d:\A.Plant\firmware (APLANT_UNIFIED_v2.1_USB).

Tinh nang:
  - Tu dong liet ke cong COM ESP32-S3, ket noi 115200 baud.
  - Stream realtime Telemetry (TEL), Event (EVT), ACK, Mic Wave (MIC_WAVE),
    va Serial Console qua Server-Sent Events (SSE — khong can goi websockets).
  - Tu dong ghep PCM_START / PCM_B64 / PCM_END thanh file WAV de nghe truc tiep
    tren trinh duyet hoac phat nguoc xuong loa MAX98357A (loopback SPK_PCM).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import queue
import threading
import time
import wave
import webbrowser
from pathlib import Path
from typing import Any

import serial
import serial.tools.list_ports
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

APP_DIR = Path(__file__).resolve().parent
HTML_PATH = APP_DIR / "test_ui.html"
RECORDINGS_DIR = APP_DIR / "recordings"
RECORDINGS_DIR.mkdir(exist_ok=True)


class ConnectReq(BaseModel):
    port: str
    baud: int = 115200


class CmdReq(BaseModel):
    cmd: str


class SerialHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ser: serial.Serial | None = None
        self._reader_thread: threading.Thread | None = None
        self._stop_evt = threading.Event()

        self.port: str = ""
        self.baud: int = 115200
        self.connected: bool = False
        self.last_error: str = ""

        self.latest_tel: dict[str, Any] = {}
        self.latest_info: dict[str, Any] = {}
        self.latest_i2c_scan: dict[str, Any] = {}
        self.latest_wave: dict[str, Any] = {}

        # PCM recording accumulator
        self._pcm_active = False
        self._pcm_sr = 16000
        self._pcm_reason = ""
        self._pcm_chunks: list[bytes] = []
        self.last_wav_bytes: bytes = b""
        self.last_wav_meta: dict[str, Any] = {}

        # SSE subscribers: set of queue.Queue
        self._subs_lock = threading.Lock()
        self._subs: set[queue.Queue[str]] = set()

        # Recent logs ring buffer
        self.recent_logs: list[dict[str, Any]] = []

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=200)
        with self._subs_lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._subs_lock:
            self._subs.discard(q)

    def _broadcast(self, event_type: str, payload: Any) -> None:
        msg = f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        with self._subs_lock:
            dead: list[queue.Queue[str]] = []
            for q in self._subs:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(msg)
                    except Exception:
                        dead.append(q)
            for d in dead:
                self._subs.discard(d)

    def _push_log(self, direction: str, text: str) -> None:
        entry = {"ts": round(time.time(), 3), "dir": direction, "text": text}
        self.recent_logs.append(entry)
        if len(self.recent_logs) > 200:
            self.recent_logs = self.recent_logs[-200:]
        self._broadcast("log", entry)

    def list_ports(self) -> list[dict[str, Any]]:
        out = []
        for p in serial.tools.list_ports.comports():
            desc = p.description or ""
            hwid = p.hwid or ""
            likely_esp = any(
                k in (desc + " " + hwid).upper()
                for k in ("303A", "ESP32", "CP210", "CH340", "CH910", "USB JTAG", "SERIAL")
            )
            out.append(
                {
                    "device": p.device,
                    "description": desc,
                    "hwid": hwid,
                    "likely_esp": likely_esp,
                }
            )
        out.sort(key=lambda x: (not x["likely_esp"], x["device"]))
        return out

    def connect(self, port: str, baud: int = 115200) -> dict[str, Any]:
        self.disconnect()
        with self._lock:
            try:
                ser = serial.Serial()
                ser.port = port
                ser.baudrate = baud
                ser.timeout = 0.05
                ser.write_timeout = 1.0
                ser.dtr = False
                ser.rts = False
                ser.open()
                self._ser = ser
                self.port = port
                self.baud = baud
                self.connected = True
                self.last_error = ""
                self._stop_evt.clear()
            except Exception as exc:
                self.connected = False
                self.last_error = str(exc)
                raise RuntimeError(f"Khong mo duoc cong {port}: {exc}") from exc

        self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._reader_thread.start()
        self._push_log("SYS", f"Connected to {port} @ {baud}")
        self._broadcast("status", self.get_status())

        # Auto-query INFO & I2C_SCAN after short settle
        def _probe() -> None:
            time.sleep(0.35)
            if self.connected:
                try:
                    self.send_cmd("INFO", silent=True)
                    time.sleep(0.15)
                    self.send_cmd("I2C_SCAN", silent=True)
                except Exception:
                    pass

        threading.Thread(target=_probe, daemon=True).start()
        return self.get_status()

    def disconnect(self) -> dict[str, Any]:
        self._stop_evt.set()
        if self._reader_thread and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=1.0)
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None
            was = self.connected
            self.connected = False
        if was:
            self._push_log("SYS", f"Disconnected from {self.port}")
            self._broadcast("status", self.get_status())
        return self.get_status()

    def send_cmd(self, cmd: str, silent: bool = False) -> None:
        line = cmd.strip()
        if not line:
            return
        with self._lock:
            if not self._ser or not self._ser.is_open:
                raise RuntimeError("Chua ket noi cong USB Serial!")
            self._ser.write((line + "\n").encode("utf-8"))
        if not silent:
            # Truncate huge base64 lines in console log
            disp = line if len(line) <= 120 else (line[:96] + f"... ({len(line)}B)")
            self._push_log("TX", disp)

    def get_status(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "port": self.port,
            "baud": self.baud,
            "last_error": self.last_error,
            "tel": self.latest_tel,
            "info": self.latest_info,
            "i2c_scan": self.latest_i2c_scan,
            "wav": self.last_wav_meta,
        }

    def _reader_loop(self) -> None:
        buf = bytearray()
        while not self._stop_evt.is_set():
            ser = self._ser
            if ser is None or not ser.is_open:
                break
            try:
                chunk = ser.read(ser.in_waiting or 1)
                if not chunk:
                    continue
                buf.extend(chunk)
                while b"\n" in buf:
                    idx = buf.index(b"\n")
                    raw = bytes(buf[:idx]).rstrip(b"\r")
                    del buf[: idx + 1]
                    if raw:
                        self._handle_line(raw.decode("utf-8", errors="replace"))
            except Exception as exc:
                self.last_error = str(exc)
                self.connected = False
                self._push_log("ERR", f"Serial error: {exc}")
                self._broadcast("status", self.get_status())
                break

    def _handle_line(self, line: str) -> None:
        if line.startswith("TEL:"):
            try:
                data = json.loads(line[4:])
                self.latest_tel = data
                self._broadcast("tel", data)
            except Exception:
                pass
            return

        if line.startswith("MIC_WAVE:"):
            try:
                data = json.loads(line[9:])
                self.latest_wave = data
                self._broadcast("wave", data)
            except Exception:
                pass
            return

        if line.startswith("PCM_START:"):
            try:
                meta = json.loads(line[10:])
            except Exception:
                meta = {}
            self._pcm_active = True
            self._pcm_sr = int(meta.get("sr", 16000))
            self._pcm_reason = str(meta.get("reason", "REC"))
            self._pcm_chunks = []
            self._push_log("RX", line)
            self._broadcast("pcm_start", meta)
            return

        if line.startswith("PCM_B64:"):
            if self._pcm_active:
                parts = line.split(":", 2)
                if len(parts) == 3:
                    try:
                        self._pcm_chunks.append(base64.b64decode(parts[2]))
                    except Exception:
                        pass
            return

        if line.startswith("PCM_END:"):
            self._pcm_active = False
            pcm_raw = b"".join(self._pcm_chunks)
            self._pcm_chunks = []
            wav_buf = io.BytesIO()
            with wave.open(wav_buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(self._pcm_sr)
                wf.writeframes(pcm_raw)
            self.last_wav_bytes = wav_buf.getvalue()
            out_path = RECORDINGS_DIR / "last_mic_capture.wav"
            try:
                out_path.write_bytes(self.last_wav_bytes)
            except Exception:
                pass
            dur_s = round(len(pcm_raw) / 2.0 / max(1, self._pcm_sr), 2)
            self.last_wav_meta = {
                "ts": int(time.time() * 1000),
                "sr": self._pcm_sr,
                "bytes": len(pcm_raw),
                "duration_s": dur_s,
                "reason": self._pcm_reason,
            }
            self._push_log("RX", f"{line} -> saved WAV ({dur_s}s)")
            self._broadcast("wav_ready", self.last_wav_meta)
            return

        if line.startswith("AUD:"):
            # Continuous raw audio stream — do not flood console
            return

        if line.startswith("EVT:"):
            self._push_log("EVT", line[4:])
            try:
                self._broadcast("evt", json.loads(line[4:]))
            except Exception:
                pass
            return

        if line.startswith("ACK:"):
            self._push_log("ACK", line[4:])
            try:
                ack = json.loads(line[4:])
                cmd_name = ack.get("cmd", "")
                if cmd_name == "INFO":
                    self.latest_info = ack
                elif cmd_name == "I2C_SCAN":
                    self.latest_i2c_scan = ack
                self._broadcast("ack", ack)
            except Exception:
                pass
            return

        self._push_log("RX", line)

    def playback_last_wav_to_speaker(self) -> dict[str, Any]:
        if not self.last_wav_bytes:
            raise RuntimeError("Chua co ban thu WAV nao tu Micro INMP441!")
        with wave.open(io.BytesIO(self.last_wav_bytes), "rb") as wf:
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())

        # Ensure speaker amp is ON and sample rate matches
        self.send_cmd(f"SPK_RATE:{sr}", silent=True)
        self.send_cmd("SPK_SD:HIGH", silent=True)
        time.sleep(0.05)

        chunk_samples = 512  # 1024 bytes raw -> ~1368 chars base64 (fits RX_BUF_SIZE=4096)
        chunk_bytes = chunk_samples * 2
        sent_chunks = 0
        for off in range(0, len(raw), chunk_bytes):
            part = raw[off : off + chunk_bytes]
            b64 = base64.b64encode(part).decode("ascii")
            self.send_cmd("SPK_PCM:" + b64, silent=True)
            sent_chunks += 1
            time.sleep(chunk_samples / max(1, sr) * 0.85)
        self._push_log("SYS", f"Loopback {sent_chunks} PCM chunks -> MAX98357A")
        return {"ok": True, "chunks": sent_chunks, "sr": sr}


hub = SerialHub()
app = FastAPI(title="A.Plant ESP32-S3 Full Test UI")


@app.get("/", response_class=HTMLResponse)
def index() -> Response:
    if not HTML_PATH.exists():
        return HTMLResponse("<h1>Missing test_ui.html</h1>", status_code=500)
    return FileResponse(HTML_PATH)


@app.get("/api/ports")
def api_ports() -> JSONResponse:
    return JSONResponse({"ports": hub.list_ports()})


@app.get("/api/status")
def api_status() -> JSONResponse:
    return JSONResponse(hub.get_status())


@app.get("/api/logs")
def api_logs() -> JSONResponse:
    return JSONResponse({"logs": hub.recent_logs})


@app.post("/api/connect")
def api_connect(req: ConnectReq) -> JSONResponse:
    try:
        return JSONResponse(hub.connect(req.port, req.baud))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/disconnect")
def api_disconnect() -> JSONResponse:
    return JSONResponse(hub.disconnect())


@app.post("/api/cmd")
def api_cmd(req: CmdReq) -> JSONResponse:
    try:
        hub.send_cmd(req.cmd)
        return JSONResponse({"ok": True})
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/mic/wav")
def api_mic_wav() -> Response:
    if not hub.last_wav_bytes:
        raise HTTPException(status_code=404, detail="Chua co ban thu nao")
    return Response(
        content=hub.last_wav_bytes,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/speaker/loopback")
def api_speaker_loopback() -> JSONResponse:
    try:
        res = hub.playback_last_wav_to_speaker()
        return JSONResponse(res)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/events")
async def api_events(request: Request) -> StreamingResponse:
    q = hub.subscribe()

    async def gen():
        try:
            # Initial snapshot
            yield f"event: status\ndata: {json.dumps(hub.get_status(), ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.to_thread(q.get, True, 0.5)
                    yield msg
                except queue.Empty:
                    yield ": keepalive\n\n"
        finally:
            hub.unsubscribe(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def main() -> None:
    host = os.environ.get("APLANT_UI_HOST", "127.0.0.1")
    port = int(os.environ.get("APLANT_UI_PORT", "8765"))
    no_browser = os.environ.get("APLANT_NO_BROWSER", "0") == "1"
    url = f"http://{host}:{port}"
    print(f"=== A.Plant Full USB Test UI -> {url} ===")
    if not no_browser:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()

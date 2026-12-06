r"""
A.PLANT — ESP32-S3 I2S Speaker Test UI (MAX98357A)
==================================================
Giao dien test loa chuyen dung dong bo 100% voi firmware hop nhat ESP32-S3
tai d:\A.Plant\firmware (APLANT_UNIFIED_v2.1 / v2.2):
  - MAX98357A LRCLK -> GPIO 15
  - MAX98357A BCLK  -> GPIO 16
  - MAX98357A DIN   -> GPIO 17
  - MAX98357A SD    -> GPIO 18 (mac dinh LOW = Mute khi boot)

Lenh firmware ho tro:
  SPK_SD:HIGH|FLOAT|LOW, SPK_VOL:<0..100>, SPK_RATE:<hz>, SPK_BUF_MS:<50..500>,
  SPK_CH:BOTH|LEFT|RIGHT, SPK_SWAP_CLK, SPK_TONE:<freq>:<dur>:<vol>,
  SPK_PCM:<base64>, SPK_STOP, PING, INFO, TEL_NOW.
"""

from __future__ import annotations

import base64
import json
import math
import os
import queue
import random
import struct
import threading
import time
import tkinter as tk
import wave
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    import serial
    import serial.tools.list_ports
except ImportError as exc:  # pragma: no cover
    raise SystemExit("Thieu thu vien 'pyserial'. Hay chay: pip install pyserial") from exc


BG_ROOT = "#020617"
BG_CARD = "#0f172a"
BG_INP = "#1e293b"
BORDER = "#334155"
FG_MAIN = "#f8fafc"
FG_DIM = "#94a3b8"
ACCENT_CYAN = "#38bdf8"
ACCENT_BLUE = "#0ea5e9"
ACCENT_GREEN = "#22c55e"
ACCENT_AMBER = "#f59e0b"
ACCENT_RED = "#ef4444"
ACCENT_PURPLE = "#a855f7"

MELODY_LIB: dict[str, list[tuple[int, int]]] = {
    "BOOT": [(523, 110), (659, 110), (784, 110), (1047, 260)],
    "SCALE": [
        (262, 180), (294, 180), (330, 180), (349, 180),
        (392, 180), (440, 180), (494, 180), (523, 340),
    ],
    "CHIME": [(880, 220), (0, 50), (659, 380)],
    "HAPPY": [
        (587, 100), (784, 100), (988, 120), (0, 40),
        (880, 100), (1175, 220), (0, 40), (988, 120), (1319, 280),
    ],
    "ALERT": [(1200, 140), (0, 90), (1200, 140), (0, 90), (1600, 260)],
}


class SerialWorker:
    """Thread doc/ghi USB Serial khong chan giao dien Tkinter."""

    def __init__(self, rx_queue: queue.Queue) -> None:
        self.rx_queue = rx_queue
        self._ser: serial.Serial | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def connected(self) -> bool:
        return self._ser is not None and self._ser.is_open

    def connect(self, port: str, baud: int = 115200) -> None:
        self.disconnect()
        ser = serial.Serial()
        ser.port = port
        ser.baudrate = baud
        ser.timeout = 0.08
        ser.write_timeout = 1.0
        try:
            ser.dtr = False
            ser.rts = False
        except Exception:
            pass
        ser.open()
        self._ser = ser
        self._stop.clear()
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()

    def disconnect(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None

    def send_line(self, line: str) -> bool:
        with self._lock:
            if not self.connected or self._ser is None:
                return False
            try:
                self._ser.write((line.strip() + "\n").encode("utf-8"))
                return True
            except Exception as exc:
                self.rx_queue.put(("ERR", f"Loi gui Serial: {exc}"))
                return False

    def _reader_loop(self) -> None:
        buf = bytearray()
        while not self._stop.is_set():
            ser = self._ser
            if ser is None or not ser.is_open:
                break
            try:
                chunk = ser.read(ser.in_waiting or 1)
                if not chunk:
                    continue
                buf.extend(chunk)
                while b"\n" in buf:
                    raw, _, rest = buf.partition(b"\n")
                    buf = bytearray(rest)
                    text = raw.decode("utf-8", errors="replace").strip()
                    if text:
                        self.rx_queue.put(("LINE", text))
            except Exception as exc:
                if not self._stop.is_set():
                    self.rx_queue.put(("ERR", f"Mat ket noi Serial: {exc}"))
                break


def load_wav_as_mono_pcm16(path: str, target_rate: int = 16000) -> tuple[list[int], int]:
    """Doc file WAV (8/16-bit, mono/stereo) va resample ve mono int16 bang stdlib."""
    with wave.open(path, "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        src_rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if sampwidth == 1:
        vals = [(b - 128) * 256 for b in raw]
    elif sampwidth == 2:
        count = len(raw) // 2
        vals = list(struct.unpack(f"<{count}h", raw))
    else:
        raise ValueError(f"Chi ho tro WAV 8-bit hoac 16-bit (file nay {sampwidth * 8}-bit).")

    if n_channels == 2:
        mono = [(vals[i] + vals[i + 1]) // 2 for i in range(0, len(vals) - 1, 2)]
    elif n_channels == 1:
        mono = vals
    else:
        mono = [vals[i] for i in range(0, len(vals), n_channels)]

    if not mono:
        raise ValueError("File WAV rong.")

    if src_rate != target_rate:
        ratio = src_rate / float(target_rate)
        out_len = max(1, int(len(mono) / ratio))
        resampled: list[int] = []
        max_idx = len(mono) - 1
        for i in range(out_len):
            pos = i * ratio
            idx = int(pos)
            frac = pos - idx
            if idx >= max_idx:
                resampled.append(mono[max_idx])
            else:
                v = mono[idx] * (1.0 - frac) + mono[idx + 1] * frac
                resampled.append(int(max(-32768, min(32767, round(v)))))
        mono = resampled

    return mono, target_rate


def synth_wave_pcm16(wave_type: str, freq_hz: float, dur_ms: int, sr: int = 16000, amp: float = 0.85) -> list[int]:
    """Tong hop song Sin / Vuong / Tam giac / Nhieu trang thanh mono PCM16."""
    n = max(1, int(sr * dur_ms / 1000.0))
    fade = min(int(sr * 0.01), n // 4)
    scale = 32767.0 * amp
    out: list[int] = []
    two_pi = 2.0 * math.pi
    for i in range(n):
        phase = (two_pi * freq_hz * i / sr) % two_pi
        if wave_type == "SQUARE":
            val = 0.8 if phase < math.pi else -0.8
        elif wave_type == "TRIANGLE":
            t = phase / two_pi
            val = (4.0 * t - 1.0) if t < 0.5 else (3.0 - 4.0 * t)
        elif wave_type == "NOISE":
            val = random.uniform(-0.75, 0.75)
        else:
            val = math.sin(phase)
        env = 1.0
        if fade > 0:
            if i < fade:
                env = i / float(fade)
            elif i >= n - fade:
                env = (n - 1 - i) / float(fade)
        out.append(int(max(-32768, min(32767, round(val * env * scale)))))
    return out


def synth_sweep_pcm16(f_start: float, f_end: float, dur_ms: int, sr: int = 16000, amp: float = 0.82) -> list[int]:
    """Tong hop quet tan so logarit f_start -> f_end thanh mono PCM16."""
    n = max(1, int(sr * dur_ms / 1000.0))
    scale = 32767.0 * amp
    phase = 0.0
    two_pi = 2.0 * math.pi
    out: list[int] = []
    ratio = f_end / max(1.0, f_start)
    for i in range(n):
        prog = i / float(max(1, n - 1))
        f = f_start * (ratio ** prog)
        phase = (phase + two_pi * f / sr) % two_pi
        out.append(int(max(-32768, min(32767, round(math.sin(phase) * scale)))))
    return out


def synth_melody_pcm16(notes: list[tuple[int, int]], sr: int = 16000, amp: float = 0.80) -> list[int]:
    """Tong hop giai dieu co envelope muot (khong bi tieng tach giua cac not)."""
    out: list[int] = []
    two_pi = 2.0 * math.pi
    scale = 32767.0 * amp
    for freq, dur_ms in notes:
        n = max(1, int(sr * dur_ms / 1000.0))
        if freq <= 0:
            out.extend([0] * n)
            continue
        fade = min(int(sr * 0.008), n // 4)
        for i in range(n):
            env = 1.0
            if fade > 0:
                if i < fade:
                    env = i / float(fade)
                elif i >= n - fade:
                    env = (n - 1 - i) / float(fade)
            v = math.sin(two_pi * freq * i / sr) * env * scale
            out.append(int(max(-32768, min(32767, round(v)))))
    return out


class SpeakerTestApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("A.Plant ESP32-S3 Speaker Tester — MAX98357A (I2S_NUM_1)")
        self.geometry("1220x810")
        self.minsize(1060, 700)
        self.configure(bg=BG_ROOT)

        self.rx_queue: queue.Queue = queue.Queue()
        self.worker = SerialWorker(self.rx_queue)

        # Trang thai telemetry tu firmware ESP32-S3 (APLANT_UNIFIED_v2.x)
        self.tel: dict = {
            "fw": "Chưa rõ",
            "spk_sd": "LOW",
            "spk_vol": 60,
            "spk_busy": False,
            "spk_buf_ms": 0,
            "spk_i2s": False,
            "lrclk": 15,
            "bclk": 16,
            "din": 17,
            "sd_pin": 18,
            "heap_free": 0,
            "psram_free": 0,
            "rate": 16000,
        }
        self._wave_phase = 0.0
        self._stream_stop = threading.Event()
        self._streaming = False
        self._active_wave = "SINE"
        self._active_freq = 440.0
        self._wav_path_var = tk.StringVar(value="")
        self._auto_sd_var = tk.BooleanVar(value=True)

        self._setup_styles()
        self._build_ui()
        self._refresh_ports()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(35, self._poll_queue)
        self.after(45, self._animate_wave)

    def _setup_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TCombobox", fieldbackground=BG_INP, background=BG_INP, foreground=FG_MAIN)
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=BG_INP,
            background=ACCENT_CYAN,
            bordercolor=BORDER,
            lightcolor=ACCENT_CYAN,
            darkcolor=ACCENT_BLUE,
        )

    def _make_card(self, parent: tk.Widget, title: str) -> tk.Frame:
        outer = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        hdr = tk.Frame(outer, bg=BG_CARD)
        hdr.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(
            hdr,
            text=title,
            bg=BG_CARD,
            fg=ACCENT_CYAN,
            font=("Segoe UI", 10, "bold"),
        ).pack(side="left")
        body = tk.Frame(outer, bg=BG_CARD)
        body.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        return body

    def _btn(
        self,
        parent: tk.Widget,
        text: str,
        cmd,
        bg: str = BG_INP,
        fg: str = FG_MAIN,
        bold: bool = False,
        padx: int = 10,
        pady: int = 5,
    ) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg=fg,
            activebackground=bg,
            activeforeground=fg,
            relief="flat",
            bd=0,
            cursor="hand2",
            font=("Segoe UI", 9, "bold" if bold else "normal"),
            padx=padx,
            pady=pady,
        )

    def _build_ui(self) -> None:
        # --- TOP BAR ---
        top = tk.Frame(self, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        top.pack(fill="x", padx=10, pady=(10, 6))

        title_col = tk.Frame(top, bg=BG_CARD)
        title_col.pack(side="left", padx=12, pady=6)
        tk.Label(
            title_col,
            text="🔊 A.PLANT ESP32-S3 SPEAKER TESTER (MAX98357A)",
            bg=BG_CARD,
            fg=FG_MAIN,
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor="w")
        self.fw_lbl = tk.Label(
            title_col,
            text="Firmware: APLANT_UNIFIED_v2.x · LRCLK=15 · BCLK=16 · DIN=17 · SD=18",
            bg=BG_CARD,
            fg=FG_DIM,
            font=("Consolas", 8),
        )
        self.fw_lbl.pack(anchor="w")

        ctrl = tk.Frame(top, bg=BG_CARD)
        ctrl.pack(side="right", padx=10, pady=6)

        tk.Label(ctrl, text="Cổng COM:", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))
        self.port_var = tk.StringVar()
        self.port_combo = ttk.Combobox(ctrl, textvariable=self.port_var, width=26, state="readonly")
        self.port_combo.pack(side="left", padx=4)

        self._btn(ctrl, "⟳", self._refresh_ports, padx=8).pack(side="left", padx=2)

        self.baud_var = tk.StringVar(value="115200")
        ttk.Combobox(
            ctrl,
            textvariable=self.baud_var,
            values=["115200", "230400", "460800", "921600"],
            width=8,
            state="readonly",
        ).pack(side="left", padx=4)

        self.conn_btn = self._btn(ctrl, "Kết nối", self._toggle_connect, bg=ACCENT_BLUE, bold=True, padx=14)
        self.conn_btn.pack(side="left", padx=4)

        self._btn(ctrl, "INFO", lambda: self._send("INFO"), padx=8).pack(side="left", padx=2)
        self._btn(ctrl, "PING", lambda: self._send("PING"), padx=8).pack(side="left", padx=2)

        self.conn_badge = tk.Label(
            ctrl,
            text="CHƯA KẾT NỐI",
            bg="#3f1d2e",
            fg="#fda4af",
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=4,
        )
        self.conn_badge.pack(side="left", padx=(8, 0))

        # --- MAIN 2-COLUMN LAYOUT ---
        main = tk.Frame(self, bg=BG_ROOT)
        main.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        main.columnconfigure(0, weight=5)
        main.columnconfigure(1, weight=5)
        main.rowconfigure(0, weight=1)

        left = tk.Frame(main, bg=BG_ROOT)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        right = tk.Frame(main, bg=BG_ROOT)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        # ==================== LEFT COLUMN ====================
        # Card 1: Tone / Waveform / Sweep
        c1 = self._make_card(left, "1. PHÁT TÍN HIỆU CHUẨN (SPK_TONE / SPK_PCM)")
        c1.master.pack(fill="x", pady=(0, 8))

        row_wf = tk.Frame(c1, bg=BG_CARD)
        row_wf.pack(fill="x", pady=3)
        tk.Label(row_wf, text="Dạng sóng:", bg=BG_CARD, fg=FG_DIM, width=11, anchor="w").pack(side="left")
        self.wave_var = tk.StringVar(value="SINE")
        for val, lbl in [("SINE", "Sin"), ("SQUARE", "Vuông"), ("TRIANGLE", "Tam giác"), ("NOISE", "Nhiễu trắng")]:
            tk.Radiobutton(
                row_wf,
                text=lbl,
                variable=self.wave_var,
                value=val,
                bg=BG_CARD,
                fg=FG_MAIN,
                selectcolor=BG_INP,
                activebackground=BG_CARD,
                activeforeground=ACCENT_CYAN,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=6)

        row_ch = tk.Frame(c1, bg=BG_CARD)
        row_ch.pack(fill="x", pady=3)
        tk.Label(row_ch, text="Kênh xuất:", bg=BG_CARD, fg=FG_DIM, width=11, anchor="w").pack(side="left")
        self.ch_var = tk.StringVar(value="BOTH")
        for val, lbl in [("BOTH", "Cả 2 (L+R)"), ("LEFT", "Trái (L)"), ("RIGHT", "Phải (R)")]:
            tk.Radiobutton(
                row_ch,
                text=lbl,
                variable=self.ch_var,
                value=val,
                command=lambda v=val: self._send(f"SPK_CH:{v}"),
                bg=BG_CARD,
                fg=FG_MAIN,
                selectcolor=BG_INP,
                activebackground=BG_CARD,
                activeforeground=ACCENT_CYAN,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=6)

        # Frequency slider
        self.freq_var = tk.IntVar(value=880)
        row_f = tk.Frame(c1, bg=BG_CARD)
        row_f.pack(fill="x", pady=(6, 2))
        tk.Label(row_f, text="Tần số (Hz):", bg=BG_CARD, fg=FG_DIM, width=12, anchor="w").pack(side="left")
        self.freq_lbl = tk.Label(row_f, text="880 Hz", bg=BG_CARD, fg=ACCENT_CYAN, font=("Segoe UI", 9, "bold"), width=9)
        self.freq_lbl.pack(side="right")
        tk.Scale(
            row_f,
            from_=80,
            to=6000,
            orient="horizontal",
            variable=self.freq_var,
            showvalue=False,
            bg=BG_CARD,
            fg=FG_MAIN,
            troughcolor=BG_INP,
            highlightthickness=0,
            command=lambda v: self.freq_lbl.config(text=f"{int(float(v))} Hz"),
        ).pack(side="left", fill="x", expand=True, padx=6)

        preset_f = tk.Frame(c1, bg=BG_CARD)
        preset_f.pack(fill="x", pady=(0, 6))
        tk.Label(preset_f, text="Chọn nhanh:", bg=BG_CARD, fg=FG_DIM, width=12, anchor="w").pack(side="left")
        for hz in (220, 440, 880, 1000, 2000, 4000):
            self._btn(preset_f, f"{hz} Hz", lambda h=hz: self._set_freq(h), padx=7, pady=2).pack(side="left", padx=2)

        # Duration slider
        self.dur_var = tk.IntVar(value=800)
        row_d = tk.Frame(c1, bg=BG_CARD)
        row_d.pack(fill="x", pady=3)
        tk.Label(row_d, text="Thời lượng:", bg=BG_CARD, fg=FG_DIM, width=12, anchor="w").pack(side="left")
        self.dur_lbl = tk.Label(row_d, text="0.8 s", bg=BG_CARD, fg=FG_MAIN, font=("Segoe UI", 9, "bold"), width=9)
        self.dur_lbl.pack(side="right")
        tk.Scale(
            row_d,
            from_=100,
            to=5000,
            resolution=100,
            orient="horizontal",
            variable=self.dur_var,
            showvalue=False,
            bg=BG_CARD,
            fg=FG_MAIN,
            troughcolor=BG_INP,
            highlightthickness=0,
            command=lambda v: self.dur_lbl.config(text=f"{int(float(v)) / 1000:.1f} s"),
        ).pack(side="left", fill="x", expand=True, padx=6)

        # Volume slider
        self.vol_var = tk.IntVar(value=70)
        row_v = tk.Frame(c1, bg=BG_CARD)
        row_v.pack(fill="x", pady=3)
        tk.Label(row_v, text="Âm lượng:", bg=BG_CARD, fg=FG_DIM, width=12, anchor="w").pack(side="left")
        self.vol_lbl = tk.Label(row_v, text="70 %", bg=BG_CARD, fg=ACCENT_GREEN, font=("Segoe UI", 9, "bold"), width=9)
        self.vol_lbl.pack(side="right")
        vol_scale = tk.Scale(
            row_v,
            from_=0,
            to=100,
            orient="horizontal",
            variable=self.vol_var,
            showvalue=False,
            bg=BG_CARD,
            fg=FG_MAIN,
            troughcolor=BG_INP,
            highlightthickness=0,
            command=lambda v: self.vol_lbl.config(text=f"{int(float(v))} %"),
        )
        vol_scale.bind("<ButtonRelease-1>", lambda _e: self._send(f"SPK_VOL:{self.vol_var.get()}"))
        vol_scale.pack(side="left", fill="x", expand=True, padx=6)

        # Action buttons
        act = tk.Frame(c1, bg=BG_CARD)
        act.pack(fill="x", pady=(8, 2))
        self._btn(
            act, "▶ Phát Tone (ESP32)", self._play_hw_tone, bg=ACCENT_GREEN, fg="#052e16", bold=True, padx=12, pady=7
        ).pack(side="left", padx=(0, 5))
        self._btn(
            act, "🌊 Phát Sóng/Nhiễu", self._play_wave_pcm, bg=ACCENT_CYAN, fg="#082f49", bold=True, padx=10, pady=7
        ).pack(side="left", padx=4)
        self._btn(
            act, "📈 Quét 100→4000Hz", self._play_sweep_pcm, bg=ACCENT_PURPLE, bold=True, padx=10, pady=7
        ).pack(side="left", padx=4)
        self._btn(act, "⏹ DỪNG", self._stop_all, bg=ACCENT_RED, bold=True, padx=14, pady=7).pack(side="right")

        # Card 2: Melodies
        c2 = self._make_card(left, "2. TEST NHANH & GIAI ĐIỆU MẪU (STREAM SPK_PCM)")
        c2.master.pack(fill="x", pady=(0, 8))

        m_row = tk.Frame(c2, bg=BG_CARD)
        m_row.pack(fill="x", pady=2)
        melodies = [
            ("🔔 Khởi động", "BOOT"),
            ("🎵 Đô-Rê-Mi", "SCALE"),
            ("🛎️ Ding-Dong", "CHIME"),
            ("🌱 A.Plant Vui", "HAPPY"),
            ("🚨 Cảnh báo", "ALERT"),
        ]
        for label, code in melodies:
            self._btn(
                m_row, label, lambda c=code: self._play_melody_pcm(c), bg=BG_INP, padx=8, pady=6
            ).pack(side="left", padx=3, expand=True, fill="x")

        # Card 3: WAV Streaming
        c3 = self._make_card(left, "3. PHÁT FILE WAV TỪ MÁY TÍNH (STREAM SPK_PCM 16kHz)")
        c3.master.pack(fill="both", expand=True)

        w_top = tk.Frame(c3, bg=BG_CARD)
        w_top.pack(fill="x", pady=4)
        tk.Entry(
            w_top,
            textvariable=self._wav_path_var,
            bg=BG_INP,
            fg=FG_MAIN,
            insertbackground=FG_MAIN,
            relief="flat",
            font=("Consolas", 9),
        ).pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        self._btn(w_top, "📂 Chọn WAV...", self._browse_wav, bg=ACCENT_BLUE, bold=True).pack(side="right")

        # Quick SFX buttons from d:\A.Plant\prototype\sounds
        sfx_row = tk.Frame(c3, bg=BG_CARD)
        sfx_row.pack(fill="x", pady=(2, 4))
        tk.Label(sfx_row, text="SFX mẫu:", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(side="left", padx=(0, 4))
        sounds_dir = Path(r"d:\A.Plant\prototype\sounds")
        for sfx_name, lbl in [
            ("wake_ting.wav", "Wake Ting"),
            ("giggle.wav", "Giggle"),
            ("water_gulp.wav", "Water Gulp"),
            ("sleep_chime.wav", "Sleep Chime"),
        ]:
            p = sounds_dir / sfx_name
            if p.exists():
                self._btn(
                    sfx_row,
                    lbl,
                    lambda path=str(p): self._play_wav_file(path),
                    bg=BG_INP,
                    padx=7,
                    pady=3,
                ).pack(side="left", padx=2)

        self.wav_prog = ttk.Progressbar(c3, mode="determinate", maximum=100)
        self.wav_prog.pack(fill="x", pady=(4, 4))

        self.wav_info_lbl = tk.Label(
            c3,
            text="Sẵn sàng phát file .wav qua SPK_PCM (tự động chuyển về Mono 16-bit 16kHz).",
            bg=BG_CARD,
            fg=FG_DIM,
            anchor="w",
            font=("Segoe UI", 8),
        )
        self.wav_info_lbl.pack(fill="x")

        w_btns = tk.Frame(c3, bg=BG_CARD)
        w_btns.pack(fill="x", pady=(6, 0))
        self.btn_play_wav = self._btn(
            w_btns,
            "▶ Phát file WAV đã chọn",
            lambda: self._play_wav_file(self._wav_path_var.get().strip()),
            bg=ACCENT_CYAN,
            fg="#082f49",
            bold=True,
            padx=12,
            pady=6,
        )
        self.btn_play_wav.pack(side="left", padx=(0, 6))
        self._btn(w_btns, "⏹ Dừng stream", self._stop_all, bg=ACCENT_RED, padx=10, pady=6).pack(side="left")

        # ==================== RIGHT COLUMN ====================
        # Card 4: Live Status & Visualizer
        c4 = self._make_card(right, "4. TRẠNG THÁI LOA & MÔ PHỎNG SÓNG ÂM")
        c4.master.pack(fill="x", pady=(0, 8))

        st_row = tk.Frame(c4, bg=BG_CARD)
        st_row.pack(fill="x", pady=(0, 6))
        self.play_badge = tk.Label(
            st_row,
            text="● ĐANG MUTE (SD=LOW)",
            bg="#450a0a",
            fg=ACCENT_RED,
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=3,
        )
        self.play_badge.pack(side="left")
        self.meta_lbl = tk.Label(
            st_row,
            text="SD: LOW | Vol: 60% | PSRAM Buf: 0 ms",
            bg=BG_CARD,
            fg=FG_DIM,
            font=("Consolas", 9),
        )
        self.meta_lbl.pack(side="right")

        self.wave_canvas = tk.Canvas(
            c4,
            height=105,
            bg="#020617",
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.wave_canvas.pack(fill="x")

        # Card 5: MAX98357A Hardware Controls & ESP32-S3 Pinout
        c5 = self._make_card(right, "5. PHẦN CỨNG MAX98357A & SƠ ĐỒ CHÂN ESP32-S3")
        c5.master.pack(fill="x", pady=(0, 8))

        sd_row = tk.Frame(c5, bg=BG_CARD)
        sd_row.pack(fill="x", pady=3)
        tk.Label(sd_row, text="Chân SD (GPIO 18):", bg=BG_CARD, fg=FG_DIM, width=16, anchor="w").pack(side="left")
        self._btn(sd_row, "HIGH (Bật Amp)", lambda: self._send("SPK_SD:HIGH"), bg="#14532d", bold=True, padx=8).pack(
            side="left", padx=2
        )
        self._btn(sd_row, "FLOAT (Thả nổi)", lambda: self._send("SPK_SD:FLOAT"), bg="#1e3a5f", padx=8).pack(
            side="left", padx=2
        )
        self._btn(sd_row, "LOW (Mute)", lambda: self._send("SPK_SD:LOW"), bg="#7f1d1d", padx=8).pack(
            side="left", padx=2
        )

        opt_row = tk.Frame(c5, bg=BG_CARD)
        opt_row.pack(fill="x", pady=3)
        tk.Checkbutton(
            opt_row,
            text="Tự động gửi SPK_SD:HIGH trước khi phát nếu loa đang Mute (SD=LOW)",
            variable=self._auto_sd_var,
            bg=BG_CARD,
            fg=ACCENT_GREEN,
            selectcolor=BG_INP,
            activebackground=BG_CARD,
            activeforeground=ACCENT_GREEN,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")

        hw_row = tk.Frame(c5, bg=BG_CARD)
        hw_row.pack(fill="x", pady=4)
        tk.Label(hw_row, text="Rate / Đệm PSRAM:", bg=BG_CARD, fg=FG_DIM, width=16, anchor="w").pack(side="left")
        self.rate_var = tk.StringVar(value="16000")
        rate_cb = ttk.Combobox(
            hw_row,
            textvariable=self.rate_var,
            values=["8000", "16000", "22050", "24000", "32000", "44100", "48000"],
            width=8,
            state="readonly",
        )
        rate_cb.bind("<<ComboboxSelected>>", lambda _e: self._send(f"SPK_RATE:{self.rate_var.get()}"))
        rate_cb.pack(side="left", padx=(0, 6))

        self.buf_var = tk.StringVar(value="150")
        buf_cb = ttk.Combobox(
            hw_row,
            textvariable=self.buf_var,
            values=["50", "100", "150", "200", "300", "400", "500"],
            width=6,
            state="readonly",
        )
        buf_cb.bind("<<ComboboxSelected>>", lambda _e: self._send(f"SPK_BUF_MS:{self.buf_var.get()}"))
        buf_cb.pack(side="left", padx=(0, 4))
        tk.Label(hw_row, text="ms", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(side="left", padx=(0, 8))

        self._btn(
            hw_row,
            "⇄ Đảo LRCLK ↔ BCLK",
            lambda: self._send("SPK_SWAP_CLK"),
            bg=ACCENT_AMBER,
            fg="#451a03",
            bold=True,
            padx=10,
        ).pack(side="left", padx=4)

        self.pin_lbl = tk.Label(
            c5,
            text=self._format_pinout(),
            bg="#0b1220",
            fg="#cbd5e1",
            justify="left",
            anchor="w",
            font=("Consolas", 9),
            padx=10,
            pady=6,
        )
        self.pin_lbl.pack(fill="x", pady=(4, 0))

        # Card 6: Serial Console
        c6 = self._make_card(right, "6. NHẬT KÝ SERIAL (TX / RX / ACK / EVT)")
        c6.master.pack(fill="both", expand=True)

        self.log_text = tk.Text(
            c6,
            height=9,
            bg="#020617",
            fg="#cbd5e1",
            insertbackground=FG_MAIN,
            relief="flat",
            font=("Consolas", 9),
            state="disabled",
            wrap="word",
        )
        self.log_text.pack(fill="both", expand=True)

        cmd_row = tk.Frame(c6, bg=BG_CARD)
        cmd_row.pack(fill="x", pady=(6, 0))
        self.cmd_var = tk.StringVar()
        ent = tk.Entry(
            cmd_row,
            textvariable=self.cmd_var,
            bg=BG_INP,
            fg=FG_MAIN,
            insertbackground=FG_MAIN,
            relief="flat",
            font=("Consolas", 9),
        )
        ent.bind("<Return>", lambda _e: self._send_manual())
        ent.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        self._btn(cmd_row, "Gửi lệnh", self._send_manual, bg=ACCENT_BLUE, bold=True).pack(side="left", padx=(0, 4))
        self._btn(cmd_row, "Xóa log", self._clear_log).pack(side="left")

    # ------------------------------------------------------------------
    # HELPERS & SERIAL ACTIONS
    # ------------------------------------------------------------------
    def _format_pinout(self) -> str:
        lr = self.tel.get("lrclk", 15)
        bc = self.tel.get("bclk", 16)
        di = self.tel.get("din", 17)
        sd_p = self.tel.get("sd_pin", 18)
        sd_st = self.tel.get("spk_sd", "LOW")
        swapped = " (ĐÃ ĐẢO CLOCK)" if (lr == 16 and bc == 15) else ""
        return (
            f"ESP32-S3-DevKitC-1 (I2S_NUM_1 TX)  ↔  MAX98357A{swapped}\n"
            f"  • GPIO {lr:<2}  →  LRCLK (LRC)    |  • GPIO {bc:<2}  →  BCLK\n"
            f"  • GPIO {di:<2}  →  DIN            |  • GPIO {sd_p:<2}  →  SD ({sd_st})\n"
            f"  • 5VIN     →  VIN (5V)       |  • GND      →  GND chung"
        )

    def _log(self, prefix: str, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.log_text.config(state="normal")
        self.log_text.insert("end", f"[{ts}] {prefix} {msg}\n")
        self.log_text.see("end")
        if int(self.log_text.index("end-1c").split(".")[0]) > 400:
            self.log_text.delete("1.0", "80.0")
        self.log_text.config(state="disabled")

    def _clear_log(self) -> None:
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")

    def _refresh_ports(self) -> None:
        ports = list(serial.tools.list_ports.comports())

        def _is_esp(p) -> bool:
            txt = f"{p.description or ''} {p.hwid or ''}".upper()
            return any(k in txt for k in ("303A", "ESP32", "USB JTAG", "CP210", "CH340", "CH910"))

        ports.sort(key=lambda p: (not _is_esp(p), p.device))
        items = [f"{'★ ' if _is_esp(p) else ''}{p.device} — {p.description}" for p in ports]
        self.port_combo["values"] = items
        if items:
            if not self.port_var.get() or self.port_var.get() not in items:
                self.port_var.set(items[0])
        else:
            self.port_var.set("")

    def _selected_port(self) -> str:
        raw = self.port_var.get().strip().lstrip("★ ").strip()
        return raw.split(" — ")[0].strip() if raw else ""

    def _toggle_connect(self) -> None:
        if self.worker.connected:
            self._stop_all()
            self.worker.disconnect()
            self._set_conn_ui(False)
            self._log("SYS", "Đã ngắt kết nối Serial.")
            return
        port = self._selected_port()
        if not port:
            messagebox.showwarning("Chưa chọn cổng COM", "Không tìm thấy cổng COM. Hãy cắm ESP32-S3 và bấm Làm mới (⟳).")
            return
        try:
            baud = int(self.baud_var.get())
            self.worker.connect(port, baud=baud)
            self._set_conn_ui(True, port)
            self._log("SYS", f"Đã kết nối {port} @ {baud} baud.")
            self.after(250, lambda: self._send("INFO"))
            self.after(450, lambda: self._send("TEL_NOW"))
        except Exception as exc:
            messagebox.showerror(
                "Lỗi kết nối",
                f"Không thể mở cổng {port}:\n{exc}\n\n"
                "(Lưu ý: Hãy tắt Desktop App / Serial Monitor nếu đang chiếm cổng COM này.)",
            )

    def _set_conn_ui(self, ok: bool, port: str = "") -> None:
        if ok:
            self.conn_btn.config(text="Ngắt kết nối", bg=ACCENT_RED)
            self.conn_badge.config(text=f"ĐÃ KẾT NỐI ({port})", bg="#052e16", fg=ACCENT_GREEN)
        else:
            self.conn_btn.config(text="Kết nối", bg=ACCENT_BLUE)
            self.conn_badge.config(text="CHƯA KẾT NỐI", bg="#3f1d2e", fg="#fda4af")

    def _send(self, cmd: str, quiet: bool = False) -> bool:
        if not self.worker.connected:
            if not quiet:
                self._log("WARN", f"Chưa kết nối ESP32-S3 (bỏ qua: {cmd})")
            return False
        ok = self.worker.send_line(cmd)
        if ok and not quiet and not cmd.startswith("SPK_PCM:"):
            self._log("TX>", cmd)
        return ok

    def _ensure_speaker_ready(self) -> bool:
        if not self.worker.connected:
            self._log("WARN", "Chưa kết nối ESP32-S3!")
            return False
        if self._auto_sd_var.get() and self.tel.get("spk_sd", "LOW") == "LOW":
            self._send("SPK_SD:HIGH")
            time.sleep(0.04)
        return True

    def _send_manual(self) -> None:
        cmd = self.cmd_var.get().strip()
        if cmd:
            self._send(cmd)
            self.cmd_var.set("")

    def _set_freq(self, hz: int) -> None:
        self.freq_var.set(hz)
        self.freq_lbl.config(text=f"{hz} Hz")

    # ------------------------------------------------------------------
    # PLAYBACK ACTIONS
    # ------------------------------------------------------------------
    def _stop_all(self) -> None:
        self._stream_stop.set()
        self._streaming = False
        if self.worker.connected:
            self._send("SPK_STOP")

    def _play_hw_tone(self) -> None:
        if not self._ensure_speaker_ready():
            return
        self._stream_stop.set()
        f = self.freq_var.get()
        d = self.dur_var.get()
        v = self.vol_var.get()
        self._active_wave = "SINE"
        self._active_freq = float(f)
        self._send(f"SPK_TONE:{f}:{d}:{v}")

    def _play_wave_pcm(self) -> None:
        if not self.worker.connected:
            self._log("WARN", "Chưa kết nối ESP32-S3!")
            return
        w = self.wave_var.get()
        f = float(self.freq_var.get())
        d = int(self.dur_var.get())
        self._active_wave = w
        self._active_freq = f
        samples = synth_wave_pcm16(w, f, d, sr=16000)
        self._start_pcm_stream(samples, 16000, f"Sóng {w} {f:.0f}Hz ({d/1000:.1f}s)")

    def _play_sweep_pcm(self) -> None:
        if not self.worker.connected:
            self._log("WARN", "Chưa kết nối ESP32-S3!")
            return
        self._active_wave = "SINE"
        self._active_freq = 1200.0
        samples = synth_sweep_pcm16(100.0, 4000.0, 2500, sr=16000)
        self._start_pcm_stream(samples, 16000, "Quét tần 100→4000 Hz (2.5s)")

    def _play_melody_pcm(self, code: str) -> None:
        if not self.worker.connected:
            self._log("WARN", "Chưa kết nối ESP32-S3!")
            return
        notes = MELODY_LIB.get(code)
        if not notes:
            return
        self._active_wave = "SINE"
        self._active_freq = 880.0
        samples = synth_melody_pcm16(notes, sr=16000)
        self._start_pcm_stream(samples, 16000, f"Giai điệu {code}")

    def _browse_wav(self) -> None:
        init_dir = r"d:\A.Plant\prototype\sounds"
        if not os.path.isdir(init_dir):
            init_dir = os.getcwd()
        path = filedialog.askopenfilename(
            title="Chọn file âm thanh WAV",
            initialdir=init_dir,
            filetypes=[("WAV audio", "*.wav"), ("All files", "*.*")],
        )
        if path:
            self._wav_path_var.set(path)

    def _play_wav_file(self, path: str) -> None:
        if not self.worker.connected:
            messagebox.showwarning("Chưa kết nối", "Hãy kết nối ESP32-S3 trước khi phát WAV.")
            return
        if not path or not os.path.isfile(path):
            messagebox.showwarning("Chưa chọn file", "Hãy chọn một file .wav hợp lệ.")
            return
        self._wav_path_var.set(path)
        self._active_wave = "SINE"
        self._active_freq = 660.0
        try:
            samples, sr = load_wav_as_mono_pcm16(path, target_rate=16000)
        except Exception as exc:
            messagebox.showerror("Lỗi đọc WAV", str(exc))
            return
        self._start_pcm_stream(samples, sr, f"WAV: {os.path.basename(path)} ({len(samples)/sr:.2f}s)")

    def _start_pcm_stream(self, samples: list[int], sr: int, label: str) -> None:
        self._stream_stop.set()
        time.sleep(0.02)
        self._stream_stop.clear()
        self._streaming = True
        self.wav_prog["value"] = 0
        self.wav_info_lbl.config(text=f"Đang phát {label} → MAX98357A...", fg=ACCENT_CYAN)
        threading.Thread(target=self._pcm_stream_worker, args=(samples, sr, label), daemon=True).start()

    def _pcm_stream_worker(self, samples: list[int], sr: int, label: str) -> None:
        try:
            vol = int(self.vol_var.get())
            buf_ms = int(self.buf_var.get())
            self._send(f"SPK_RATE:{sr}", quiet=True)
            self._send(f"SPK_VOL:{vol}", quiet=True)
            self._send(f"SPK_BUF_MS:{buf_ms}", quiet=True)
            if self._auto_sd_var.get() or self.tel.get("spk_sd", "LOW") == "LOW":
                self._send("SPK_SD:HIGH", quiet=True)
            time.sleep(0.04)

            chunk_samples = 512  # 1024B raw -> 1368B Base64 (~32ms @ 16kHz)
            chunk_sec = chunk_samples / float(sr)
            prebuf_chunks = max(2, int(round((buf_ms / 1000.0) / chunk_sec)))
            total = len(samples)
            t0 = time.monotonic()
            chunk_idx = 0

            for off in range(0, total, chunk_samples):
                if self._stream_stop.is_set() or not self.worker.connected:
                    break
                part = samples[off : off + chunk_samples]
                raw = struct.pack(f"<{len(part)}h", *part)
                b64 = base64.b64encode(raw).decode("ascii")
                if not self._send("SPK_PCM:" + b64, quiet=True):
                    break
                chunk_idx += 1
                pct = min(100.0, (off + len(part)) * 100.0 / max(1, total))
                self.rx_queue.put(("PROG", pct))
                if chunk_idx > prebuf_chunks:
                    target_t = t0 + (chunk_idx - prebuf_chunks) * (chunk_sec * 0.92)
                    rem = target_t - time.monotonic()
                    if rem > 0:
                        time.sleep(min(rem, 0.08))

            done_msg = f"Đã phát xong {label}." if not self._stream_stop.is_set() else f"Đã dừng {label}."
            self.rx_queue.put(("STREAM_DONE", (True, done_msg)))
        except Exception as exc:
            self.rx_queue.put(("STREAM_DONE", (False, f"Lỗi stream PCM: {exc}")))

    # ------------------------------------------------------------------
    # POLL SERIAL QUEUE & ANIMATION
    # ------------------------------------------------------------------
    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.rx_queue.get_nowait()
                if kind == "ERR":
                    self._log("ERR", str(payload))
                    self.worker.disconnect()
                    self._set_conn_ui(False)
                elif kind == "PROG":
                    self.wav_prog["value"] = float(payload)
                elif kind == "STREAM_DONE":
                    ok, msg = payload
                    self._streaming = False
                    self.wav_info_lbl.config(text=msg, fg=ACCENT_GREEN if ok else ACCENT_RED)
                    self._log("PCM", msg)
                elif kind == "LINE":
                    self._handle_serial_line(str(payload))
        except queue.Empty:
            pass
        self.after(35, self._poll_queue)

    def _handle_serial_line(self, line: str) -> None:
        if line.startswith("TEL:"):
            try:
                data = json.loads(line[4:])
                for k in ("spk_sd", "spk_vol", "spk_busy", "spk_buf_ms"):
                    if k in data:
                        self.tel[k] = data[k]
                self._update_tel_ui()
            except Exception:
                pass
            return

        if line.startswith("ACK:"):
            try:
                ack = json.loads(line[4:])
                cmd = str(ack.get("cmd", ""))
                if cmd == "SPK_PCM" and ack.get("ok"):
                    if "buf_ms" in ack:
                        self.tel["spk_buf_ms"] = ack["buf_ms"]
                        self._update_tel_ui()
                    return  # Khong spam log voi tung goi PCM
                if cmd == "INFO":
                    self.tel["fw"] = ack.get("fw", self.tel["fw"])
                    self.tel["heap_free"] = ack.get("heap_free", 0)
                    self.tel["psram_free"] = ack.get("psram_free", 0)
                    hw = ack.get("hw", {})
                    if "spk_sd" in hw:
                        self.tel["spk_sd"] = hw["spk_sd"]
                    if "spk_i2s" in hw:
                        self.tel["spk_i2s"] = hw["spk_i2s"]
                    spk_pins = ack.get("pins", {}).get("spk")
                    if isinstance(spk_pins, list) and len(spk_pins) == 4:
                        self.tel["lrclk"], self.tel["bclk"], self.tel["din"], self.tel["sd_pin"] = spk_pins
                    self._update_tel_ui()
                elif cmd == "SPK_SD" and "val" in ack:
                    self.tel["spk_sd"] = ack["val"]
                    self.tel["spk_i2s"] = ack.get("i2s", self.tel["spk_i2s"])
                    self._update_tel_ui()
                elif cmd == "SPK_VOL" and "val" in ack:
                    self.tel["spk_vol"] = ack["val"]
                    self._update_tel_ui()
                elif cmd == "SPK_RATE" and "val" in ack:
                    self.tel["rate"] = ack["val"]
                    self._update_tel_ui()
                elif cmd == "SPK_SWAP_CLK":
                    self.tel["lrclk"] = ack.get("lrclk", self.tel["lrclk"])
                    self.tel["bclk"] = ack.get("bclk", self.tel["bclk"])
                    self._update_tel_ui()
            except Exception:
                pass
            self._log("ACK<", line[4:])
            return

        if line.startswith(("MIC_WAVE:", "AUD:", "PCM_B64:")):
            return
        self._log("RX<", line)

    def _update_tel_ui(self) -> None:
        sd = str(self.tel.get("spk_sd", "LOW"))
        vol = int(self.tel.get("spk_vol", 60))
        busy = bool(self.tel.get("spk_busy", False)) or self._streaming
        buf_ms = int(self.tel.get("spk_buf_ms", 0))
        fw = str(self.tel.get("fw", "—"))
        psram_kb = int(self.tel.get("psram_free", 0)) / 1024.0

        if busy:
            self.play_badge.config(text="● ĐANG PHÁT LOA", bg="#1e3a8a", fg=ACCENT_CYAN)
        elif sd == "LOW":
            self.play_badge.config(text="● ĐANG MUTE (SD=LOW)", bg="#450a0a", fg=ACCENT_RED)
        else:
            self.play_badge.config(text=f"● SẴN SÀNG (SD={sd})", bg="#052e16", fg=ACCENT_GREEN)

        psram_txt = f" | PSRAM: {psram_kb/1024:.1f}MB" if psram_kb > 0 else ""
        self.meta_lbl.config(text=f"SD: {sd} | Vol: {vol}% | Đệm: {buf_ms} ms{psram_txt}")
        self.fw_lbl.config(
            text=(
                f"Firmware: {fw} · LRCLK={self.tel['lrclk']} · BCLK={self.tel['bclk']} · "
                f"DIN={self.tel['din']} · SD={self.tel['sd_pin']}"
            )
        )
        self.pin_lbl.config(text=self._format_pinout())

    def _animate_wave(self) -> None:
        c = self.wave_canvas
        w = max(100, c.winfo_width())
        h = max(60, c.winfo_height())
        mid = h / 2.0
        c.delete("all")
        c.create_line(0, mid, w, mid, fill="#1e293b", dash=(4, 4))

        playing = bool(self.tel.get("spk_busy", False)) or self._streaming
        vol = int(self.tel.get("spk_vol", self.vol_var.get()))
        amp = (h * 0.38) * (vol / 100.0) if playing else 2.0
        wave_type = self._active_wave
        freq = max(80.0, float(self._active_freq))
        cycles = max(1.5, min(14.0, freq / 180.0))

        pts = []
        steps = 120
        for i in range(steps + 1):
            x = (i / steps) * w
            ph = (i / steps) * cycles * 2.0 * math.pi + self._wave_phase
            if not playing:
                y = mid
            elif wave_type == "SQUARE":
                y = mid - (amp * 0.85 if math.sin(ph) >= 0 else -amp * 0.85)
            elif wave_type == "TRIANGLE":
                t = (ph / (2.0 * math.pi)) % 1.0
                tri = (4.0 * t - 1.0) if t < 0.5 else (3.0 - 4.0 * t)
                y = mid - tri * amp
            elif wave_type == "NOISE":
                y = mid - random.uniform(-1.0, 1.0) * amp
            else:
                y = mid - math.sin(ph) * amp
            pts.extend((x, y))

        color = ACCENT_CYAN if playing else "#334155"
        c.create_line(*pts, fill=color, width=2, smooth=(wave_type == "SINE"))
        if playing:
            self._wave_phase += 0.35
        self.after(45, self._animate_wave)

    def _on_close(self) -> None:
        self._stop_all()
        self.worker.disconnect()
        self.destroy()


if __name__ == "__main__":
    app = SpeakerTestApp()
    app.mainloop()

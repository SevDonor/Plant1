r"""
ESP32-S3 INMP441, MAX98357A & PC Microphone — Diagnostics, Oscilloscope & Python Speech-to-Text UI
====================================================================================================
Đồng bộ 100% với firmware thống nhất ESP32-S3 (APLANT_UNIFIED_v2.0) trong FIRMWARE_VALUES_REFERENCE.md:
  - Giao tiếp Serial 115200 baud: nhận TEL:{...}, MIC_WAVE:{...}, PCM_START/PCM_B64/PCM_END,
    AUD:<b64>, EVT:{...}, ACK:{...} (và tương thích ngược MIC:{...}).
  - Điều khiển Micro INMP441 (I2S_NUM_0 RX, GPIO 4/5/6): MIC_GAIN (0.2..12.0), MIC_THR (1.0..60.0%),
    MIC_CHAN (AUTO/LEFT/RIGHT), MIC_REC (0.5..6.0s), MIC_STOP, MIC_STREAM (Auto-VAD), MIC_WAVE (20Hz).
  - Điều khiển Loa MAX98357A (I2S_NUM_1 TX, GPIO 15/16/17/18): SPK_SD (mặc định LOW an toàn),
    SPK_VOL (0..100%), SPK_RATE (8k..48k), SPK_TONE, SPK_PCM (phát bản thu ra loa ESP32),
    SPK_STOP, SPK_SWAP_CLK (đảo nóng GPIO 15↔16).
  - Chẩn đoán hệ thống: PING, INFO, I2C_SCAN, TEL_NOW, TEL_MS (100..10000ms), giải mã err_codes bitmask.
  - Vẫn hỗ trợ Mic Máy Tính (Windows Audio) & chuyển giọng nói thành văn bản (Google SR + Faster-Whisper).
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
import queue
import threading
import time
import tkinter as tk
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Optional

import numpy as np
import serial
import serial.tools.list_ports
import sounddevice as sd
import soundfile as sf
from scipy.signal import resample

try:
    import speech_recognition as sr_lib
except Exception:
    sr_lib = None  # type: ignore

try:
    from faster_whisper import WhisperModel
except Exception:
    WhisperModel = None  # type: ignore


BASE_DIR = Path(__file__).resolve().parent
REC_DIR = BASE_DIR / "recordings"
REC_DIR.mkdir(parents=True, exist_ok=True)
WHISPER_DIR = BASE_DIR.parent / "prototype" / "models" / "whisper"

# =============================================================================
# FIRMWARE CONSTANTS (APLANT_UNIFIED_v2.0 — FIRMWARE_VALUES_REFERENCE.md)
# =============================================================================
FW_EXPECTED = "APLANT_UNIFIED_v2.0"
DEFAULT_BAUD = "115200"

SAMPLE_RATE = 16000
MIC_PSRAM_MAX = 96000       # 6.0s PSRAM
MIC_SRAM_MAX = 64000        # 4.0s SRAM fallback
MIC_PREROLL_LEN = 4800      # 300ms pre-roll
MIC_MIN_SAMPLES = 2400      # 0.15s minimum utterance
VAD_SILENCE_SEC = 0.85      # 0.85s silence cut
ANTI_ECHO_MS = 400          # 400ms anti-echo guard after speaker/lip activity

DEFAULT_MIC_GAIN = 3.0      # 0.2 .. 12.0
DEFAULT_MIC_THR = 8.0       # 1.0 .. 60.0 %
DEFAULT_MIC_CHAN = "AUTO"   # AUTO | LEFT | RIGHT

DEFAULT_SPK_SD = "LOW"      # LOW (safe mute on boot) | HIGH | FLOAT
DEFAULT_SPK_VOL = 60        # 0 .. 100 %
DEFAULT_SPK_RATE = "16000"  # 8000, 16000, 22050, 24000, 32000, 44100, 48000
SPK_VALID_RATES = ["8000", "16000", "22050", "24000", "32000", "44100", "48000"]
SPK_PCM_CHUNK_SAMPLES = 512 # 1024 bytes <= 2048-byte SPK_PCM limit

DEFAULT_TEL_MS = 500        # 100 .. 10000 ms

ERR_FLAGS: list[tuple[int, str]] = [
    (0x0001, "ERR_MPU_FAULT"),
    (0x0002, "ERR_AHT_FAULT"),
    (0x0004, "ERR_BMP_FAULT"),
    (0x0008, "ERR_BH_FAULT"),
    (0x0010, "ERR_OLED1_FAULT"),
    (0x0020, "ERR_OLED2_FAULT"),
    (0x0040, "ERR_MIC_FAULT"),
    (0x0100, "ERR_TANK_EMPTY"),
    (0x0200, "ERR_WATER_FAULT"),
]

MIC_REC_STATE_LABELS = {
    0: "IDLE",
    1: "VAD_REC",
    2: "FIXED_REC",
}

# =============================================================================
# DARK SLATE THEME PALETTE
# =============================================================================
BG_ROOT = "#020617"
BG_CARD = "#0f172a"
BG_ELEV = "#1e293b"
BG_CANVAS = "#050811"
BORDER = "#334155"
FG_MAIN = "#f8fafc"
FG_DIM = "#94a3b8"
ACCENT_CYAN = "#38bdf8"
ACCENT_GREEN = "#22c55e"
ACCENT_AMBER = "#f59e0b"
ACCENT_RED = "#ef4444"
ACCENT_PURPLE = "#a855f7"


def decode_err_codes(err_mask: int) -> list[str]:
    """Decode bitmask err_codes into firmware error constant names."""
    return [name for bit, name in ERR_FLAGS if err_mask & bit]


def compute_dbfs_and_spl(rms_pct: float) -> tuple[float, float]:
    """Compute dBFS and estimated dB SPL matching firmware formula."""
    rms_norm = max(0.0, rms_pct) / 100.0
    dbfs = 20.0 * math.log10(rms_norm) if rms_norm > 0.00003 else -90.0
    db_spl = min(115.0, max(28.0, 94.0 + dbfs + 12.0))
    return dbfs, db_spl


def clamp_rec_seconds(sec: float, max_samples: int, sample_rate: int = SAMPLE_RATE) -> float:
    """Clamp fixed recording duration to firmware's active buffer capacity."""
    max_sec = max(0.5, min(6.0, max_samples / float(max(1, sample_rate))))
    return max(0.5, min(max_sec, sec))


class MicroSttTesterApp:
    SAMPLE_RATE = SAMPLE_RATE

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"ESP32-S3 ({FW_EXPECTED}) — INMP441, MAX98357A & Speech-to-Text Lab")
        self.root.geometry("1280x780")
        self.root.minsize(1040, 660)
        self.root.configure(bg=BG_ROOT)

        # Source & Connection vars
        self.source_mode = tk.StringVar(value="ESP32_SERIAL")  # ESP32_SERIAL | PC_MIC
        self.com_var = tk.StringVar(value="")
        self.baud_var = tk.StringVar(value=DEFAULT_BAUD)
        self.pc_dev_var = tk.StringVar(value="")

        # Micro INMP441 vars (aligned with APLANT_UNIFIED_v2.0)
        self.gain_var = tk.DoubleVar(value=DEFAULT_MIC_GAIN)
        self.thr_var = tk.DoubleVar(value=DEFAULT_MIC_THR)
        self.mic_chan_var = tk.StringVar(value=DEFAULT_MIC_CHAN)
        self.rec_sec_var = tk.DoubleVar(value=3.5)
        self.stt_engine_var = tk.StringVar(value="both")  # both | google_sr | faster_whisper
        self.auto_vad_var = tk.BooleanVar(value=False)    # MIC_STREAM:ON|OFF
        self.wave_stream_var = tk.BooleanVar(value=True)  # MIC_WAVE:ON|OFF
        self.auto_play_var = tk.BooleanVar(value=False)

        # Speaker MAX98357A vars (safe SD=LOW on boot)
        self.spk_sd_var = tk.StringVar(value=DEFAULT_SPK_SD)
        self.spk_vol_var = tk.IntVar(value=DEFAULT_SPK_VOL)
        self.spk_rate_var = tk.StringVar(value=DEFAULT_SPK_RATE)
        self.tone_freq_var = tk.IntVar(value=880)
        self.tone_dur_var = tk.IntVar(value=300)

        # System & Telemetry vars
        self.tel_ms_var = tk.IntVar(value=DEFAULT_TEL_MS)

        # Serial & PC Audio handles
        self.ser: Optional[serial.Serial] = None
        self.ser_connected = False
        self.ser_lock = threading.Lock()
        self.ser_thread: Optional[threading.Thread] = None

        self.pc_stream: Optional[sd.InputStream] = None
        self.pc_listening = False
        self.pc_native_sr = SAMPLE_RATE
        self.pc_rec_active = False
        self.pc_rec_target = 0
        self.pc_rec_chunks: list[np.ndarray] = []
        self.pc_preroll: deque[np.ndarray] = deque(maxlen=10)
        self.pc_in_vad = False
        self.pc_silence_samples = 0

        # Speaker PCM streaming handle
        self.spk_stream_stop = threading.Event()
        self.spk_stream_thread: Optional[threading.Thread] = None

        # Incoming ESP32 PCM buffer assembly
        self.esp_pcm_chunks: list[bytes] = []
        self.esp_pcm_reason = "MANUAL"
        self.esp_pcm_sr = SAMPLE_RATE
        self.esp_pcm_expected_samples = 0
        self.esp_pcm_receiving = False

        # Debounce timers for sliders
        self._gain_after_id: Optional[str] = None
        self._thr_after_id: Optional[str] = None
        self._vol_after_id: Optional[str] = None

        # Firmware & Telemetry tracking
        self.fw_version = FW_EXPECTED
        self.mic_buf_samples = MIC_PSRAM_MAX
        self.max_rec_sec = 6.0
        self._last_mic_wave_ts = 0.0
        self._last_err_mask = 0
        self._spk_busy = False
        self._last_vad = False
        self._last_db = 30.0

        # Waveform & history data
        self.live_wave = [0] * 64
        self.rms_history: deque[float] = deque([0.0] * 160, maxlen=160)
        self.peak_history: deque[float] = deque([0.0] * 160, maxlen=160)
        self.last_captured_pcm: Optional[np.ndarray] = None
        self.last_captured_sr: int = SAMPLE_RATE
        self.last_wav_path: Optional[Path] = None
        self.whisper_model: Any = None
        self.whisper_lock = threading.Lock()

        # Metrics & Diagnostic display vars
        self.lbl_status_var = tk.StringVar(value="CHƯA KẾT NỐI")
        self.lbl_rms_var = tk.StringVar(value="0.0 %")
        self.lbl_peak_var = tk.StringVar(value="0.0 %")
        self.lbl_dbfs_var = tk.StringVar(value="-90.0 dBFS")
        self.lbl_db_var = tk.StringVar(value="30.0 dB")
        self.lbl_fps_var = tk.StringVar(value="16000 Hz · Kênh: AUTO · RecBuf: 6.0s · State: IDLE")
        self.lbl_vad_var = tk.StringVar(value="IM LẶNG (CHỜ TIẾNG NÓI)")

        self.lbl_diag_fw_var = tk.StringVar(value=f"FW: (chưa đọc) · Mục tiêu: {FW_EXPECTED}")
        self.lbl_diag_mem_var = tk.StringVar(value="Heap/PSRAM: -- · MicBuf: 96000 mẫu (6.0s)")
        self.lbl_diag_pins_var = tk.StringVar(value="Pins: MIC[4,5,6] · SPK[15,16,17,18] · I2C0[11,12] · I2C1[1,2]")
        self.lbl_diag_spk_var = tk.StringVar(value="Loa MAX98357A: SD=LOW (MUTE) · Vol=60% · Busy=false")
        self.lbl_diag_err_var = tk.StringVar(value="Lỗi phần cứng (err_codes): 0x0000 (OK)")

        self.ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()

        self._configure_styles()
        self._build_ui()
        self.refresh_ports()
        self.refresh_pc_mics()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._schedule_ui_tick()

    def _configure_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Dark.TNotebook",
            background=BG_ROOT,
            borderwidth=0,
            tabmargins=[2, 2, 2, 0],
        )
        style.configure(
            "Dark.TNotebook.Tab",
            background=BG_ELEV,
            foreground=FG_DIM,
            padding=[12, 6],
            font=("Segoe UI", 9, "bold"),
            borderwidth=0,
        )
        style.map(
            "Dark.TNotebook.Tab",
            background=[("selected", BG_CARD)],
            foreground=[("selected", ACCENT_CYAN)],
        )
        style.configure(
            "Dark.TCombobox",
            fieldbackground=BG_ELEV,
            background=BG_ELEV,
            foreground=FG_MAIN,
            arrowcolor=ACCENT_CYAN,
            bordercolor=BORDER,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", BG_ELEV)],
            foreground=[("readonly", FG_MAIN)],
        )

    def _build_ui(self) -> None:
        # 1. Top Control Bar
        top = tk.Frame(self.root, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        top.pack(fill=tk.X, padx=10, pady=(10, 6))

        tk.Label(top, text="NGUỒN THU:", bg=BG_CARD, fg=ACCENT_CYAN, font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT, padx=(0, 6))
        tk.Radiobutton(
            top, text="1. INMP441 (ESP32-S3)", variable=self.source_mode, value="ESP32_SERIAL",
            bg=BG_CARD, fg=FG_MAIN, selectcolor=BG_ROOT, activebackground=BG_CARD, font=("Segoe UI", 9, "bold"),
            command=self._on_source_changed
        ).pack(side=tk.LEFT, padx=3)
        tk.Radiobutton(
            top, text="2. Mic Máy Tính", variable=self.source_mode, value="PC_MIC",
            bg=BG_CARD, fg=FG_MAIN, selectcolor=BG_ROOT, activebackground=BG_CARD, font=("Segoe UI", 9, "bold"),
            command=self._on_source_changed
        ).pack(side=tk.LEFT, padx=(3, 12))

        tk.Label(top, text="COM:", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 9)).pack(side=tk.LEFT)
        self.cmb_com = ttk.Combobox(top, textvariable=self.com_var, width=11, state="readonly", style="Dark.TCombobox")
        self.cmb_com.pack(side=tk.LEFT, padx=4)

        tk.Label(top, text="Baud:", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(4, 0))
        self.cmb_baud = ttk.Combobox(
            top, textvariable=self.baud_var, width=8, state="readonly",
            values=["115200", "460800", "921600"], style="Dark.TCombobox"
        )
        self.cmb_baud.pack(side=tk.LEFT, padx=4)

        tk.Button(top, text="Làm mới", bg=BG_ELEV, fg=FG_MAIN, relief=tk.FLAT, padx=8, command=self.refresh_ports).pack(side=tk.LEFT, padx=2)
        self.btn_conn = tk.Button(
            top, text="Kết nối ESP32", bg=ACCENT_GREEN, fg="#052e16",
            font=("Segoe UI", 9, "bold"), relief=tk.FLAT, padx=10, command=self.toggle_serial
        )
        self.btn_conn.pack(side=tk.LEFT, padx=6)

        tk.Label(top, text="Mic PC:", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(8, 2))
        self.cmb_pc_mic = ttk.Combobox(top, textvariable=self.pc_dev_var, width=24, state="readonly", style="Dark.TCombobox")
        self.cmb_pc_mic.pack(side=tk.LEFT, padx=4)
        self.cmb_pc_mic.bind("<<ComboboxSelected>>", lambda _e: self._restart_pc_mic_if_active())

        self.lbl_badge = tk.Label(top, textvariable=self.lbl_status_var, bg=BG_ELEV, fg=ACCENT_CYAN, font=("Consolas", 9, "bold"), padx=10, pady=4)
        self.lbl_badge.pack(side=tk.RIGHT)

        # 2. Main Split Content
        body = tk.Frame(self.root, bg=BG_ROOT)
        body.pack(fill=tk.BOTH, expand=True, padx=10, pady=(2, 10))

        left = tk.Frame(body, bg=BG_ROOT, width=430)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8))
        left.pack_propagate(False)

        right = tk.Frame(body, bg=BG_ROOT)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # --- LEFT TOP: Real-time Signal KPI Card (always visible) ---
        card_kpi = tk.Frame(left, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        card_kpi.pack(fill=tk.X, pady=(0, 8))
        tk.Label(card_kpi, text="THÔNG SỐ TÍN HIỆU MICRO THỜI GIAN THỰC", bg=BG_CARD, fg=ACCENT_CYAN, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(0, 4))

        grid_kpi = tk.Frame(card_kpi, bg=BG_CARD)
        grid_kpi.pack(fill=tk.X)
        self._make_kpi_box(grid_kpi, 0, 0, "Biên độ RMS", self.lbl_rms_var, ACCENT_GREEN)
        self._make_kpi_box(grid_kpi, 0, 1, "Đỉnh Peak", self.lbl_peak_var, ACCENT_AMBER)
        self._make_kpi_box(grid_kpi, 1, 0, "Mức số dBFS", self.lbl_dbfs_var, ACCENT_CYAN)
        self._make_kpi_box(grid_kpi, 1, 1, "Ước tính dB SPL", self.lbl_db_var, ACCENT_PURPLE)

        vad_row = tk.Frame(card_kpi, bg=BG_CARD, pady=5)
        vad_row.pack(fill=tk.X)
        self.lbl_vad_box = tk.Label(vad_row, textvariable=self.lbl_vad_var, bg=BG_ELEV, fg=FG_DIM, font=("Segoe UI", 9, "bold"), pady=4)
        self.lbl_vad_box.pack(fill=tk.X)
        tk.Label(card_kpi, textvariable=self.lbl_fps_var, bg=BG_CARD, fg=FG_DIM, font=("Consolas", 8)).pack(anchor="w")

        # --- LEFT BOTTOM: Tabbed Notebook (Zero clipping at 720p/780p) ---
        nb = ttk.Notebook(left, style="Dark.TNotebook")
        nb.pack(fill=tk.BOTH, expand=True)

        tab_mic = tk.Frame(nb, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        tab_spk = tk.Frame(nb, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        nb.add(tab_mic, text="🎙 Micro & STT")
        nb.add(tab_spk, text="🔊 Loa MAX98357A & Thiết Bị")

        self._build_tab_mic(tab_mic)
        self._build_tab_speaker_diag(tab_spk)

        # --- RIGHT COLUMN: STT Result Banner + 3 Waveforms + Log ---
        res_card = tk.Frame(right, bg=BG_CARD, highlightbackground=ACCENT_AMBER, highlightthickness=1, padx=10, pady=6)
        res_card.pack(fill=tk.X, pady=(0, 6))
        tk.Label(res_card, text="KẾT QUẢ NHẬN DIỆN GIỌNG NÓI (PYTHON SPEECH-TO-TEXT):", bg=BG_CARD, fg=ACCENT_AMBER, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.txt_result = tk.Text(res_card, height=4, bg=BG_CANVAS, fg=FG_MAIN, font=("Segoe UI", 10, "bold"), relief=tk.FLAT, wrap=tk.WORD, padx=8, pady=5)
        self.txt_result.pack(fill=tk.X, pady=(4, 0))
        self.txt_result.insert("1.0", "Kết nối ESP32 (APLANT_UNIFIED_v2.0 @ 115200) rồi bấm [🎙 THU ÂM & CHUYỂN CHỮ] hoặc bật [Auto-VAD]...")

        c1_card = tk.Frame(right, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=6)
        c1_card.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        tk.Label(c1_card, text="1. BIỂU ĐỒ XUNG SÓNG ÂM THỜI GIAN THỰC (MIC_WAVE 20Hz / 64 ĐIỂM)", bg=BG_CARD, fg=ACCENT_CYAN, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.cv_wave = tk.Canvas(c1_card, bg=BG_CANVAS, height=105, highlightthickness=0)
        self.cv_wave.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        c2_card = tk.Frame(right, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=6)
        c2_card.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        tk.Label(c2_card, text="2. ĐỒ THỊ LỊCH SỬ BIÊN ĐỘ RMS (XANH) · ĐỈNH PEAK (CAM) · NGƯỠNG VAD (ĐỨT NÉT)", bg=BG_CARD, fg=ACCENT_GREEN, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.cv_hist = tk.Canvas(c2_card, bg=BG_CANVAS, height=105, highlightthickness=0)
        self.cv_hist.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        c3_card = tk.Frame(right, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=6)
        c3_card.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        self.lbl_cap_title = tk.StringVar(value="3. BIỂU ĐỒ SÓNG ĐOẠN GHI ÂM VỪA THU (CHƯA CÓ BẢN THU)")
        tk.Label(c3_card, textvariable=self.lbl_cap_title, bg=BG_CARD, fg=ACCENT_PURPLE, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.cv_cap = tk.Canvas(c3_card, bg=BG_CANVAS, height=90, highlightthickness=0)
        self.cv_cap.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        log_card = tk.Frame(right, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=5)
        log_card.pack(fill=tk.X)
        log_hdr = tk.Frame(log_card, bg=BG_CARD)
        log_hdr.pack(fill=tk.X, pady=(0, 3))
        tk.Label(log_hdr, text="NHẬT KÝ GIAO THỨC & SỰ KIỆN (TEL / EVT / ACK / STT)", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8, "bold")).pack(side=tk.LEFT)
        tk.Button(log_hdr, text="Xóa log", bg=BG_ELEV, fg=FG_DIM, relief=tk.FLAT, font=("Segoe UI", 8), padx=8, command=self._clear_log).pack(side=tk.RIGHT)
        self.txt_log = tk.Text(log_card, height=4, bg=BG_CANVAS, fg=FG_DIM, font=("Consolas", 8), relief=tk.FLAT)
        self.txt_log.pack(fill=tk.X)

    def _build_tab_mic(self, parent: tk.Frame) -> None:
        tk.Label(parent, text="CẤU HÌNH INMP441 (I2S_NUM_0 · WS=4, SCK=5, SD=6)", bg=BG_CARD, fg=ACCENT_CYAN, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(0, 4))

        tk.Label(parent, text="Hệ số khuếch đại MIC_GAIN (0.2x – 12.0x, mặc định 3.0x):", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(anchor="w")
        tk.Scale(
            parent, from_=0.2, to=12.0, resolution=0.1, orient=tk.HORIZONTAL,
            variable=self.gain_var, bg=BG_CARD, fg=FG_MAIN, troughcolor=BG_CANVAS,
            highlightthickness=0, command=self._on_gain_change
        ).pack(fill=tk.X)

        tk.Label(parent, text="Ngưỡng kích hoạt VAD MIC_THR (1.0% – 60.0%, mặc định 8.0%):", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(anchor="w", pady=(3, 0))
        tk.Scale(
            parent, from_=1.0, to=60.0, resolution=0.5, orient=tk.HORIZONTAL,
            variable=self.thr_var, bg=BG_CARD, fg=FG_MAIN, troughcolor=BG_CANVAS,
            highlightthickness=0, command=self._on_thr_change
        ).pack(fill=tk.X)

        row_chan = tk.Frame(parent, bg=BG_CARD)
        row_chan.pack(fill=tk.X, pady=(6, 3))
        tk.Label(row_chan, text="Kênh thu MIC_CHAN:", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 9)).pack(side=tk.LEFT)
        cmb_chan = ttk.Combobox(
            row_chan, textvariable=self.mic_chan_var, state="readonly", width=16,
            values=["AUTO", "LEFT", "RIGHT"], style="Dark.TCombobox"
        )
        cmb_chan.pack(side=tk.RIGHT)
        cmb_chan.bind("<<ComboboxSelected>>", lambda _e: self._on_mic_chan_change())

        row_engine = tk.Frame(parent, bg=BG_CARD)
        row_engine.pack(fill=tk.X, pady=3)
        tk.Label(row_engine, text="Engine STT (Python):", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 9)).pack(side=tk.LEFT)
        ttk.Combobox(
            row_engine, textvariable=self.stt_engine_var, state="readonly", width=16,
            values=["both", "google_sr", "faster_whisper"], style="Dark.TCombobox"
        ).pack(side=tk.RIGHT)

        row_dur = tk.Frame(parent, bg=BG_CARD)
        row_dur.pack(fill=tk.X, pady=3)
        tk.Label(row_dur, text="Thời lượng MIC_REC (0.5–6.0s):", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 9)).pack(side=tk.LEFT)
        self.spn_rec_sec = tk.Spinbox(
            row_dur, from_=0.5, to=6.0, increment=0.5, textvariable=self.rec_sec_var,
            width=8, bg=BG_ELEV, fg=FG_MAIN, buttonbackground=BG_ELEV, relief=tk.FLAT
        )
        self.spn_rec_sec.pack(side=tk.RIGHT)

        row_rec_btns = tk.Frame(parent, bg=BG_CARD)
        row_rec_btns.pack(fill=tk.X, pady=(8, 4))
        self.btn_rec = tk.Button(
            row_rec_btns, text="🎙 THU ÂM & CHUYỂN CHỮ", bg="#0284c7", fg=FG_MAIN,
            font=("Segoe UI", 9, "bold"), relief=tk.FLAT, pady=7, command=self.trigger_manual_record
        )
        self.btn_rec.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))

        self.btn_stop_mic = tk.Button(
            row_rec_btns, text="⏹ Dừng", bg=ACCENT_RED, fg=FG_MAIN,
            font=("Segoe UI", 9, "bold"), relief=tk.FLAT, pady=7, padx=10, command=self.stop_mic_recording
        )
        self.btn_stop_mic.pack(side=tk.RIGHT)

        tk.Checkbutton(
            parent, text="Auto-VAD Lossless (MIC_STREAM:ON · cắt im lặng 0.85s)",
            variable=self.auto_vad_var, bg=BG_CARD, fg=ACCENT_GREEN, selectcolor=BG_ROOT,
            activebackground=BG_CARD, font=("Segoe UI", 8, "bold"), command=self._on_auto_vad_toggle
        ).pack(anchor="w", pady=1)

        tk.Checkbutton(
            parent, text="Sóng âm 20Hz thời gian thực (MIC_WAVE:ON)",
            variable=self.wave_stream_var, bg=BG_CARD, fg=ACCENT_CYAN, selectcolor=BG_ROOT,
            activebackground=BG_CARD, font=("Segoe UI", 8, "bold"), command=self._on_wave_stream_toggle
        ).pack(anchor="w", pady=1)

        tk.Checkbutton(
            parent, text="Tự động phát lại ra Loa PC sau khi thu xong",
            variable=self.auto_play_var, bg=BG_CARD, fg=FG_DIM, selectcolor=BG_ROOT,
            activebackground=BG_CARD, font=("Segoe UI", 8)
        ).pack(anchor="w", pady=1)

        row_play = tk.Frame(parent, bg=BG_CARD)
        row_play.pack(fill=tk.X, pady=(6, 0))
        tk.Button(
            row_play, text="🔊 Nghe lại (PC)", bg=BG_ELEV, fg=FG_MAIN,
            relief=tk.FLAT, padx=8, pady=5, font=("Segoe UI", 8, "bold"), command=self.play_last_capture
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        tk.Button(
            row_play, text="📂 Thư mục WAV", bg=BG_ELEV, fg=FG_MAIN,
            relief=tk.FLAT, padx=8, pady=5, font=("Segoe UI", 8), command=self.open_wav_folder
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(3, 0))

    def _build_tab_speaker_diag(self, parent: tk.Frame) -> None:
        # Safety reminder banner
        warn = tk.Label(
            parent,
            text="An toàn: MAX98357A boot ở SD=LOW (Tắt). Chống vọng Anti-Echo khóa Auto-VAD 400ms khi loa phát.",
            bg="#172554", fg="#93c5fd", font=("Segoe UI", 8), wraplength=380, justify="left", padx=8, pady=4
        )
        warn.pack(fill=tk.X, pady=(0, 6))

        tk.Label(parent, text="LOA MAX98357A (I2S_NUM_1 · 15/16/17/18)", bg=BG_CARD, fg=ACCENT_CYAN, font=("Segoe UI", 9, "bold")).pack(anchor="w")

        row_sd = tk.Frame(parent, bg=BG_CARD)
        row_sd.pack(fill=tk.X, pady=3)
        tk.Label(row_sd, text="Chế độ SPK_SD:", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(side=tk.LEFT)
        cmb_sd = ttk.Combobox(
            row_sd, textvariable=self.spk_sd_var, state="readonly", width=10,
            values=["LOW", "HIGH", "FLOAT"], style="Dark.TCombobox"
        )
        cmb_sd.pack(side=tk.LEFT, padx=6)
        cmb_sd.bind("<<ComboboxSelected>>", lambda _e: self._on_spk_sd_change())

        tk.Label(row_sd, text="Rate:", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(side=tk.LEFT, padx=(6, 0))
        cmb_rate = ttk.Combobox(
            row_sd, textvariable=self.spk_rate_var, state="readonly", width=8,
            values=SPK_VALID_RATES, style="Dark.TCombobox"
        )
        cmb_rate.pack(side=tk.RIGHT)
        cmb_rate.bind("<<ComboboxSelected>>", lambda _e: self._on_spk_rate_change())

        tk.Label(parent, text="Âm lượng SPK_VOL (0 – 100%, mặc định 60%):", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(anchor="w")
        tk.Scale(
            parent, from_=0, to=100, resolution=1, orient=tk.HORIZONTAL,
            variable=self.spk_vol_var, bg=BG_CARD, fg=FG_MAIN, troughcolor=BG_CANVAS,
            highlightthickness=0, command=self._on_spk_vol_change
        ).pack(fill=tk.X)

        row_tone = tk.Frame(parent, bg=BG_CARD)
        row_tone.pack(fill=tk.X, pady=(4, 4))
        tk.Label(row_tone, text="Hz (50-8000):", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(side=tk.LEFT)
        tk.Spinbox(row_tone, from_=50, to=8000, increment=50, textvariable=self.tone_freq_var, width=6, bg=BG_ELEV, fg=FG_MAIN, relief=tk.FLAT).pack(side=tk.LEFT, padx=(3, 8))
        tk.Label(row_tone, text="ms (20-10000):", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(side=tk.LEFT)
        tk.Spinbox(row_tone, from_=20, to=10000, increment=50, textvariable=self.tone_dur_var, width=6, bg=BG_ELEV, fg=FG_MAIN, relief=tk.FLAT).pack(side=tk.LEFT, padx=3)

        row_spk_btns = tk.Frame(parent, bg=BG_CARD)
        row_spk_btns.pack(fill=tk.X, pady=3)
        tk.Button(row_spk_btns, text="♪ Phát Tone", bg="#0284c7", fg=FG_MAIN, font=("Segoe UI", 8, "bold"), relief=tk.FLAT, pady=4, command=self.play_esp_tone).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        tk.Button(row_spk_btns, text="⏹ Dừng Loa", bg=ACCENT_RED, fg=FG_MAIN, font=("Segoe UI", 8, "bold"), relief=tk.FLAT, pady=4, command=self.stop_esp_speaker).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
        tk.Button(row_spk_btns, text="⇄ Đảo CLK 15↔16", bg=BG_ELEV, fg=FG_MAIN, font=("Segoe UI", 8), relief=tk.FLAT, pady=4, command=self.swap_esp_spk_clk).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(3, 0))

        tk.Button(
            parent, text="🔊 Phát bản thu vừa lưu ra Loa ESP32 (SPK_PCM)",
            bg="#15803d", fg=FG_MAIN, font=("Segoe UI", 8, "bold"), relief=tk.FLAT, pady=5,
            command=self.play_captured_to_esp_speaker
        ).pack(fill=tk.X, pady=(4, 8))

        # System & Telemetry Diagnostics
        tk.Label(parent, text="CHẨN ĐOÁN HỆ THỐNG & TELEMETRY (TEL / INFO / I2C)", bg=BG_CARD, fg=ACCENT_CYAN, font=("Segoe UI", 9, "bold")).pack(anchor="w")

        row_tel = tk.Frame(parent, bg=BG_CARD)
        row_tel.pack(fill=tk.X, pady=(3, 4))
        tk.Label(row_tel, text="TEL_MS (100-10000):", bg=BG_CARD, fg=FG_DIM, font=("Segoe UI", 8)).pack(side=tk.LEFT)
        tk.Spinbox(row_tel, from_=100, to=10000, increment=100, textvariable=self.tel_ms_var, width=7, bg=BG_ELEV, fg=FG_MAIN, relief=tk.FLAT).pack(side=tk.LEFT, padx=4)
        tk.Button(row_tel, text="Áp dụng", bg=BG_ELEV, fg=FG_MAIN, font=("Segoe UI", 8), relief=tk.FLAT, padx=8, command=self.apply_tel_ms).pack(side=tk.LEFT, padx=2)

        row_diag_btns = tk.Frame(parent, bg=BG_CARD)
        row_diag_btns.pack(fill=tk.X, pady=(0, 5))
        tk.Button(row_diag_btns, text="🔄 INFO", bg=BG_ELEV, fg=FG_MAIN, font=("Segoe UI", 8, "bold"), relief=tk.FLAT, pady=4, command=lambda: self._send_serial_cmd("INFO")).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        tk.Button(row_diag_btns, text="📡 Quét I2C", bg=BG_ELEV, fg=FG_MAIN, font=("Segoe UI", 8, "bold"), relief=tk.FLAT, pady=4, command=lambda: self._send_serial_cmd("I2C_SCAN")).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
        tk.Button(row_diag_btns, text="↺ TEL_NOW", bg=BG_ELEV, fg=FG_MAIN, font=("Segoe UI", 8, "bold"), relief=tk.FLAT, pady=4, command=lambda: self._send_serial_cmd("TEL_NOW")).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(3, 0))

        diag_box = tk.Frame(parent, bg=BG_CANVAS, highlightbackground=BORDER, highlightthickness=1, padx=8, pady=6)
        diag_box.pack(fill=tk.BOTH, expand=True)
        tk.Label(diag_box, textvariable=self.lbl_diag_fw_var, bg=BG_CANVAS, fg=FG_MAIN, font=("Consolas", 8), anchor="w").pack(fill=tk.X)
        tk.Label(diag_box, textvariable=self.lbl_diag_mem_var, bg=BG_CANVAS, fg=FG_DIM, font=("Consolas", 8), anchor="w").pack(fill=tk.X)
        tk.Label(diag_box, textvariable=self.lbl_diag_pins_var, bg=BG_CANVAS, fg=FG_DIM, font=("Consolas", 8), anchor="w").pack(fill=tk.X)
        tk.Label(diag_box, textvariable=self.lbl_diag_spk_var, bg=BG_CANVAS, fg=ACCENT_CYAN, font=("Consolas", 8), anchor="w").pack(fill=tk.X)
        self.lbl_diag_err = tk.Label(diag_box, textvariable=self.lbl_diag_err_var, bg=BG_CANVAS, fg=ACCENT_GREEN, font=("Consolas", 8, "bold"), anchor="w", wraplength=360, justify="left")
        self.lbl_diag_err.pack(fill=tk.X, pady=(2, 0))

    def _make_kpi_box(self, parent: tk.Frame, r: int, c: int, title: str, var: tk.StringVar, color: str) -> None:
        f = tk.Frame(parent, bg=BG_CANVAS, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=5)
        f.grid(row=r, column=c, sticky="nsew", padx=3, pady=3)
        parent.grid_columnconfigure(c, weight=1)
        tk.Label(f, text=title, bg=BG_CANVAS, fg=FG_DIM, font=("Segoe UI", 8)).pack(anchor="w")
        tk.Label(f, textvariable=var, bg=BG_CANVAS, fg=color, font=("Consolas", 13, "bold")).pack(anchor="w")

    def log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.ui_queue.put(("log", f"[{ts}] {msg}"))

    def _clear_log(self) -> None:
        self.txt_log.delete("1.0", tk.END)

    def _on_close(self) -> None:
        self.spk_stream_stop.set()
        self.stop_pc_mic()
        if self.ser_connected:
            self.disconnect_serial()
        self.root.destroy()

    # =========================================================================
    # DEVICE & CONNECTION MANAGEMENT
    # =========================================================================
    def refresh_ports(self) -> None:
        ports = [p.device for p in serial.tools.list_ports.comports()]
        self.cmb_com["values"] = ports
        if ports and (not self.com_var.get() or self.com_var.get() not in ports):
            self.com_var.set("COM9" if "COM9" in ports else ports[0])

    def refresh_pc_mics(self) -> None:
        items = []
        try:
            for i, d in enumerate(sd.query_devices()):
                if d.get("max_input_channels", 0) > 0 and d.get("hostapi", 0) == 0:
                    items.append(f"[{i}] {d['name']} ({int(d['default_samplerate'])}Hz)")
        except Exception as exc:
            self.log(f"Lỗi quét Mic PC: {exc}")
        self.cmb_pc_mic["values"] = items
        if items and not self.pc_dev_var.get():
            self.pc_dev_var.set(items[0])

    def _on_source_changed(self) -> None:
        mode = self.source_mode.get()
        if mode == "PC_MIC":
            if self.ser_connected:
                self.disconnect_serial()
            self.start_pc_mic()
        else:
            self.stop_pc_mic()
            self.lbl_status_var.set("CHẾ ĐỘ ESP32 SERIAL")

    def toggle_serial(self) -> None:
        if self.ser_connected:
            self.disconnect_serial()
        else:
            self.source_mode.set("ESP32_SERIAL")
            self.stop_pc_mic()
            self.connect_serial()

    def connect_serial(self) -> None:
        port = self.com_var.get().strip()
        if not port:
            messagebox.showwarning("Thiếu cổng COM", "Hãy chọn cổng COM của ESP32-S3!")
            return
        try:
            baud = int(self.baud_var.get())
            self.ser = serial.Serial(port, baudrate=baud, timeout=0.1)
            self.ser_connected = True
            self.btn_conn.configure(text="Ngắt kết nối", bg=ACCENT_RED, fg=FG_MAIN)
            self.lbl_status_var.set(f"{self.fw_version} · {port}")
            self.log(f"Đã kết nối ESP32-S3 tại {port} ({baud} bps). Đồng bộ cấu hình {FW_EXPECTED}...")

            self.ser_thread = threading.Thread(target=self._serial_loop, daemon=True)
            self.ser_thread.start()

            # Initial sync sequence matching APLANT_UNIFIED_v2.0
            self._send_serial_cmd("PING")
            self._send_serial_cmd("INFO")
            self._send_serial_cmd(f"MIC_GAIN:{self.gain_var.get():.2f}")
            self._send_serial_cmd(f"MIC_THR:{self.thr_var.get():.1f}")
            self._send_serial_cmd(f"MIC_CHAN:{self.mic_chan_var.get()}")
            self._send_serial_cmd(f"MIC_WAVE:{'ON' if self.wave_stream_var.get() else 'OFF'}")
            self._send_serial_cmd(f"MIC_STREAM:{'ON' if self.auto_vad_var.get() else 'OFF'}")
        except Exception as exc:
            messagebox.showerror(
                "Lỗi mở cổng COM",
                f"Không mở được {port}:\n{exc}\n(Hãy đóng server prototype hoặc app khác đang giữ cổng {port})"
            )

    def disconnect_serial(self) -> None:
        self.spk_stream_stop.set()
        if self.ser_connected and self.ser and self.ser.is_open:
            # Best-effort stop streaming so ESP32 does not flood serial after disconnect
            self._send_serial_cmd("MIC_WAVE:OFF", silent=True)
            self._send_serial_cmd("MIC_STREAM:OFF", silent=True)
        self.ser_connected = False
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
        self.btn_conn.configure(text="Kết nối ESP32", bg=ACCENT_GREEN, fg="#052e16")
        self.lbl_status_var.set("ĐÃ NGẮT KẾT NỐI")

    def _send_serial_cmd(self, cmd: str, silent: bool = False) -> bool:
        with self.ser_lock:
            if not (self.ser and self.ser.is_open):
                if not silent:
                    self.log(f"Chưa kết nối Serial — không thể gửi: {cmd}")
                return False
            try:
                self.ser.write((cmd.strip() + "\n").encode("utf-8"))
                return True
            except Exception as exc:
                if not silent:
                    self.log(f"Lỗi gửi lệnh {cmd}: {exc}")
                return False

    # --- Micro Command Handlers (Debounced sliders + instant toggles) ---
    def _on_gain_change(self, _val: Any) -> None:
        if not self.ser_connected:
            return
        if self._gain_after_id is not None:
            self.root.after_cancel(self._gain_after_id)
        self._gain_after_id = self.root.after(
            120, lambda: self._send_serial_cmd(f"MIC_GAIN:{self.gain_var.get():.2f}")
        )

    def _on_thr_change(self, _val: Any) -> None:
        if not self.ser_connected:
            return
        if self._thr_after_id is not None:
            self.root.after_cancel(self._thr_after_id)
        self._thr_after_id = self.root.after(
            120, lambda: self._send_serial_cmd(f"MIC_THR:{self.thr_var.get():.1f}")
        )

    def _on_mic_chan_change(self) -> None:
        chan = self.mic_chan_var.get().strip().upper()
        if chan not in ("AUTO", "LEFT", "RIGHT"):
            chan = "AUTO"
        if self.ser_connected:
            self._send_serial_cmd(f"MIC_CHAN:{chan}")
        self.log(f"MIC_CHAN -> {chan}")

    def _on_auto_vad_toggle(self) -> None:
        on = self.auto_vad_var.get()
        if self.ser_connected:
            self._send_serial_cmd(f"MIC_STREAM:{'ON' if on else 'OFF'}")
        self.log(f"Auto-VAD (MIC_STREAM): {'BẬT (cắt câu sau 0.85s im lặng)' if on else 'TẮT'}")

    def _on_wave_stream_toggle(self) -> None:
        on = self.wave_stream_var.get()
        if self.ser_connected:
            self._send_serial_cmd(f"MIC_WAVE:{'ON' if on else 'OFF'}")
        self.log(f"Sóng âm 20Hz (MIC_WAVE): {'BẬT' if on else 'TẮT (dùng TEL làm fallback)'}")

    def stop_mic_recording(self) -> None:
        if self.source_mode.get() == "PC_MIC":
            self.pc_rec_active = False
            self.pc_in_vad = False
            self.pc_rec_chunks.clear()
        if self.ser_connected:
            self._send_serial_cmd("MIC_STOP")
            self.auto_vad_var.set(False)
        self.btn_rec.configure(text="🎙 THU ÂM & CHUYỂN CHỮ", bg="#0284c7", fg=FG_MAIN)
        self.log("Đã dừng thu âm (MIC_STOP).")

    # --- Speaker MAX98357A & Diagnostics Command Handlers ---
    def _on_spk_sd_change(self) -> None:
        mode = self.spk_sd_var.get().strip().upper()
        if mode not in ("LOW", "HIGH", "FLOAT"):
            mode = "LOW"
        if self.ser_connected:
            self._send_serial_cmd(f"SPK_SD:{mode}")
        self.log(f"SPK_SD -> {mode}")

    def _on_spk_vol_change(self, _val: Any) -> None:
        if not self.ser_connected:
            return
        if self._vol_after_id is not None:
            self.root.after_cancel(self._vol_after_id)
        self._vol_after_id = self.root.after(
            120, lambda: self._send_serial_cmd(f"SPK_VOL:{int(self.spk_vol_var.get())}")
        )

    def _on_spk_rate_change(self) -> None:
        rate = self.spk_rate_var.get().strip()
        if rate in SPK_VALID_RATES and self.ser_connected:
            self._send_serial_cmd(f"SPK_RATE:{rate}")
        self.log(f"SPK_RATE -> {rate} Hz")

    def play_esp_tone(self) -> None:
        if not self.ser_connected:
            messagebox.showwarning("Chưa kết nối ESP32", "Hãy kết nối cổng COM ESP32-S3 trước!")
            return
        if self.spk_sd_var.get() == "LOW":
            messagebox.showwarning("Loa đang Tắt An Toàn (SD=LOW)", "Hãy chuyển SPK_SD sang HIGH hoặc FLOAT trước khi phát âm thanh!")
            return
        freq = max(50, min(8000, int(self.tone_freq_var.get())))
        dur = max(20, min(10000, int(self.tone_dur_var.get())))
        vol = max(0, min(100, int(self.spk_vol_var.get())))
        self._send_serial_cmd(f"SPK_TONE:{freq}:{dur}:{vol}")
        self.log(f"Phát tone ESP32: {freq}Hz · {dur}ms · Vol={vol}%")

    def stop_esp_speaker(self) -> None:
        self.spk_stream_stop.set()
        if self.ser_connected:
            self._send_serial_cmd("SPK_STOP")
        self.log("Đã gửi SPK_STOP dừng phát loa ESP32.")

    def swap_esp_spk_clk(self) -> None:
        if not self.ser_connected:
            messagebox.showwarning("Chưa kết nối ESP32", "Hãy kết nối cổng COM ESP32-S3 trước!")
            return
        self._send_serial_cmd("SPK_SWAP_CLK")

    def apply_tel_ms(self) -> None:
        ms = max(100, min(10000, int(self.tel_ms_var.get())))
        self.tel_ms_var.set(ms)
        if self.ser_connected:
            self._send_serial_cmd(f"TEL_MS:{ms}")

    def play_captured_to_esp_speaker(self) -> None:
        if not self.ser_connected:
            messagebox.showwarning("Chưa kết nối ESP32", "Hãy kết nối cổng COM ESP32-S3 trước!")
            return
        if self.spk_sd_var.get() == "LOW":
            messagebox.showwarning("Loa đang Tắt An Toàn (SD=LOW)", "Hãy chuyển SPK_SD sang HIGH hoặc FLOAT trước khi phát ra loa ESP32!")
            return
        if self.last_captured_pcm is None or self.last_captured_pcm.size == 0:
            messagebox.showinfo("Chưa có bản thu", "Hãy thu âm một đoạn trước khi phát ra loa ESP32!")
            return

        # Stop any active stream before starting a new one
        self.spk_stream_stop.set()
        if self.spk_stream_thread and self.spk_stream_thread.is_alive():
            self.spk_stream_thread.join(timeout=0.3)

        target_rate = int(self.spk_rate_var.get())
        audio = self.last_captured_pcm.astype(np.float32)
        if self.last_captured_sr != target_rate:
            n_target = max(1, int(len(audio) * target_rate / self.last_captured_sr))
            audio = resample(audio, n_target).astype(np.float32)

        pcm_i16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
        self.spk_stream_stop.clear()

        def _stream_worker() -> None:
            self.log(f"Đang phát {len(pcm_i16)} mẫu PCM ra loa MAX98357A ({target_rate} Hz)...")
            chunk_delay = (SPK_PCM_CHUNK_SAMPLES / float(target_rate)) * 0.85
            for offset in range(0, len(pcm_i16), SPK_PCM_CHUNK_SAMPLES):
                if self.spk_stream_stop.is_set() or not self.ser_connected:
                    break
                chunk = pcm_i16[offset : offset + SPK_PCM_CHUNK_SAMPLES]
                b64 = base64.b64encode(chunk.tobytes()).decode("ascii")
                if not self._send_serial_cmd(f"SPK_PCM:{b64}", silent=True):
                    break
                time.sleep(chunk_delay)
            self.log("Hoàn tất gửi luồng SPK_PCM ra loa ESP32.")

        self.spk_stream_thread = threading.Thread(target=_stream_worker, daemon=True)
        self.spk_stream_thread.start()

    # =========================================================================
    # PC MICROPHONE STREAMING & VAD
    # =========================================================================
    def _restart_pc_mic_if_active(self) -> None:
        if self.source_mode.get() == "PC_MIC":
            self.start_pc_mic()

    def start_pc_mic(self) -> None:
        self.stop_pc_mic()
        sel = self.pc_dev_var.get()
        dev_idx = None
        if sel.startswith("[") and "]" in sel:
            try:
                dev_idx = int(sel[1 : sel.index("]")])
            except Exception:
                dev_idx = None
        try:
            info = sd.query_devices(dev_idx, "input")
            self.pc_native_sr = int(info.get("default_samplerate", SAMPLE_RATE))
            in_ch = min(2, max(1, int(info.get("max_input_channels", 1))))
            block = int(self.pc_native_sr * 0.032)  # 32ms blocks
            self.pc_stream = sd.InputStream(
                samplerate=self.pc_native_sr,
                device=dev_idx,
                channels=in_ch,
                dtype="float32",
                blocksize=block,
                callback=self._pc_audio_callback,
            )
            self.pc_stream.start()
            self.pc_listening = True
            self.lbl_status_var.set(f"PC MIC ({self.pc_native_sr}Hz)")
            self.log(f"Đã mở Mic PC: {info.get('name')} @ {self.pc_native_sr}Hz ({in_ch} kênh)")
        except Exception as exc:
            self.log(f"Lỗi mở Mic PC: {exc}")

    def stop_pc_mic(self) -> None:
        self.pc_listening = False
        if self.pc_stream:
            try:
                self.pc_stream.stop()
                self.pc_stream.close()
            except Exception:
                pass
            self.pc_stream = None

    def _pc_audio_callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        if not self.pc_listening:
            return
        if indata.ndim > 1 and indata.shape[1] > 1:
            c0, c1 = indata[:, 0], indata[:, 1]
            mono = (c0 if float(np.sum(c0 * c0)) >= float(np.sum(c1 * c1)) else c1).copy()
        else:
            mono = indata[:, 0].copy()

        if self.pc_native_sr != self.SAMPLE_RATE:
            target_len = max(1, int(len(mono) * self.SAMPLE_RATE / self.pc_native_sr))
            mono16 = resample(mono, target_len).astype(np.float32)
        else:
            mono16 = mono.astype(np.float32)

        # Remove DC + scale software gain (default 3.0 * 2.0 matches previous 1.5 * 3.5 sensitivity)
        mono16 = mono16 - float(np.mean(mono16))
        gain = float(self.gain_var.get()) * 2.0
        ac = np.clip(mono16 * gain, -1.0, 1.0)

        rms = float(np.sqrt(np.mean(ac * ac))) * 100.0
        peak = float(np.max(np.abs(ac))) * 100.0
        dbfs, db_spl = compute_dbfs_and_spl(rms)
        thr = float(self.thr_var.get())
        vad = rms >= thr

        idx = np.linspace(0, len(ac) - 1, 64).astype(int)
        wave64 = [int(np.clip(ac[i] * 100.0, -100, 100)) for i in idx]

        pkt = {
            "rms": rms,
            "peak": peak,
            "dbfs": dbfs,
            "db": db_spl,
            "vad": vad,
            "fps": self.SAMPLE_RATE,
            "ch": "PC",
            "wave": wave64,
        }
        self.ui_queue.put(("mic", pkt))

        # Manual or Auto-VAD recording on PC Mic
        if self.pc_rec_active:
            self.pc_rec_chunks.append(ac.copy())
            total = sum(len(c) for c in self.pc_rec_chunks)
            if total >= self.pc_rec_target:
                self.pc_rec_active = False
                full = np.concatenate(self.pc_rec_chunks)[: self.pc_rec_target]
                self.pc_rec_chunks.clear()
                self.ui_queue.put(("pcm_done", (full, "PC_MANUAL_REC", self.SAMPLE_RATE)))
        elif self.auto_vad_var.get():
            if not self.pc_in_vad:
                self.pc_preroll.append(ac.copy())
                if vad:
                    self.pc_in_vad = True
                    self.pc_silence_samples = 0
                    self.pc_rec_chunks = list(self.pc_preroll)
                    self.pc_preroll.clear()
                    self.log("Phát hiện giọng nói trên Mic PC, đang thu câu nói...")
            else:
                self.pc_rec_chunks.append(ac.copy())
                if vad:
                    self.pc_silence_samples = 0
                else:
                    self.pc_silence_samples += len(ac)
                total = sum(len(c) for c in self.pc_rec_chunks)
                if self.pc_silence_samples >= int(self.SAMPLE_RATE * VAD_SILENCE_SEC) or total >= self.SAMPLE_RATE * 6:
                    self.pc_in_vad = False
                    full = np.concatenate(self.pc_rec_chunks)
                    self.pc_rec_chunks.clear()
                    if len(full) >= MIC_MIN_SAMPLES:
                        self.ui_queue.put(("pcm_done", (full, "PC_AUTO_VAD", self.SAMPLE_RATE)))

    # =========================================================================
    # ESP32 SERIAL READER & UNIFIED v2.0 PACKET PARSER
    # =========================================================================
    def _serial_loop(self) -> None:
        buf = bytearray()
        while self.ser_connected and self.ser and self.ser.is_open:
            try:
                n = self.ser.in_waiting
                data = self.ser.read(n if n > 0 else 1)
                if not data:
                    continue
                buf.extend(data)
                while b"\n" in buf:
                    idx = buf.index(b"\n")
                    raw_line = bytes(buf[:idx]).decode("utf-8", errors="ignore").strip()
                    del buf[: idx + 1]
                    if raw_line:
                        self._parse_serial_line(raw_line)
            except Exception as exc:
                self.log(f"Lỗi đọc Serial: {exc}")
                break
        if self.ser_connected:
            self.ui_queue.put(("serial_closed", None))

    def _parse_serial_line(self, line: str) -> None:
        # 1. Unified v2.0 20Hz Waveform: MIC_WAVE:{"rms":..,"peak":..,"vad":..,"wave":[64]}
        if line.startswith("MIC_WAVE:"):
            try:
                pkt = json.loads(line[9:])
                rms = float(pkt.get("rms", 0.0))
                peak = float(pkt.get("peak", 0.0))
                dbfs, db_spl = compute_dbfs_and_spl(rms)
                self._last_mic_wave_ts = time.monotonic()
                self.ui_queue.put(("mic", {
                    "rms": rms,
                    "peak": peak,
                    "dbfs": dbfs,
                    "db": db_spl,
                    "vad": bool(pkt.get("vad", False)),
                    "fps": SAMPLE_RATE,
                    "ch": self.mic_chan_var.get(),
                    "wave": pkt.get("wave", []),
                }))
            except Exception:
                pass
            return

        # 2. Unified v2.0 44-field Telemetry: TEL:{...}
        if line.startswith("TEL:"):
            try:
                tel = json.loads(line[4:])
                self.ui_queue.put(("tel", tel))
            except Exception:
                pass
            return

        # 3. Lossless Utterance PCM Transfer: PCM_START / PCM_B64 / PCM_END
        if line.startswith("PCM_START:"):
            try:
                meta = json.loads(line[10:])
                self.esp_pcm_chunks.clear()
                self.esp_pcm_reason = str(meta.get("reason", "ESP32_REC"))
                self.esp_pcm_sr = int(meta.get("sr", SAMPLE_RATE))
                self.esp_pcm_expected_samples = int(meta.get("samples", 0))
                self.esp_pcm_receiving = True
                self.log(
                    f"Đang nhận PCM Lossless ({self.esp_pcm_expected_samples} mẫu @ {self.esp_pcm_sr}Hz · {self.esp_pcm_reason})..."
                )
            except Exception:
                pass
            return

        if line.startswith("PCM_B64:"):
            if not self.esp_pcm_receiving:
                return
            parts = line.split(":", 2)
            if len(parts) == 3:
                try:
                    self.esp_pcm_chunks.append(base64.b64decode(parts[2]))
                except Exception:
                    pass
            return

        if line.startswith("PCM_END:"):
            if not self.esp_pcm_receiving:
                return
            self.esp_pcm_receiving = False
            try:
                end_meta = json.loads(line[8:])
                end_samples = int(end_meta.get("samples", self.esp_pcm_expected_samples))
            except Exception:
                end_samples = self.esp_pcm_expected_samples
            raw_bytes = b"".join(self.esp_pcm_chunks)
            self.esp_pcm_chunks.clear()
            pcm16 = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            if end_samples > 0 and len(pcm16) != end_samples:
                self.log(f"Cảnh báo PCM_END: nhận {len(pcm16)}/{end_samples} mẫu.")
            self.ui_queue.put(("pcm_done", (pcm16, self.esp_pcm_reason, self.esp_pcm_sr)))
            return

        # 4. Raw Audio Stream (AUD:<b64>) — parsed silently if enabled externally
        if line.startswith("AUD:"):
            try:
                raw_bytes = base64.b64decode(line[4:])
                if len(raw_bytes) >= 4:
                    samples = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                    rms = float(np.sqrt(np.mean(samples * samples))) * 100.0
                    peak = float(np.max(np.abs(samples))) * 100.0
                    dbfs, db_spl = compute_dbfs_and_spl(rms)
                    idx = np.linspace(0, len(samples) - 1, 64).astype(int)
                    wave64 = [int(np.clip(samples[i] * 100.0, -100, 100)) for i in idx]
                    self.ui_queue.put(("mic", {
                        "rms": rms,
                        "peak": peak,
                        "dbfs": dbfs,
                        "db": db_spl,
                        "vad": rms >= float(self.thr_var.get()),
                        "fps": SAMPLE_RATE,
                        "ch": self.mic_chan_var.get(),
                        "wave": wave64,
                    }))
            except Exception:
                pass
            return

        # 5. Unified v2.0 Command Acknowledgements: ACK:{...}
        if line.startswith("ACK:"):
            try:
                ack = json.loads(line[4:])
                self.ui_queue.put(("ack", ack))
            except Exception:
                self.log(line)
            return

        # 6. Events: EVT:{...}
        if line.startswith("EVT:"):
            try:
                ev = json.loads(line[4:])
                self.ui_queue.put(("evt", ev))
            except Exception:
                self.log(line)
            return

        # 7. Legacy compatibility: MIC:{...} and testSTM32 {"type":"mic",...}
        if line.startswith("MIC:"):
            try:
                pkt = json.loads(line[4:])
                self.ui_queue.put(("mic", pkt))
            except Exception:
                pass
            return

        if line.startswith("{") and '"type":"mic"' in line:
            try:
                pkt = json.loads(line)
                w8 = pkt.get("wave", [0] * 8)
                w64 = [int(w8[i * len(w8) // 64]) for i in range(64)] if w8 else [0] * 64
                pkt["wave"] = w64
                pkt["fps"] = SAMPLE_RATE
                pkt["ch"] = "L"
                self.ui_queue.put(("mic", pkt))
            except Exception:
                pass

    # =========================================================================
    # RECORDING, WAV PLAYBACK & PYTHON SPEECH-TO-TEXT
    # =========================================================================
    def trigger_manual_record(self) -> None:
        sec = clamp_rec_seconds(float(self.rec_sec_var.get()), self.mic_buf_samples, self.SAMPLE_RATE)
        self.rec_sec_var.set(round(sec, 1))
        if self.source_mode.get() == "ESP32_SERIAL":
            if not self.ser_connected:
                messagebox.showwarning("Chưa kết nối ESP32", "Hãy kết nối cổng COM của ESP32-S3 hoặc chuyển sang chế độ Mic Máy Tính!")
                return
            self.btn_rec.configure(text=f"⏳ THU {sec:.1f}s TRÊN ESP32...", bg=ACCENT_AMBER, fg="#052e16")
            self.log(f"Gửi lệnh MIC_REC:{sec:.1f} xuống ESP32-S3 — Hãy nói vào Micro INMP441 ngay!")
            self._send_serial_cmd(f"MIC_REC:{sec:.1f}")
        else:
            if not self.pc_listening:
                self.start_pc_mic()
            self.pc_rec_chunks.clear()
            self.pc_rec_target = int(sec * self.SAMPLE_RATE)
            self.pc_rec_active = True
            self.btn_rec.configure(text=f"⏳ THU {sec:.1f}s TỪ MIC PC...", bg=ACCENT_AMBER, fg="#052e16")
            self.log(f"Đang thu {sec:.1f} giây từ Mic PC — Hãy nói ngay!")

    def _handle_captured_audio(self, samples_f32: np.ndarray, reason: str, sr: int = SAMPLE_RATE) -> None:
        self.btn_rec.configure(text="🎙 THU ÂM & CHUYỂN CHỮ", bg="#0284c7", fg=FG_MAIN)
        if samples_f32.size < 800:
            self.log("Đoạn âm thu quá ngắn, bỏ qua.")
            return

        clean = samples_f32 - float(np.mean(samples_f32))
        raw_peak = float(np.max(np.abs(clean)))
        raw_rms = float(np.sqrt(np.mean(clean * clean)))
        dur_sec = len(clean) / float(max(1, sr))

        if raw_peak > 0.0002:
            boost = min(25.0, 0.85 / raw_peak)
            norm_audio = np.clip(clean * boost, -1.0, 1.0)
        else:
            boost = 1.0
            norm_audio = clean

        self.last_captured_pcm = norm_audio
        self.last_captured_sr = sr
        wav_path = REC_DIR / "last_capture.wav"
        sf.write(str(wav_path), norm_audio, sr, subtype="PCM_16")
        self.last_wav_path = wav_path

        self.lbl_cap_title.set(
            f"3. SÓNG ĐOẠN VỪA THU ({dur_sec:.2f}s · {len(clean)} mẫu @ {sr}Hz · Peak={raw_peak*100:.1f}% · Boost={boost:.1f}x · {reason})"
        )
        self._draw_captured_waveform(norm_audio)
        self.log(f"Đã lưu {wav_path.name} ({dur_sec:.2f}s, RMS={raw_rms*100:.1f}%, Peak={raw_peak*100:.1f}%). Đang chạy Python STT...")

        if self.auto_play_var.get():
            self.play_last_capture()

        threading.Thread(target=self._run_stt_worker, args=(norm_audio, dur_sec, reason, sr), daemon=True).start()

    def play_last_capture(self) -> None:
        if self.last_captured_pcm is None or self.last_captured_pcm.size == 0:
            messagebox.showinfo("Chưa có bản thu", "Hãy bấm thu âm một đoạn trước khi nghe lại!")
            return
        try:
            sd.stop()
            sd.play(self.last_captured_pcm, self.last_captured_sr)
            self.log("Đang phát lại đoạn vừa thu ra Loa Máy Tính...")
        except Exception as exc:
            self.log(f"Lỗi phát loa PC: {exc}")

    def open_wav_folder(self) -> None:
        os.startfile(str(REC_DIR))

    def _run_stt_worker(self, audio_f32: np.ndarray, dur_sec: float, reason: str, sr: int = SAMPLE_RATE) -> None:
        mode = self.stt_engine_var.get()
        lines = [f"⏱ Đoạn thu: {dur_sec:.2f} giây ({reason}) — Lưu tại: recordings/last_capture.wav"]

        if mode in ("both", "google_sr"):
            t0 = time.perf_counter()
            txt_g, err_g = self._stt_google(audio_f32, sr)
            dt_g = (time.perf_counter() - t0) * 1000.0
            if txt_g:
                lines.append(f"✅ [Google Speech (vi-VN) · {dt_g:.0f}ms]:\n   👉 \"{txt_g}\"")
                self.log(f"[STT Google · {dt_g:.0f}ms] => {txt_g}")
            else:
                lines.append(f"⚠️ [Google Speech · {dt_g:.0f}ms]: Không nhận ra chữ ({err_g})")
                self.log(f"[STT Google] Không nhận ra chữ ({err_g})")

        if mode in ("both", "faster_whisper"):
            t0 = time.perf_counter()
            txt_w, err_w = self._stt_whisper(audio_f32, sr)
            dt_w = (time.perf_counter() - t0) * 1000.0
            if txt_w:
                lines.append(f"✅ [Faster-Whisper Offline · {dt_w:.0f}ms]:\n   👉 \"{txt_w}\"")
                self.log(f"[STT Whisper · {dt_w:.0f}ms] => {txt_w}")
            else:
                lines.append(f"⚠️ [Faster-Whisper · {dt_w:.0f}ms]: Không nhận ra chữ ({err_w})")

        self.ui_queue.put(("stt_text", "\n\n".join(lines)))

    def _stt_google(self, audio_f32: np.ndarray, sr: int = SAMPLE_RATE) -> tuple[str, str]:
        if sr_lib is None:
            return "", "Chưa cài SpeechRecognition"
        try:
            buf = io.BytesIO()
            sf.write(buf, audio_f32, sr, format="WAV", subtype="PCM_16")
            buf.seek(0)
            rec = sr_lib.Recognizer()
            with sr_lib.AudioFile(buf) as src:
                adata = rec.record(src)
            txt = rec.recognize_google(adata, language="vi-VN").strip()
            return txt, ""
        except sr_lib.UnknownValueError:
            return "", "Âm thanh không rõ lời hoặc quá nhỏ"
        except Exception as exc:
            return "", str(exc)

    def _stt_whisper(self, audio_f32: np.ndarray, sr: int = SAMPLE_RATE) -> tuple[str, str]:
        if WhisperModel is None:
            return "", "Chưa cài faster-whisper"
        try:
            if sr != SAMPLE_RATE:
                n_target = max(1, int(len(audio_f32) * SAMPLE_RATE / sr))
                audio_16k = resample(audio_f32, n_target).astype(np.float32)
            else:
                audio_16k = audio_f32
            with self.whisper_lock:
                if self.whisper_model is None:
                    WHISPER_DIR.mkdir(parents=True, exist_ok=True)
                    self.whisper_model = WhisperModel("base", device="cpu", compute_type="int8", download_root=str(WHISPER_DIR))
            segs, _ = self.whisper_model.transcribe(
                audio_16k,
                language="vi",
                beam_size=2,
                vad_filter=False,
                initial_prompt="Xin chào cây ơi, tưới nước đi, dừng lại, nhiệt độ, độ ẩm đất, báo cáo.",
            )
            txt = " ".join(s.text.strip() for s in segs).strip()
            return txt, ""
        except Exception as exc:
            return "", str(exc)

    # =========================================================================
    # UI QUEUE HANDLERS (TELEMETRY / ACK / EVT / METERS)
    # =========================================================================
    def _refresh_vad_banner(self, vad: bool, db: float) -> None:
        self._last_vad = vad
        self._last_db = db
        if self._last_err_mask & 0x0040:
            self.lbl_vad_var.set("⚠ LỖI KHỞI TẠO MICRO INMP441 (ERR_MIC_FAULT)")
            self.lbl_vad_box.configure(bg="#7f1d1d", fg="#fca5a5")
        elif self._spk_busy:
            self.lbl_vad_var.set("🔇 LOA ĐANG PHÁT — ANTI-ECHO TẠM DỪNG AUTO-VAD (400ms)")
            self.lbl_vad_box.configure(bg="#78350f", fg="#fde68a")
        elif vad:
            self.lbl_vad_var.set(f"🎤 PHÁT HIỆN GIỌNG NÓI ({db:.0f} dB)")
            self.lbl_vad_box.configure(bg="#14532d", fg="#4ade80")
        else:
            self.lbl_vad_var.set("IM LẶNG (CHỜ TIẾNG NÓI)")
            self.lbl_vad_box.configure(bg=BG_ELEV, fg=FG_DIM)

    def _apply_mic_metrics(self, payload: dict[str, Any]) -> None:
        rms = float(payload.get("rms", 0.0))
        peak = float(payload.get("peak", 0.0))
        dbfs = float(payload.get("dbfs", -90.0))
        db = float(payload.get("db", 30.0))
        vad = bool(payload.get("vad", False))
        fps = int(payload.get("fps", SAMPLE_RATE))
        ch = str(payload.get("ch", self.mic_chan_var.get()))
        wave = payload.get("wave")
        if isinstance(wave, list) and len(wave) > 0:
            self.live_wave = wave

        self.rms_history.append(rms)
        self.peak_history.append(peak)
        self.lbl_rms_var.set(f"{rms:5.1f} %")
        self.lbl_peak_var.set(f"{peak:5.1f} %")
        self.lbl_dbfs_var.set(f"{dbfs:5.1f} dBFS")
        self.lbl_db_var.set(f"{db:4.1f} dB")

        if self.source_mode.get() == "PC_MIC":
            self.lbl_fps_var.set(f"{fps} Hz · Kênh: {ch} · Mic Máy Tính")

        self._refresh_vad_banner(vad, db)

    def _apply_tel_packet(self, tel: dict[str, Any]) -> bool:
        err_mask = int(tel.get("err_codes", 0))
        self._last_err_mask = err_mask
        err_names = decode_err_codes(err_mask)
        if err_names:
            self.lbl_diag_err_var.set(f"err_codes: 0x{err_mask:04X} ({', '.join(err_names)})")
            self.lbl_diag_err.configure(fg=ACCENT_RED)
        else:
            self.lbl_diag_err_var.set(f"err_codes: 0x{err_mask:04X} (OK · I2C={'true' if tel.get('i2c_ok', True) else 'false'})")
            self.lbl_diag_err.configure(fg=ACCENT_GREEN)

        rec_state = int(tel.get("mic_rec_state", 0))
        rec_label = MIC_REC_STATE_LABELS.get(rec_state, str(rec_state))
        mic_stream = bool(tel.get("mic_stream", False))
        spk_sd = str(tel.get("spk_sd", self.spk_sd_var.get()))
        spk_vol = int(tel.get("spk_vol", self.spk_vol_var.get()))
        spk_busy = bool(tel.get("spk_busy", False))
        self._spk_busy = spk_busy

        self.lbl_diag_spk_var.set(
            f"Loa MAX98357A: SD={spk_sd} · Vol={spk_vol}% · Busy={str(spk_busy).lower()}"
        )
        max_sec = self.mic_buf_samples / float(SAMPLE_RATE)
        self.lbl_fps_var.set(
            f"{SAMPLE_RATE} Hz · Kênh: {self.mic_chan_var.get()} · RecBuf: {max_sec:.1f}s · State: {rec_label} · Stream: {'ON' if mic_stream else 'OFF'}"
        )

        # If MIC_WAVE is disabled or silent > 1.0s, feed TEL's mic_rms/peak/dbfs/vad into KPI meters
        wave_stale = (time.monotonic() - self._last_mic_wave_ts) > 1.0
        if not self.wave_stream_var.get() or wave_stale:
            mic_rms = float(tel.get("mic_rms", 0.0))
            mic_peak = float(tel.get("mic_peak", 0.0))
            mic_dbfs = float(tel.get("mic_dbfs", -90.0))
            _, db_spl = compute_dbfs_and_spl(mic_rms)
            self._apply_mic_metrics({
                "rms": mic_rms,
                "peak": mic_peak,
                "dbfs": mic_dbfs,
                "db": db_spl,
                "vad": bool(tel.get("mic_vad", False)),
                "fps": SAMPLE_RATE,
                "ch": self.mic_chan_var.get(),
                "wave": self.live_wave,
            })
            return True
        self._refresh_vad_banner(self._last_vad, self._last_db)
        return False

    def _apply_ack_packet(self, ack: dict[str, Any]) -> None:
        cmd = str(ack.get("cmd", ""))
        if cmd == "PING":
            fw = str(ack.get("fw", FW_EXPECTED))
            self.fw_version = fw
            port = self.com_var.get().strip()
            self.lbl_status_var.set(f"{fw} · {port}" if port else fw)
            self.lbl_diag_fw_var.set(f"FW: {fw} · PING ok={ack.get('ok', True)}")
            self.log(f"[ACK PING] fw={fw}")
        elif cmd == "INFO":
            fw = str(ack.get("fw", self.fw_version))
            self.fw_version = fw
            heap_free = ack.get("heap_free", "--")
            psram_free = ack.get("psram_free", "--")
            buf_samples = int(ack.get("mic_buf_samples", MIC_PSRAM_MAX))
            tel_ms = int(ack.get("tel_ms", DEFAULT_TEL_MS))
            self.mic_buf_samples = max(MIC_MIN_SAMPLES, buf_samples)
            self.max_rec_sec = round(self.mic_buf_samples / float(SAMPLE_RATE), 1)
            self.spn_rec_sec.configure(to=self.max_rec_sec)
            clamped = clamp_rec_seconds(float(self.rec_sec_var.get()), self.mic_buf_samples, SAMPLE_RATE)
            self.rec_sec_var.set(round(clamped, 1))
            self.tel_ms_var.set(tel_ms)

            port = self.com_var.get().strip()
            self.lbl_status_var.set(f"{fw} · {port}" if port else fw)
            self.lbl_diag_fw_var.set(f"FW: {fw} · TEL_MS={tel_ms}ms")
            self.lbl_diag_mem_var.set(
                f"Heap={heap_free}B · PSRAM={psram_free}B · MicBuf={self.mic_buf_samples} ({self.max_rec_sec:.1f}s)"
            )
            pins = ack.get("pins", {})
            if isinstance(pins, dict) and pins:
                self.lbl_diag_pins_var.set(
                    f"Pins: MIC={pins.get('mic', [4, 5, 6])} · SPK={pins.get('spk', [15, 16, 17, 18])} · I2C0={pins.get('i2c0', [11, 12])}"
                )
            hw = ack.get("hw", {})
            if isinstance(hw, dict) and "spk_sd" in hw:
                self.spk_sd_var.set(str(hw["spk_sd"]))
            self.log(f"[ACK INFO] fw={fw}, mic_buf={self.mic_buf_samples} mẫu ({self.max_rec_sec:.1f}s), tel_ms={tel_ms}ms")
        elif cmd == "I2C_SCAN":
            b0 = ack.get("bus0", [])
            b1 = ack.get("bus1", [])
            self.log(f"[I2C_SCAN] Bus0(11/12)={b0} | Bus1(1/2)={b1}")
        elif cmd == "MIC_REC" and not ack.get("ok", True):
            self.btn_rec.configure(text="🎙 THU ÂM & CHUYỂN CHỮ", bg="#0284c7", fg=FG_MAIN)
            self.log(f"[ACK MIC_REC LỖI] {ack}")
        else:
            self.log(f"[ACK {cmd}] {json.dumps(ack, ensure_ascii=False)}")

    def _apply_evt_packet(self, ev: dict[str, Any]) -> None:
        name = str(ev.get("event", ""))
        detail = str(ev.get("detail", ""))
        self.log(f"[ESP32 EVT] {name}: {detail}")
        if name == "VAD_START":
            self.lbl_vad_var.set("🎤 VAD_START — ĐANG THU CÂU NÓI...")
            self.lbl_vad_box.configure(bg="#14532d", fg="#4ade80")
        elif name == "REC_START":
            self.lbl_vad_var.set("🔴 REC_START — ĐANG THU ÂM CỐ ĐỊNH...")
            self.lbl_vad_box.configure(bg="#78350f", fg="#fde68a")

    def _schedule_ui_tick(self) -> None:
        dirty_charts = False
        while True:
            try:
                kind, payload = self.ui_queue.get_nowait()
            except queue.Empty:
                break

            if kind == "mic":
                self._apply_mic_metrics(payload)
                dirty_charts = True

            elif kind == "tel":
                if self._apply_tel_packet(payload):
                    dirty_charts = True

            elif kind == "ack":
                self._apply_ack_packet(payload)

            elif kind == "evt":
                self._apply_evt_packet(payload)

            elif kind == "pcm_done":
                samples, reason, sr = payload
                self._handle_captured_audio(samples, reason, sr)

            elif kind == "stt_text":
                self.txt_result.delete("1.0", tk.END)
                self.txt_result.insert("1.0", str(payload))

            elif kind == "log":
                self.txt_log.insert(tk.END, str(payload) + "\n")
                self.txt_log.see(tk.END)

            elif kind == "serial_closed":
                self.disconnect_serial()

        if dirty_charts:
            self._draw_live_oscilloscope()
            self._draw_history_chart()

        self.root.after(35, self._schedule_ui_tick)

    # =========================================================================
    # WAVEFORM RENDERING
    # =========================================================================
    def _draw_live_oscilloscope(self) -> None:
        cv = self.cv_wave
        cv.delete("all")
        w = max(100, cv.winfo_width())
        h = max(60, cv.winfo_height())
        mid = h / 2.0

        cv.create_line(0, mid, w, mid, fill=BG_ELEV, dash=(3, 3))
        cv.create_line(0, h * 0.25, w, h * 0.25, fill=BG_CARD)
        cv.create_line(0, h * 0.75, w, h * 0.75, fill=BG_CARD)

        pts = []
        n = len(self.live_wave)
        for i, val in enumerate(self.live_wave):
            x = (i / max(1, n - 1)) * (w - 16) + 8
            y = mid - (val / 100.0) * (mid - 10)
            pts.extend([x, y])

        if len(pts) >= 4:
            cv.create_line(*pts, fill=ACCENT_CYAN, width=2, smooth=True)

    def _draw_history_chart(self) -> None:
        cv = self.cv_hist
        cv.delete("all")
        w = max(100, cv.winfo_width())
        h = max(60, cv.winfo_height())

        thr = float(self.thr_var.get())
        y_thr = h - (thr / 100.0) * (h - 16) - 8
        cv.create_line(0, y_thr, w, y_thr, fill=ACCENT_RED, dash=(4, 4), width=1)
        cv.create_text(w - 8, max(10, y_thr - 8), text=f"VAD {thr:.1f}%", fill=ACCENT_RED, anchor="e", font=("Consolas", 8))

        n = len(self.rms_history)
        if n < 2:
            return
        pts_rms = []
        pts_peak = []
        for i, (r, p) in enumerate(zip(self.rms_history, self.peak_history)):
            x = (i / (n - 1)) * (w - 16) + 8
            yr = h - (min(100.0, r) / 100.0) * (h - 16) - 8
            yp = h - (min(100.0, p) / 100.0) * (h - 16) - 8
            pts_rms.extend([x, yr])
            pts_peak.extend([x, yp])

        cv.create_line(*pts_peak, fill=ACCENT_AMBER, width=1.5)
        cv.create_line(*pts_rms, fill=ACCENT_GREEN, width=2)

    def _draw_captured_waveform(self, pcm: np.ndarray) -> None:
        cv = self.cv_cap
        cv.delete("all")
        w = max(100, cv.winfo_width())
        h = max(60, cv.winfo_height())
        mid = h / 2.0
        cv.create_line(0, mid, w, mid, fill=BG_ELEV)

        bins = min(320, max(60, w - 20))
        step = max(1, len(pcm) // bins)
        for i in range(bins):
            seg = pcm[i * step : (i + 1) * step]
            if seg.size == 0:
                continue
            pk = float(np.max(np.abs(seg)))
            x = 10 + (i / max(1, bins - 1)) * (w - 20)
            dy = pk * (mid - 8)
            cv.create_line(x, mid - dy, x, mid + dy, fill=ACCENT_PURPLE, width=2)


def main() -> None:
    root = tk.Tk()
    app = MicroSttTesterApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

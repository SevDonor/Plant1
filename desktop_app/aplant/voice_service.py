"""Background STT, TTS & SFX service migrated from prototype/backend."""

from __future__ import annotations

import asyncio
import base64
import io
import os
import queue
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal

from .models import APP_ROOT, AppSettings

PROTOTYPE_DIR = APP_ROOT.parent / "prototype"
PROTOTYPE_SITE_PACKAGES = PROTOTYPE_DIR / ".venv" / "Lib" / "site-packages"
SOUNDS_DIR = PROTOTYPE_DIR / "sounds"
PIPER_MODEL_PATH = PROTOTYPE_DIR / "models" / "piper" / "vi_VN-vais1000-medium.onnx"
WHISPER_DIR = PROTOTYPE_DIR / "models" / "whisper"

_DEPS_LOCK = threading.Lock()
_DEPS_LOADED = False
_DEPS_ERR = ""
np: Any = None
sd: Any = None
sf: Any = None
av: Any = None
edge_tts: Any = None
pyttsx3: Any = None
sr_lib: Any = None
WhisperModel: Any = None
PiperVoice: Any = None


def _ensure_audio_deps_path() -> None:
    if PROTOTYPE_SITE_PACKAGES.exists():
        sp = str(PROTOTYPE_SITE_PACKAGES)
        if sp not in sys.path:
            sys.path.append(sp)


def _load_audio_deps() -> bool:
    global _DEPS_LOADED, _DEPS_ERR
    global np, sd, sf, av, edge_tts, pyttsx3, sr_lib, WhisperModel, PiperVoice
    with _DEPS_LOCK:
        if _DEPS_LOADED:
            return np is not None and sd is not None and sf is not None
        _DEPS_LOADED = True
        _ensure_audio_deps_path()
        try:
            import numpy as _np
            import sounddevice as _sd
            import soundfile as _sf

            np, sd, sf = _np, _sd, _sf
        except Exception as exc:
            _DEPS_ERR = str(exc)
            return False

        for mod_name, target in (
            ("av", "av"),
            ("edge_tts", "edge_tts"),
            ("pyttsx3", "pyttsx3"),
            ("speech_recognition", "sr_lib"),
        ):
            try:
                globals()[target] = __import__(mod_name)
            except Exception:
                globals()[target] = None

        try:
            from faster_whisper import WhisperModel as _WM

            WhisperModel = _WM
        except Exception:
            WhisperModel = None

        try:
            from piper import PiperVoice as _PV

            PiperVoice = _PV
        except Exception:
            PiperVoice = None

        return True


def _clean_speech_text(text: str) -> str:
    s = re.sub(r"\[(?:CMD|EMO):[A-Z0-9_|]+\]", "", text)
    s = re.sub(r"[`*_#>~]", "", s)
    return " ".join(s.strip().split())


def decode_audio_bytes(data: bytes, fmt: str = "mp3") -> Tuple[Any, int]:
    """Decode MP3/WAV bytes into (mono float32 numpy array, sample_rate)."""
    if not _load_audio_deps():
        raise RuntimeError(f"Thiếu thư viện âm thanh: {_DEPS_ERR}")

    fmt_l = fmt.lower().strip()
    if fmt_l == "wav":
        arr, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=False)
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        return np.asarray(arr, dtype=np.float32), int(sr)

    if av is None:
        raise RuntimeError("Thiếu PyAV (av) để giải mã MP3")
    container = av.open(io.BytesIO(data), format=fmt_l)
    stream = next((s for s in container.streams if s.type == "audio"), None)
    if stream is None:
        container.close()
        raise RuntimeError("Không tìm thấy luồng audio trong dữ liệu")

    resampler = av.AudioResampler(format="flt", layout="mono", rate=24000)
    chunks: List[Any] = []
    for frame in container.decode(stream):
        out_frames = resampler.resample(frame)
        if not isinstance(out_frames, list):
            out_frames = [out_frames]
        for of in out_frames:
            chunks.append(of.to_ndarray().reshape(-1).astype(np.float32))
    for of in resampler.resample(None):
        chunks.append(of.to_ndarray().reshape(-1).astype(np.float32))
    container.close()

    if not chunks:
        return np.zeros(0, dtype=np.float32), 24000
    return np.concatenate(chunks), 24000


class _DesktopAudioPlayer:
    """Thread-safe queued PC speaker player with 20Hz lip-sync and 200ms echo guard."""

    def __init__(self, on_lip_sync: Any, on_state: Any) -> None:
        self._queue: queue.Queue[Tuple[Any, int]] = queue.Queue()
        self._stop_event = threading.Event()
        self._shutdown = False
        self._speaking = False
        self._last_spoke_ts = 0.0
        self.volume = 0.75
        self.muted = False
        self._on_lip_sync = on_lip_sync
        self._on_state = on_state
        self._worker = threading.Thread(target=self._run, name="DesktopAudioPlayer", daemon=True)
        self._worker.start()

    @property
    def is_speaking(self) -> bool:
        if self._speaking:
            return True
        return (time.monotonic() - self._last_spoke_ts) < 0.20

    @property
    def active_now(self) -> bool:
        return self._speaking

    def enqueue(self, samples: Any, sample_rate: int) -> None:
        if samples is None or getattr(samples, "size", 0) == 0:
            return
        self._stop_event.clear()
        self._queue.put((np.asarray(samples, dtype=np.float32), int(sample_rate)))

    def stop_now(self) -> None:
        self._stop_event.set()
        while True:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break
        self._emit_lip(0)

    def _emit_lip(self, level: int) -> None:
        if self._on_lip_sync:
            try:
                self._on_lip_sync(level)
            except Exception:
                pass

    def _emit_state(self, speaking: bool) -> None:
        if self._on_state:
            try:
                self._on_state(speaking)
            except Exception:
                pass

    def _run(self) -> None:
        while not self._shutdown:
            try:
                samples, sr = self._queue.get(timeout=0.1)
            except queue.Empty:
                if self._speaking:
                    self._speaking = False
                    self._last_spoke_ts = time.monotonic()
                    self._emit_lip(0)
                    self._emit_state(False)
                continue

            if self._stop_event.is_set() or not _load_audio_deps():
                self._queue.task_done()
                continue

            if not self._speaking:
                self._speaking = True
                self._emit_state(True)

            chunk_len = max(1, int(sr * 0.05))  # 50ms -> 20Hz lip-sync
            try:
                with sd.OutputStream(samplerate=sr, channels=1, dtype="float32") as stream:
                    idx = 0
                    total = len(samples)
                    while idx < total and not self._stop_event.is_set():
                        end = min(idx + chunk_len, total)
                        gain = 0.0 if self.muted else max(0.0, min(1.0, self.volume))
                        block = np.clip(samples[idx:end] * gain, -1.0, 1.0)
                        rms = float(np.sqrt(np.mean(block * block))) if block.size else 0.0
                        level = int(min(100, max(0, rms * 320.0)))
                        self._emit_lip(level)
                        stream.write(block.reshape(-1, 1))
                        idx = end
            except Exception as exc:
                print(f"[VoicePlayer] playback error: {exc}")
            finally:
                self._last_spoke_ts = time.monotonic()
                self._queue.task_done()
                if self._queue.empty() or self._stop_event.is_set():
                    self._speaking = False
                    self._emit_lip(0)
                    self._emit_state(False)

    def shutdown(self) -> None:
        self._shutdown = True
        self.stop_now()


class _Esp32AudioPlayer:
    """Thread-safe queued ESP32-S3 MAX98357A PCM streamer via SPK_PCM:<base64>."""

    TARGET_SR = 16000
    CHUNK_SAMPLES = 512  # 1024B raw -> 1368B Base64 (~32ms @ 16kHz)

    def __init__(self, on_lip_sync: Any, on_state: Any) -> None:
        self._queue: queue.Queue[Tuple[Any, int, bool]] = queue.Queue()
        self._stop_event = threading.Event()
        self._shutdown = False
        self._speaking = False
        self._last_spoke_ts = 0.0
        self.volume = 75
        self.prebuf_ms = 200
        self.muted = False
        self._send_fn: Any = None
        self._on_lip_sync = on_lip_sync
        self._on_state = on_state
        self._worker = threading.Thread(target=self._run, name="Esp32AudioPlayer", daemon=True)
        self._worker.start()

    def set_sender(self, send_fn: Any) -> None:
        self._send_fn = send_fn

    @property
    def is_speaking(self) -> bool:
        if self._speaking:
            return True
        return (time.monotonic() - self._last_spoke_ts) < 0.30

    @property
    def active_now(self) -> bool:
        return self._speaking

    def enqueue(self, samples: Any, sample_rate: int, emit_lip: bool = True) -> None:
        if samples is None or getattr(samples, "size", 0) == 0:
            return
        self._stop_event.clear()
        self._queue.put((np.asarray(samples, dtype=np.float32), int(sample_rate), bool(emit_lip)))

    def stop_now(self) -> None:
        self._stop_event.set()
        while True:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break
        if self._send_fn:
            try:
                self._send_fn("SPK_STOP")
            except Exception:
                pass
        self._emit_lip(0)

    def _emit_lip(self, level: int) -> None:
        if self._on_lip_sync:
            try:
                self._on_lip_sync(level)
            except Exception:
                pass

    def _emit_state(self, speaking: bool) -> None:
        if self._on_state:
            try:
                self._on_state(speaking)
            except Exception:
                pass

    @staticmethod
    def _resample_to_pcm16(samples: Any, src_sr: int, dst_sr: int) -> Any:
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return np.zeros(0, dtype=np.int16)
        if src_sr != dst_sr and src_sr > 0:
            n_out = max(1, int(round(arr.size * float(dst_sr) / float(src_sr))))
            x_old = np.linspace(0.0, 1.0, arr.size, endpoint=False)
            x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
            arr = np.interp(x_new, x_old, arr).astype(np.float32)
        return np.clip(arr * 32767.0, -32768.0, 32767.0).astype("<i2")

    def _run(self) -> None:
        while not self._shutdown:
            try:
                samples, sr, emit_lip = self._queue.get(timeout=0.1)
            except queue.Empty:
                if self._speaking:
                    self._speaking = False
                    self._last_spoke_ts = time.monotonic()
                    self._emit_lip(0)
                    self._emit_state(False)
                continue

            if self._stop_event.is_set() or self._send_fn is None or self.muted or not _load_audio_deps():
                self._queue.task_done()
                continue

            if not self._speaking:
                self._speaking = True
                self._emit_state(True)

            try:
                pcm16 = self._resample_to_pcm16(samples, sr, self.TARGET_SR)
                if pcm16.size == 0:
                    continue
                self._send_fn(f"SPK_RATE:{self.TARGET_SR}")
                self._send_fn(f"SPK_VOL:{max(0, min(100, int(self.volume)))}")
                self._send_fn(f"SPK_BUF_MS:{max(50, min(500, int(self.prebuf_ms)))}")
                self._send_fn("SPK_SD:HIGH")
                time.sleep(0.03)

                chunk_sec = self.CHUNK_SAMPLES / float(self.TARGET_SR)
                prebuf_chunks = max(2, int(round((self.prebuf_ms / 1000.0) / chunk_sec)))
                total = int(pcm16.size)
                t0 = time.monotonic()
                chunk_idx = 0

                for off in range(0, total, self.CHUNK_SAMPLES):
                    if self._stop_event.is_set():
                        break
                    part = pcm16[off : off + self.CHUNK_SAMPLES]
                    b64 = base64.b64encode(part.tobytes()).decode("ascii")
                    if not self._send_fn("SPK_PCM:" + b64):
                        break
                    if emit_lip:
                        norm = part.astype(np.float32) / 32768.0
                        rms = float(np.sqrt(np.mean(norm * norm))) if norm.size else 0.0
                        self._emit_lip(int(min(100, max(0, rms * 320.0))))
                    chunk_idx += 1
                    # Burst initial pre-buffer, then pace slightly faster than real-time
                    if chunk_idx > prebuf_chunks:
                        target_t = t0 + (chunk_idx - prebuf_chunks) * (chunk_sec * 0.92)
                        rem = target_t - time.monotonic()
                        if rem > 0:
                            time.sleep(min(rem, 0.08))
                # Wait briefly for ESP32 PSRAM ring buffer tail to drain
                if not self._stop_event.is_set():
                    time.sleep(min(0.25, self.prebuf_ms / 1000.0))
            except Exception as exc:
                print(f"[Esp32AudioPlayer] stream error: {exc}")
            finally:
                self._last_spoke_ts = time.monotonic()
                self._queue.task_done()
                if self._queue.empty() or self._stop_event.is_set():
                    self._speaking = False
                    self._emit_lip(0)
                    self._emit_state(False)

    def shutdown(self) -> None:
        self._shutdown = True
        self.stop_now()


class VoiceService(QObject):
    """Unified background STT, TTS, and SFX service for A.Plant Desktop."""

    SAMPLE_RATE = 16000
    BLOCK_SAMPLES = 320  # 20ms at 16kHz

    transcript_ready = Signal(str, str)  # (text, engine_used)
    voice_state_changed = Signal(str)  # IDLE | LISTENING | THINKING | SPEAKING
    mic_level_changed = Signal(float, float)  # (rms_norm, db)
    lip_sync_changed = Signal(int)  # 0..100
    status_message = Signal(str)
    listening_changed = Signal(bool)
    esp32_command_requested = Signal(str)

    def __init__(self, config: AppSettings, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = config

        self._speaker_vol = int(config.speaker_vol)
        self._speaker_muted = False
        self._speaker_mode = "FULL"  # FULL | ALERTS_ONLY | SILENT
        self._mic_source = "INMP441" if config.audio_input == "esp32_mic" else "MIC_PC"
        self._mic_enabled = True

        self._player = _DesktopAudioPlayer(
            on_lip_sync=self._emit_lip_if_enabled,
            on_state=self._on_player_state,
        )
        self._player.volume = self._speaker_vol / 100.0

        self._esp32_player = _Esp32AudioPlayer(
            on_lip_sync=self._emit_lip_if_enabled,
            on_state=self._on_player_state,
        )
        self._esp32_player.volume = self._speaker_vol
        self._esp32_player.prebuf_ms = int(config.psram_buffer_ms)
        self._esp32_connected_fn: Any = None
        self._esp32_rssi_fn: Any = None
        self._esp32_conn_mode_fn: Any = None

        self._piper_voice: Any = None
        self._whisper_model: Any = None
        self._whisper_lock = threading.Lock()
        self.last_tts_engine = "none"
        self.last_stt_engine = "none"

        # Background asyncio loop for Edge-TTS / Piper / SAPI queue
        self._loop_ready = threading.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._tts_queue: Optional[asyncio.Queue[Tuple[str, bool]]] = None
        self._loop_thread = threading.Thread(target=self._run_async_loop, name="VoiceAsyncLoop", daemon=True)
        self._loop_thread.start()

        # Mic & VAD / PTT / Quick-one-shot state
        self._continuous = False
        self._ptt_active = False
        self._quick_active = False
        self._quick_started_at = 0.0
        self._quick_had_speech = False
        self._quick_silence_frames = 0
        self._ptt_frames: List[Any] = []
        self._ptt_lock = threading.Lock()
        self._stream: Any = None
        self._transcribe_busy = False

        self._pre_roll: List[Any] = []
        self._speech_frames: List[Any] = []
        self._in_speech = False
        self._silence_frames = 0
        self._noise_floor: Optional[float] = None
        self._last_rms_emit = 0.0

    @property
    def is_listening(self) -> bool:
        return self._continuous

    # ------------------------------------------------------------------
    # Async TTS Loop
    # ------------------------------------------------------------------
    def _run_async_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._tts_queue = asyncio.Queue()
        self._loop_ready.set()
        loop.create_task(self._tts_worker_loop())
        try:
            loop.run_forever()
        finally:
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def attach_esp32_transport(
        self,
        is_connected_fn: Any,
        get_rssi_fn: Any,
        send_fast_fn: Any,
        conn_mode_fn: Any = None,
    ) -> None:
        """Bind HardwareService transport so TTS/SFX can stream directly to ESP32 MAX98357A."""
        self._esp32_connected_fn = is_connected_fn
        self._esp32_rssi_fn = get_rssi_fn
        self._esp32_conn_mode_fn = conn_mode_fn
        self._esp32_player.set_sender(send_fast_fn)

    def _emit_lip_if_enabled(self, level: int) -> None:
        if self.config.lip_sync_enabled or level == 0:
            self.lip_sync_changed.emit(level)

    @property
    def _is_any_speaking(self) -> bool:
        return self._player.is_speaking or self._esp32_player.is_speaking

    @property
    def _is_any_active_now(self) -> bool:
        return self._player.active_now or self._esp32_player.active_now

    def _enqueue_output(self, samples: Any, sr: int) -> str:
        """Route synthesized audio to ESP32 MAX98357A, PC speaker, or both based on config.audio_output."""
        out_mode = (self.config.audio_output or "pc_spk").strip()
        esp_ok = bool(self._esp32_connected_fn and self._esp32_connected_fn())
        weak_wifi = False
        if esp_ok and self.config.fallback_pc_spk_weak_wifi and self._esp32_conn_mode_fn and self._esp32_rssi_fn:
            if self._esp32_conn_mode_fn() == "WIFI_TCP":
                try:
                    weak_wifi = int(self._esp32_rssi_fn()) < -78
                except Exception:
                    weak_wifi = False

        self._esp32_player.volume = self._speaker_vol
        self._esp32_player.prebuf_ms = int(self.config.psram_buffer_ms)

        if out_mode == "esp32_spk":
            if esp_ok and not weak_wifi:
                self._esp32_player.enqueue(samples, sr, emit_lip=True)
                return "MAX98357A"
            self._player.enqueue(samples, sr)
            reason = "Wi-Fi yếu" if weak_wifi else "ESP32 chưa kết nối"
            self.status_message.emit(f"Dự phòng Loa PC ({reason})")
            return "PC (Dự phòng)"

        if out_mode == "both":
            self._player.enqueue(samples, sr)
            if esp_ok:
                self._esp32_player.enqueue(samples, sr, emit_lip=False)
                return "MAX98357A + PC"
            return "PC"

        self._player.enqueue(samples, sr)
        return "PC"

    def _on_player_state(self, speaking: bool) -> None:
        if speaking or self._is_any_active_now:
            self.voice_state_changed.emit("SPEAKING")
        elif self._transcribe_busy:
            self.voice_state_changed.emit("THINKING")
        elif self._continuous or self._ptt_active or self._quick_active:
            self.voice_state_changed.emit("LISTENING")
        else:
            self.voice_state_changed.emit("IDLE")

    def update_audio_state(
        self,
        vol: Optional[int] = None,
        muted: Optional[bool] = None,
        mode: Optional[str] = None,
        mic_source: Optional[str] = None,
        mic_enabled: Optional[bool] = None,
    ) -> None:
        if vol is not None:
            self._speaker_vol = max(0, min(100, int(vol)))
            self._player.volume = self._speaker_vol / 100.0
            self._esp32_player.volume = self._speaker_vol
        if muted is not None:
            self._speaker_muted = bool(muted)
            self._player.muted = self._speaker_muted
            self._esp32_player.muted = self._speaker_muted
            if self._speaker_muted:
                self.stop_speaking()
        if mode is not None:
            self._speaker_mode = str(mode)
            if self._speaker_mode == "SILENT":
                self.stop_speaking()
        if mic_source is not None and mic_source != self._mic_source:
            self._mic_source = mic_source
            self.config.audio_input = "esp32_mic" if mic_source == "INMP441" else "pc_mic"
            if self._continuous:
                self.set_continuous_listening(False)
                self.set_continuous_listening(True)
        if mic_enabled is not None:
            self._mic_enabled = bool(mic_enabled)
            if not self._mic_enabled and self._continuous:
                self.set_continuous_listening(False)

    def speak(self, text: str, interrupt: bool = True, force: bool = False) -> None:
        if not force:
            if not self.config.tts_enabled or self._speaker_muted:
                return
            if self._speaker_mode in ("SILENT", "ALERTS_ONLY"):
                return
        clean = _clean_speech_text(text)
        if not clean:
            return
        self._loop_ready.wait(timeout=2.0)
        if self._loop is None or self._tts_queue is None:
            return
        if interrupt:
            self.stop_speaking()
        self._loop.call_soon_threadsafe(self._tts_queue.put_nowait, (clean, force))

    def stop_speaking(self) -> None:
        if self._loop is not None and self._tts_queue is not None:
            def _drain() -> None:
                while self._tts_queue is not None and not self._tts_queue.empty():
                    try:
                        self._tts_queue.get_nowait()
                        self._tts_queue.task_done()
                    except asyncio.QueueEmpty:
                        break
            self._loop.call_soon_threadsafe(_drain)
        self._player.stop_now()
        self._esp32_player.stop_now()

    def play_sfx(self, name: str, force: bool = False) -> None:
        if not force and (self._speaker_muted or self._speaker_mode == "SILENT"):
            return
        fname = name if name.endswith(".wav") else f"{name}.wav"
        path = SOUNDS_DIR / fname
        if not path.exists():
            self.status_message.emit(f"Không tìm thấy SFX: {fname}")
            return

        def _load_and_play() -> None:
            try:
                samples, sr = decode_audio_bytes(path.read_bytes(), fmt="wav")
                out_lbl = self._enqueue_output(samples, sr)
                self.status_message.emit(f"Đã phát SFX ({out_lbl}): {fname}")
            except Exception as exc:
                self.status_message.emit(f"Lỗi SFX {fname}: {exc}")

        threading.Thread(target=_load_and_play, name="PlaySfx", daemon=True).start()

    async def _tts_worker_loop(self) -> None:
        assert self._tts_queue is not None
        while True:
            clean, _force = await self._tts_queue.get()
            try:
                used = await self._synthesize_and_enqueue(clean)
                self.last_tts_engine = used
                self.status_message.emit(f"TTS ({used}): {clean[:48]}")
            except Exception as exc:
                self.status_message.emit(f"Lỗi TTS: {exc}")
            finally:
                self._tts_queue.task_done()

    async def _synthesize_and_enqueue(self, text: str) -> str:
        if not _load_audio_deps():
            raise RuntimeError(f"Thiếu thư viện audio: {_DEPS_ERR}")

        pref = self.config.tts_engine or "auto"
        order = ["edge", "piper", "sapi"] if pref == "auto" else [pref] + [e for e in ["edge", "piper", "sapi"] if e != pref]
        last_err = ""
        for eng in order:
            try:
                if eng == "edge":
                    samples, sr = await self._synth_edge(text)
                    out_lbl = self._enqueue_output(samples, sr)
                    return f"edge → {out_lbl}"
                if eng == "piper":
                    samples, sr = await asyncio.to_thread(self._synth_piper, text)
                    out_lbl = self._enqueue_output(samples, sr)
                    return f"piper → {out_lbl}"
                if eng == "sapi":
                    samples, sr = await asyncio.to_thread(self._synth_sapi, text)
                    out_lbl = self._enqueue_output(samples, sr)
                    return f"sapi → {out_lbl}"
            except Exception as exc:
                last_err = f"{eng}: {exc}"
        raise RuntimeError(f"Tất cả engine TTS đều lỗi ({last_err})")

    async def _synth_edge(self, text: str) -> Tuple[Any, int]:
        if edge_tts is None:
            raise RuntimeError("Chưa cài edge-tts")
        comm = edge_tts.Communicate(
            text=text,
            voice=self.config.edge_voice,
            rate=self.config.edge_rate,
            pitch=self.config.edge_pitch,
        )
        mp3_buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                mp3_buf.extend(chunk["data"])
        if not mp3_buf:
            raise RuntimeError("Edge-TTS trả về audio rỗng")
        return decode_audio_bytes(bytes(mp3_buf), fmt="mp3")

    def _ensure_piper(self) -> Any:
        if PiperVoice is None:
            raise RuntimeError("Chưa cài piper-tts")
        if not PIPER_MODEL_PATH.exists():
            raise RuntimeError(f"Thiếu model Piper: {PIPER_MODEL_PATH.name}")
        if self._piper_voice is None:
            self._piper_voice = PiperVoice.load(str(PIPER_MODEL_PATH))
        return self._piper_voice

    def _synth_piper(self, text: str) -> Tuple[Any, int]:
        voice = self._ensure_piper()
        sr = int(getattr(getattr(voice, "config", None), "sample_rate", 22050))
        chunks: List[Any] = []
        if hasattr(voice, "synthesize"):
            for item in voice.synthesize(text):
                if hasattr(item, "audio_float_array"):
                    chunks.append(np.asarray(item.audio_float_array, dtype=np.float32))
                elif hasattr(item, "audio_int16_bytes"):
                    chunks.append(np.frombuffer(item.audio_int16_bytes, dtype=np.int16).astype(np.float32) / 32768.0)
                elif isinstance(item, (bytes, bytearray)):
                    chunks.append(np.frombuffer(item, dtype=np.int16).astype(np.float32) / 32768.0)
        elif hasattr(voice, "synthesize_stream_raw"):
            for raw_bytes in voice.synthesize_stream_raw(text):
                chunks.append(np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0)
        if not chunks:
            raise RuntimeError("Piper không tạo được mẫu âm thanh")
        return np.concatenate(chunks), sr

    def _synth_sapi(self, text: str) -> Tuple[Any, int]:
        if pyttsx3 is None:
            raise RuntimeError("Chưa cài pyttsx3")
        fd, tmp_path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            eng = pyttsx3.init()
            eng.setProperty("rate", 175)
            eng.save_to_file(text, tmp_path)
            eng.runAndWait()
            eng.stop()
            arr, sr = sf.read(tmp_path, dtype="float32", always_2d=False)
            if arr.ndim > 1:
                arr = arr.mean(axis=1)
            return np.asarray(arr, dtype=np.float32), int(sr)
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # STT (Continuous VAD, Hold PTT, F2 One-Shot, & ESP32 INMP441)
    # ------------------------------------------------------------------
    def _ensure_input_stream(self) -> bool:
        if self._mic_source != "MIC_PC":
            return True
        if self._stream is not None:
            return True
        if not _load_audio_deps():
            self.status_message.emit(f"Không tải được thư viện audio: {_DEPS_ERR}")
            return False
        try:
            dev_info = sd.query_devices(kind="input")
            in_ch = min(2, max(1, int(dev_info.get("max_input_channels", 1))))
            self._stream = sd.InputStream(
                samplerate=self.SAMPLE_RATE,
                channels=in_ch,
                dtype="float32",
                blocksize=self.BLOCK_SAMPLES,
                callback=self._sd_callback,
            )
            self._stream.start()
            return True
        except Exception as exc:
            self._stream = None
            self.status_message.emit(f"Không mở được Mic PC: {exc}")
            return False

    def _close_input_stream_if_idle(self) -> None:
        if self._continuous or self._ptt_active or self._quick_active:
            return
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self._reset_vad()
        self.mic_level_changed.emit(0.0, -60.0)
        if not self._is_any_active_now and not self._transcribe_busy:
            self.voice_state_changed.emit("IDLE")

    def _reset_vad(self) -> None:
        self._pre_roll.clear()
        self._speech_frames.clear()
        self._in_speech = False
        self._silence_frames = 0
        self._noise_floor = None

    def set_continuous_listening(self, enabled: bool) -> bool:
        if enabled:
            if not self._mic_enabled:
                self.status_message.emit("Micro đang tắt.")
                return False
            self._reset_vad()
            self._continuous = True
            self.config.voice_continuous = True
            if self._mic_source == "MIC_PC" and not self._ensure_input_stream():
                self._continuous = False
                self.config.voice_continuous = False
                self.listening_changed.emit(False)
                return False
            self.listening_changed.emit(True)
            self.voice_state_changed.emit("LISTENING")
            self.status_message.emit(
                f"Đang nghe liên tục ({'Mic PC' if self._mic_source == 'MIC_PC' else 'INMP441'})..."
            )
            return True

        self._continuous = False
        self.config.voice_continuous = False
        self.listening_changed.emit(False)
        self._close_input_stream_if_idle()
        self.status_message.emit("Đã tắt nghe liên tục.")
        return True

    def start_ptt(self) -> None:
        if not self._mic_enabled:
            self.status_message.emit("Micro đang tắt.")
            return
        self.stop_speaking()
        if self._mic_source == "INMP441":
            self.voice_state_changed.emit("LISTENING")
            self.status_message.emit("Đang thu âm trên chậu ESP32 (4s)...")
            self.esp32_command_requested.emit("MIC_REC:4")
            return
        with self._ptt_lock:
            self._ptt_frames.clear()
        self._ptt_active = True
        if not self._ensure_input_stream():
            self._ptt_active = False
            return
        self.voice_state_changed.emit("LISTENING")
        self.status_message.emit("Đang nghe Mic PC (nhả nút để gửi)...")

    def stop_ptt(self) -> None:
        if not self._ptt_active:
            return
        self._ptt_active = False
        with self._ptt_lock:
            frames = list(self._ptt_frames)
            self._ptt_frames.clear()
        self._close_input_stream_if_idle()
        if not frames or not _load_audio_deps():
            return
        audio = np.concatenate(frames)
        if len(audio) >= int(self.SAMPLE_RATE * 0.25):
            self._dispatch_utterance(audio)
        else:
            self.status_message.emit("Đoạn nói quá ngắn, hãy giữ lâu hơn một chút.")

    def trigger_quick_voice(self) -> None:
        """One-shot capture for F2 keyboard shortcut."""
        if not self._mic_enabled:
            self.status_message.emit("Micro đang tắt.")
            return
        if self._mic_source == "INMP441":
            self.stop_speaking()
            self.voice_state_changed.emit("LISTENING")
            self.status_message.emit("Đang kích hoạt thu câu nói trên chậu (4s)...")
            self.esp32_command_requested.emit("MIC_REC:4")
            return

        if self._quick_active:
            self._finish_quick_voice()
            return

        self.stop_speaking()
        with self._ptt_lock:
            self._ptt_frames.clear()
        self._quick_had_speech = False
        self._quick_silence_frames = 0
        self._quick_started_at = time.monotonic()
        self._quick_active = True
        if not self._ensure_input_stream():
            self._quick_active = False
            return
        self.voice_state_changed.emit("LISTENING")
        self.status_message.emit("F2: Đang nghe câu nói (tự ngắt khi dừng nói)...")

    def _finish_quick_voice(self) -> None:
        if not self._quick_active:
            return
        self._quick_active = False
        with self._ptt_lock:
            frames = list(self._ptt_frames)
            self._ptt_frames.clear()
        self._close_input_stream_if_idle()
        if not frames or not _load_audio_deps():
            return
        audio = np.concatenate(frames)
        if len(audio) >= int(self.SAMPLE_RATE * 0.25):
            self._dispatch_utterance(audio)
        else:
            self.status_message.emit("Không thu được giọng nói rõ ràng.")

    def feed_esp32_utterance(self, pcm_bytes: bytes) -> None:
        if not self._mic_enabled or not pcm_bytes or not _load_audio_deps():
            return
        if self._is_any_speaking or self._transcribe_busy:
            return
        pcm = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if pcm.size >= int(self.SAMPLE_RATE * 0.25):
            self._dispatch_utterance(pcm)

    def feed_esp32_chunk(self, pcm_bytes: bytes) -> None:
        if not self._continuous or self._mic_source != "INMP441" or not pcm_bytes:
            return
        if not _load_audio_deps():
            return
        pcm = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if pcm.size:
            self._feed_audio_chunk(pcm)

    def _sd_callback(self, indata: Any, _frames: int, _time_info: Any, _status: Any) -> None:
        if self._mic_source != "MIC_PC":
            return
        if indata.ndim > 1 and indata.shape[1] > 1:
            c0 = indata[:, 0]
            c1 = indata[:, 1]
            mono = (c0 if float(np.sum(c0 * c0)) >= float(np.sum(c1 * c1)) else c1).copy()
        else:
            mono = indata[:, 0].copy()
        gain = float(max(0.2, min(12.0, self.config.voice_mic_gain)))
        mono = np.clip(mono * gain, -1.0, 1.0)
        self._feed_audio_chunk(mono)

    def _feed_audio_chunk(self, mono_float32: Any) -> None:
        if mono_float32.size == 0:
            return
        ac_chunk = mono_float32 - float(np.mean(mono_float32))
        rms = float(np.sqrt(np.mean(ac_chunk * ac_chunk)))

        now = time.monotonic()
        if now - self._last_rms_emit > 0.08:
            self._last_rms_emit = now
            db = float(20.0 * np.log10(max(rms, 1e-4)))
            self.mic_level_changed.emit(min(1.0, rms * 6.0), round(db, 1))

        if self._ptt_active:
            with self._ptt_lock:
                self._ptt_frames.append(ac_chunk)
            return

        if self._quick_active:
            with self._ptt_lock:
                self._ptt_frames.append(ac_chunk)
            if rms >= 0.015:
                self._quick_had_speech = True
                self._quick_silence_frames = 0
            elif self._quick_had_speech:
                self._quick_silence_frames += 1
            silence_limit = max(10, int((self.config.voice_silence_sec * self.SAMPLE_RATE) / max(1, mono_float32.size)))
            if (self._quick_had_speech and self._quick_silence_frames >= silence_limit) or (now - self._quick_started_at >= 6.0):
                threading.Thread(target=self._finish_quick_voice, name="FinishQuickVoice", daemon=True).start()
            return

        if not self._continuous:
            return
        if self._is_any_speaking or self._transcribe_busy:
            if self._in_speech:
                self._reset_vad()
            return

        if self._noise_floor is None:
            self._noise_floor = rms
        elif not self._in_speech:
            self._noise_floor = 0.94 * self._noise_floor + 0.06 * min(rms, self._noise_floor * 2.5 + 0.002)

        nf = self._noise_floor
        on_thresh = max(0.003, nf * 2.8)
        off_thresh = max(0.002, nf * 1.8)
        silence_limit_frames = max(10, int((self.config.voice_silence_sec * self.SAMPLE_RATE) / max(1, mono_float32.size)))

        if not self._in_speech:
            self._pre_roll.append(ac_chunk)
            if len(self._pre_roll) > 15:
                self._pre_roll.pop(0)
            if rms >= on_thresh:
                self._in_speech = True
                self._silence_frames = 0
                self._speech_frames = list(self._pre_roll)
                self._pre_roll.clear()
        else:
            self._speech_frames.append(ac_chunk)
            if rms >= off_thresh:
                self._silence_frames = 0
            else:
                self._silence_frames += 1

            max_frames = int(10.0 * self.SAMPLE_RATE / max(1, mono_float32.size))
            if self._silence_frames >= silence_limit_frames or len(self._speech_frames) >= max_frames:
                audio_seg = np.concatenate(self._speech_frames)
                self._speech_frames.clear()
                self._pre_roll.clear()
                self._in_speech = False
                self._silence_frames = 0
                if len(audio_seg) >= int(self.SAMPLE_RATE * 0.35):
                    self._dispatch_utterance(audio_seg)

    def _dispatch_utterance(self, audio_float32: Any) -> None:
        if self._transcribe_busy:
            return
        self._transcribe_busy = True
        self.voice_state_changed.emit("THINKING")
        threading.Thread(target=self._transcribe_worker, args=(audio_float32,), name="STTWorker", daemon=True).start()

    def _transcribe_worker(self, audio_float32: Any) -> None:
        try:
            text, engine = self._transcribe_audio(audio_float32)
            if text:
                self.status_message.emit(f"Nghe được ({engine}): {text}")
                self.transcript_ready.emit(text, engine)
            else:
                self.status_message.emit("Không nhận diện được lời nói rõ ràng.")
        except Exception as exc:
            self.status_message.emit(f"Lỗi STT: {exc}")
        finally:
            self._transcribe_busy = False
            if self._is_any_active_now:
                self.voice_state_changed.emit("SPEAKING")
            elif self._continuous or self._ptt_active or self._quick_active:
                self.voice_state_changed.emit("LISTENING")
            else:
                self.voice_state_changed.emit("IDLE")

    def _ensure_whisper(self) -> Any:
        if WhisperModel is None:
            raise RuntimeError("Chưa cài faster-whisper")
        with self._whisper_lock:
            if self._whisper_model is None:
                WHISPER_DIR.mkdir(parents=True, exist_ok=True)
                self._whisper_model = WhisperModel(
                    self.config.whisper_model,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(WHISPER_DIR),
                )
        return self._whisper_model

    def _transcribe_audio(self, audio_float32: Any) -> Tuple[str, str]:
        clean_audio = audio_float32.astype(np.float32) - float(np.mean(audio_float32))
        peak = float(np.max(np.abs(clean_audio))) if clean_audio.size else 0.0
        if peak > 1e-5:
            clean_audio = np.clip(clean_audio * (0.85 / peak), -1.0, 1.0)

        pref = self.config.stt_engine or "auto"
        order = (
            ["google_sr", "faster_whisper"]
            if pref == "auto"
            else [pref] + [e for e in ["google_sr", "faster_whisper"] if e != pref]
        )

        for eng in order:
            try:
                if eng == "google_sr":
                    if sr_lib is None:
                        raise RuntimeError("Chưa cài SpeechRecognition")
                    buf = io.BytesIO()
                    sf.write(buf, clean_audio, self.SAMPLE_RATE, format="WAV", subtype="PCM_16")
                    buf.seek(0)
                    rec = sr_lib.Recognizer()
                    with sr_lib.AudioFile(buf) as src:
                        audio_data = rec.record(src)
                    text = rec.recognize_google(audio_data, language="vi-VN").strip()
                    if text:
                        self.last_stt_engine = "google_sr"
                        return text, "google_sr"
                    continue

                if eng == "faster_whisper":
                    model = self._ensure_whisper()
                    segments, _info = model.transcribe(
                        clean_audio,
                        language="vi",
                        beam_size=1,
                        vad_filter=False,
                        initial_prompt="Cây ơi, tưới nước, dừng lại, đi ngủ, nhiệt độ, độ ẩm đất, báo cáo.",
                    )
                    text = " ".join(seg.text.strip() for seg in segments).strip()
                    if text:
                        self.last_stt_engine = "faster_whisper"
                        return text, "faster_whisper"
            except Exception as exc:
                print(f"[STT] fallback from {eng}: {exc}")
        return "", "none"

    def get_health(self) -> Dict[str, Any]:
        deps_ok = _load_audio_deps()
        whisper_cached = any(WHISPER_DIR.rglob("model.bin")) if WHISPER_DIR.exists() else False
        sfx_files = sorted(p.stem for p in SOUNDS_DIR.glob("*.wav")) if SOUNDS_DIR.exists() else []
        return {
            "deps_ok": deps_ok,
            "deps_error": _DEPS_ERR,
            "listening": self._continuous,
            "mic_source": self._mic_source,
            "stt_engine": self.config.stt_engine,
            "tts_engine": self.config.tts_engine,
            "tts_enabled": self.config.tts_enabled,
            "last_stt_engine": self.last_stt_engine,
            "last_tts_engine": self.last_tts_engine,
            "engines": {
                "google_sr": sr_lib is not None,
                "faster_whisper": WhisperModel is not None,
                "whisper_cached": whisper_cached,
                "edge_tts": edge_tts is not None,
                "piper_tts": PiperVoice is not None and PIPER_MODEL_PATH.exists(),
                "sapi_tts": pyttsx3 is not None,
            },
            "sfx_files": sfx_files,
        }

    def shutdown(self) -> None:
        self._continuous = False
        self._ptt_active = False
        self._quick_active = False
        self._close_input_stream_if_idle()
        self._player.shutdown()
        self._esp32_player.shutdown()
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._loop_thread.join(timeout=1.5)

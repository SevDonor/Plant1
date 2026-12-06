"""Background 9Router process manager & endpoint probe for A.Plant Desktop."""

from __future__ import annotations

import collections
import shutil
import socket
import subprocess
import threading
import time
import webbrowser
from typing import Deque, List, Optional
from urllib.parse import urlparse

import requests
from PySide6.QtCore import QObject, Signal

from .models import AppSettings


class RouterService(QObject):
    """Manages local 9Router server without blocking the Qt UI thread."""

    status_changed = Signal(bool, int, str)  # (running, port, status_text)
    log_line = Signal(str)
    models_checked = Signal(bool, str)

    def __init__(self, config: AppSettings, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = config
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._spawned_by_us = False
        self._running = False
        self._active_port = 0
        self._status_text = "Chưa kiểm tra"
        self._starting = False
        self._logs: Deque[str] = collections.deque(maxlen=200)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def active_port(self) -> int:
        return self._active_port

    @property
    def status_text(self) -> str:
        return self._status_text

    @property
    def spawned_by_us(self) -> bool:
        return self._spawned_by_us

    def get_logs(self) -> List[str]:
        with self._lock:
            return list(self._logs)

    def _append_log(self, line: str) -> None:
        clean = line.rstrip("\r\n")
        if not clean:
            return
        with self._lock:
            self._logs.append(clean)
        self.log_line.emit(clean)

    @staticmethod
    def _is_port_open(port: int) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", int(port)), timeout=0.25):
                return True
        except OSError:
            return False

    @classmethod
    def _probe_9router_port(cls, port: int) -> bool:
        if not cls._is_port_open(port):
            return False
        try:
            resp = requests.get(f"http://127.0.0.1:{port}/v1/models", timeout=0.8)
            return resp.status_code in (200, 401, 403)
        except Exception:
            return False

    @staticmethod
    def _normalize_endpoint(endpoint: str) -> str:
        ep = endpoint.strip().rstrip("/")
        if not ep:
            return ""
        if "://" not in ep:
            ep = f"http://{ep}"
        return ep

    def _configured_endpoints(self) -> List[str]:
        eps: List[str] = []
        for raw in self.config.router_endpoints:
            ep = self._normalize_endpoint(raw)
            if ep and ep not in eps:
                eps.append(ep)
        return eps or ["http://127.0.0.1:20130/v1", "http://127.0.0.1:20128/v1"]

    @classmethod
    def _extract_local_port(cls, endpoint: str) -> Optional[int]:
        ep = cls._normalize_endpoint(endpoint)
        if not ep:
            return None
        try:
            parsed = urlparse(ep)
            host = (parsed.hostname or "").lower()
            if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0") and parsed.port:
                return int(parsed.port)
        except Exception:
            return None
        return None

    def _configured_local_ports(self) -> List[int]:
        ports: List[int] = []
        for ep in self._configured_endpoints():
            port = self._extract_local_port(ep)
            if port and port not in ports:
                ports.append(port)
        return ports or [20130, 20128]

    def _preferred_launch_port(self) -> int:
        configured = self._configured_local_ports()
        for port in configured:
            if not self._is_port_open(port):
                return port
        for fallback in (20130, 20128):
            if fallback not in configured and not self._is_port_open(fallback):
                return fallback
        return configured[0]

    @staticmethod
    def _endpoint_label(endpoint: str) -> str:
        port = RouterService._extract_local_port(endpoint)
        if port:
            return f":{port}"
        try:
            parsed = urlparse(endpoint)
            if parsed.netloc:
                return parsed.netloc
        except Exception:
            pass
        return endpoint

    def _prioritize_endpoint(self, port: int) -> None:
        target = f"http://127.0.0.1:{port}/v1"
        eps = [self._normalize_endpoint(e) for e in self.config.router_endpoints if e.strip()]
        if not eps:
            self.config.router_endpoints = [target]
            return
        matching = [e for e in eps if self._extract_local_port(e) == port]
        if not matching:
            return
        chosen = matching[0]
        reordered = [chosen] + [e for e in eps if e != chosen]
        self.config.router_endpoints = reordered

    def _set_status(self, running: bool, port: int, text: str) -> None:
        self._running = running
        self._active_port = port
        self._status_text = text
        self.status_changed.emit(running, port, text)

    def _detect_existing_port(self) -> int:
        for port in self._configured_local_ports():
            if self._probe_9router_port(port):
                return port
        return 0

    def start_if_enabled(self) -> None:
        threading.Thread(target=self._auto_boot_worker, name="RouterAutoBoot", daemon=True).start()

    def _auto_boot_worker(self) -> None:
        existing = self._detect_existing_port()
        if existing:
            self._spawned_by_us = False
            self._prioritize_endpoint(existing)
            self._append_log(f"[A.Plant] Phát hiện 9Router đang chạy sẵn tại cổng {existing}.")
            self._set_status(True, existing, f"Đã kết nối 9Router có sẵn (:{existing})")
            return
        if self.config.auto_start_9router:
            self._launch_process()
        else:
            self._set_status(False, 0, "Tự khởi động đang tắt")

    def start_router(self) -> None:
        threading.Thread(target=self._start_worker, name="RouterStart", daemon=True).start()

    def _start_worker(self) -> None:
        with self._lock:
            if self._starting:
                return
            if self._proc is not None and self._proc.poll() is None:
                return
        existing = self._detect_existing_port()
        if existing:
            self._spawned_by_us = False
            self._prioritize_endpoint(existing)
            self._append_log(f"[A.Plant] Đã gắn vào 9Router đang chạy tại cổng {existing}.")
            self._set_status(True, existing, f"Đã kết nối 9Router có sẵn (:{existing})")
            return
        self._launch_process()

    def _launch_process(self) -> None:
        with self._lock:
            if self._starting:
                return
            if self._proc is not None and self._proc.poll() is None:
                return
            self._starting = True

        try:
            exe = shutil.which("9router") or shutil.which("9router.cmd")
            if not exe:
                msg = "Chưa tìm thấy lệnh '9router' (npm install -g 9router@latest)"
                self._append_log(f"[ERROR] {msg}")
                self._set_status(False, 0, msg)
                return

            port = self._preferred_launch_port()
            self._append_log(f"[A.Plant] Đang khởi chạy {exe} --port {port} --skip-update ...")
            self._set_status(False, 0, f"Đang khởi động 9Router :{port}...")

            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                [exe, "--port", str(port), "--skip-update"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
            with self._lock:
                self._proc = proc
                self._spawned_by_us = True

            threading.Thread(
                target=self._read_proc_output, args=(proc,), name="RouterLogReader", daemon=True
            ).start()

            deadline = time.monotonic() + 12.0
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    self._append_log(f"[ERROR] 9Router thoát sớm với mã {proc.returncode}.")
                    with self._lock:
                        self._proc = None
                        self._spawned_by_us = False
                    self._set_status(False, 0, f"9Router thoát lỗi (code {proc.returncode})")
                    return
                if self._probe_9router_port(port):
                    self._prioritize_endpoint(port)
                    self._append_log(f"[A.Plant] 9Router sẵn sàng tại http://127.0.0.1:{port}/v1")
                    self._set_status(True, port, f"Đang chạy nền (:{port})")
                    return
                time.sleep(0.35)

            if proc.poll() is None and self._is_port_open(port):
                self._prioritize_endpoint(port)
                self._set_status(True, port, f"Đang chạy nền (:{port})")
            else:
                self._append_log(f"[WARN] Quá thời gian chờ cổng :{port} phản hồi.")
                self._set_status(False, 0, f"Chờ cổng :{port} quá thời gian")
        except Exception as exc:
            self._append_log(f"[ERROR] Lỗi khởi chạy 9Router: {exc}")
            self._set_status(False, 0, f"Lỗi khởi chạy: {exc}")
        finally:
            with self._lock:
                self._starting = False

    def _read_proc_output(self, proc: subprocess.Popen[str]) -> None:
        if proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                self._append_log(line)
        except Exception:
            pass

    def stop_router(self) -> None:
        with self._lock:
            proc = self._proc
            owned = self._spawned_by_us

        if proc is None or proc.poll() is not None:
            if self._running and not owned:
                msg = f"9Router (:{self._active_port}) được mở từ bên ngoài, không tự tắt từ app."
                self._append_log(f"[INFO] {msg}")
                self.status_changed.emit(self._running, self._active_port, msg)
            else:
                self._set_status(False, 0, "Đã dừng 9Router")
            return

        try:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.5)
        except Exception as exc:
            self._append_log(f"[WARN] Lỗi khi dừng 9Router: {exc}")
        finally:
            with self._lock:
                self._proc = None
                self._spawned_by_us = False
            self._append_log("[A.Plant] Đã dừng tiến trình 9Router.")
            self._set_status(False, 0, "Đã dừng 9Router")

    def restart_router(self) -> None:
        def _worker() -> None:
            self.stop_router()
            time.sleep(0.35)
            self._start_worker()

        threading.Thread(target=_worker, name="RouterRestart", daemon=True).start()

    def apply_config_change(self) -> None:
        """Sync running/attached 9Router state when user changes configured endpoints/ports."""
        def _worker() -> None:
            configured_ports = self._configured_local_ports()
            primary_port = configured_ports[0]

            with self._lock:
                proc = self._proc
                owned = self._spawned_by_us
                active = self._active_port

            if owned and proc is not None and proc.poll() is None:
                if active != primary_port:
                    self._append_log(
                        f"[A.Plant] Đổi cổng 9Router từ :{active} sang :{primary_port}, đang khởi động lại..."
                    )
                    self.stop_router()
                    time.sleep(0.35)
                    self._start_worker()
                return

            existing = self._detect_existing_port()
            if existing:
                self._spawned_by_us = False
                self._prioritize_endpoint(existing)
                self._set_status(True, existing, f"Đã kết nối 9Router có sẵn (:{existing})")
            else:
                self._set_status(False, 0, f"Chưa phát hiện 9Router trên cổng :{primary_port}")

        threading.Thread(target=_worker, name="RouterConfigSync", daemon=True).start()

    def check_models_async(
        self,
        endpoints: Optional[List[str]] = None,
        api_key: Optional[str] = None,
    ) -> None:
        threading.Thread(
            target=self._check_models_worker,
            args=(endpoints, api_key),
            name="RouterCheckModels",
            daemon=True,
        ).start()

    def _check_models_worker(
        self,
        endpoints_override: Optional[List[str]] = None,
        api_key_override: Optional[str] = None,
    ) -> None:
        if endpoints_override is not None:
            endpoints = [self._normalize_endpoint(e) for e in endpoints_override if e.strip()]
            endpoints = [e for e in endpoints if e]
        else:
            endpoints = self._configured_endpoints()

        if not endpoints:
            self.models_checked.emit(False, "Chưa cấu hình endpoint 9Router.")
            return

        key = self.config.router_api_key if api_key_override is None else api_key_override.strip()
        headers = {}
        if key:
            headers["Authorization"] = f"Bearer {key}"

        errors: List[str] = []
        for ep in endpoints:
            label = self._endpoint_label(ep)
            models_url = ep.rstrip("/") + "/models"
            try:
                resp = requests.get(models_url, headers=headers, timeout=3.0)
                if resp.status_code == 200:
                    local_port = self._extract_local_port(ep) or 0
                    if local_port:
                        self._set_status(True, local_port, f"Đang hoạt động ({label})")
                    data = resp.json()
                    ids = [str(m.get("id", "")) for m in data.get("data", []) if m.get("id")]
                    if ids:
                        preview = ", ".join(ids[:8])
                        more = f" (+{len(ids) - 8} model khác)" if len(ids) > 8 else ""
                        self.models_checked.emit(True, f"Cổng {label} có {len(ids)} model: {preview}{more}")
                    else:
                        self.models_checked.emit(True, f"9Router {label} phản hồi HTTP 200 nhưng chưa có model nào.")
                    return
                errors.append(f"HTTP {resp.status_code} từ {label}/v1/models")
            except Exception as exc:
                errors.append(f"Không kiểm tra được {label} ({exc})")

        with self._lock:
            proc_alive = self._proc is not None and self._proc.poll() is None
            owned = self._spawned_by_us
        if not (owned and proc_alive):
            self._set_status(False, 0, errors[0] if errors else "Không kết nối được 9Router")
        self.models_checked.emit(False, " | ".join(errors))

    def open_dashboard(self) -> None:
        configured_ports = self._configured_local_ports()
        if self._running and self._active_port and self._active_port in configured_ports:
            webbrowser.open(f"http://localhost:{self._active_port}")
            return
        eps = self._configured_endpoints()
        if eps:
            parsed = urlparse(eps[0])
            if parsed.scheme and parsed.netloc:
                webbrowser.open(f"{parsed.scheme}://{parsed.netloc}")
                return
        webbrowser.open(f"http://localhost:{configured_ports[0]}")

    def shutdown(self) -> None:
        with self._lock:
            proc = self._proc
            owned = self._spawned_by_us
        if owned and proc is not None and proc.poll() is None:
            self.stop_router()

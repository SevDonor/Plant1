"""Thread-safe SQLite WAL database for telemetry logs, events, analytics, and CSV/JSON export."""

from __future__ import annotations

import csv
import json
import math
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import DATA_DIR, TelemetryState

DB_PATH = DATA_DIR / "plant_history.db"


class PlantDatabase:
    """SQLite WAL storage with smart disk persistence, filtering, and export."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()
        self._seed_demo_if_empty()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS telemetry_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts REAL NOT NULL,
                        soil_pct REAL NOT NULL,
                        temp_c REAL NOT NULL,
                        air_hum_pct REAL NOT NULL,
                        light_lux REAL NOT NULL,
                        press_hpa REAL NOT NULL,
                        tank_ok INTEGER NOT NULL,
                        pump_phase TEXT NOT NULL,
                        consecutive_cycles INTEGER NOT NULL DEFAULT 0,
                        pose_state TEXT NOT NULL DEFAULT 'UPRIGHT',
                        tilt_lr REAL NOT NULL DEFAULT 0.0,
                        tilt_fb REAL NOT NULL DEFAULT 0.0,
                        dyn_g REAL NOT NULL DEFAULT 0.02,
                        emotion TEXT NOT NULL DEFAULT 'HAPPY',
                        power_state TEXT NOT NULL DEFAULT 'ACTIVE',
                        rssi INTEGER NOT NULL DEFAULT -54,
                        source TEXT NOT NULL DEFAULT 'Giả lập',
                        event_tag TEXT NOT NULL DEFAULT 'PERIODIC',
                        detail_json TEXT NOT NULL DEFAULT '{}'
                    );
                    CREATE INDEX IF NOT EXISTS idx_tel_ts ON telemetry_logs(ts);
                    CREATE INDEX IF NOT EXISTS idx_tel_tag ON telemetry_logs(event_tag);

                    CREATE TABLE IF NOT EXISTS event_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts REAL NOT NULL,
                        category TEXT NOT NULL,
                        code TEXT NOT NULL,
                        title TEXT NOT NULL,
                        detail TEXT NOT NULL,
                        source TEXT NOT NULL,
                        ack_status TEXT NOT NULL DEFAULT 'ACK_OK',
                        telemetry_id INTEGER
                    );
                    CREATE INDEX IF NOT EXISTS idx_evt_ts ON event_logs(ts);
                    CREATE INDEX IF NOT EXISTS idx_evt_cat ON event_logs(category);
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def _seed_demo_if_empty(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM telemetry_logs").fetchone()[0]
                if cnt > 0:
                    return
                now = time.time()
                start_ts = now - 24 * 3600
                total = 160
                step = (24 * 3600) / total
                rows: List[Tuple[Any, ...]] = []
                events: List[Tuple[Any, ...]] = []

                soil = 58.0
                for i in range(total):
                    ts = start_ts + i * step
                    dt = datetime.fromtimestamp(ts)
                    hr = dt.hour + dt.minute / 60.0
                    is_night = hr >= 23.0 or hr < 6.5

                    temp = 24.4 + 5.2 * max(0.0, math.sin((hr - 6.0) / 15.0 * math.pi))
                    air_hum = max(42.0, min(80.0, 68.0 - (temp - 24.4) * 2.2))
                    lux = 12.0 if is_night else (160.0 + 780.0 * max(0.0, math.sin((hr - 6.0) / 12.0 * math.pi)))
                    press = 1008.2 + 1.4 * math.sin(i * 0.08)

                    soil -= 0.42
                    tag = "PERIODIC"
                    pump_phase = "IDLE"
                    tank_ok = 1
                    pose_state = "UPRIGHT"
                    tilt_lr = 0.0
                    dyn_g = 0.02
                    emotion = "SLEEP" if is_night else "HAPPY"

                    if i in (44, 96, 134):
                        soil = 34.0
                        tag = "WATERING"
                        pump_phase = "PUMPING_3S"
                        emotion = "LOVE"
                        events.append((ts, "WATERING", "PUMP_3S", "Tưới xung định lượng 3s", "Ẩm đất 34% < 35%, kích hoạt 1 xung 3s", "AUTO", "ACK_OK", None))
                    elif i in (45, 97, 135):
                        soil = 62.0
                        tag = "WATERING"
                        pump_phase = "SOAKING_2S"
                    elif i == 112:
                        tag = "MPU"
                        pose_state = "TILT_LR"
                        tilt_lr = -21.0
                        dyn_g = 0.45
                        events.append((ts, "MPU", "TAP", "Phát hiện chạm nhẹ thành chậu", "Góc nghiêng -21° (ổn định)", "MPU-6050", "ACK_OK", None))
                    elif is_night and i % 32 == 0:
                        tag = "SLEEP"

                    rows.append((
                        ts, round(soil, 1), round(temp, 1), round(air_hum, 1), round(lux, 1),
                        round(press, 1), tank_ok, pump_phase, 0, pose_state, tilt_lr, 0.0,
                        dyn_g, emotion, "SLEEPING" if is_night else "ACTIVE", -54,
                        "Wi-Fi Hotspot", tag, "{}",
                    ))

                conn.executemany(
                    """
                    INSERT INTO telemetry_logs (
                        ts, soil_pct, temp_c, air_hum_pct, light_lux, press_hpa,
                        tank_ok, pump_phase, consecutive_cycles, pose_state, tilt_lr, tilt_fb,
                        dyn_g, emotion, power_state, rssi, source, event_tag, detail_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                conn.executemany(
                    """
                    INSERT INTO event_logs (ts, category, code, title, detail, source, ack_status, telemetry_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    events,
                )
                conn.commit()
            finally:
                conn.close()

    def insert_telemetry(self, state: TelemetryState, event_tag: str = "PERIODIC", detail: Optional[Dict[str, Any]] = None) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO telemetry_logs (
                        ts, soil_pct, temp_c, air_hum_pct, light_lux, press_hpa,
                        tank_ok, pump_phase, consecutive_cycles, pose_state, tilt_lr, tilt_fb,
                        dyn_g, emotion, power_state, rssi, source, event_tag, detail_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        state.timestamp,
                        round(state.soil_pct, 2),
                        round(state.temp_c, 2),
                        round(state.air_hum_pct, 2),
                        round(state.light_lux, 1),
                        round(state.press_hpa, 2),
                        1 if state.tank_ok else 0,
                        state.pump_phase,
                        state.consecutive_cycles,
                        state.pose_state,
                        round(state.tilt_lr, 2),
                        round(state.tilt_fb, 2),
                        round(state.dyn_g, 3),
                        state.emotion,
                        state.power_state,
                        state.rssi,
                        state.source_label,
                        event_tag,
                        json.dumps(detail or {}, ensure_ascii=False),
                    ),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def insert_event(self, category: str, code: str, title: str, detail: str, source: str, ack_status: str = "ACK_OK", ts: Optional[float] = None) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO event_logs (ts, category, code, title, detail, source, ack_status, telemetry_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (ts or time.time(), category, code, title, detail, source, ack_status),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def query_telemetry(self, hours: Optional[float] = 24.0, event_tag: str = "ALL", limit: int = 500) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if hours is not None:
            clauses.append("ts >= ?")
            params.append(time.time() - hours * 3600.0)
        if event_tag and event_tag != "ALL":
            clauses.append("event_tag = ?")
            params.append(event_tag)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM telemetry_logs {where} ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            conn = self._connect()
            try:
                rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
                rows.reverse()
                return rows
            finally:
                conn.close()

    def query_events(self, hours: Optional[float] = 24.0, category: str = "ALL", limit: int = 200) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if hours is not None:
            clauses.append("ts >= ?")
            params.append(time.time() - hours * 3600.0)
        if category and category != "ALL":
            clauses.append("category = ?")
            params.append(category)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM event_logs {where} ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            conn = self._connect()
            try:
                return [dict(r) for r in conn.execute(sql, params).fetchall()]
            finally:
                conn.close()

    def get_summary(self, hours: Optional[float] = 24.0) -> Dict[str, Any]:
        rows = self.query_telemetry(hours=hours, limit=2000)
        events = self.query_events(hours=hours, limit=500)
        if not rows:
            return {
                "water_pulses": 0,
                "soil_avg": 0.0,
                "soil_min": 0.0,
                "soil_max": 0.0,
                "temp_avg": 0.0,
                "temp_min": 0.0,
                "temp_max": 0.0,
                "error_count": 0,
                "mpu_count": 0,
                "sleep_count": 0,
                "row_count": 0,
            }
        soils = [float(r["soil_pct"]) for r in rows]
        temps = [float(r["temp_c"]) for r in rows]
        return {
            "water_pulses": sum(1 for e in events if e["category"] == "WATERING"),
            "soil_avg": sum(soils) / len(soils),
            "soil_min": min(soils),
            "soil_max": max(soils),
            "temp_avg": sum(temps) / len(temps),
            "temp_min": min(temps),
            "temp_max": max(temps),
            "error_count": sum(1 for e in events if e["category"] == "ERROR"),
            "mpu_count": sum(1 for e in events if e["category"] == "MPU"),
            "sleep_count": sum(1 for r in rows if r["power_state"] == "SLEEPING"),
            "row_count": len(rows),
        }

    def export_csv(self, out_path: Path, hours: Optional[float] = 24.0, event_tag: str = "ALL") -> int:
        rows = self.query_telemetry(hours=hours, event_tag=event_tag, limit=10000)
        if not rows:
            return 0
        cols = list(rows[0].keys())
        with out_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=cols)
            writer.writeheader()
            writer.writerows(rows)
        return len(rows)

    def export_json(self, out_path: Path, hours: Optional[float] = 24.0, event_tag: str = "ALL") -> int:
        rows = self.query_telemetry(hours=hours, event_tag=event_tag, limit=10000)
        out_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        return len(rows)

    def get_storage_stats(self) -> Dict[str, Any]:
        """Return database filename, size in MB, and row counts."""
        size_mb = round(self.db_path.stat().st_size / (1024.0 * 1024.0), 2) if self.db_path.exists() else 0.0
        with self._lock:
            conn = self._connect()
            try:
                tel_cnt = int(conn.execute("SELECT COUNT(*) FROM telemetry_logs").fetchone()[0])
                evt_cnt = int(conn.execute("SELECT COUNT(*) FROM event_logs").fetchone()[0])
            finally:
                conn.close()
        return {
            "db_name": self.db_path.name,
            "size_mb": size_mb,
            "telemetry_count": tel_cnt,
            "event_count": evt_cnt,
        }

    def vacuum_and_prune(self, retention_days: int = 30) -> int:
        """Delete rows older than retention_days and run SQLite VACUUM."""
        cutoff = time.time() - max(1, int(retention_days)) * 86400.0
        with self._lock:
            conn = self._connect()
            try:
                c1 = conn.execute("DELETE FROM telemetry_logs WHERE ts < ?", (cutoff,)).rowcount or 0
                c2 = conn.execute("DELETE FROM event_logs WHERE ts < ?", (cutoff,)).rowcount or 0
                conn.commit()
                conn.execute("VACUUM")
                return int(c1 + c2)
            finally:
                conn.close()

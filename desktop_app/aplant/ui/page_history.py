"""Trang 2 — Kho Dữ Liệu Lịch Sử (SQLite Explorer) matching Figma 02B."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..database import PlantDatabase
from ..theme import get_tokens
from .widgets import LiveHistoryChart, make_card, repolish


class HistoryPage(QWidget):
    """SQLite Explorer with event filter chips, time range, summary KPIs, dual-lane chart, and CSV/JSON export."""

    def __init__(self, db: PlantDatabase, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.theme_mode = "light"
        self.filter_tag = "ALL"
        self.hours: Optional[float] = 24.0
        self.lane2_metric = "light_lux"

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(12)

        # 2.1 Filter & Export Bar
        bar = make_card()
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(6)
        lbl_f = QLabel("LỌC:")
        lbl_f.setProperty("mono", "true")
        lbl_f.setStyleSheet("font-size: 10.5px; font-weight: 700;")
        bl.addWidget(lbl_f)

        self._filter_btns: Dict[str, QPushButton] = {}
        for fkey, flabel in (
            ("ALL", "Tất cả"),
            ("WATERING", "Tưới nước"),
            ("ERROR", "Cảnh báo / Lỗi"),
            ("MPU", "MPU-6050"),
            ("SLEEP", "Ngủ / Thức"),
        ):
            b = QPushButton(flabel)
            b.setProperty("pill", "true")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=fkey: self._set_filter(k))
            bl.addWidget(b)
            self._filter_btns[fkey] = b

        bl.addStretch(1)

        self._range_btns: Dict[str, QPushButton] = {}
        for rkey, hrs in (("1H", 1.0), ("24H", 24.0), ("7D", 168.0), ("30D", 720.0)):
            rb = QPushButton(rkey)
            rb.setProperty("pill", "true")
            rb.setCursor(Qt.PointingHandCursor)
            rb.clicked.connect(lambda _c=False, k=rkey, h=hrs: self._set_range(k, h))
            bl.addWidget(rb)
            self._range_btns[rkey] = rb

        btn_csv = QPushButton("Xuất CSV")
        btn_csv.setProperty("pill", "true")
        btn_csv.setProperty("variant", "botanical-tint")
        btn_csv.setCursor(Qt.PointingHandCursor)
        btn_csv.clicked.connect(lambda: self._export("csv"))

        btn_json = QPushButton("Xuất JSON")
        btn_json.setProperty("pill", "true")
        btn_json.setProperty("variant", "water-tint")
        btn_json.setCursor(Qt.PointingHandCursor)
        btn_json.clicked.connect(lambda: self._export("json"))

        bl.addWidget(btn_csv)
        bl.addWidget(btn_json)
        root.addWidget(bar)

        # 2.2 Summary KPI Strip
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)
        self._sum_cards: List[tuple[QLabel, QLabel, QLabel]] = []
        for title in ("TỔNG XUNG TƯỚI", "ĐỘ ẨM ĐẤT TB", "NHIỆT ĐỘ TRUNG BÌNH", "CHẠM & CẢNH BÁO"):
            c = make_card()
            cl = QVBoxLayout(c)
            cl.setContentsMargins(14, 10, 14, 10)
            cl.setSpacing(4)
            lt = QLabel(title)
            lt.setProperty("mono", "true")
            lt.setProperty("muted", "true")
            lt.setStyleSheet("font-size: 10px; font-weight: 700;")
            lv = QLabel("--")
            lv.setProperty("mono", "true")
            lv.setStyleSheet("font-size: 17px; font-weight: 700;")
            ls = QLabel("--")
            ls.setProperty("secondary", "true")
            ls.setStyleSheet("font-size: 10.5px;")
            cl.addWidget(lt)
            cl.addWidget(lv)
            cl.addWidget(ls)
            kpi_row.addWidget(c, 1)
            self._sum_cards.append((lt, lv, ls))
        root.addLayout(kpi_row)

        # 2.3 Multi-Sensor Correlation Chart Card
        ch_card = make_card()
        ch_lay = QVBoxLayout(ch_card)
        ch_lay.setContentsMargins(14, 10, 14, 10)
        ch_lay.setSpacing(8)
        ch_hdr = QHBoxLayout()
        ch_t = QLabel("ĐỒ THỊ ĐỐI CHIẾU CẢM BIẾN")
        ch_t.setProperty("sectionTitle", "true")
        ch_hdr.addWidget(ch_t)
        ch_hdr.addStretch(1)

        self._lane_btns: Dict[str, QPushButton] = {}
        for mkey, mlabel in (("soil_pct", "Ẩm đất %"), ("temp_c", "Nhiệt độ °C"), ("light_lux", "Ánh sáng Lux"), ("press_hpa", "Áp suất hPa")):
            lb = QPushButton(mlabel)
            lb.setProperty("pill", "true")
            lb.setCursor(Qt.PointingHandCursor)
            lb.clicked.connect(lambda _c=False, mk=mkey: self._set_chart_metric(mk))
            ch_hdr.addWidget(lb)
            self._lane_btns[mkey] = lb
        ch_lay.addLayout(ch_hdr)

        self.chart = LiveHistoryChart()
        self.chart.setMinimumHeight(185)
        self.chart.setMaximumHeight(210)
        ch_lay.addWidget(self.chart)
        root.addWidget(ch_card)

        # 2.4 SQLite Table
        tbl_card = make_card()
        tl = QVBoxLayout(tbl_card)
        tl.setContentsMargins(14, 10, 14, 10)
        tl.setSpacing(8)
        tl_hdr = QHBoxLayout()
        self.lbl_tbl_title = QLabel("NHẬT KÝ BẢN GHI SQLITE (telemetry_logs)")
        self.lbl_tbl_title.setProperty("sectionTitle", "true")
        btn_refresh = QPushButton("↻ Làm mới")
        btn_refresh.setProperty("pill", "true")
        btn_refresh.setCursor(Qt.PointingHandCursor)
        btn_refresh.clicked.connect(self.refresh_data)
        tl_hdr.addWidget(self.lbl_tbl_title)
        tl_hdr.addStretch(1)
        tl_hdr.addWidget(btn_refresh)
        tl.addLayout(tl_hdr)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels([
            "Thời gian", "Ẩm đất", "Nhiệt độ", "Ẩm khí", "Ánh sáng", "Áp suất", "Tư thế / Bơm", "Sự kiện",
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.verticalHeader().setVisible(False)
        tl.addWidget(self.table, 1)
        root.addWidget(tbl_card, 1)

        self._set_filter("ALL")
        self._set_range("24H", 24.0)
        self._set_chart_metric("soil_pct")

    def set_theme(self, mode: str) -> None:
        self.theme_mode = mode
        self.chart.set_theme(mode)

    def _set_filter(self, key: str) -> None:
        self.filter_tag = key
        for k, b in self._filter_btns.items():
            b.setProperty("variant", "water-tint" if k == key else "neutral")
            repolish(b)
        self.refresh_data()

    def _set_range(self, key: str, hours: float) -> None:
        self.hours = hours
        for k, b in self._range_btns.items():
            b.setProperty("variant", "water-tint" if k == key else "neutral")
            repolish(b)
        self.refresh_data()

    def _set_chart_metric(self, mkey: str) -> None:
        self.lane2_metric = mkey
        for k, b in self._lane_btns.items():
            b.setProperty("variant", "water-tint" if k == mkey else "neutral")
            repolish(b)
        self.refresh_data()

    def refresh_data(self) -> None:
        summary = self.db.get_summary(hours=self.hours)
        self._sum_cards[0][1].setText(f"{summary['water_pulses']} lần")
        self._sum_cards[0][2].setText(f"{summary['row_count']} bản ghi đã lưu")
        self._sum_cards[1][1].setText(f"{summary['soil_avg']:.0f}%")
        self._sum_cards[1][2].setText(f"Min {summary['soil_min']:.0f}% · Max {summary['soil_max']:.0f}%")
        self._sum_cards[2][1].setText(f"{summary['temp_avg']:.1f}°C")
        self._sum_cards[2][2].setText(f"{summary['temp_min']:.1f}°C – {summary['temp_max']:.1f}°C")
        self._sum_cards[3][1].setText(f"{summary['error_count']} lỗi · {summary['mpu_count']} chạm")
        self._sum_cards[3][2].setText(f"{summary['sleep_count']} chu kỳ ngủ")

        rows = self.db.query_telemetry(hours=self.hours, event_tag=self.filter_tag, limit=300)
        self.chart.set_series(rows, self.lane2_metric, 35)

        display_rows = list(reversed(rows))[:80]
        self.table.setRowCount(len(display_rows))
        for r_idx, r in enumerate(display_rows):
            ts_str = datetime.fromtimestamp(float(r["ts"])).strftime("%d/%m %H:%M:%S")
            vals = [
                ts_str,
                f"{float(r['soil_pct']):.0f}%",
                f"{float(r['temp_c']):.1f}°C",
                f"{float(r['air_hum_pct']):.0f}%",
                f"{float(r['light_lux']):.0f} lx",
                f"{float(r['press_hpa']):.0f} hPa",
                f"{r['pose_state']} · {r['pump_phase']}",
                str(r["event_tag"]),
            ]
            for c_idx, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(r_idx, c_idx, item)

    def _export(self, fmt: str) -> None:
        ext = "CSV (*.csv)" if fmt == "csv" else "JSON (*.json)"
        default_name = f"aplant_history.{fmt}"
        path_str, _ = QFileDialog.getSaveFileName(self, "Xuất dữ liệu SQLite", default_name, ext)
        if not path_str:
            return
        p = Path(path_str)
        cnt = self.db.export_csv(p, self.hours, self.filter_tag) if fmt == "csv" else self.db.export_json(p, self.hours, self.filter_tag)
        QMessageBox.information(self, "Xuất dữ liệu thành công", f"Đã xuất {cnt} bản ghi ra tệp:\n{p}")

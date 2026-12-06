# A.Plant — Giao diện Chuyên biệt Cảm biến Độ ẩm Đất & Hiệu chuẩn 2 Điểm

Ứng dụng Desktop (Python + Tkinter + `pyserial`) dành riêng cho phân hệ **Cảm biến Độ ẩm Đất Điện dung v1.0** trong hệ thống **Smart Plant Companion (`A.Plant`)**, đồng bộ 100% với firmware hợp nhất **`APLANT_UNIFIED_v2.0`** ([prototype/firmware/src/main.cpp](file:///d:/A.Plant/prototype/firmware/src/main.cpp)).

---

## 1. Sơ đồ kết nối phần cứng (ESP32-S3)

| Tín hiệu Cảm biến Điện dung v1.0 | Chân ESP32-S3 | Thông số kỹ thuật |
| :--- | :--- | :--- |
| **`VCC`** | **`3V3`** | Điện áp tham chiếu 3.3V (tránh cắm 5V làm sai dải ADC) |
| **`GND`** | **`GND`** | Mass chung hệ thống |
| **`AOUT`** | **`GPIO 3` (`ADC1_CH2`)** | ADC 12-bit (`0..4095`), lọc trung bình trượt **16 mẫu (`10 Hz`)** |

> **Đặc tuyến ngược:** Độ ẩm càng cao thì điện dung bản cực tăng → điện áp ngõ ra **`mV` và `Raw ADC` càng GIẢM**. Do đó luôn phải có **`Mốc Khô 0% (soil_dry_adc)` > `Mốc Ướt 100% (soil_wet_adc)`**.

---

## 2. Giao thức giao tiếp Serial (`APLANT_UNIFIED_v2.0`, 115200 baud)

### Gói dữ liệu ESP32 → PC
- **`TEL:{...}`** *(mặc định `500 ms`, chỉnh nóng `100..10000 ms` qua `TEL_MS:`)*:
  - `soil_pct` (`%`), `soil_adc` (`0..4095`, đã qua lọc MA16), `soil_mv` (`mV`), `soil_dry_adc`, `soil_wet_adc`, `threshold_pct`, `tank_ok`, `pump_on`, `pump_phase`, `pump_mode`, `consecutive_cycles`, `daily_cycles`, `err_codes`, `uptime_ms`.
- **`EVT:{...}`**: nhận sự kiện tức thời (`SOIL_DRY`, `TANK_EMPTY`, `WATERING_FAULT_ERROR`, ...).
- **`ACK:{...}`**: xác nhận phản hồi lệnh (`CAL_DRY`, `CAL_WET`, `THRESH`, `TEL_MS`, `INFO`, `NVS_RESET`).

### Lệnh điều khiển PC → ESP32
| Lệnh | Tác dụng | Lưu Flash NVS (`aplant`) |
| :--- | :--- | :---: |
| `CAL_DRY` | Chốt `gSoilAdc` hiện tại làm mốc **Khô 0%** (`soilDryAdc`) | Key `"dry"` |
| `CAL_WET` | Chốt `gSoilAdc` hiện tại làm mốc **Ướt 100%** (`soilWetAdc`) | Key `"wet"` |
| `THRESH:<10..85>` | Cập nhật ngưỡng độ ẩm đất tự tưới (`%`) | Key `"thr"` |
| `TEL_MS:<100..10000>` | Đổi chu kỳ gửi telemetry (`100 ms` giúp hiệu chuẩn nhạy hơn) | RAM |
| `TEL_NOW` | Yêu cầu ESP32 gửi ngay 1 gói `TEL:{...}` | — |
| `INFO` / `PING` | Kiểm tra phiên bản FW, chân GPIO, kết nối | — |
| `NVS_RESET` | Đặt lại mốc đất `3200 / 1100` *(lưu ý: xóa luôn offset `MPU6050` trong NVS)* | Toàn bộ namespace `"aplant"` |

---

## 3. Quy trình Hiệu chuẩn 2 Điểm chuẩn xác

1. **Kết nối hoặc Giả lập:** Chọn đúng cổng `COM` (`115200` baud) → nhấn **Kết nối** (hoặc dùng chế độ **Giả lập** tích hợp sẵn để thử nghiệm).
2. **Bật tốc độ lấy mẫu nhanh:** Trong tab **Hiệu chuẩn 2 điểm (Wizard)**, bấm **`⚡ Bật nhanh 100 ms`** để bộ phân tích độ ổn định (`σ`) phản hồi nhanh.
3. **Bước 1 — Chốt mốc KHÔ 0% (`CAL_DRY`):**
   - Lau thật khô đầu dò hoặc giữ đầu dò ngoài không khí sạch.
   - Chờ thanh độ ổn định báo **ỔN ĐỊNH (`σ <= 12 ADC`)**, bấm **`Chờ ổn định & Chốt Khô 0%`** (hoặc **`Chốt ngay CAL_DRY`**).
4. **Bước 2 — Chốt mốc ƯỚT 100% (`CAL_WET`):**
   - Nhúng phần bản đo vào cốc nước sạch hoặc đất bão hòa nước **tới vạch giới hạn (không để ngập phần linh kiện điện tử trên đầu mạch)**.
   - Chờ ổn định vài giây rồi bấm **`Chờ ổn định & Chốt Ướt 100%`** (UI sẽ cảnh báo nếu `ADC` mới không nhỏ hơn mốc Khô ít nhất `150 ADC`).
5. **Bước 3 — Kiểm chứng & Chấm điểm:**
   - Kiểm tra điểm **LIVE** trên đồ thị **Đường đặc tuyến ngược** và thanh chấm điểm Span (`≥ 1000 ADC` là Rất tốt).
   - Lưu bộ thông số thành **Hồ sơ đất (`profiles.json`)** nếu muốn dùng lại cho nhiều loại giá thể khác nhau, và cài **Ngưỡng tự tưới (`THRESH`)**.
   - Bấm **`✓ Đang lấy mẫu 100 ms`** để trả về `500 ms` mặc định khi hoàn tất.

---

## 4. Cài đặt & Khởi chạy

```powershell
pip install -r d:\A.Plant\soil_moisture_ui\requirements.txt
python d:\A.Plant\soil_moisture_ui\main.py
```

Hoặc nhấp đúp **`run_ui.bat`** trong thư mục `d:\A.Plant\soil_moisture_ui`.  
Để mở ở trạng thái chờ cổng COM thật (tắt Giả lập lúc khởi động):

```powershell
python d:\A.Plant\soil_moisture_ui\main.py --no-sim
```

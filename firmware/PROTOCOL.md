# Firmware Hợp Nhất ESP32-S3 (`APLANT_UNIFIED_v2.2` — USB Serial + Wi-Fi Hotspot TCP :9000)

Project PlatformIO tại `d:\A.Plant\firmware` dành cho **`ESP32-S3-WROOM-1-N16R8 DevKitC-1`** (16MB QIO Flash + 8MB Octal PSRAM), chạy song song **USB Serial (`115200` baud)** và **Wi-Fi STA TCP Client (`:9000` tự dò IP Gateway `192.168.137.1` của Mobile Hotspot Laptop)**, tương thích ngược 100% với `desktop_app`, `prototype`, `test_ui.py`.

---

## 1. Sơ đồ chân phần cứng (An toàn Wi-Fi + Octal PSRAM)

### Hàng chân bên TRÁI (`ESP32-S3-DevKitC-1`)
| Ngoại vi | Tín hiệu | GPIO | Pin header | Ghi chú |
| :--- | :--- | :--- | :--- | :--- |
| **Micro INMP441** (`I2S_NUM_0` RX) | `WS / SCK / SD` | **`4 / 5 / 6`** | Pin 4 / 5 / 6 | `L/R → GND` |
| **Loa MAX98357A** (`I2S_NUM_1` TX) | `LRCLK / BCLK / DIN / SD` | **`15 / 16 / 17 / 18`** | Pin 8 / 9 / 10 / 11 | `SD=LOW` mặc định khi boot |
| **I2C Bus 0** (`Wire`, 400kHz) | `SDA / SCL` | **`11 / 12`** *(build_flags)* | Pin 15 / 16 *(tùy board)* | `OLED1`, `MPU6050`, `AHT20/BMP280`, `BH1750` (tín hiệu số, an toàn khi bật Wi-Fi) |
| **MPU6050** | `INT` | **`10`** | Pin 16 | Ngắt ngoài / đọc trạng thái |
| **Nguồn 5V** | `5VIN` | **`5VIN`** | Pin 21 | Nối đầu ra 5V từ `mini560` + tụ lọc `100µF–470µF` |

### Hàng chân bên PHẢI (`ESP32-S3-DevKitC-1`)
| Ngoại vi | Tín hiệu | GPIO | Pin header | Ghi chú |
| :--- | :--- | :--- | :--- | :--- |
| **Mass chung** | `GND` | **`GND`** | **Pin 44** *(lỗ trên cùng)* | Nối chung `GND` nguồn 5V/`mini560`/loa/bơm (**KHÔNG cắm Pin 43 `TX`!**) |
| **Độ ẩm đất điện dung** | Analog `A` | **`1`** (`ADC1_CH0`) | Pin 41 | An toàn tuyệt đối khi bật Wi-Fi |
| **I2C Bus 1** (`Wire1`, 400kHz) | `SDA / SCL` | **`41 / 42`** | Pin 38 / Pin 39 | `OLED2` (Mắt phải) |
| **Mực nước XKC-Y25** | Digital `OUT` | **`38`** | Pin 35 | Chia áp 5V → 3.3V nếu `OUT` xuất mức 5V |
| **Bơm mini 5V** | `CTRL` (`R1 → PC817`) | **`47`** | Pin 28 | Sạch, không glitch khi boot; khuyến nghị `R1 = 220Ω–330Ω` |
| **LED trạng thái** | `LED` | **`21`** | Pin 27 | Nháy heartbeat (`AUTO`) |

> Toàn bộ chân được kiểm tra compile-time bằng `static_assert` trong [`include/pin_config.h`](file:///d:/A.Plant/firmware/include/pin_config.h).

---

## 2. Giao thức Kết nối Dual-Transport (USB + Wi-Fi Hotspot TCP :9000) & An toàn P3

- **Wi-Fi STA → PC Hotspot:** Mặc định kết nối `DEFAULT_WIFI_SSID` (`"APlant_Hotspot_2.4G"`) và tự nối TCP Client tới `WiFi.gatewayIP()` (thường `192.168.137.1`) cổng **`9000`**.
- **Cấu hình Wi-Fi không cần nạp lại code:**
  - `WIFI_CFG:<ssid>|<pass>|<host>|<port>` (để `<host>` là `AUTO` hoặc rỗng để tự dò Gateway; lưu Flash NVS).
  - `WIFI_ENABLE:<0|1>`, `WIFI_STATUS`, `WIFI_RECONNECT`.
- **4 Lớp khóa an toàn Thủy lợi P3:**
  1. Cạn bình `XKC-Y25` (`ERR_TANK_EMPTY = 0x0100`).
  2. Chậu nghiêng `> 45°` hoặc lật ngược `180°` (`CRITICAL_TILT` tự gọi `ESTOP` ngay lập tức).
  3. Độ ẩm đất `>= 80%` (`ERR_OVERWATER = 0x0400`, tự hủy xung chống úng rễ).
  4. Quá `max_cycles` chu kỳ liên tiếp không tăng ẩm (`ERR_WATER_FAULT = 0x0200`).
- **Lệnh đồng bộ cấu hình & trạng thái mới (`v2.2`):**
  - `WATER_CFG:<pulse_ms>:<soak_ms>:<max_cycles>` / `PULSE_MS:<ms>` / `SOAK_MS:<ms>` / `MAX_CYCLES:<1..10>`
  - `SLEEP_CFG:<auto_dark_0_1>:<dark_lux>:<wake_sens_10_100>`
  - `ISLAND_SYNC:ON` / `ISLAND_SYNC:OFF`
  - `OLED_FLIP:<0|1>:<0|1>`

---

## 3. Lệnh test nhanh qua USB Serial (`115200` baud) / TCP `:9000`

- `PING` / `INFO` / `I2C_SCAN` / `TEL_NOW` / `WIFI_STATUS` — Kiểm tra kết nối, RAM/PSRAM, cảm biến I2C & IP Hotspot
- `OLED_TEST` / `OLED_MODE:AUTO` / `EMO:HAPPY` / `OLED_FLIP:0:0` — Test 2 màn hình OLED
- `WATER:3` / `PUMP:PULSE:1000` / `ESTOP` / `WATER_RESET` — Test bơm mini 5V & P3
- `CAL_DRY` / `CAL_WET` / `CAL_MPU` — Hiệu chuẩn độ ẩm đất và góc nghiêng 0° MPU6050
- `MIC_REC:2` / `MIC_WAVE:ON` — Test micro INMP441
- `SPK_SD:HIGH` rồi `SPK_TONE:880:300` — Test loa MAX98357A (`SPK_SD:LOW` để tắt lại)

---

## 4. Lệnh Biên dịch & Nạp qua USB

```powershell
# Biên dịch kiểm tra
C:\Users\DuyTruong\.platformio\penv\Scripts\pio.exe run -d d:\A.Plant\firmware -e esp32s3_usb_cdc

# Nạp qua cổng Native USB OTG (mặc định)
C:\Users\DuyTruong\.platformio\penv\Scripts\pio.exe run -d d:\A.Plant\firmware -e esp32s3_usb_cdc -t upload

# Hoặc nạp qua cổng UART (CH340/CP2102)
C:\Users\DuyTruong\.platformio\penv\Scripts\pio.exe run -d d:\A.Plant\firmware -e esp32s3_uart -t upload

# Mở Serial Monitor xem trực tiếp TEL:/ACK:/EVT:
C:\Users\DuyTruong\.platformio\penv\Scripts\pio.exe device monitor -d d:\A.Plant\firmware -b 115200
```

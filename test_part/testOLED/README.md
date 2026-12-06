# A.Plant — Firmware & UI Test 2× OLED (ESP32 thường 30 chân)

Thư mục độc lập dùng để nạp test trên **ESP32 DevKit v1 (30 chân, ESP32-WROOM-32)** với **2 màn hình OLED 128×64 (SSD1309 / SSD1306) có cùng địa chỉ I2C `0x3C`**.

## 1. Sơ đồ nối dây (4 chân I2C — 2 Bus độc lập)

| Màn hình | Bus ESP32 | Địa chỉ I2C | SDA | SCL | Nguồn |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **OLED Trái** | `Wire` (I2C0) | `0x3C` | **GPIO 21** | **GPIO 22** | `3.3V` / `GND` |
| **OLED Phải** | `Wire1` (I2C1) | `0x3C` | **GPIO 25** | **GPIO 26** | `3.3V` / `GND` |

*(Cả 2 cặp chân `21/22` và `25/26` đều là GPIO an toàn trên board ESP32 30 chân, không đụng strapping pin hay Flash).*

## 2. Nạp Firmware (PlatformIO)

Mở thư mục `d:\A.Plant\testOLED` bằng VS Code (PlatformIO) hoặc chạy lệnh:

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d d:\A.Plant\testOLED -t upload
```

Khi nạp xong và cấp nguồn, cả 2 màn OLED sẽ tự sáng mắt **Aura Normal** ngay lập tức để báo mạch hoạt động.

## 3. Chạy UI chọn & test biểu cảm thực tế

Chạy file **`run_ui.bat`** (hoặc `python d:\A.Plant\testOLED\oled_test_ui.py`), trình duyệt sẽ mở tại `http://127.0.0.1:8765`:

1. Chọn đúng cổng **COM** của ESP32 30 chân → bấm **Kết nối** (đèn `OLED Trái` và `OLED Phải` sẽ sáng xanh).
2. Chọn 1 trong **6 Style** (`AURA`, `CYBER BOT`, `NEKO`, `OWL GALAXY`, `KITSUNE`, `STARLIGHT`) và bấm từng nút biểu cảm (hoặc dùng phím mũi tên `◀` / `▶`, nút **Tự chạy**).
3. Nếu một trong hai màn bị gắn ngược chiều trên breadboard, bấm nút **`L: 90°`** / **`R: 270°`** ngay trên UI để đảo chiều tức thời không cần nạp lại code.
4. Có thêm nút **Test khung L/R** (vẽ viền + chữ `L`/`R` và thanh đánh dấu cạnh trên), **Độ sáng (Contrast)**, **Đảo màu**, và **Tắt đen**.

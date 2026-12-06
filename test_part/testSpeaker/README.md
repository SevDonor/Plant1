# Bộ Công Cụ Test Loa I2S `MAX98357A` trên ESP32 Thường 30 Chân (`d:\A.Plant\testSpeaker`)

Thư mục độc lập gồm **firmware ESP32 thường 30 chân (`DOIT ESP32 DEVKIT V1 / ESP32-WROOM-32`)** và **giao diện test trực quan Python Tkinter** dùng để kiểm tra phần cứng mạch khuếch đại I2S **MAX98357A** + **Loa 4Ω/8Ω (1W–3W)**.

---

## 1. Sơ Đồ Chân Kết Nối (ESP32 Thường 30 Chân ↔ MAX98357A)

### Bảng nối dây chi tiết
| Chân trên `MAX98357A` | Chân trên `ESP32 30 chân` | GPIO | Bắt buộc? | Ghi chú |
| :--- | :--- | :---: | :---: | :--- |
| **`BCLK`** | **`D26`** | `GPIO 26` | Bắt buộc | Xung nhịp Bit Clock I2S |
| **`LRC`** *(LRCLK / WS)* | **`D25`** | `GPIO 25` | Bắt buộc | Xung chọn kênh Trái/Phải I2S |
| **`DIN`** | **`D22`** | `GPIO 22` | Bắt buộc | Dữ liệu âm thanh I2S từ ESP32 |
| **`SD`** *(SD_MODE)* | **`D27`** | `GPIO 27` | Tùy chọn | Có thể **để trống** (loa vẫn bật). Nếu nối vào `D27`, UI bật/tắt tiếng (`FLOAT / HIGH / LOW`) được trực tiếp |
| **`GAIN`** | *Để trống* | — | Tùy chọn | **Để trống** = `9 dB` (khuyên dùng) · Nối **`GND`** = `12 dB` (to nhất) · Nối **`VIN`** = `6 dB` (nhỏ hơn) |
| **`VIN`** *(VCC)* | **`VIN` (5V)** | — | Bắt buộc | Khuyến nghị dùng **`VIN` (5V)** từ cổng USB để loa 3W kêu to, không sụt áp. *(Có thể dùng `3V3` nếu chỉ test âm nhỏ)* |
| **`GND`** | **`GND`** | — | Bắt buộc | Mass chung |
| **Cọc `+` / `-`** *(Terminal xanh)* | **Loa 4Ω 3W / 8Ω 1–3W** | — | Bắt buộc | Nối trực tiếp 2 dây loa vào cọc `+` và `-` trên module MAX98357A |

### Sơ đồ chân trực quan trên board ESP32 30 chân (cổng USB ở dưới)

```text
                      ┌───────────────────────────┐
                      │      ESP32-WROOM-32       │
                      │     (Loại thường 30P)     │
                      ├───────────────┬───────────┤
                 EN   │ 1          30 │ D23       │
                 VP   │ 2          29 │ D22  ─────┼────► MAX98357A [DIN]
                 VN   │ 3          28 │ TX0       │
                D34   │ 4          27 │ RX0       │
                D35   │ 5          26 │ D21       │
                D32   │ 6          25 │ D19       │
                D33   │ 7          24 │ D18       │
   [LRC]  ◄───── D25  │ 8          23 │ D5        │
   [BCLK] ◄───── D26  │ 9          22 │ TX2 (17)  │
   [SD]*  ◄───── D27  │ 10         21 │ RX2 (16)  │
                D14   │ 11         20 │ D4        │
                D12   │ 12         19 │ D2 (LED)  │
                D13   │ 13         18 │ D15       │
   [GND]  ◄───── GND  │ 14         17 │ GND       │
   [VIN]  ◄───── VIN  │ 15   USB   16 │ 3V3       │
                      └──────┴─┴──────┘───────────┘

   * Ghi chú:
     - Các chân D25, D26, D27, GND, VIN nằm liền kề bên trái board, cắm breadboard rất gọn.
     - Tránh hoàn toàn các chân strapping (GPIO 0, 2, 12, 15) và các chân chỉ đọc (GPIO 34–39).
     - Không nối 2 dây loa xuống GND! Đầu ra MAX98357A là cầu H (BTL), chỉ nối trực tiếp vào 2 cực (+) (-) của loa.
```

---

## 2. Cách Nạp Code & Mở Giao Diện Test UI

### Bước 1: Cài thư viện Python (chỉ cần `pyserial`)
```powershell
pip install -r d:\A.Plant\testSpeaker\requirements.txt
```

### Bước 2: Nạp firmware xuống ESP32 30 chân (PlatformIO)
```powershell
C:\Users\DuyTruong\.platformio\penv\Scripts\pio.exe run -d d:\A.Plant\testSpeaker -e esp32_30pin -t upload
```
*(Nếu cần chỉ định cổng COM, thêm `--upload-port COMx`. Với một số board ESP32 30 chân đời cũ, giữ nút `BOOT` khoảng 1–2 giây khi thấy chữ `Connecting...` rồi thả ra.)*

### Bước 3: Mở giao diện Test Loa
- Nhấp đúp **[run_ui.bat](file:///d:/A.Plant/testSpeaker/run_ui.bat)**
- Hoặc chạy lệnh:
  ```powershell
  python d:\A.Plant\testSpeaker\speaker_test_ui.py
  ```

---

## 3. Tính Năng Trên Giao Diện Test UI

1. **Phát tín hiệu chuẩn (Tone / Sweep / Noise):**
   - Chọn 4 dạng sóng: **Sin**, **Vuông**, **Tam giác**, **Nhiễu trắng** (kiểm tra rè màng loa).
   - Chọn kênh xuất: **Cả 2 (L+R)**, **Trái (L)**, **Phải (R)** để kiểm tra chế độ trộn kênh của MAX98357A.
   - Chỉnh tần số (`80–6000 Hz`), thời lượng (`0.1–10s`), âm lượng (`0–100%`) và **Quét tần số 100→4000 Hz**.
2. **5 giai điệu mẫu tích hợp sẵn trong ESP32:** `Khởi động`, `Đô-Rê-Mi`, `Ding-Dong`, `A.Plant Vui`, `Cảnh báo`.
3. **Phát file `.wav` từ máy tính (nạp vào RAM ESP32 — phát mượt không vấp):**
   - Chọn bất kỳ file `.wav` nào (ví dụ trong `d:\A.Plant\prototype\sounds`), UI tự động chuyển về Mono 16-bit (`16 kHz` tối đa ~4s hoặc `8 kHz` tối đa ~8s), nạp lên RAM ESP32 rồi phát trực tiếp bằng DMA I2S.
4. **Công cụ chẩn đoán phần cứng:**
   - Chuyển nhanh chế độ chân `SD` (`FLOAT / HIGH / LOW`), đổi `Sample Rate`, và nút **⇄ Đảo chân BCLK ↔ LRC** (test nhanh nếu lỡ cắm nhầm 2 dây clock mà không cần rút dây).

---

## 4. Khắc Phục Sự Cố Thường Gặp

| Hiện tượng | Nguyên nhân thường gặp | Cách xử lý |
| :--- | :--- | :--- |
| **Loa im hoàn toàn** | Nhầm dây `BCLK` và `LRC`, hoặc `SD` đang ở mức `LOW` | Bấm **`SD: FLOAT`** và thử bấm **`⇄ Đảo BCLK ↔ LRC`** ngay trên UI |
| **Loa kêu nhỏ hoặc rè khi tăng âm lượng** | Cấp nguồn `3.3V` hoặc cáp USB sụt áp khi loa 4Ω 3W ăn dòng lớn | Cấp **`VIN (5V)`** cho MAX98357A, thử giảm âm lượng xuống `50–70%` hoặc nối `GAIN` vào `VIN` (6 dB) |
| **Loa kêu tạch tạch / tiếng xè** | Lỏng dây `GND` chung hoặc dây `DIN` (`GPIO 22`) cắm sai chân | Kiểm tra lại dây `GND` chung giữa ESP32 và MAX98357A và dây `D22 → DIN` |
| **Nạp code báo lỗi kết nối** | Board ESP32 30 chân chưa tự vào Bootloader | Giữ nút **`BOOT`** trên ESP32 khi PlatformIO hiện `Connecting........`, thả ra khi bắt đầu nạp `%` |

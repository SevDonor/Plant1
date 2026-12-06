# Bộ Công Cụ Test Chuyên Sâu Micro INMP441 & Python Speech-to-Text (`d:\A.Plant\testMicro`)

Thư mục độc lập dùng để **kiểm tra phần cứng Micro số I2S `INMP441` (trên ESP32-S3)** và **Mic Máy Tính (Windows)**, xem **3 biểu đồ sóng âm trực tiếp**, **nghe lại đoạn thu qua Loa PC** và **chuyển giọng nói thành văn bản tiếng Việt** bằng cả `Google Speech Recognition` lẫn `Faster-Whisper Offline`.

---

## 1. Tại sao bản này giải quyết triệt để lỗi "không nghe được gì"?
- **Thu âm Lossless vào RAM/PSRAM trên ESP32-S3 trước khi truyền Serial:**
  - Nếu stream trực tiếp âm thanh `16000 Hz 16-bit` thời gian thực qua cổng Serial ở `115200 baud` (chỉ tải được tối đa `~11.5 KB/s` trong khi âm thanh thô là `32 KB/s`, Base64 là `43 KB/s`), `75%` mẫu âm thanh sẽ bị rớt làm méo tiếng hoàn toàn khiến STT không nhận ra chữ.
  - Firmware trong `testMicro/src/main.cpp` thu âm **trực tiếp từ DMA I2S `16000 Hz` vào bộ nhớ RAM/PSRAM của ESP32-S3** (có sẵn bộ đệm `Pre-roll 300ms` không mất âm đầu câu), sau đó mới gửi nguyên vẹn 100% mẫu âm thanh lên Python → **Không bao giờ rớt mẫu dù chạy ở `115200 baud`!**
- **Nghe lại tận tai & Tự động khuếch đại (Auto-Normalize):**
  - Mọi đoạn thu đều được tự động khử DC, chuẩn hóa biên độ lên `85%`, lưu thành file `d:\A.Plant\testMicro\recordings\last_capture.wav` và cho phép bấm **`[🔊 Nghe lại đoạn vừa thu]`** ngay trên giao diện.

---

## 2. Cách nạp Firmware & Chạy Giao Diện

1. **Nạp firmware `testMicro` xuống ESP32-S3 (`COM9`):**
   ```powershell
   C:\Users\DuyTruong\.platformio\penv\Scripts\pio.exe run -d d:\A.Plant\testMicro -e esp32s3_usb_cdc -t upload --upload-port COM9
   ```
2. **Mở giao diện Test Micro & STT:**
   Nhấp đúp vào **[run_micro_ui.bat](file:///d:/A.Plant/testMicro/run_micro_ui.bat)** (hoặc chạy `d:\A.Plant\prototype\.venv\Scripts\python.exe d:\A.Plant\testMicro\micro_stt_ui.py`).

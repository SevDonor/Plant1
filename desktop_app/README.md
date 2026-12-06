# Smart Plant Companion — A.Plant Desktop v2

Ứng dụng Desktop thiết kế mới hoàn toàn theo bản **Figma Page `02` (`Plant`)**, hỗ trợ đầy đủ **Light / Dark tokens**, **SQLite WAL**, **Wi-Fi Hotspot TCP (`:9000`) / USB Serial / Giả lập**, **AI Mầm Xanh** và **Cầu nối đồng bộ `Island` Tri-Sync (`127.0.0.1:18420`)**.

## Chạy ứng dụng
```powershell
cd D:\A.Plant\desktop_app
.\.venv\Scripts\python.exe main.py
```
Hoặc chạy trực tiếp tệp `run_desktop.bat`.

## Đồng bộ mắt lên `Island`
Thêm 1 dòng vào cuối `D:\A.Plant\Island\src\index.html` (trước `</body>`) trỏ tới `island_bridge_client/aplant-sync.js`, sau đó bấm **🔗 Đưa lên Island** trên giao diện.

# Flow Film Studio — Đài Chế Tác Phim Lẻ A–Z & Phim Bộ Nhiều Tập (Google Flow × Chrome DevTools MCP)

**Flow Film Studio** là hệ thống sản xuất phim điện ảnh & hoạt hình 3D tự động khép kín từ ý tưởng văn bản sang thành phẩm `.MP4` (kèm nhạc nền, thẻ tiêu đề, phụ đề `.SRT`), điều khiển trực tiếp **Google Flow (Imagen + Veo)** và **Gemini** thông qua giao thức chuẩn **Chrome DevTools MCP (JSON-RPC 2.0 stdio)** — kèm chế độ **Mô Phỏng Offline (`mock`)** giúp kiểm thử toàn bộ đường ống dựng phim ngay cả khi không có kết nối mạng.

---

## 1. Kiến Trúc Hệ Thống 3 Tầng

```text
flow_film_studio/
├── main.py                     # CLI Entrypoint (--port, --host, --no-ui, --mock) & App Window Launcher
├── run_studio.bat              # Khởi chạy nhanh 1-click trên Windows (UTF-8)
├── requirements.txt            # Thư viện gọn nhẹ: starlette, uvicorn, numpy, Pillow, imageio-ffmpeg
└── studio/
    ├── config.py               # Cấu hình đường dẫn, cổng mặc định (8877) & bộ chọn DOM Google Flow
    ├── events.py               # EventHub đa luồng + bất đồng bộ phát luồng SSE thời gian thực
    ├── db.py                   # Cơ sở dữ liệu SQLite WAL lưu trữ Phim lẻ, Phim bộ, Cảnh quay, Đa hồ sơ & Hàng đợi
    ├── mcp_devtools.py         # MCP JSON-RPC 2.0 Client gọi `npx chrome-devtools-mcp@latest`, hỗ trợ Proxy & Ẩn cửa sổ (-32000)
    ├── google_flow.py          # Bộ điều khiển Google Flow (Crop modal, đa hồ sơ song song, Quota failover) & Gemini Web/API/Mock
    ├── speech_qc.py            # AI Acoustic/ASR QC kiểm tra clip câm/lệch giọng/trôi voiceprint & tự quay lại tối đa 3 lần
    ├── queue_service.py        # StudioQueue hàng đợi qua đêm, DiskGuard, NetWatch tự chờ mạng & dọn file tạm
    ├── dramaturgy.py           # Biên kịch điện ảnh, Ngân sách cảnh 8s, Khóa giọng Bắc/Nam, Linter Xưng hô, Né lỗi chính sách & Trục 180°
    ├── postprod.py             # Hậu kỳ FFmpeg (NVENC/libx264), Nhạc nền đa nhạc cụ (Pad + FM Rhodes + Karplus-Strong + Reverb)
    ├── film_service.py         # Động cơ sản xuất Phim Lẻ A–Z (5 giai đoạn song song + Batch regen)
    ├── series_service.py       # Động cơ Phim Bộ Nhiều Tập (Kho nhân vật & Voiceprint chung, "Tập trước...", Cliffhanger)
    ├── server.py               # Máy chủ Starlette ASGI + REST API + SSE `/api/events` + Bảo vệ đường dẫn Media
    └── web/                    # Giao diện SPA Tiếng Việt phong cách 3D "Chưởng Thiên Huyền Lục"
        ├── index.html
        ├── style.css
        └── app.js
```

---

## 2. Cài Đặt & Khởi Chạy Nhanh

### Yêu cầu môi trường
- **Python 3.11+**
- **Node.js 18+ (`npx`)** *(chỉ bắt buộc khi dùng chế độ kết nối trình duyệt thật `Chrome DevTools MCP`)*
- **Google Chrome** hoặc **Microsoft Edge** trên Windows

### Cài đặt thư viện
```powershell
cd "flow_film_studio"
pip install -r requirements.txt
```

### Khởi chạy giao diện Studio
- **Cách 1 (Khuyên dùng trên Windows):** Nhấp đúp `run_studio.bat`
- **Cách 2 (Dòng lệnh chuẩn):**
  ```powershell
  python main.py
  ```
- **Chạy thử nghiệm chế độ Mô Phỏng Offline (`Mock`) không cần trình duyệt:**
  ```powershell
  python main.py --mock
  ```
- **Chạy máy chủ Headless (không tự mở cửa sổ UI):**
  ```powershell
  python main.py --host 127.0.0.1 --port 8877 --no-ui --mock
  ```

---

## 3. Kết Nối Chrome DevTools MCP Với Google Flow

Trong giao diện Studio, mở phân khu **⚡ Google Flow · Chrome DevTools MCP** và thực hiện 3 bước trực quan:

1. **Bấm `"1. Mở Chrome Đăng Nhập Google Flow"`**:
   - Studio khởi chạy Chrome với hồ sơ riêng tại `data/chrome_profile` và cổng gỡ lỗi `--remote-debugging-port=9222`, mở sẵn `https://labs.google/fx/tools/flow` và `https://gemini.google.com/app`.
   - **Lưu ý bảo mật:** Bạn tự đăng nhập tài khoản Google của mình trực tiếp trên cửa sổ Chrome vừa mở. Nếu gặp màn hình đăng nhập hoặc xác minh tài khoản, Studio sẽ dừng an toàn (`FlowAuthRequiredError`) và nhắc bạn hoàn tất thủ công trên trình duyệt — tuyệt đối không tự ý vượt qua hay can thiệp bước xác thực.
2. **Bấm `"2. Kết Nối Chrome DevTools MCP"`**:
   - Studio khởi chạy tiến trình `npx -y chrome-devtools-mcp@latest --browserUrl http://127.0.0.1:9222` qua chuẩn MCP JSON-RPC 2.0 và kiểm tra danh sách tab đang mở.
3. **Bấm `"3. Quét Snapshot Trang Flow (UID Inspector)"`**:
   - Đọc trực tiếp cây Accessibility (`uid`, `role`, `name`) trên trang Google Flow để xác minh các nút tạo dự án, tải ảnh tham chiếu (Ingredients), nhập prompt và nút Generate hoạt động chính xác.
   - Nếu Google Labs cập nhật nhãn giao diện, bạn có thể sửa ngay bảng **`flow_selectors`** trên giao diện và bấm **Lưu Bộ Chọn Flow** mà không cần chỉnh code.

---

## 4. Hướng Dẫn Sản Xuất Phim Lẻ A–Z (`Làm Phim Lẻ A–Z`)

1. Nhập **Tên phim**, **Ý tưởng cốt truyện**, chọn **Thời lượng**, **Tỷ lệ khung hình** (`16:9` Điện ảnh Ngang hoặc `9:16` Short Drama Dọc), **Độ phân giải** (`720p` / `1080p Full HD`), **Phong cách hình ảnh**, **Khóa giọng vùng miền** (`Miền Nam` / `Miền Trung (Huế)` / `Miền Bắc`), bật/tắt **⚡ Cold Open Hook 3s**, **Đốt phụ đề (Burn-in Subtitles)**, **Cắt gọn nhịp thoại (Tight Cut)**, chỉnh **Tốc độ nhịp phim Drama (`1.00x–1.20x`)** và **Tâm trạng nhạc nền BGM**.
2. Bấm **🎬 Tạo Dự Án Phim Lẻ**, sau đó bấm **⚡ Sản Xuất Trọn Gói A–Z** (hoặc bấm từng bước trên thanh tiến độ 5 giai đoạn):
   - **Bước 1 — Kịch bản & Xưng hô (`script`):** Tính ngân sách cảnh 8 giây, phân vai giọng nói tương phản cao độ/âm sắc cho nhân vật trùng giới tính & độ tuổi, lập **Bảng Xưng Hô Khóa Cứng** (`anh/em`, `ta/ngươi`, `con/bác`...), kiểm lỗi xưng hô trong từng câu thoại và khóa trục 180° (`Trái` / `Phải`).
   - **Bước 2 — Nhân vật & Đạo cụ (`refs`):** Sinh ảnh chân dung tham chiếu nhân vật và ảnh đạo cụ chuẩn để nạp làm Ingredients đồng nhất ngoại hình (hoặc bấm **📤 Tải ảnh** để dùng ảnh PNG/JPG riêng của bạn cho từng nhân vật/đạo cụ).
   - **Bước 3 — Khung hình đầu (`frames`):** Sinh Opening Frame cho từng cảnh với bố cục nhân vật đúng phía Trái/Phải đã khóa.
   - **Bước 4 — Clip thoại Veo (`clips`):** Quay clip 8 giây song song qua đa hồ sơ Chrome (tự xác nhận popup `Crop and Save`, dọn chip cũ, luân chuyển tài khoản khi cạn hạn mức/rate-limit, và dùng **AI Nghe Kiểm Tra Thoại (`speech_qc.py`)** tự quay lại tối đa 3 lần nếu clip bị câm hoặc lệch giọng).
   - **Bước 5 — Dựng phim (`render`):** Trích Cold Open Hook theo thời điểm bắt đầu thoại, chèn thẻ tiêu đề điện ảnh, dùng **🎵 Nhạc MP3/WAV riêng** hoặc nhạc nền đa nhạc cụ (**Pad + FM Rhodes + Karplus-Strong + Reverb** có audio ducking & `-16 LUFS`), dìm thoại nhiễu ở cảnh không thoại, tùy chọn đốt phụ đề RGBA & Tight Cut, và xuất file `.MP4` + `.SRT` kèm nút **📂 Mở Thư Mục**.
3. Trên lưới **Storyboard**, bạn có thể lọc cảnh (`Tất cả` / `Thiếu ảnh` / `Thiếu clip` / `Có thoại`), xem huy hiệu điểm **🎙 QC**, chọn hàng loạt cảnh lỗi/thiếu để bấm **✨ AI Sửa Né Lỗi & Quay Lại** hoặc **🔄 Quay Lại Đã Chọn**, hoặc nạp nhiều ý tưởng vào **📥 Hàng Đợi Qua Đêm (`StudioQueue`)** tự giám sát ổ đĩa (`DiskGuard`) & mạng (`NetWatch`).

> **Bảo mật Localhost:** Máy chủ xác thực `Host` cục bộ (`127.0.0.1`/`localhost`/`::1`), chặn yêu cầu CSRF cross-origin, che khóa `gemini_api_key` khi trả về UI/API và chỉ phục vụ media hợp lệ trong `OUTPUT_DIR`.

---

## 5. Hướng Dẫn Sản Xuất Phim Bộ Nhiều Tập (`Phim Bộ Nhiều Tập`)

1. Chuyển sang phân khu **🏮 Phim Bộ Nhiều Tập**, nhập **Ý tưởng xuyên suốt**, **Số tập**, **Thời lượng mỗi tập**, và (tùy chọn) điền đề cương tóm tắt riêng cho từng tập.
2. Bấm **⚡ Làm Cả Bộ Tự Động**:
   - **Series Bible:** Thiết lập câu hỏi kịch tính trung tâm, dàn nhân vật cố định, đạo cụ định danh, bảng xưng hô toàn bộ phim và kịch bản các tập — mỗi tập đều kết thúc bằng một **Cliffhanger Hook** gay cấn.
   - **Kho Nhân Vật & Đạo Cụ Chung (`output/<series_slug>/00_nhan_vat_dao_cu/`):** Sinh bộ ảnh tham chiếu chuẩn một lần duy nhất và tái sử dụng xuyên suốt mọi tập phim để nhân vật không bao giờ bị đổi mặt hay trang phục.
   - **Liên kết liên tập tự động:** Từ Tập 2 trở đi, hệ thống tự động trích các cảnh cao trào cuối Tập trước để dựng đoạn mở đầu **"Tập trước…"** và gắn thẻ kết **"Đón xem Tập tiếp theo…"** ở cuối tập.
3. Trên mỗi thẻ tập phim, bấm **🎬 Mở Storyboard Tập N** để chuyển thẳng vào bảng phân cảnh chi tiết của tập đó, xem trước video hoặc tinh chỉnh từng khung hình.

---

## 6. Kiểm Thử Tự Động

Chạy toàn bộ bộ kiểm thử đơn vị và tích hợp đầu-cuối (Dramaturgy, Hậu kỳ NumPy/Pillow/FFmpeg, MCP Client & Máy chủ E2E):

```powershell
pytest -q
```

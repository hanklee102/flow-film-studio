# Muse Studio / Hành Trình Studio 1.12.0 — Hệ Sinh Thái Làm Phim, Du Lịch & Bán Hàng A–Z

**Muse Studio / Hành Trình Studio** là hệ thống đài chế tác nội dung điện ảnh, phim du lịch tài liệu và video bán hàng viral hoàn chỉnh, tự động hoá khép kín từ ý tưởng hoặc file thu âm sang video `.MP4` chất lượng cao. Hệ thống sử dụng **Playwright Chromium** điều khiển trực tiếp nền tảng **Meta Muse (`https://muse.ai/`)** với khả năng vận hành đa hồ sơ trình duyệt cô lập, hỗ trợ proxy xoay vòng, chế độ chạy ẩn (`offscreen`), cùng bản quyền **Thương Mại Vĩnh Viễn · Mở Khóa Đầy Đủ (Zero DRM)**.

---

## 1. Kiến Trúc Hệ Sinh Thái 10 Phân Khu Chuyên Biệt

```text
flow_film_studio/
├── main.py                     # CLI Entrypoint & Single-Instance App Launcher
├── requirements.txt            # Thư viện: starlette, uvicorn, playwright, numpy, Pillow, imageio-ffmpeg
├── README.md                   # Tài liệu hướng dẫn sử dụng & kiến trúc
└── studio/
    ├── config.py               # Cấu hình: APP_NAME="Muse Studio", APP_VERSION="1.12.0", MUSE_URL="https://muse.ai/"
    ├── events.py               # EventHub đa luồng + bất đồng bộ SSE thời gian thực
    ├── db.py                   # Cơ sở dữ liệu SQLite WAL đa bảng (films, series, travel, specialty, proxies, media_library)
    ├── browser.py              # AccountBrowser: Playwright persistent context tại data/profiles/<acc_id>, patch Preferences
    ├── muse.py                 # MusePage: điều khiển muse.ai (composer root, ask, ask_json, generate_image, generate_video, mock)
    ├── film_service.py         # Động cơ sản xuất Phim Lẻ A–Z & Phim Bộ kết nối MusePage
    ├── series_service.py       # Động cơ Phim Bộ Nhiều Tập (Kho nhân vật chung 00_nhan_vat_dao_cu, cliffhanger)
    ├── travel_service.py       # Động cơ Hành Trình & Du Lịch (Destination Bible, Quả cầu 3D tọa độ, YouTube Package)
    ├── specialty_studios.py    # Động cơ Chiến Sử, Nông Trại & Bán Hàng Shopee/TikTok
    ├── proxy_manager.py        # ProxyManager: đo độ trễ latency socket, xoay vòng proxy, cấp cờ Chrome
    ├── postprod.py             # Hậu kỳ FFmpeg (NVENC/libx264), Nhạc nền Pad+FM, chuẩn hóa LUFS
    ├── server.py               # Máy chủ Starlette ASGI + REST API + SSE + Giao diện bóc tách gốc
    └── web/                    # Bộ giao diện gốc bóc tách hoàn chỉnh từ binary:
        ├── index.html          # SPA 10 tab điều hướng mở khóa hoàn toàn
        ├── style.css           # Bố cục chuẩn Muse Studio
        ├── theme.css           # Giao diện Dark/Light & hiệu ứng
        ├── travel.css / travel.js   # Module Hành Trình & Du Lịch
        ├── war.css / war.js         # Module Chiến Sử & Phim tài liệu voice
        ├── farm.css / farm.js       # Module Nông Thôn & Ẩm Thực Chữa Lành
        ├── dub.js                   # Module Lồng Tiếng Chuyên Nghiệp
        ├── app.js                   # Điều khiển trung tâm SPA
        └── i18n*.js                 # Bộ đa ngôn ngữ Tiếng Việt / Tiếng Anh
```

---

## 2. 10 Phân Khu Chức Năng Trên Giao Diện

1. **Hành Trình (`war`):**
   - Làm phim tài liệu du lịch từ voice MP3 hoặc kịch bản.
   - Thiết lập Destination Bible (tọa độ, khí hậu, phong tục).
   - Dựng phân cảnh B-Roll National Geographic (Flycam, Đời sống, Cảnh quan).
   - Quả cầu 3D định vị xoay theo tọa độ địa lý.
   - Xuất trọn gói YouTube Packaging: 5 tiêu đề kích thích nhấp chuột, mốc thời gian chương, thẻ SEO và prompt Thumbnail.
2. **Làm Phim (`film`):**
   - Phim lẻ kịch tính, hoạt hình 3D, short drama dọc 9:16 hoặc 16:9 điện ảnh.
   - Phim bộ nhiều tập dùng chung kho nhân vật và đạo cụ.
   - Khóa giọng Bắc / Nam, kiểm soát trục 180°, linter xưng hô chuẩn mực.
3. **Studio Tự Do (`studio`):**
   - Sinh ảnh tĩnh, sinh video clip ngắn 8s, chuyển ảnh sang video (Image-to-Video).
   - Quản lý tác vụ đơn lẻ, thử nghiệm prompt trực tiếp.
4. **Bán Hàng Shopee / TikTok (`aff`):**
   - Tự động bóc tách thông tin sản phẩm từ link Shopee/TikTok Shop.
   - Tạo video review giới thiệu công năng, kích thích mua sắm với tỷ lệ chuyển đổi cao.
   - Xuất sẵn caption và hashtag tối ưu SEO.
5. **Lồng Tiếng (`dub`):**
   - Biên tập danh sách nhân vật, điều phối giọng đọc theo từng câu thoại.
   - Kho giọng đọc đa dạng: Bắc/Nam, Nam/Nữ, già/trẻ.
6. **Phụ Đề (`srt`):**
   - Tạo, chỉnh sửa và đồng bộ phụ đề chuẩn thời gian `.SRT`.
   - Tùy chọn đốt phụ đề trực tiếp vào video (Burn-in RGBA).
7. **Thư Viện Media (`library`):**
   - Quản lý tập trung toàn bộ video MP4, ảnh PNG và âm thanh WAV thành phẩm.
   - Tích hợp trình phát video trực tiếp, kiểm tra dung lượng và 1-click mở thư mục trên File Explorer.
8. **Tài Khoản Muse (`accounts`):**
   - Quản lý đa tài khoản Meta Muse (`https://muse.ai/`).
   - Mỗi tài khoản chạy trong một profile Chromium riêng biệt tại `data/profiles/<id>`.
   - Cơ chế tự động patch `Default/Preferences` ngăn chặn thông báo khôi phục trang khi tắt ứng dụng.
   - Hỗ trợ chạy ẩn (`offscreen: -32000,-32000`) hoặc hiện cửa sổ trình duyệt thật để đăng nhập.
9. **Proxy & Định Tuyến (`proxies`):**
   - Thêm proxy HTTP / HTTPS / SOCKS5 kèm xác thực tài khoản.
   - Đo độ trễ (latency ping test) từng proxy hoặc toàn bộ danh sách.
   - Tự động xoay vòng proxy khỏe mạnh để tránh bị giới hạn IP.
10. **Cài Đặt & Nhật Ký Trực Tiếp (`settings`):**
    - Điều chỉnh cấu hình máy chủ, số luồng xử lý song song, mức âm lượng LUFS.
    - Xem luồng nhật ký sự kiện trực tiếp (SSE) và dọn dẹp bộ nhớ tạm an toàn.

---

## 3. Bản Quyền & Zero DRM

- Hệ thống được cấu hình mặc định ở trạng thái: **"Bản Thương Mại Vĩnh Viễn · Mở Khóa Đầy Đủ"**.
- Không giới hạn số lượng tài khoản Muse, không giới hạn luồng xử lý, không giới hạn tính năng.
- Không yêu cầu kích hoạt qua internet hay kết nối máy chủ bản quyền bên thứ ba.

---

## 4. Hướng Dẫn Khởi Chạy

### Cài đặt môi trường
- **Python 3.11+**
- **Google Chrome** hoặc **Microsoft Edge** trên Windows

```powershell
cd "c:\Users\Admin\Desktop\clone app\flow_film_studio"
pip install -r requirements.txt
playwright install chromium
```

### Khởi chạy ứng dụng
- **Chế độ bình thường:**
  ```powershell
  python main.py
  ```
- **Chế độ Mô Phỏng Offline (Mock Test — không cần mạng):**
  ```powershell
  python main.py --mock
  ```
- **Chạy máy chủ Headless (không tự bật cửa sổ trình duyệt):**
  ```powershell
  python main.py --host 127.0.0.1 --port 8877 --no-ui
  ```

Mở trình duyệt truy cập: `http://127.0.0.1:8877` để bắt đầu sáng tạo!

---

## 5. Động Cơ Bổ Trợ Phần Cứng & Dữ Liệu Địa Lý (Sprint 3)

- **Nhận Diện Giọng Nói Offline (sherpa-onnx ASR):**
  - Mô hình Zipformer tiếng Việt (`sherpa-onnx-zipformer-vi-int8`) và Silero VAD với cơ chế fallback tự động theo phổ năng lượng.
  - Endpoint: `GET /api/asr/status`, `POST /api/asr/transcribe`
- **Nâng Cấp Video AI 1440p / 4K (Real-ESRGAN Vulkan):**
  - **Phim người đóng (Live-Action):** Bắt buộc dùng profile **`cinema_live_action`** trong `studio/upscale.py` (kết hợp Lanczos tự nhiên + unsharp tinh tế; **CẤM TUYỆT ĐỐI dùng `realesr-animevideov3` cho phim người đóng** vì gây bệt da nhựa). Mô hình `realesr-animevideov3` chỉ dành riêng cho phim hoạt hình 2D/3D.
  - Endpoint: `GET /api/upscale/status`, `POST /api/upscale/run`
- **Ảnh Tư Liệu Thực Địa (Wikimedia Commons & Openverse):**
  - Tự động lọc ảnh phong cảnh thực tế phân giải cao, loại trừ bản đồ biểu đồ, tuân thủ giấy phép CC/Public Domain.
  - Endpoint: `GET /api/wikiref/search`
- **Quả Cầu Địa Cầu 3D Thủ Tục (3D NumPy Globe):**
  - Chiếu trực giao cầu từ ranh giới Natural Earth 50m (`countries-50m.json`), nội suy camera `_slerp`, định vị tọa độ DMS và xuất MP4 0 credit.


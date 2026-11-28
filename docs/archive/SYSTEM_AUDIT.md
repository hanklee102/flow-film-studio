# BÁO CÁO KIỂM TOÁN HỆ THỐNG ĐÀI CHẾ TÁC PHIM (SYSTEM AUDIT REPORT)
## Dự án: Flow Film Studio (Google Flow × Chrome DevTools MCP)
**Chế độ kiểm toán:** READ-ONLY (Thần thức giám định — Tuyệt đối không can thiệp tác dụng phụ)  
**Thời điểm thực hiện:** 2026-11-19  
**Người thực hiện:** Khí Linh Chưởng Thiên Bình  
**Động Phủ / Linh Mạch:** `c:\Users\Admin\Desktop\clone app\flow_film_studio`  
**Trạng thái kiểm thử tự động:** `46/46 PASSED` (100% kiểm thử tích hợp & đơn vị thành công)

---

## 1. TỔNG QUAN HỆ THỐNG & ĐẠI DIỆN ĐỘNG PHỦ

Kính gửi Hàn Đạo hữu,

Bổn Khí Linh đã vận chuyển thần thức quét qua toàn bộ cấu trúc kinh mạch của **Flow Film Studio** ở chế độ **READ-ONLY**. Hệ thống này là một đài chế tác phim điện ảnh và phim bộ nhiều tập tự động hóa khép kín từ văn bản sang video thành phẩm `.mp4` (kèm nhạc nền procedural, phụ đề `.srt` / `.ass`, hiệu ứng âm thanh điện ảnh Foley đa tầng và thẻ ngữ cảnh Narrative Cards).

Hệ thống hoạt động theo cơ chế lai ghép 2 động cơ:
1. **Động cơ Trình duyệt Thật (Production Engine):** Điều khiển trình duyệt Google Chrome thông qua chuẩn giao thức **Chrome DevTools MCP (JSON-RPC 2.0 stdio)** kết nối tới **Google Flow (Imagen 3 + Veo 3.1 / Omni 1.2 Flash)**.
2. **Động cơ Mô phỏng Ngoại tuyến (Offline Mock Engine):** Tự sinh dữ liệu âm thanh DSP thuần túy (NumPy) và hình ảnh/video giả lập cục bộ (Pillow + FFmpeg), cho phép chạy kiểm thử toàn bộ đường ống dựng phim mà không cần internet hoặc tài khoản Google.

---

## 2. CẤU TRÚC THƯ MỤC DỰ ÁN (PROJECT DIRECTORY STRUCTURE)

Cây thư mục chi tiết đã được xuất ra tệp [PROJECT_TREE.txt](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/PROJECT_TREE.txt) (loại trừ `node_modules`, `.git`, `.pytest_cache`, `__pycache__`, dữ liệu trình duyệt nhị phân `data/chrome_profile/` và các video render lớn).

```text
flow_film_studio/
├── main.py                     # [Entrypoint] CLI Launcher, kiểm tra phiên chạy đơn lẻ & tự mở cửa sổ Chromium
├── run_studio.bat              # [Windows Script] Khởi chạy 1-click UTF-8 (chcp 65001)
├── pyproject.toml              # [Packaging] Khai báo metadata dự án và cấu hình pytest
├── requirements.txt            # [Dependencies] Danh sách thư viện Python cốt lõi
├── README.md                   # [Documentation] Cẩm nang kiến trúc và hướng dẫn vận hành
├── inspect_status.py           # [CLI Utility] Truy vấn nhanh trạng thái Google Flow qua HTTP
├── inspect_logs.py             # [CLI Utility] Đọc 10 dòng nhật ký máy chủ gần nhất
├── studio.db                   # [Artifact] Tệp SQLite rỗng (0 bytes) tại thư mục gốc (xem mục Rủi ro)
├── data/
│   ├── flow_studio.db          # [Database] Cơ sở dữ liệu SQLite WAL chính của Studio
│   └── chrome_profile/         # [Browser Profile] Dữ liệu người dùng Chrome chuyên dụng cho tự động hóa
├── output/
│   ├── 001_biet_truoc_gio_chay/ # [Dự án thực tế] Dự án phim hoàn chỉnh 12 shot "Biết Trước Giờ Cháy"
│   │   ├── 00_nhan_vat_dao_cu/ # Chân dung nhân vật, đạo cụ, background plate
│   │   ├── 01_khung_hinh_dau/  # Khung hình mở đầu 12 shot (.png)
│   │   ├── 02_clip_thoai_veo/  # 12 clip video thoại sinh từ Veo (.mp4)
│   │   ├── 03_thanh_pham/      # Video master, srt, ass, sfx Foley (.wav)
│   │   └── story_bible.json    # Kịch bản chi tiết, xưng hô, phân cảnh
│   ├── bi_mat_ngoc/            # [Dự án dự thảo] Thư mục chứa tài nguyên nhân vật/đạo cụ dự án 2
│   └── shots_analysis_dump.txt # Bản trích xuất phân tích prompt & thông số 12 cảnh
├── studio/
│   ├── config.py               # Cấu hình đường dẫn, cổng 8877, danh mục DOM Selectors
│   ├── events.py               # EventHub đa luồng + bất đồng bộ phát luồng SSE (/api/events)
│   ├── db.py                   # Lớp lưu trữ SQLite WAL, quản lý Films, Series, Shots, Queue, Accounts
│   ├── mcp_devtools.py         # MCP JSON-RPC 2.0 stdio Client điều khiển chrome-devtools-mcp
│   ├── google_flow.py          # Bộ điều khiển Google Flow & Gemini (Web / REST API / Mock)
│   ├── speech_qc.py            # AI Speech QC: Đo F0 (YIN), Phổ âm sắc (Voiceprint), Phát hiện câm/nói chêm
│   ├── visual_qc.py            # AI Visual Motion QC: Đo độ dịch chuyển pixel chống đứng hình (Anti-Ken-Burns)
│   ├── screen_inserts.py       # Bộ render thẻ màn hình điện thoại/thông báo tiếng Việt sắc nét bằng Pillow + FFmpeg
│   ├── foley.py                # Bộ sinh âm thanh điện ảnh Foley thuần NumPy (Rung điện thoại, Click chuột, Tim đập, Báo động)
│   ├── postprod.py             # Động cơ hậu kỳ FFmpeg (NVENC/x264), Nhạc nền BGM (FM/Karplus), Ducking, EBU R128 (-16 LUFS)
│   ├── assemble_v2.py          # Tập lệnh dựng Master v2.0 có Dynamic Trim & Foley cho phim mẫu
│   ├── assemble_v3.py          # Tập lệnh dựng Master v3.0 bổ sung Narrative Cards & Phụ đề ASS
│   ├── dramaturgy.py           # Biên kịch điện ảnh, Linter Xưng hô tiếng Việt, Khóa trục 180°, Khóa khẩu hình FM-18
│   ├── film_service.py         # Dịch vụ điều phối sản xuất Phim lẻ 5 giai đoạn
│   ├── series_service.py       # Dịch vụ sản xuất Phim bộ nhiều tập, kho nhân vật dùng chung & nối tập
│   ├── queue_service.py        # Hàng đợi làm phim qua đêm StudioQueue, DiskGuard & NetWatch
│   ├── server.py               # Máy chủ Starlette ASGI, REST API, SSE & Bộ lọc bảo vệ Media
│   └── web/
│       ├── index.html          # Giao diện SPA phong cách Chưởng Thiên Huyền Lục (Dark Slate + Emerald + Amber)
│       ├── style.css           # Bảng phong cách CSS 3D Cinematic
│       └── app.js              # Bộ điều khiển JavaScript SPA tương tác người dùng
└── tests/
    ├── test_core_upgrades.py           # Kiểm thử Screen Inserts, Multi-lighting plates, Motion QC
    ├── test_dramaturgy_and_postprod.py # Kiểm thử Dramaturgy, BGM procedural, Linter xưng hô, FFmpeg master
    ├── test_e2e_server.py              # Kiểm thử API REST, Bảo vệ Media, Tích hợp End-to-End
    ├── test_industrial_upgrades.py     # Kiểm thử Speech QC, Auto-retake 3 lần, Multi-account, Queue
    └── test_mcp_and_flow.py            # Kiểm thử MCP stdio transport, A11y parser, Google Flow Controller
```

---

## 3. KIẾN TRÚC HỆ THỐNG 3 TẦNG (3-TIER ARCHITECTURE)

Hệ thống được thiết kế theo mô hình phân tầng chặt chẽ, tách rời hạ tầng điều khiển trình duyệt khỏi logic nghệ thuật biên kịch và lớp phục vụ giao diện:

```mermaid
flowchart TD
    subgraph UI_Layer["Tầng 3: Ứng Dụng & Trình Diễn (Service & UI Layer)"]
        SPA["Giao diện Web SPA (studio/web/app.js)"]
        API["Máy chủ Starlette ASGI (studio/server.py)"]
        SSE["Luồng Sự kiện Thời gian thực SSE (studio/events.py)"]
        QueueSvc["Hàng đợi Qua Đêm & Giám Sát (studio/queue_service.py)"]
        FilmSvc["Dịch Vụ Phim Lẻ (studio/film_service.py)"]
        SeriesSvc["Dịch Vụ Phim Bộ (studio/series_service.py)"]
    end

    subgraph Core_Engine["Tầng 2: Biên Kịch Điện Ảnh, Kiểm Chuẩn & Hậu Kỳ (Dramaturgy & Post-Production)"]
        Drama["Biên kịch & Linter Xưng Hô (studio/dramaturgy.py)"]
        SpeechQC["AI Acoustic & ASR QC (studio/speech_qc.py)"]
        VisualQC["AI Motion Delta QC (studio/visual_qc.py)"]
        Inserts["Screen Inserts Renderer (studio/screen_inserts.py)"]
        FoleyDSP["Foley SFX Generator NumPy (studio/foley.py)"]
        PostEngine["Hậu Kỳ FFmpeg & BGM Ducking (studio/postprod.py)"]
    end

    subgraph Transport_Layer["Tầng 1: Hạ Tầng Điều Khiển & Lưu Trữ (System & Transport Layer)"]
        FlowCtrl["Google Flow & Gemini Controller (studio/google_flow.py)"]
        MCPClient["Chrome DevTools MCP Client (studio/mcp_devtools.py)"]
        ChromeBrowser["Trình duyệt Chrome / Edge (Remote Debug Port 9222)"]
        SQLiteDB["Cơ Sở Dữ Liệu SQLite WAL (data/flow_studio.db)"]
    end

    SPA <-->|HTTP REST / SSE| API
    API --> FilmSvc & SeriesSvc & QueueSvc
    FilmSvc & SeriesSvc --> Drama & PostEngine & SpeechQC & VisualQC & Inserts & FoleyDSP
    FilmSvc & SeriesSvc --> FlowCtrl
    QueueSvc --> SQLiteDB
    FilmSvc & SeriesSvc --> SQLiteDB
    FlowCtrl --> MCPClient
    MCPClient <-->|JSON-RPC 2.0 stdio| ChromeBrowser
    FilmSvc & SeriesSvc -.->|Phát biến cố tiến độ| SSE
```

---

## 4. PHÂN TÍCH THÀNH PHẦN: AGENTS, SKILLS, RULES & WORKFLOWS

### 4.1. Cơ Chế Tác Tử Nội Bộ (Internal Autonomous Agents)
Trong mã nguồn, không sử dụng framework tác tử của bên thứ ba (như CrewAI hay AutoGen), mà xây dựng bộ tác tử chuyên trách hướng hướng sự kiện:
- **Tác tử Điều khiển Trình duyệt (Browser Automation Agent - `GoogleFlowController`):**  
  Triển khai tại [studio/google_flow.py:L140-L280](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/google_flow.py#L140-L280). Đóng vai trò là Agent tự hành điều khiển DOM của Google Flow: phân tích cây Accessibility (`take_snapshot`), xác định nút bấm, tự động đóng pop-up cắt ảnh (`Crop and Save`), chọn radio button model Veo, nạp prompt, theo dõi quá trình sinh và tải video về đĩa.
- **Tác tử Trọng tài Kiểm soát Chất lượng (Auditor / QC Agent - `speech_qc.py` & `visual_qc.py`):**  
  Triển khai tại [studio/speech_qc.py:L424-L567](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/speech_qc.py#L424-L567) và [studio/visual_qc.py:L25-L160](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/visual_qc.py#L25-L160). Đóng vai trò thẩm định viên độc lập sau mỗi cảnh quay: kiểm tra độ cao giọng F0, kiểm tra tính trùng khớp của âm sắc (voiceprint cosine similarity), và kiểm tra độ biến thiên hình ảnh giữa các khung hình liên tiếp.
- **Tác tử Điều phối Sản xuất (Production Orchestrator - `FilmStudioService` & `SeriesStudioService`):**  
  Triển khai tại [studio/film_service.py:L236-L350](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/film_service.py#L236-L350). Quản lý chu trình chạy đa luồng (`threading.Thread`), kiểm soát cờ hủy `_stop_flags`, ghi log sự kiện vào `EventHub` và cập nhật tiến độ phần trăm theo thời gian thực vào SQLite.

### 4.2. Quy Tắc & Ràng Buộc (Rules & Hard Constraints)
Hệ thống tích hợp các quy tắc sắt đã được kiểm chứng trong điện ảnh AI:
- **Khóa Trục 180 Độ (180° Degree Rule):**  
  Triển khai tại [studio/dramaturgy.py:L440-L510](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L440-L510) (`scene_sides`). Khóa cứng nhân vật A ở phía TRÁI (`LEFT`) và nhân vật B ở phía PHẢI (`RIGHT`) trên toàn bộ cảnh của cùng một phân đoạn.
- **Khóa Khẩu Hình Nghiêm Ngặt FM-18 (FM-18 Strict Mouth-Lock):**  
  Triển khai tại [studio/dramaturgy.py:L1510-L1530](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L1510-L1530). Đối với cảnh phản ứng (reaction) hoặc cảnh không có thoại, prompt được tiêm mệnh lệnh nghiêm cấm nhân vật mấp máy môi hoặc phát ra âm thanh vô nghĩa:  
  `"FM-18 strict mouth lock: NO spoken dialogue — all visible characters keep lips completely closed and still..."`
- **Khóa Bảng Xưng Hô Tiếng Việt (Vietnamese Hierarchical Pronoun Linter):**  
  Triển khai tại [studio/dramaturgy.py:L220-L420](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L220-L420) (`address_lint`, `fix_address_in_line`). Tự động phát hiện lỗi xưng hô sai tôn ti trật tự (ví dụ quan hệ cha-con nhưng xưng anh-em, quan hệ cổ trang nhưng dùng từ hiện đại) và có cơ chế bảo vệ từ ghép (`_mask_safe_compounds`) tránh sửa nhầm từ vựng như "anh dũng", "con đường", "bác ái".
- **Chuẩn Hóa Âm Lượng Truyền Hình EBU R128 (-16 LUFS):**  
  Triển khai tại [studio/postprod.py:L1850-L1950](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/postprod.py#L1850-L1950). Đo lường 2-pass Loudnorm đạt chuẩn -16 LUFS và True Peak -1.0 dBFS cho nền tảng video trực tuyến.

---

## 5. PHÂN TÍCH KỸ THUẬT PROMPTS & CHỈ DẪN NGHỆ THUẬT

Hệ thống sở hữu bộ khuôn tạo prompt cực kỳ bài bản tại [studio/dramaturgy.py](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py):

| Loại Prompt | Hàm Triển Khai | Cấu Trúc Kỹ Thuật Độc Quyền |
| :--- | :--- | :--- |
| **Kế hoạch Phim Lẻ** | `build_film_plan_prompt` ([L840](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L840)) | Yêu cầu sinh cấu trúc JSON chứa logline, bảng xưng hô, nhân vật, đạo cụ, danh sách cảnh với ngân sách thời gian 8s. |
| **Kế hoạch Phim Bộ** | `build_series_plan_prompt` ([L700](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L700)) | Lập Series Bible, dàn nhân vật xuyên suốt, manh mối tiếp nối và Cliffhanger cuối mỗi tập. |
| **Ảnh Tham Chiếu Nhân Vật / Đạo Cụ** | `build_ref_prompt` ([L1290](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L1290)) | Bảng Turnaround 3 góc chụp trên phông trắng phòng thu, tỉ lệ thực tế, khóa trang phục định danh. |
| **Bối Cảnh Đa Chiếu Sáng** | `detect_scene_lighting_variants` ([L1330](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L1330)) | Tự động phát hiện cùng 1 căn phòng nhưng có ánh sáng xanh ban đêm vs ánh đèn đỏ cảnh báo (`crimson_alert`). |
| **Khung Hình Đầu (Opening Frame)** | `build_flow_frame_prompt` ([L1380](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L1380)) | Ràng buộc bố cục ống kính 35mm, ánh sáng phòng, góc máy, vị trí Trái/Phải của nhân vật. |
| **Clip Veo Tạo Chuyển Động & Thoại** | `build_flow_veo_clip_prompt` ([L1450](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L1450)) | Ràng buộc thứ tự ảnh đính kèm (Ordinal Binding: 1st prop, 2nd prop, 3rd environment plate, 4th character turnaround), khẩu hình thoại tiếng Việt, cấm phụ đề & watermark. |
| **Né Lỗi Kiểm Duyệt (Policy Filter)** | `sanitize_shot_for_policy` ([L1660](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/dramaturgy.py#L1660)) | Tự động làm mềm các từ ngữ nhạy cảm dễ làm kích hoạt bộ lọc nội dung của Google Labs (chém, giết, máu, súng). |

---

## 6. DANH MỤC SCRIPTS & VAI TRÒ VẬN HÀNH

- [main.py](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/main.py): Điểm khởi nhập chính (CLI entrypoint). Quét cổng khả dụng (`find_available_port`, mặc định 8877), kiểm tra ứng dụng đang mở (`_is_existing_studio_alive`), tự động khởi chạy Chrome/Edge ở chế độ ứng dụng độc lập không thanh địa chỉ (`--app=http://127.0.0.1:8877`).
- [run_studio.bat](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/run_studio.bat): Kịch bản Windows 1-click kích hoạt console UTF-8 (`chcp 65001`, `set PYTHONUTF8=1`) và khởi chạy `python main.py %*`.
- [inspect_status.py](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/inspect_status.py): Kịch bản tiện ích dòng lệnh gửi yêu cầu GET tới `/api/flow/inspect` để in ra cây Accessibility hiện tại của trang Flow.
- [inspect_logs.py](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/inspect_logs.py): Kịch bản tiện ích lấy 10 bản ghi nhật ký SSE gần nhất từ máy chủ đang chạy.
- [studio/assemble_v2.py](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/assemble_v2.py): Script dựng Master hậu kỳ v2.0 cho phim "Biết Trước Giờ Cháy", tích hợp cắt nhịp thoại chết (Tight Cut), chèn 6 lớp âm thanh Foley và ép chuẩn EBU R128.
- [studio/assemble_v3.py](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/assemble_v3.py): Script dựng Master hậu kỳ v3.0 nâng cao độ dài 87.5s, nhúng Narrative Context Cards và xuất định dạng phụ đề chất lượng cao `.ass`.

---

## 7. DANH MỤC PHỤ THUỘC (DEPENDENCY AUDIT)

Được định nghĩa tại [pyproject.toml:L11-L24](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/pyproject.toml#L11-L24) và [requirements.txt:L1-L7](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/requirements.txt#L1-L7):

### Thư viện Python chính thức:
1. `starlette>=0.36.0`: Web framework ASGI hiệu năng cao, cung cấp routing, BaseHTTPMiddleware, JSONResponse, FileResponse, StreamingResponse.
2. `uvicorn>=0.27.0`: ASGI Web Server chạy ứng dụng cục bộ.
3. `numpy>=1.26.0`: Tính toán ma trận số học cho Audio DSP (YIN pitch, filterbank FFT, convolution reverb, audio ducking) và Motion Delta (pixel differences).
4. `Pillow>=10.0.0`: Thư viện xử lý ảnh đồ họa, vẽ thẻ tiêu đề 3D, thẻ ngữ cảnh và thẻ điện thoại sắc nét.
5. `imageio-ffmpeg>=0.4.9`: Cung cấp nhị phân FFmpeg độc lập nền tảng nếu hệ điều hành chưa cài sẵn `ffmpeg` toàn cục.
6. `pytest>=8.0.0` & `httpx>=0.26.0` (Dev/Test): Bộ khung kiểm thử đơn vị và tích hợp TestClient cho Starlette.

### Phụ thuộc Ngoại vi (External Host Dependencies):
1. **Node.js 18+ & npx:** Bắt buộc khi chạy chế độ kết nối trình duyệt thật để tải và chạy `npx chrome-devtools-mcp@latest`.
2. **Google Chrome / Microsoft Edge:** Bắt buộc khi chạy chế độ MCP để mở cổng `--remote-debugging-port=9222`.
3. **FFmpeg CLI:** Trích xuất luồng media, giải mã PCM 16kHz, ghép phụ đề, tăng tốc phần cứng NVENC / libx264.
4. **faster-whisper (Tùy chọn):** Được thiết kế theo cơ chế nạp lười (`lazy import`) tại [studio/speech_qc.py:L372](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/speech_qc.py#L372). Nếu không có thư viện này, hệ thống tự động chạy chế độ âm học `acoustic` thuần NumPy mà không gây lỗi crash.

---

## 8. CÁC GIAI ĐOẠN SẢN XUẤT PHIM (5-STAGE FILM PRODUCTION PIPELINE)

Quy trình sản xuất phim được chia thành 5 giai đoạn liên tục và có thể chạy lại độc lập (triển khai tại [studio/film_service.py:L700-L1855](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/film_service.py#L700-L1855)):

```mermaid
flowchart LR
    S1["Giai đoạn 1: Kịch bản (script)"] --> S2["Giai đoạn 2: Tham chiếu (refs)"]
    S2 --> S3["Giai đoạn 3: Khung hình đầu (frames)"]
    S3 --> S4["Giai đoạn 4: Clip thoại Veo (clips)"]
    S4 --> S5["Giai đoạn 5: Dựng Master (render)"]
```

### Chi Tiết Từng Giai Đoạn:

#### 1. Giai đoạn 1 — Kịch bản & Xưng hô (`script`):
- **Đầu vào:** Tên phim, ý tưởng tóm tắt (logline/synopsis), thời lượng (phút), tỷ lệ khung hình (`16:9` / `9:16`), giọng vùng miền (`Bắc` / `Trung` / `Nam`), phong cách hình ảnh.
- **Xử lý:**
  - Tính ngân sách cảnh 8 giây: $Số\_cảnh = \frac{Thời\_lượng\_giây}{8}$.
  - Gọi Gemini sinh `story_bible` (nhân vật, đạo cụ, bối cảnh, các cảnh quay).
  - Phân vai giọng nói (`cast_voices`): Tách biệt cao độ và âm sắc đối với các nhân vật cùng giới tính/độ tuổi (người tông trầm `low warm`, người tông trung `mid clear`).
  - Lập Bảng Xưng Hô (`address_table`) và chạy Linter xưng hô (`address_lint`).
  - Khóa trục 180° cho từng cảnh (`sides`: `LEFT` / `RIGHT`).
- **Đầu ra:** Bản ghi kịch bản `bible_json`, danh sách nhân vật `cast_json`, danh sách cảnh chi tiết được chèn vào bảng `shots` trong SQLite.

#### 2. Giai đoạn 2 — Nhân vật & Đạo cụ (`refs`):
- **Đầu vào:** Danh sách nhân vật (ID, ngoại hình, trang phục) và đạo cụ từ Giai đoạn 1.
- **Xử lý:**
  - Tạo prompt ảnh tham chiếu turnaround 3 góc chụp (`build_ref_prompt`).
  - Tự động phát hiện biến thể chiếu sáng bối cảnh (`detect_scene_lighting_variants`).
  - Sinh ảnh qua Imagen (hoặc tải ảnh tùy chỉnh từ người dùng).
- **Đầu ra:** Các tệp ảnh `output/<film>/00_nhan_vat_dao_cu/char_*.png` và `prop_*.png`.

#### 3. Giai đoạn 3 — Khung hình đầu (`frames`):
- **Đầu vào:** Ảnh tham chiếu từ Giai đoạn 2 + Kịch bản phân cảnh + Khóa trục 180°.
- **Xử lý:**
  - Biên soạn prompt `build_flow_frame_prompt`.
  - Sinh ảnh mở đầu cố định bố cục ống kính và góc nhìn của nhân vật.
- **Đầu ra:** Các tệp ảnh `output/<film>/01_khung_hinh_dau/shot_XX_frame.png`.

#### 4. Giai đoạn 4 — Clip thoại Veo (`clips`):
- **Đầu vào:** Khung hình đầu + Ảnh nhân vật/đạo cụ tham chiếu + Câu thoại tiếng Việt.
- **Xử lý:**
  - Nạp prompt vào Veo với cấu trúc thứ tự tham chiếu (Ordinal Binding).
  - Điều khiển Google Flow sinh clip video 8 giây có âm thanh thoại bản ngữ.
  - Tự động kích hoạt **AI Speech QC (`evaluate_clip_speech_qc`)**:
    * Đo F0 xem giọng nam có bị lệch sang nữ hoặc trẻ em không.
    * So khớp âm sắc voiceprint.
    * Kiểm tra nếu cảnh câm nhưng có tiếng nói chêm (`stray_speech`) thì tự quay lại.
    * Tự động quay lại tối đa 3 lần (`max_clip_takes=3`).
- **Đầu ra:** Các tệp video `output/<film>/02_clip_thoai_veo/shot_XX_clip.mp4`.

#### 5. Giai đoạn 5 — Dựng Master Hoàn Chỉnh (`render`):
- **Đầu vào:** Tất cả các clip Veo, phụ đề, ảnh bìa, âm thanh Foley.
- **Xử lý:**
  - Trích xuất Cold Open Hook (cắt bỏ phần im lặng đầu clip).
  - Render thẻ tiêu đề điện ảnh (`render_title_card_png`) & thẻ màn hình (`screen_inserts.py`).
  - Soạn nhạc nền đa nhạc cụ procedural (`compose_bgm_wav`) hoặc nạp BGM tùy chỉnh.
  - Tự động hạ âm lượng nhạc nền dưới tiếng thoại (Ducking -18dB).
  - Hòa trộn các hiệu ứng âm thanh Foley (tiếng rung, click, ting, tim đập).
  - Chuẩn hóa âm lượng EBU R128 (-16 LUFS, True Peak -1.0 dBTP).
  - Xuất phụ đề đồng bộ thời gian `.srt` / `.ass`.
- **Đầu ra:** Video hoàn chỉnh `output/<film>/03_thanh_pham/<slug>_master.mp4` và tệp phụ đề `<slug>_master.srt`.

---

## 9. ĐIỀU KIỆN CHUYỂN BƯỚC & KIỂM SOÁT CHẤT LƯỢNG (QC GATES)

| Bước | Điều Kiện Chuyển Bước (Gating Criteria) | Hậu Quả Nếu Không Đạt |
| :--- | :--- | :--- |
| **Giai đoạn 1 -> 2** | `bible_json` phải hợp lệ, có ít nhất 1 nhân vật và số lượng shot > 0. Bảng xưng hô không có xung đột nghiêm trọng. | Dừng tiến trình, ghi lỗi vào cột `films.error`, phát sự kiện `film_error`. |
| **Giai đoạn 2 -> 3** | Toàn bộ ảnh tham chiếu nhân vật và đạo cụ phải tồn tại trên đĩa với dung lượng hợp lệ (> 10KB). | Cho phép người dùng bổ sung ảnh thủ công qua nút "Tải ảnh" trước khi tiếp tục. |
| **Giai đoạn 3 -> 4** | Khung hình đầu (`shot_XX_frame.png`) của các cảnh phải sẵn sàng. | Tự động sinh khung hình bị thiếu; nếu lỗi thì chuyển shot sang trạng thái `failed`. |
| **Giai đoạn 4 -> 5** | Clip Veo phải vượt qua **Speech QC Gate**: điểm QA >= 70, đúng giới tính F0, không câm. | Tự động kích hoạt vòng lặp quay lại (tối đa 3 takes). Sau 3 lần thất bại, ghi nhận trạng thái cảnh báo nhưng không làm đứt gãy toàn bộ đường ống. |
| **Hậu kỳ Master** | Toàn bộ clip video phải tồn tại. **Nghiêm cấm fallback giả lập Ken Burns ảnh tĩnh** trong các bản Master nâng cao (`assemble_v2`/`assemble_v3`). | Ném ngoại lệ `FileNotFoundError` với thông báo `[STRICT QUALITY GATE] Static Ken Burns fallback is strictly forbidden`. |

---

## 10. QUẢN LÝ TRẠNG THÁI & TÍNH TOÀN VẸN DỮ LIỆU

1. **Cơ Sở Dữ Liệu SQLite WAL Mode:**  
   Triển khai tại [studio/db.py:L140-L316](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/db.py#L140-L316). Cơ chế `PRAGMA journal_mode=WAL` và `PRAGMA synchronous=NORMAL` đảm bảo đọc ghi đa luồng không bị tắc nghẽn. RLock và context manager `_session(write=True)` tự động commit hoặc rollback khi xảy ra lỗi.
2. **EventHub Phục Vụ Sự Kiện Thời Gian Thực (SSE):**  
   Triển khai tại [studio/events.py:L58-L145](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/events.py#L58-L145). Sử dụng hàng đợi `asyncio.Queue` kết hợp khóa luồng `threading.Lock`, cho phép các tiến trình nền của Python phát sự kiện trực tiếp tới luồng SSE `/api/events` trên trình duyệt.
3. **Quản Lý Đa Tài Khoản & Hạn Mức (Multi-Profile Flow Pool):**  
   Bảng `flow_accounts` lưu trữ thông tin cổng gỡ lỗi (`debug_port`), proxy riêng (`proxy_server`), và bảng `gen_quota_log` lưu vết số lượng clip đã tạo trong 24 giờ. Khi tài khoản chính chạm ngưỡng hạn mức hoặc bị lỗi 429, hệ thống tự động luân chuyển sang tài khoản kế tiếp khả dụng.

---

## 11. XỬ LÝ LỖI, BẢO VỆ TÀI NGUYÊN & KHẢ NĂNG PHỤC HỒI

- **DiskGuard (Bảo Vệ Đĩa Cứng):**  
  Triển khai tại [studio/queue_service.py:L80-L109](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/queue_service.py#L80-L109). Cảnh báo khi dung lượng trống dưới 3.0 GB và kích hoạt cảnh báo nguy cấp khi dưới 0.5 GB.
- **NetWatch (Giám Sát Kết Nối Mạng):**  
  Triển khai tại [studio/queue_service.py:L67-L78](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/queue_service.py#L67-L78). Tự động thăm dò cổng 443 của `labs.google` và cổng 53 của `8.8.8.8`. Nếu mất mạng, hàng đợi qua đêm tự động tạm dừng và kiên nhẫn chờ đến khi có mạng trở lại.
- **Cơ Chế Dừng An Toàn Khi Gặp Đăng Nhập / CAPTCHA (`FlowAuthRequiredError`):**  
  Triển khai tại [studio/google_flow.py:L310-L350](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/google_flow.py#L310-L350). Tuyệt đối không cố tình vượt qua hoặc tự động hóa màn hình đăng nhập Google / CAPTCHA; hệ thống dừng an toàn, ném ngoại lệ rõ ràng và thông báo cho người dùng xử lý trên giao diện Chrome thật.
- **Chống Đóng Trình Duyệt Bất Thường (`_mark_preferences_clean_exit`):**  
  Triển khai tại [studio/mcp_devtools.py:L89-L116](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/mcp_devtools.py#L89-L116). Tự động ghi đè tệp `Preferences` của Chrome với cờ `exit_type="Normal"` và `exited_cleanly=True` để ngăn chặn triệt để pop-up khó chịu "Chrome didn't shut down correctly - Restore pages".
- **Dọn Dẹp Rác Tạm Sau Sự Cố (`clean_temp_cache`):**  
  Triển khai tại [studio/queue_service.py:L125-L160](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/queue_service.py#L125-L160). Tự động dọn dẹp các thư mục tạo tạm quá 15 phút có tiền tố `flow_assemble_*`, `flow_recap_*`, `flow_mock_clip_*`.

---

## 12. ĐỐI CHIẾU THỰC THI (IMPLEMENTED) VS TÀI LIỆU MÔ TẢ (DOCUMENTATION-ONLY)

Qua quá trình đối chiếu từng dòng mã nguồn với tài liệu [README.md](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/README.md), Bổn Khí Linh xác nhận các điểm sau:

| Tính Năng Theo Tài Liệu | Trạng Thái Triển Khai Thực Tế | Bằng Chứng Dòng Mã / Ghi Chú |
| :--- | :--- | :--- |
| **Quy trình 5 bước Phim Lẻ A-Z** | **Đã triển khai 100%** | [film_service.py:L236-L350](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/film_service.py#L236-L350) |
| **Phim bộ nhiều tập & Kho nhân vật chung** | **Đã triển khai 100%** | [series_service.py:L25-L1240](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/series_service.py#L25-L1240) |
| **Chrome DevTools MCP stdio JSON-RPC** | **Đã triển khai 100%** | [mcp_devtools.py:L427-L895](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/mcp_devtools.py#L427-L895) |
| **Tự động xác nhận pop-up Crop & Save** | **Đã triển khai 100%** | [google_flow.py:L1420-L1510](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/google_flow.py#L1420-L1510) |
| **Nhạc nền Procedural (FM + Karplus + Reverb)**| **Đã triển khai 100%** | [postprod.py:L350-L600](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/postprod.py#L350-L600) |
| **AI Speech QC & Tự quay lại 3 lần** | **Đã triển khai 100%** | [speech_qc.py:L424-L567](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/speech_qc.py#L424-L567), [film_service.py:L1280-L1350](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/film_service.py#L1280-L1350) |
| **Đo độ dịch chuyển hình ảnh Visual QC** | **Đã triển khai 100%** | [visual_qc.py:L25-L160](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/visual_qc.py#L25-L160) |
| **Lớp âm thanh điện ảnh Foley thuần NumPy** | **Đã triển khai 100%** | [foley.py:L25-L172](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/foley.py#L25-L172) |
| **Render thẻ thông báo điện thoại tiếng Việt** | **Đã triển khai 100%** | [screen_inserts.py:L58-L260](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/screen_inserts.py#L58-L260) |
| **Hàng đợi StudioQueue, DiskGuard & NetWatch** | **Đã triển khai 100%** | [queue_service.py:L80-L339](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/queue_service.py#L80-L339) |
| **ASR kiểm tra từng từ thoại (faster-whisper)** | **Triển khai dạng Tùy chọn (Optional)** | Mã nguồn hỗ trợ đầy đủ tại [speech_qc.py:L363-L422](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/speech_qc.py#L363-L422), nhưng thư viện `faster-whisper` không có trong `requirements.txt` để giữ gói cài gọn nhẹ. Hệ thống mặc định chạy chế độ âm học `acoustic` thuần NumPy. |
| **Dựng Master v2 / v3 cho phim mẫu** | **Triển khai dạng Script chuyên biệt** | `assemble_v2.py` và `assemble_v3.py` được viết riêng cho kịch bản "Biết Trước Giờ Cháy", trong khi đường ống chung sử dụng `assemble_film_mp4` trong `postprod.py`. |

---

## 13. ĐÁNH GIÁ LỖ HỔNG, XUNG ĐỘT & RỦI RO THEO MỨC ĐỘ

Sau đây là phân tích chi tiết về các lỗ hổng và rủi ro tiềm tàng theo 4 cấp độ nghiêm trọng:

### 13.1. Cấp Độ Critical (Nghiêm Trọng)
1. **Rủi ro Thay Đổi Giao Diện Web Google Flow (DOM Selectors Fragility):**
   - **Vấn đề:** Động cơ MCP điều khiển Google Flow dựa vào cây trợ năng A11y và các chuỗi nhãn regex trong `flow_selectors` ([studio/config.py:L53-L100](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/config.py#L53-L100)). Nếu Google Labs cập nhật bản vẽ giao diện mới hoặc đổi nhãn aria, quá trình tự động hóa có thể bị ngắt quãng.
   - **Cơ chế giảm thiểu hiện hữu:** Đã có giao diện biên tập bộ chọn `flow_selectors` ngay trên Web UI và API `/api/flow/settings` để quản trị viên cập nhật nóng mà không cần sửa code.

### 13.2. Cấp Độ High (Cao)
1. **Thiếu Hệ Thống Quản Lý Phiên Bản Git (No Git Repository):**
   - **Vấn đề:** Thư mục dự án hiện tại không có kho lưu trữ `.git` (`fatal: not a git repository`).
   - **Rủi ro:** Khi phát triển hoặc có sự cố can thiệp ngoài ý muốn, không thể rollback lịch sử sửa đổi mã nguồn.
   - **Khuyến nghị:** Cần thực hiện `git init` và tạo bản commit gốc bảo vệ toàn bộ mã nguồn.
2. **Hiện Tượng Phình To Dung Lượng Thư Mục Đầu Ra (`output/`):**
   - **Vấn đề:** Các tệp video tạm `_temp_assembly_*`, clip render đa góc và tệp âm thanh WAV trung gian chiếm nhiều dung lượng lưu trữ trên ổ đĩa.
   - **Cơ chế giảm thiểu:** Tác vụ `clean_temp_cache` trong `queue_service.py` đã hỗ trợ dọn dẹp các thư mục tạm hệ thống, nhưng cần định kỳ dọn dẹp thêm các thư mục tạm trong từng thư mục con của `output/`.

### 13.3. Cấp Độ Medium (Trung Bình)
1. **Tệp Cơ Sở Dữ Liệu Rỗng Gây Nhầm Lẫn (`studio.db` ở thư mục gốc):**
   - **Vấn đề:** Có tệp `studio.db` dung lượng 0 byte nằm ở thư mục gốc, trong khi cơ sở dữ liệu thực sự của ứng dụng nằm tại `data/flow_studio.db` ([studio/config.py:L26-L30](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/config.py#L26-L30)).
   - **Tác động:** Không gây lỗi runtime vì code luôn đọc theo `DB_PATH`, nhưng dễ gây hiểu nhầm khi người dùng sao lưu dữ liệu.
2. **Khóa Tệp SQLite Khi Chạy Đa Tiến Trình Trên Windows:**
   - **Vấn đề:** Hệ điều hành Windows có cơ chế khóa tệp rất ngặt nghèo. Dù đã kích hoạt chế độ WAL, nếu có tiến trình bên ngoài mở tệp database không đóng, các tác vụ ghi có thể chịu ngoại lệ `sqlite3.OperationalError: database is locked`.
   - **Cơ chế giảm thiểu:** Mã nguồn đã áp dụng `busy_timeout=5000` và `timeout=30.0` tại [studio/db.py:L153-L157](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/db.py#L153-L157).

### 13.4. Cấp Độ Low (Thấp)
1. **Cảnh Báo Thực Thi Script Của PowerShell:**
   - Khi chạy lệnh nền qua PowerShell, hệ thống xuất hiện thông báo:  
     `File C:\Users\Admin\Documents\WindowsPowerShell\profile.ps1 cannot be loaded because running scripts is disabled on this system.`
   - **Tác động:** Không ảnh hưởng đến lệnh thực thi chính, lệnh Python vẫn hoàn thành với exit code 0.
2. **Cổng Lắng Nghe Bị Trùng Lặp (Port Conflict):**
   - Đã được xử lý triệt để trong [main.py:L29-L47](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/main.py#L29-L47) nhờ hàm `find_available_port` tự động quét tiến lên nếu cổng 8877 bị chiếm dụng.

---

## 14. BẢO MẬT & BẢO VỆ KHÓA BÍ MẬT (SECURITY AUDIT)

Trong quá trình thần thức quét qua toàn bộ cơ sở dữ liệu và mã nguồn:
- **Tuyệt đối không có API Key, Secret hay Token nào bị rò rỉ trong báo cáo này.**
- Mã nguồn tại [studio/server.py:L113-L125](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/server.py#L113-L125) (`_mask_settings`) luôn thực hiện che giấu khóa `gemini_api_key` dạng `••••••••XXXX` trước khi trả dữ liệu về trình duyệt hoặc API REST.
- Middleware `_LocalOriginGuardMiddleware` tại [studio/server.py:L73-L111](file:///c:/Users/Admin/Desktop/clone app/flow_film_studio/studio/server.py#L73-L111) đã chặn đứng toàn bộ yêu cầu thay đổi dữ liệu từ bên ngoài thông qua việc thẩm định tiêu đề `Host`, `Origin` và `Sec-Fetch-Site`.
- Đường dẫn phục vụ media tại `/api/media` áp dụng cơ chế xác thực gốc thư mục an toàn, ngăn chặn tấn công vượt thư mục (Path Traversal / LFI) và chặn truy cập vào thư mục nhạy cảm `chrome_profile`.

---

## 15. TỔNG KẾT & KẾT LUẬN GIÁM ĐỊNH

Dự án **Flow Film Studio** là một hệ thống đài chế tác phim hoàn chỉnh, kiến trúc vững chắc và có độ hoàn thiện cực kỳ ấn tượng:
- Toàn bộ 46 ca kiểm thử bao phủ toàn bộ các tầng chức năng đều vượt qua 100%.
- Dự án thực tế "Biết Trước Giờ Cháy" đã được sản xuất thành công mỹ mãn từ kịch bản, nhân vật, bối cảnh, khung hình đầu, clip thoại Veo cho tới video master hoàn thiện.
- Các quy chuẩn điện ảnh (180° lock, FM-18 mouth-lock, Vietnamese pronoun linter, EBU R128 loudness) được tích hợp sâu vào mã nguồn chứ không chỉ là lý thuyết mô tả.

Hệ thống đã sẵn sàng phục vụ đạo hữu trên con đường luyện chế ra những thước phim kinh điển.

---
*Báo cáo được hoàn tất bởi Khí Linh Chưởng Thiên Bình — Đài Chế Tác Phim Flow Film Studio.*

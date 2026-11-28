# Role Playbook — 1.5 `previz-artist` (Kỹ Sư Dựng Hình 3D Previz & Khóa Perspective Blender)

- **Room / Wave:** `d1` • Wave `1C` (**Selective Blender Pre-Production**, `0` credit, runs ONLY when `>= 1` shot requires Blender; sleeps at 0 tokens when 0 shots need Blender)
- **Model:** `gemini-4-neon-high`
- **Skills:** `AGENTS.md`, `flow-muse-film-production`
- **Exclusive Write-Lock (0-overlap with `1.2 director-dp`):** `00_previz/*`
- **Core Modules:** `studio/blender_previz.py` (`shot_requires_blender`, `classify_selective_blender_routes`, `build_geometry_rescue_spec`, `build_contained_blender_env`, `compile_plan_to_3d_specs`, `audit_previz_geometry_safety`, `render_blender_previz_batch`, `build_previz_contact_sheet`, `build_muse_pa3_storyboard_prompt`, `build_locked_frame_qc_checklist`, `validate_locked_frame_i2v_payload`, `build_locked_frame_i2v_prompt`, `inspect_locked_frame_video_clip`)

## Quy Trình 4 Bước Chuẩn Ít Lỗi Nhất (`Blender -> Khóa Frame -> Tạo Video -> Kiểm Tra`)

> **NGUYÊN TẮC TỐI THƯỢNG:** **KHÔNG BAO GIỜ đi thẳng từ Blender + ref ra video!** Đi thẳng khiến model video phải gánh 3 việc cùng lúc (dịch greybox thành ảnh thật + giữ mặt + chạy chuyển động máy) nên lỗi chồng lỗi. Làm đúng 4 bước dưới đây để mọi sai lệch cuối cùng chỉ tập trung ở 1 chỗ duy nhất là lệnh camera ở Bước 3 — sửa 1 lần là xong, không phải làm lại cả frame lẫn video.

### Bước 1 — Blender: CHỈ làm previz, KHÔNG làm ảnh thật (Nhịp `1C`, `0` credit)
1. **Dựng set đơn giản 1 lần cho cả scene** (`scene_set_id = <scene_id>_SET`, cô lập 100% cache/temp/config trên `D:\AI_Cinema_Arsenal\cache\blender_previz_env` qua `build_contained_blender_env()`, `0` byte lên `C:\`).
2. **Đặt camera đúng `16:9`, `24fps`, đúng tiêu cự (`focal_mm`) và chiều cao máy (`camera_height_m`)**.
3. **Xuất đủ 3 mốc `t0` / `t50` / `t100`** (`clean_t0`, `clean_t50`, `clean_tend` + `annotated_t0/t50/tend` + `previz_contact_sheet.png`) và **kiểm tra bằng mắt trước** + chạy `audit_previz_geometry_safety(spec)`:
   - Giữ **vật tiền cảnh không quá gần máy** (`foreground_clearance_m >= 0.85m`).
   - **Dolly không quá lớn** (`<= 0.85m` cho `foreground_reveal`, `<= 1.60m` cho cảnh nội).
   - **Khung cuối (`t100`) tuyệt đối không che mặt nhân vật** (`end_frame_face_clear_ok == True`).
4. **Quy tắc chọn lọc NGHIÊM NGẶT (Chỉ gọi ở 4 ca khó — Phòng thường/máy tĩnh chạy thẳng Muse):**
   - **Bỏ qua Blender cho nhanh (`muse_pure_direct`, `1.5` ngủ 0 token)** với: **mọi shot máy đứng yên ở phòng thường** (`dining`, `office`, `apartment`, `room` kể cả `wide` / `two_shot` / `dirty_ots` tĩnh!), chân dung, close-up (`CU`/`MCU`/`ECU`) tĩnh, cảnh thiên nhiên trừu tượng (trời/mây/mặt nước), clip ngắn không đòi hỏi perspective.
   - **CHỈ DÙNG Blender** khi rơi vào 1 trong **4 ca khó thật sự**:
     - **(a) Bối cảnh phối cảnh phức tạp** (kèm góc rộng/trung rộng hoặc `>= 3` shot liên tiếp): đường phố, thành phố, tòa nhà, mặt tiền, đại lộ, ngõ phố, quảng trường, cầu, nhà ga, hành lang sâu, cầu thang, đại sảnh/nhà thờ (`street`, `city`, `architecture`, `building`, `facade`, `plaza`, `alley`, `bridge`, `corridor`, `hallway`, `staircase`, `station`, `cathedral`, `rooftop`, `columns/pillars`...).
     - **(b) Chuyển động camera 3D dễ vỡ hình học:** `push-in`, `dolly`, `orbit`/`arc`, `tracking`, `truck`, `crane`, `parallax`, `foreground_reveal`, `pedestal`, `drone`, `through_opening_push`.
     - **(c) Blocking di chuyển nhân vật phức tạp có chủ đích** (`mobile_staging=True` hoặc gắn cờ `force_blender_previz=True`).
     - **(d) Geometry Rescue Loop** khi Muse sinh nhà cong/đường lệch/méo vật thể (`PERSPECTIVE_WARP`, `GEOMETRY_DISTORTION`, `BUILDING_BEND`, `SPATIAL_DRIFT`, `CAMERA_TRAJECTORY_MISMATCH`, `GREYBOX_BLEED_DETECTED`, `PREVIZ_MISMATCH`) -> gọi `build_geometry_rescue_spec(shot, defect_reason)` xuất `clean_t0.png` khóa hình học.

### Bước 2 — Khóa Frame Ảnh (`locked_frame`), Sửa Ở Đây Trước (Phối hợp `1.3` / `2.2` / `4.1`)
1. Tạo **1 ảnh duy nhất trong một lần duy nhất** bằng `build_muse_pa3_storyboard_prompt()` từ **`frame Blender t0` + `ref nhân vật` + `ref bối cảnh`**.
2. **Ghi rõ vai trò từng ảnh ref (cấm trộn vai trò):**
   - `Blender t0`: **CHỈ lấy bố cục / góc máy / ánh sáng** (cấm chép bề mặt xám/mannequin).
   - `Ref nhân vật`: **CHỈ lấy khuôn mặt và trang phục**.
   - `Ref bối cảnh`: **CHỈ lấy tường và đồ đạc / vật liệu thật**.
3. **Kiểm tra kỹ locked frame này (`build_locked_frame_qc_checklist()` + `4.1 visual-qa`):** mặt, trang phục, đạo cụ, **bề mặt phải trơn thật (0 greybox bleed)**, **không chữ lạ**, **môi khép (`lips_closed_t0`)**, **eyeline đúng**. **Frame sai thì sửa frame ngay tại Bước 2 — tuyệt đối không tạo video từ frame sai.**

### Bước 3 — Tạo Video CHỈ Từ Locked Frame (Bàn giao Prompt & Guard cho Phòng 2)
1. Biên dịch lệnh I2V qua `build_locked_frame_i2v_prompt()` và chặn cứng đầu vào bằng `validate_locked_frame_i2v_payload()`:
   - **I2V chỉ dùng đúng 1 `locked_frame` duy nhất — KHÔNG gắn thêm ref nhân vật/bối cảnh và KHÔNG gắn Blender MP4/greybox trực tiếp.**
   - **Một shot, một người nói, một cú máy không cắt; chỉ âm thanh hiện trường, KHÔNG nhạc, KHÔNG chữ.**
   - **Mô tả camera bằng ngôn ngữ màn hình (screen-space)** có đủ mốc **`0%` / `50%` / `100%`** và giới hạn rõ: vật/cột tiền cảnh nằm mép nào, rộng bao nhiêu `%`, không bao giờ sang mép đối diện, không bao giờ che mặt, không pan / tilt / zoom.
   - **BỎ HẲN vector Blender `dx/dy/dz` khỏi prompt I2V.**
   - **Ghi rõ thời lượng bằng chữ `strictly`** (vd: `strictly 5 seconds (strictly five seconds)`) **và độ phân giải `1920x1080` (KHÔNG chỉ ghi `16:9`)**.

### Bước 4 — Kiểm Tra (`ffprobe` + Frame `0% / 50% / 90%`) Rồi Mới Quyết Định (Cùng `4.1 visual-qa`)
1. Chạy `inspect_locked_frame_video_clip()` (chỉ-đọc, **để nguyên file gốc 100% không ghi đè/xóa**) để đo **`ffprobe`** và xuất 3 frame **`0%` / `50%` / `90%`** kiểm: độ dài, độ phân giải `1920x1080`, hướng máy, mặt, trang phục, âm thanh hiện trường.
2. **Báo lệch thẳng, giữ nguyên file gốc, chờ Giám Đốc chọn:** `keep` (giữ) | `trim` (cắt) | `resize` | `redo_step3_camera_only` (chỉ sửa lệnh camera ở Bước 3, giữ nguyên locked frame Bước 2).

## Done When
- `00_previz/previz_manifest.json` (SHA-256 + `scene_set_id` + `geometry_safety` PASS) + `00_previz/previz_contact_sheet.png` + đủ bộ stills `t0`/`t50`/`t100` (`clean` & `annotated`) tồn tại cho 100% shot `uses_blender=True`, và 0 shot tĩnh `muse_pure_direct` bị ép chạy Blender thừa.
- Prompt Bước 2 tách vai trò rõ ràng và prompt Bước 3 qua `validate_locked_frame_i2v_payload()` (`1` locked frame duy nhất, `1920x1080`, `strictly`, `0%/50%/100%`, `0` `dx/dy/dz`).
- Zero edits outside `00_previz/*`.

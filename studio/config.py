"""Configuration constants and defaults for Flow Film Studio."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

APP_NAME = "Flow Film Studio"
APP_VERSION = "1.0.0"
DEFAULT_PORT = 8877

BASE_DIR: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = (
    Path(os.environ["FLOW_STUDIO_DATA_DIR"]).resolve()
    if os.environ.get("FLOW_STUDIO_DATA_DIR")
    else (BASE_DIR / "data")
)
OUTPUT_DIR: Path = (
    Path(os.environ["FLOW_STUDIO_OUTPUT_DIR"]).resolve()
    if os.environ.get("FLOW_STUDIO_OUTPUT_DIR")
    else (BASE_DIR / "output")
)
WEB_DIR: Path = Path(__file__).resolve().parent / "web"
DB_PATH: Path = (
    Path(os.environ["FLOW_STUDIO_DB_PATH"]).resolve()
    if os.environ.get("FLOW_STUDIO_DB_PATH")
    else (DATA_DIR / "flow_studio.db")
)
CHROME_PROFILE_DIR: Path = DATA_DIR / "chrome_profile"

FLOW_URL = "https://labs.google/fx/tools/flow"
GEMINI_WEB_URL = "https://gemini.google.com/app"

ALLOWED_MEDIA_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mp4",
        ".webm",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".wav",
        ".mp3",
        ".m4a",
        ".ogg",
        ".srt",
        ".vtt",
    }
)

DEFAULT_FLOW_SELECTORS: dict[str, str] = {
    "project_button": "New project|Dự án mới|Create project|+ New|New",
    "composer_textarea": (
        "Bạn muốn tạo những gì|What do you want to create|Generate a video|"
        "Describe your|Create a video|Prompt|Nhập mô tả|Describe what you want|textarea"
    ),
    "mode_switcher": (
        "Text to Video|Frames to Video|Ingredients to Video|Create Image|"
        "Văn bản sang video|Khung hình sang video|Thành phần sang video"
    ),
    "mode_frames": "Frames to Video|Khung hình sang video|Khung hình|First frame|Frames",
    "mode_ingredients": "Ingredients to Video|Thành phần sang video|Thành phần|Ingredients",
    "mode_text_to_video": "Text to Video|Văn bản sang video",
    "mode_image": "Create Image|Images|Imagen|Tạo hình ảnh|Hình ảnh|Image",
    "aspect_ratio_selector": "Aspect ratio|16:9|9:16|Tỷ lệ khung hình|Landscape|Portrait",
    "file_upload_input": (
        "Bắt đầu|Thêm thành phần vào ô nhập câu lệnh|Tải nội dung nghe nhìn lên|"
        "Upload|Add image|Add ingredient|First frame|Thêm ảnh|Tải lên|"
        "Add frame|Attach|Create with image"
    ),
    "crop_confirm_button": "Crop and Save|Crop & Save|Cắt và lưu|Save crop|Use image|Apply|Done",
    "clear_attachment_button": (
        "Xoá câu lệnh|Xóa câu lệnh|Clear prompt|"
        "Remove image|Remove frame|Remove ingredient|Remove attachment|"
        "Clear attachment|Xóa ảnh|Gỡ ảnh|Delete attachment"
    ),
    "settings_button": "Điều kiện kích hoạt cài đặt|Settings|Model|Tune|Cài đặt|Options|tune",
    "veo_audio_model": "Omni 1.2 Flash|Omni 1.2|Veo 3.1|Veo 3|Audio|Âm thanh|Native audio|Quality|Fast",
    "video_resolution": "360p",
    "outputs_count_1": "Outputs per prompt|1 output|Outputs",
    "generate_button": "Bắt đầu tạo|Generate|arrow_forward|Run|Submit",
    "video_result": "video[src], video source[src], a[download*='.mp4']",
    "image_result": (
        "img[src*='googleusercontent'], img[src*='blob:'], "
        "img[src*='lh3.'], img[alt*='Generated']"
    ),
    "download_button": "Download|Tải xuống|Save",
    "gemini_prompt_box": (
        "Enter a prompt here|Ask Gemini|Nhập câu lệnh|Hỏi Gemini|"
        "rich-textarea| prompt "
    ),
    "gemini_send_button": "Send message|Gửi tin nhắn|Send|Submit",
    "gemini_new_chat": "New chat|Cuộc trò chuyện mới|Start a new chat",
    "gemini_stop_button": "Stop generating|Stop response|Dừng tạo|Dừng",
    "gemini_response_container": (
        "message-content, model-response, .model-response-text, pre code, code"
    ),
}

V3_STAGES: tuple[str, ...] = (
    "stage_01_concept",
    "stage_02_script",
    "stage_03_breakdown",
    "stage_04_world_bible",
    "stage_05_storyboard",
    "stage_06_refs_frames",
    "stage_07_video_gen",
    "stage_08_multimodal_qc",
    "stage_09_postprod",
    "stage_10_final_master",
)

V3_STATUSES: tuple[str, ...] = (
    "NOT_STARTED",
    "IN_PROGRESS",
    "BLOCKED",
    "NEEDS_REVIEW",
    "APPROVED",
    "COMPLETED",
    "FAILED",
)

V3_PIPELINE_MODES: tuple[str, ...] = (
    "short_film",
    "feature_film",
    "series",
)

LOUDNESS_PLATFORM_TARGETS: dict[str, float] = {
    "youtube": -16.0,
    "tiktok": -14.0,
    "broadcast": -23.0,
    "cinema": -24.0,
    "podcast": -16.0,
}

DEFAULT_SETTINGS: dict[str, Any] = {
    "mode": "mcp",  # "mcp" | "gemini_api" | "mock"
    "chrome_debug_port": 9222,
    "npx_command": "npx",
    "mcp_package": "chrome-devtools-mcp@latest",
    "gemini_api_key": "",
    "gemini_model": "gemini-2.5-flash",
    "default_ratio": "16:9",
    "default_accent": "nam",
    "drama_speed": 1.05,
    "music_mode": "procedural",
    "cold_open": True,
    "resolution": "720p",
    "burn_subtitles": False,
    "tight_cut": False,
    "speech_qc_enabled": True,
    "max_clip_takes": 3,
    "qc_asr_mode": "acoustic",
    "parallel_workers": 2,
    "pipeline_mode": "short_film",
    "loudness_platform": "youtube",
    "loudness_target_lufs": -16.0,
    "include_title_card": True,
    "include_narrative_cards": False,
    "strict_v3_single_account": True,
    "flow_selectors": copy.deepcopy(DEFAULT_FLOW_SELECTORS),
}


def ensure_runtime_dirs() -> None:
    """Ensure runtime data and output directories exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


ensure_runtime_dirs()

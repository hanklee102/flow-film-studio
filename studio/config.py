"""Configuration constants and defaults for Flow Film Studio."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

APP_NAME = "Muse Studio"
APP_SLUG = "HanhTrinhStudio"
APP_VERSION = "1.12.0"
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
PROFILES_DIR: Path = DATA_DIR / "profiles"
MODELS_DIR: Path = DATA_DIR / "models"
ASR_MODELS_DIR: Path = MODELS_DIR / "asr"
BIN_DIR: Path = DATA_DIR / "bin"
UPSCALE_BIN_DIR: Path = BIN_DIR / "realesrgan"

MUSE_URL = "https://muse.ai/"
MUSE_NEW_THREAD_URL = "https://muse.ai/thread/new"
FLOW_URL = "https://labs.google/fx/tools/flow"
GEMINI_WEB_URL = "https://gemini.google.com/app"

DEFAULT_MUSE_SELECTORS: dict[str, str] = {
    "composer_root": "[data-hatch-composer-root]",
    "composer_textarea": (
        "[data-hatch-composer-root] [role='textbox'], [data-hatch-composer-root] textarea, "
        "[role='textbox'][aria-label*='Nhắn tin'], [role='textbox'][aria-label*='Message'], "
        "[contenteditable='true'][role='textbox'], #promptInput, "
        "textarea[placeholder*='prompt'], textarea[placeholder*='Mô tả'], textarea"
    ),
    "send_button": (
        "[data-hatch-composer-root] button[type='submit'], "
        "button[aria-label*='Gửi'], button[aria-label*='Send'], "
        "button:has-text('Gửi'), button:has-text('Send'), #btnSend"
    ),
    "attach_button": (
        "button[aria-label*='Đính kèm file'], button[aria-label*='Attach'], "
        "button:has-text('Đính kèm file'), button:has-text('Attach file')"
    ),
    "download_button": (
        "button:has-text('Tải xuống'), button:has-text('Download'), "
        "button[aria-label*='Tải xuống'], button[aria-label*='Download']"
    ),
    "stop_button": (
        "button:has-text('Dừng'), button:has-text('Stop'), "
        "button[aria-label*='Dừng'], button[aria-label*='Stop']"
    ),
    "reply_done_marker": (
        "button[aria-label*='Sao chép phản hồi'], button[aria-label*='Copy'], "
        "button[aria-label*='Bày tỏ cảm xúc'], button:has-text('Trả lời')"
    ),
    "file_upload_input": "input[type='file']",
    "video_result": "video[src], video source[src], [data-media-result='video']",
    "image_result": "img[src*='muse.ai'], img[src*='blob:'], [data-media-result='image']",
    "text_reply": "[data-message-author='assistant'], .assistant-reply, [data-reply], message-content",
}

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
        "Describe your|Create a video|Prompt|Nhập mô tả|Describe what you want|.ProseMirror|textarea"
    ),
    "mode_switcher": (
        "Text to Video|Frames to Video|Ingredients to Video|Create Image|"
        "Văn bản sang video|Khung hình sang video|Thành phần sang video"
    ),
    "mode_frames": "crop_free Khung hình|Frames to Video|Khung hình sang video|Khung hình|First frame|Frames",
    "mode_ingredients": "chrome_extension Thành phần|Ingredients to Video|Thành phần sang video|Thành phần|Ingredients",
    "mode_text_to_video": "Text to Video|Văn bản sang video",
    "mode_image": "Create Image|Images|Imagen|Tạo hình ảnh|Hình ảnh|Image",
    "aspect_ratio_selector": "Aspect ratio|16:9|9:16|Tỷ lệ khung hình|Landscape|Portrait",
    "file_upload_input": (
        "Thêm thành phần vào ô nhập câu lệnh|add-menu-trigger|Bắt đầu|Tải nội dung nghe nhìn lên|"
        "sidebar-upload-btn|Upload|Add image|Add ingredient|First frame|Thêm ảnh|Tải lên|"
        "Add frame|Attach|Create with image"
    ),
    "crop_confirm_button": "Crop and Save|Crop & Save|Cắt và lưu|Save crop|Use image|Apply|Done",
    "clear_attachment_button": (
        "Xoá câu lệnh|Xóa câu lệnh|Clear prompt|"
        "Remove image|Remove frame|Remove ingredient|Remove attachment|"
        "Clear attachment|Xóa ảnh|Gỡ ảnh|Delete attachment"
    ),
    "settings_button": "Điều kiện kích hoạt cài đặt|settings-trigger-button|Settings|Model|Tune|Cài đặt|Options|tune",
    "agent_toggle": "Tác nhân Flow|Flow Agent|switch",
    "duration_slider": "duration-slider|Độ dài|Duration",
    "veo_audio_model": "Omni 1.2 Flash|Omni 1.2|Veo 3.1|Veo 3|Audio|Âm thanh|Native audio|Quality|Fast",
    "video_resolution": "360p",
    "outputs_count_1": "Outputs per prompt|1 output|Outputs|x1",
    "generate_button": "Bắt đầu tạo|generate-icon-button|Generate|arrow_forward|Run|Submit",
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

TRAVEL_STYLES: tuple[str, ...] = (
    "Cinematic 4K Documentary",
    "Vlogger POV & Cultural Discovery",
    "Scenic Drone & Nature Aerials",
    "Street Food & Local Life",
    "Spiritual & Heritage Exploration",
    "Adventure & Road Trip",
)

SPECIALTY_GENRES: list[str] = ["war", "farm", "affiliate"]
DEFAULT_PROXY_PORT: int = 8080

DEFAULT_TEMPLATES: dict[str, str] = {
    "image_template": (
        "Create {count} image(s) with aspect ratio {ratio}. Do not ask follow-up questions, just generate the image(s) directly.\n\n{prompt}"
    ),
    "image_ref_template": (
        "Create {count} image(s) with aspect ratio {ratio}, using the attached image(s) as reference (keep the subject, face and style). Do not ask follow-up questions, just generate.\n\n{prompt}"
    ),
    "video_template": (
        "Create a video with aspect ratio {ratio}. Do not ask follow-up questions, just generate the video directly.\n\n{prompt}"
    ),
    "video_ref_template": (
        "Create a video with aspect ratio {ratio} from the attached image (image-to-video). Do not ask follow-up questions, just generate the video directly.\n\n{prompt}"
    ),
    "keyframe_template": (
        "Create 1 image with aspect ratio {ratio}: the opening frame of the video scene described below. Use ALL the attached reference images: every character or animal must look exactly like its reference image (same species, face, body shape, colors, markings, outfit and accessories), and use the attached background / location image as the setting. Put them together naturally in one scene, in a single consistent style. No text, no watermark. Do not ask follow-up questions, just generate the image directly.\n\nScene: {prompt}"
    ),
    "keyframe_video_template": (
        "Create a video with aspect ratio {ratio} from the attached image (image-to-video). Animate this exact image: keep every character, animal and the background exactly as they look in it; no new characters, no scene cuts. Do not ask follow-up questions, just generate the video directly.\n\n{prompt}"
    ),
}

RATIOS: list[str] = ["16:9", "9:16", "1:1", "4:3", "3:4"]

DEFAULT_SETTINGS: dict[str, Any] = {
    # Muse native platform settings
    "ui_language": "vi",
    "concurrent_accounts": 20,
    "total_threads": 25,
    "mode": "rotate",
    "retry_count": 1,
    "nudge_count": 2,
    "delay_between_tasks": 0.0,
    "image_timeout": 300,
    "video_timeout": 900,
    "video_keyframe": "off",
    "auto_approve": True,
    "quota_stop_percent": 100,
    "daily_video_limit": 0,
    "hedge_slow_tasks": True,
    "fresh_chat_on_refusal": True,
    "race_tail": True,
    "race_copies": 8,
    "auto_check_updates": True,
    "output_dir": str(OUTPUT_DIR),
    "image_format": "png",
    "subfolder_by_project": True,
    "browser_channel": "chrome",
    "browser_visibility": "offscreen",
    "close_idle_minutes": 10,
    "queue_parallel_film": 1,
    "queue_parallel_war": 1,
    "queue_paused_war": False,
    "queue_parallel_aff": 2,
    "queue_paused_film": False,
    "queue_paused_aff": False,
    "default_ratio": "16:9",
    "default_count": 1,
    "app_url": "https://muse.ai/",
    "selectors": "",
    **DEFAULT_TEMPLATES,
    # Studio pipeline backwards compatibility keys
    "chrome_debug_port": 9222,
    "npx_command": "npx",
    "mcp_package": "chrome-devtools-mcp@latest",
    "gemini_api_key": "",
    "gemini_model": "gemini-2.5-flash",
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
    "muse_pool_enabled": True,
    "muse_pool_accounts": 4,
    "muse_tabs_per_account": 3,
    "muse_pool_stagger_sec": 2.0,
    "muse_pool_default_tier": "muse_standard",
    "muse_account_slugs": ["muse_1", "muse_2", "muse_3", "muse_4"],
    "flow_selectors": copy.deepcopy(DEFAULT_FLOW_SELECTORS),
}


def ensure_runtime_dirs() -> None:
    """Ensure runtime data and output directories exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    ASR_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    UPSCALE_BIN_DIR.mkdir(parents=True, exist_ok=True)


ensure_runtime_dirs()

"""Cinematic Dramaturgy, Story Bible, Vietnamese Pronoun Linter & Google Flow Prompt Engine."""

from __future__ import annotations

import copy
import json
import math
import re
import unicodedata
from typing import Any

# ---------------------------------------------------------------------------
# Constants & Vocabularies
# ---------------------------------------------------------------------------

VOICE_CONTRAST_PROFILES: list[tuple[str, str]] = [
    ("low warm", "measured calm"),
    ("mid clear", "natural steady"),
    ("bright crisp", "lively articulate"),
    ("deep resonant", "slow deliberate"),
    ("soft airy", "gentle unhurried"),
    ("husky textured", "grounded expressive"),
]

VOICE_NUANCE_POOL: list[tuple[str, str]] = [
    ("velvety mellow", "steady conversational"),
    ("gravelly baritone-timbre", "deliberate grounded"),
    ("silvery bright", "brisk decisive"),
    ("breathy intimate", "reflective unhurried"),
    ("crisp resonant", "articulate firm"),
    ("earthy warm-raspy", "calm measured"),
]

CAMERA_MOVES: list[str] = [
    "locked-off static",
    "over-the-shoulder drift",
    "subtle rack focus",
    "gentle pan right",
    "gentle pan left",
    "slow pull-back",
    "subtle lateral slider",
    "gentle crane up",
    "slow push-in",
]

# P5 Anti-Zoom Guard: NEVER remap locked-off / static cameras into "slow push-in",
# and never collapse physical tracking into a stationary pan (Katz Ch. 12 & 17).
_UNSTABLE_CAMERA_REMAPS: dict[str, str] = {
    "subtle handheld": "subtle handheld drift",
    "handheld": "subtle handheld drift",
}

_STATIC_CAMERA_NORMALIZATIONS: dict[str, str] = {
    "static locked-off": "locked-off static",
    "static": "locked-off static",
    "locked-off": "locked-off static",
    "locked-off static": "locked-off static",
    "locked off static": "locked-off static",
    "static tripod": "locked-off static",
}


def _normalize_camera_cue(camera: str) -> str:
    """Normalize legacy camera cues without ever remapping static shots to push-in."""
    raw = str(camera or "").strip()
    key = _canon_key(raw)
    if key in _STATIC_CAMERA_NORMALIZATIONS:
        return _STATIC_CAMERA_NORMALIZATIONS[key]
    if key in _UNSTABLE_CAMERA_REMAPS:
        return _UNSTABLE_CAMERA_REMAPS[key]
    return raw

# Vietnamese pronouns commonly used in spoken screenwriting
VI_PRONOUN_TOKENS: set[str] = {
    "tôi",
    "tui",
    "tao",
    "tớ",
    "mình",
    "bạn",
    "cậu",
    "mày",
    "mi",
    "anh",
    "chị",
    "em",
    "con",
    "cháu",
    "bố",
    "ba",
    "tía",
    "mẹ",
    "má",
    "u",
    "ông",
    "bà",
    "bác",
    "chú",
    "cô",
    "dì",
    "thím",
    "mợ",
    "dượng",
    "thầy",
    "trò",
    "sếp",
    "ngài",
    "huynh",
    "đệ",
    "tỷ",
    "muội",
    "ta",
    "nàng",
    "chàng",
    "thiếp",
    "trẫm",
    "khanh",
}

# Compound Vietnamese expressions where a pronoun-looking syllable is NOT 1st/2nd-person address
VI_SAFE_COMPOUNDS: tuple[str, ...] = (
    "chúng ta",
    "chúng mình",
    "chúng tôi",
    "chúng em",
    "chúng con",
    "chúng cháu",
    "tụi mình",
    "bọn mình",
    "bọn tao",
    "tụi tao",
    "các bạn",
    "các anh",
    "các chị",
    "các em",
    "các ông",
    "các bà",
    "các bác",
    "các cô",
    "các chú",
    "người ta",
    "một mình",
    "giật mình",
    "tự mình",
    "bản thân mình",
    "thân mình",
    "rùng mình",
    "chuyển mình",
    "vươn mình",
    "anh ấy",
    "chị ấy",
    "em ấy",
    "cô ấy",
    "ông ấy",
    "bà ấy",
    "bác ấy",
    "chú ấy",
    "cậu ấy",
    "dì ấy",
    "thầy ấy",
    "anh ta",
    "chị ta",
    "cô ta",
    "ông ta",
    "bà ta",
    "hắn ta",
    "mụ ta",
    "anh kia",
    "chị kia",
    "cô kia",
    "ông kia",
    "bà kia",
    "anh đó",
    "chị đó",
    "cô đó",
    "ông đó",
    "bà đó",
    "anh này",
    "cô này",
    "ông này",
    "bà này",
    "anh em",
    "chị em",
    "bà con",
    "cha con",
    "bố con",
    "mẹ con",
    "ông bà",
    "bố mẹ",
    "ba mẹ",
    "ba má",
    "tía má",
    "anh chị",
    "cô chú",
    "chú bác",
    "anh hùng",
    "tiếng anh",
    "nước anh",
    "máy ảnh",
    "ánh sáng",
    "cô đơn",
    "cô độc",
    "cô lập",
    "cô gái",
    "chàng trai",
    "chú ý",
    "chăm chú",
    "ghi chú",
    "chú thích",
    "bác sĩ",
    "bác học",
    "bác bỏ",
    "con đường",
    "con người",
    "con tim",
    "con sông",
    "con suối",
    "con dao",
    "con mắt",
    "con thuyền",
    "con tàu",
    "con số",
    "con vật",
    "con mèo",
    "con chó",
    "con cá",
    "con chim",
    "con hẻm",
    "con phố",
    "con gió",
    "con sóng",
    "trẻ con",
    "nhỏ con",
    "bạn bè",
    "tình bạn",
    "kết bạn",
    "người bạn",
    "má hồng",
    "đôi má",
    "gò má",
    "thứ ba",
    "số ba",
    "ba ngày",
    "ba năm",
    "ba tháng",
    "ba giờ",
    "ba phút",
    "ba giây",
    "ba người",
    "ba lần",
    "ba bước",
    "ba trăm",
    "ba ngàn",
    "ba triệu",
    "hai ba",
    "mười ba",
)

SELF_ROLE_CANDIDATES: set[str] = {
    "tôi",
    "tui",
    "tao",
    "tớ",
    "mình",
    "ta",
    "thiếp",
    "trẫm",
}

OTHER_ROLE_CANDIDATES: set[str] = {
    "bạn",
    "cậu",
    "mày",
    "mi",
    "sếp",
    "ngài",
    "khanh",
}


# ---------------------------------------------------------------------------
# Utility Helpers
# ---------------------------------------------------------------------------


def slugify_vi(text: str, fallback: str = "item") -> str:
    """Convert Vietnamese text into an ASCII filesystem/identifier slug."""
    raw = str(text or "").strip().lower()
    raw = raw.replace("đ", "d").replace("Đ", "d")
    norm = unicodedata.normalize("NFKD", raw)
    ascii_str = "".join(ch for ch in norm if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_str).strip("_")
    return slug[:64] if slug else fallback


def _canon_key(value: Any) -> str:
    """Case-insensitive canonical lookup key preserving Vietnamese letters."""
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def normalize_accent(accent: str | None) -> str:
    """Normalize regional Vietnamese accent lock to 'Bắc', 'Trung', or 'Nam'."""
    raw = _canon_key(accent)
    raw_ascii = slugify_vi(raw, fallback="")
    if any(tok in raw or tok in raw_ascii for tok in ("bắc", "bac", "north", "hanoi", "ha_noi")):
        return "Bắc"
    if any(tok in raw or tok in raw_ascii for tok in ("trung", "hue", "huế", "central", "mien_trung")):
        return "Trung"
    return "Nam"


def _accent_english(accent_vi: str) -> str:
    if accent_vi == "Bắc":
        return "Northern Vietnamese (Hanoi) accent"
    if accent_vi == "Trung":
        return "Central Vietnamese (Huế) melodic warm accent"
    return "Southern Vietnamese (Saigon) accent"


def _normalize_gender(
    value: Any,
    name_hint: str = "",
    role_hint: str = "",
    fallback_index: int = 0,
) -> str:
    raw = f"{_canon_key(value)} {_canon_key(role_hint)}".strip()
    tokens = raw.split()
    if any(
        w in tokens
        for w in (
            "nữ",
            "nu",
            "female",
            "woman",
            "girl",
            "gái",
            "mẹ",
            "má",
            "mẫu",
            "bà",
            "chị",
            "cô",
            "dì",
            "vợ",
            "nương",
            "tỷ",
            "muội",
            "thê",
        )
    ):
        return "female"
    if any(
        w in tokens
        for w in (
            "nam",
            "male",
            "man",
            "boy",
            "trai",
            "bố",
            "ba",
            "cha",
            "ông",
            "anh",
            "chú",
            "bác",
            "chồng",
            "huynh",
            "đệ",
            "chàng",
            "cậu",
        )
    ):
        return "male"
    low_name = _canon_key(name_hint)
    name_tokens = low_name.split()
    if any(
        tok in name_tokens
        for tok in (
            "thị",
            "linh",
            "lan",
            "mai",
            "hương",
            "ngọc",
            "trang",
            "hà",
            "vy",
            "thảo",
            "hoa",
            "nguyệt",
            "vân",
            "thanh",
            "nhi",
            "yến",
            "ly",
            "trâm",
            "huyền",
            "chi",
            "hạnh",
        )
    ):
        return "female"
    if any(
        tok in name_tokens
        for tok in (
            "văn",
            "minh",
            "hùng",
            "tuấn",
            "nam",
            "đức",
            "khải",
            "long",
            "quân",
            "bách",
            "lập",
            "phong",
            "hoàng",
            "huy",
            "dũng",
            "khang",
            "tâm",
            "bảo",
            "phúc",
            "thành",
            "khang",
            "hải",
        )
    ):
        return "male"
    # Deterministic fallback alternating cleanly between female/male (never "androgynous")
    if low_name:
        return "female" if (sum(ord(ch) for ch in low_name) % 2 == 1) else "male"
    return "female" if (int(fallback_index or 0) % 2 == 1) else "male"


def _normalize_age_bracket(value: Any) -> str:
    if value is None:
        return "adult"
    raw = _canon_key(value)
    if not raw:
        return "adult"
    nums = [int(x) for x in re.findall(r"\d+", raw)]
    if nums:
        age = sum(nums) / len(nums)
        if age < 13:
            return "child"
        if age < 22:
            return "youth"
        if age < 38:
            return "adult"
        if age < 58:
            return "middle"
        return "elder"
    if any(k in raw for k in ("trẻ em", "thiếu nhi", "bé", "child", "kid")):
        return "child"
    if any(k in raw for k in ("thiếu niên", "sinh viên", "học sinh", "teen", "youth", "young", "đôi mươi")):
        return "youth"
    if any(k in raw for k in ("trung niên", "middle")):
        return "middle"
    if any(k in raw for k in ("cao tuổi", "già", "lão", "elder", "old", "senior")):
        return "elder"
    return "adult"


# ---------------------------------------------------------------------------
# 1. Story Budget
# ---------------------------------------------------------------------------


def story_budget(minutes: float, shot_sec: int = 8) -> dict[str, Any]:
    """Compute realistic shot/scene/cast/location/time-jump caps for a runtime."""
    mins = max(0.25, float(minutes or 1.0))
    clip_sec = max(2, int(shot_sec or 8))
    raw_shots = int(round((mins * 60.0) / clip_sec))
    shot_count = max(3, raw_shots)

    if shot_count <= 4:
        scene_count = 1
    elif shot_count <= 9:
        scene_count = 2
    else:
        scene_count = max(2, min(shot_count // 3, int(round(shot_count / 4.0))))

    if mins <= 1.0:
        max_characters = 2
    elif mins <= 2.5:
        max_characters = 3
    elif mins <= 5.0:
        max_characters = 4
    else:
        max_characters = min(6, 4 + int((mins - 5.0) // 2.5))

    max_locations = max(1, min(scene_count, 1 + int(mins // 1.1)))
    max_time_jumps = max(0, min(scene_count - 1, int(mins // 1.5)))
    max_props = max(1, min(4, 1 + int(mins)))

    return {
        "minutes": round(mins, 2),
        "shot_sec": clip_sec,
        "total_sec": shot_count * clip_sec,
        "shot_count": shot_count,
        "scene_count": scene_count,
        "shots_per_scene": max(2, int(round(shot_count / max(1, scene_count)))),
        "max_characters": max_characters,
        "max_locations": max_locations,
        "max_time_jumps": max_time_jumps,
        "max_props": max_props,
    }


# ---------------------------------------------------------------------------
# 2. Voice Casting & Contrast
# ---------------------------------------------------------------------------


def _extract_used_timbres(
    used_profiles: Any,
    gender: str,
    age_bracket: str,
) -> set[str]:
    taken: set[str] = set()
    if not used_profiles:
        return taken
    if isinstance(used_profiles, dict):
        bucket = used_profiles.get((gender, age_bracket)) or used_profiles.get(f"{gender}:{age_bracket}") or []
        taken.update(str(x).lower() for x in bucket)
        return taken
    if isinstance(used_profiles, (list, tuple, set)):
        for item in used_profiles:
            if isinstance(item, dict):
                g = _normalize_gender(item.get("gender"), item.get("name", ""), item.get("role", ""))
                a = _normalize_age_bracket(item.get("age_bracket") or item.get("age"))
                t = str(item.get("pitch_timbre") or item.get("timbre") or "").strip().lower()
                if g == gender and a == age_bracket and t:
                    taken.add(t)
            elif isinstance(item, (tuple, list)) and len(item) >= 3:
                if str(item[0]) == gender and str(item[1]) == age_bracket:
                    taken.add(str(item[2]).lower())
            elif isinstance(item, str):
                taken.add(item.lower())
    return taken


def contrast_voice(
    char: dict[str, Any],
    used_profiles: Any = None,
    accent: str = "Nam",
    slot_index: int = 0,
) -> dict[str, Any]:
    """Assign a regional accent lock and non-colliding pitch/timbre/pace profile."""
    out = copy.deepcopy(char or {})
    locked_accent = normalize_accent(accent or out.get("accent"))
    gender = _normalize_gender(out.get("gender"), out.get("name", ""), out.get("role", ""), fallback_index=slot_index)
    age_bracket = _normalize_age_bracket(out.get("age_bracket") or out.get("age"))

    taken = _extract_used_timbres(used_profiles, gender, age_bracket)
    preferred = str(out.get("pitch_timbre") or out.get("timbre") or "").strip().lower()

    full_pool: list[tuple[str, str]] = list(VOICE_CONTRAST_PROFILES) + list(VOICE_NUANCE_POOL)
    chosen_timbre = ""
    chosen_pace = ""
    if preferred and preferred not in taken:
        for timbre, pace in full_pool:
            if timbre == preferred:
                chosen_timbre = timbre
                chosen_pace = str(out.get("pace") or pace).strip()
                break

    if not chosen_timbre:
        for offset in range(len(full_pool)):
            idx = (slot_index + offset) % len(full_pool)
            timbre, pace = full_pool[idx]
            if timbre not in taken:
                chosen_timbre = timbre
                chosen_pace = pace
                break

    if not chosen_timbre:
        base_timbre, base_pace = VOICE_CONTRAST_PROFILES[slot_index % len(VOICE_CONTRAST_PROFILES)]
        mod_timbre, mod_pace = VOICE_NUANCE_POOL[(slot_index // len(VOICE_CONTRAST_PROFILES)) % len(VOICE_NUANCE_POOL)]
        chosen_timbre = f"{base_timbre} yet {mod_timbre}"
        chosen_pace = f"{base_pace}, {mod_pace.split()[0]}"

    accent_en = _accent_english(locked_accent)
    gender_en = "female" if gender == "female" else "male"
    voice_brief = (
        f"{accent_en} ({locked_accent}), {gender_en} {age_bracket}, "
        f"{chosen_timbre} pitch/timbre, {chosen_pace} pace"
    )

    out["accent"] = locked_accent
    out["gender"] = gender_en
    out["age_bracket"] = age_bracket
    out["pitch_timbre"] = chosen_timbre
    out["timbre"] = chosen_timbre
    out["pace"] = chosen_pace
    out["voice_brief"] = voice_brief
    out["voice"] = voice_brief
    return out


def cast_voices(characters: list[dict[str, Any]], accent: str = "Nam") -> list[dict[str, Any]]:
    """Lock regional Vietnamese accent film-wide and contrast colliding gender+age voices."""
    locked_accent = normalize_accent(accent)
    casted: list[dict[str, Any]] = []
    group_counts: dict[tuple[str, str], int] = {}

    for idx, raw_char in enumerate(characters or []):
        char = copy.deepcopy(raw_char or {})
        if not char.get("id"):
            char["id"] = slugify_vi(char.get("name") or f"char_{idx + 1}", fallback=f"char_{idx + 1}")
        gender = _normalize_gender(char.get("gender"), char.get("name", ""), char.get("role", ""), fallback_index=idx)
        age_bracket = _normalize_age_bracket(char.get("age_bracket") or char.get("age"))
        slot = group_counts.get((gender, age_bracket), 0)
        contrasted = contrast_voice(char, casted, accent=locked_accent, slot_index=slot)
        group_counts[(gender, age_bracket)] = slot + 1
        casted.append(contrasted)

    return casted


# ---------------------------------------------------------------------------
# 3. Vietnamese Pronoun Table & Linter
# ---------------------------------------------------------------------------


def _build_char_alias_map(characters: list[dict[str, Any]] | None) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for ch in characters or []:
        cid = str(ch.get("id") or "").strip()
        cname = str(ch.get("name") or "").strip()
        canonical = cname or cid
        if not canonical:
            continue
        for variant in (cid, cname, slugify_vi(cid, ""), slugify_vi(cname, "")):
            if variant:
                aliases[_canon_key(variant)] = canonical
        # Also map last given name token if unique (common in Vietnamese, e.g. "Nguyễn Minh" -> "Minh")
        parts = cname.split()
        if len(parts) >= 2:
            short = parts[-1]
            short_key = _canon_key(short)
            if short_key not in aliases:
                aliases[short_key] = canonical
    return aliases


def _resolve_char_ref(ref: Any, alias_map: dict[str, str]) -> str:
    raw = str(ref or "").strip()
    if not raw:
        return ""
    key = _canon_key(raw)
    if key in alias_map:
        return alias_map[key]
    slug = slugify_vi(raw, "")
    if slug and slug in alias_map:
        return alias_map[slug]
    return raw


def _default_pronoun_pair(char_a: dict[str, Any], char_b: dict[str, Any]) -> tuple[str, str]:
    """Infer sensible default Vietnamese (self, other) pronouns for char_a -> char_b."""
    rank = {"child": 0, "youth": 1, "adult": 2, "middle": 3, "elder": 4}
    ga = _normalize_gender(char_a.get("gender"), char_a.get("name", ""), char_a.get("role", ""))
    gb = _normalize_gender(char_b.get("gender"), char_b.get("name", ""), char_b.get("role", ""))
    aa = rank.get(_normalize_age_bracket(char_a.get("age_bracket") or char_a.get("age")), 2)
    ab = rank.get(_normalize_age_bracket(char_b.get("age_bracket") or char_b.get("age")), 2)

    if ab - aa >= 2:
        if gb == "male":
            return ("cháu", "ông" if ab >= 4 else "chú")
        if gb == "female":
            return ("cháu", "bà" if ab >= 4 else "cô")
        return ("cháu", "bác")
    if aa - ab >= 2:
        if ga == "male":
            return ("ông" if aa >= 4 else "chú", "cháu")
        if ga == "female":
            return ("bà" if aa >= 4 else "cô", "cháu")
        return ("bác", "cháu")
    if ab > aa:
        return ("em", "chị" if gb == "female" else "anh")
    if aa > ab:
        return ("chị" if ga == "female" else "anh", "em")
    # Same age bracket
    if ga == "male" and gb == "female":
        return ("anh", "em")
    if ga == "female" and gb == "male":
        return ("em", "anh")
    if aa <= 1:
        return ("tớ", "cậu")
    return ("tôi", "bạn" if gb == "neutral" else ("anh" if gb == "male" else "chị"))


def clean_address_table(
    raw_table: list[dict[str, Any]] | None,
    characters: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Normalize pair-wise Vietnamese pronoun rules and optionally complete missing cast pairs."""
    alias_map = _build_char_alias_map(characters)
    dedup: dict[tuple[str, str, int], dict[str, Any]] = {}

    for item in raw_table or []:
        if not isinstance(item, dict):
            continue
        frm = _resolve_char_ref(item.get("from") or item.get("speaker"), alias_map)
        to = _resolve_char_ref(item.get("to") or item.get("listener"), alias_map)
        if not frm or not to or _canon_key(frm) == _canon_key(to):
            continue

        self_p = _canon_key(item.get("self") or item.get("xung") or "")
        other_p = _canon_key(item.get("other") or item.get("ho") or "")
        pair_str = str(item.get("pair") or "").strip()
        if (not self_p or not other_p) and "/" in pair_str:
            parts = [_canon_key(p) for p in pair_str.split("/", 1)]
            self_p = self_p or parts[0]
            other_p = other_p or parts[1]
        if not self_p or not other_p:
            continue

        try:
            from_scene = max(1, int(item.get("from_scene") or 1))
        except (TypeError, ValueError):
            from_scene = 1

        entry = {
            "from": frm,
            "to": to,
            "self": self_p,
            "other": other_p,
            "from_scene": from_scene,
        }
        dedup[(_canon_key(frm), _canon_key(to), from_scene)] = entry

    # When cast list is provided, ensure every ordered pair has at least a scene-1 rule
    if characters and len(characters) >= 2:
        for i, ca in enumerate(characters):
            for j, cb in enumerate(characters):
                if i == j:
                    continue
                na = _resolve_char_ref(ca.get("name") or ca.get("id"), alias_map)
                nb = _resolve_char_ref(cb.get("name") or cb.get("id"), alias_map)
                if not na or not nb:
                    continue
                ka, kb = _canon_key(na), _canon_key(nb)
                has_any = any(f == ka and t == kb for (f, t, _) in dedup)
                if not has_any:
                    recip = dedup.get((kb, ka, 1))
                    if recip and recip["self"] in VI_PRONOUN_TOKENS and recip["other"] in VI_PRONOUN_TOKENS:
                        self_p, other_p = recip["other"], recip["self"]
                    else:
                        self_p, other_p = _default_pronoun_pair(ca, cb)
                    dedup[(ka, kb, 1)] = {
                        "from": na,
                        "to": nb,
                        "self": self_p,
                        "other": other_p,
                        "from_scene": 1,
                    }

    cleaned = list(dedup.values())
    cleaned.sort(key=lambda r: (_canon_key(r["from"]), _canon_key(r["to"]), int(r["from_scene"])))
    return cleaned


def address_for(
    table: list[dict[str, Any]] | None,
    speaker: str,
    listener: str,
    scene_num: int = 1,
    characters: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return active pronoun pair {'from', 'to', 'self', 'other', 'from_scene'} at scene_num."""
    if not table or not speaker or not listener:
        return None
    alias_map = _build_char_alias_map(characters)
    spk = _canon_key(_resolve_char_ref(speaker, alias_map))
    lst = _canon_key(_resolve_char_ref(listener, alias_map))
    spk_slug = slugify_vi(spk, "")
    lst_slug = slugify_vi(lst, "")
    sc = max(1, int(scene_num or 1))

    def _matches(rule_val: Any, target_key: str, target_slug: str) -> bool:
        rv = _canon_key(_resolve_char_ref(rule_val, alias_map))
        if rv == target_key:
            return True
        if target_slug and slugify_vi(rv, "") == target_slug:
            return True
        return False

    best_direct: dict[str, Any] | None = None
    best_recip: dict[str, Any] | None = None

    for rule in table:
        if not isinstance(rule, dict):
            continue
        r_scene = max(1, int(rule.get("from_scene") or 1))
        if r_scene > sc:
            continue
        r_from = rule.get("from")
        r_to = rule.get("to")
        if _matches(r_from, spk, spk_slug) and _matches(r_to, lst, lst_slug):
            if best_direct is None or r_scene >= int(best_direct["from_scene"]):
                best_direct = {
                    "from": str(r_from),
                    "to": str(r_to),
                    "self": _canon_key(rule.get("self")),
                    "other": _canon_key(rule.get("other")),
                    "from_scene": r_scene,
                }
        elif _matches(r_from, lst, lst_slug) and _matches(r_to, spk, spk_slug):
            if best_recip is None or r_scene >= int(best_recip["from_scene"]):
                best_recip = {
                    "from": str(speaker),
                    "to": str(listener),
                    "self": _canon_key(rule.get("other")),
                    "other": _canon_key(rule.get("self")),
                    "from_scene": r_scene,
                }

    if best_direct and (best_recip is None or best_direct["from_scene"] >= best_recip["from_scene"]):
        return best_direct
    return best_recip


def _mask_safe_compounds(text: str, extra_names: list[str] | None = None) -> str:
    masked = text.lower()
    for phrase in sorted(VI_SAFE_COMPOUNDS, key=len, reverse=True):
        pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
        masked = re.sub(pattern, " _ ", masked)
    # Mask 3rd-person references like "anh Hùng", "chị Mai", "bác Ba" when followed by another character's name
    for name in extra_names or []:
        clean_name = _canon_key(name)
        if not clean_name:
            continue
        short = clean_name.split()[-1]
        for nm in {clean_name, short}:
            if nm and nm not in VI_PRONOUN_TOKENS:
                pat = r"(?<!\w)(?:anh|chị|em|cô|chú|bác|ông|bà|cậu|dì|thầy)\s+" + re.escape(nm) + r"(?!\w)"
                masked = re.sub(pat, " _ ", masked)
    return masked


def _scan_line_pronoun_errors(
    text: str,
    expected_self: str,
    expected_other: str,
    third_party_names: list[str] | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """Return (wrong_tokens, wrong_self, wrong_other) found in a Vietnamese dialogue line."""
    if not text or not expected_self or not expected_other:
        return ([], [], [])

    exp_self = _canon_key(expected_self)
    exp_other = _canon_key(expected_other)
    allowed = {exp_self, exp_other}
    allowed.update(exp_self.split())
    allowed.update(exp_other.split())

    masked = _mask_safe_compounds(text, extra_names=third_party_names)
    tokens = re.findall(r"[^\W\d_]+", masked, flags=re.UNICODE)

    wrong_all: list[str] = []
    wrong_self: list[str] = []
    wrong_other: list[str] = []

    for tok in tokens:
        t = tok.lower()
        if t in VI_PRONOUN_TOKENS and t not in allowed:
            if t not in wrong_all:
                wrong_all.append(t)
            if t in SELF_ROLE_CANDIDATES and t not in wrong_self:
                wrong_self.append(t)
            elif t in OTHER_ROLE_CANDIDATES and t not in wrong_other:
                wrong_other.append(t)

    # Check explicit vocative "<pronoun> ơi" calling listener by self-pronoun
    vocatives = re.findall(r"(?<!\w)([^\W\d_]+)\s+ơi(?!\w)", masked, flags=re.UNICODE)
    for voc in vocatives:
        v = voc.lower()
        if v in VI_PRONOUN_TOKENS and v != exp_other and v == exp_self:
            tag = f"{v} ơi"
            if tag not in wrong_all:
                wrong_all.append(tag)
            if v not in wrong_other:
                wrong_other.append(v)

    return (wrong_all, wrong_self, wrong_other)


def _preserve_case(template: str, replacement: str) -> str:
    if template and template[:1].isupper() and replacement:
        return replacement[:1].upper() + replacement[1:]
    return replacement


def _mask_compounds_reversible(
    text: str,
    extra_names: list[str] | None = None,
) -> tuple[str, dict[str, str]]:
    """Replace safe Vietnamese compounds & 3rd-person name phrases with unique sentinels."""
    saved: dict[str, str] = {}
    counter = 0

    def _stash(match: re.Match[str]) -> str:
        nonlocal counter
        token = f"\x00SAFE{counter}\x00"
        counter += 1
        saved[token] = match.group(0)
        return token

    patterns: list[str] = [
        r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
        for phrase in sorted(VI_SAFE_COMPOUNDS, key=len, reverse=True)
    ]
    for name in extra_names or []:
        clean_name = _canon_key(name)
        if not clean_name:
            continue
        short = clean_name.split()[-1]
        for nm in {clean_name, short}:
            if nm and nm not in VI_PRONOUN_TOKENS:
                patterns.append(
                    r"(?<!\w)(?:anh|chị|em|cô|chú|bác|ông|bà|cậu|dì|thầy)\s+" + re.escape(nm) + r"(?!\w)"
                )

    masked = text
    for pat in patterns:
        masked = re.sub(pat, _stash, masked, flags=re.IGNORECASE | re.UNICODE)
    return masked, saved


def fix_address_in_line(
    text: str,
    expected_self: str,
    expected_other: str,
    third_party_names: list[str] | None = None,
) -> str:
    """Best-effort rewrite of unambiguous wrong self/other pronouns while preserving safe compounds."""
    if not text or not expected_self or not expected_other:
        return text

    out, saved = _mask_compounds_reversible(text, extra_names=third_party_names)
    allowed = {_canon_key(expected_self), _canon_key(expected_other)}
    allowed.update(_canon_key(expected_self).split())
    allowed.update(_canon_key(expected_other).split())

    for bad_self in SELF_ROLE_CANDIDATES - allowed:
        pat = r"(?<!\w)" + re.escape(bad_self) + r"(?!\w)"
        out = re.sub(
            pat,
            lambda m, repl=expected_self: _preserve_case(m.group(0), repl),
            out,
            flags=re.IGNORECASE | re.UNICODE,
        )
    for bad_other in OTHER_ROLE_CANDIDATES - allowed:
        pat = r"(?<!\w)" + re.escape(bad_other) + r"(?!\w)"
        out = re.sub(
            pat,
            lambda m, repl=expected_other: _preserve_case(m.group(0), repl),
            out,
            flags=re.IGNORECASE | re.UNICODE,
        )

    for token, original in saved.items():
        out = out.replace(token, original)
    return out


def address_lint(
    target: Any,
    table: list[dict[str, Any]] | None = None,
    characters: list[dict[str, Any]] | None = None,
    *,
    speaker: str = "",
    listener: str = "",
    scene_num: int = 1,
    auto_fix: bool = False,
) -> list[dict[str, Any]]:
    """Lint Vietnamese dialogue lines against active pair-wise pronoun rules (including from_scene shifts)."""
    if isinstance(target, dict) and table is None:
        table = target.get("address_table") or []
        characters = characters or target.get("characters")

    active_table = clean_address_table(table or [], None) if table else []
    if not active_table:
        return []

    alias_map = _build_char_alias_map(characters)
    all_char_names = [str(c.get("name") or c.get("id") or "") for c in (characters or [])]
    violations: list[dict[str, Any]] = []

    def _check_line_obj(
        line_dict: dict[str, Any],
        default_scene: int,
        shot_num: int,
        scene_chars: list[str] | None = None,
    ) -> None:
        spk = str(
            line_dict.get("speaker")
            or line_dict.get("from")
            or line_dict.get("character")
            or speaker
            or ""
        ).strip()
        lst = str(
            line_dict.get("to")
            or line_dict.get("listener")
            or line_dict.get("addressee")
            or listener
            or ""
        ).strip()
        if not lst and spk and scene_chars:
            for cand in scene_chars:
                if _canon_key(cand) != _canon_key(spk):
                    lst = cand
                    break
        txt = str(line_dict.get("text") or line_dict.get("line") or line_dict.get("dialogue") or "").strip()
        sc = int(line_dict.get("scene_num") or default_scene or 1)
        if not spk or not lst or not txt:
            return

        rule = address_for(active_table, spk, lst, scene_num=sc, characters=characters)
        if not rule:
            return

        spk_resolved = _resolve_char_ref(spk, alias_map)
        lst_resolved = _resolve_char_ref(lst, alias_map)
        third_parties = [
            nm
            for nm in all_char_names
            if nm and _canon_key(nm) not in {_canon_key(spk_resolved), _canon_key(lst_resolved)}
        ]

        wrong_all, wrong_self, wrong_other = _scan_line_pronoun_errors(
            txt,
            rule["self"],
            rule["other"],
            third_party_names=third_parties,
        )
        if wrong_all:
            if auto_fix:
                fixed = fix_address_in_line(
                    txt,
                    rule["self"],
                    rule["other"],
                    third_party_names=third_parties,
                )
                if "text" in line_dict:
                    line_dict["text"] = fixed
                elif "line" in line_dict:
                    line_dict["line"] = fixed
                elif "dialogue" in line_dict:
                    line_dict["dialogue"] = fixed
            violations.append(
                {
                    "scene_num": sc,
                    "shot_num": shot_num,
                    "speaker": spk,
                    "listener": lst,
                    "to": lst,
                    "text": txt,
                    "expected_self": rule["self"],
                    "expected_other": rule["other"],
                    "from_scene": rule["from_scene"],
                    "wrong_tokens": wrong_all,
                    "wrong_self": wrong_self,
                    "wrong_other": wrong_other,
                    "found": wrong_all,
                    "message": (
                        f"Cảnh {sc} Shot {shot_num}: {spk} -> {lst} dùng sai xưng hô "
                        f"({', '.join(wrong_all)}), quy tắc từ cảnh {rule['from_scene']} là "
                        f"'{rule['self']}/{rule['other']}'."
                    ),
                }
            )

    if isinstance(target, str):
        _check_line_obj({"speaker": speaker, "to": listener, "text": target, "scene_num": scene_num}, scene_num, 1)
        return violations

    if isinstance(target, dict):
        if "shots" in target and isinstance(target["shots"], list):
            return address_lint(target["shots"], active_table, characters, auto_fix=auto_fix)
        if "scenes" in target and isinstance(target["scenes"], list):
            for sc_obj in target["scenes"]:
                sc_no = int(sc_obj.get("scene_num") or 1)
                for sh in sc_obj.get("shots") or []:
                    sh_copy = dict(sh)
                    sh_copy.setdefault("scene_num", sc_no)
                    violations.extend(address_lint([sh_copy], active_table, characters, auto_fix=auto_fix))
            return violations

    if isinstance(target, list):
        for idx, item in enumerate(target):
            if not isinstance(item, dict):
                continue
            sc_no = int(item.get("scene_num") or scene_num or 1)
            sh_no = int(item.get("shot_num") or (idx + 1))
            if "shots" in item and isinstance(item["shots"], list):
                for sub_idx, sh in enumerate(item["shots"]):
                    sh_sc = int(sh.get("scene_num") or sc_no)
                    sh_num = int(sh.get("shot_num") or (sub_idx + 1))
                    sc_chars = [str(c) for c in (sh.get("characters") or item.get("characters") or [])]
                    for ln in sh.get("lines") or []:
                        if isinstance(ln, dict):
                            _check_line_obj(ln, sh_sc, sh_num, sc_chars)
            elif "lines" in item and isinstance(item["lines"], list):
                sc_chars = [str(c) for c in (item.get("characters") or [])]
                for ln in item["lines"]:
                    if isinstance(ln, dict):
                        _check_line_obj(ln, sc_no, sh_no, sc_chars)
            elif any(k in item for k in ("text", "line", "dialogue")):
                _check_line_obj(item, sc_no, sh_no, None)

    return violations


# ---------------------------------------------------------------------------
# 4. 180-Degree Screen Axis, Framing, Camera Variety & Story Lint
# ---------------------------------------------------------------------------


def scene_sides(
    scene_or_items: Any,
    characters: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Lock characters in a scene onto 180-degree screen sides ('left', 'right', 'center')."""
    alias_map = _build_char_alias_map(characters)
    ordered_names: list[str] = []
    seen_keys: set[str] = set()
    preset_sides: dict[str, str] = {}

    def _add_char(raw_ref: Any) -> None:
        if isinstance(raw_ref, dict):
            ref_val = raw_ref.get("name") or raw_ref.get("id") or ""
        else:
            ref_val = str(raw_ref or "").strip()
        if not ref_val:
            return
        resolved = _resolve_char_ref(ref_val, alias_map)
        ck = _canon_key(resolved)
        if ck and ck not in seen_keys:
            seen_keys.add(ck)
            ordered_names.append(resolved)

    if isinstance(scene_or_items, dict):
        if isinstance(scene_or_items.get("sides"), dict):
            for k, v in scene_or_items["sides"].items():
                if v in ("left", "right", "center"):
                    rk = _resolve_char_ref(k, alias_map)
                    preset_sides[_canon_key(rk)] = v
                    _add_char(rk)
        for ch in scene_or_items.get("characters") or []:
            _add_char(ch)
        for sh in scene_or_items.get("shots") or []:
            if isinstance(sh, dict):
                for ch in sh.get("characters") or []:
                    _add_char(ch)
                for ln in sh.get("lines") or []:
                    if isinstance(ln, dict):
                        _add_char(ln.get("speaker"))
                        _add_char(ln.get("to") or ln.get("listener"))
    elif isinstance(scene_or_items, list):
        for item in scene_or_items:
            if isinstance(item, str):
                _add_char(item)
            elif isinstance(item, dict):
                if any(k in item for k in ("shot_num", "lines", "action", "camera", "veo_prompt")):
                    if isinstance(item.get("sides"), dict):
                        for k, v in item["sides"].items():
                            if v in ("left", "right", "center"):
                                rk = _resolve_char_ref(k, alias_map)
                                preset_sides.setdefault(_canon_key(rk), v)
                                _add_char(rk)
                    for ch in item.get("characters") or []:
                        _add_char(ch)
                    for ln in item.get("lines") or []:
                        if isinstance(ln, dict):
                            _add_char(ln.get("speaker"))
                            _add_char(ln.get("to") or ln.get("listener"))
                else:
                    _add_char(item)

    sides: dict[str, str] = {}
    used_lr: set[str] = set()
    for name in ordered_names:
        ck = _canon_key(name)
        if ck in preset_sides and preset_sides[ck] not in used_lr:
            sides[name] = preset_sides[ck]
            if preset_sides[ck] in ("left", "right"):
                used_lr.add(preset_sides[ck])

    for name in ordered_names:
        if name in sides:
            continue
        if "left" not in used_lr:
            sides[name] = "left"
            used_lr.add("left")
        elif "right" not in used_lr:
            sides[name] = "right"
            used_lr.add("right")
        else:
            sides[name] = "center"

    return sides


def framing_for_shot(
    shot: dict[str, Any],
    shot_index_in_scene: int = 0,
    total_shots_in_scene: int = 4,
    sides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compute shot size, 180-degree screen placement, and speaker->listener gaze axis."""
    active_sides = dict(sides or shot.get("sides") or scene_sides([shot]))
    canon_sides = {_canon_key(k): v for k, v in active_sides.items()}

    lines = [ln for ln in (shot.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
    beat = _canon_key(shot.get("beat_type") or shot.get("type") or "")

    if "establish" in beat or "toàn" in beat or (shot_index_in_scene == 0 and not beat):
        shot_size = "wide establishing shot"
        beat_type = "establishing"
    elif "three_shot" in beat or "three-shot" in beat or "three shot" in beat:
        shot_size = "three-shot depth staging"
        beat_type = "three_shot"
    elif "full_shot" in beat or "full shot" in beat:
        shot_size = "full shot"
        beat_type = "full_shot"
    elif "two_shot" in beat or "two-shot" in beat or "two shot" in beat:
        shot_size = "medium two-shot / over-the-shoulder"
        beat_type = "two_shot"
    elif "insert" in beat or "cận đạo cụ" in beat or ("prop" in beat and not lines):
        shot_size = "close-up prop insert shot"
        beat_type = "insert"
    elif "pov" in beat or "góc nhìn" in beat or "point of view" in beat:
        shot_size = "point-of-view (POV) shot"
        beat_type = "pov"
    elif "reaction" in beat or "phản ứng" in beat or (not lines and shot_index_in_scene > 0):
        shot_size = "close-up reaction shot"
        beat_type = "reaction"
    elif "climax" in beat or "cao trào" in beat or int(shot.get("tension") or 0) >= 4:
        shot_size = "tight emotional close-up"
        beat_type = "climax"
    elif shot_index_in_scene % 2 == 1:
        shot_size = "medium two-shot / over-the-shoulder"
        beat_type = "dialogue"
    else:
        shot_size = "medium close-up"
        beat_type = "dialogue"

    speaker = ""
    listener = ""
    if lines:
        speaker = str(lines[0].get("speaker") or "").strip()
        listener = str(lines[0].get("to") or lines[0].get("listener") or "").strip()

    if not listener and speaker:
        for ch_name in active_sides:
            if _canon_key(ch_name) != _canon_key(speaker):
                listener = ch_name
                break

    speaker_side = canon_sides.get(_canon_key(speaker), "left" if speaker else "")
    listener_side = canon_sides.get(
        _canon_key(listener),
        "right" if speaker_side == "left" else ("left" if speaker_side == "right" else ""),
    )

    if speaker_side == "left":
        look_direction = "screen-right"
    elif speaker_side == "right":
        look_direction = "screen-left"
    elif speaker_side == "center":
        # P5 Katz 3-char triangular eyeline: apex/3rd character looks toward active listener's side,
        # NEVER collapsing blindly into staring at the camera lens or forced camera_left.
        if listener_side == "left":
            look_direction = "screen-left"
        elif listener_side == "right":
            look_direction = "screen-right"
        else:
            look_direction = "screen-right"
    else:
        look_direction = "screen-right"

    placement_parts = [f"{ch} on {pos.upper()} of frame" for ch, pos in active_sides.items()]
    axis_note = "; ".join(placement_parts) if placement_parts else "balanced cinematic composition"
    if speaker and listener:
        axis_note += f" ({speaker} [{speaker_side.upper()}] looks {look_direction} toward {listener} [{listener_side.upper()}])"

    return {
        "shot_size": shot_size,
        "framing": str(shot.get("framing") or shot_size),
        "beat_type": beat_type,
        "sides": active_sides,
        "speaker": speaker,
        "listener": listener,
        "speaker_side": speaker_side,
        "listener_side": listener_side,
        "look_direction": look_direction,
        "axis_note": axis_note,
    }


def assign_cameras(shots: list[dict[str, Any]], max_consecutive: int = 3) -> list[dict[str, Any]]:
    """Assign cinematic camera movements while honoring static-first Katz grammar, <=20% push/zoom cap, and streak caps."""
    cap = max(1, int(max_consecutive or 3))
    raw_list = list(shots or [])
    total_n = len(raw_list)
    max_push_allowed = max(1, int(total_n * 0.20)) if total_n >= 5 else (1 if total_n >= 2 else 0)
    push_used = 0
    shots_since_push = 99
    result: list[dict[str, Any]] = []
    streak_move = ""
    streak_len = 0

    scene_seen: set[int] = set()
    non_push_pool = [m for m in CAMERA_MOVES if "push-in" not in m and "zoom" not in m]

    def _is_push_cue(cue: str) -> bool:
        low = _canon_key(cue)
        return ("push-in" in low or "push in" in low or "zoom-in" in low or "zoom in" in low or "dolly-in" in low or "dolly in" in low) and "out" not in low

    for idx, raw_shot in enumerate(raw_list):
        shot = copy.deepcopy(raw_shot or {})
        sc_num = int(shot.get("scene_num") or 1)
        is_scene_opening = sc_num not in scene_seen
        scene_seen.add(sc_num)

        current = _normalize_camera_cue(str(shot.get("camera") or shot.get("camera_move") or "").strip())
        if not current:
            beat = _canon_key(shot.get("beat_type") or "")
            if is_scene_opening or "establish" in beat:
                current = "locked-off static" if idx % 2 == 0 else "gentle pan right"
            elif "insert" in beat:
                current = "subtle rack focus"
            elif "reaction" in beat:
                current = "locked-off static"
            elif "climax" in beat:
                current = "locked-off static" if idx % 2 == 0 else "subtle rack focus"
            else:
                current = non_push_pool[idx % len(non_push_pool)]

        # P5.5 F-H2: Enforce Katz Push/Zoom hard cap (<= 20%, 0 back-to-back, cooldown >= 2, never forced on shot 0)
        if _is_push_cue(current):
            if (is_scene_opening and total_n >= 2) or shots_since_push < 2 or push_used >= max_push_allowed:
                alt_non_push = [m for m in non_push_pool if _canon_key(m) != streak_move] or non_push_pool
                if alt_non_push:
                    current = alt_non_push[idx % len(alt_non_push)]

        norm_cur = _canon_key(current)
        if norm_cur == streak_move and streak_len >= cap:
            # Pick a distinct contrasting non-push move first to prevent push-in spam
            alt_pool = [m for m in non_push_pool if _canon_key(m) != streak_move] or [
                m for m in CAMERA_MOVES if _canon_key(m) != streak_move
            ]
            if alt_pool:
                current = alt_pool[idx % len(alt_pool)]
                norm_cur = _canon_key(current)

        if _is_push_cue(current):
            push_used += 1
            shots_since_push = 0
        else:
            shots_since_push += 1

        if norm_cur == streak_move:
            streak_len += 1
        else:
            streak_move = norm_cur
            streak_len = 1

        shot["camera"] = current
        shot["camera_move"] = current
        result.append(shot)

    return result


def pick_cold_open_shot(shots: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Select the highest-tension shot in the second half of the film for the 3s Cold Open Hook."""
    if not shots:
        return None
    n = len(shots)
    start_idx = n // 2
    end_idx = n - 1 if n >= 4 else n
    candidates = list(enumerate(shots[start_idx:end_idx], start=start_idx))
    if not candidates:
        candidates = [(n - 1, shots[-1])]

    best_idx, best_shot = candidates[0]
    best_score = -1.0

    for idx, sh in candidates:
        score = float(sh.get("hook_score") or sh.get("tension") or 0.0) * 3.0
        beat = _canon_key(sh.get("beat_type") or "")
        if "climax" in beat or "turning" in beat or "cao trào" in beat:
            score += 6.0
        action = str(sh.get("action") or sh.get("visual") or "")
        lines = sh.get("lines") or []
        joined_lines = " ".join(str(ln.get("text") or "") for ln in lines if isinstance(ln, dict))
        if "!" in joined_lines or "?" in joined_lines:
            score += 3.0
        if lines:
            score += 2.0
        if any(w in _canon_key(action + " " + joined_lines) for w in ("bất ngờ", "sững sờ", "bí mật", "chạy", "khóc", "vỡ", "hé lộ", "đối mặt", "shock", "reveal")):
            score += 4.0
        cam = _canon_key(sh.get("camera") or "")
        if "push-in" in cam or "handheld" in cam:
            score += 1.5
        if score > best_score:
            best_score = score
            best_idx = idx
            best_shot = sh

    shot_num = int(best_shot.get("shot_num") or (best_idx + 1))
    return {
        "shot_index": best_idx,
        "shot_num": shot_num,
        "scene_num": int(best_shot.get("scene_num") or 1),
        "score": round(best_score, 2),
        "shot": best_shot,
    }


def check_speech_budget(
    shot: dict[str, Any],
    *,
    words_per_sec: float = 2.5,
    safety_margin_sec: float = 0.8,
) -> dict[str, Any]:
    """Validate Vietnamese spoken word count against shot duration: word_count / 2.5 <= duration_sec - 0.8."""
    duration_sec = float(shot.get("duration_sec") or 8.0)
    raw_lines = [
        str(ln.get("text") or "").strip()
        for ln in (shot.get("lines") or [])
        if isinstance(ln, dict) and str(ln.get("text") or "").strip()
    ]
    word_count = sum(len(re.findall(r"[^\W_]+", txt, flags=re.UNICODE)) for txt in raw_lines)
    max_speech_sec = max(0.5, duration_sec - safety_margin_sec)
    estimated_sec = round(word_count / words_per_sec, 2) if words_per_sec > 0 else 0.0
    max_words = max(1, int(max_speech_sec * words_per_sec))
    ok = (word_count == 0) or (word_count / words_per_sec <= max_speech_sec + 1e-9)
    return {
        "ok": ok,
        "word_count": word_count,
        "max_words": max_words,
        "estimated_sec": estimated_sec,
        "max_speech_sec": round(max_speech_sec, 2),
        "duration_sec": duration_sec,
    }


def story_lint(
    bible_or_shots: Any,
    shots: list[dict[str, Any]] | None = None,
    characters: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate scene establishing openings, reaction beats, 180-axis locks, camera streaks, pronouns, and Cold Open hook."""
    bible: dict[str, Any] = {}
    if isinstance(bible_or_shots, dict):
        bible = bible_or_shots
        if shots is None:
            if isinstance(bible.get("shots"), list):
                shots = bible["shots"]
            elif isinstance(bible.get("scenes"), list):
                flat: list[dict[str, Any]] = []
                for sc in bible["scenes"]:
                    for sh in sc.get("shots") or []:
                        s_copy = dict(sh)
                        s_copy.setdefault("scene_num", sc.get("scene_num", 1))
                        flat.append(s_copy)
                shots = flat
        characters = characters or bible.get("characters")
    elif isinstance(bible_or_shots, list) and shots is None:
        shots = bible_or_shots

    shot_list = list(shots or [])
    issues: list[dict[str, Any]] = []

    # Group shots by scene
    by_scene: dict[int, list[dict[str, Any]]] = {}
    for idx, sh in enumerate(shot_list):
        sc_no = int(sh.get("scene_num") or 1)
        sh_copy = dict(sh)
        sh_copy.setdefault("shot_num", idx + 1)
        by_scene.setdefault(sc_no, []).append(sh_copy)

    for sc_no, sc_shots in sorted(by_scene.items()):
        first = sc_shots[0]
        first_framing = _canon_key(
            f"{first.get('framing', '')} {first.get('shot_size', '')} {first.get('beat_type', '')} {first.get('frame_prompt', '')}"
        )
        if not any(tok in first_framing for tok in ("wide", "establish", "toàn", "opening")):
            issues.append(
                {
                    "type": "missing_establishing",
                    "scene_num": sc_no,
                    "shot_num": first["shot_num"],
                    "message": f"Cảnh {sc_no} nên mở đầu bằng khung hình toàn cảnh (wide establishing shot).",
                }
            )

        if len(sc_shots) >= 2:
            has_reaction = False
            consec_talk = 0
            for sh in sc_shots:
                desc = _canon_key(
                    f"{sh.get('beat_type', '')} {sh.get('framing', '')} {sh.get('action', '')}"
                )
                lines = [ln for ln in (sh.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
                is_breather = any(
                    tok in desc for tok in ("reaction", "phản ứng", "lắng nghe", "ánh mắt", "im lặng", "insert", "pov")
                ) or not lines
                if is_breather:
                    has_reaction = True
                    consec_talk = 0
                else:
                    consec_talk += 1
                    if consec_talk > 5:
                        issues.append(
                            {
                                "type": "dialogue_streak",
                                "scene_num": sc_no,
                                "shot_num": sh["shot_num"],
                                "message": f"Cảnh {sc_no} Shot {sh['shot_num']}: {consec_talk} shot thoại liên tiếp chưa có nhịp phản ứng hoặc cắt cảnh lắng nghe.",
                            }
                        )
                        break
            if not has_reaction:
                issues.append(
                    {
                        "type": "missing_reaction",
                        "scene_num": sc_no,
                        "shot_num": sc_shots[-1]["shot_num"],
                        "message": f"Cảnh {sc_no} thiếu nhịp cận cảnh phản ứng (reaction beat).",
                    }
                )

        # Check 180-degree side lock within scene
        locked_sides: dict[str, str] = {}
        for sh in sc_shots:
            for ch_name, side in (sh.get("sides") or {}).items():
                ck = _canon_key(ch_name)
                if side in ("left", "right"):
                    if ck in locked_sides and locked_sides[ck] != side:
                        issues.append(
                            {
                                "type": "axis_flip",
                                "scene_num": sc_no,
                                "shot_num": sh["shot_num"],
                                "character": ch_name,
                                "message": f"Cảnh {sc_no} Shot {sh['shot_num']}: {ch_name} bị lật trục 180° ({locked_sides[ck]} -> {side}).",
                            }
                        )
                    else:
                        locked_sides[ck] = side

    # Camera variety streak check
    streak_cam = ""
    streak_count = 0
    for sh in shot_list:
        cam = _canon_key(sh.get("camera") or sh.get("camera_move") or "")
        if cam and cam == streak_cam:
            streak_count += 1
            if streak_count > 3:
                issues.append(
                    {
                        "type": "camera_monotony",
                        "scene_num": int(sh.get("scene_num") or 1),
                        "shot_num": int(sh.get("shot_num") or 1),
                        "camera": cam,
                        "message": f"Quá 3 shot liên tiếp dùng cùng chuyển động máy '{cam}'.",
                    }
                )
        else:
            streak_cam = cam
            streak_count = 1 if cam else 0

        # Speech Budget Guard: word_count / 2.5 <= duration_sec - 0.8
        s_budget = check_speech_budget(sh)
        if not s_budget["ok"]:
            issues.append(
                {
                    "type": "speech_budget_overflow",
                    "scene_num": int(sh.get("scene_num") or 1),
                    "shot_num": int(sh.get("shot_num") or 1),
                    "word_count": s_budget["word_count"],
                    "max_words": s_budget["max_words"],
                    "estimated_sec": s_budget["estimated_sec"],
                    "max_speech_sec": s_budget["max_speech_sec"],
                    "message": (
                        f"Cảnh {int(sh.get('scene_num') or 1)} Shot {int(sh.get('shot_num') or 1)}: "
                        f"thoại dài {s_budget['word_count']} từ (~{s_budget['estimated_sec']}s > giới hạn "
                        f"{s_budget['max_speech_sec']}s cho shot {int(s_budget['duration_sec'])}s, tối đa {s_budget['max_words']} từ)."
                    ),
                }
            )

    pronoun_issues: list[dict[str, Any]] = []
    if bible.get("address_table"):
        pronoun_issues = address_lint(shot_list, bible["address_table"], characters)
        for pi in pronoun_issues:
            issues.append({"type": "pronoun_violation", **pi})

    hook_pick = pick_cold_open_shot(shot_list)
    declared_hook = bible.get("hook_shot_num")
    if shot_list and declared_hook is not None:
        try:
            dh = int(declared_hook)
            valid_nums = {int(s.get("shot_num") or (i + 1)) for i, s in enumerate(shot_list)}
            if dh not in valid_nums:
                issues.append(
                    {
                        "type": "invalid_hook",
                        "scene_num": 1,
                        "shot_num": dh,
                        "message": f"hook_shot_num={dh} không tồn tại trong danh sách shot ({len(shot_list)} shot).",
                    }
                )
        except (TypeError, ValueError):
            issues.append(
                {
                    "type": "invalid_hook",
                    "scene_num": 1,
                    "shot_num": 1,
                    "message": "hook_shot_num không hợp lệ.",
                }
            )

    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "pronoun_issues": pronoun_issues,
        "hook_shot_num": hook_pick["shot_num"] if hook_pick else None,
        "hook_shot_index": hook_pick["shot_index"] if hook_pick else None,
        "hook_pick": hook_pick,
    }


# ---------------------------------------------------------------------------
# 5. Prompt Builders & Normalizers (Series Bible + Film Bible + Flow Imagen/Veo)
# ---------------------------------------------------------------------------


def build_series_plan_prompt(idea: str, settings: dict[str, Any] | None = None) -> str:
    """Build structured JSON prompt for multi-episode Series Bible creation."""
    cfg = settings or {}
    ep_count = max(2, int(cfg.get("episode_count") or 3))
    ep_minutes = float(cfg.get("episode_minutes") or cfg.get("minutes") or 1.0)
    accent = normalize_accent(cfg.get("accent") or cfg.get("default_accent") or "Nam")
    style = str(cfg.get("visual_style") or cfg.get("style") or "Cinematic realistic Vietnamese drama, 35mm film lens")
    ratio = str(cfg.get("aspect_ratio") or cfg.get("default_ratio") or "16:9")
    custom_eps = (
        cfg.get("custom_episodes")
        or cfg.get("custom_synopses")
        or cfg.get("episode_synopses")
        or cfg.get("episode_outlines")
        or []
    )
    budget = story_budget(ep_minutes)

    custom_block = ""
    if custom_eps:
        custom_block = "\nĐề cương từng tập do đạo diễn chỉ định (BẮT BUỘC bám sát):\n" + json.dumps(
            custom_eps, ensure_ascii=False, indent=2
        )

    return f"""Bạn là biên kịch trưởng và đạo diễn điện ảnh Việt Nam. Hãy lập **Series Bible (Hồ sơ Phim Bộ Nhiều Tập)** nhất quán 100% xuyên suốt {ep_count} tập.

Ý tưởng gốc: {idea}
Số tập: {ep_count} tập (mỗi tập {ep_minutes} phút ~ {budget['shot_count']} shot x 8 giây)
Tỷ lệ khung hình: {ratio}
Phong cách hình ảnh: {style}
Giọng vùng miền khóa toàn bộ phim: Miền {accent}
Giới hạn nhân vật cố định: tối đa {max(3, budget['max_characters'] + 1)} nhân vật chính/phụ.{custom_block}

Trả về DUY NHẤT 1 JSON object hợp lệ theo cấu trúc:
{{
  "title": "Tên bộ phim",
  "logline": "Tóm tắt 1-2 câu hấp dẫn",
  "central_question": "Câu hỏi xuyên suốt giữ chân khán giả qua tất cả các tập",
  "genre": "Thể loại",
  "bgm_mood": "warm | tense | melancholy | uplifting",
  "visual_style": "{style}",
  "aspect_ratio": "{ratio}",
  "accent": "{accent}",
  "characters": [
    {{
      "id": "char_slug",
      "name": "Tên nhân vật",
      "gender": "male | female",
      "age": 26,
      "role": "Vai trò",
      "appearance": "Mô tả chi tiết khuôn mặt, kiểu tóc, dáng người bằng tiếng Anh để vẽ Imagen đồng nhất",
      "wardrobe": "Trang phục đặc trưng xuyên suốt bộ phim bằng tiếng Anh",
      "personality": "Tính cách cốt lõi"
    }}
  ],
  "locations": [
    {{
      "id": "loc_slug",
      "name": "Tên bối cảnh",
      "description": "Mô tả không gian, kiến trúc, ánh sáng bằng tiếng Anh (NO text/signboards)"
    }}
  ],
  "props": [
    {{
      "id": "prop_slug",
      "name": "Tên đạo cụ định danh",
      "description": "Mô tả chi tiết vật liệu, màu sắc, kích thước đạo cụ bằng tiếng Anh"
    }}
  ],
  "address_table": [
    {{"from": "Tên A", "to": "Tên B", "self": "anh", "other": "em", "from_scene": 1}}
  ],
  "episodes": [
    {{
      "episode_num": 1,
      "title": "Tên tập 1",
      "synopsis": "Tóm tắt diễn biến tập 1",
      "turning_point": "Bước ngoặt chính của tập",
      "hook": "Cliffhanger gay cấn cuối tập khiến khán giả phải xem tập tiếp theo"
    }}
  ]
}}"""


def _fallback_characters(idea: str, max_chars: int, accent: str) -> list[dict[str, Any]]:
    defaults = [
        {
            "id": "minh",
            "name": "Minh",
            "gender": "male",
            "age": 28,
            "role": "Nhân vật chính",
            "appearance": "28-year-old Vietnamese man, sharp expressive eyes, short neat black hair, lean build",
            "wardrobe": "dark olive linen overshirt over charcoal tee, worn leather wristwatch",
            "personality": "Điềm tĩnh nhưng chất chứa bí mật",
        },
        {
            "id": "linh",
            "name": "Linh",
            "gender": "female",
            "age": 25,
            "role": "Đối trọng chính",
            "appearance": "25-year-old Vietnamese woman, warm intelligent gaze, shoulder-length layered black hair",
            "wardrobe": "emerald silk blouse with tailored cream trousers, delicate silver pendant",
            "personality": "Sắc sảo, quyết đoán, giàu cảm xúc",
        },
        {
            "id": "ong_ba",
            "name": "Ông Bảy",
            "gender": "male",
            "age": 62,
            "role": "Người giữ manh mối",
            "appearance": "62-year-old Vietnamese elder man, silver-streaked hair, weathered kind face, deep eyes",
            "wardrobe": "traditional earth-toned cotton button shirt",
            "personality": "Trầm mặc, từng trải",
        },
    ]
    return cast_voices(defaults[: max(2, max_chars)], accent=accent)


def normalize_series_bible(
    raw: dict[str, Any] | None,
    idea: str = "",
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalize and complete a Series Bible with locked voices, pronoun matrix, and cliffhanger episodes."""
    data = copy.deepcopy(raw or {}) if isinstance(raw, dict) else {}
    cfg = settings or {}
    ep_count = max(1, min(30, int(cfg.get("episode_count") or len(data.get("episodes") or []) or 3)))
    ep_minutes = float(cfg.get("episode_minutes") or cfg.get("minutes") or 1.0)
    accent = normalize_accent(cfg.get("accent") or data.get("accent") or cfg.get("default_accent") or "Nam")
    style = str(
        cfg.get("visual_style")
        or cfg.get("style")
        or data.get("visual_style")
        or data.get("style")
        or "Cinematic realistic Vietnamese drama, 35mm anamorphic"
    )
    ratio = str(cfg.get("aspect_ratio") or data.get("aspect_ratio") or cfg.get("default_ratio") or "16:9")
    mood = str(cfg.get("bgm_mood") or data.get("bgm_mood") or "warm").lower()
    if mood not in ("warm", "tense", "melancholy", "uplifting"):
        mood = "warm"

    budget = story_budget(ep_minutes)
    raw_chars = data.get("characters") or data.get("cast") or []
    if not isinstance(raw_chars, list) or len(raw_chars) == 0:
        characters = _fallback_characters(idea, max(3, budget["max_characters"]), accent)
    else:
        trimmed = raw_chars[: max(3, budget["max_characters"] + 1)]
        for i, ch in enumerate(trimmed):
            ch.setdefault("id", slugify_vi(ch.get("name") or f"char_{i + 1}", f"char_{i + 1}"))
            ch.setdefault("name", f"Nhân vật {i + 1}")
            ch.setdefault("appearance", f"Vietnamese {ch.get('gender', 'adult')} character, expressive cinematic face")
            ch.setdefault("wardrobe", "consistent contemporary casual attire, muted natural palette")
        characters = cast_voices(trimmed, accent=accent)

    raw_locs = data.get("locations") or []
    if not isinstance(raw_locs, list) or not raw_locs:
        raw_locs = [
            {
                "id": "boi_canh_chinh",
                "name": "Quán trà chiều phố cổ",
                "description": "Atmospheric Vietnamese wooden tea house interior, warm lantern rim light, rain on window",
            },
            {
                "id": "san_thuong_dem",
                "name": "Sân thượng nhìn ra thành phố",
                "description": "Quiet Saigon rooftop at dusk, emerald neon bokeh in distance, wet concrete reflections",
            },
        ]
    locations = []
    for i, loc in enumerate(raw_locs[: max(2, budget["max_locations"] + 1)]):
        if isinstance(loc, dict):
            locations.append(
                {
                    "id": slugify_vi(loc.get("id") or loc.get("name") or f"loc_{i + 1}", f"loc_{i + 1}"),
                    "name": str(loc.get("name") or f"Bối cảnh {i + 1}"),
                    "description": str(
                        loc.get("description")
                        or "Cinematic Vietnamese location, natural atmospheric lighting, clean background without text"
                    ),
                }
            )

    raw_props = data.get("props") or []
    if not isinstance(raw_props, list) or not raw_props:
        raw_props = [
            {
                "id": "ky_vat_chinh",
                "name": "Chiếc đồng hồ quả quýt cũ",
                "description": "Vintage brass pocket watch with a hairline crack on the crystal and faded green ribbon",
            }
        ]
    props = []
    for i, pr in enumerate(raw_props[: max(1, budget["max_props"])]):
        if isinstance(pr, dict):
            props.append(
                {
                    "id": slugify_vi(pr.get("id") or pr.get("name") or f"prop_{i + 1}", f"prop_{i + 1}"),
                    "name": str(pr.get("name") or f"Đạo cụ {i + 1}"),
                    "description": str(pr.get("description") or "Distinctive hero prop, detailed material texture, clean studio look"),
                }
            )

    address_table = clean_address_table(data.get("address_table"), characters)

    custom_outlines = (
        cfg.get("custom_episodes")
        or cfg.get("custom_synopses")
        or cfg.get("episode_synopses")
        or cfg.get("episode_outlines")
        or []
    )
    raw_eps = data.get("episodes") or []
    episodes: list[dict[str, Any]] = []
    base_idea = str(idea or data.get("logline") or "Hành trình khám phá sự thật bị chôn giấu").strip()

    for ep_no in range(1, ep_count + 1):
        src = {}
        for item in raw_eps:
            if isinstance(item, dict) and int(item.get("episode_num") or 0) == ep_no:
                src = item
                break
        if not src and ep_no - 1 < len(raw_eps) and isinstance(raw_eps[ep_no - 1], dict):
            src = raw_eps[ep_no - 1]

        custom_text = ""
        if isinstance(custom_outlines, list) and ep_no - 1 < len(custom_outlines):
            co = custom_outlines[ep_no - 1]
            custom_text = str(co.get("synopsis") or co.get("summary") or co if isinstance(co, dict) else co).strip()

        ep_title = str(src.get("title") or f"Bước ngoặt phần {ep_no}").strip()
        synopsis = custom_text or str(
            src.get("synopsis")
            or src.get("summary")
            or f"Tập {ep_no}: {characters[0]['name']} và {characters[1]['name']} đối diện manh mối mới xoay quanh {base_idea}."
        ).strip()
        hook = str(
            src.get("hook")
            or (
                f"Cuối Tập {ep_no}, một bí mật bất ngờ hé lộ khiến {characters[0]['name']} không thể quay đầu."
                if ep_no < ep_count
                else f"Khép lại hành trình với quyết định cuối cùng của {characters[0]['name']} và {characters[1]['name']}."
            )
        ).strip()
        episodes.append(
            {
                "episode_num": ep_no,
                "title": ep_title,
                "synopsis": synopsis,
                "summary": synopsis,
                "turning_point": str(src.get("turning_point") or synopsis),
                "hook": hook,
                "status": str(src.get("status") or "pending"),
                "film_id": src.get("film_id"),
            }
        )

    title = str(data.get("title") or cfg.get("name") or (idea[:48].strip() if idea else "Phim Bộ Flow Studio")).strip()
    central_q = str(
        data.get("central_question")
        or data.get("overarching_question")
        or f"Liệu {characters[0]['name']} và {characters[1]['name']} có tìm ra sự thật cuối cùng?"
    ).strip()

    return {
        "title": title,
        "logline": str(data.get("logline") or base_idea),
        "central_question": central_q,
        "overarching_question": central_q,
        "genre": str(data.get("genre") or "Chính kịch điện ảnh"),
        "bgm_mood": mood,
        "visual_style": style,
        "aspect_ratio": ratio,
        "accent": accent,
        "episode_count": ep_count,
        "episode_minutes": ep_minutes,
        "characters": characters,
        "locations": locations,
        "props": props,
        "address_table": address_table,
        "episodes": episodes,
    }


def series_context_block(
    series_bible: dict[str, Any],
    episode_num: int,
    prior_summaries: list[str] | None = None,
) -> str:
    """Format locked Series Bible continuity block injected into Episode N script prompts."""
    eps = series_bible.get("episodes") or []
    ep_obj = next((e for e in eps if int(e.get("episode_num") or 0) == episode_num), None)
    if ep_obj is None and 0 <= episode_num - 1 < len(eps):
        ep_obj = eps[episode_num - 1]
    next_ep = next((e for e in eps if int(e.get("episode_num") or 0) == episode_num + 1), None)

    priors = list(prior_summaries or [])
    if not priors and episode_num > 1:
        for e in eps:
            en = int(e.get("episode_num") or 0)
            if 1 <= en < episode_num:
                priors.append(f"- Tập {en} ({e.get('title', '')}): {e.get('synopsis', '')} -> Kết tập: {e.get('hook', '')}")

    prior_txt = "\n".join(priors) if priors else "- Đây là Tập 1 mở màn toàn bộ câu chuyện."
    next_txt = (
        f"Tập {episode_num + 1} tiếp theo ({next_ep.get('title', '')}): phải gieo cliffhanger dẫn sang tập này!"
        if next_ep
        else "Đây là TẬP CUỐI: giải quyết trọn vẹn câu hỏi trung tâm của cả bộ phim."
    )

    return (
        f"=== HỒ SƠ PHIM BỘ CỐ ĐỊNH (SERIES CONTINUITY LOCK) ===\n"
        f"Tên bộ phim: {series_bible.get('title', '')} — Tập {episode_num}/{len(eps) or episode_num}\n"
        f"Câu hỏi xuyên suốt: {series_bible.get('central_question', '')}\n"
        f"Tóm tắt các tập trước:\n{prior_txt}\n"
        f"Nhiệm vụ Tập {episode_num} ({(ep_obj or {}).get('title', '')}): {(ep_obj or {}).get('synopsis', '')}\n"
        f"Cliffhanger cuối Tập {episode_num}: {(ep_obj or {}).get('hook', '')}\n"
        f"Định hướng tập kế: {next_txt}\n"
        f"Dàn nhân vật cố định (KHÔNG ĐỔI TÊN, NGOẠI HÌNH, GIỌNG; có thể thêm tối đa 2 nhân vật phụ riêng của tập nếu cần): "
        f"{json.dumps(series_bible.get('characters', []), ensure_ascii=False)}\n"
        f"Bảng xưng hô cố định (BẮT BUỘC TUÂN THỦ): "
        f"{json.dumps(series_bible.get('address_table', []), ensure_ascii=False)}\n"
        f"Bối cảnh & Đạo cụ cố định (có thể thêm tối đa 2 bối cảnh/đạo cụ riêng cho tập nếu cần): "
        f"{json.dumps({'locations': series_bible.get('locations', []), 'props': series_bible.get('props', [])}, ensure_ascii=False)}"
    )


def build_film_plan_prompt(
    idea: str,
    settings: dict[str, Any] | None = None,
    series_ctx: dict[str, Any] | str | None = None,
) -> str:
    """Build structured JSON prompt for Single Film or Episode N Story Bible."""
    cfg = settings or {}
    minutes = float(cfg.get("minutes") or cfg.get("episode_minutes") or 1.0)
    shot_sec = int(cfg.get("shot_sec") or 8)
    budget = story_budget(minutes, shot_sec=shot_sec)
    accent = normalize_accent(cfg.get("accent") or cfg.get("default_accent") or "Nam")
    style = str(cfg.get("visual_style") or cfg.get("style") or "Cinematic realistic Vietnamese drama, 35mm film lens")
    ratio = str(cfg.get("aspect_ratio") or cfg.get("default_ratio") or "16:9")

    series_section = ""
    if isinstance(series_ctx, str) and series_ctx.strip():
        series_section = "\n\n" + series_ctx.strip() + "\n"
    elif isinstance(series_ctx, dict) and series_ctx:
        sb = series_ctx.get("series_bible") or series_ctx
        ep_num = int(series_ctx.get("episode_num") or cfg.get("episode_num") or 1)
        priors = series_ctx.get("prior_summaries")
        series_section = "\n\n" + series_context_block(sb, ep_num, priors) + "\n"

    return f"""Bạn là đạo diễn & biên kịch điện ảnh Việt Nam. Hãy lập **Film Story Bible** chặt chẽ cho bộ phim thời lượng {minutes} phút ({budget['shot_count']} shot x {shot_sec}s, chia thành đúng {budget['scene_count']} cảnh).
{series_section}
Ý tưởng trọng tâm: {idea}
Ngân sách câu chuyện (Story Budget):
- Tổng số shot: {budget['shot_count']} shot ({budget['total_sec']} giây)
- Số cảnh (scenes): {budget['scene_count']} cảnh
- Tối đa nhân vật: {budget['max_characters']} | Tối đa bối cảnh: {budget['max_locations']} | Tối đa bước nhảy thời gian: {budget['max_time_jumps']}
- Tỷ lệ khung hình: {ratio} | Phong cách: {style}
- Giọng thoại khóa toàn phim: Miền {accent}

Trả về DUY NHẤT 1 JSON object hợp lệ:
{{
  "title": "Tên phim / Tên tập",
  "logline": "Tóm tắt 1-2 câu",
  "bgm_mood": "warm | tense | melancholy | uplifting",
  "visual_style": "{style}",
  "aspect_ratio": "{ratio}",
  "accent": "{accent}",
  "characters": [
    {{
      "id": "char_slug",
      "name": "Tên nhân vật",
      "gender": "male | female",
      "age": 27,
      "role": "Vai trò",
      "appearance": "Detailed English visual portrait description for Imagen consistency",
      "wardrobe": "Consistent English outfit description"
    }}
  ],
  "locations": [
    {{"id": "loc_slug", "name": "Tên bối cảnh", "description": "Detailed English setting & lighting (no text/signage)"}}
  ],
  "props": [
    {{"id": "prop_slug", "name": "Tên đạo cụ", "description": "Detailed English prop plate description"}}
  ],
  "address_table": [
    {{"from": "Tên A", "to": "Tên B", "self": "anh", "other": "em", "from_scene": 1}}
  ],
  "scenes": [
    {{
      "scene_num": 1,
      "title": "Tên cảnh 1",
      "location_id": "loc_slug",
      "time_of_day": "Chiều hoàng hôn",
      "summary": "Diễn biến kịch tính của cảnh",
      "characters": ["Tên A", "Tên B"],
      "target_shots": {budget['shots_per_scene']}
    }}
  ]
}}"""


def _merge_series_entities(
    locked_items: list[dict[str, Any]],
    candidate_items: list[dict[str, Any]],
    *,
    max_new: int = 2,
    fallback_prefix: str = "item",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Lock recurring series entities word-for-word while preserving up to `max_new` episode-specific additions."""
    locked = [copy.deepcopy(x) for x in (locked_items or []) if isinstance(x, dict)]
    seen_keys: set[str] = set()
    for x in locked:
        for k in (x.get("id"), x.get("name"), slugify_vi(x.get("id") or "", ""), slugify_vi(x.get("name") or "", "")):
            ck = _canon_key(k)
            if ck:
                seen_keys.add(ck)

    added: list[dict[str, Any]] = []
    for idx, cand in enumerate(candidate_items or []):
        if not isinstance(cand, dict) or len(added) >= max_new:
            continue
        cid_raw = str(cand.get("id") or cand.get("name") or f"{fallback_prefix}_{idx + 1}").strip()
        cname_raw = str(cand.get("name") or cid_raw).strip()
        cand_keys = {
            _canon_key(cid_raw),
            _canon_key(cname_raw),
            _canon_key(slugify_vi(cid_raw, "")),
            _canon_key(slugify_vi(cname_raw, "")),
        } - {""}
        if cand_keys & seen_keys:
            continue
        item_copy = copy.deepcopy(cand)
        item_copy.setdefault("id", slugify_vi(cid_raw, f"{fallback_prefix}_{idx + 1}"))
        item_copy.setdefault("name", cname_raw or f"{fallback_prefix}_{idx + 1}")
        added.append(item_copy)
        seen_keys.update(cand_keys)

    return locked, added


def normalize_film_bible(
    raw: dict[str, Any] | None,
    idea: str = "",
    settings: dict[str, Any] | None = None,
    series_ctx: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalize a Film Bible, enforcing Story Budget, voice contrast, pronoun locks, and series continuity."""
    data = copy.deepcopy(raw or {}) if isinstance(raw, dict) else {}
    cfg = settings or {}
    minutes = float(cfg.get("minutes") or cfg.get("episode_minutes") or data.get("minutes") or 1.0)
    shot_sec = int(cfg.get("shot_sec") or 8)
    budget = story_budget(minutes, shot_sec=shot_sec)

    sb = (series_ctx or {}).get("series_bible") if isinstance(series_ctx, dict) else None
    if sb is None and isinstance(series_ctx, dict) and "characters" in series_ctx and "episodes" in series_ctx:
        sb = series_ctx

    accent = normalize_accent(
        (sb or {}).get("accent") or cfg.get("accent") or data.get("accent") or cfg.get("default_accent") or "Nam"
    )
    style = str(
        (sb or {}).get("visual_style")
        or (sb or {}).get("style")
        or cfg.get("visual_style")
        or cfg.get("style")
        or data.get("visual_style")
        or data.get("style")
        or "Cinematic realistic Vietnamese drama, 35mm film lens"
    )
    ratio = str(
        (sb or {}).get("aspect_ratio")
        or cfg.get("aspect_ratio")
        or data.get("aspect_ratio")
        or cfg.get("default_ratio")
        or "16:9"
    )
    mood = str(cfg.get("bgm_mood") or data.get("bgm_mood") or (sb or {}).get("bgm_mood") or "warm").lower()
    if mood not in ("warm", "tense", "melancholy", "uplifting"):
        mood = "warm"

    if sb and sb.get("characters"):
        locked_raw, minor_raw = _merge_series_entities(
            sb["characters"],
            data.get("characters") or data.get("cast") or [],
            max_new=2,
            fallback_prefix="minor",
        )
        # Preserve locked series voices verbatim; assign non-colliding contrasted voices only to new minor chars
        locked_chars = []
        for idx, ch in enumerate(locked_raw):
            c_copy = copy.deepcopy(ch)
            if not c_copy.get("voice_brief"):
                c_copy = contrast_voice(c_copy, locked_chars, accent=accent, slot_index=idx)
            else:
                c_copy["accent"] = accent
            locked_chars.append(c_copy)
        minor_chars = []
        for idx, ch in enumerate(minor_raw):
            ch.setdefault("appearance", "Expressive Vietnamese supporting actor, natural skin texture, consistent hair")
            ch.setdefault("wardrobe", "Consistent muted supporting attire")
            contrasted = contrast_voice(ch, locked_chars + minor_chars, accent=accent, slot_index=len(locked_chars) + idx)
            minor_chars.append(contrasted)
        characters = locked_chars + minor_chars
    else:
        raw_chars = data.get("characters") or data.get("cast") or []
        if not isinstance(raw_chars, list) or not raw_chars:
            characters = _fallback_characters(idea, budget["max_characters"], accent)
        else:
            trimmed = raw_chars[: max(2, budget["max_characters"])]
            for i, ch in enumerate(trimmed):
                ch.setdefault("id", slugify_vi(ch.get("name") or f"char_{i + 1}", f"char_{i + 1}"))
                ch.setdefault("name", f"Nhân vật {i + 1}")
                ch.setdefault("appearance", "Expressive Vietnamese actor, natural skin texture, consistent hair")
                ch.setdefault("wardrobe", "Consistent muted cinematic outfit")
            characters = cast_voices(trimmed, accent=accent)

    if sb and sb.get("locations"):
        locked_locs, extra_locs = _merge_series_entities(
            sb["locations"],
            data.get("locations") or [],
            max_new=2,
            fallback_prefix="ep_loc",
        )
        for i, loc in enumerate(locked_locs + extra_locs):
            loc["id"] = slugify_vi(loc.get("id") or loc.get("name") or f"ep_loc_{i + 1}", f"ep_loc_{i + 1}")
            loc["name"] = str(loc.get("name") or f"Bối cảnh {i + 1}")
            loc["description"] = str(loc.get("description") or loc.get("look") or "Cinematic Vietnamese location, atmospheric lighting")
        locations = locked_locs + extra_locs
    else:
        raw_locs = data.get("locations") or []
        if not isinstance(raw_locs, list) or not raw_locs:
            raw_locs = [
                {
                    "id": "boi_canh_1",
                    "name": "Căn phòng ánh nắng chiều",
                    "description": "Warm Vietnamese apartment interior with wooden shutters, golden hour lightbeams, zero text",
                },
                {
                    "id": "boi_canh_2",
                    "name": "Hiên nhà dưới mưa đêm",
                    "description": "Rainy street-side porch under warm amber lamp glow, wet stone reflections, zero signboards",
                },
            ]
        locations = []
        for i, loc in enumerate(raw_locs[: max(1, budget["max_locations"])]):
            if isinstance(loc, dict):
                locations.append(
                    {
                        "id": slugify_vi(loc.get("id") or loc.get("name") or f"loc_{i + 1}", f"loc_{i + 1}"),
                        "name": str(loc.get("name") or f"Bối cảnh {i + 1}"),
                        "description": str(loc.get("description") or "Cinematic Vietnamese location, atmospheric lighting"),
                    }
                )

    if sb and sb.get("props"):
        locked_props, extra_props = _merge_series_entities(
            sb["props"],
            data.get("props") or [],
            max_new=2,
            fallback_prefix="ep_prop",
        )
        for i, pr in enumerate(locked_props + extra_props):
            pr["id"] = slugify_vi(pr.get("id") or pr.get("name") or f"ep_prop_{i + 1}", f"ep_prop_{i + 1}")
            pr["name"] = str(pr.get("name") or f"Đạo cụ {i + 1}")
            pr["description"] = str(pr.get("description") or pr.get("look") or "Detailed hero prop on clean studio surface")
        props = locked_props + extra_props
    else:
        raw_props = data.get("props") or []
        if not isinstance(raw_props, list) or not raw_props:
            raw_props = [
                {
                    "id": "dao_cu_1",
                    "name": "Phong thư tay niêm sáp",
                    "description": "Handwritten cream envelope sealed with emerald wax stamp, aged paper texture",
                }
            ]
        props = []
        for i, pr in enumerate(raw_props[: max(1, budget["max_props"])]):
            if isinstance(pr, dict):
                props.append(
                    {
                        "id": slugify_vi(pr.get("id") or pr.get("name") or f"prop_{i + 1}", f"prop_{i + 1}"),
                        "name": str(pr.get("name") or f"Đạo cụ {i + 1}"),
                        "description": str(pr.get("description") or "Detailed hero prop on clean studio surface"),
                    }
                )

    merged_addr_raw = list((sb or {}).get("address_table") or []) + list(data.get("address_table") or [])
    address_table = clean_address_table(merged_addr_raw, characters)

    # Normalize scenes and distribute exact shot_count across scenes
    raw_scenes = data.get("scenes") or []
    target_scene_count = budget["scene_count"]
    total_shots = budget["shot_count"]
    char_names = [c["name"] for c in characters[:2]] or ["Nhân vật 1"]

    scenes: list[dict[str, Any]] = []
    base_per_scene = total_shots // target_scene_count
    remainder = total_shots % target_scene_count

    for idx in range(target_scene_count):
        sc_no = idx + 1
        src = raw_scenes[idx] if idx < len(raw_scenes) and isinstance(raw_scenes[idx], dict) else {}
        loc = locations[idx % len(locations)]
        loc_id = str(src.get("location_id") or loc["id"])
        matched_loc = next((l for l in locations if l["id"] == loc_id), loc)
        sc_chars = src.get("characters") or char_names
        if not isinstance(sc_chars, list) or not sc_chars:
            sc_chars = char_names
        sides = scene_sides({"characters": sc_chars, "sides": src.get("sides")}, characters)
        alloc_shots = base_per_scene + (1 if idx < remainder else 0)
        scenes.append(
            {
                "scene_num": sc_no,
                "title": str(src.get("title") or f"Cảnh {sc_no}: {matched_loc['name']}"),
                "location_id": matched_loc["id"],
                "location_name": matched_loc["name"],
                "location_description": matched_loc.get("description") or "Cinematic Vietnamese location, atmospheric lighting",
                "time_of_day": str(src.get("time_of_day") or ("Hoàng hôn" if idx == 0 else "Đêm muộn")),
                "summary": str(
                    src.get("summary")
                    or f"{'Mở đầu cuộc gặp gỡ định mệnh' if idx == 0 else 'Cao trào đối thoại và bước ngoặt cảm xúc'} tại {matched_loc['name']}."
                ),
                "characters": list(sides.keys()),
                "sides": sides,
                "target_shots": max(2, alloc_shots),
            }
        )

    ep_num = (series_ctx or {}).get("episode_num") if isinstance(series_ctx, dict) else cfg.get("episode_num")
    ep_hook = ""
    if sb and ep_num:
        ep_item = next((e for e in (sb.get("episodes") or []) if int(e.get("episode_num") or 0) == int(ep_num)), None)
        if ep_item:
            ep_hook = str(ep_item.get("hook") or "")

    title = str(data.get("title") or cfg.get("name") or (idea[:48].strip() if idea else "Phim Ngắn Flow Studio")).strip()
    return {
        "title": title,
        "logline": str(data.get("logline") or idea or title),
        "bgm_mood": mood,
        "visual_style": style,
        "aspect_ratio": ratio,
        "accent": accent,
        "budget": budget,
        "characters": characters,
        "locations": locations,
        "props": props,
        "address_table": address_table,
        "scenes": scenes,
        "episode_num": ep_num,
        "series_title": (sb or {}).get("title", ""),
        "episode_hook": ep_hook or str(data.get("hook") or ""),
    }


def build_scene_shots_prompt(
    bible: dict[str, Any],
    scene: dict[str, Any],
    target_shots: int = 4,
    prior_scenes_summary: str = "",
    recent_lines: list[str] | None = None,
    active_props: list[str] | None = None,
) -> str:
    """Build prompt to break a scene into exact 8-second Veo shots obeying 180-degree axis and pronouns."""
    sc_no = int(scene.get("scene_num") or 1)
    sides = scene.get("sides") or scene_sides(scene, bible.get("characters"))
    active_rules = [
        r
        for r in (bible.get("address_table") or [])
        if int(r.get("from_scene") or 1) <= sc_no
    ]
    recent_block = ""
    if recent_lines:
        tail_lines = [str(ln).strip() for ln in recent_lines[-25:] if str(ln).strip()]
        if tail_lines:
            recent_block = "\nLời thoại gần đây nhất (LINES SO FAR — tránh mâu thuẫn):\n- " + "\n- ".join(tail_lines)

    props_block = ""
    props_source = active_props if active_props is not None else [
        f"{p.get('id')}: {p.get('name')} ({p.get('description', '')})"
        for p in (bible.get("props") or [])
        if isinstance(p, dict)
    ]
    if props_source:
        props_block = "\nĐạo cụ hiện diện / key objects: " + "; ".join(str(x) for x in props_source)

    camera_choices = " | ".join(CAMERA_MOVES)
    return f"""Bạn là đạo diễn hình ảnh (DOP) & biên kịch thoại. Hãy chia **Cảnh {sc_no}: {scene.get('title', '')}** thành đúng **{target_shots} shot** (mỗi shot 8 giây cho Google Flow Veo).

Bối cảnh: {scene.get('location_name', '')} ({scene.get('time_of_day', '')}) — {scene.get('location_description', '')}
Tóm tắt cảnh: {scene.get('summary', '')}
Diễn biến trước đó: {prior_scenes_summary or 'Mở đầu phim'}{recent_block}{props_block}
Trục 180 độ CỐ ĐỊNH trong cảnh này: {json.dumps(sides, ensure_ascii=False)}
Bảng xưng hô BẮT BUỘC ở Cảnh {sc_no}: {json.dumps(active_rules, ensure_ascii=False)}
Nhân vật & Giọng: {json.dumps(bible.get('characters', []), ensure_ascii=False)}

QUY TẮC BẮT BUỘC (Chuẩn Steven Katz Shot by Shot + FM-18):
1. Shot đầu tiên của cảnh có thể là `wide establishing shot`, `full shot` / `medium two-shot` (hoặc `three-shot` dàn cảnh chiều sâu), hoặc cú mở đầu trực giác (`insert` / `reaction`) — giữ đúng vị trí trục 180 độ trái/phải.
2. Trong cảnh đối thoại đa nhân vật PHẢI phối hợp xen kẽ ≥ 35% khung hình đa nhân vật an toàn FM-18 (`medium over-the-shoulder` che miệng người nghe, `medium two-shot` / `three-shot` người nghe quay lưng 3/4, hoặc Katz Indirection thoại offscreen) kết hợp `reaction` / `insert` / `pov` — KHÔNG nhốt 100% cảnh vào single talking-head.
3. Chuẩn Static-First (35–45% `locked-off static` + Mobile Staging diễn viên di chuyển trong chiều sâu) và TRẦN CỨNG Push/Zoom: tối đa ≤ 20% shot dùng `slow push-in`, 0 lần push-in liên tiếp (cooldown ≥ 2 shot), không quá 3 shot liên tiếp dùng cùng 1 chuyển động máy (`camera`).
4. Thoại tiếng Việt tự nhiên, TUYỆT ĐỐI đúng cặp xưng hô, và tuân thủ Ngân sách Thoại (Speech Budget Guard): tổng số từ mỗi shot ≤ 18 từ cho shot 8 giây (`số_từ / 2.5 ≤ thời_lượng - 0.8s`) để tránh bị cắt đuôi thoại trên Omni 1.2.
5. KỂ CHUYỆN BẰNG HÌNH (Visual Cause & Effect — `Insert ↔ Reaction`): Khi có chi tiết chữ/số quan trọng trên điện thoại, tin nhắn, thông báo, cảnh báo hệ thống hoặc chuyển mốc thời gian, PHẢI khai báo trường `screen_insert` (để hậu kỳ tự dựng cảnh cận màn hình 100% chuẩn chữ tiếng Việt ghép ngay trước phản ứng mặt nhân vật), đồng thời gắn `transition` (`white_flash | glitch_cut | dip_to_black`) ở các bước ngoặt lớn và `sfx_cues` cho tiếng động điện ảnh.

Trả về DUY NHẤT 1 JSON object:
{{
  "shots": [
    {{
      "beat_type": "establishing | full_shot | two_shot | three_shot | dialogue | reaction | pov | insert | climax",
      "framing": "wide establishing shot | full shot | medium two-shot / over-the-shoulder | three-shot depth staging | medium close-up | close-up reaction shot | point-of-view (POV) shot | close-up prop insert shot",
      "camera": "{camera_choices}",
      "characters": {json.dumps(list(sides.keys()), ensure_ascii=False)},
      "prop_ids": [],
      "action": "Mô tả hành động & biểu cảm hình ảnh rõ nét (có cử động cơ thể/tay/ánh mắt sống động)",
      "tension": 3,
      "transition": "cut | white_flash | glitch_cut | dip_to_black",
      "screen_insert": null,
      "sfx_cues": [],
      "lines": [
        {{"speaker": "Tên A", "to": "Tên B", "text": "Câu thoại tiếng Việt đúng xưng hô"}}
      ]
    }}
  ]
}}"""


def build_missing_shots_prompt(
    bible: dict[str, Any],
    scene: dict[str, Any],
    existing_shots: list[dict[str, Any]],
    missing_count: int,
    start_shot_num: int = 1,
) -> str:
    """Build retry prompt requesting only omitted shots in a scene to avoid silent fallback filler."""
    sc_no = int(scene.get("scene_num") or 1)
    need = max(1, int(missing_count or 1))
    sides = scene.get("sides") or scene_sides(scene, bible.get("characters"))
    active_rules = [
        r
        for r in (bible.get("address_table") or [])
        if int(r.get("from_scene") or 1) <= sc_no
    ]
    existing_summary = [
        f"- Shot {start_shot_num + i}: [{s.get('beat_type', 'dialogue')}] {s.get('action', '')} | Thoại: {json.dumps(s.get('lines', []), ensure_ascii=False)}"
        for i, s in enumerate(existing_shots or [])
        if isinstance(s, dict)
    ]
    camera_choices = " | ".join(CAMERA_MOVES)
    return f"""Bạn đã viết thiếu {need} shot cho **Cảnh {sc_no}: {scene.get('title', '')}**. Hãy viết BỔ SUNG thành đúng **{need} shot** nối tiếp (không lặp lại các shot đã viết).

Tóm tắt cảnh: {scene.get('summary', '')}
Các shot đã có trong cảnh:
{chr(10).join(existing_summary) if existing_summary else '- Chưa có'}

Trục 180 độ CỐ ĐỊNH trong cảnh này: {json.dumps(sides, ensure_ascii=False)}
Bảng xưng hô BẮT BUỘC ở Cảnh {sc_no}: {json.dumps(active_rules, ensure_ascii=False)}

Trả về DUY NHẤT 1 JSON object chứa đúng {need} shot bổ sung:
{{
  "shots": [
    {{
      "beat_type": "dialogue | reaction | pov | insert | climax",
      "framing": "medium close-up | close-up reaction shot | close-up prop insert shot",
      "camera": "{camera_choices}",
      "characters": {json.dumps(list(sides.keys()), ensure_ascii=False)},
      "prop_ids": [],
      "action": "Mô tả hành động nối tiếp",
      "tension": 3,
      "lines": [{{"speaker": "Tên A", "to": "Tên B", "text": "Câu thoại nối tiếp đúng xưng hô"}}]
    }}
  ]
}}"""


def _compact_shots_for_review(shots: list[dict[str, Any]]) -> str:
    """Format compact, script-supervisor-readable summary of every shot for director continuity review."""
    rows: list[str] = []
    for idx, sh in enumerate(shots or []):
        if not isinstance(sh, dict):
            continue
        snum = int(sh.get("shot_num") or (idx + 1))
        sc_no = int(sh.get("scene_num") or 1)
        beat = sh.get("beat_type") or "dialogue"
        cam = sh.get("camera") or sh.get("camera_move") or ""
        framing = sh.get("framing") or ""
        sides = json.dumps(sh.get("sides") or {}, ensure_ascii=False)
        action = str(sh.get("action") or "").strip()[:180]
        raw_lines = [ln for ln in (sh.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
        if raw_lines:
            dlg = " / ".join(
                f"{ln.get('speaker', '')}->{ln.get('to') or ln.get('listener') or ''}: \"{ln.get('text', '')}\""
                for ln in raw_lines
            )
        else:
            dlg = "(im lặng)"
        rows.append(
            f"Shot {snum} [Cảnh {sc_no} | {beat} | {framing} | cam={cam} | sides={sides}] Action: {action} | Lines: {dlg}"
        )
    return "\n".join(rows)


def build_director_review_prompt(
    bible: dict[str, Any],
    shots: list[dict[str, Any]],
    lint_report: dict[str, Any] | None = None,
) -> str:
    """Build Director Continuity & Pronoun Review prompt with full shot transcript and lint findings."""
    report = lint_report or story_lint(bible, shots, bible.get("characters"))
    script_transcript = _compact_shots_for_review(shots)
    return f"""Bạn là Đạo diễn Kiểm duyệt Continuity (Script Supervisor). Hãy đọc kỹ toàn bộ {len(shots)} shot của phim "{bible.get('title', '')}" (Tóm tắt: {bible.get('logline', '')}) và sửa mọi lỗi mạch truyện, xưng hô, trục 180°, đạo cụ hoặc chọn `hook_shot_num` hấp dẫn nhất.

Kịch bản đầy đủ từng shot:
{script_transcript}

Kết quả kiểm tra tự động (Lint Report):
{json.dumps(report.get('issues', []), ensure_ascii=False, indent=2)}

Bảng xưng hô chuẩn:
{json.dumps(bible.get('address_table', []), ensure_ascii=False)}

Kiểm tra: (1) nhân vật/sự kiện có rõ ràng với người xem lần đầu chưa, (2) xưng hô đúng bảng chưa, (3) có cảnh nào >5 shot thoại liên tiếp thiếu phản ứng không, (4) thoại mỗi shot có vượt Ngân sách Thoại (`số_từ / 2.5 ≤ thời_lượng - 0.8s`, tức ≤ 18 từ cho shot 8s) không, (5) `hook_shot_num` có phải khoảnh khắc cao trào nửa sau hay nhất không.
Hãy trả về DUY NHẤT 1 JSON object `{{"fixes": [{{"shot_num": 1, "beat_type": "...", "camera": "...", "framing": "...", "action": "...", "emotion": "...", "lines": [{{"speaker": "...", "to": "...", "text": "..."}}]}}], "hook_shot_num": {report.get('hook_shot_num') or 1}}}` để sửa triệt để mọi lỗi (hoặc `"fixes": []` nếu đã hoàn hảo)."""


_ORDINAL_WORDS: tuple[str, ...] = (
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
)


def _build_ordinal_binding_clauses(
    ordinal_refs: list[dict[str, Any]] | None,
    *,
    use_first_frame: bool = False,
) -> str:
    """Bind attached Google Flow slot images 1-to-1 with natural ordinal prompt phrases."""
    refs = [r for r in (ordinal_refs or []) if isinstance(r, dict)]
    if not refs and not use_first_frame:
        return ""

    clauses: list[str] = []
    idx_offset = 0
    if use_first_frame:
        if not refs or str(refs[0].get("kind") or "").lower() == "frame":
            clauses.append(
                "Use the first image as the exact starting frame (lock initial composition, camera angle, character pose, wardrobe, and lighting)."
            )
            if refs:
                refs = refs[1:]
            idx_offset = 1
        else:
            clauses.append(
                "Use the first image as the exact starting frame (lock initial composition, camera angle, character pose, wardrobe, and lighting)."
            )
            idx_offset = 1

    for i, ref in enumerate(refs):
        slot_idx = i + idx_offset
        if slot_idx >= len(_ORDINAL_WORDS):
            break
        ord_word = _ORDINAL_WORDS[slot_idx]
        kind = str(ref.get("kind") or "character").strip().lower()
        name = str(ref.get("name") or ref.get("id") or f"asset_{slot_idx + 1}").strip()
        desc = str(ref.get("desc") or ref.get("description") or "").strip()
        if kind == "scene":
            clauses.append(
                f"use the {ord_word} image strictly as the empty background environment "
                f"({name}{': ' + desc if desc else ''}; maintain exact architectural materials, floor reflections, and lighting color temperature, zero extra crowd)"
            )
        elif kind == "prop":
            clauses.append(
                f"use the {ord_word} image strictly as the physical prop reference for {name} "
                f"({desc + '; ' if desc else ''}keep exact real-world proportions and material finish, ignore pure white studio background)"
            )
        elif kind == "frame":
            clauses.append(
                f"use the {ord_word} image as the visual framing reference for {name}"
            )
        else:
            clauses.append(
                f"use the {ord_word} image as the visual identity and wardrobe reference for {name} "
                f"({desc + '; ' if desc else ''}ignore the pure white turnaround ID-sheet studio background and any panel dividers)"
            )

    if not clauses:
        return ""
    joined = "; ".join(clauses)
    if not joined.endswith("."):
        joined += "."
    return joined[0].upper() + joined[1:]


def build_ref_prompt(
    item: dict[str, Any],
    kind: str = "character",
    visual_style: str = "Cinematic realistic",
    aspect_ratio: str = "16:9",
    lighting_variant: str = "",
) -> str:
    """Build clean reference sheet prompt for 3-angle character turnaround, empty scene plate (with optional lighting variant), or hero prop plate."""
    k = str(kind or "character").strip().lower()
    if k == "prop":
        return (
            f"{visual_style}, studio reference clean plate of hero prop '{item.get('name', 'prop')}': "
            f"{item.get('description', 'detailed cinematic object')}, accurate real-world physical scale and proportions. "
            f"Centered on clean pure solid #FFFFFF white studio surface, soft directional key light, crisp material texture, "
            f"consistent silhouette, {aspect_ratio} composition. "
            f"NO people, NO hands, NO text, NO labels, NO watermarks."
        )

    if k in ("scene", "location", "environment"):
        loc_name = item.get("name") or item.get("location_name") or "cinematic location"
        loc_desc = item.get("description") or item.get("location_description") or "atmospheric architectural interior"
        tod = item.get("time_of_day") or "consistent atmospheric lighting"
        lv = str(lighting_variant or item.get("lighting_variant") or "").strip()
        variant_clause = (
            f" Lighting variant lock ({lv}): keep 100% IDENTICAL room layout, furniture positions, desk/screen geometry, and camera angle as the base plate — change ONLY the lighting color temperature and mood to {lv}."
            if lv
            else ""
        )
        return (
            f"{visual_style}, empty clean architectural scene plate of '{loc_name}': {loc_desc}. "
            f"Lighting & mood: {tod}, consistent surface textures, floor reflections, and natural depth of field.{variant_clause} "
            f"Wide unobstructed establishing framing, {aspect_ratio} composition. "
            f"STRICTLY NO people, NO characters, NO human silhouettes, NO text, NO signage, NO watermarks."
        )

    gender = item.get("gender", "adult")
    age = item.get("age") or item.get("age_bracket") or "adult"
    appearance = item.get("appearance") or "Vietnamese actor with natural matte skin texture and consistent facial structure"
    wardrobe = item.get("wardrobe") or "consistent signature outfit"
    return (
        f"{visual_style}, professional 3-angle character turnaround reference ID sheet of {item.get('name', 'character')} "
        f"({age} {gender}): {appearance}. Wearing {wardrobe}. "
        f"Three clean side-by-side studio views on pure solid #FFFFFF white background: "
        f"(left) 0-degree front view, (center) 90-degree side profile view, and (right) 180-degree back view showing exact hair and outfit back details. "
        f"Consistent face, hairstyle, and exact outfit across all three angles, neutral soft studio lighting, {aspect_ratio} frame. "
        f"STRICTLY NO text, NO name tags, NO dimension arrows, NO borders, NO watermarks."
    )


def detect_scene_lighting_variants(bible: dict[str, Any]) -> list[dict[str, Any]]:
    """Detect contrasting lighting states for the same location across scenes (Multi-Lighting Scene Plates).

    Returns extra scene-variant dicts so Flow generates matching room geometry under each mood
    (e.g. cold blue base plate + crimson alert plate) instead of drifting furniture layout.
    """
    locs_by_id = {str(loc.get("id") or ""): loc for loc in (bible.get("locations") or []) if isinstance(loc, dict)}
    seen_pairs: set[tuple[str, str]] = set()
    variants: list[dict[str, Any]] = []

    def _classify_lighting(text: str) -> tuple[str, str]:
        low = str(text or "").lower()
        if any(k in low for k in ("crimson", "đỏ", "alert", "cảnh báo", "báo động", "red light", "alarm")):
            return "crimson_alert", "intense crimson red alert lighting"
        if any(k in low for k in ("hoàng hôn", "sunset", "golden", "ấm", "warm amber")):
            return "warm_golden", "warm golden sunset lighting"
        if any(k in low for k in ("đêm", "night", "khuya", "tối", "noir", "02:00", "2 giờ")):
            return "night_moody", "dim nocturnal moody lighting"
        return "", ""

    base_bucket_by_loc: dict[str, str] = {}
    for sc in bible.get("scenes") or []:
        if not isinstance(sc, dict):
            continue
        loc_id = str(sc.get("location_id") or "").strip()
        if not loc_id or loc_id not in locs_by_id:
            continue
        blob = f"{sc.get('time_of_day', '')} {sc.get('location_description', '')}"
        v_key, v_label = _classify_lighting(blob)
        if not v_key:
            continue
        if loc_id not in base_bucket_by_loc:
            base_bucket_by_loc[loc_id] = v_key
            continue
        if v_key != base_bucket_by_loc[loc_id] and (loc_id, v_key) not in seen_pairs:
            seen_pairs.add((loc_id, v_key))
            base_loc = locs_by_id[loc_id]
            variants.append(
                {
                    "id": f"{loc_id}_{v_key}",
                    "base_location_id": loc_id,
                    "name": f"{base_loc.get('name', loc_id)} ({v_key})",
                    "description": sc.get("location_description") or base_loc.get("description") or "",
                    "time_of_day": sc.get("time_of_day") or v_label,
                    "lighting_variant": v_label,
                }
            )
    return variants


def build_flow_frame_prompt(
    shot: dict[str, Any],
    bible: dict[str, Any],
    scene: dict[str, Any] | None = None,
    *,
    ordinal_refs: list[dict[str, Any]] | None = None,
) -> str:
    """Build opening keyframe Imagen prompt enforcing 180-degree left/right placement, ordinal binding, and zero text."""
    style = bible.get("visual_style") or "Cinematic realistic 35mm film"
    ratio = bible.get("aspect_ratio") or "16:9"
    chars_by_key = {_canon_key(c.get("name")): c for c in (bible.get("characters") or [])}
    chars_by_id = {_canon_key(c.get("id")): c for c in (bible.get("characters") or [])}

    sides: dict[str, str] = dict(shot.get("sides") or (scene or {}).get("sides") or scene_sides([shot], bible.get("characters")))
    ks = shot.get("katz_staging") if isinstance(shot.get("katz_staging"), dict) else {}
    vis_v4_raw = shot.get("visible_characters_v4") if isinstance(shot.get("visible_characters_v4"), list) else None
    if vis_v4_raw is not None:
        vis_keys: set[str] = set()
        for vc in vis_v4_raw:
            vc_k = _canon_key(vc)
            if vc_k:
                vis_keys.add(vc_k)
            c_match = chars_by_key.get(vc_k) or chars_by_id.get(vc_k)
            if c_match:
                vis_keys.add(_canon_key(c_match.get("name")))
                vis_keys.add(_canon_key(c_match.get("id")))
        sides = {nm: pos for nm, pos in sides.items() if _canon_key(nm) in vis_keys}
        if not sides and vis_v4_raw:
            for idx_v, vc in enumerate(vis_v4_raw):
                c_match = chars_by_key.get(_canon_key(vc)) or chars_by_id.get(_canon_key(vc)) or {}
                label = str(c_match.get("name") or vc)
                sides[label] = "left" if idx_v == 0 else ("right" if idx_v == 1 else "center")

    char_Placements: list[str] = []
    for cname, pos in sides.items():
        cobj = chars_by_key.get(_canon_key(cname)) or chars_by_id.get(_canon_key(cname)) or {}
        if pos == "left":
            look_dir = "facing screen-right"
            place_phrase = "positioned on the LEFT third of frame"
        elif pos == "right":
            look_dir = "facing screen-left"
            place_phrase = "positioned on the RIGHT third of frame"
        else:
            look_dir = "angled obliquely toward the active scene partner (triangular depth apex, off-lens eyeline)"
            place_phrase = "positioned in midground depth (Katz A/L triangular apex)"
        desc = f"{cname} ({cobj.get('appearance', 'consistent face')}, wearing {cobj.get('wardrobe', 'signature outfit')}) {place_phrase} {look_dir}"
        char_Placements.append(desc)

    loc_desc = (
        (scene or {}).get("location_description")
        or shot.get("location_description")
        or "atmospheric Vietnamese cinematic setting"
    )
    tod = (scene or {}).get("time_of_day") or shot.get("time_of_day") or "cinematic lighting"
    shot_size_v4 = str(shot.get("shot_size_v4") or ks.get("shot_size") or "").strip()
    framing = shot.get("framing") or (shot_size_v4.replace("_", " ") if shot_size_v4 else "medium cinematic shot")
    beat_low = _canon_key(f"{shot.get('beat_type', '')} {framing}")
    action = shot.get("action") or "subtle dramatic tension"

    katz_clause = ""
    if ks:
        cue = str(ks.get("prompt_staging_cue") or "").strip()
        kbits: list[str] = []
        if ks.get("staging_pattern"):
            kbits.append(f"Pattern {ks['staging_pattern']}")
        if ks.get("staging_position") is not None:
            kbits.append(f"Katz Pos {ks['staging_position']}")
        if ks.get("mobile_staging"):
            kbits.append("Mobile Staging (actor depth blocking on locked tripod)")
        if str(ks.get("mode") or "").lower() == "indirection":
            kbits.append("Katz Indirection (speaker off-screen; visible listener(s) lips closed)")
        if cue:
            kbits.append(cue.rstrip("."))
        if kbits:
            katz_clause = f"Katz Staging: {'; '.join(kbits)}."

    prop_notes: list[str] = []
    props_by_id = {p.get("id"): p for p in (bible.get("props") or [])}
    for pid in shot.get("prop_ids") or []:
        if pid in props_by_id:
            pobj = props_by_id[pid]
            pdesc = pobj.get("description") or pobj.get("name") or "prop"
            prop_notes.append(f"Featured prop: {pobj.get('name', pid)} ({pdesc})")

    if "insert" in beat_low or "cận đạo cụ" in beat_low:
        blocking_clause = ""
        expr_clause = "Close-up insert composition focusing on hands and hero prop; no visible talking faces."
    elif "pov" in beat_low or "góc nhìn" in beat_low:
        blocking_clause = f"180-degree POV orientation: {'; '.join(char_Placements)}." if char_Placements else ""
        expr_clause = "Subjective first-person camera perspective showing exactly what the viewer sees; lips completely closed and still."
    else:
        blocking_clause = f"180-degree blocking: {'; '.join(char_Placements)}." if char_Placements else ""
        mouth_rule = "lips completely closed and still, zero mouth movement (opening still before speech)"
        expr_clause = f"Action & expression: {action}; {mouth_rule}."

    geo_affordance = str(shot.get("geometric_affordance") or "").strip()
    mid_v4 = str(shot.get("movement_id") or "").strip()
    if not geo_affordance and mid_v4:
        try:
            from .cinematography.movement_registry import CAMERA_MOVEMENT_REGISTRY

            if mid_v4 in CAMERA_MOVEMENT_REGISTRY:
                geo_affordance = CAMERA_MOVEMENT_REGISTRY[mid_v4].geometric_affordance
        except Exception:
            geo_affordance = ""
    geo_clause = f"Start-frame camera-fit geometry: {geo_affordance.rstrip('.')}." if geo_affordance else ""

    ordinal_clause = _build_ordinal_binding_clauses(ordinal_refs, use_first_frame=False)
    parts = [
        ordinal_clause,
        f"{style}, {ratio} movie still, {framing}.",
        f"Setting ({tod}): {loc_desc}.",
        blocking_clause,
        katz_clause,
        expr_clause,
        " ".join(prop_notes),
        geo_clause,
        "Photorealistic depth of field, stable skin micro-texture, natural five-fingered hands, natural film grain. STRICTLY NO text, NO subtitles, NO signage, NO speech bubbles, NO watermarks.",
    ]
    return " ".join(p for p in parts if p).strip()


def _resolve_v4_camera_clause_for_clip(shot: dict[str, Any], duration_sec: float, framing: str) -> str:
    """Compile or sanitize a V4 natural-language 5-slot camera clause when movement_id or camera_5slot_clause is present."""
    raw_clause = str(shot.get("camera_5slot_clause") or "").strip()
    mid = str(shot.get("movement_id") or "").strip()
    if not raw_clause and mid:
        try:
            from .cinematography.movement_registry import CAMERA_MOVEMENT_REGISTRY
            from .cinematography.prompt_compiler import compile_5slot_camera_clause
            from .cinematography.shot_planner import (
                CameraContinuitySpec,
                CameraMovementInstruction,
                CinematicShotSpec,
                GenerationPolicySpec,
                LensSpec,
                ShotAudioSpec,
            )

            if mid in CAMERA_MOVEMENT_REGISTRY:
                chars = [str(c).strip() for c in (shot.get("characters") or []) if str(c).strip()]
                ks = shot.get("katz_staging") if isinstance(shot.get("katz_staging"), dict) else {}
                lines = [ln for ln in (shot.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
                spk = str(lines[0].get("speaker") or ks.get("active_speaker_id") or "").strip() if lines else str(ks.get("active_speaker_id") or (chars[0] if chars else "")).strip()
                if isinstance(shot.get("visible_characters_v4"), list):
                    eff_vis = [str(c).strip() for c in shot["visible_characters_v4"] if str(c).strip()]
                elif isinstance(ks.get("visible_characters"), list):
                    eff_vis = [str(c).strip() for c in ks["visible_characters"] if str(c).strip()]
                else:
                    eff_vis = chars[:1] if spk else chars
                eff_sil = [c for c in eff_vis if c.upper() != spk.upper()] if spk else list(eff_vis)
                is_offscreen = bool(spk and eff_vis and spk.upper() not in {c.upper() for c in eff_vis})
                focus_t = (eff_vis[0] if is_offscreen else (spk or (eff_vis[0] if eff_vis else "the subject")))
                dur_f = max(24, int(round(max(1.0, float(duration_sec or 8.0)) * 24)))
                sz = str(shot.get("shot_size_v4") or ks.get("shot_size") or "medium_close_up")
                synth = CinematicShotSpec(
                    shot_id=str(shot.get("shot_id") or f"SH{shot.get('shot_num', 1)}"),
                    scene_id=f"SC{int(shot.get('scene_num') or 1):02d}",
                    story_beat=str(shot.get("beat_type") or ""),
                    emotion=str(shot.get("emotion") or "rising_tension"),
                    emotion_intensity=0.6,
                    active_speaker_id=spk or None,
                    visible_characters=eff_vis,
                    silent_characters=eff_sil,
                    dialogue_line_ids=[],
                    shot_size=sz,
                    camera_level=str(shot.get("camera_level_v4") or "eye_level"),
                    camera_movement=CameraMovementInstruction.from_registry(mid, duration_frames=dur_f, start_framing=sz, end_framing=sz),
                    lens=LensSpec(focus_target=focus_t),
                    camera_continuity=CameraContinuitySpec(
                        staging_pattern=str(ks.get("staging_pattern") or ""),
                        staging_position=ks.get("staging_position"),
                        mobile_staging=bool(ks.get("mobile_staging", False)),
                        indirection_mode=str(ks.get("indirection_mode") or ""),
                    ),
                    audio=ShotAudioSpec(),
                    generation_policy=GenerationPolicySpec(),
                    katz_staging=dict(ks),
                )
                raw_clause = compile_5slot_camera_clause(synth, duration_s=float(duration_sec or 8.0), compact=True)
        except Exception:
            raw_clause = ""

    if not raw_clause:
        return ""
    cleaned = re.sub(r"\[[A-Z0-9_]+\]", "", raw_clause)
    cleaned = cleaned.replace("->", "to")
    if mid and "_" in mid:
        cleaned = re.sub(rf"\b{re.escape(mid)}\b", mid.replace("_", " "), cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def build_flow_veo_clip_prompt(
    shot: dict[str, Any],
    bible: dict[str, Any],
    scene: dict[str, Any] | None = None,
    *,
    ordinal_refs: list[dict[str, Any]] | None = None,
    use_first_frame: bool = False,
) -> str:
    """Build explicit video prompt; uses structured 5-section speaker-isolated template when speaker_ownership is present."""
    if isinstance(shot.get("speaker_ownership"), dict):
        from .production_contract import CharacterSpec, DialogueLineSpec
        from .speaker_isolation import SpeakerOwnershipSpec, build_structured_muse_prompt

        spec = SpeakerOwnershipSpec.from_dict(
            {"shot_id": str(shot.get("shot_id") or f"shot_{shot.get('shot_num', 1)}"), **shot["speaker_ownership"]}
        )
        char_reg: dict[str, CharacterSpec] = {}
        for idx_c, c in enumerate(bible.get("characters") or []):
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or c.get("character_id") or c.get("name") or f"char_{idx_c+1}").strip().lower()
            char_reg[cid] = CharacterSpec(
                character_id=cid,
                display_name=str(c.get("name") or cid),
                role=str(c.get("role") or ""),
                voice_profile=str(c.get("voice_brief") or c.get("voice") or ""),
                reference_asset_path=str(c.get("reference_image") or c.get("ref_path") or ""),
            )
        dl_map: dict[str, DialogueLineSpec] = {}
        for idx_l, ln in enumerate(shot.get("lines") or []):
            if not isinstance(ln, dict):
                continue
            lid = str(ln.get("line_id") or (spec.dialogue_line_ids[idx_l] if idx_l < len(spec.dialogue_line_ids) else f"DL{idx_l+1:03d}"))
            dl_map[lid] = DialogueLineSpec(
                line_id=lid,
                scene_id=str(shot.get("scene_id") or f"scene_{shot.get('scene_num', 1)}"),
                shot_id=spec.shot_id,
                speaker_id=str(ln.get("speaker_id") or ln.get("speaker") or spec.active_speaker_id or ""),
                approved_text=str(ln.get("text") or ""),
                order_index=idx_l + 1,
                emotion=str(ln.get("emotion") or shot.get("emotion") or "dramatic"),
            )
        v4_structured_cam = _resolve_v4_camera_clause_for_clip(
            shot, float(shot.get("duration_sec") or 8.0), str(shot.get("framing") or "medium shot")
        )
        structured = build_structured_muse_prompt(
            spec,
            character_registry=char_reg,
            dialogue_lines_by_id=dl_map,
            scene_context={
                "location": str((scene or {}).get("location_name") or shot.get("location_name") or "film set"),
                "time_of_day": str((scene or {}).get("time_of_day") or shot.get("time_of_day") or "DAY"),
                "atmosphere": str(bible.get("visual_style") or "photorealistic 35mm cinema"),
            },
            duration_sec=float(shot.get("duration_sec") or 8.0),
            camera_movement=v4_structured_cam or _normalize_camera_cue(str(shot.get("camera") or "locked-off static tripod")),
            acting_direction=str(shot.get("action") or ""),
        )
        return structured.full_prompt

    style = bible.get("visual_style") or "Cinematic realistic 35mm film"
    duration = int(shot.get("duration_sec") or 8)
    camera = _normalize_camera_cue(shot.get("camera") or shot.get("camera_move") or "locked-off static")
    ks = shot.get("katz_staging") if isinstance(shot.get("katz_staging"), dict) else {}
    shot_size_v4 = str(shot.get("shot_size_v4") or ks.get("shot_size") or "").strip()
    framing = shot.get("framing") or (shot_size_v4.replace("_", " ") if shot_size_v4 else "medium shot")
    action = shot.get("action") or "natural expressive acting"
    sides: dict[str, str] = dict(shot.get("sides") or (scene or {}).get("sides") or scene_sides([shot], bible.get("characters")))

    chars_map: dict[str, dict[str, Any]] = {}
    for c in bible.get("characters") or []:
        chars_map[_canon_key(c.get("name"))] = c
        chars_map[_canon_key(c.get("id"))] = c

    vis_v4_raw = shot.get("visible_characters_v4") if isinstance(shot.get("visible_characters_v4"), list) else None
    vis_v4_keys: set[str] | None = None
    if vis_v4_raw is not None:
        vis_v4_keys = set()
        for vc in vis_v4_raw:
            vk = _canon_key(vc)
            if vk:
                vis_v4_keys.add(vk)
            c_m = chars_map.get(vk)
            if c_m:
                vis_v4_keys.add(_canon_key(c_m.get("name")))
                vis_v4_keys.add(_canon_key(c_m.get("id")))
        sides = {nm: pos for nm, pos in sides.items() if _canon_key(nm) in vis_v4_keys}

    lines = [ln for ln in (shot.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
    dialogue_directives: list[str] = []
    speaking_names: list[str] = []
    is_katz_indirection = (
        str(ks.get("mode") or "").strip().lower() == "indirection"
        or str(ks.get("indirection_mode") or "").strip().lower() not in {"", "none"}
    )
    for ln in lines:
        spk = str(ln.get("speaker") or "").strip()
        lst = str(ln.get("to") or ln.get("listener") or "").strip()
        txt = str(ln.get("text") or "").strip()
        if spk and spk not in speaking_names:
            speaking_names.append(spk)
        cobj = chars_map.get(_canon_key(spk)) or {}
        vbrief = cobj.get("voice_brief") or f"{_accent_english(bible.get('accent', 'Nam'))}, mid clear voice"
        spk_offscreen = is_katz_indirection or (vis_v4_keys is not None and bool(spk) and _canon_key(spk) not in vis_v4_keys)
        if spk_offscreen:
            dialogue_directives.append(
                f'{spk} (OFFSCREEN VOICE ONLY — NOT visible in frame, Voice Anchor: {vbrief}) speaks off-camera within {duration}s: "{txt}"'
            )
        else:
            spk_side = sides.get(spk) or next((v for k, v in sides.items() if _canon_key(k) == _canon_key(spk)), "left")
            lst_side = sides.get(lst) or next((v for k, v in sides.items() if _canon_key(k) == _canon_key(lst)), "right")
            dir_clause = f"on {spk_side.upper()} looking toward {lst} on {lst_side.upper()}" if lst else f"on {spk_side.upper()}"
            dialogue_directives.append(
                f'{spk} ({dir_clause}, Voice Anchor: {vbrief}) speaks in Vietnamese with accurate lip-sync finishing cleanly within {duration}s: "{txt}"'
            )

    if dialogue_directives:
        speakers_str = ", ".join(speaking_names) if speaking_names else "the designated speaker"
        all_offscreen = is_katz_indirection or (
            vis_v4_keys is not None and bool(speaking_names) and all(_canon_key(s) not in vis_v4_keys for s in speaking_names)
        )
        if all_offscreen:
            audio_block = (
                f"Katz Indirection offscreen dialogue ({speakers_str} speaks OFF-CAMERA; ALL visible listeners keep lips 100% closed and still with zero lip-sync): "
                + " | ".join(dialogue_directives)
            )
        else:
            audio_block = (
                f"Native spoken dialogue & lip-sync (ONLY {speakers_str} speaks; all other visible characters keep lips completely closed and still): "
                + " | ".join(dialogue_directives)
            )
    else:
        audio_block = (
            "FM-18 strict mouth lock: NO spoken dialogue — lips stay closed, "
            "HOWEVER body language MUST stay visibly alive and dynamic (natural breathing, eye blinks, head turns, hand gestures, posture shifts; NEVER freeze like a still photo). "
            "Natural room tone and diegetic foley only."
        )

    katz_veo_clause = ""
    if ks:
        k_parts: list[str] = []
        if ks.get("staging_pattern"):
            k_parts.append(f"Pattern {ks['staging_pattern']}")
        if ks.get("staging_position") is not None:
            k_parts.append(f"Katz Pos {ks['staging_position']}")
        if ks.get("mobile_staging"):
            k_parts.append("Mobile Staging (actor moves in depth on locked tripod)")
        if ks.get("prompt_staging_cue"):
            k_parts.append(str(ks["prompt_staging_cue"]).strip().rstrip("."))
        if k_parts:
            katz_veo_clause = f"Katz Staging: {'; '.join(k_parts)}."

    loc_desc = (
        (scene or {}).get("location_description")
        or shot.get("location_description")
        or ""
    )
    tod = (scene or {}).get("time_of_day") or shot.get("time_of_day") or ""
    env_clause = f"Setting ({tod or 'consistent lighting'}): {loc_desc}." if loc_desc else ""
    ordinal_clause = _build_ordinal_binding_clauses(ordinal_refs, use_first_frame=use_first_frame)
    side_summary = ", ".join(f"{k} stays on {v.upper()}" for k, v in sides.items())

    # Avoid contradicting diegetic device displays (clocks, phone screens, charts) when action references them
    action_low = str(action or "").lower()
    has_diegetic_screen = any(
        tok in action_low
        for tok in ("màn hình", "điện thoại", "đồng hồ", "screen", "clock", "chart", "monitor", "02:00", "02:01", "thông báo")
    )
    tail_guard = (
        "Photorealistic 35mm cinema look, stable skin micro-texture, natural five-fingered hands. "
        "Diegetic foley only, NO background music, STRICTLY NO burned-in subtitles, NO watermarks."
        if has_diegetic_screen
        else "Photorealistic 35mm cinema look, stable skin micro-texture, natural five-fingered hands. "
        "Diegetic foley only, NO background music, STRICTLY NO burned-in subtitles, NO on-screen text, NO watermarks."
    )

    # Preserve explicit locked-off static tripod cues (P5 Anti-Zoom Guard)
    camera = _normalize_camera_cue(camera)

    v4_cam_clause = _resolve_v4_camera_clause_for_clip(shot, float(duration), framing)
    if v4_cam_clause:
        if v4_cam_clause.lower().startswith("camera"):
            camera_line = f"{v4_cam_clause.rstrip('.')}."
            camera_header = f"{style}, {duration}-second continuous shot. {camera_line} Framing: {framing}."
            compact_header = f"Single continuous {duration}s shot. {style}. {camera_line} Framing: {framing}."
        else:
            camera_header = f"{style}, {duration}-second continuous shot. Camera: {v4_cam_clause.rstrip('.')}, {framing}."
            compact_header = f"Single continuous {duration}s shot. {style}. Camera: {v4_cam_clause.rstrip('.')}, {framing}."
    else:
        camera_header = f"{style}, {duration}-second continuous shot. Camera: {camera}, {framing}."
        compact_header = f"Single continuous {duration}s shot. {style}. Camera: {camera}, {framing}."

    parts = [
        ordinal_clause,
        "In a single continuous unbroken shot, no scene cuts.",
        camera_header,
        env_clause,
        f"180-degree screen lock: {side_summary}." if side_summary else "",
        katz_veo_clause,
        f"Choreographed performance: {action}.",
        audio_block,
        tail_guard,
    ]
    full_prompt = " ".join(p for p in parts if p).strip()

    # Google Flow UI disables Generate when prompt + 4 ingredients exceeds ~1500 chars.
    # Automatically compact verbose parenthetical reference descriptions while preserving canonical ordinal binding.
    if len(full_prompt) > 1350 and ordinal_refs and not use_first_frame:
        ordinals = ("first", "second", "third", "fourth", "fifth", "sixth")
        compact_bits: list[str] = []
        for idx, ref in enumerate(ordinal_refs[:6]):
            ord_w = ordinals[idx]
            verb = "Use" if idx == 0 else "use"
            kind = str(ref.get("kind") or "asset").lower()
            rname = str(ref.get("name") or f"asset {idx + 1}").strip()
            if kind == "character":
                compact_bits.append(f"{verb} the {ord_w} image as the visual identity and wardrobe reference for {rname}")
            elif kind in ("location", "scene", "background"):
                compact_bits.append(f"{verb} the {ord_w} image strictly as the empty background environment ({rname})")
            else:
                compact_bits.append(f"{verb} the {ord_w} image strictly as the physical prop reference for {rname}")
        compact_ordinal = ("; ".join(compact_bits) + ".") if compact_bits else ordinal_clause
        compact_env = f"Setting: {tod}." if tod else ""
        compact_katz = (katz_veo_clause[:140].rstrip(" .") + ".") if katz_veo_clause else ""
        compact_parts = [
            compact_ordinal,
            compact_header,
            compact_env,
            f"180-deg lock: {side_summary}." if side_summary else "",
            compact_katz,
            f"Action: {action}.",
            audio_block,
            tail_guard,
        ]
        full_prompt = " ".join(p for p in compact_parts if p).strip()

    return full_prompt


def normalize_scene_shots(
    raw_shots: Any,
    bible: dict[str, Any],
    scene: dict[str, Any],
    target_shots: int = 4,
    start_shot_num: int = 1,
) -> list[dict[str, Any]]:
    """Normalize or synthesize complete 8s shots for a scene with locked 180-degree axis, pronouns, and Flow prompts."""
    items: list[dict[str, Any]] = []
    if isinstance(raw_shots, dict):
        items = list(raw_shots.get("shots") or [])
    elif isinstance(raw_shots, list):
        items = list(raw_shots)

    sc_no = int(scene.get("scene_num") or 1)
    sides = scene.get("sides") or scene_sides(scene, bible.get("characters"))
    sc_chars = list(sides.keys()) or [c["name"] for c in (bible.get("characters") or [])[:2]]
    char_a = sc_chars[0] if sc_chars else "Nhân vật 1"
    char_b = sc_chars[1] if len(sc_chars) >= 2 else char_a

    rule_ab = address_for(bible.get("address_table"), char_a, char_b, scene_num=sc_no, characters=bible.get("characters")) or {
        "self": "tôi",
        "other": "bạn",
    }
    rule_ba = address_for(bible.get("address_table"), char_b, char_a, scene_num=sc_no, characters=bible.get("characters")) or {
        "self": rule_ab["other"],
        "other": rule_ab["self"],
    }

    normalized: list[dict[str, Any]] = []
    count = max(2, int(target_shots or 4))

    for i in range(count):
        src = copy.deepcopy(items[i]) if i < len(items) and isinstance(items[i], dict) else {}
        shot_num = start_shot_num + i

        # Ensure Scene starts with establishing shot and includes a reaction beat
        if i == 0:
            src["beat_type"] = "establishing"
            src["framing"] = "wide establishing shot"
        elif i == count - 2 and count >= 3 and not src.get("beat_type"):
            src["beat_type"] = "reaction"
            src["framing"] = "close-up reaction shot"

        raw_beat = _canon_key(src.get("beat_type") or "")
        is_silent_beat = any(k in raw_beat for k in ("reaction", "phản ứng", "pov", "góc nhìn", "insert", "cận đạo cụ"))
        lines = [ln for ln in (src.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
        if not lines and not is_silent_beat and char_a != char_b:
            if i % 2 == 0:
                lines = [
                    {
                        "speaker": char_a,
                        "to": char_b,
                        "text": f"{rule_ab['other'].capitalize()} nhìn xem, {rule_ab['self']} đã giữ điều này suốt bấy lâu nay.",
                    }
                ]
            else:
                lines = [
                    {
                        "speaker": char_b,
                        "to": char_a,
                        "text": f"Sao bây giờ {rule_ba['other']} mới nói cho {rule_ba['self']} biết sự thật này?",
                    }
                ]
        elif is_silent_beat and not src.get("lines"):
            lines = []

        shot_obj: dict[str, Any] = {
            "idx": shot_num - 1,
            "shot_num": shot_num,
            "scene_num": sc_no,
            "scene_title": scene.get("title", f"Cảnh {sc_no}"),
            "location_id": scene.get("location_id", ""),
            "location": scene.get("location_name", ""),
            "location_name": scene.get("location_name", ""),
            "time_of_day": scene.get("time_of_day", ""),
            "duration_sec": int(src.get("duration_sec") or bible.get("budget", {}).get("shot_sec") or 8),
            "characters": sc_chars,
            "sides": copy.deepcopy(sides),
            "prop_ids": list(src.get("prop_ids") or ([bible["props"][0]["id"]] if i == 0 and bible.get("props") else [])),
            "beat_type": str(src.get("beat_type") or ("establishing" if i == 0 else "dialogue")),
            "emotion": str(src.get("emotion") or src.get("beat_type") or "dramatic"),
            "action": str(
                src.get("action")
                or (
                    f"Toàn cảnh {scene.get('location_name', 'bối cảnh')}, {char_a} và {char_b} đối diện nhau trong bầu không khí lắng đọng."
                    if i == 0
                    else f"{char_b} lặng người lắng nghe, ánh mắt khẽ dao động trước lời nói của {char_a}."
                    if not lines
                    else f"{lines[0]['speaker']} nhìn thẳng về phía đối diện, biểu cảm chân thật."
                )
            ),
            "tension": int(src.get("tension") or (4 if i == count - 1 else (2 if i == 0 else 3))),
            "lines": lines,
            "camera": str(src.get("camera") or src.get("camera_move") or ""),
            "transition": str(src.get("transition") or "cut").strip().lower(),
            "screen_insert": src.get("screen_insert") if isinstance(src.get("screen_insert"), dict) else None,
            "sfx_cues": list(src.get("sfx_cues") or []) if isinstance(src.get("sfx_cues"), list) else [],
            "lighting_variant": str(src.get("lighting_variant") or scene.get("lighting_variant") or "").strip(),
        }

        # Auto-repair any pronoun slips inside generated lines
        address_lint([shot_obj], bible.get("address_table"), bible.get("characters"), auto_fix=True)

        frame_meta = framing_for_shot(shot_obj, shot_index_in_scene=i, total_shots_in_scene=count, sides=sides)
        shot_obj["framing"] = frame_meta["shot_size"] if i == 0 else frame_meta["framing"]
        shot_obj["beat_type"] = frame_meta["beat_type"]
        shot_obj["speaker_side"] = frame_meta["speaker_side"]
        shot_obj["listener_side"] = frame_meta["listener_side"]
        shot_obj["axis_note"] = frame_meta["axis_note"]

        # Map reference IDs (characters in shot + featured props; prop-first on insert shots)
        is_insert_shot = "insert" in _canon_key(f"{shot_obj.get('beat_type', '')} {shot_obj.get('framing', '')}")
        char_ref_ids: list[str] = []
        for ch in bible.get("characters") or []:
            if _canon_key(ch.get("name")) in {_canon_key(x) for x in sc_chars} or _canon_key(ch.get("id")) in {
                _canon_key(x) for x in sc_chars
            }:
                char_ref_ids.append(str(ch["id"]))
        prop_ref_ids = [str(pid) for pid in shot_obj["prop_ids"] if str(pid)]
        ordered_refs = (prop_ref_ids + char_ref_ids) if is_insert_shot else (char_ref_ids + prop_ref_ids)
        shot_obj["refs"] = list(dict.fromkeys(ordered_refs))

        normalized.append(shot_obj)

    normalized = assign_cameras(normalized)
    for sh in normalized:
        sh["frame_prompt"] = build_flow_frame_prompt(sh, bible, scene)
        sh["veo_prompt"] = build_flow_veo_clip_prompt(sh, bible, scene)
        sh["clip_prompt"] = sh["veo_prompt"]
        sh["dialogue_text"] = " / ".join(
            f"{ln.get('speaker', '')}: {ln.get('text', '')}" for ln in (sh.get("lines") or []) if ln.get("text")
        )

    return normalized


_POLICY_TERM_REWRITES: tuple[tuple[str, str], ...] = (
    (r"vết thương hở|thương tích|vết máu|máu me|đẫm máu|chảy máu|máu", "ánh đèn đỏ sẫm phản chiếu sự căng thẳng"),
    (r"thi thể|xác chết|tử thi|chết chóc|tử vong", "bóng dáng bất động khuất sau màn sương mờ"),
    (r"dao găm|con dao|kiếm sắc|thanh kiếm|súng lục|khẩu súng|vũ khí|họng súng", "vật chứng quan trọng giấu kín trong tay áo"),
    (r"tự tử|tự sát|quyên sinh", "đứng lặng trầm tư trước khoảng không tĩnh mịch"),
    (r"giết chết|giết hại|sát hại|đâm chém|đâm xuyên|bắn hạ|tra tấn|hành hạ|đánh đập|bạo lực", "tiến sát đối mặt đầy kịch tính rồi kiềm chế dừng lại"),
    (r"khỏa thân|hở hang|nhạy cảm|gợi dục", "trang phục điện ảnh kín đáo, thanh lịch"),
    (r"tát mạnh|đấm mạnh|xô ngã|bóp cổ|hành hung", "giơ tay giữ chặt vai đối phương trong khoảnh khắc căng thẳng"),
    (r"\bbloody\b|\bbleeding\b|\bblood\b|\bgore\b|\bgory\b", "dramatic deep crimson rim light"),
    (r"\bwound(?:ed|s)?\b|\binjur(?:ed|y|ies)\b", "exhausted posture"),
    (r"\bcorpse\b|\bdead body\b|\bcarcass\b", "motionless silhouette partially hidden in mist"),
    (r"\bkill(?:ing|ed)?\b|\bmurder(?:ing|ed)?\b|\bstab(?:bing|bed)?\b|\bslash(?:ing|ed)?\b|\bshoot(?:ing)?\b|\btorture\b|\bassault\b", "confront tensely in silhouette before pulling back"),
    (r"\bknife\b|\bdagger\b|\bsword\b|\bgun\b|\bpistol\b|\brifle\b|\bweapon(?:s)?\b", "concealed symbolic keepsake"),
    (r"\bsuicide\b|\bself-harm\b", "quiet solitary reflection in dim evening light"),
    (r"\bnude\b|\bnaked\b|\bexplicit\b|\berotic\b", "tasteful fully dressed cinematic framing"),
    (r"\bviolence\b|\bviolent\b|\bbrutal\b", "high-tension dramatic"),
    (r"\bslap\b|\bpunch\b|\bstrike\b|\bchoke\b", "tense restrained gesture"),
)


def _soften_policy_text(text: str) -> str:
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    for pat, repl in _POLICY_TERM_REWRITES:
        if pat.startswith(r"\b"):
            cleaned = re.sub(pat, repl, cleaned, flags=re.IGNORECASE)
        else:
            cleaned = re.sub(r"(?<!\w)(?:" + pat + r")(?!\w)", repl, cleaned, flags=re.IGNORECASE | re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _coerce_address_table(raw_table: Any) -> list[dict[str, Any]]:
    """Accept both list[dict] and legacy {'A -> B': 'self / other'} pronoun tables."""
    if isinstance(raw_table, list):
        return [r for r in raw_table if isinstance(r, dict)]
    if isinstance(raw_table, dict):
        rows: list[dict[str, Any]] = []
        for k, v in raw_table.items():
            key = str(k or "").strip()
            val = str(v or "").strip()
            if "->" in key and "/" in val:
                frm, to = [p.strip() for p in key.split("->", 1)]
                self_p, other_p = [p.strip() for p in val.split("/", 1)]
                if frm and to and self_p and other_p:
                    rows.append({"from": frm, "to": to, "self": self_p, "other": other_p, "from_scene": 1})
        return rows
    return []


def build_policy_safe_rewrite_prompt(
    shot: dict[str, Any],
    bible: dict[str, Any],
    error_reason: str = "",
) -> str:
    """Build LLM prompt to rewrite a policy-rejected or failed shot into safe indirect cinema staging."""
    sc_no = int(shot.get("scene_num") or 1)
    sh_no = int(shot.get("shot_num") or (int(shot.get("idx", 0)) + 1))
    sides = shot.get("sides") or scene_sides([shot], bible.get("characters"))
    raw_rules = _coerce_address_table(bible.get("address_table"))
    active_rules = [
        r
        for r in raw_rules
        if int(r.get("from_scene") or 1) <= sc_no
    ]
    reason_txt = str(error_reason or "").strip() or "Chính sách nội dung / lỗi tạo hình hoặc thiếu thoại rõ ràng"
    return f"""Bạn là Đạo diễn Kịch bản & Kiểm duyệt An toàn Nội dung. Shot #{sh_no} (Cảnh {sc_no}) gặp vấn đề: "{reason_txt}".

Hãy VIẾT LẠI phần mô tả hình ảnh (`action`, `emotion`) theo hướng **gợi tả điện ảnh gián tiếp** (tuyệt đối KHÔNG máu, thương tích, vũ khí trực diện, bạo lực, thi thể hay hình ảnh nhạy cảm — dùng ánh sáng, bóng đổ, ánh mắt, biểu cảm kiềm chế, cận vật chứng) nhưng VẪN GIỮ NGUYÊN:
- Số shot `shot_num`: {sh_no}
- Trục 180 độ cố định: {json.dumps(sides, ensure_ascii=False)}
- Bảng xưng hô BẮT BUỘC: {json.dumps(active_rules, ensure_ascii=False)}
- Mạch thoại rõ ràng, tự nhiên (tối đa 1-2 câu ngắn/shot để Veo đọc tròn chữ).

Thông tin shot hiện tại:
- beat_type: {shot.get('beat_type', 'dialogue')}
- framing: {shot.get('framing', 'medium close-up')}
- camera: {shot.get('camera', 'locked-off static')}
- action: {shot.get('action', '')}
- emotion: {shot.get('emotion', '')}
- lines: {json.dumps(shot.get('lines', []), ensure_ascii=False)}

Trả về DUY NHẤT 1 JSON object hợp lệ:
{{
  "shot_num": {sh_no},
  "beat_type": "{shot.get('beat_type', 'dialogue')}",
  "framing": "{shot.get('framing', 'medium close-up')}",
  "camera": "{shot.get('camera', 'locked-off static')}",
  "action": "Mô tả hành động an toàn, giàu điện ảnh bằng tiếng Việt hoặc tiếng Anh",
  "emotion": "Cảm xúc kiềm chế, sâu sắc",
  "lines": {json.dumps(shot.get('lines', []), ensure_ascii=False)}
}}"""


def sanitize_shot_for_policy(shot: dict[str, Any], bible: dict[str, Any]) -> dict[str, Any]:
    """Deterministically soften sensitive triggers in shot text, enforce axis/pronouns, and rebuild Flow prompts."""
    out = copy.deepcopy(shot or {})
    sc_no = int(out.get("scene_num") or 1)
    scenes = bible.get("scenes") or []
    scene_obj = next((s for s in scenes if isinstance(s, dict) and int(s.get("scene_num") or 0) == sc_no), None)

    raw_action = str(out.get("action") or "").strip()
    soft_action = _soften_policy_text(raw_action)
    if not soft_action:
        soft_action = "Tĩnh lặng đầy căng thẳng giữa các nhân vật dưới ánh sáng điện ảnh dịu nhẹ."
    out["action"] = soft_action

    raw_emo = str(out.get("emotion") or "dramatic restrained tension").strip()
    out["emotion"] = _soften_policy_text(raw_emo) or "dramatic restrained tension"

    cam = _normalize_camera_cue(str(out.get("camera") or out.get("camera_move") or "locked-off static").strip())
    out["camera"] = cam
    out["camera_move"] = cam

    if not out.get("sides"):
        out["sides"] = (scene_obj or {}).get("sides") or scene_sides([out], bible.get("characters"))

    coerced_table = _coerce_address_table(bible.get("address_table"))
    if coerced_table:
        address_lint([out], coerced_table, bible.get("characters"), auto_fix=True)

    out["frame_prompt"] = build_flow_frame_prompt(out, bible, scene_obj)
    vp = build_flow_veo_clip_prompt(out, bible, scene_obj)
    out["veo_prompt"] = vp
    out["clip_prompt"] = vp
    out["dialogue_text"] = " / ".join(
        f"{ln.get('speaker', '')}: {ln.get('text', '')}"
        for ln in (out.get("lines") or [])
        if isinstance(ln, dict) and str(ln.get("text") or "").strip()
    )
    out["error"] = ""
    return out


# ---------------------------------------------------------------------------
# 6. V3 Additive Dramaturgy Helpers (Backward-Compatible Extensions)
# ---------------------------------------------------------------------------

_SHOT_TYPE_CAMERA_PRESETS: dict[str, dict[str, str]] = {
    "establishing": {
        "shot_type": "wide_establishing",
        "camera_level": "eye_level",
        "camera_angle": "straight_on",
        "lens": "24mm",
    },
    "dialogue": {
        "shot_type": "medium_close_up",
        "camera_level": "eye_level",
        "camera_angle": "three_quarter",
        "lens": "50mm",
    },
    "two_shot": {
        "shot_type": "medium_two_shot",
        "camera_level": "eye_level",
        "camera_angle": "over_the_shoulder",
        "lens": "35mm",
    },
    "full_shot": {
        "shot_type": "full_shot",
        "camera_level": "eye_level",
        "camera_angle": "three_quarter",
        "lens": "35mm",
    },
    "three_shot": {
        "shot_type": "three_shot",
        "camera_level": "eye_level",
        "camera_angle": "triangular_depth",
        "lens": "35mm",
    },
    "reaction": {
        "shot_type": "close_up",
        "camera_level": "eye_level",
        "camera_angle": "three_quarter",
        "lens": "85mm",
    },
    "insert": {
        "shot_type": "extreme_close_up_insert",
        "camera_level": "table_level",
        "camera_angle": "high_angle",
        "lens": "100mm_macro",
    },
    "pov": {
        "shot_type": "point_of_view",
        "camera_level": "eye_level",
        "camera_angle": "subjective_pov",
        "lens": "35mm",
    },
    "climax": {
        "shot_type": "tight_close_up",
        "camera_level": "low_angle_level",
        "camera_angle": "low_angle",
        "lens": "85mm",
    },
    "action": {
        "shot_type": "medium_wide",
        "camera_level": "shoulder_level",
        "camera_angle": "dynamic_three_quarter",
        "lens": "35mm",
    },
}

_VI_DIACRITIC_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
    re.IGNORECASE,
)


def _extract_dialogue_texts(text_or_lines: Any) -> list[str]:
    """Extract normalized spoken text fragments from string, line dicts, or shot dict."""
    if text_or_lines is None:
        return []
    if isinstance(text_or_lines, str):
        stripped = text_or_lines.strip()
        return [stripped] if stripped else []
    if isinstance(text_or_lines, dict):
        if "dialogue" in text_or_lines or "lines" in text_or_lines:
            raw = text_or_lines.get("dialogue")
            if raw is None or raw == "":
                raw = text_or_lines.get("lines")
            return _extract_dialogue_texts(raw)
        txt = str(text_or_lines.get("text") or text_or_lines.get("line") or "").strip()
        return [txt] if txt else []
    if isinstance(text_or_lines, (list, tuple)):
        out: list[str] = []
        for item in text_or_lines:
            out.extend(_extract_dialogue_texts(item))
        return out
    return []


def count_speech_words(text_or_lines: Any) -> int:
    """Count spoken words/Vietnamese syllables across a string, line list, or shot dict."""
    texts = _extract_dialogue_texts(text_or_lines)
    return sum(len(re.findall(r"[^\W_]+", t, flags=re.UNICODE)) for t in texts)


def estimate_speech_duration_sec(
    text_or_lines: Any,
    *,
    words_per_sec: float = 2.5,
    turn_pause_sec: float = 0.25,
    safety_margin_sec: float = 0.8,
) -> dict[str, Any]:
    """Estimate natural Vietnamese spoken duration and minimum shot duration for dialogue."""
    texts = _extract_dialogue_texts(text_or_lines)
    wps = max(0.5, float(words_per_sec or 2.5))
    word_count = sum(len(re.findall(r"[^\W_]+", t, flags=re.UNICODE)) for t in texts)
    if word_count == 0:
        return {
            "word_count": 0,
            "line_count": 0,
            "speech_sec": 0.0,
            "recommended_shot_sec": 0.0,
        }
    line_count = len(texts)
    turn_pauses = max(0, line_count - 1) * max(0.0, float(turn_pause_sec))
    speech_sec = (word_count / wps) + turn_pauses
    recommended = speech_sec + max(0.0, float(safety_margin_sec))
    return {
        "word_count": word_count,
        "line_count": line_count,
        "speech_sec": round(speech_sec, 2),
        "recommended_shot_sec": round(recommended, 2),
    }


def suggest_shot_camera_specs(
    beat_type: str = "dialogue",
    shot_index: int = 0,
    total_shots: int = 4,
    tension: int = 3,
    *,
    emotion: str = "",
    scene_context: str = "",
    has_dialogue: bool | None = None,
    cinematography_style: str = "prestige_drama",
) -> dict[str, str]:
    """Suggest V3/V4 shot_type, camera_level, camera_angle, lens, movement_id, and camera_movement."""
    beat = _canon_key(beat_type)
    ctx = _canon_key(f"{beat_type} {emotion} {scene_context}")
    style_key = _canon_key(cinematography_style or "prestige_drama").replace(" ", "_")
    is_spoken = bool(has_dialogue) if has_dialogue is not None else (beat in {"dialogue", "two_shot"} or "thoại" in beat)

    if "insert" in beat or "cận đạo cụ" in beat:
        preset_key = "insert"
    elif "pov" in beat or "góc nhìn" in beat:
        preset_key = "pov"
    elif "three_shot" in beat or "three-shot" in beat:
        preset_key = "three_shot"
    elif "full_shot" in beat or "full shot" in beat:
        preset_key = "full_shot"
    elif "two_shot" in beat or "two-shot" in beat or "two shot" in beat:
        preset_key = "two_shot"
    elif "reaction" in beat or "phản ứng" in beat:
        preset_key = "reaction"
    elif "establish" in beat or "toàn" in beat or (shot_index == 0 and not beat):
        preset_key = "establishing"
    elif "climax" in beat or "cao trào" in beat or int(tension or 0) >= 4:
        preset_key = "climax"
    elif "action" in beat or "chase" in beat:
        preset_key = "action"
    elif shot_index % 2 == 1 and total_shots >= 3:
        preset_key = "two_shot"
    else:
        preset_key = "dialogue"

    spec = dict(_SHOT_TYPE_CAMERA_PRESETS[preset_key])

    # Map beat + context + style to a canonical V4 registry movement_id (strictly lip-sync-safe if spoken)
    is_ext = bool(re.search(r"\b(ext\.|exterior|aerial|skyline|street|highway|ngoại cảnh|đường phố)\b", ctx))
    is_door = bool(re.search(r"\b(door|doorway|archway|threshold|cửa mở)\b", ctx))
    is_car = bool(re.search(r"\b(car|vehicle|sedan|driving|xe hơi|ô tô)\b", ctx))

    if is_spoken:
        if style_key == "thriller_tension":
            dlg_pool = ("locked_off_static", "subtle_handheld", "rack_focus", "over_the_shoulder_tracking", "micro_slider_left", "dolly_out")
        elif style_key == "intimate_indie":
            dlg_pool = ("locked_off_static", "slow_floating_camera", "subtle_handheld", "micro_slider_left", "reveal_from_blur", "dolly_out")
        elif style_key == "epic_cinematic":
            dlg_pool = ("locked_off_static", "over_the_shoulder_tracking", "pedestal_up", "dolly_out", "slow_pull_back", "rack_focus")
        else:
            dlg_pool = ("locked_off_static", "over_the_shoulder_tracking", "rack_focus", "micro_slider_right", "dolly_out", "reveal_from_blur")
        if preset_key in ("two_shot", "three_shot"):
            mid = "over_the_shoulder_tracking" if shot_index % 2 == 1 else "locked_off_static"
        elif preset_key in ("reaction", "climax"):
            mid = "locked_off_static" if style_key != "thriller_tension" else "subtle_handheld"
        else:
            mid = dlg_pool[shot_index % len(dlg_pool)]
    else:
        if preset_key == "establishing":
            if is_ext:
                mid = "drone_push_in" if style_key == "epic_cinematic" else "jib_reveal"
            elif is_door:
                mid = "through_opening_push"
            elif style_key == "thriller_tension":
                mid = "parallax_movement"
            elif style_key == "intimate_indie":
                mid = "slow_floating_camera"
            elif style_key == "epic_cinematic":
                mid = "crane_up"
            else:
                mid = "foreground_reveal"
        elif preset_key == "insert":
            insert_pool = ("micro_slider_right", "rack_focus", "micro_slider_left", "reveal_from_blur")
            mid = insert_pool[shot_index % len(insert_pool)]
        elif preset_key == "pov":
            mid = "pov_walking"
        elif preset_key == "action":
            mid = "vehicle_tracking" if (is_car and is_ext) else ("steadicam_follow" if style_key != "epic_cinematic" else "tracking_follow")
        elif preset_key == "climax":
            if style_key == "thriller_tension":
                mid = "dutch_roll"
            elif style_key == "epic_cinematic":
                mid = "low_angle_tracking"
            elif style_key == "intimate_indie":
                mid = "subtle_handheld"
            else:
                mid = "rack_focus"
        elif preset_key == "reaction":
            mid = "reveal_from_blur" if shot_index % 2 == 1 else "locked_off_static"
        elif preset_key in ("two_shot", "three_shot", "full_shot"):
            mid = "locked_off_static" if preset_key == "full_shot" else "over_the_shoulder_tracking"
        else:
            silent_pool = ("locked_off_static", "dolly_out", "foreground_reveal", "parallax_movement", "rack_focus", "truck_right")
            mid = silent_pool[shot_index % len(silent_pool)]

    try:
        from .cinematography.movement_registry import CAMERA_MOVEMENT_REGISTRY

        mv_spec = CAMERA_MOVEMENT_REGISTRY.get(mid)
        if mv_spec is not None:
            spec["movement_id"] = mv_spec.movement_id
            spec["camera_movement"] = mv_spec.display_name
            spec["geometric_affordance"] = mv_spec.geometric_affordance
            return spec
    except Exception:
        pass

    spec["movement_id"] = mid
    spec["camera_movement"] = mid.replace("_", " ")
    return spec


def adaptive_story_budget(
    minutes: float,
    pipeline_mode: str = "short_film",
    *,
    model_max_sec: float = 8.0,
    model_min_sec: float = 2.0,
) -> dict[str, Any]:
    """Compute realistic act, sequence, scene, and shot budgets adapted by pipeline_mode and duration."""
    mode = str(pipeline_mode or "short_film").strip().lower()
    mins = max(0.25, float(minutes or 1.0))
    mn = max(0.5, float(model_min_sec or 2.0))
    mx = max(mn, float(model_max_sec or 8.0))
    avg_shot = round(max(mn, min(mx, 4.8 if mode == "short_film" else 5.5)), 2)

    if mode == "feature_film":
        mins = max(20.0, mins) if mins >= 20.0 else mins
        act_count = 3
        sequence_count = max(6, min(12, int(round(mins / 12.0))))
        scene_count = max(sequence_count * 2, min(48, int(round(mins / 3.0))))
        max_characters = max(5, min(16, 6 + int(mins // 15.0)))
        max_locations = max(4, min(18, 4 + int(mins // 10.0)))
        shot_count = max(scene_count * 3, int(round((mins * 60.0) / avg_shot)))
    elif mode == "series":
        act_count = 1 if mins <= 5.0 else (2 if mins <= 15.0 else 3)
        sequence_count = max(1, min(6, int(round(max(1.0, mins / 3.0)))))
        scene_count = max(2, min(18, int(round(mins * 1.5))))
        max_characters = max(3, min(10, 3 + int(mins // 3.0)))
        max_locations = max(2, min(8, 2 + int(mins // 4.0)))
        shot_count = max(4, int(round((mins * 60.0) / avg_shot)))
    else:
        # short_film: compact structure without 3-act 90-minute padding
        act_count = 1 if mins <= 12.0 else 2
        sequence_count = 1 if mins <= 6.0 else 2
        if mins <= 1.0:
            scene_count = 2
            max_characters = 2
            max_locations = 2
        elif mins <= 3.0:
            scene_count = max(2, min(4, int(round(mins * 1.5))))
            max_characters = 3
            max_locations = 3
        else:
            scene_count = max(3, min(8, int(round(mins * 0.9))))
            max_characters = 4
            max_locations = min(5, scene_count)
        shot_count = max(3, int(round((mins * 60.0) / avg_shot)))

    return {
        "pipeline_mode": mode,
        "minutes": round(mins, 2),
        "target_duration_sec": round(mins * 60.0, 2),
        "model_min_sec": mn,
        "model_max_sec": mx,
        "avg_shot_sec": avg_shot,
        "act_count": act_count,
        "sequence_count": sequence_count,
        "scene_count": scene_count,
        "shot_count": shot_count,
        "max_characters": max_characters,
        "max_locations": max_locations,
    }


def lint_vietnamese_dialogue_naturalness(
    target: Any,
    table: list[dict[str, Any]] | None = None,
    characters: list[dict[str, Any]] | None = None,
    *,
    language: str = "vi",
) -> dict[str, Any]:
    """Combine address_lint, speech budget, and naturalness heuristics into structured findings."""
    pronoun_violations = address_lint(target, table, characters)

    shots: list[dict[str, Any]] = []
    if isinstance(target, dict):
        if isinstance(target.get("shots"), list):
            shots = list(target["shots"])
        elif isinstance(target.get("scenes"), list):
            for sc in target["scenes"]:
                if isinstance(sc, dict):
                    for sh in sc.get("shots") or []:
                        if isinstance(sh, dict):
                            s_copy = dict(sh)
                            s_copy.setdefault("scene_num", sc.get("scene_num", 1))
                            shots.append(s_copy)
    elif isinstance(target, list):
        shots = [s for s in target if isinstance(s, dict)]

    speech_overflows: list[dict[str, Any]] = []
    stiff_or_missing_diacritics: list[dict[str, Any]] = []
    repetitive_lines: list[dict[str, Any]] = []
    seen_texts: dict[str, int] = {}

    lang_low = str(language or "vi").strip().lower()
    for idx, sh in enumerate(shots):
        s_num = int(sh.get("shot_num") or sh.get("shot_order") or (idx + 1))
        sc_num = int(sh.get("scene_num") or 1)
        dur = float(sh.get("intended_duration") or sh.get("duration_sec") or 8.0)
        line_objs = sh.get("dialogue") if isinstance(sh.get("dialogue"), list) else (sh.get("lines") or [])
        budget_shot = {
            "duration_sec": dur,
            "lines": [ln for ln in line_objs if isinstance(ln, dict)],
        }
        sb = check_speech_budget(budget_shot)
        if not sb["ok"]:
            speech_overflows.append(
                {
                    "scene_num": sc_num,
                    "shot_num": s_num,
                    "word_count": sb["word_count"],
                    "max_words": sb["max_words"],
                    "estimated_sec": sb["estimated_sec"],
                    "max_speech_sec": sb["max_speech_sec"],
                    "message": (
                        f"Cảnh {sc_num} Shot {s_num}: thoại {sb['word_count']} từ "
                        f"(~{sb['estimated_sec']}s) vượt khung thoại {sb['max_speech_sec']}s của shot {dur}s."
                    ),
                }
            )

        for ln in budget_shot["lines"]:
            txt = str(ln.get("text") or "").strip()
            if not txt:
                continue
            norm_txt = _canon_key(txt)
            seen_texts[norm_txt] = seen_texts.get(norm_txt, 0) + 1
            if seen_texts[norm_txt] >= 3:
                repetitive_lines.append(
                    {
                        "scene_num": sc_num,
                        "shot_num": s_num,
                        "text": txt,
                        "message": f"Cảnh {sc_num} Shot {s_num}: câu thoại bị lặp nguyên văn >= 3 lần ('{txt}').",
                    }
                )
            words = re.findall(r"[^\W_]+", txt, flags=re.UNICODE)
            if lang_low.startswith("vi") and len(words) >= 4 and not _VI_DIACRITIC_RE.search(txt):
                stiff_or_missing_diacritics.append(
                    {
                        "scene_num": sc_num,
                        "shot_num": s_num,
                        "text": txt,
                        "message": f"Cảnh {sc_num} Shot {s_num}: thoại tiếng Việt thiếu dấu thanh/mũ ('{txt}').",
                    }
                )
            if any(marker in norm_txt for marker in ("tbd", "placeholder", "lorem ipsum", "[insert dialogue]")):
                stiff_or_missing_diacritics.append(
                    {
                        "scene_num": sc_num,
                        "shot_num": s_num,
                        "text": txt,
                        "message": f"Cảnh {sc_num} Shot {s_num}: phát hiện chuỗi giữ chỗ chưa hoàn thiện ('{txt}').",
                    }
                )

    ok = not (pronoun_violations or speech_overflows or stiff_or_missing_diacritics)
    return {
        "ok": ok,
        "pronoun_violations": pronoun_violations,
        "speech_overflows": speech_overflows,
        "diacritic_or_placeholder_issues": stiff_or_missing_diacritics,
        "repetitive_lines": repetitive_lines,
    }


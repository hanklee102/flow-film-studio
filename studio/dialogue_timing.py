"""Phase 4 — Dialogue-First Timing, Feasibility Analysis & Line-Level ASR Verification.

Measures or estimates speaking duration per dialogue line in integer frames,
detects impossible shot allocations prior to paid generation, preserves approved
screenplay text without silent truncation, and verifies individual line presence,
ordering, duplication, and ASR confidence.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
import re
from typing import Any

from .production_contract import (
    DialogueLineSpec,
    ProductionContract,
    QAPolicy,
    frames_to_seconds,
    seconds_to_frames,
)

__all__ = [
    "EMOTION_RATE_MULTIPLIERS",
    "DialogueTimingRecord",
    "ShotTimingFeasibility",
    "DialogueFeasibilityReport",
    "PacingAuditReport",
    "DramaturgyAuditReport",
    "LineVerificationResult",
    "DialogueVerificationReport",
    "normalize_dialogue_text",
    "estimate_line_speaking_frames",
    "build_dialogue_timing_manifest",
    "analyze_dialogue_feasibility",
    "audit_pacing_and_dead_air",
    "audit_dramaturgy_and_subtext",
    "verify_dialogue_against_asr",
]

# Rate multiplier (< 1.0 means slower delivery -> more frames; > 1.0 means faster delivery)
EMOTION_RATE_MULTIPLIERS: dict[str, float] = {
    "neutral": 1.00,
    "calm": 0.92,
    "somber": 0.85,
    "emotional": 0.88,
    "pleading": 0.95,
    "urgent": 1.12,
    "angry": 1.10,
    "confrontational": 1.06,
    "whisper": 0.88,
    "warm": 0.92,
}

_CONTRACTIONS: dict[str, str] = {
    "i'm": "i am",
    "i'll": "i will",
    "i've": "i have",
    "i'd": "i would",
    "you're": "you are",
    "you'll": "you will",
    "you've": "you have",
    "he's": "he is",
    "she's": "she is",
    "it's": "it is",
    "that's": "that is",
    "there's": "there is",
    "don't": "do not",
    "doesn't": "does not",
    "didn't": "did not",
    "can't": "cannot",
    "couldn't": "could not",
    "won't": "will not",
    "wouldn't": "would not",
    "isn't": "is not",
    "aren't": "are not",
    "wasn't": "was not",
    "weren't": "were not",
    "we're": "we are",
    "they're": "they are",
    "let's": "let us",
}

_DIGIT_WORDS: dict[str, str] = {
    "0": "zero",
    "1": "one",
    "2": "two",
    "3": "three",
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "9": "nine",
    "10": "ten",
    "11": "eleven",
    "12": "twelve",
    "13": "thirteen",
    "14": "fourteen",
    "15": "fifteen",
    "16": "sixteen",
    "17": "seventeen",
    "18": "eighteen",
    "19": "nineteen",
    "20": "twenty",
    "30": "thirty",
    "40": "forty",
    "50": "fifty",
    "60": "sixty",
    "70": "seventy",
    "80": "eighty",
    "90": "ninety",
    "100": "one hundred",
}


def _int_to_english_words(n: int) -> str:
    """Convert a non-negative integer (< 1,000,000) into spoken English words for ASR normalization."""
    if str(n) in _DIGIT_WORDS:
        return _DIGIT_WORDS[str(n)]
    if n < 100:
        tens, ones = divmod(n, 10)
        return f"{_DIGIT_WORDS[str(tens * 10)]} {_DIGIT_WORDS[str(ones)]}"
    if n < 1000:
        h, rem = divmod(n, 100)
        head = f"{_DIGIT_WORDS[str(h)]} hundred"
        return f"{head} {_int_to_english_words(rem)}" if rem else head
    if n < 1_000_000:
        th, rem = divmod(n, 1000)
        head = f"{_int_to_english_words(th)} thousand"
        return f"{head} {_int_to_english_words(rem)}" if rem else head
    return str(n)


def normalize_dialogue_text(text: str) -> str:
    """Normalize text for fair ASR comparison (case, punctuation, common contractions, currency & cardinal numbers)."""
    s = (text or "").lower().strip()
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u2014", " ").replace("\u2013", " ")

    # Expand formatted USD currency amounts (e.g. "$6,000 suit" -> "six thousand dollar suit")
    def _repl_currency(m: re.Match[str]) -> str:
        raw_num = m.group(1).replace(",", "")
        tail_word = m.group(2) or ""
        try:
            val = int(raw_num)
        except ValueError:
            return m.group(0)
        words = _int_to_english_words(val)
        unit = "dollar" if (val == 1 or bool(tail_word)) else "dollars"
        return f"{words} {unit}" + (f" {tail_word}" if tail_word else "")

    s = re.sub(r"\$(\d{1,3}(?:,\d{3})+|\d+)(?:\s+([a-z]+))?", _repl_currency, s)
    # Remove thousands commas inside standalone numbers (e.g. "6,000" -> "6000")
    s = re.sub(r"\b(\d{1,3}(?:,\d{3})+)\b", lambda m: _int_to_english_words(int(m.group(1).replace(",", ""))), s)

    tokens = re.findall(r"[a-z0-9']+", s)
    expanded: list[str] = []
    for tok in tokens:
        if tok in _CONTRACTIONS:
            expanded.extend(_CONTRACTIONS[tok].split())
        elif tok in _DIGIT_WORDS:
            expanded.extend(_DIGIT_WORDS[tok].split())
        else:
            cleaned = tok.replace("'", "")
            if cleaned:
                expanded.append(cleaned)
    return " ".join(expanded)


def estimate_line_speaking_frames(
    text: str,
    *,
    fps_num: int = 24,
    fps_den: int = 1,
    base_wpm: float = 145.0,
    emotion: str = "neutral",
    dramatic_pause_after_frames: int = 0,
    measured_audio_frames: int | None = None,
) -> int:
    """Estimate line duration in integer frames (uses measured audio when available)."""
    if measured_audio_frames is not None and measured_audio_frames > 0:
        return int(measured_audio_frames) + max(0, int(dramatic_pause_after_frames))

    words = re.findall(r"[A-Za-z0-9']+", text or "")
    if not words:
        return max(0, int(dramatic_pause_after_frames))

    rate_mult = EMOTION_RATE_MULTIPLIERS.get((emotion or "neutral").strip().lower(), 1.0)
    eff_wpm = max(80.0, float(base_wpm) * rate_mult)
    base_sec = (len(words) / eff_wpm) * 60.0

    # Punctuation pauses
    commas = len(re.findall(r"[,;:]", text or ""))
    terminals = len(re.findall(r"[.!?]+", text or ""))
    ellipses_dashes = len(re.findall(r"(\.\.\.|—|--)", text or ""))
    punct_sec = commas * 0.14 + max(0, terminals - 1) * 0.24 + ellipses_dashes * 0.30

    speaking_frames = seconds_to_frames(base_sec + punct_sec, fps_num, fps_den)
    return max(1, speaking_frames) + max(0, int(dramatic_pause_after_frames))


@dataclass
class DialogueTimingRecord:
    line_id: str
    scene_id: str
    shot_id: str
    speaker_id: str
    approved_text: str
    order_index: int
    planned_speaking_frames: int
    estimated_speaking_frames: int
    dramatic_pause_after_frames: int = 0
    source_audio_ref: str = ""
    actual_start_frame: int | None = None
    actual_end_frame: int | None = None
    verification_status: str = "UNVERIFIED"  # UNVERIFIED | VERIFIED | MISSING | DUPLICATE | TRUNCATED | REVIEW_REQUIRED

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ShotTimingFeasibility:
    shot_id: str
    planned_duration_frames: int
    required_speaking_frames: int
    protected_pause_frames: int
    total_required_frames: int
    word_count: int
    effective_wpm: float
    status: str  # PASS | REVIEW_REQUIRED | IMPOSSIBLE
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DialogueFeasibilityReport:
    production_id: str
    status: str  # PASS | REVIEW_REQUIRED | FAIL
    target_duration_frames: int
    total_estimated_frames: int
    total_words: int
    required_wpm: float
    impossible_shots: list[ShotTimingFeasibility] = field(default_factory=list)
    shot_reports: list[ShotTimingFeasibility] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "production_id": self.production_id,
            "status": self.status,
            "target_duration_frames": self.target_duration_frames,
            "total_estimated_frames": self.total_estimated_frames,
            "total_words": self.total_words,
            "required_wpm": self.required_wpm,
            "impossible_shots": [s.to_dict() for s in self.impossible_shots],
            "shot_reports": [s.to_dict() for s in self.shot_reports],
            "alternatives": list(self.alternatives),
        }


def build_dialogue_timing_manifest(
    contract: ProductionContract,
    *,
    measured_line_frames: dict[str, int] | None = None,
    source_audio_refs: dict[str, str] | None = None,
) -> list[DialogueTimingRecord]:
    """Build stable per-line timing manifest using measured audio or configurable estimates."""
    measured = measured_line_frames or {}
    refs = source_audio_refs or {}
    records: list[DialogueTimingRecord] = []

    for ln in contract.approved_dialogue_manifest:
        est_frames = estimate_line_speaking_frames(
            ln.approved_text,
            fps_num=contract.fps_num,
            fps_den=contract.fps_den,
            base_wpm=contract.qa_policy.target_wpm,
            emotion=ln.emotion,
            dramatic_pause_after_frames=ln.dramatic_pause_after_frames,
            measured_audio_frames=measured.get(ln.line_id),
        )
        planned = ln.planned_speaking_frames if ln.planned_speaking_frames > 0 else est_frames
        records.append(
            DialogueTimingRecord(
                line_id=ln.line_id,
                scene_id=ln.scene_id,
                shot_id=ln.shot_id,
                speaker_id=ln.speaker_id,
                approved_text=ln.approved_text,
                order_index=ln.order_index,
                planned_speaking_frames=planned,
                estimated_speaking_frames=est_frames,
                dramatic_pause_after_frames=ln.dramatic_pause_after_frames,
                source_audio_ref=refs.get(ln.line_id, ""),
            )
        )
    return records


def analyze_dialogue_feasibility(
    contract: ProductionContract,
    *,
    measured_line_frames: dict[str, int] | None = None,
    max_shot_duration_frames: int | None = None,
) -> DialogueFeasibilityReport:
    """Evaluate screenplay and per-shot dialogue timing feasibility before paid generation.

    Never mutates or truncates approved dialogue; emits actionable alternatives when infeasible.
    """
    manifest = build_dialogue_timing_manifest(contract, measured_line_frames=measured_line_frames)
    by_shot: dict[str, list[DialogueTimingRecord]] = {}
    for rec in manifest:
        by_shot.setdefault(rec.shot_id, []).append(rec)

    shot_reports: list[ShotTimingFeasibility] = []
    impossible_shots: list[ShotTimingFeasibility] = []
    total_estimated_frames = 0
    total_words = 0

    lead_tail_cushion = (
        contract.editorial_constraints.min_dialogue_lead_frames
        + contract.editorial_constraints.min_dialogue_tail_frames
    )

    for sh in contract.shots:
        s_lines = by_shot.get(sh.shot_id, [])
        words = sum(len(re.findall(r"[A-Za-z0-9']+", l.approved_text)) for l in s_lines)
        total_words += words

        req_speech = sum(l.estimated_speaking_frames for l in s_lines)
        # Inter-speaker turnaround cushion (6 frames = 250ms per speaker turn)
        turn_frames = max(0, len(s_lines) - 1) * 6
        protected_pauses = sh.dramatic_pause_frames + sh.action_beat_frames
        total_req = req_speech + turn_frames + protected_pauses + (lead_tail_cushion if s_lines else 0)
        total_estimated_frames += max(total_req, sh.planned_duration_frames if not s_lines else total_req)

        avail_sec = frames_to_seconds(max(1, sh.planned_duration_frames - protected_pauses), contract.fps_num, contract.fps_den)
        eff_wpm = (words / avail_sec) * 60.0 if words > 0 and avail_sec > 0 else 0.0

        if max_shot_duration_frames is not None and sh.planned_duration_frames > int(max_shot_duration_frames):
            st = "IMPOSSIBLE"
            reason = (
                f"Shot '{sh.shot_id}' duration {sh.planned_duration_frames}f "
                f"({frames_to_seconds(sh.planned_duration_frames, contract.fps_num, contract.fps_den):.2f}s) "
                f"exceeds provider hard ceiling max_shot_duration_frames={int(max_shot_duration_frames)}f "
                f"({frames_to_seconds(int(max_shot_duration_frames), contract.fps_num, contract.fps_den):.2f}s). Split shot or use Katz Indirection."
            )
        elif eff_wpm > contract.qa_policy.hard_shot_max_wpm or total_req > int(sh.planned_duration_frames * 1.15):
            st = "IMPOSSIBLE"
            reason = (
                f"Shot '{sh.shot_id}' allocates {words} words ({eff_wpm:.1f} WPM, needs {total_req}f) "
                f"into {sh.planned_duration_frames}f (max {contract.qa_policy.hard_shot_max_wpm:.0f} WPM)."
            )
        elif eff_wpm > contract.qa_policy.max_wpm or total_req > sh.planned_duration_frames:
            st = "REVIEW_REQUIRED"
            reason = (
                f"Shot '{sh.shot_id}' is tightly packed ({words} words, {eff_wpm:.1f} WPM, "
                f"needs {total_req}f vs {sh.planned_duration_frames}f)."
            )
        else:
            st = "PASS"
            reason = "Within feasible speaking rate."

        rep = ShotTimingFeasibility(
            shot_id=sh.shot_id,
            planned_duration_frames=sh.planned_duration_frames,
            required_speaking_frames=req_speech + turn_frames,
            protected_pause_frames=protected_pauses,
            total_required_frames=total_req,
            word_count=words,
            effective_wpm=round(eff_wpm, 1),
            status=st,
            reason=reason,
        )
        shot_reports.append(rep)
        if st == "IMPOSSIBLE":
            impossible_shots.append(rep)

    target_sec = frames_to_seconds(max(1, contract.target_duration_frames), contract.fps_num, contract.fps_den)
    overall_wpm = (total_words / target_sec) * 60.0 if target_sec > 0 else 0.0
    excess_frames = total_estimated_frames - (contract.target_duration_frames + contract.duration_tolerance_frames)

    alternatives: list[str] = []
    if impossible_shots:
        ids = ", ".join(s.shot_id for s in impossible_shots[:5])
        alternatives.append(f"Split dense shots ({ids}) into two shots so each stays <= {contract.qa_policy.max_wpm:.0f} WPM.")
    if excess_frames > 0 or overall_wpm > contract.qa_policy.max_wpm:
        est_sec = frames_to_seconds(total_estimated_frames, contract.fps_num, contract.fps_den)
        alternatives.append(
            f"Option A (Preserve full script): Increase target_duration_frames from {contract.target_duration_frames}f "
            f"({target_sec:.1f}s) to ~{total_estimated_frames}f ({est_sec:.1f}s)."
        )
        target_max_words = int((target_sec / 60.0) * contract.qa_policy.target_wpm)
        alternatives.append(
            f"Option B (Keep {target_sec:.0f}s target): Obtain explicit user approval to revise screenplay from "
            f"{total_words} words down to ~{target_max_words} words (do NOT auto-truncate)."
        )
        alternatives.append(
            "Option C (Editorial review): Review dramatic/action beats with director to adjust scene pacing."
        )

    if impossible_shots or overall_wpm > contract.qa_policy.hard_shot_max_wpm:
        overall_status = "FAIL"
    elif excess_frames > 0 or overall_wpm > contract.qa_policy.max_wpm or any(s.status == "REVIEW_REQUIRED" for s in shot_reports):
        overall_status = "REVIEW_REQUIRED"
    else:
        overall_status = "PASS"

    return DialogueFeasibilityReport(
        production_id=contract.production_id,
        status=overall_status,
        target_duration_frames=contract.target_duration_frames,
        total_estimated_frames=total_estimated_frames,
        total_words=total_words,
        required_wpm=round(overall_wpm, 2),
        impossible_shots=impossible_shots,
        shot_reports=shot_reports,
        alternatives=alternatives,
    )


@dataclass
class LineVerificationResult:
    line_id: str
    shot_id: str
    speaker_id: str
    approved_text: str
    matched_asr_text: str
    similarity: float
    asr_confidence: float | None
    occurrence_count: int
    status: str  # PASS | FAIL_MISSING | FAIL_DUPLICATE | REVIEW_REQUIRED
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DialogueVerificationReport:
    status: str  # PASS | FAIL | REVIEW_REQUIRED | UNKNOWN
    total_lines: int
    verified_lines: int
    missing_line_ids: list[str]
    duplicate_line_ids: list[str]
    review_line_ids: list[str]
    order_valid: bool
    line_results: list[LineVerificationResult]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "total_lines": self.total_lines,
            "verified_lines": self.verified_lines,
            "missing_line_ids": self.missing_line_ids,
            "duplicate_line_ids": self.duplicate_line_ids,
            "review_line_ids": self.review_line_ids,
            "order_valid": self.order_valid,
            "line_results": [r.to_dict() for r in self.line_results],
        }


def _find_best_window_matches(needle_tokens: list[str], haystack_tokens: list[str]) -> list[tuple[int, int, float]]:
    """Find non-overlapping token spans in haystack that closely match needle_tokens."""
    if not needle_tokens or not haystack_tokens:
        return []
    n_len = len(needle_tokens)
    h_len = len(haystack_tokens)
    needle_str = " ".join(needle_tokens)

    scored: list[tuple[float, int, int]] = []
    min_w = max(1, int(round(n_len * 0.65)))
    max_w = min(h_len, max(min_w, int(round(n_len * 1.35)) + 1))

    for start in range(0, h_len):
        for w in (n_len, min_w, max_w):
            end = min(h_len, start + w)
            if end <= start:
                continue
            cand_tokens = haystack_tokens[start:end]
            cand_str = " ".join(cand_tokens)
            # Combine sequence ratio + token recall so truncated tails are penalized!
            seq_ratio = SequenceMatcher(None, needle_str, cand_str).ratio()
            n_set = set(needle_tokens)
            c_set = set(cand_tokens)
            recall = len(n_set & c_set) / max(1, len(n_set))
            # Check trailing words specifically to catch clip-wall truncations (like Shots 05, 18, 25)
            tail_k = min(3, n_len)
            tail_hits = sum(1 for t in needle_tokens[-tail_k:] if t in cand_tokens[-min(len(cand_tokens), tail_k + 2):])
            tail_ratio = tail_hits / tail_k
            score = 0.55 * seq_ratio + 0.30 * recall + 0.15 * tail_ratio
            scored.append((score, start, end))

    scored.sort(key=lambda x: (-x[0], x[1]))
    picked: list[tuple[int, int, float]] = []
    for score, s, e in scored:
        if score < 0.45:
            break
        overlaps = any(not (e <= ps or s >= pe) for ps, pe, _ in picked)
        if not overlaps:
            picked.append((s, e, round(score, 4)))
    picked.sort(key=lambda x: x[0])
    return picked


def _count_token_subseq(needle: list[str], seq: list[str]) -> int:
    """Return exact contiguous subsequence occurrences of needle within seq."""
    n, m = len(needle), len(seq)
    if n == 0 or n > m:
        return 0
    return sum(1 for i in range(m - n + 1) if seq[i : i + n] == needle)


def verify_dialogue_against_asr(
    expected_lines: list[DialogueLineSpec],
    asr_by_shot: dict[str, dict[str, Any]],
    *,
    policy: QAPolicy | None = None,
) -> DialogueVerificationReport:
    """Verify every required dialogue line individually for presence, duplication, ordering, and ASR confidence.

    asr_by_shot format:
        {
            "shot_01": {
                "spoken_text": "...",
                "confidence": 0.92,  # optional float in [0, 1]
                "words": [{"word": "...", "start": 0.0, "end": 0.3, "probability": 0.9}, ...]
            }
        }
    """
    pol = policy or QAPolicy()
    if not expected_lines:
        return DialogueVerificationReport(
            status="PASS",
            total_lines=0,
            verified_lines=0,
            missing_line_ids=[],
            duplicate_line_ids=[],
            review_line_ids=[],
            order_valid=True,
            line_results=[],
        )

    line_results: list[LineVerificationResult] = []
    missing_ids: list[str] = []
    dup_ids: list[str] = []
    review_ids: list[str] = []
    order_valid = True
    any_unknown = False

    # Group expected lines by shot while preserving order
    by_shot: dict[str, list[DialogueLineSpec]] = {}
    for ln in sorted(expected_lines, key=lambda x: x.order_index):
        by_shot.setdefault(ln.shot_id, []).append(ln)

    for shot_id, s_lines in by_shot.items():
        asr_entry = asr_by_shot.get(shot_id)
        if asr_entry is None:
            any_unknown = True
            for ln in s_lines:
                review_ids.append(ln.line_id)
                line_results.append(
                    LineVerificationResult(
                        line_id=ln.line_id,
                        shot_id=ln.shot_id,
                        speaker_id=ln.speaker_id,
                        approved_text=ln.approved_text,
                        matched_asr_text="",
                        similarity=0.0,
                        asr_confidence=None,
                        occurrence_count=0,
                        status="REVIEW_REQUIRED",
                        detail=f"No ASR evidence available for shot '{shot_id}'.",
                    )
                )
            continue

        spoken_norm = normalize_dialogue_text(str(asr_entry.get("spoken_text") or ""))
        hay_tokens = spoken_norm.split()
        raw_conf = asr_entry.get("confidence")
        if raw_conf is None and isinstance(asr_entry.get("words"), list) and asr_entry["words"]:
            probs = [float(w["probability"]) for w in asr_entry["words"] if w.get("probability") is not None]
            raw_conf = (sum(probs) / len(probs)) if probs else None
        conf_val = float(raw_conf) if raw_conf is not None else None

        # Pre-tokenize expected lines in this shot so shorter lines contained in sibling lines are not double-counted
        shot_line_tokens = [normalize_dialogue_text(x.approved_text).split() for x in s_lines]

        last_pos = -1
        for ln in s_lines:
            needle_norm = normalize_dialogue_text(ln.approved_text)
            needle_tokens = needle_norm.split()
            matches = _find_best_window_matches(needle_tokens, hay_tokens)

            strong_matches = [m for m in matches if m[2] >= pol.min_line_similarity]
            best = matches[0] if matches else None
            best_score = max((m[2] for m in matches), default=0.0)
            best_match = max(matches, key=lambda m: m[2]) if matches else None
            matched_txt = " ".join(hay_tokens[best_match[0] : best_match[1]]) if best_match else ""

            exp_cnt = max(1, sum(_count_token_subseq(needle_tokens, lt) for lt in shot_line_tokens))
            occ_cnt = len(strong_matches)

            if occ_cnt > exp_cnt and pol.require_zero_duplicate_lines:
                dup_ids.append(ln.line_id)
                line_results.append(
                    LineVerificationResult(
                        line_id=ln.line_id,
                        shot_id=ln.shot_id,
                        speaker_id=ln.speaker_id,
                        approved_text=ln.approved_text,
                        matched_asr_text=matched_txt,
                        similarity=best_score,
                        asr_confidence=conf_val,
                        occurrence_count=occ_cnt,
                        status="FAIL_DUPLICATE",
                        detail=f"Line '{ln.line_id}' detected {occ_cnt} times (expected {exp_cnt}).",
                    )
                )
            elif best_score < pol.min_line_similarity:
                if ln.required and pol.require_zero_missing_lines:
                    missing_ids.append(ln.line_id)
                    st = "FAIL_MISSING"
                    detail = f"Required line '{ln.line_id}' missing or truncated (similarity={best_score:.2f} < {pol.min_line_similarity:.2f})."
                else:
                    review_ids.append(ln.line_id)
                    st = "REVIEW_REQUIRED"
                    detail = f"Optional line '{ln.line_id}' low similarity={best_score:.2f}."
                line_results.append(
                    LineVerificationResult(
                        line_id=ln.line_id,
                        shot_id=ln.shot_id,
                        speaker_id=ln.speaker_id,
                        approved_text=ln.approved_text,
                        matched_asr_text=matched_txt,
                        similarity=best_score,
                        asr_confidence=conf_val,
                        occurrence_count=occ_cnt,
                        status=st,
                        detail=detail,
                    )
                )
            else:
                # Ordering check within shot
                first_pos = next((m[0] for m in strong_matches if m[0] >= last_pos), strong_matches[0][0])
                if first_pos < last_pos:
                    order_valid = False
                last_pos = max(last_pos, first_pos)

                low_conf = conf_val is not None and conf_val < pol.min_asr_confidence
                borderline = best_score < pol.review_line_similarity
                if low_conf or borderline:
                    review_ids.append(ln.line_id)
                    line_results.append(
                        LineVerificationResult(
                            line_id=ln.line_id,
                            shot_id=ln.shot_id,
                            speaker_id=ln.speaker_id,
                            approved_text=ln.approved_text,
                            matched_asr_text=matched_txt,
                            similarity=best_score,
                            asr_confidence=conf_val,
                            occurrence_count=occ_cnt,
                            status="REVIEW_REQUIRED",
                            detail=(
                                f"ASR uncertain for '{ln.line_id}' "
                                f"(similarity={best_score:.2f}, confidence={conf_val}). Human review required."
                            ),
                        )
                    )
                else:
                    line_results.append(
                        LineVerificationResult(
                            line_id=ln.line_id,
                            shot_id=ln.shot_id,
                            speaker_id=ln.speaker_id,
                            approved_text=ln.approved_text,
                            matched_asr_text=matched_txt,
                            similarity=best_score,
                            asr_confidence=conf_val,
                            occurrence_count=occ_cnt,
                            status="PASS",
                            detail="Verified line match.",
                        )
                    )

    verified = sum(1 for r in line_results if r.status == "PASS")
    if missing_ids or dup_ids or not order_valid:
        status = "FAIL"
    elif any_unknown and verified == 0:
        status = "UNKNOWN"
    elif review_ids:
        status = "REVIEW_REQUIRED"
    else:
        status = "PASS"

    return DialogueVerificationReport(
        status=status,
        total_lines=len(expected_lines),
        verified_lines=verified,
        missing_line_ids=missing_ids,
        duplicate_line_ids=dup_ids,
        review_line_ids=review_ids,
        order_valid=order_valid,
        line_results=line_results,
    )


@dataclass
class PacingAuditReport:
    status: str  # PASS | REVIEW_REQUIRED | FAIL
    total_duration_sec: float
    total_speaking_sec: float
    dialogue_time_ratio: float
    effective_wpm: float
    max_silent_stretch_sec: float
    max_silent_stretch_shots: list[str] = field(default_factory=list)
    avg_dialogue_shot_slack_sec: float = 0.0
    excessive_slack_shots: list[str] = field(default_factory=list)
    ending_duplication_detected: bool = False
    issue_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def audit_pacing_and_dead_air(
    contract: ProductionContract,
    *,
    measured_audio_frames_by_line: dict[str, int] | None = None,
    end_title_card_text: str = "",
    max_silent_stretch_sec: float = 45.0,
    min_dialogue_ratio: float = 0.20,
    max_unprotected_slack_sec: float = 3.0,
    strict: bool = False,
) -> PacingAuditReport:
    """Wave 3 Dramaturgy & Pacing Floor Audit (anti dead-air & anti bloated shot slack).

    Detects:
    - `EXCESSIVE_SILENT_STRETCH`: uninterrupted dialogue-free stretches > `max_silent_stretch_sec`
      (e.g. 113s dead-air ending in `the_365_unsent_messages`).
    - `LOW_DIALOGUE_DENSITY`: spoken dialogue covering < `min_dialogue_ratio` of a dialogue film.
    - `EXCESSIVE_SHOT_SLACK`: dialogue shots leaving > `max_unprotected_slack_sec` dead tail/head
      without explicit `dramatic_pause_frames` or `action_beat_frames`.
    - `ENDING_VO_TITLE_DUPLICATION`: final spoken line repeating the exact philosophy printed on the end card.
    """
    fps_num, fps_den = contract.fps_num, contract.fps_den
    measured = measured_audio_frames_by_line or {}
    lines_by_shot: dict[str, list[DialogueLineSpec]] = {}
    for ln in contract.approved_dialogue_manifest:
        lines_by_shot.setdefault(ln.shot_id, []).append(ln)

    total_frames = sum(sh.planned_duration_frames for sh in contract.shots) or contract.target_duration_frames
    total_sec = frames_to_seconds(total_frames, fps_num, fps_den)
    total_words = sum(len(re.findall(r"[A-Za-z0-9']+", ln.approved_text or "")) for ln in contract.approved_dialogue_manifest)
    eff_wpm = (total_words / (total_sec / 60.0)) if total_sec > 0 else 0.0

    total_speak_frames = 0
    cur_silent_frames = 0
    cur_silent_shots: list[str] = []
    best_silent_frames = 0
    best_silent_shots: list[str] = []
    slack_secs: list[float] = []
    excessive_slack_shots: list[str] = []

    for sh in contract.shots:
        sh_lines = lines_by_shot.get(sh.shot_id, [])
        if not sh_lines:
            cur_silent_frames += sh.planned_duration_frames
            cur_silent_shots.append(sh.shot_id)
            if cur_silent_frames > best_silent_frames:
                best_silent_frames = cur_silent_frames
                best_silent_shots = list(cur_silent_shots)
            continue

        cur_silent_frames = 0
        cur_silent_shots = []
        sh_speak_f = 0
        for ln in sh_lines:
            est_f = estimate_line_speaking_frames(
                ln.approved_text,
                fps_num=fps_num,
                fps_den=fps_den,
                emotion=ln.emotion,
                dramatic_pause_after_frames=ln.dramatic_pause_after_frames,
                measured_audio_frames=measured.get(ln.line_id),
            )
            sh_speak_f += est_f
        total_speak_frames += min(sh.planned_duration_frames, sh_speak_f)

        protected_extra_f = max(0, int(sh.dramatic_pause_frames)) + max(0, int(sh.action_beat_frames))
        unprotected_slack_f = max(0, sh.planned_duration_frames - sh_speak_f - protected_extra_f)
        slack_s = frames_to_seconds(unprotected_slack_f, fps_num, fps_den)
        slack_secs.append(slack_s)
        if slack_s > float(max_unprotected_slack_sec):
            excessive_slack_shots.append(sh.shot_id)

    total_speak_sec = frames_to_seconds(total_speak_frames, fps_num, fps_den)
    dlg_ratio = (total_speak_sec / total_sec) if total_sec > 0 else 0.0
    max_silent_s = frames_to_seconds(best_silent_frames, fps_num, fps_den)
    avg_slack_s = (sum(slack_secs) / len(slack_secs)) if slack_secs else 0.0

    # Check ending VO vs end title card duplication ("Tell, don't show" redundancy)
    ending_dup = False
    if end_title_card_text.strip() and contract.approved_dialogue_manifest:
        last_line = sorted(contract.approved_dialogue_manifest, key=lambda l: l.order_index)[-1]
        norm_last = normalize_dialogue_text(last_line.approved_text)
        norm_card = normalize_dialogue_text(end_title_card_text)
        if norm_last and norm_card:
            tok_last = set(norm_last.split())
            tok_card = set(norm_card.split())
            overlap = len(tok_last & tok_card) / max(1, min(len(tok_last), len(tok_card)))
            seq_sim = SequenceMatcher(None, norm_last, norm_card).ratio()
            if overlap >= 0.70 or seq_sim >= 0.65:
                ending_dup = True

    issue_codes: list[str] = []
    warnings: list[str] = []
    recs: list[str] = []

    if max_silent_s > float(max_silent_stretch_sec):
        issue_codes.append("EXCESSIVE_SILENT_STRETCH")
        warnings.append(
            f"EXCESSIVE_SILENT_STRETCH: {max_silent_s:.1f}s uninterrupted dialogue-free stretch "
            f"(limit {max_silent_stretch_sec:.1f}s) across {best_silent_shots[:6]}."
        )
        recs.append("Tighten silent sequence shot durations or add audio/visual narrative beats to prevent dead-air fatigue.")

    if contract.approved_dialogue_manifest and total_sec >= 30.0 and dlg_ratio < float(min_dialogue_ratio):
        issue_codes.append("LOW_DIALOGUE_DENSITY")
        warnings.append(
            f"LOW_DIALOGUE_DENSITY: dialogue occupies only {dlg_ratio:.1%} of {total_sec:.1f}s "
            f"({eff_wpm:.1f} WPM; floor {min_dialogue_ratio:.0%})."
        )
        recs.append("Enable adaptive rhythm EDL trimming (`adaptive_rhythm_trim=True`) to eliminate dead padding.")

    if excessive_slack_shots:
        issue_codes.append("EXCESSIVE_SHOT_SLACK")
        warnings.append(
            f"EXCESSIVE_SHOT_SLACK: {len(excessive_slack_shots)} dialogue shot(s) exceed "
            f"{max_unprotected_slack_sec:.1f}s unprotected slack (avg={avg_slack_s:.2f}s): {excessive_slack_shots[:8]}."
        )
        recs.append("Trim non-speech TECHNICAL_PADDING on dialogue shots or mark intentional pauses as DRAMATIC_PAUSE.")

    if ending_dup:
        issue_codes.append("ENDING_VO_TITLE_DUPLICATION")
        warnings.append(
            "ENDING_VO_TITLE_DUPLICATION: final dialogue/VO line heavily repeats end_title_card_text ('Tell, don't show')."
        )
        recs.append("Keep either the closing VO OR the end title card — avoid stating the exact same moral twice.")

    status = ("FAIL" if strict else "REVIEW_REQUIRED") if issue_codes else "PASS"
    return PacingAuditReport(
        status=status,
        total_duration_sec=round(total_sec, 2),
        total_speaking_sec=round(total_speak_sec, 2),
        dialogue_time_ratio=round(dlg_ratio, 4),
        effective_wpm=round(eff_wpm, 2),
        max_silent_stretch_sec=round(max_silent_s, 2),
        max_silent_stretch_shots=best_silent_shots,
        avg_dialogue_shot_slack_sec=round(avg_slack_s, 2),
        excessive_slack_shots=excessive_slack_shots,
        ending_duplication_detected=ending_dup,
        issue_codes=issue_codes,
        warnings=warnings,
        recommendations=recs,
    )


# ---------------------------------------------------------------------------
# Wave 5 — Lever 1: Dramaturgy, Anti-Spoiler Twist & Subtext Audit
# ---------------------------------------------------------------------------

_EARLY_TWIST_LEAK_RE = re.compile(
    r"\b("
    r"(?:i|we)\s+(?:secretly\s+)?(?:bought|acquired)\s+(?:the\s+)?(?:brand|company|restaurant|hotel|chain|holdings|[A-Z][a-z]+\s+Holdings)|"
    r"i\s+(?:secretly\s+)?(?:bought|acquired)\s+\w+|"
    r"i\s+(?:secretly\s+)?own\s+(?:this|the)\s+(?:brand|company|restaurant|hotel|building|place)|"
    r"test\s+their\s+character|"
    r"undercover\s+(?:audit|test|boss|owner|billionaire|chairman)|"
    r"secret(?:ly)?\s+(?:the\s+)?(?:owner|chairman|ceo|billionaire|heir|heiress)|"
    r"they\s+don't\s+know\s+(?:who\s+i\s+am|i\s+own|we\s+bought)|"
    r"(?:tôi|ta|chúng\s+tôi|mình)\s+(?:đã\s+)?(?:âm\s+thầm|bí\s+mật)\s+(?:mua\s+lại|thâu\s+tóm|sở\s+hữu)|"
    r"tôi\s+đã\s+âm\s+thầm\s+mua\s+lại|"
    r"(?:chủ\s+tịch|ông\s+chủ|bà\s+chủ|chủ\s+sở\s+hữu|tổng\s+giám\s+đốc|tỷ\s+phú)\s+(?:thật\s+sự|thực\s+sự|ẩn\s+danh|bí\s+mật)|"
    r"kiểm\s+tra\s+(?:nhân\s+cách|lòng\s+người|thái\s+độ|đạo\s+đức)|"
    r"vi\s+hành\s+(?:kiểm\s+tra|khảo\s+sát)|"
    r"họ\s+không\s+(?:hề\s+)?biết\s+(?:tôi\s+là\s+ai|tôi\s+đã\s+mua|tôi\s+sở\s+hữu)"
    r")\b",
    flags=re.IGNORECASE,
)

_MORALIZING_VO_RE = re.compile(
    r"\b("
    r"you\s+never\s+know\s+a\s+(?:man|person|woman)'?s\s+worth|"
    r"true\s+character\s+is\s+measured|"
    r"(?:real\s+)?(?:respect|dignity|loyalty|character)\s+(?:can(?:'t|not)|never)\s+be\s+bought|"
    r"(?:he|she|they)\s+thought\s+(?:he|she|they)\s+(?:was|were)\s+protecting|"
    r"(?:he|she)\s+just\s+lost\s+(?:his|her)\s+empire|"
    r"that(?:'s|\s+is)\s+the\s+cost\s+of|"
    r"in\s+the\s+end,?\s+(?:respect|kindness|money|character)|"
    r"the\s+truth\s+is,?\s+(?:money|wealth|respect|power)|"
    r"giá\s+trị\s+(?:thật\s+sự\s+)?của\s+một\s+con\s+người|"
    r"nhân\s+cách\s+(?:thật\s+sự\s+)?được\s+đo\s+bằng|"
    r"(?:sự\s+tôn\s+trọng|nhân\s+cách|phẩm\s+giá|lòng\s+trung\s+thành)\s+(?:không\s+thể|chẳng\s+thể|không\s+bao\s+giờ)\s+mua(?:\s+được)?|"
    r"đó\s+(?:chính\s+)?là\s+cái\s+giá\s+của|"
    r"suy\s+cho\s+cùng,?\s+(?:sự\s+tôn\s+trọng|đồng\s+tiền|nhân\s+cách)|"
    r"sự\s+thật\s+là,?\s+(?:tiền\s+bạc|đồng\s+tiền|sự\s+tôn\s+trọng|quyền\s+lực)"
    r")\b",
    flags=re.IGNORECASE,
)

_VILLAIN_CLICHE_RE = re.compile(
    r"\b("
    r"couldn't\s+afford\s+(?:this|that)\s+\w+\s+with\s+(?:six|three|a)\s+months?\s+of\s+your\s+(?:tips|salary|pay)|"
    r"do\s+you\s+(?:even\s+|have\s+any\s+idea\s+)?(?:know\s+)?who\s+i\s+am|"
    r"buy\s+this\s+(?:whole|entire)\s+(?:restaurant|hotel|place|building)|"
    r"remember\s+your\s+place|"
    r"know\s+your\s+place|"
    r"you(?:'ll|\s+will)\s+never\s+work\s+in\s+this\s+(?:city|town)\s+again|"
    r"(?:mày|cô|anh|ngươi)\s+có\s+biết\s+(?:tao|tôi|ta)\s+là\s+ai\s+không|"
    r"biết\s+thân\s+biết\s+phận|"
    r"nhớ\s+lấy\s+thân\s+phận\s+của\s+(?:mày|mình|cô|anh)|"
    r"cả\s+(?:năm|đời|tháng)\s+lương\s+(?:của\s+(?:mày|cô|anh)\s+)?cũng\s+không\s+đền\s+nổi|"
    r"mua\s+đứt\s+cả\s+cái\s+(?:nhà\s+hàng|khách\s+sạn|chỗ)\s+này|"
    r"không\s+bao\s+giờ\s+kiếm\s+được\s+việc\s+ở\s+cái\s+thành\s+phố\s+này"
    r")\b",
    flags=re.IGNORECASE,
)


@dataclass
class DramaturgyAuditReport:
    """Pre-production artistic & subtext audit catching spoiler leaks, preachy V.O., clichés & metronomic pacing."""

    status: str  # PASS | REVIEW_REQUIRED | FAIL
    early_twist_leaks: list[dict[str, Any]] = field(default_factory=list)
    moralizing_vo_lines: list[dict[str, Any]] = field(default_factory=list)
    villain_cliches: list[dict[str, Any]] = field(default_factory=list)
    vo_line_count: int = 0
    total_dialogue_lines: int = 0
    vo_line_ratio: float = 0.0
    shot_duration_cv: float = 0.0
    metronomic_band_ratio: float = 0.0
    fast_tension_cut_count: int = 0
    issue_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def audit_dramaturgy_and_subtext(
    contract: ProductionContract,
    *,
    early_act_ratio: float = 0.35,
    max_vo_line_ratio: float = 0.15,
    metronomic_band_sec: tuple[float, float] = (4.5, 7.5),
    max_metronomic_band_ratio: float = 0.75,
    min_duration_cv: float = 0.22,
    fast_cut_threshold_sec: float = 3.2,
    strict: bool = False,
) -> DramaturgyAuditReport:
    """Wave 5 Lever 1 + Lever 2 Pre-Production Script & Rhythm Critique.

    Detects the 4 structural flaws that make AI short films feel formulaic rather than prestige cinema:
    1. `EARLY_TWIST_EXPOSITION_LEAK`: revealing the secret identity/ownership/audit twist in Act 1.
    2. `MORALIZING_VO_OVEREXPLANATION`: preachy bookend V.O. explaining the theme instead of showing it.
    3. `ON_THE_NOSE_VILLAIN_CLICHE`: soap-opera cartoon villain phrasing instead of restrained subtext.
    4. `METRONOMIC_SHOT_DURATION`: turn-taking ~5-7s uniform shot lengths with zero fast tension cuts.
    """
    fps_num = contract.fps_num
    fps_den = contract.fps_den

    shot_start_frame: dict[str, int] = {}
    shot_dur_secs: list[float] = []
    cursor = 0
    for sh in contract.shots:
        shot_start_frame[sh.shot_id] = cursor
        dur_s = frames_to_seconds(sh.planned_duration_frames, fps_num, fps_den)
        shot_dur_secs.append(dur_s)
        cursor += int(sh.planned_duration_frames)
    total_frames = max(1, cursor)

    early_leaks: list[dict[str, Any]] = []
    moral_vo: list[dict[str, Any]] = []
    cliches: list[dict[str, Any]] = []
    vo_count = 0

    for ln in contract.approved_dialogue_manifest:
        txt = str(ln.approved_text or "").strip()
        pos_ratio = shot_start_frame.get(ln.shot_id, 0) / float(total_frames)
        is_vo = bool(re.search(r"(?:_VO|_NARRATOR|_NAR)$", str(ln.speaker_id or ""), re.IGNORECASE))
        if is_vo:
            vo_count += 1

        if pos_ratio <= float(early_act_ratio):
            m_leak = _EARLY_TWIST_LEAK_RE.search(txt)
            if m_leak:
                early_leaks.append(
                    {
                        "line_id": ln.line_id,
                        "shot_id": ln.shot_id,
                        "speaker_id": ln.speaker_id,
                        "timeline_ratio": round(pos_ratio, 3),
                        "matched": m_leak.group(0),
                        "text": txt,
                    }
                )

        if is_vo:
            m_vo = _MORALIZING_VO_RE.search(txt)
            if m_vo:
                moral_vo.append(
                    {
                        "line_id": ln.line_id,
                        "shot_id": ln.shot_id,
                        "speaker_id": ln.speaker_id,
                        "matched": m_vo.group(0),
                        "text": txt,
                    }
                )

        m_cliche = _VILLAIN_CLICHE_RE.search(txt)
        if m_cliche:
            cliches.append(
                {
                    "line_id": ln.line_id,
                    "shot_id": ln.shot_id,
                    "speaker_id": ln.speaker_id,
                    "matched": m_cliche.group(0),
                    "text": txt,
                }
            )

    total_lines = len(contract.approved_dialogue_manifest)
    vo_ratio = (vo_count / float(total_lines)) if total_lines > 0 else 0.0

    # Metronomic shot-duration rhythm check (only meaningful for multi-shot films >= 8 shots)
    lo_b, hi_b = float(metronomic_band_sec[0]), float(metronomic_band_sec[1])
    in_band = sum(1 for d in shot_dur_secs if lo_b <= d <= hi_b)
    band_ratio = (in_band / float(len(shot_dur_secs))) if shot_dur_secs else 0.0
    fast_cuts = sum(1 for d in shot_dur_secs if d <= float(fast_cut_threshold_sec))
    if len(shot_dur_secs) >= 2:
        mean_d = sum(shot_dur_secs) / float(len(shot_dur_secs))
        var_d = sum((d - mean_d) ** 2 for d in shot_dur_secs) / float(len(shot_dur_secs))
        dur_cv = (var_d ** 0.5) / max(mean_d, 1e-6)
    else:
        dur_cv = 0.0

    issue_codes: list[str] = []
    warnings: list[str] = []
    recs: list[str] = []

    if early_leaks:
        issue_codes.append("EARLY_TWIST_EXPOSITION_LEAK")
        warnings.append(
            f"EARLY_TWIST_EXPOSITION_LEAK: {len(early_leaks)} Act-1 line(s) spoil the identity/buyout twist "
            f"(e.g. {early_leaks[0]['shot_id']}: '{early_leaks[0]['matched']}')."
        )
        recs.append("Hide the secret identity/buyout twist until Act 3; use quiet visual clues in Act 1 instead of exposition.")

    if moral_vo or (total_lines >= 6 and vo_ratio > float(max_vo_line_ratio)):
        issue_codes.append("MORALIZING_VO_OVEREXPLANATION")
        detail = (
            f"matched preachy V.O. aphorism(s) {[x['shot_id'] for x in moral_vo]}"
            if moral_vo
            else f"VO ratio {vo_ratio:.0%} > {max_vo_line_ratio:.0%}"
        )
        warnings.append(f"MORALIZING_VO_OVEREXPLANATION: {detail} — violates 'Show, Don't Tell'.")
        recs.append("Cut explanatory opening/closing moral V.O.; let final visual stillness and character action carry the theme.")

    if cliches:
        issue_codes.append("ON_THE_NOSE_VILLAIN_CLICHE")
        warnings.append(
            f"ON_THE_NOSE_VILLAIN_CLICHE: {len(cliches)} soap-opera villain line(s) detected "
            f"(e.g. {cliches[0]['shot_id']}: '{cliches[0]['matched']}')."
        )
        recs.append("Rewrite antagonist lines with cold corporate restraint and subtext rather than melodramatic bragging.")

    if len(shot_dur_secs) >= 8 and band_ratio >= float(max_metronomic_band_ratio) and dur_cv < float(min_duration_cv) and fast_cuts == 0:
        issue_codes.append("METRONOMIC_SHOT_DURATION")
        warnings.append(
            f"METRONOMIC_SHOT_DURATION: {band_ratio:.0%} of shots sit in [{lo_b:.1f}s, {hi_b:.1f}s] "
            f"(CV={dur_cv:.2f} < {min_duration_cv:.2f}, fast_cuts<={fast_cut_threshold_sec:.1f}s: 0) — feels like turn-taking clips."
        )
        recs.append("Vary shot durations dynamically: tighten confrontation/reaction cuts to 1.8-3.0s and anchor with J/L-cut overlaps.")

    status = ("FAIL" if strict else "REVIEW_REQUIRED") if issue_codes else "PASS"
    return DramaturgyAuditReport(
        status=status,
        early_twist_leaks=early_leaks,
        moralizing_vo_lines=moral_vo,
        villain_cliches=cliches,
        vo_line_count=vo_count,
        total_dialogue_lines=total_lines,
        vo_line_ratio=round(vo_ratio, 4),
        shot_duration_cv=round(dur_cv, 4),
        metronomic_band_ratio=round(band_ratio, 4),
        fast_tension_cut_count=fast_cuts,
        issue_codes=issue_codes,
        warnings=warnings,
        recommendations=recs,
    )

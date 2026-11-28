# Before vs. After Muse AI Video Prompts — THE LAST WEDDING GIFT

Demonstrates the upgrade from flat legacy single-line prompts (no camera geometry, no speaker lip-sync isolation, no off-screen exclusion, no spatial continuity) to structured 13-section operational Muse prompts.

## Shot `SC01_SH001` — `slow_push_in` (SCENE 1 — THE SECRET)

- **Legacy Word Count:** 34 words | **Operational 13-Section Word Count:** 439 words
- **Visible Character Refs Only:** `['VANESSA']` | **Explicitly Excluded Off-Screen Refs:** `['ETHAN', 'DANIEL', 'SARAH', 'MARGARET']`

### BEFORE (Legacy Flat Prompt)
```text
medium close-up, slow push-in. Vanessa stands before the gilded bridal suite mirror in her white lace wedding gown, holding a smartphone to her ear, smiling smugly at her reflection as she touches her veil.
```

### AFTER (Operational 13-Section Muse Prompt)
```text
[1_SCENE_CONTEXT] Scene SC01 (SCENE 1 — THE SECRET). Sunlit luxury hotel bridal suite with a tall ornate gilded vanity mirror, ivory silk drapes, fresh white rose bouquets, champagne flutes on a marble table, and a heavy mahogany door slightly ajar opening onto a quiet marble-floored corridor. Lighting key: bright_morning_window_key_left. Background landmark: gilded bridal vanity mirror and ajar mahogany suite door.
[2_CHARACTER_REFERENCE_SPEC] ONLY include these visible characters on screen: VANESSA: 28-year-old Caucasian woman, striking glamorous features, long dark brunette wavy hair styled half-up, arched brows, calculating hazel eyes, subtle bridal makeup. DO NOT render or reference off-screen characters: ETHAN, DANIEL, SARAH, MARGARET.
[3_COSTUME_AND_PROP_CONTINUITY] Costumes locked: VANESSA wears Ivory strapless fitted lace designer wedding gown, sheer cathedral bridal veil, diamond stud earrings, solitaire diamond engagement ring on left ring finger. No unscripted prop changes.
[4_ACTIVE_SPEAKER] Active Speaker: VANESSA (ONLY character permitted to speak and move lips on camera). Natural lip synchronization strictly tied to VANESSA's dialogue line(s) ['DL001_1'].
[5_SILENT_CHARACTER_BEHAVIOR] No silent secondary faces visible in frame (optimal single-face speaker isolation).
[6_COMPOSITION_AND_SHOT_SIZE] Shot Size: medium close up. Camera Level: eye level. Start Framing: medium_close_up. End Framing: close_up. 180-degree Axis Side: left_of_axis. Subject Eyeline: camera_right. Screen Direction: stationary.
[7_CAMERA_MOVEMENT_GEOMETRY] Slow Push-In: Camera glides physically forward along a smooth straight track toward VANESSA at a slow, controlled, constant velocity over 7.1s, tightening seamlessly from medium_close_up to close_up. Background walls gently expand outward with natural lens parallax; horizon stays perfectly level.
[8_LENS_AND_FOCUS_BEHAVIOR] Optical Lens Feel: 50mm_natural, Depth of Field: shallow, Primary Focus Target: VANESSA. Lens Behavior: Fixed 50mm–85mm cinema prime; gentle focus tracking on subject eyes..
[9_ACTING_AND_EMOTIONAL_DIRECTION] Emotion: suspicion (intensity 0.55/1.00). Style: prestige_drama. Performance: Vanessa stands before the gilded bridal suite mirror in her white lace wedding gown, holding a smartphone to her ear, smiling smugly at her reflection as she touches her veil. Directorial Rationale: Opening slow push-in toward Vanessa's mirror reflection establishes calculated greed..
[10_EXACT_DIALOGUE] Exact Dialogue (VANESSA): "Tomorrow, I'll be Mrs. Carter. And after that, everything Ethan owns will slowly become mine. The mansion, the company, every single dollar." (deliver complete line cleanly without rushing or trailing gibberish).
[11_AUDIO_GENERATION_POLICY] Audio Mode: single_speaker_dialogue. Source: DL001_1. Ambience: quiet_interior_room_tone. Music Cue: restrained_dramatic_underscore. Sound Bridge: none.
[12_NEGATIVE_CONSTRAINTS] Negative Constraints: no simultaneous lip movement by silent characters, no unprompted extra people or background face hallucinations, no warped facial anatomy or melting hands, no unintended 180-degree camera axis flip, no sudden digital zoom jumps or erratic handheld jitter, no on-screen text, watermarks, subtitles, or UI overlays, no costume or lighting discontinuity.
[13_DURATION_AND_CONTINUITY] Target Duration: 7.08s (170 frames @ 24fps). Continuity Match Previous: False. Previous End Framing: scene_start. Transition In: cut; Transition Out: cut. Provider Target: muse_video_default (Fallback: locked_off_static).
```

## Shot `SC01_SH002` — `rack_focus` (SCENE 1 — THE SECRET)

- **Legacy Word Count:** 31 words | **Operational 13-Section Word Count:** 467 words
- **Visible Character Refs Only:** `['VANESSA']` | **Explicitly Excluded Off-Screen Refs:** `['ETHAN', 'DANIEL', 'SARAH', 'MARGARET']`

### BEFORE (Legacy Flat Prompt)
```text
close-up, subtle rack focus. Close on Vanessa's confident smirk in the mirror as Daniel's voice comes clearly from her phone on speaker; she scoffs playfully and flips a lock of hair.
```

### AFTER (Operational 13-Section Muse Prompt)
```text
[1_SCENE_CONTEXT] Scene SC01 (SCENE 1 — THE SECRET). Sunlit luxury hotel bridal suite with a tall ornate gilded vanity mirror, ivory silk drapes, fresh white rose bouquets, champagne flutes on a marble table, and a heavy mahogany door slightly ajar opening onto a quiet marble-floored corridor. Lighting key: bright_morning_window_key_left. Background landmark: gilded bridal vanity mirror and ajar mahogany suite door.
[2_CHARACTER_REFERENCE_SPEC] ONLY include these visible characters on screen: VANESSA: 28-year-old Caucasian woman, striking glamorous features, long dark brunette wavy hair styled half-up, arched brows, calculating hazel eyes, subtle bridal makeup. DO NOT render or reference off-screen characters: ETHAN, DANIEL, SARAH, MARGARET.
[3_COSTUME_AND_PROP_CONTINUITY] Costumes locked: VANESSA wears Ivory strapless fitted lace designer wedding gown, sheer cathedral bridal veil, diamond stud earrings, solitaire diamond engagement ring on left ring finger. No unscripted prop changes.
[4_ACTIVE_SPEAKER] Active Speaker: VANESSA (ONLY character permitted to speak and move lips on camera). Natural lip synchronization strictly tied to VANESSA's dialogue line(s) ['DL002_1', 'DL002_2'].
[5_SILENT_CHARACTER_BEHAVIOR] No silent secondary faces visible in frame (optimal single-face speaker isolation).
[6_COMPOSITION_AND_SHOT_SIZE] Shot Size: close up. Camera Level: eye level. Start Framing: close_up. End Framing: close_up. 180-degree Axis Side: left_of_axis. Subject Eyeline: camera_right. Screen Direction: stationary.
[7_CAMERA_MOVEMENT_GEOMETRY] Rack Focus (Lens Focus Operation — Tripod Locked): Camera body remains 100% locked off and stationary. Only the optical focus plane shifts smoothly over 9.4s from smartphone speaker in foreground (crisp sharp) to VANESSA (crisp sharp), smoothly blurring the initial plane into creamy shallow-depth-of-field bokeh.
[8_LENS_AND_FOCUS_BEHAVIOR] Optical Lens Feel: 50mm_natural, Depth of Field: shallow, Primary Focus Target: VANESSA. Lens Behavior: 85mm f/2.0 shallow DOF lens; camera body remains LOCKED OFF while optical focus ring pulls smoothly.. Focus pulls cleanly from 'smartphone speaker in foreground' to 'VANESSA'.
[9_ACTING_AND_EMOTIONAL_DIRECTION] Emotion: suspicion (intensity 0.55/1.00). Style: prestige_drama. Performance: Close on Vanessa's confident smirk in the mirror as Daniel's voice comes clearly from her phone on speaker; she scoffs playfully and flips a lock of hair. Directorial Rationale: Rack focus from phone to Vanessa's smirk ties Daniel's offscreen voice to her deceit..
[10_EXACT_DIALOGUE] Exact Dialogue (VANESSA): "Please. That man trusts me more than he trusts himself. I've spent two years making sure of that." (deliver complete line cleanly without rushing or trailing gibberish).
[11_AUDIO_GENERATION_POLICY] Audio Mode: single_speaker_dialogue. Source: DL002_1. Ambience: quiet_interior_room_tone. Music Cue: restrained_dramatic_underscore. Sound Bridge: none.
[12_NEGATIVE_CONSTRAINTS] Negative Constraints: no simultaneous lip movement by silent characters, no unprompted extra people or background face hallucinations, no warped facial anatomy or melting hands, no unintended 180-degree camera axis flip, no sudden digital zoom jumps or erratic handheld jitter, no on-screen text, watermarks, subtitles, or UI overlays, no costume or lighting discontinuity, no physical camera translation or digital zoom during rack focus.
[13_DURATION_AND_CONTINUITY] Target Duration: 9.38s (225 frames @ 24fps). Continuity Match Previous: True. Previous End Framing: close_up. Transition In: cut; Transition Out: cut. Provider Target: muse_video_default (Fallback: locked_off_static).
```

## Shot `SC01_SH005` — `slow_push_in` (SCENE 1 — THE SECRET)

- **Legacy Word Count:** 36 words | **Operational 13-Section Word Count:** 435 words
- **Visible Character Refs Only:** `['ETHAN']` | **Explicitly Excluded Off-Screen Refs:** `['VANESSA', 'DANIEL', 'SARAH', 'MARGARET']`

### BEFORE (Legacy Flat Prompt)
```text
close-up, slow push-in. In the quiet marble hallway outside the bridal suite, Ethan's expression turns stone-cold; he silently pockets the velvet jewelry box, raises his smartphone to his ear, and speaks in a low razor-sharp whisper.
```

### AFTER (Operational 13-Section Muse Prompt)
```text
[1_SCENE_CONTEXT] Scene SC01 (SCENE 1 — THE SECRET). Sunlit luxury hotel bridal suite with a tall ornate gilded vanity mirror, ivory silk drapes, fresh white rose bouquets, champagne flutes on a marble table, and a heavy mahogany door slightly ajar opening onto a quiet marble-floored corridor. Lighting key: bright_morning_window_key_left. Background landmark: gilded bridal vanity mirror and ajar mahogany suite door.
[2_CHARACTER_REFERENCE_SPEC] ONLY include these visible characters on screen: ETHAN: 33-year-old Caucasian man, handsome defined jawline, neatly styled dark brown hair, light trimmed stubble, calm piercing dark-blue eyes. DO NOT render or reference off-screen characters: VANESSA, DANIEL, SARAH, MARGARET.
[3_COSTUME_AND_PROP_CONTINUITY] Costumes locked: ETHAN wears Bespoke tailored black wedding tuxedo, crisp white dress shirt, black silk bow tie, white rose boutonniere on left lapel. Props in continuity: Heirloom Velvet Jewelry Box & Grandmother's Necklace.
[4_ACTIVE_SPEAKER] Active Speaker: ETHAN (ONLY character permitted to speak and move lips on camera). Natural lip synchronization strictly tied to ETHAN's dialogue line(s) ['DL005_1'].
[5_SILENT_CHARACTER_BEHAVIOR] No silent secondary faces visible in frame (optimal single-face speaker isolation).
[6_COMPOSITION_AND_SHOT_SIZE] Shot Size: close up. Camera Level: eye level. Start Framing: close_up. End Framing: extreme_close_up. 180-degree Axis Side: left_of_axis. Subject Eyeline: camera_left. Screen Direction: stationary.
[7_CAMERA_MOVEMENT_GEOMETRY] Slow Push-In: Camera glides physically forward along a smooth straight track toward ETHAN at a slow, controlled, constant velocity over 5.1s, tightening seamlessly from close_up to extreme_close_up. Background walls gently expand outward with natural lens parallax; horizon stays perfectly level.
[8_LENS_AND_FOCUS_BEHAVIOR] Optical Lens Feel: 85mm_portrait, Depth of Field: very_shallow, Primary Focus Target: ETHAN. Lens Behavior: Fixed 50mm–85mm cinema prime; gentle focus tracking on subject eyes..
[9_ACTING_AND_EMOTIONAL_DIRECTION] Emotion: discovery_betrayal (intensity 0.72/1.00). Style: prestige_drama. Performance: In the quiet marble hallway outside the bridal suite, Ethan's expression turns stone-cold; he silently pockets the velvet jewelry box, raises his smartphone to his ear, and speaks in a low razor-sharp whisper. Directorial Rationale: Quiet, devastating push-in on Ethan outside the ajar door as betrayal lands..
[10_EXACT_DIALOGUE] Exact Dialogue (ETHAN): "Sarah, bring the documents to the chapel. All of them. And don't tell anyone." (deliver complete line cleanly without rushing or trailing gibberish).
[11_AUDIO_GENERATION_POLICY] Audio Mode: single_speaker_dialogue. Source: DL005_1. Ambience: quiet_interior_room_tone. Music Cue: restrained_dramatic_underscore. Sound Bridge: l_cut_out.
[12_NEGATIVE_CONSTRAINTS] Negative Constraints: no simultaneous lip movement by silent characters, no unprompted extra people or background face hallucinations, no warped facial anatomy or melting hands, no unintended 180-degree camera axis flip, no sudden digital zoom jumps or erratic handheld jitter, no on-screen text, watermarks, subtitles, or UI overlays, no costume or lighting discontinuity.
[13_DURATION_AND_CONTINUITY] Target Duration: 5.08s (122 frames @ 24fps). Continuity Match Previous: True. Previous End Framing: close_up. Transition In: cut; Transition Out: l_cut. Provider Target: muse_video_default (Fallback: locked_off_static).
```

## Shot `SC02_SH012` — `slow_push_in` (SCENE 2 — THE SURPRISE)

- **Legacy Word Count:** 29 words | **Operational 13-Section Word Count:** 455 words
- **Visible Character Refs Only:** `['VANESSA']` | **Explicitly Excluded Off-Screen Refs:** `['ETHAN', 'DANIEL', 'SARAH', 'MARGARET']`

### BEFORE (Legacy Flat Prompt)
```text
medium shot, subtle rack focus. Vanessa snatches the silver pen from Sarah, furiously signs the page inside the folder, and shoves the folder back; Ethan turns calmly to Sarah.
```

### AFTER (Operational 13-Section Muse Prompt)
```text
[1_SCENE_CONTEXT] Scene SC02 (SCENE 2 — THE SURPRISE). Upscale wedding chapel with soaring cream stone arches, warm golden sunlight beams through tall arched windows, lush white-rose and greenery floral altar arch, polished wooden pews seated with formally dressed wedding guests, white runner down the center aisle. Lighting key: warm_golden_chapel_key_right. Background landmark: white-rose floral altar arch and tall sunlit stone chapel windows.
[2_CHARACTER_REFERENCE_SPEC] ONLY include these visible characters on screen: VANESSA: 28-year-old Caucasian woman, striking glamorous features, long dark brunette wavy hair styled half-up, arched brows, calculating hazel eyes, subtle bridal makeup. DO NOT render or reference off-screen characters: ETHAN, DANIEL, SARAH, MARGARET.
[3_COSTUME_AND_PROP_CONTINUITY] Costumes locked: VANESSA wears Ivory strapless fitted lace designer wedding gown, sheer cathedral bridal veil, diamond stud earrings, solitaire diamond engagement ring on left ring finger. Props in continuity: Prenuptial Legal Folder & Silver Pen.
[4_ACTIVE_SPEAKER] Active Speaker: VANESSA (ONLY character permitted to speak and move lips on camera). Natural lip synchronization strictly tied to VANESSA's dialogue line(s) ['DL012_1', 'DL012_2'].
[5_SILENT_CHARACTER_BEHAVIOR] No silent secondary faces visible in frame (optimal single-face speaker isolation).
[6_COMPOSITION_AND_SHOT_SIZE] Shot Size: medium close up. Camera Level: slightly low. Start Framing: medium_close_up. End Framing: close_up. 180-degree Axis Side: left_of_axis. Subject Eyeline: camera_right. Screen Direction: stationary.
[7_CAMERA_MOVEMENT_GEOMETRY] Slow Push-In: Camera glides physically forward along a smooth straight track toward VANESSA at a slow, controlled, constant velocity over 9.9s, tightening seamlessly from medium_close_up to close_up. Background walls gently expand outward with natural lens parallax; horizon stays perfectly level.
[8_LENS_AND_FOCUS_BEHAVIOR] Optical Lens Feel: 50mm_natural, Depth of Field: shallow, Primary Focus Target: VANESSA. Lens Behavior: Fixed 50mm–85mm cinema prime; gentle focus tracking on subject eyes..
[9_ACTING_AND_EMOTIONAL_DIRECTION] Emotion: rising_tension (intensity 0.68/1.00). Style: prestige_drama. Performance: Vanessa snatches the silver pen from Sarah, furiously signs the page inside the folder, and shoves the folder back; Ethan turns calmly to Sarah. Directorial Rationale: Subtle low-angle push-in marks the power shift as Ethan introduces Sarah and the prenup..
[10_EXACT_DIALOGUE] Exact Dialogue (VANESSA): "Fine! If this is what it takes to prove I love you, I'll sign it! There! Are you happy now? Can we finally get married? Almost. Sarah, would you read the final section?" (deliver complete line cleanly without rushing or trailing gibberish).
[11_AUDIO_GENERATION_POLICY] Audio Mode: single_speaker_dialogue. Source: DL012_1. Ambience: quiet_interior_room_tone. Music Cue: restrained_dramatic_underscore. Sound Bridge: none.
[12_NEGATIVE_CONSTRAINTS] Negative Constraints: no simultaneous lip movement by silent characters, no unprompted extra people or background face hallucinations, no warped facial anatomy or melting hands, no unintended 180-degree camera axis flip, no sudden digital zoom jumps or erratic handheld jitter, no on-screen text, watermarks, subtitles, or UI overlays, no costume or lighting discontinuity.
[13_DURATION_AND_CONTINUITY] Target Duration: 9.88s (237 frames @ 24fps). Continuity Match Previous: True. Previous End Framing: close_up. Transition In: cut; Transition Out: cut. Provider Target: muse_video_default (Fallback: locked_off_static).
```

## Shot `SC03_SH021` — `slow_push_in` (SCENE 3 — THE BETRAYAL)

- **Legacy Word Count:** 30 words | **Operational 13-Section Word Count:** 433 words
- **Visible Character Refs Only:** `['VANESSA']` | **Explicitly Excluded Off-Screen Refs:** `['ETHAN', 'DANIEL', 'SARAH', 'MARGARET']`

### BEFORE (Legacy Flat Prompt)
```text
medium wide shot, slow pull-back. Vanessa blurts out the truth at Daniel and immediately covers her mouth in horror as the entire wedding chapel falls dead silent; Ethan nods calmly.
```

### AFTER (Operational 13-Section Muse Prompt)
```text
[1_SCENE_CONTEXT] Scene SC03 (SCENE 3 — THE BETRAYAL). Upscale wedding chapel with soaring cream stone arches, warm golden sunlight beams through tall arched windows, lush white-rose and greenery floral altar arch, polished wooden pews seated with formally dressed wedding guests, white runner down the center aisle. Lighting key: warm_golden_chapel_key_right. Background landmark: white-rose floral altar arch and wooden pews with seated wedding guests.
[2_CHARACTER_REFERENCE_SPEC] ONLY include these visible characters on screen: VANESSA: 28-year-old Caucasian woman, striking glamorous features, long dark brunette wavy hair styled half-up, arched brows, calculating hazel eyes, subtle bridal makeup. DO NOT render or reference off-screen characters: ETHAN, DANIEL, SARAH, MARGARET.
[3_COSTUME_AND_PROP_CONTINUITY] Costumes locked: VANESSA wears Ivory strapless fitted lace designer wedding gown, sheer cathedral bridal veil, diamond stud earrings, solitaire diamond engagement ring on left ring finger. No unscripted prop changes.
[4_ACTIVE_SPEAKER] Active Speaker: VANESSA (ONLY character permitted to speak and move lips on camera). Natural lip synchronization strictly tied to VANESSA's dialogue line(s) ['DL021_1', 'DL021_2'].
[5_SILENT_CHARACTER_BEHAVIOR] No silent secondary faces visible in frame (optimal single-face speaker isolation).
[6_COMPOSITION_AND_SHOT_SIZE] Shot Size: close up. Camera Level: eye level. Start Framing: close_up. End Framing: extreme_close_up. 180-degree Axis Side: left_of_axis. Subject Eyeline: camera_right. Screen Direction: stationary.
[7_CAMERA_MOVEMENT_GEOMETRY] Slow Push-In: Camera glides physically forward along a smooth straight track toward VANESSA at a slow, controlled, constant velocity over 6.1s, tightening seamlessly from close_up to extreme_close_up. Background walls gently expand outward with natural lens parallax; horizon stays perfectly level.
[8_LENS_AND_FOCUS_BEHAVIOR] Optical Lens Feel: 50mm_natural, Depth of Field: shallow, Primary Focus Target: VANESSA. Lens Behavior: Fixed 50mm–85mm cinema prime; gentle focus tracking on subject eyes..
[9_ACTING_AND_EMOTIONAL_DIRECTION] Emotion: confrontation (intensity 0.80/1.00). Style: prestige_drama. Performance: Vanessa blurts out the truth at Daniel and immediately covers her mouth in horror as the entire wedding chapel falls dead silent; Ethan nods calmly. Directorial Rationale: Restrained tight close-up on the betrayal climax without sacrificing lip-sync clarity..
[10_EXACT_DIALOGUE] Exact Dialogue (VANESSA): "Because you promised me we would be together! Thank you, both of you. I think everyone understands now." (deliver complete line cleanly without rushing or trailing gibberish).
[11_AUDIO_GENERATION_POLICY] Audio Mode: single_speaker_dialogue. Source: DL021_1. Ambience: quiet_interior_room_tone. Music Cue: restrained_dramatic_underscore. Sound Bridge: none.
[12_NEGATIVE_CONSTRAINTS] Negative Constraints: no simultaneous lip movement by silent characters, no unprompted extra people or background face hallucinations, no warped facial anatomy or melting hands, no unintended 180-degree camera axis flip, no sudden digital zoom jumps or erratic handheld jitter, no on-screen text, watermarks, subtitles, or UI overlays, no costume or lighting discontinuity.
[13_DURATION_AND_CONTINUITY] Target Duration: 6.08s (146 frames @ 24fps). Continuity Match Previous: True. Previous End Framing: medium_close_up. Transition In: cut; Transition Out: cut. Provider Target: muse_video_default (Fallback: locked_off_static).
```

## Shot `SC04_SH031` — `dolly_out` (SCENE 4 — THE REAL GIFT)

- **Legacy Word Count:** 45 words | **Operational 13-Section Word Count:** 431 words
- **Visible Character Refs Only:** `['ETHAN']` | **Explicitly Excluded Off-Screen Refs:** `['VANESSA', 'DANIEL', 'SARAH', 'MARGARET']`

### BEFORE (Legacy Flat Prompt)
```text
wide cinematic shot, slow pull-back. Ethan and Margaret begin slow-dancing gracefully down the sunlit chapel aisle as wedding guests rise and applaud warmly; far in the soft-focus background, Vanessa stands utterly alone and helpless at the altar. Golden sunlight glows as the frame fades out.
```

### AFTER (Operational 13-Section Muse Prompt)
```text
[1_SCENE_CONTEXT] Scene SC04 (SCENE 4 — THE REAL GIFT). Upscale wedding chapel with soaring cream stone arches, warm golden sunlight beams through tall arched windows, lush white-rose and greenery floral altar arch, polished wooden pews seated with formally dressed wedding guests, white runner down the center aisle. Lighting key: soft_golden_chapel_key_right. Background landmark: sunlit chapel aisle, floral altar arch, and warm stained-glass glow.
[2_CHARACTER_REFERENCE_SPEC] ONLY include these visible characters on screen: ETHAN: 33-year-old Caucasian man, handsome defined jawline, neatly styled dark brown hair, light trimmed stubble, calm piercing dark-blue eyes. DO NOT render or reference off-screen characters: VANESSA, DANIEL, SARAH, MARGARET.
[3_COSTUME_AND_PROP_CONTINUITY] Costumes locked: ETHAN wears Bespoke tailored black wedding tuxedo, crisp white dress shirt, black silk bow tie, white rose boutonniere on left lapel. No unscripted prop changes.
[4_ACTIVE_SPEAKER] Active Speaker: ETHAN (ONLY character permitted to speak and move lips on camera). Natural lip synchronization strictly tied to ETHAN's dialogue line(s) ['DL031_1'].
[5_SILENT_CHARACTER_BEHAVIOR] No silent secondary faces visible in frame (optimal single-face speaker isolation).
[6_COMPOSITION_AND_SHOT_SIZE] Shot Size: medium wide. Camera Level: eye level. Start Framing: medium_wide. End Framing: wide. 180-degree Axis Side: left_of_axis. Subject Eyeline: camera_left. Screen Direction: stationary.
[7_CAMERA_MOVEMENT_GEOMETRY] Dolly Out (Emotional Pull-Back): Camera glides physically backward along a straight stabilized track over 6.1s, widening smoothly from medium_wide to wide to reveal surrounding space and isolate ETHAN emotionally.
[8_LENS_AND_FOCUS_BEHAVIOR] Optical Lens Feel: 35mm_story, Depth of Field: medium, Primary Focus Target: ETHAN. Lens Behavior: Fixed prime focal length; gradual widening of spatial context..
[9_ACTING_AND_EMOTIONAL_DIRECTION] Emotion: emotional_resolution (intensity 0.65/1.00). Style: prestige_drama. Performance: Ethan and Margaret begin slow-dancing gracefully down the sunlit chapel aisle as wedding guests rise and applaud warmly; far in the soft-focus background, Vanessa stands utterly alone and helpless at the altar. Golden sunlight glows as the frame fades out. Directorial Rationale: Gentle emotional pull-back down the sunlit chapel aisle closes the story with warmth..
[10_EXACT_DIALOGUE] Exact Dialogue (ETHAN): "The greatest mistake isn't trusting the wrong person. It's refusing to walk away once you know the truth." (deliver complete line cleanly without rushing or trailing gibberish).
[11_AUDIO_GENERATION_POLICY] Audio Mode: single_speaker_dialogue. Source: DL031_1. Ambience: quiet_interior_room_tone. Music Cue: restrained_dramatic_underscore. Sound Bridge: none.
[12_NEGATIVE_CONSTRAINTS] Negative Constraints: no simultaneous lip movement by silent characters, no unprompted extra people or background face hallucinations, no warped facial anatomy or melting hands, no unintended 180-degree camera axis flip, no sudden digital zoom jumps or erratic handheld jitter, no on-screen text, watermarks, subtitles, or UI overlays, no costume or lighting discontinuity.
[13_DURATION_AND_CONTINUITY] Target Duration: 6.08s (146 frames @ 24fps). Continuity Match Previous: True. Previous End Framing: close_up. Transition In: cut; Transition Out: fade_out. Provider Target: muse_video_default (Fallback: slow_pull_back).
```

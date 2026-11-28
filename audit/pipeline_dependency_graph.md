# PIPELINE DEPENDENCY GRAPH & CAUSAL ERROR PROPAGATION
## Architectural Dependency DAG for THE_LAST_WEDDING_GIFT_MASTER.mp4

```mermaid
flowchart TD
    %% Stages
    S0["Stage 0: Screenplay Ingestion<br/><b>760 Spoken Words</b><br/><i>Target: 240s</i>"]
    S1["Stage 1: Story Bible & Breakdown<br/><b>Planning Budget: 248s</b><br/><b>Shot Sum: 244s</b>"]
    S2["Stage 2: Visual Asset Cards<br/><i>7 Reference PNGs</i>"]
    S3["Stage 3: Video Generation<br/><b>31 Raw Muse Clips</b><br/><i>15 Clips @ 10s (+30s drift)</i><br/><b>Total Raw: 274.0s</b>"]
    S4A["Stage 4A: Procedural BGM<br/><b>bgm.wav (248.0s)</b>"]
    S4B["Stage 4B: Master Subtitles<br/><b>the_last_wedding_gift.srt (271.5s)</b>"]
    S5["Stage 5: Remote Timeline Assembly<br/><b>FFmpeg Concat & 2-Pass Loudnorm</b><br/><i>Zero Trimming / No EDL</i>"]
    S6["Stage 6: Quality Control<br/><b>False-Positive QA Pass</b><br/><i>Accepted 274.0s (+34.006s)</i>"]
    DELIV["Final Deliverable<br/><b>THE_LAST_WEDDING_GIFT_MASTER.mp4</b><br/><i>Duration: 274.006s</i>"]

    %% Dependencies
    S0 -->|"Screenplay Text (Wordy)"| S1
    S1 -->|"Character Profiles"| S2
    S1 -->|"31 Shot Prompts"| S3
    S2 -->|"Attached Ref PNGs"| S3
    S1 -->|"Dialogue Lines"| S4A
    S1 -->|"Dialogue Lines"| S4B
    S3 -->|"31 Raw MP4s"| S5
    S4A -.->|"BGM Not Mixed in Master"| S5
    S5 -->|"Master Video Stream"| S6
    S6 -->|"Approved for Delivery"| DELIV

    %% Error Injections (Red)
    E0(["<b>DEFECT 1 (Stage 0): Word Count Over-Allocation</b><br/>760 words requires 285s @ 160 WPM"]) -.-> S0
    E1(["<b>DEFECT 2 (Stage 1): Budget Inconsistency</b><br/>budget.total_sec=248, shot sum=244"]) -.-> S1
    E3(["<b>DEFECT 3 (Stage 3): AI Generator Duration Quantization</b><br/>Muse generated 15 shots @ 10s instead of 8s"]) -.-> S3
    E5(["<b>DEFECT 4 (Stage 5): Raw Concat Without Trimming</b><br/>Concatenated full 274s without trimming pauses"]) -.-> S5
    E6(["<b>DEFECT 5 (Stage 6): Missing Runtime Tolerance Gate</b><br/>Pipeline lacked assertion: abs(dur - 240) <= 2.0s"]) -.-> S6

    %% Styling
    classDef defect fill:#ffebee,stroke:#c62828,stroke-width:2px,color:#b71c1c;
    classDef stage fill:#e8f5e9,stroke:#2e7d32,stroke-width:1.5px,color:#1b5e20;
    classDef warn fill:#fff8e1,stroke:#f57f17,stroke-width:2px,color:#e65100;
    
    class E0,E1,E3,E5,E6 defect;
    class S2,S4B stage;
    class S0,S1,S3,S4A,S5,S6,DELIV warn;
```

---

## Causal Trace Analysis

1. **Root Flaw (Stage 0):** The screenplay submitted contained 760 words. The system failed to run a Stage 0 lexical-to-duration estimation.
2. **First Formal Defect (Stage 1):** The planner wrote `budget.total_sec: 248` into `story_bible.json` despite the user explicitly requesting a 4-minute (240s) short film.
3. **Drift Escalation (Stage 3):** Muse AI's video model quantized speech-heavy shots to 10 seconds. 15 shots expanded by +2.0 seconds each, adding 30 seconds of video duration.
4. **Assembly Passthrough (Stage 5):** The assembly instructions in `stage5_assemble_prompt.txt` commanded FFmpeg to concatenate all 31 clips sequentially without specifying clip in/out points, silence truncation, or target runtime clamping.
5. **Gate Failure (Stage 6):** The quality control checklist verified audio loudness (-16 LUFS) and fade-out integrity but contained no logical gate comparing rendered runtime against the 240.0s specification.

import os
import cv2
import json
import numpy as np

clips_dir = os.path.join("audit", "clips")
kf_dir = os.path.join("audit", "keyframes")
os.makedirs(kf_dir, exist_ok=True)

visual_audit = []

for i in range(1, 32):
    clip_path = os.path.join(clips_dir, f"{i:02d}_shot.mp4")
    if not os.path.exists(clip_path):
        continue
    
    cap = cv2.VideoCapture(clip_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = frame_count / fps if fps > 0 else 0
    
    # Grab frames at 50%
    mid_idx = int(frame_count * 0.50)
    cap.set(cv2.CAP_PROP_POS_FRAMES, mid_idx)
    ret, mid_frame = cap.read()
    cap.release()
    
    if not ret or mid_frame is None:
        continue
    
    # Save keyframe
    kf_filename = f"shot_{i:02d}_mid.jpg"
    kf_path = os.path.join(kf_dir, kf_filename)
    cv2.imwrite(kf_path, mid_frame)
    
    # Color & visual metrics
    gray = cv2.cvtColor(mid_frame, cv2.COLOR_BGR2GRAY)
    mean_bgr = np.mean(mid_frame, axis=(0, 1))
    brightness = float(np.mean(gray))
    contrast = float(np.std(gray))
    
    # Laplcian variance (sharpness / blur metric)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    
    visual_audit.append({
        "shot_num": i,
        "keyframe": kf_filename,
        "duration": round(duration, 2),
        "total_frames": frame_count,
        "fps": round(fps, 2),
        "brightness": round(brightness, 2),
        "contrast": round(contrast, 2),
        "sharpness": round(sharpness, 2),
        "mean_bgr": [round(float(c), 2) for c in mean_bgr]
    })
    print(f"Shot {i:02d}: {frame_count} frames ({duration:.1f}s), bright={brightness:.1f}, contrast={contrast:.1f}, sharp={sharpness:.1f}")

with open(os.path.join("audit", "visual_audit.json"), "w", encoding="utf-8") as f:
    json.dump(visual_audit, f, indent=2)

print(f"\nExtracted keyframes and visual audit for {len(visual_audit)} shots into {kf_dir}")

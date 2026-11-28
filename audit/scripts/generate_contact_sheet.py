import os
import cv2
import numpy as np

kf_dir = os.path.join("audit", "keyframes")
out_contact = os.path.join("audit", "keyframes", "contact_sheet_all_shots.jpg")

# 31 shots: 4 rows x 8 columns (last cell can be blank or info)
cols = 8
rows = 4
cell_w = 240
cell_h = 135  # 16:9

sheet = np.zeros((rows * cell_h, cols * cell_w, 3), dtype=np.uint8)

for i in range(1, 32):
    r = (i - 1) // cols
    c = (i - 1) % cols
    
    img_name = f"shot_{i:02d}_mid.jpg"
    img_path = os.path.join(kf_dir, img_name)
    if os.path.exists(img_path):
        img = cv2.imread(img_path)
        thumb = cv2.resize(img, (cell_w, cell_h))
        
        # Overlay shot number
        cv2.putText(thumb, f"#{i:02d}", (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 3)
        cv2.putText(thumb, f"#{i:02d}", (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        
        y1 = r * cell_h
        y2 = y1 + cell_h
        x1 = c * cell_w
        x2 = x1 + cell_w
        sheet[y1:y2, x1:x2] = thumb

# Cell 32: Summary card
r = 31 // cols
c = 31 % cols
y1 = r * cell_h
y2 = y1 + cell_h
x1 = c * cell_w
x2 = x1 + cell_w
summary_thumb = np.zeros((cell_h, cell_w, 3), dtype=np.uint8)
cv2.putText(summary_thumb, "THE LAST WEDDING", (15, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 200), 1)
cv2.putText(summary_thumb, "GIFT - AUDIT", (15, 70), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 200), 1)
cv2.putText(summary_thumb, "31 Shots | 274.0s", (15, 95), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
cv2.putText(summary_thumb, "Target: 240.0s", (15, 115), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 100, 255), 1)
sheet[y1:y2, x1:x2] = summary_thumb

cv2.imwrite(out_contact, sheet)
print(f"Generated contact sheet: {out_contact} ({sheet.shape[1]}x{sheet.shape[0]})")

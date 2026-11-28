import os
import sys

try:
    from faster_whisper import WhisperModel
    print("Initializing WhisperModel('tiny', device='cpu', compute_type='int8')...")
    model = WhisperModel("tiny", device="cpu", compute_type="int8")
    print("WhisperModel loaded successfully!")
except Exception as e:
    print("Faster Whisper error:", e)

import numpy as np



import sounddevice as sd

import soundfile as sf

import os

from transformers import pipeline

# -------- SETTINGS --------

SAMPLE_RATE = 16000   # Required by HuBERT model

DURATION = 8          # seconds to record

FILENAME = "input.wav"

MODEL_ID = "superb/hubert-large-superb-er"

# -------- LOAD MODEL --------

print("Loading HuBERT emotion model...")

classifier = pipeline("audio-classification", model=MODEL_ID)

print("Model loaded ✅")

# -------- RECORD AUDIO --------

print("\nRecording for 8 seconds... speak clearly!")

audio = sd.rec(int(DURATION * SAMPLE_RATE),

               samplerate=SAMPLE_RATE,

               channels=1,

               dtype="float32")

sd.wait()

sf.write(FILENAME, audio, SAMPLE_RATE)

# -------- PREDICT EMOTION --------

print("\nAnalyzing emotion...")

results = classifier(FILENAME)

# -------- FORMAT RESULTS --------

print("\nEmotion probabilities:\n")

total = sum([r["score"] for r in results])

for r in results:

    pct = (r["score"] / total) * 100

    print(f"{r['label']:10} -> {pct:.2f}%")

# -------- CLEANUP --------

os.remove(FILENAME)


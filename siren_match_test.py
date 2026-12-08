import os
import sounddevice as sd
import numpy as np
import librosa

print("🎤 Listening and matching with siren.mp3...")

# 🔁 Load MP3
ref_data, ref_sr = librosa.load(os.getenv("SIREN_REF_PATH", "siren.mp3"), sr=44100)
ref_data = ref_data[:44100]

ref_fft = np.abs(np.fft.rfft(ref_data))

def detect(indata, frames, time, status):
    live = indata[:, 0]

    if np.linalg.norm(live) < 0.01:
        return

    live_fft = np.abs(np.fft.rfft(live))

    min_len = min(len(ref_fft), len(live_fft))
    ref = ref_fft[:min_len]
    live_part = live_fft[:min_len]

    similarity = np.dot(ref, live_part) / (np.linalg.norm(ref) * np.linalg.norm(live_part))

    print(f"Similarity: {similarity:.2f}")

    if similarity > 0.65:
        print("🚑 SAME SIREN DETECTED!")

with sd.InputStream(callback=detect, channels=1, samplerate=44100):
    while True:
        pass

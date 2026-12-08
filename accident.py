# test_file.py
# Test Any Uploaded WAV File using Extra Trees Crash Model

import librosa
import numpy as np
import joblib

# -----------------------------------
# LOAD MODEL
# -----------------------------------
model = joblib.load("crash_model.pkl")

# -----------------------------------
# FILE TO TEST
# Change this name each time
# -----------------------------------
file_path = "sounds/test.wav"

# -----------------------------------
# LOAD AUDIO
# -----------------------------------
audio, sr = librosa.load(file_path, sr=22050)

# -----------------------------------
# FEATURE EXTRACTION
# -----------------------------------
mfcc = np.mean(librosa.feature.mfcc(y=audio, sr=sr, n_mfcc=20), axis=1)
zcr = np.mean(librosa.feature.zero_crossing_rate(audio))
rms = np.mean(librosa.feature.rms(y=audio))
centroid = np.mean(librosa.feature.spectral_centroid(y=audio, sr=sr))
rolloff = np.mean(librosa.feature.spectral_rolloff(y=audio, sr=sr))

X = np.hstack([mfcc, zcr, rms, centroid, rolloff]).reshape(1, -1)

# -----------------------------------
# PREDICTION
# -----------------------------------
pred = model.predict(X)[0]
prob = model.predict_proba(X)[0]

confidence = round(np.max(prob) * 100, 2)

if pred == 1:
    print("🚨 CAR CRASH DETECTED")
else:
    print("✅ NOT A CAR CRASH")

print("Confidence:", confidence, "%")

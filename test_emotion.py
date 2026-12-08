# test_emotion.py
# Test New WAV File for Emotion Prediction

import librosa
import numpy as np
import joblib

# -----------------------------------
# LOAD MODEL
# -----------------------------------
model = joblib.load("emotion_model.pkl")
scaler = joblib.load("scaler.pkl")

# -----------------------------------
# FILE TO TEST
# Change this every time
# -----------------------------------
file_path = "test1.wav"

# -----------------------------------
# LABEL MAP
# -----------------------------------
labels = {
    0: "happy",
    1: "sad",
    2: "surprise",
    3: "neutral",
    4: "angry",
    5: "fear"
}

# -----------------------------------
# FEATURE EXTRACTION
# -----------------------------------
audio, sr = librosa.load(file_path, sr=22050)

mfcc = np.mean(librosa.feature.mfcc(y=audio, sr=sr, n_mfcc=20), axis=1)
zcr = np.mean(librosa.feature.zero_crossing_rate(audio))
rms = np.mean(librosa.feature.rms(y=audio))
centroid = np.mean(librosa.feature.spectral_centroid(y=audio, sr=sr))
bandwidth = np.mean(librosa.feature.spectral_bandwidth(y=audio, sr=sr))

X = np.hstack([mfcc, zcr, rms, centroid, bandwidth]).reshape(1, -1)

# -----------------------------------
# SCALE + PREDICT
# -----------------------------------
X = scaler.transform(X)

pred = model.predict(X)[0]

print("🎤 Predicted Emotion:", labels[pred])

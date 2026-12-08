# live_emotion.py
# Listen for 5 seconds and predict emotion

import sounddevice as sd
import numpy as np
import librosa
import joblib
import torch

from transformers import Wav2Vec2Processor, Wav2Vec2Model

# -----------------------------------
# LOAD TRAINED MODEL
# -----------------------------------
model = joblib.load("emotion_model.pkl")
scaler = joblib.load("scaler.pkl")

# -----------------------------------
# LABELS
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
# LOAD WAV2VEC2
# -----------------------------------
print("Loading Wav2Vec2...")

processor = Wav2Vec2Processor.from_pretrained("facebook/wav2vec2-base")
wav2vec = Wav2Vec2Model.from_pretrained("facebook/wav2vec2-base")

wav2vec.eval()

# -----------------------------------
# RECORD SETTINGS
# -----------------------------------
sr = 16000
duration = 5

print("🎤 Speak now for 5 seconds...")

audio = sd.rec(
    int(duration * sr),
    samplerate=sr,
    channels=1,
    dtype="float32"
)

sd.wait()

audio = audio.flatten()

print("Processing...")

# -----------------------------------
# EXTRACT EMBEDDING
# -----------------------------------
inputs = processor(
    audio,
    sampling_rate=16000,
    return_tensors="pt",
    padding=True
)

with torch.no_grad():
    outputs = wav2vec(**inputs)

hidden = outputs.last_hidden_state.squeeze(0).numpy()

embedding = np.mean(hidden, axis=0).reshape(1, -1)

# -----------------------------------
# SCALE + PREDICT
# -----------------------------------
embedding = scaler.transform(embedding)

pred = model.predict(embedding)[0]

print("🎭 Predicted Emotion:", labels[pred])

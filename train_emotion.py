# final_live_emotion.py
# Train on YOUR dataset + Live 5 sec emotion detection

# Install:
# pip install librosa numpy scikit-learn sounddevice

import os
import librosa
import numpy as np
import sounddevice as sd
from collections import Counter

from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

# --------------------------------------------------
# SETTINGS
# --------------------------------------------------
folder = "emotion_sounds"
sr = 22050
record_sec = 5
chunk_sec = 1

labels = {
    "happy": 0,
    "sad": 1,
    "surprise": 2,
    "neutral": 3,
    "angry": 4,
    "fear": 5
}

names = {
    0: "happy 😊",
    1: "sad 😢",
    2: "surprise 😲",
    3: "neutral 😐",
    4: "angry 😠",
    5: "fear 😨"
}

# --------------------------------------------------
# FEATURE EXTRACTION
# --------------------------------------------------
def extract_features(audio):

    mfcc = np.mean(librosa.feature.mfcc(y=audio, sr=sr, n_mfcc=20), axis=1)
    delta = np.mean(librosa.feature.delta(
        librosa.feature.mfcc(y=audio, sr=sr, n_mfcc=20)
    ), axis=1)

    zcr = np.mean(librosa.feature.zero_crossing_rate(audio))
    rms = np.mean(librosa.feature.rms(y=audio))
    centroid = np.mean(librosa.feature.spectral_centroid(y=audio, sr=sr))
    bandwidth = np.mean(librosa.feature.spectral_bandwidth(y=audio, sr=sr))

    return np.hstack([mfcc, delta, zcr, rms, centroid, bandwidth])

# --------------------------------------------------
# LOAD DATASET
# --------------------------------------------------
X = []
y = []

print("Loading dataset...")

for file in sorted(os.listdir(folder)):

    if file.endswith(".wav"):

        for emo in labels:

            if file.startswith(emo):

                path = os.path.join(folder, file)

                audio, _ = librosa.load(path, sr=sr)

                X.append(extract_features(audio))
                y.append(labels[emo])

                print("Loaded:", file)
                break

X = np.array(X)
y = np.array(y)

# --------------------------------------------------
# TRAIN MODEL
# --------------------------------------------------
print("\nTraining model...")

X_train, X_test, y_train, y_test = train_test_split(
    X, y,
    test_size=0.2,
    random_state=42,
    stratify=y
)

scaler = StandardScaler()

X_train = scaler.fit_transform(X_train)
X_test = scaler.transform(X_test)

model = SVC(
    kernel="rbf",
    C=10
)

model.fit(X_train, y_train)

acc = model.score(X_test, y_test)

print("Accuracy:", round(acc * 100, 2), "%")

# --------------------------------------------------
# LIVE TEST
# --------------------------------------------------
print("\n🎤 Speak with emotion for 5 seconds...")

audio = sd.rec(
    int(record_sec * sr),
    samplerate=sr,
    channels=1,
    dtype="float32"
)

sd.wait()

audio = audio.flatten()

# --------------------------------------------------
# CHUNK VOTING
# --------------------------------------------------
chunk_size = sr * chunk_sec
votes = []

for i in range(0, len(audio), chunk_size):

    chunk = audio[i:i + chunk_size]

    if len(chunk) < chunk_size:
        continue

    feat = extract_features(chunk).reshape(1, -1)
    feat = scaler.transform(feat)

    pred = model.predict(feat)[0]

    votes.append(pred)

# --------------------------------------------------
# FINAL RESULT
# --------------------------------------------------
if len(votes) == 0:
    print("No voice detected.")

else:
    final_pred = Counter(votes).most_common(1)[0][0]

    print("\nChunk Votes:")

    for v in votes:
        print(names[v])

    print("\n🎭 Final Emotion:", names[final_pred])

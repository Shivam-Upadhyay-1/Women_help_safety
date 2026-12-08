# ==========================================================
# FINAL WORKING VERSION
# If test.wav or test1.wav predicts crash -> Gemini AI starts
# Uses your uploaded crash_model.pkl
# ==========================================================

import os
import time
import platform
import subprocess
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

import librosa
import numpy as np
import joblib

import sounddevice as sd
import soundfile as sf
from faster_whisper import WhisperModel

import google.generativeai as genai
from dotenv import load_dotenv
import pyttsx3

# ==========================================================
# LOAD API
# ==========================================================

load_dotenv(override=True)
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
gemini = genai.GenerativeModel("gemini-2.5-flash")

# ==========================================================
# FILES
# ==========================================================

MODEL_FILE = "crash_model.pkl"

# choose one:
TEST_FILES = ["test.wav", "test1.wav"]

VOICE_FILE = "input.wav"

RATE = 16000
DURATION = 5

# ==========================================================
# EMAIL
# ==========================================================

SENDER_EMAIL = os.getenv("ALERT_SENDER_EMAIL")
APP_PASSWORD = os.getenv("ALERT_APP_PASSWORD")

RECEIVER_EMAILS = [e.strip() for e in os.getenv("ALERT_RECEIVER_EMAILS", "").split(",") if e.strip()]

# ==========================================================
# LOAD MODELS
# ==========================================================

print("Loading crash model...")
model = joblib.load(MODEL_FILE)

print("Loading Whisper...")
whisper = WhisperModel("base", device="cpu", compute_type="int8")

print("All models loaded.\n")

# ==========================================================
# SPEAK
# ==========================================================

def speak(text):

    print("AI:", text)

    if platform.system() == "Darwin":
        subprocess.run(["say", text])
    else:
        engine = pyttsx3.init()
        engine.say(text)
        engine.runAndWait()
        engine.stop()

    time.sleep(1)

# ==========================================================
# RECORD USER
# ==========================================================

def record_audio():

    print("🎤 Listening...")

    audio = sd.rec(
        int(DURATION * RATE),
        samplerate=RATE,
        channels=1,
        dtype="float32"
    )

    sd.wait()
    sf.write(VOICE_FILE, audio, RATE)

# ==========================================================
# SPEECH TO TEXT
# ==========================================================

def speech_to_text():

    segments, _ = whisper.transcribe(VOICE_FILE, language="en")

    text = " ".join(seg.text.strip() for seg in segments).strip().lower()

    if os.path.exists(VOICE_FILE):
        os.remove(VOICE_FILE)

    return text

# ==========================================================
# SEND MAIL
# ==========================================================

def send_mail():

    try:
        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(SENDER_EMAIL, APP_PASSWORD)

        for mail in RECEIVER_EMAILS:

            msg = MIMEMultipart()
            msg["From"] = SENDER_EMAIL
            msg["To"] = mail
            msg["Subject"] = "URGENT CAR ACCIDENT DETECTED"

            body = """
Crash detected by AI system.

Victim may need urgent help.

Please dispatch ambulance immediately.
"""

            msg.attach(MIMEText(body, "plain"))

            server.sendmail(
                SENDER_EMAIL,
                mail,
                msg.as_string()
            )

            print("📧 Sent to:", mail)

        server.quit()

    except Exception as e:
        print("Mail Error:", e)

# ==========================================================
# SAFE CHECK
# ==========================================================

def is_safe(text):

    words = [
        "yes",
        "fine",
        "okay",
        "ok",
        "i am fine",
        "i'm fine"
    ]

    for w in words:
        if w in text:
            return True

    return False

# ==========================================================
# GEMINI
# ==========================================================

def ai_reply(user_text):

    prompt = f"""
You are helping an accident victim.

Keep them awake.
Be calm.
Use short replies.
Tell them help is coming.

Victim said:
{user_text}

Reply:
"""

    response = gemini.generate_content(prompt)
    return response.text.strip()

# ==========================================================
# SUPPORT LOOP
# ==========================================================

def support_loop():

    while True:

        speak("Stay with me. Can you hear me?")

        record_audio()
        user = speech_to_text()

        print("Victim:", user)

        if user.strip() == "":
            speak("Keep breathing slowly. Help is coming.")
            continue

        reply = ai_reply(user)
        speak(reply)

# ==========================================================
# EMERGENCY MODE
# ==========================================================

def emergency_mode():

    speak("Accident detected. Are you fine?")

    record_audio()
    user = speech_to_text()

    print("Victim:", user)

    if is_safe(user):
        speak("Okay. Glad you responded. Stay safe.")
        return

    speak("Emergency services are being alerted now.")
    send_mail()

    speak("Help is on the way.")
    support_loop()

# ==========================================================
# FEATURE EXTRACTION
# ==========================================================

def extract_features(file):

    audio, sr = librosa.load(file, sr=22050)

    mfcc = np.mean(librosa.feature.mfcc(y=audio, sr=sr, n_mfcc=20), axis=1)
    zcr = np.mean(librosa.feature.zero_crossing_rate(audio))
    rms = np.mean(librosa.feature.rms(y=audio))
    centroid = np.mean(librosa.feature.spectral_centroid(y=audio, sr=sr))
    rolloff = np.mean(librosa.feature.spectral_rolloff(y=audio, sr=sr))

    return np.hstack([mfcc, zcr, rms, centroid, rolloff]).reshape(1, -1)

# ==========================================================
# CRASH DETECTION
# ==========================================================

def detect_crash():

    found = False

    for file in TEST_FILES:

        if os.path.exists(file):

            print("Checking:", file)

            X = extract_features(file)

            pred = model.predict(X)[0]
            prob = model.predict_proba(X)[0]

            confidence = round(np.max(prob) * 100, 2)

            if pred == 1:
                print("🚨 CAR CRASH DETECTED")
                print("Confidence:", confidence, "%")
                emergency_mode()
                found = True
                break

            else:
                print("✅ Not Crash")
                print("Confidence:", confidence, "%")

    if not found:
        print("No crash file triggered emergency.")

# ==========================================================
# START
# ==========================================================

detect_crash()

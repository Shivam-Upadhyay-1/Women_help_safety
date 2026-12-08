import os
import sounddevice as sd
from dotenv import load_dotenv

load_dotenv()
import numpy as np
import librosa
import smtplib
from email.mime.text import MIMEText
import time

print("🎤 Listening for siren + sending email...")

# 🔁 LOAD MP3 (change path if needed)
ref_data, ref_sr = librosa.load(os.getenv("SIREN_REF_PATH", "siren.mp3"), sr=44100)
ref_data = ref_data[:44100]
ref_fft = np.abs(np.fft.rfft(ref_data))

# 📧 EMAIL CONFIG
SENDER = os.getenv("ALERT_SENDER_EMAIL")
APP_PASSWORD = os.getenv("ALERT_APP_PASSWORD")
RECEIVER = os.getenv("ALERT_RECEIVER_EMAILS", "").split(",")[0]

last_sent_time = 0

def send_email():
    msg = MIMEText("🚑 Ambulance detected! Traffic is blocked.")
    msg['Subject'] = "Ambulance Alert"
    msg['From'] = SENDER
    msg['To'] = RECEIVER

    try:
        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(SENDER, APP_PASSWORD)
        server.send_message(msg)
        server.quit()
        print("📧 Email sent!")
    except Exception as e:
        print("❌ Email error:", e)

def detect(indata, frames, time_info, status):
    global last_sent_time

    live = indata[:, 0]

    if np.linalg.norm(live) < 0.01:
        return

    live_fft = np.abs(np.fft.rfft(live))

    min_len = min(len(ref_fft), len(live_fft))
    ref = ref_fft[:min_len]
    live_part = live_fft[:min_len]

    similarity = np.dot(ref, live_part) / (np.linalg.norm(ref) * np.linalg.norm(live_part))

    print(f"Similarity: {similarity:.2f}")

    if similarity > 0.20:
        current_time = time.time()

        # ⛔ avoid spam (10 sec gap)
        if current_time - last_sent_time > 10:
            print("🚑 SIREN DETECTED → Sending Email")
            send_email()
            last_sent_time = current_time

with sd.InputStream(callback=detect, channels=1, samplerate=44100):
    while True:
        pass

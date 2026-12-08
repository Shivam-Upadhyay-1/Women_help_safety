# ==========================================================
# FULL FIXED VERSION
# 1. Sends Gmail properly
# 2. Speaks continuously
# 3. Keeps victim conscious until ambulance arrives
# ==========================================================

import os
import platform
import subprocess
import time
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

import sounddevice as sd
import soundfile as sf
from faster_whisper import WhisperModel
import google.generativeai as genai
from dotenv import load_dotenv
import pyttsx3

# ==========================================================
# API
# ==========================================================

load_dotenv(override=True)
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
model = genai.GenerativeModel("gemini-2.5-flash")

# ==========================================================
# CONFIG
# ==========================================================

RATE = 16000
DURATION = 5
FILE = "input.wav"

# YOUR EMAIL DETAILS
SENDER_EMAIL = os.getenv("ALERT_SENDER_EMAIL")
APP_PASSWORD = os.getenv("ALERT_APP_PASSWORD")

RECEIVER_EMAILS = [e.strip() for e in os.getenv("ALERT_RECEIVER_EMAILS", "").split(",") if e.strip()]

# ==========================================================
# LOAD MODEL
# ==========================================================

print("Loading Whisper...")
whisper = WhisperModel("base", device="cpu", compute_type="int8")
print("Ready.\n")

# ==========================================================
# SPEAK
# ==========================================================

def speak(text):

    print("AI:", text)

    if platform.system() == "Darwin":
        subprocess.run(["say", text])
    else:
        engine = pyttsx3.init()
        engine.setProperty("rate", 165)
        engine.say(text)
        engine.runAndWait()
        engine.stop()

    time.sleep(1)

# ==========================================================
# RECORD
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
    sf.write(FILE, audio, RATE)

# ==========================================================
# SPEECH TO TEXT
# ==========================================================

def speech_to_text():

    segments, _ = whisper.transcribe(FILE, language="en", beam_size=1)

    text = " ".join(seg.text.strip() for seg in segments).strip().lower()

    if os.path.exists(FILE):
        os.remove(FILE)

    return text

# ==========================================================
# SEND MAIL
# ==========================================================

def send_mail():

    try:
        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(SENDER_EMAIL, APP_PASSWORD)

        for receiver in RECEIVER_EMAILS:

            msg = MIMEMultipart()
            msg["From"] = SENDER_EMAIL
            msg["To"] = receiver
            msg["Subject"] = "URGENT: CAR ACCIDENT DETECTED"

            body = """
Emergency Alert

A car accident has been detected.

Victim may be unconscious or injured.

Please dispatch ambulance immediately.
"""

            msg.attach(MIMEText(body, "plain"))

            server.sendmail(
                SENDER_EMAIL,
                receiver,
                msg.as_string()
            )

            print("📧 Sent to:", receiver)

        server.quit()

    except Exception as e:
        print("MAIL FAILED:", e)

# ==========================================================
# SAFE RESPONSE
# ==========================================================

def is_safe(text):

    words = [
        "yes",
        "fine",
        "i am fine",
        "i'm okay",
        "okay",
        "ok"
    ]

    for w in words:
        if w in text:
            return True

    return False

# ==========================================================
# GEMINI RESPONSE
# ==========================================================

def ai_reply(user_text):

    prompt = f"""
You are talking to a car accident victim.

Keep them awake.
Keep calm.
Ask short questions.
Encourage breathing.
Say help is coming.
Very short reply only.

Victim said:
{user_text}

Reply:
"""

    response = model.generate_content(prompt)
    return response.text.strip()

# ==========================================================
# CONTINUOUS TALK MODE
# ==========================================================

def support_loop():

    while True:

        speak("Stay with me. Can you hear me? Please answer.")

        record_audio()
        user = speech_to_text()

        print("Victim:", user)

        if user.strip() == "":
            speak("Keep breathing slowly. Help is coming.")
            continue

        reply = ai_reply(user)
        speak(reply)

# ==========================================================
# MAIN
# ==========================================================

def accident_mode():

    print("\n🚨 ACCIDENT DETECTED\n")

    speak("Accident detected. Are you fine? Please answer.")

    record_audio()
    user = speech_to_text()

    print("Victim:", user)

    if is_safe(user):
        speak("Okay. Glad you responded. Please remain safe.")
        return

    # If unsafe / no answer
    speak("Emergency services are being alerted now.")
    send_mail()

    speak("Help is on the way.")

    # continuous talking forever
    support_loop()

# ==========================================================
# START
# ==========================================================

input("Press ENTER to simulate crash detection...")
accident_mode()

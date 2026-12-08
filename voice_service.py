import os



import platform

import subprocess

import sounddevice as sd

import soundfile as sf

from faster_whisper import WhisperModel

from transformers import pipeline, AutoTokenizer, AutoModelForSequenceClassification

import google.generativeai as genai

from dotenv import load_dotenv

import pyttsx3

# ========== LOAD API KEY ==========

load_dotenv(override=True)

api_key = os.getenv("GEMINI_API_KEY")

if not api_key:

    print("ERROR: GEMINI_API_KEY not found in .env")

    exit()

genai.configure(api_key=api_key)

model = genai.GenerativeModel("gemini-2.5-flash")

# ========== CONFIG ==========

FILENAME = "input.wav"

SAMPLE_RATE = 16000

DURATION = 8  # seconds to record each turn

SYSTEM_PROMPT = """

You are a kind mental wellness assistant.

Be empathetic, warm, and gentle.

Never diagnose medically.

Offer emotional support like a caring human.

Keep responses short and comforting.

"""

# ========== LOAD MODELS ==========

print("\n🔄 Loading Whisper...")

whisper = WhisperModel("base", device="cpu", compute_type="int8")

print("🔄 Loading Emotion Model...")

tokenizer = AutoTokenizer.from_pretrained("bhadresh-savani/roberta-base-emotion")

emotion_model = AutoModelForSequenceClassification.from_pretrained(

    "bhadresh-savani/roberta-base-emotion"

)

emotion_pipeline = pipeline(

    "text-classification",

    model=emotion_model,

    tokenizer=tokenizer,

    device=-1,  # CPU

)

print("✅ All Models Ready!\n")

# Emotion mapping (6 → 4 buckets)

EMOTION_GROUPS = {

    "joy": "happy",

    "love": "happy",

    "anger": "angry",

    "fear": "sad",

    "sadness": "sad",

    "surprise": "neutral",

}

# Chat memory

chat_history = []

# ========== AUDIO RECORD ==========

def record_audio():

    print(f"\n🎙 Speak now ({DURATION} seconds)...")

    audio = sd.rec(

        int(DURATION * SAMPLE_RATE),

        samplerate=SAMPLE_RATE,

        channels=1,

        dtype="float32",

    )

    sd.wait()

    sf.write(FILENAME, audio, SAMPLE_RATE)

# ========== SPEECH TO TEXT ==========

def speech_to_text():

    segments, _ = whisper.transcribe(FILENAME, language="en", beam_size=1)

    text = " ".join(seg.text.strip() for seg in segments).strip()

    return text

# ========== EMOTION ==========

def analyze_emotion(text):

    if not text.strip():

        return "neutral", 1.0

    result = emotion_pipeline(text[:512])[0]

    label = result["label"].lower()

    score = float(result["score"])

    mapped = EMOTION_GROUPS.get(label, "neutral")

    return mapped, score

# ========== GEMINI ==========

def chat_with_gemini(user, emotion):

    chat_history.append({"role": "user", "content": user})

    history_text = ""

    for msg in chat_history[-6:]:

        history_text += f"{msg['role'].capitalize()}: {msg['content']}\n"

    final_prompt = f"""

{SYSTEM_PROMPT}

User emotion sensed: {emotion}

Conversation so far:

{history_text}

Assistant:

"""

    response = model.generate_content(final_prompt)

    reply = response.text.strip()

    chat_history.append({"role": "assistant", "content": reply})

    return reply

# ========== TTS (SPEAK REPLY) ==========

def speak(text: str):

    if not text:

        return

    # On macOS, use 'say' (very stable)

    if platform.system() == "Darwin":

        try:

            subprocess.Popen(["say", text])

            return

        except Exception as e:

            print(f"(macOS 'say' failed, falling back to pyttsx3: {e})")

    # Other OS / fallback: fresh pyttsx3 engine each time

    try:

        engine = pyttsx3.init()

        engine.setProperty("rate", 150)

        engine.setProperty("volume", 0.9)

        engine.say(text)

        engine.runAndWait()

        engine.stop()

    except Exception as e:

        print(f"(TTS error: {e})")

# ========== MAIN LOOP ==========

print("\n🧠 Voice Mental Wellness Assistant (Talking) - LIVE")

print("Press ENTER to speak | Type 'exit' to stop\n")

try:

    while True:

        cmd = input("▶️ Press ENTER to talk (or type exit): ")

        if cmd.lower() == "exit":

            goodbye = "Take care, you're not alone."

            print("AI:", goodbye)

            speak(goodbye)

            break

        # RECORD

        record_audio()

        # SPEECH → TEXT

        text = speech_to_text()

        if os.path.exists(FILENAME):

            os.remove(FILENAME)

        if not text:

            msg = "I couldn't hear you clearly, could you please try again?"

            print("⚠", msg)

            speak(msg)

            continue

        print("\n📝 You said:", text)

        # EMOTION

        emotion, conf = analyze_emotion(text)

        print(f"🎭 Emotion detected: {emotion.upper()} ({round(conf, 2)})")

        # GEMINI RESPONSE

        reply = chat_with_gemini(text, emotion)

        print("\nAI:", reply, "\n")

        # SPEAK REPLY

        speak(reply)

except KeyboardInterrupt:

    print("\n\n💤 Session ended. Take care of yourself 💙")


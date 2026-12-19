# Haven — personal safety for women.

Hackathon project. Haven watches for signs of danger (crowding, distress in your voice, screams, impacts,
sirens), recommends the nearest open, well-lit safe space when you feel unsafe, and alerts your trusted
circle with your live location when you press SOS.

## Repository layout

| Path | What it is |
|---|---|
| `frontend/` | React + Vite web app. The Safe Map, Trusted circle, Settings and Admin pages use the live map API; other pages still show sample data |
| `backend/` | Map API (FastAPI), scoring, crowd routing, OSM loaders, tests and simulations. See [docs/MAP_FEATURE.md](docs/MAP_FEATURE.md) |
| `config/map_settings.json` | Every weight and limit of the map feature |
| `graphhopper/` | Route engine configuration (OpenStreetMap, Bengaluru) |
| `backend/app/companion/`, `backend/knowledge/` | Companion chatbot and its safety guidance. Setup: [docs/COMPANION.md](docs/COMPANION.md) |
| `gateway_phone/` | SOS SMS and calls through a spare Android phone (Termux). Setup and how it works: [gateway_phone/README.md](gateway_phone/README.md) |
| `audio_processor.py`, `voice_model.py`, `train_emotion.py`, `test_emotion.py`, `spectrogram_match.py` | Voice emotion and stress detection |
| `video_processor.py`, `stress_analyzer.py` | Facial expression and stress over time |
| `accident.py`, `int1.py`, `gemini.py` | Impact/crash sound detection and the emergency check-in + alert flow |
| `siren_*.py`, `email_test.py` | Siren detection and email alerts |
| `voice_service.py` | Voice companion (Whisper + emotion + Gemini) |

## Run the frontend

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Press **SOS** (top right) to see the emergency mode.

The Safe Map needs the map API, database and route engine running: see [docs/MAP_FEATURE.md](docs/MAP_FEATURE.md).

## Run the Python scripts

```bash
pip install -r requirements.txt
cp .env.example .env   # then fill in your own keys
```

Model files (`crash_model.pkl`, `emotion_model.pkl`, `scaler.pkl`) and audio samples are not in the repo.

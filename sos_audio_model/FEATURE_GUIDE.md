# SOS sound detection: how it was built and how to use it

Haven listens to the microphone and raises **SOS when it hears a crash or a scream**. It also recognises sirens,
tire skids and everyday background sound, so those don't set it off.

- **Part A** explains how the feature was built, step by step, with the command for each step.
- **Part B** explains how to run it on a laptop microphone and read what it prints.
- Full technical details and results: [`docs/SOS_AUDIO_MODEL.md`](../docs/SOS_AUDIO_MODEL.md).

---

## Part A: How we built it

The whole pipeline lives in `sos_audio_model/src/` and every setting is in `config.yaml`. Run each step from
`sos_audio_model/src` with the model environment (`..\.venv\Scripts\python.exe`).

### Step 0: Collect the datasets

Four datasets, kept outside this folder and never modified:

| Dataset | Where it is | What it gives |
|---|---|---|
| NINA (in-car audio) | `NINA-Dataset/` | sirens, potholes, rain, driving, a few crashes and screams. The audio is rebuilt from YouTube with `NINA-Dataset/build_dataset.py`; 121 of 212 videos still exist |
| MIVIA road (roadside mic) | `MIVIA_ROAD_DB1/` | 200 crashes, 200 tire skids, traffic background. Cut into clips with `MIVIA_ROAD_DB1/process_mivia.py` |
| ASVP-ESD, LAION vocal bursts | `Scream-Datasets/` | screams, plus speech and other vocal sounds as background |
| Mendeley danger dataset | `Scream-Datasets/Mendeley-Danger/` | **test only**: 19,339 clips of music, speech and film sound, used to count false alarms |

### Step 1: Build one index of every clip (`build_index.py`)

```
python build_index.py
```

- Maps every clip to one of 5 classes: `background`, `crash`, `scream`, `siren`, `tire_skid`.
- Leaves out sounds that are distress but not screams (crying, rage, panic), and AI-generated screams.
- Splits the data into 4 folds and never lets one source recording span two folds (a NINA video, a MIVIA recording
  or an ASVP actor), so the test never contains near-copies of training audio.
  - Fold 3 = test (untouched until the end).
  - Fold 2 = validation (early stopping and tuning).
  - Folds 0-1 = training.
- Output: `data/index.csv`.

### Step 2: Explore the data and engineer features (`eda.py`)

```
python eda.py
```

- Extracts 88 hand-made features per clip: loudness, pitch, MFCCs, spectral shape and onsets.
- Plots the class balance, clip lengths and features, and the differences between datasets.
- Audits the scream labels with a separate AudioSet model and drops 177 clips that don't sound like screams.
- Trains a classical model on the features as the **baseline to beat** (macro F1 0.940).
- Output: `reports/eda/EDA_REPORT.md`, with all the figures.

Key findings that shaped the design:
- **The datasets sound very different** (a classifier can tell them apart 99.7% of the time). So training mixes every
  sound into backgrounds from every dataset.
- **Sirens are loud only because of YouTube mastering.** So training applies random volume changes.

### Step 3: Preprocess the audio (`preprocess.py`)

```
python preprocess.py
```

- Converts everything to **mono, 32 kHz**, and stores it as one fast-loading cache.
- Also caches the Mendeley test clips, and the full 1-minute MIVIA recordings for live-style testing.
- Output: `data/cache/` (the audio files are rebuilt locally and are not in git) and `reports/PREPROCESSING.md`.

### Step 4: The model (`model.py`)

- **Network:** EfficientAT MobileNetV3 (`mn10_as`), a small network pretrained on AudioSet (2M clips, 527 sound
  types). Its output layer is replaced with our 5 classes and the whole network is fine-tuned. About 4.2M parameters.
- **Input:** a 4-second window turned into a 128-band mel spectrogram.
- **Why 4 s:** the pretrained network gives broken outputs on windows shorter than about 3 s.
- **Code:** the network code is vendored in `third_party/EfficientAT` (MIT licence); the AudioSet weights are in
  `pretrained/`.

### Step 5: Train on the GPU (`train.py`, `data.py`)

```
python train.py --name my_run
```

- **Sampling:** each class is drawn equally often, and within a class a source recording is drawn first, so no single
  video dominates.
- **Augmentation:**
  - sounds mixed into other backgrounds;
  - random volume;
  - muffling (a mic in a bag or pocket);
  - mixup;
  - spectrogram masking.
- **Training setup:** mixed precision on the RTX 6000 Ada, batches built in background threads, and early stopping on
  the validation score. About 2 minutes per run.

### Step 6: Tune the hyperparameters (`tune.py`)

```
python tune.py
```

- **Search:** Optuna tried 24 settings in 20 minutes. Validation score: 0.911 for the defaults, 0.924 for the tuned
  settings (averaged over seeds).
- **Results:** the tuned values are written into `config.yaml` (marked `# tuned.`), and the old ones are kept in
  `config.before_tuning.yaml`.
- **Documentation:** `reports/TUNING.md` explains every hyperparameter, its search range, its old and new value, and
  how much it mattered.

### Step 7: Pick the final model (`compare_runs.py`)

```
python train.py --name seed_tuned_1 --seed 1      # likewise seeds 2, 3 (seed 42 = default)
python compare_runs.py seed_tuned_42 seed_tuned_1 seed_tuned_2 seed_tuned_3
```

- Four copies trained with different random seeds scored alike on test data, but their false alarms on everyday audio
  ranged from 1.9% to 12.9%.
- The final model is the **average of all four** (an ensemble): `runs/final_model/members.json` lists them, and
  `model.load_run()` loads it as one model.

### Step 8: Evaluate on unseen data (`evaluate.py`, `baseline_compare.py`)

```
python evaluate.py --run final_model
python baseline_compare.py
```

- **What it checks:**
  - the test fold;
  - a sweep of SOS thresholds;
  - a live-style scan of continuous recordings;
  - false alarms on Mendeley.
- **Threshold:** the SOS threshold (0.55) is chosen on the validation fold, not the test fold.
- **Report:** `runs/final_model/evaluation/EVALUATION.md`.

| Result (final model, threshold 0.55) | |
|---|---|
| Test accuracy / macro F1 | 97.3% / 0.963 (classical baseline 0.940) |
| Crashes + screams caught | 94.2% (precision 88.2%) |
| Live-style test (continuous MIVIA recordings) | 50 of 50 crashes, about 1.1 s after they start, 0 false alarms |
| Everyday audio (Mendeley "normal") wrongly triggering | 3.1% (baseline 8.3%) |
| Train vs test gap | about 2.5 points macro F1: mild overfitting (`reports/overfitting_check.csv`) |

### Step 9: Live microphone tool (`live_mic.py`)

- **How it listens:** a ring buffer fed by the sound card. Every 0.5 s the last 4 s are scored, and SOS fires when 2 of
  the last 3 windows agree.
- **Speed:** 78 ms per window on 4 CPU threads, well within the 0.5 s between windows.
- **Usage:** see Part B.

---

## Part B: Using it with a microphone

### 1. One-time setup on the laptop

You need Python 3.13 and the repository. You do **not** need a GPU or the datasets. The trained model
(`runs/final_model` plus its 4 member runs) and the pretrained weights are in the repository.

```powershell
cd sos_audio_model
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cpu
.venv\Scripts\python.exe -m pip install -r requirements-live.txt
```

(The training machine uses the CUDA build and the full `requirements.txt` instead.)

### 2. Check the microphone

```powershell
cd src
..\.venv\Scripts\python.exe live_mic.py --list-devices
```

This lists every microphone with a number. If the list is empty:
- plug in a USB microphone or headset;
- allow microphone access under **Windows Settings > Privacy & security > Microphone > Let desktop apps access your
  microphone**.

### 3. Start listening

```powershell
..\.venv\Scripts\python.exe live_mic.py --cpu
```

Add `--device 2` to use microphone number 2 from the list. The first 4 seconds fill the buffer; after that it prints
one line every half second:

```
   time   level  backgroun      crash     scream      siren  tire_skid   top
   12.5   -38.2       0.91       0.03       0.02       0.02       0.02   background ............
   13.0   -14.6       0.12       0.03       0.81       0.02       0.02   scream     ##########..
>>> SOS #1 at 13.0 s: SCREAM detected (P=0.81)
```

| Column | Meaning |
|---|---|
| `time` | seconds since start |
| `level` | input loudness in dBFS: about -60 is a quiet room, -20 is loud. If it stays near -100 or lower, the mic isn't picking anything up |
| five numbers | the model's probability for each class over the last 4 s (they add up to 1) |
| `top` + bar | the most likely class; the bar shows the higher of P(crash) and P(scream) |
| `>>> SOS` | printed when P(crash) or P(scream) >= threshold in 2 of the last 3 windows. It prints once per event, then `(SOS condition cleared)` when it calms down |

Stop with **Ctrl+C**. It then prints how many SOS events happened and how long the model took per window.

### 4. Options

| Option | Use |
|---|---|
| `--threshold 0.65` | Stricter: fewer false alarms (Mendeley tests: 1.3% instead of 3.1%), slightly more misses (92% instead of 94% caught) |
| `--threshold 0.45` | More sensitive: catches more, but more false alarms |
| `--consecutive 3` | Needs 3 of the last 4 windows to agree: fewer false alarms, about 0.5 s later |
| `--quiet` | Prints only SOS events |
| `--file recording.wav` | Runs a recording through the same real-time pipeline (add `--fast` to skip waiting) |
| `--save-alerts` | Saves the 6 s around each SOS to `sos_audio_model/alerts/` so you can hear what set it off. These are recordings of the room: delete them after checking (the folder is git-ignored) |
| `--run seed_tuned_3` | Uses a single network instead of the 4-network ensemble (about 4x faster, slightly less stable) |

### 5. Testing it safely

- **Screams:** play a scream sound from another device's speaker, or scream yourself in a private space.
- **Crashes:** play a car-crash recording (for example a test file from MIVIA) near the microphone.
- **False alarms:** leave it running with normal life around it (talking, music, TV, traffic) and count the SOS lines.
  If TV or music triggers it, raise `--threshold`.

### 6. What to expect

- **Delay:** SOS appears about 1 to 1.5 s after a crash or scream starts.
- **Your microphone sounds different from the training audio,** so accuracy on it may be lower than the test numbers.
- **Weak spots:** music and film sound cause most false alarms. In-car crashes and real (not acted) screams are less
  proven than roadside crashes and acted screams.
- **Privacy:** audio stays in memory, and only the last few seconds are kept. Nothing is sent anywhere and nothing is
  saved unless you use `--save-alerts`.
- **Not yet connected to the web app.** This is a terminal test tool; connecting it to Haven's SOS screen (browser
  microphone to the local backend) is the next step.

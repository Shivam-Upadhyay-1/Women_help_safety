# Haven SOS sound model

Detects **crash** and **scream** sounds (the SOS triggers) in live audio, and tells them apart from
**siren**, **tire skid** and everyday **background** sound. Trained on this workstation's GPU; meant to run on an
ordinary laptop inside the locally running Haven web app.

- Model: EfficientAT MobileNetV3 `mn10_as` (AudioSet-pretrained, about 4.2M parameters), fine-tuned, input = 4 s of
  32 kHz mono audio, output = probabilities for the 5 classes.
- Data: NINA (in-car audio) + MIVIA road (roadside microphone) + scream datasets (ASVP-ESD, LAION real screams).
  Mendeley is used only as a false-alarm test.
- **How it was built + how to use it with a microphone: [`FEATURE_GUIDE.md`](FEATURE_GUIDE.md)**
- Full feature documentation (data, EDA, model, hyperparameters, results, limitations):
  [`docs/SOS_AUDIO_MODEL.md`](../docs/SOS_AUDIO_MODEL.md)
- Environments: `requirements.txt` (training), `requirements-live.txt` (microphone use on a laptop)

## Folder layout

| Path | What it is |
|---|---|
| `config.yaml` | **Every setting and hyperparameter**, each with a comment on what it does. Tuned values are marked `# tuned.` |
| `src/common.py` | Paths, config loading; keeps all caches on D: |
| `src/build_index.py` | Step 1: one index of all clips mapped to the 5 classes, with group-aware folds |
| `src/eda.py` | Step 2: EDA, feature engineering, scream label audit, classical baseline |
| `src/preprocess.py` | Step 3: mono, 32 kHz, float16 cache of every clip, Mendeley and the MIVIA test streams |
| `src/model.py` | Spectrogram front end + EfficientAT network with a 5-class head |
| `src/data.py` | Class/group-balanced sampling and augmentation (background mixing, gain, low-pass, mixup) |
| `src/train.py` | Step 4: GPU training (bf16, prefetching, early stopping) |
| `src/tune.py` | Step 5: Optuna hyperparameter search; writes tuned values into `config.yaml` |
| `src/evaluate.py` | Step 6: test fold, threshold sweep, live-style streams, Mendeley false alarms |
| `src/compare_runs.py` | Compares runs and their ensemble under one protocol (threshold from validation) |
| `src/baseline_compare.py` | Scores the classical feature baseline on the same test fold and Mendeley |
| `reports/` | `eda/EDA_REPORT.md`, `PREPROCESSING.md`, `TUNING.md` (what was tuned, to what, and why) |
| `runs/<name>/` | One folder per training run: config used, history, `best.pt`, `evaluation/EVALUATION.md` |
| `third_party/EfficientAT` | Model code (MIT licence), `pretrained/` the AudioSet weights |

## Run it

From `sos_audio_model/src`, with `..\.venv\Scripts\python.exe` (CUDA PyTorch):

```
python build_index.py      # 1. index
python eda.py              # 2. EDA + features + scream audit + baseline
python preprocess.py       # 3. audio cache
python tune.py             # 5. hyperparameter search (about 20 min on the RTX 6000 Ada)
python train.py --name seed_tuned_42                 # 4. train with the tuned config.yaml (about 2 min each)
python train.py --name seed_tuned_1 --seed 1         #    ... and seeds 2, 3 the same way
python compare_runs.py seed_tuned_42 seed_tuned_1 seed_tuned_2 seed_tuned_3   # seeds + their ensemble
python evaluate.py --run final_model                 # 6. evaluate (final_model/members.json = the 4 seeds)
python baseline_compare.py                           # classical baseline on the same tests
```

`runs/final_model` holds no weights of its own: `members.json` lists the four seed runs and `model.load_run()`
averages them. Results and the reasoning behind every choice: [`docs/SOS_AUDIO_MODEL.md`](../docs/SOS_AUDIO_MODEL.md).

## Try it live (microphone)

From `sos_audio_model/src`:

```
..\.venv\Scripts\python.exe live_mic.py --list-devices      # which microphones Windows exposes
..\.venv\Scripts\python.exe live_mic.py                     # listen on the default microphone
..\.venv\Scripts\python.exe live_mic.py --device 2 --cpu    # pick a mic; run on the CPU like a normal laptop
..\.venv\Scripts\python.exe live_mic.py --file recording.wav   # same real-time pipeline on a recording
```

Every 0.5 s it prints the five class probabilities for the last 4 s and the input level (dBFS), and prints
`>>> SOS` when P(crash) or P(scream) reaches the threshold in 2 of the last 3 windows. Options: `--threshold`,
`--consecutive`, `--quiet` (SOS lines only), `--save-alerts` (writes the 6 s around each SOS to `alerts/` so you can
hear what triggered it; that is a recording of the room, so delete it after checking). Measured: 78 ms per window
for the 4-network ensemble on 4 CPU threads.

No microphone listed? Plug in a USB mic/headset and allow desktop apps under Windows Settings > Privacy & security
> Microphone.

## Changing hyperparameters to check for improvements

1. Edit a value in `config.yaml` (the comment says what it does; `reports/TUNING.md` lists the tuned values and
   the search ranges).
2. `python train.py --name try_<something>` then `python evaluate.py --run try_<something>`.
3. Compare `runs/try_<something>/evaluation/metrics.json` (or `EVALUATION.md`) with `runs/final_model/...`.
   Each run keeps a copy of the exact config it used.

## Splits (no leakage)

4 folds, group-aware: clips from the same source recording (NINA video, MIVIA mixture, ASVP actor) always stay in
one fold. MIVIA keeps its official folds A-D. Fold 3 = test (never used for training or tuning), fold 2 =
validation (early stopping, tuning), folds 0-1 = training.

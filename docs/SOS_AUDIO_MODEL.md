# Haven SOS sound model

Listens to live microphone audio and raises SOS when it hears a **crash** or a **scream**. It also recognises
**sirens**, **tire skids** and ordinary **background** sound, so those do not trigger SOS by mistake.

- Step-by-step build and microphone usage guide: [`sos_audio_model/FEATURE_GUIDE.md`](../sos_audio_model/FEATURE_GUIDE.md)
- Code, data cache, reports and trained runs: [`sos_audio_model/`](../sos_audio_model/README.md)
- Every setting and hyperparameter, with what it does: [`sos_audio_model/config.yaml`](../sos_audio_model/config.yaml)
- Trained on the GPU workstation; runs on an ordinary laptop inside the locally running web app (no GPU needed).

## At a glance

| | |
|---|---|
| Task | 5-class sound classification on 4 s windows; SOS = crash or scream |
| Model | EfficientAT MobileNetV3 `mn10_as`, AudioSet-pretrained, fine-tuned (about 4.2M parameters) |
| Input | 4 s of mono audio at 32 kHz, one window every 0.5 s in live use |
| Training data | NINA (in-car), MIVIA road (roadside), ASVP-ESD and LAION (screams): 5,585 clips, 7.1 h |
| False-alarm test | Mendeley danger dataset (19,339 one-second clips, never trained on) |
| Final model | Average (ensemble) of 4 tuned seed runs, SOS threshold 0.55 |
| Results (test) | Macro F1 **0.963**, SOS recall **94.2%** / precision 88.2%; live-style: 50/50 crashes, 0 false alarms; 3.1% false triggers on unseen everyday audio. See [Results](#results) |

## 1. Data

| Dataset | What it is | Used for | Classes it gives |
|---|---|---|---|
| NINA | Dashcam/phone audio inside cars, cut from YouTube videos (551 clips from 121 surviving videos) | train/test | siren (256), crash (10), tire skid (5), scream (7), background (273) |
| MIVIA road | Fixed roadside microphone, events mixed into traffic, 4 official folds | train/test + live-style streams | crash (200), tire skid (200), background (457, cut between events) |
| ASVP-ESD | Emotional sounds: screams, laughs, sighs, speech | train/test | scream (631 after audit), background (3,519: speech and non-distress vocal sounds) |
| LAION vocal bursts | Real recorded screams (AI-generated ones excluded) | train/test | scream (27 after audit) |
| Mendeley | "Women/children in danger" vs "normal", mostly music, speech and film sound | false-alarm test only | none |

Not used: ASVP cries, rage, panic and suffering (distress, but not screams), LAION's 1,300 synthetic screams,
NINA's 85 deleted YouTube videos, 36 corrupt Mendeley files.

**Mapping to the model's classes** is in [`src/build_index.py`](../sos_audio_model/src/build_index.py). NINA's
ambulance/firetruck/police become `siren`; its driving, talking, music, rain, pothole, horn, door and
acceleration clips become `background`.

## 2. Analysis (EDA) and feature engineering

Full report with figures: [`reports/eda/EDA_REPORT.md`](../sos_audio_model/reports/eda/EDA_REPORT.md).

- **Formats differ**: NINA 48/44.1 kHz stereo (YouTube-compressed), MIVIA 32 kHz mono, ASVP 16-48 kHz, Mendeley
  40 kHz. All are converted to 32 kHz mono.
- **Strong domain gap**: a classifier identifies the source dataset from 88 hand-made features with 99.7%
  accuracy. Because each class comes mostly from one dataset, a model could cheat by learning "MIVIA-sounding =
  crash". Training counters this by mixing every event into backgrounds from all datasets.
- **Loudness is a dataset artefact**: sirens average -12.7 dBFS (YouTube mastering) vs -25 to -32 dBFS for other
  classes, so training applies random gain.
- **Features that separate the classes** (medians): crashes peak in 0.14 s with strong onsets and broadband
  spectra; screams have pitch around 614 Hz; tire skids around 1,000 Hz and tonal; sirens are long and steady.
- **Redundant features** (|r| > 0.9): centroid~roll-off, RMS spread~dynamic range.
- **Scream label audit**: an independent AudioSet model (AST) scored every scream clip. 177 clips with almost no
  scream/shout/yell probability (< 0.02) were dropped: 85 ASVP, 92 of 119 LAION "real" screams.
- **Few source recordings**: NINA's 160 ambulance clips come from 5 videos, firetrucks from 4; MIVIA's 200 crashes
  are 48 recordings reused in several mixtures. Hence group-aware splits (below).
- **Classical baseline** (gradient-boosted trees on the 88 features, same test fold): macro F1 0.945, SOS F1
  0.883. The neural model has to beat this.

## 3. Preprocessing and splits

[`src/preprocess.py`](../sos_audio_model/src/preprocess.py), summary in
[`reports/PREPROCESSING.md`](../sos_audio_model/reports/PREPROCESSING.md).

- Mono (channel mean), 32 kHz (soxr high-quality resampling), stored float16. No loudness normalisation.
- **Folds**: 4 folds, never splitting a source recording (NINA video, MIVIA mixture, ASVP actor). MIVIA keeps its
  official folds A-D (checked: no crash/skid recording or background appears in two folds).
  Fold 3 = **test** (untouched until the end), fold 2 = **validation** (early stopping, tuning), folds 0-1 = training.
- **Window length 4 s, not 2 s**: the pretrained network was trained on 10 s clips; measured on its own example
  audio, its outputs collapse below about 3 s (at 2 s nearly every class scores 1.0) and are correct from 3.5 s.

## 4. Model

[`src/model.py`](../sos_audio_model/src/model.py)

- **Front end**: pre-emphasis, 1024-point STFT (800-sample window, 320-sample hop = 10 ms), 128 Kaldi mel bands,
  log, `(x + 4.5) / 5`. A re-implementation of EfficientAT's, verified to match it within 3e-5, because the original
  uses calls removed in current PyTorch.
- **Network**: MobileNetV3 with squeeze-excitation, AudioSet-pretrained (mAP 0.471). Its 527-class output layer is
  replaced by a 5-class layer; the whole network is fine-tuned.
- **Why this model**: near transformer accuracy at a size that runs continuously on a laptop CPU
  (a few ms per window). Larger models (BEATs, AST, PANNs CNN14) are too slow to run all the time.

## 5. Training

[`src/train.py`](../sos_audio_model/src/train.py), [`src/data.py`](../sos_audio_model/src/data.py)

- **Sampling**: each class drawn equally often; within a class a source recording first, then a clip.
- **Augmentation**: events placed inside background windows from any dataset at random event-to-background ratios;
  random gain; random low-pass (muffled microphone); waveform mixup; SpecAugment masks.
- **Optimisation**: AdamW, warm-up then cosine learning-rate decay, label smoothing, gradient clipping, bf16 mixed
  precision, early stopping on the validation score.
- **Speed**: batches built in background threads, validation windows kept on the GPU: about 3.7 s per epoch on the
  RTX 6000 Ada.
- **Validation score** (also the tuning objective): `0.5 * macro F1 + 0.5 * SOS F1`.

## 6. Hyperparameters

All in [`config.yaml`](../sos_audio_model/config.yaml); tuned with Optuna (TPE search, median pruning) on the
validation fold. The full table (what each does, search range, default, tuned value, importance) is generated in
[`reports/TUNING.md`](../sos_audio_model/reports/TUNING.md).

Search: 24 trials of 18 epochs (14 stopped early by pruning), 20.6 min on the GPU; trial 0 = the hand-set defaults.

| Hyperparameter | What it does | Effect of raising it | Default | **Tuned** |
|---|---|---|---|---|
| `train.lr` | Learning rate: size of each weight update | Faster learning, but unstable if too high | 6e-4 | **7.09e-4** |
| `train.weight_decay` | Pulls weights toward zero | Less overfitting, but can underfit | 1e-3 | **1.24e-5** |
| `train.batch_size` | Windows per update | Smoother, fewer updates per epoch | 96 | **128** |
| `train.label_smoothing` | Softens 0/1 targets | Less over-confident probabilities | 0.1 | **0.12** |
| `model.head_dropout` | Drops features before the output layer in training | Less overfitting | 0.2 | **0.408** |
| `augment.bg_mix_prob` | How often events are mixed into other backgrounds | More robust across recording setups | 0.7 | **0.671** |
| `augment.snr_db_min` | Quietest event-to-background ratio in that mixing (dB) | Lower = harder, quieter events | 0.0 | **5.16** |
| `augment.snr_db_max` | Loudest event-to-background ratio in that mixing (dB) | | 20.0 | **29.26** |
| `augment.mixup_prob` | How often two windows (and labels) are blended | Stronger regularisation | 0.5 | **0.148** |
| `augment.mixup_alpha` | How evenly they are blended | More even blends | 0.3 | **0.46** |
| `augment.freq_mask` | Largest block of hidden mel bands (SpecAugment) | Robust to missing frequencies | 24 | **28** |
| `augment.time_mask` | Largest block of hidden 10 ms frames (SpecAugment) | Robust to missing moments | 40 | **2** |
| `sos.threshold` | Probability a window needs to count toward SOS | Fewer false alarms, more misses | 0.5 | **0.55** (chosen on validation) |
| `sos.consecutive` | Windows that must agree before SOS (live) | Fewer false alarms, slightly later SOS | 2 | 2 |

What tuning learned: less weight decay, more head dropout, cleaner event mixing (events at least 5 dB above the
background) and almost no time masking work better here. The largest single influences (fANOVA importance) were
label smoothing, SpecAugment masks and mixup strength, but no parameter dominated (all 0.06-0.13).

**Tuning gain, measured honestly.** The best trial scored 0.940 on validation, but runs differ by about +/-0.01 from
random seed alone, so that number is partly luck. Retrained with several seeds (validation score):

| Settings | Seed runs | Mean |
|---|---|---|
| Hand-set defaults | 0.902, 0.918, 0.912 | 0.911 |
| Tuned | 0.914, 0.916, 0.933, 0.932 | **0.924** |

Fixed (not tuned): `window_s` 4.0 (see section 3), `sample_rate` 32000 and `n_mels` 128 (must match the pretrained
model), `epochs` 18 (equal to the tuning runs, because the cosine learning-rate schedule stretches over the epoch
count: with 40 epochs the rate stayed high too long and validation dropped to 0.928), `gain_db`, `lowpass_*`,
`zero_pad_prob`.

**To test a change**: edit `config.yaml`, then from `sos_audio_model/src`:

```
python train.py --name try_lr_low
python evaluate.py --run try_lr_low
```

and compare `runs/try_lr_low/evaluation/metrics.json` with `runs/final_model/evaluation/metrics.json`.

## 7. Final model: a 4-seed ensemble

The tuned settings were trained with 4 random seeds. On the test and Mendeley sets (threshold chosen on validation
for each) they scored alike on test clips but very differently on everyday audio:

| Model | Test macro F1 | Test SOS F1 | Mendeley "normal" false triggers |
|---|---|---|---|
| seed 42 | 0.949 | 0.877 | 2.3% |
| seed 1 | 0.954 | 0.887 | 12.9% |
| seed 2 | 0.962 | 0.911 | 6.6% |
| seed 3 | 0.971 | 0.928 | 1.9% |
| **average of all 4 (final)** | **0.963** | **0.911** | **3.1%** |

Validation does not predict that false-alarm spread, and picking the seed with the best Mendeley score would turn
the false-alarm test into a training decision. Averaging the four (an ensemble) is the standard fix for seed
variance and gives good, stable numbers everywhere. Caveat: this choice was made after seeing the spread above.
`runs/final_model/members.json` lists the four runs; `model.load_run()` loads it like a single model. Live cost is
four small networks per window, still a few milliseconds on a laptop CPU (distilling them into one network is a
possible later step). Full table: [`reports/run_comparison.md`](../sos_audio_model/reports/run_comparison.md).

## Results

Final ensemble, threshold 0.55, on data never used for training, tuning or model choice. Full report:
[`runs/final_model/evaluation/EVALUATION.md`](../sos_audio_model/runs/final_model/evaluation/EVALUATION.md).

**Test fold (1,394 clips)** vs the classical baseline on the same clips:

| | Classical baseline | **Final model** |
|---|---|---|
| Macro F1 (5 classes) | 0.940 | **0.963** |
| Accuracy | | 0.973 |
| SOS recall (crashes + screams caught) | 0.825 | **0.942** |
| SOS precision | | 0.882 |
| SOS F1 | 0.872 | **0.911** (0.922 counted the baseline's way) |
| Non-SOS clips that falsely trigger | 1.3% | 2.4% |
| Mendeley "normal" clips that trigger SOS | 8.3% | **3.1%** |

| Class | Precision | Recall | F1 | Clips |
|---|---|---|---|---|
| background | 0.990 | 0.979 | 0.984 | 1,077 |
| crash | 0.893 | 1.000 | 0.943 | 50 |
| scream | 0.890 | 0.931 | 0.910 | 173 |
| siren | 1.000 | 1.000 | 1.000 | 44 |
| tire skid | 1.000 | 0.960 | 0.980 | 50 |

**Live-style test** (15 one-minute MIVIA recordings scanned like a microphone, 4 s window every 0.5 s, SOS when 2 of
the last 3 windows agree): **50 of 50 crashes detected**, median 1.1 s after the crash starts, **0 false alarms**
in 0.26 h of traffic; 4 of 50 tire skids wrongly raised SOS.

**Mendeley false-alarm test** (19,339 one-second clips, never trained on): 3.1% of "normal" clips trigger SOS
(mostly mistaken for crash, 5.1%, or scream, 3.0%). "Danger" clips trigger 16-21%, which fits the analysis that most
of them are not screams.

**Threshold trade-off** (from the evaluation sweep): 0.65 would cut Mendeley false triggers to 1.3% and test false
triggers to 1.5% while still catching 92.4% of test crashes/screams; 0.45 would catch 95.1% at 6.2% Mendeley false
triggers. Change `sos.threshold` in `config.yaml`; the consecutive-window rule cuts live false alarms further.

**Overfitting check** (`reports/overfitting_check.csv`): same scoring on the training folds vs unseen folds.

| Final model | Accuracy | Macro F1 | SOS recall | False triggers |
|---|---|---|---|---|
| Training folds 0-1 | 0.989 | 0.988 | 0.993 | 1.1% |
| Validation fold 2 | 0.971 | 0.953 | 0.910 | 1.7% |
| Test fold 3 | 0.973 | 0.963 | 0.942 | 2.4% |

A small gap (about 2.5 points macro F1, 5 points SOS recall): mild overfitting, normal for this data size. Validation
and test agree, so tuning did not overfit the validation fold. Not ruled out by these splits: shortcuts tied to the
source datasets (each class still comes mostly from one dataset in every fold); the Mendeley results (3.1%, and
1.9-12.9% across seeds) are the evidence on genuinely new audio.

**Per dataset:** MIVIA 99.1% accuracy (all 50 crashes caught), ASVP 96.9% (92.7% of screams), NINA 98.3% but only 2
SOS clips in its test fold (1 caught), so in-car SOS detection is not yet demonstrated.

## External test: datasets the model has never seen

[`src/external_test.py`](../sos_audio_model/src/external_test.py) scores the final model, unchanged (threshold 0.55,
same window scoring), on outside datasets. Full report:
[`reports/EXTERNAL_TEST.md`](../sos_audio_model/reports/EXTERNAL_TEST.md). The audio is downloaded to
`External-Test-Datasets/` (git-ignored).

| Unseen dataset | Measure | Result | Own test fold |
|---|---|---|---|
| ESC-50 (2,000 Freesound clips, 50 everyday categories) | Siren vs background accuracy | **85.5%** | 97.3% accuracy |
| | Sirens recognised (40) | **25%** | 100% |
| | False SOS on clips without crash/scream | **10.2%** | 2.4% |
| Dynamic-SUPERB screaming set (40 clips) | Scream vs not accuracy | **67.5%** (recall 70%, false positives 35%) | 93% of screams caught |
| FSD50K evaluation set (10,231 real-world Freesound clips) | Screams that raise SOS (123) | **87.8%** (81.3% classed scream) | 93% |
| | Scream vs everyday accuracy | **92.3%**, but precision **14.4%** (F1 0.247) | 88% precision |
| | False SOS on everyday sounds (8,372) | **7.7%** (speech 13.0%, music 5.8%) | 2.4% |
| | Sirens recognised (55) | **9.1%** | 100% |
| | Shouts/yells raising SOS (164, borderline) | 33.5% | |
| | Impact sounds raising SOS (960, not car crashes) | 27.5% (23.6% classed crash) | |

**What this shows:** the model generalises much worse than the internal folds suggested, except for catching
screams. On real-world FSD50K screams it still raises SOS 87.8% of the time. False alarms are the problem: 7.7% of
everyday clips (13% of speech) trigger SOS, so on FSD50K only about 1 in 7 SOS alerts is a real scream. Sirens are
learned from only 9 NINA videos, so most outside sirens are called background (9-25% recognised). Sounds absent from training trigger false SOS: roosters
(83%) and cats (55%) as screams; glass breaking (68%), thunderstorms (43%) and fireworks (33%); crying babies (43%).
The fix is more varied training data (sirens, animals, impacts, everyday sound, unacted screams), keeping some
outside sets for testing only.

## Live microphone test

[`src/live_mic.py`](../sos_audio_model/src/live_mic.py) runs the final model on live microphone input in the
terminal: a 4 s ring buffer filled by the sound card callback (recording never pauses), scored every 0.5 s, SOS when
2 of the last 3 windows reach the threshold. `--file` feeds a recording through the same pipeline. Usage is in the
[feature README](../sos_audio_model/README.md#try-it-live-microphone).

Checked on the CPU (4 threads, as on an ordinary laptop): 78 ms per window for the 4-network ensemble.
On test-fold MIVIA recording 00043 (never trained on) it raised SOS for all 3 crashes, 1.0-1.7 s after each began,
and none for its 4 tire skids; on a test-fold ASVP scream it raised SOS 1.5 s after the scream began.

## Limitations

- **Weak on unseen datasets** (see External test): it still catches 87.8% of real-world FSD50K screams, but raises
  false SOS on 7.7-10.2% of everyday outside clips (13% of speech) and recognises only 9-25% of outside sirens. The
  internal test numbers are optimistic.
- **Crashes come almost only from MIVIA** (200 of 210); NINA has 10 in-car crashes from 2 videos. Crash detection
  on in-car or phone audio is less proven than on roadside audio.
- **Screams are mostly acted** (ASVP-ESD); real screams in the street will sound different.
- **Music and film sound are the main false-alarm source** (Mendeley: 5.1% of normal clips predicted crash). Adding
  music/TV audio as background training data (not Mendeley, which stays a test set) is the clearest next improvement.
- **The 0.26 h of live-style test audio is short**; "0 false alarms" there is not a per-day guarantee.
- **No recordings from the target laptops' microphones** yet. A short self-recorded test set (everyday noise plus
  played-back screams) is the best measure of false alarms per hour before release.
- The live web-app integration (browser microphone to the local backend, ONNX export) is a separate next step.

# Hyperparameter tuning

Optuna TPE search, 24 trials (14 stopped early by median pruning), 18 epochs each, 20.6 min on the GPU.
Trained on folds 0-1, scored on validation fold 2. The test fold is not touched by tuning.

Objective: `val_score = 0.5 * macro F1 (5 classes) + 0.5 * SOS F1 (crash or scream vs the rest)`.

- Hand-set defaults (trial 0): **0.9132**
- Best (trial 12): **0.9401** at epoch 13
- Best trial's validation metrics: macro_f1 0.965, sos_f1 0.915, val_score 0.940, sos_recall 0.943, sos_false_rate 0.022

| Hyperparameter | Section | What it does | Search range | Default | Tuned | Importance |
|---|---|---|---|---|---|---|
| `lr` | train | Learning rate: size of each weight update. Too high = unstable training, too low = slow/underfit. | [0.0001, 0.002, 'log'] | 0.0006 | **0.000709** | 0.06 |
| `weight_decay` | train | AdamW weight decay: pulls weights toward zero to limit overfitting. | [1e-05, 0.05, 'log'] | 0.001 | **1.2e-05** | 0.09 |
| `batch_size` | train | Windows per update. Larger = smoother gradients, fewer updates per epoch. | [48, 64, 96, 128] | 96 | **128** | 0.00 |
| `label_smoothing` | train | Softens one-hot targets so the model is less over-confident (better-calibrated probabilities). | [0.0, 0.2] | 0.1 | **0.120369** | 0.13 |
| `head_dropout` | model | Dropout before the output layer: randomly drops features in training to reduce overfitting. | [0.0, 0.5] | 0.2 | **0.408329** | 0.07 |
| `bg_mix_prob` | augment | How often an event is mixed into a background from another clip/dataset (domain robustness). | [0.3, 0.9] | 0.7 | **0.670698** | 0.08 |
| `snr_db_min` | augment | Quietest event-to-background ratio used in that mixing (lower = harder, distant events). | [-5.0, 10.0] | 0.0 | **5.159353** | 0.08 |
| `snr_db_max` | augment | Loudest event-to-background ratio used in that mixing. | [12.0, 30.0] | 20.0 | **29.264015** | 0.08 |
| `mixup_prob` | augment | How often a batch blends pairs of windows and their labels (mixup regularisation). | [0.0, 0.8] | 0.5 | **0.148009** | 0.07 |
| `mixup_alpha` | augment | Mixup blend strength: Beta(alpha, alpha); higher = more even blends. | [0.1, 1.0] | 0.3 | **0.46021** | 0.11 |
| `freq_mask` | augment | SpecAugment: largest block of mel bands hidden at once (robustness to missing frequencies). | [0, 48] | 24 | **28** | 0.12 |
| `time_mask` | augment | SpecAugment: largest block of time frames (10 ms each) hidden at once. | [0, 80] | 40 | **2** | 0.11 |

Importance = share of the score variation explained by that parameter (fANOVA); higher = matters more.

To try another value: edit it in `config.yaml`, run `python src/train.py --name <new_run>`, and compare `runs/<new_run>/summary.json` with the tuned run. The untuned file is saved as `config.before_tuning.yaml`.
"""Step 5: hyperparameter tuning with Optuna (TPE sampler + median pruning).

Each trial trains for `tuning.epochs` on folds 0-1 and scores on validation fold 2 (test fold 3 is never used).
Objective: val_score = 0.5 * macro F1 (5 classes) + 0.5 * SOS F1 (crash or scream vs the rest).

Writes:
  reports/tuning/trials.csv       every trial: parameters, score, state
  reports/TUNING.md               what each hyperparameter does, its search range, the old and the tuned value
  config.yaml                     tuned values written in place (comments kept); old file saved as config.before_tuning.yaml

    python tune.py                 # uses tuning.trials / tuning.epochs from config.yaml
    python tune.py --trials 10
"""
import argparse
import copy
import json
import re
import shutil
import time

import optuna
import pandas as pd

from common import REPORTS, ROOT, RUNS, load_config
from train import train

# where each tunable lives in config.yaml, and what it does (for the report)
PARAMS = {
    "lr": ("train", "Learning rate: size of each weight update. Too high = unstable training, too low = slow/underfit."),
    "weight_decay": ("train", "AdamW weight decay: pulls weights toward zero to limit overfitting."),
    "batch_size": ("train", "Windows per update. Larger = smoother gradients, fewer updates per epoch."),
    "label_smoothing": ("train", "Softens one-hot targets so the model is less over-confident (better-calibrated probabilities)."),
    "head_dropout": ("model", "Dropout before the output layer: randomly drops features in training to reduce overfitting."),
    "bg_mix_prob": ("augment", "How often an event is mixed into a background from another clip/dataset (domain robustness)."),
    "snr_db_min": ("augment", "Quietest event-to-background ratio used in that mixing (lower = harder, distant events)."),
    "snr_db_max": ("augment", "Loudest event-to-background ratio used in that mixing."),
    "mixup_prob": ("augment", "How often a batch blends pairs of windows and their labels (mixup regularisation)."),
    "mixup_alpha": ("augment", "Mixup blend strength: Beta(alpha, alpha); higher = more even blends."),
    "freq_mask": ("augment", "SpecAugment: largest block of mel bands hidden at once (robustness to missing frequencies)."),
    "time_mask": ("augment", "SpecAugment: largest block of time frames (10 ms each) hidden at once."),
}


def suggest(trial, space):
    out = {}
    for name, spec in space.items():
        if isinstance(spec[0], (int, float)) and len(spec) == 3 and spec[2] == "log":
            out[name] = trial.suggest_float(name, spec[0], spec[1], log=True)
        elif all(isinstance(v, int) for v in spec) and len(spec) > 2:
            out[name] = trial.suggest_categorical(name, spec)
        elif all(isinstance(v, int) for v in spec):
            out[name] = trial.suggest_int(name, spec[0], spec[1])
        else:
            out[name] = trial.suggest_float(name, float(spec[0]), float(spec[1]))
    if out.get("snr_db_max", 99) <= out.get("snr_db_min", -99):
        out["snr_db_max"] = out["snr_db_min"] + 5.0
    return out


def apply(cfg, params):
    cfg = copy.deepcopy(cfg)
    for k, v in params.items():
        cfg[PARAMS[k][0]][k] = v
    return cfg


def write_config(params):
    """Replace values in config.yaml in place, keeping every comment. Marks each tuned line."""
    path = ROOT / "config.yaml"
    shutil.copy(path, ROOT / "config.before_tuning.yaml")
    fmt = lambda v: (f"{v:.3g}" if abs(v) < 1e-2 else f"{round(v, 3)}") if isinstance(v, float) else str(v)  # noqa: E731
    out, section = [], None
    line_re = re.compile(r"^(\s+)(\w+):(\s*)([^\s#]+)(\s*)(#\s*(?:tun(?:ed|able)\.\s*)?)?(.*)$")
    for line in path.read_text(encoding="utf-8").splitlines():
        top = re.match(r"^(\w+):", line)
        if top:
            section = top.group(1)
        m = line_re.match(line)
        if m and section and m.group(2) in params and PARAMS[m.group(2)][0] == section:
            indent, key, sp, _, sp2, _, rest = m.groups()
            line = f"{indent}{key}:{sp}{fmt(params[key])}{sp2 or ' '}# tuned. {rest}".rstrip()
        out.append(line)
    nl = "\r\n" if b"\r\n" in (ROOT / "config.before_tuning.yaml").read_bytes() else "\n"
    path.write_bytes((nl.join(out) + nl).encode("utf-8"))   # keep the file's own line endings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=None)
    ap.add_argument("--epochs", type=int, default=None)
    args = ap.parse_args()
    cfg = load_config()
    t = cfg["tuning"]
    n_trials, epochs = args.trials or t["trials"], args.epochs or t["epochs"]
    d = cfg["data"]
    train_folds = [f for f in range(d["n_folds"]) if f not in (d["test_fold"], d["val_fold"])]
    out = REPORTS / "tuning"
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def objective(trial):
        params = suggest(trial, t["space"])
        run = RUNS / "tuning" / f"trial_{trial.number:03d}"
        s = train(apply(cfg, params), run, train_folds, d["val_fold"], trial=trial, epochs=epochs,
                  log=lambda *_: None)
        trial.set_user_attr("best_epoch", s["best_epoch"])
        trial.set_user_attr("metrics", s.get("best_val_metrics", {}))
        print(f"trial {trial.number}: val_score={s['best_val_score']:.4f} (epoch {s['best_epoch']}) "
              f"{json.dumps({k: round(v, 5) if isinstance(v, float) else v for k, v in params.items()})}", flush=True)
        (run / "best.pt").unlink(missing_ok=True)       # keep disk use small; only the final model is kept
        return s["best_val_score"]

    # trial 0 = current config values, so tuning can only improve on the hand-set defaults
    defaults = {k: cfg[PARAMS[k][0]][k] for k in t["space"]}
    study = optuna.create_study(direction="maximize", sampler=optuna.samplers.TPESampler(seed=d["seed"]),
                                pruner=optuna.pruners.MedianPruner(n_startup_trials=6, n_warmup_steps=6))
    study.enqueue_trial(defaults)
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    study.optimize(objective, n_trials=n_trials)

    df = study.trials_dataframe()
    df.to_csv(out / "trials.csv", index=False)
    best = study.best_trial
    write_config(best.params)
    imp = {}
    try:
        imp = optuna.importance.get_param_importances(study)
    except Exception:
        pass

    lines = ["# Hyperparameter tuning", "",
             f"Optuna TPE search, {len(study.trials)} trials ({sum(tr.state.name == 'PRUNED' for tr in study.trials)} "
             f"stopped early by median pruning), {epochs} epochs each, {round((time.time() - t0) / 60, 1)} min on the GPU.",
             "Trained on folds 0-1, scored on validation fold 2. The test fold is not touched by tuning.", "",
             "Objective: `val_score = 0.5 * macro F1 (5 classes) + 0.5 * SOS F1 (crash or scream vs the rest)`.", "",
             f"- Hand-set defaults (trial 0): **{study.trials[0].value:.4f}**",
             f"- Best (trial {best.number}): **{best.value:.4f}** at epoch {best.user_attrs.get('best_epoch')}",
             f"- Best trial's validation metrics: " + ", ".join(
                 f"{k} {v:.3f}" for k, v in best.user_attrs.get("metrics", {}).items() if k != "loss"), "",
             "| Hyperparameter | Section | What it does | Search range | Default | Tuned | Importance |",
             "|---|---|---|---|---|---|---|"]
    for k, spec in t["space"].items():
        v = best.params[k]
        lines.append(f"| `{k}` | {PARAMS[k][0]} | {PARAMS[k][1]} | {spec} | {defaults[k]} | "
                     f"**{round(v, 6) if isinstance(v, float) else v}** | {imp.get(k, 0):.2f} |")
    lines += ["", "Importance = share of the score variation explained by that parameter (fANOVA); higher = matters more.",
              "", "To try another value: edit it in `config.yaml`, run `python src/train.py --name <new_run>`, and compare "
              "`runs/<new_run>/summary.json` with the tuned run. The untuned file is saved as `config.before_tuning.yaml`."]
    (REPORTS / "TUNING.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

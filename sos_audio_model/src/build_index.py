"""Step 1: one index of every clip from every dataset, mapped to the model's 5 classes.

Output: data/index.csv with columns
    path, dataset, label, orig_label, group, fold, duration_s, sample_rate, channels
- label: background | crash | scream | siren | tire_skid  (training/test datasets)
         normal | danger_women | danger_child             (Mendeley, external test only)
         excluded                                          (kept for the record, never used)
- group: the source recording. Clips of one group always share a fold, so near-identical audio never sits in
         both train and test (NINA: video, MIVIA: 1-min mixture, ASVP: actor, LAION: clip, Mendeley: recording).
- fold:  0-3 (MIVIA keeps its official folds A-D), -1 for Mendeley.
"""
import csv
import re

import numpy as np
import pandas as pd
import soundfile as sf
from sklearn.model_selection import StratifiedGroupKFold

from common import ASVP, DATA, LAION, MENDELEY, MIVIA, NINA, load_config

NINA_MAP = {"crash": "crash", "tire": "tire_skid", "scream": "scream",
            "ambulance": "siren", "firetruck": "siren", "police": "siren",
            "driving": "background", "talking": "background", "music": "background", "meteo": "background",
            "pothole": "background", "horn": "background", "door": "background", "acceleration": "background"}
MIVIA_MAP = {"crash": "crash", "tire": "tire_skid", "background": "background"}
# ASVP-ESD non-speech sound codes (10th field of the file name). 16 = scream.
# Distress sounds that are not screams (cry, rage, panic, suffering) are excluded: neither scream nor safe background.
ASVP_EXCLUDE = {"14": "cry", "15": "rage", "36": "panic", "44": "suffering"}


def info(path):
    i = sf.info(path)
    return i.duration, i.samplerate, i.channels


def nina_rows():
    for r in csv.DictReader(open(NINA / "metadata.csv", encoding="utf-8")):
        yield dict(path=NINA / r["file"], dataset="nina", label=NINA_MAP[r["label"]], orig_label=r["label"],
                   group=f"nina:{r['video_id']}", fold=None)


def mivia_rows():
    for r in csv.DictReader(open(MIVIA / "metadata.csv", encoding="utf-8")):
        yield dict(path=MIVIA / r["file"], dataset="mivia", label=MIVIA_MAP[r["label"]], orig_label=r["label"],
                   group=f"mivia:{r['source_file']}", fold="ABCD".index(r["fold"]))


def asvp_rows():
    for p in sorted(ASVP.rglob("*.wav")):
        f = p.stem.split("-")
        actor = p.parent.name
        if len(f) < 9:
            label, orig = "excluded", "bad_name"
        elif f[1] == "01":                                  # speech (any emotion): ordinary voice = background
            label, orig = "background", f"speech_emotion_{f[2]}"
        elif f[1] == "02" and len(f) >= 10 and f[9] == "16":
            label, orig = "scream", "scream"
        elif f[1] == "02" and len(f) >= 10 and f[9] in ASVP_EXCLUDE:
            label, orig = "excluded", ASVP_EXCLUDE[f[9]]
        elif f[1] == "02" and len(f) >= 10 and re.fullmatch(r"\d\d", f[9]) and f[9] != "77":
            label, orig = "background", f"nonspeech_{f[9]}"  # laugh, sigh, breath, surprise, disgust...
        else:
            label, orig = "excluded", "unknown_code"
        yield dict(path=p, dataset="asvp", label=label, orig_label=orig, group=f"asvp:{actor}", fold=None)


def laion_rows(include_synthetic):
    import json
    for j in sorted(LAION.glob("*.json")):
        meta = json.loads(j.read_text(encoding="utf-8"))
        audio = j.with_suffix("." + meta.get("audio_format", "ogg"))
        if not audio.exists():
            audio = next(iter(LAION.glob(j.stem + ".*[!n]")), None)
        real = meta.get("source") == "real"
        label = "scream" if (real or include_synthetic) else "excluded"
        yield dict(path=audio, dataset="laion", label=label, orig_label="real" if real else "synthetic",
                   group=f"laion:{j.stem}", fold=None)


def mendeley_rows():
    names = {"Normal": "normal", "Women": "danger_women", "Child": "danger_child"}
    for p in sorted(MENDELEY.rglob("*.wav")):
        split, cls = p.parent.parent.name, p.parent.name
        m = re.match(r"(\d+)_(\d+)", p.stem)
        yield dict(path=p, dataset="mendeley", label=names[cls], orig_label=f"{split}/{cls}",
                   group=f"mendeley:{cls}:{m.group(1) if m else p.stem}", fold=-1)


def assign_folds(df, n_folds, seed):
    """Group-aware, label-stratified folds for datasets without official folds."""
    for ds in ("nina", "asvp", "laion"):
        sel = (df.dataset == ds) & (df.label != "excluded")
        sub = df[sel]
        if sub.empty:
            continue
        if sub.group.nunique() < n_folds:
            folds = sub.group.map({g: i % n_folds for i, g in enumerate(sorted(sub.group.unique()))})
        else:
            sgkf = StratifiedGroupKFold(n_splits=n_folds, shuffle=True, random_state=seed)
            folds = pd.Series(index=sub.index, dtype=int)
            for k, (_, te) in enumerate(sgkf.split(sub, sub.label, sub.group)):
                folds.iloc[te] = k
        df.loc[sel, "fold"] = folds.astype(int)
    df.loc[df.label == "excluded", "fold"] = -2
    return df


def main():
    cfg = load_config()
    rows = [*nina_rows(), *mivia_rows(), *asvp_rows(),
            *laion_rows(cfg["data"]["include_laion_synthetic"]), *mendeley_rows()]
    good, bad = [], 0
    for r in rows:
        try:
            r["duration_s"], r["sample_rate"], r["channels"] = info(r["path"])
            good.append(r)
        except Exception:
            bad += 1   # unreadable (e.g. a Mendeley file still downloading)
    df = pd.DataFrame(good)
    df = assign_folds(df, cfg["data"]["n_folds"], cfg["data"]["seed"])
    df["fold"] = df["fold"].astype(int)
    df["path"] = df["path"].map(lambda p: str(p))
    df.to_csv(DATA / "index.csv", index=False)

    print(f"{len(df)} clips indexed, {bad} unreadable skipped -> {DATA / 'index.csv'}")
    used = df[df.fold >= 0]
    print(pd.crosstab([used.dataset], used.label, margins=True))
    print("\nclips per fold and label (train/val/test datasets):")
    print(pd.crosstab(used.fold, used.label, margins=True))
    print("\nexcluded:", df[df.label == "excluded"].orig_label.value_counts().to_dict())
    print("Mendeley (external test):", df[df.dataset == "mendeley"].label.value_counts().to_dict())


if __name__ == "__main__":
    np.random.seed(0)
    main()

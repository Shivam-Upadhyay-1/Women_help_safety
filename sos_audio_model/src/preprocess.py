"""Step 3: preprocessing. Decodes every used clip once into a GPU-ready cache.

- Filters: classes in config, fold >= 0, scream audit (config: scream_audit_*).
- Converts to mono (channel mean), resamples to 32 kHz (soxr high quality), stores float16.
- No loudness normalisation: loudness carries information (crashes are loud); level differences between datasets
  are handled by random gain in training instead.
- Also caches Mendeley (false-alarm test) and the full 1-minute MIVIA mixtures of the val/test folds with their
  event times, for stream-level evaluation that mimics live microphone input.

Outputs in data/cache/:  clips_audio.npy + clips.csv,  mendeley_audio.npy + mendeley.csv,
                         streams_audio.npy + streams.csv + stream_events.csv,  PREPROCESSING.md (summary)
"""
import xml.etree.ElementTree as ET

import common  # noqa: F401
import librosa
import numpy as np
import pandas as pd
import soundfile as sf
from joblib import Parallel, delayed

from common import DATA, PROJECT, REPORTS, load_config

CACHE = DATA / "cache"
CACHE.mkdir(exist_ok=True)


def decode(path, sr):
    y, s = sf.read(path, dtype="float32", always_2d=True)
    y = y.mean(axis=1)
    if s != sr:
        y = librosa.resample(y, orig_sr=s, target_sr=sr, res_type="soxr_hq")
    return np.clip(y, -1, 1).astype(np.float16)


def pack(df, sr, name):
    librosa.resample(np.zeros(1000, dtype=np.float32), orig_sr=48000, target_sr=sr)  # warm-up before workers
    audio = Parallel(n_jobs=16, batch_size=32)(delayed(decode)(p, sr) for p in df.path)
    lengths = np.array([len(a) for a in audio])
    df = df.copy()
    df["offset"] = np.concatenate([[0], np.cumsum(lengths)[:-1]])
    df["length"] = lengths
    np.save(CACHE / f"{name}_audio.npy", np.concatenate(audio))
    df.to_csv(CACHE / f"{name}.csv", index=False)
    return df


def main():
    cfg = load_config()
    d = cfg["data"]
    sr, classes = d["sample_rate"], d["classes"]
    idx = pd.read_csv(DATA / "index.csv")
    audit = pd.read_csv(REPORTS / "eda" / "scream_audit.csv")
    drop = set(audit[(audit.p_scream_like < d["scream_audit_min_prob"]) &
                     audit.dataset.isin(d["scream_audit_datasets"])].path)

    used = idx[(idx.fold >= 0) & idx.label.isin(classes) & ~idx.path.isin(drop)].reset_index(drop=True)
    used["label_id"] = used.label.map({c: i for i, c in enumerate(classes)})
    clips = pack(used, sr, "clips")

    mend = idx[idx.dataset == "mendeley"].reset_index(drop=True)
    mend = pack(mend, sr, "mendeley")

    # full MIVIA mixtures (val + test folds) with event annotations, for live-stream style evaluation
    src = PROJECT / "MIVIA_ROAD_DB1" / "MIVIA_ROAD_DB1" / "audio"
    names = {2: "tire_skid", 3: "crash"}
    srows, erows = [], []
    for fold_letter, fold in (("C", 2), ("D", 3)):
        for xml in sorted((src / fold_letter).glob("*.xml")):
            wav = xml.parent / "v2" / f"{xml.stem}_1.wav"
            srows.append({"stream": xml.stem, "fold": fold, "path": str(wav)})
            for it in ET.parse(xml).getroot().find("events"):
                erows.append({"stream": xml.stem, "label": names[int(it.findtext("CLASS_ID"))],
                              "start_s": float(it.findtext("STARTSECOND")), "end_s": float(it.findtext("ENDSECOND"))})
    streams = pack(pd.DataFrame(srows), sr, "streams")
    pd.DataFrame(erows).to_csv(CACHE / "stream_events.csv", index=False)

    hours = lambda df: df.length.sum() / sr / 3600  # noqa: E731
    lines = ["# Preprocessing summary", "",
             f"- Format: mono, {sr} Hz, float16 (soxr_hq resampling). No loudness normalisation.",
             f"- Scream audit dropped {len(drop)} clips ({', '.join(f'{k} {v}' for k, v in audit[audit.path.isin(drop)].dataset.value_counts().items())}).",
             f"- Training/validation/test clips: {len(clips)} ({hours(clips):.2f} h)",
             f"- Mendeley false-alarm test: {len(mend)} clips ({hours(mend):.2f} h)",
             f"- MIVIA streams for live-style evaluation: {len(streams)} files ({hours(streams):.2f} h), "
             f"{len(erows)} events", "",
             "Clips per fold and class after filtering (fold 3 = test, fold 2 = validation):", "",
             pd.crosstab(clips.fold, clips.label, margins=True).to_markdown(), "",
             "Audio hours per class:", "",
             (clips.groupby("label").length.sum() / sr / 3600).round(3).rename("hours").to_frame().to_markdown()]
    (REPORTS / "PREPROCESSING.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

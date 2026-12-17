"""External test: score the final model on datasets it has never seen (no training, no tuning, no threshold change).

Datasets (downloaded to External-Test-Datasets/ in the repository root, not committed):
  ESC-50       2,000 x 5 s environmental clips, 50 categories (Freesound). Siren -> siren; everything else is
               non-SOS background, so any SOS there is a false alarm.
  FSD50K eval  10,231 Freesound clips with AudioSet-style labels. Screaming -> scream (SOS), Siren -> siren,
               clips with no distress/impact label -> everyday background. Impact sounds (explosion, shatter, slam...)
               are reported separately: FSD50K has no car-crash label.
  Screaming    Dynamic-SUPERB human-screaming detection set (yes/no per clip) -> scream vs not scream.

Scoring is identical to evaluate.py: 4 s windows every 0.5 s (short clips zero-padded), class = highest mean
probability, SOS = any window with P(crash) or P(scream) >= the run's sos.threshold.

    python external_test.py --run final_model
Writes reports/EXTERNAL_TEST.md and reports/external_test.json.
"""
import argparse
import csv
import io
import json
import zipfile
from pathlib import Path

import common  # noqa: F401
import numpy as np
import pandas as pd
import soundfile as sf
import soxr
import torch
from joblib import Parallel, delayed

from common import PROJECT, REPORTS, RUNS
from data import eval_windows
from model import load_run

EXT = PROJECT / "External-Test-Datasets"
DISTRESS = {"Screaming", "Yell", "Shout", "Crying_and_sobbing", "Siren", "Alarm", "Emergency_vehicle"}
IMPACT = {"Explosion", "Shatter", "Slam", "Crack", "Thump_and_thud", "Gunshot_and_gunfire", "Crash_cymbal",
          "Glass", "Breaking", "Smash_and_crash"}


def decode(src, sr):
    """src: file path or raw bytes. Returns mono float32 at sr."""
    y, s = sf.read(io.BytesIO(src) if isinstance(src, (bytes, bytearray)) else src, dtype="float32", always_2d=True)
    y = y.mean(1)
    return soxr.resample(y, s, sr, quality="HQ") if s != sr else y


def score(model, items, cfg, device, chunk=256):
    """items: list of audio sources. Returns (mean probs per clip, max SOS prob per clip)."""
    d = cfg["data"]
    sr, W, hop = d["sample_rate"], int(d["window_s"] * d["sample_rate"]), int(d["eval_hop_s"] * d["sample_rate"])
    sos_idx = [d["classes"].index(c) for c in d["sos_classes"]]
    mean_p, sos_p = [], []
    for s in range(0, len(items), chunk):
        audio = Parallel(n_jobs=16)(delayed(decode)(x, sr) for x in items[s:s + chunk])
        wins = [eval_windows(a, W, hop) for a in audio]
        owner = np.concatenate([np.full(len(w), i) for i, w in enumerate(wins)])
        allw = torch.from_numpy(np.concatenate(wins))
        probs = []
        with torch.no_grad():
            for b in range(0, len(allw), 512):
                xb = allw[b:b + 512].to(device)
                with torch.autocast(device_type="cuda", dtype=torch.bfloat16, enabled=device.type == "cuda"):
                    probs.append(torch.softmax(model(xb).float(), 1).cpu().numpy())
        probs = np.concatenate(probs)
        for i in range(len(wins)):
            p = probs[owner == i]
            mean_p.append(p.mean(0))
            sos_p.append(p[:, sos_idx].max())
        print(f"  scored {min(s + chunk, len(items))}/{len(items)}", flush=True)
    return np.array(mean_p), np.array(sos_p)


def binary(y_true, y_pred):
    y_true, y_pred = np.asarray(y_true, bool), np.asarray(y_pred, bool)
    tp, fp = (y_true & y_pred).sum(), (~y_true & y_pred).sum()
    fn, tn = (y_true & ~y_pred).sum(), (~y_true & ~y_pred).sum()
    prec = tp / max(1, tp + fp)
    rec = tp / max(1, tp + fn)
    return {"accuracy": float((tp + tn) / len(y_true)), "precision": float(prec), "recall": float(rec),
            "f1": float(2 * prec * rec / max(1e-9, prec + rec)), "positives": int(y_true.sum()),
            "negatives": int((~y_true).sum()), "false_positive_rate": float(fp / max(1, fp + tn))}


def load_esc50():
    z = EXT / "ESC-50" / "ESC-50-master.zip"
    root = EXT / "ESC-50" / "ESC-50-master"
    if not root.exists():
        zipfile.ZipFile(z).extractall(EXT / "ESC-50")
    meta = pd.read_csv(root / "meta" / "esc50.csv")
    meta["src"] = meta.filename.map(lambda f: str(root / "audio" / f))
    return meta


def load_fsd50k():
    root = EXT / "FSD50K"
    audio_dir = root / "FSD50K.eval_audio"
    if not audio_dir.exists():
        extract_split_zip([root / "FSD50K.eval_audio.z01", root / "FSD50K.eval_audio.zip"], root)
    rows = list(csv.DictReader(open(root / "FSD50K.ground_truth" / "eval.csv", encoding="utf-8")))
    df = pd.DataFrame(rows)
    df["labels"] = df["labels"].str.split(",")
    df["src"] = df.fname.map(lambda f: str(audio_dir / f"{f}.wav"))
    return df


class _Joined:
    """Read-only view of several files as one byte stream (the parts of a split zip, in order)."""

    def __init__(self, parts):
        self.parts = [Path(p) for p in parts]
        self.starts, pos = [], 0
        for p in self.parts:
            self.starts.append(pos)
            pos += p.stat().st_size
        self.size = pos
        self.handles = [open(p, "rb") for p in self.parts]

    def read(self, offset, n):
        out = bytearray()
        while n > 0:
            i = max(k for k, s in enumerate(self.starts) if s <= offset)
            h = self.handles[i]
            h.seek(offset - self.starts[i])
            chunk = h.read(min(n, self.parts[i].stat().st_size - (offset - self.starts[i])))
            if not chunk:
                break
            out += chunk
            offset += len(chunk)
            n -= len(chunk)
        return bytes(out)

    def close(self):
        for h in self.handles:
            h.close()


def extract_split_zip(parts, out):
    """Extract a split zip (.z01 ... .zip; Python's zipfile refuses these). Offsets in a split archive are
    relative to the start of the part ('disk') they sit on, so each is shifted by that part's start."""
    import struct
    import zlib
    j = _Joined(parts)
    try:
        tail = j.read(max(0, j.size - (1 << 20)), min(j.size, 1 << 20))
        base = j.size - len(tail)
        loc = tail.rfind(b"PK\x06\x07")                   # zip64 end-of-central-directory locator
        if loc >= 0:
            _, z64_disk, z64_off, _ = struct.unpack("<IIQI", tail[loc:loc + 20])
            rec = j.read(j.starts[z64_disk] + z64_off, 56)
            (_, _, _, _, _, cd_disk, _, n_entries, cd_size, cd_off) = struct.unpack("<IQHHIIQQQQ", rec)
        else:
            e = tail.rfind(b"PK\x05\x06")
            (_, _, cd_disk, _, n_entries, cd_size, cd_off, _) = struct.unpack("<IHHHHIIH", tail[e:e + 22])
        cd = j.read(j.starts[cd_disk] + cd_off, cd_size)
        p, done = 0, 0
        while p < len(cd) and cd[p:p + 4] == b"PK\x01\x02":
            (method, crc, csize, usize, nlen, xlen, clen, disk, lh_off) = (
                struct.unpack("<H", cd[p + 10:p + 12])[0], *struct.unpack("<III", cd[p + 16:p + 28]),
                *struct.unpack("<HHH", cd[p + 28:p + 34]), struct.unpack("<H", cd[p + 34:p + 36])[0],
                struct.unpack("<I", cd[p + 42:p + 46])[0])
            name = cd[p + 46:p + 46 + nlen].decode("utf-8", "replace")
            extra = cd[p + 46 + nlen:p + 46 + nlen + xlen]
            q = 0
            while q + 4 <= len(extra):                     # zip64 extra field holds the real sizes/offset/disk
                hid, hlen = struct.unpack("<HH", extra[q:q + 4])
                if hid == 1:
                    vals, k = extra[q + 4:q + 4 + hlen], 0
                    if usize == 0xFFFFFFFF:
                        usize = struct.unpack("<Q", vals[k:k + 8])[0]; k += 8
                    if csize == 0xFFFFFFFF:
                        csize = struct.unpack("<Q", vals[k:k + 8])[0]; k += 8
                    if lh_off == 0xFFFFFFFF:
                        lh_off = struct.unpack("<Q", vals[k:k + 8])[0]; k += 8
                    if disk == 0xFFFF:
                        disk = struct.unpack("<I", vals[k:k + 4])[0]
                q += 4 + hlen
            p += 46 + nlen + xlen + clen
            dest = out / name
            if name.endswith("/"):
                dest.mkdir(parents=True, exist_ok=True)
                continue
            lh_abs = j.starts[disk] + lh_off
            lh = j.read(lh_abs, 30)
            ln, lx = struct.unpack("<HH", lh[26:30])
            data = j.read(lh_abs + 30 + ln + lx, csize)
            raw = zlib.decompress(data, -15) if method == 8 else data
            if zlib.crc32(raw) != crc:
                raise ValueError(f"CRC mismatch in {name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            done += 1
        print(f"  extracted {done} files from split archive", flush=True)
    finally:
        j.close()


def load_screaming():
    df = pd.read_parquet(EXT / "Screaming-DynamicSuperb" / "test.parquet")
    audio_col = next(c for c in df.columns if c.lower() in ("audio", "file", "wav"))
    label_col = next(c for c in df.columns if c.lower() in ("label", "answer", "target"))
    df["src"] = df[audio_col].map(lambda a: a["bytes"] if isinstance(a, dict) else a)
    df["is_scream"] = df[label_col].astype(str).str.strip().str.lower().str.startswith("yes")
    return df


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="final_model")
    ap.add_argument("--datasets", default="esc50,fsd50k,screaming", help="comma list of datasets to test")
    args = ap.parse_args()
    want = set(args.datasets.split(","))
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model, cfg = load_run(RUNS / args.run, device)
    classes = cfg["data"]["classes"]
    thr = cfg["sos"]["threshold"]
    res, rep = {"run": args.run, "threshold": thr}, [
        f"# External test: run `{args.run}` on datasets it has never seen", "",
        f"No retraining, no tuning, no threshold change (SOS threshold {thr}). Scoring identical to the internal "
        "evaluation: 4 s windows every 0.5 s; class = highest mean probability; SOS = any window with "
        "P(crash) or P(scream) >= threshold.", ""]

    # ---------------- ESC-50 ----------------
    if "esc50" in want and (EXT / "ESC-50" / "ESC-50-master.zip").exists():
        print("ESC-50 ...", flush=True)
        m = load_esc50()
        mp, sp = score(model, list(m.src), cfg, device)
        pred = np.array(classes)[mp.argmax(1)]
        true = np.where(m.category == "siren", "siren", "background")
        sos = sp >= thr
        per_cat = (pd.DataFrame({"category": m.category, "sos": sos, "pred": pred})
                   .groupby("category").agg(clips=("sos", "size"), sos_rate=("sos", "mean"),
                                            top_pred=("pred", lambda s: s.value_counts().index[0])))
        worst = per_cat.sort_values("sos_rate", ascending=False).head(8)
        r = {"clips": len(m), "accuracy_siren_vs_background": float((pred == true).mean()),
             "siren_recall": float((pred[true == "siren"] == "siren").mean()),
             "siren_precision": float((true[pred == "siren"] == "siren").mean()) if (pred == "siren").any() else 0.0,
             "sos_false_trigger_rate": float(sos.mean()),
             "worst_categories": worst.reset_index().to_dict("records")}
        res["esc50"] = r
        rep += ["## ESC-50 (2,000 clips, 50 everyday sound categories, no screams or crashes)", "",
                f"- **Accuracy (siren vs background): {r['accuracy_siren_vs_background']:.1%}**",
                f"- Siren: recall {r['siren_recall']:.1%} (40 clips), precision {r['siren_precision']:.1%}",
                f"- **SOS false-trigger rate: {r['sos_false_trigger_rate']:.1%}** of all 2,000 clips "
                "(none of them is a crash or scream)", "",
                "Categories that most often (wrongly) trigger SOS:", "",
                worst.round(3).to_markdown(), ""]

    # ---------------- FSD50K ----------------
    if "fsd50k" in want and (EXT / "FSD50K" / "FSD50K.eval_audio.zip").exists():
        print("FSD50K eval ...", flush=True)
        f = load_fsd50k()
        f = f[f.src.map(lambda p: Path(p).exists())].reset_index(drop=True)
        mp, sp = score(model, list(f.src), cfg, device)
        pred = np.array(classes)[mp.argmax(1)]
        sos = sp >= thr
        lab = f["labels"].map(set)
        scream = lab.map(lambda s: "Screaming" in s).values
        siren = lab.map(lambda s: "Siren" in s).values
        shout = lab.map(lambda s: bool(s & {"Yell", "Shout"}) and "Screaming" not in s).values
        impact = lab.map(lambda s: bool(s & IMPACT) and not (s & DISTRESS)).values
        everyday = lab.map(lambda s: not (s & (DISTRESS | IMPACT))).values
        music = everyday & lab.map(lambda s: "Music" in s).values
        speech = everyday & lab.map(lambda s: "Speech" in s).values
        b = binary(scream[scream | everyday], sos[scream | everyday])
        r = {"clips": len(f), "screams": int(scream.sum()),
             "scream_sos_recall": float(sos[scream].mean()),
             "scream_predicted_as_scream": float((pred[scream] == "scream").mean()),
             "siren_recall": float((pred[siren] == "siren").mean()), "sirens": int(siren.sum()),
             "shout_yell_sos_rate": float(sos[shout].mean()), "shout_yell_clips": int(shout.sum()),
             "everyday_clips": int(everyday.sum()), "everyday_false_trigger": float(sos[everyday].mean()),
             "music_false_trigger": float(sos[music].mean()), "speech_false_trigger": float(sos[speech].mean()),
             "impact_clips": int(impact.sum()), "impact_sos_rate": float(sos[impact].mean()),
             "impact_predicted_crash": float((pred[impact] == "crash").mean()),
             "scream_vs_everyday": b}
        res["fsd50k"] = r
        rep += ["## FSD50K evaluation set (10,231 real-world Freesound clips)", "",
                f"**Scream vs everyday sound (SOS decision): accuracy {b['accuracy']:.1%}, recall {b['recall']:.1%}, "
                f"precision {b['precision']:.1%}, F1 {b['f1']:.3f}** "
                f"({b['positives']} screams, {b['negatives']} everyday clips)", "",
                "| Group | Clips | Result |", "|---|---|---|",
                f"| Screaming | {r['screams']} | SOS raised for **{r['scream_sos_recall']:.1%}**; classed as scream "
                f"{r['scream_predicted_as_scream']:.1%} |",
                f"| Siren | {r['sirens']} | classed as siren **{r['siren_recall']:.1%}** |",
                f"| Shout / yell (not scream) | {r['shout_yell_clips']} | SOS raised {r['shout_yell_sos_rate']:.1%} "
                "(borderline: not counted either way) |",
                f"| Everyday sounds (no distress/impact label) | {r['everyday_clips']} | **false SOS "
                f"{r['everyday_false_trigger']:.1%}** (music {r['music_false_trigger']:.1%}, speech "
                f"{r['speech_false_trigger']:.1%}) |",
                f"| Impact sounds (explosion, shatter, slam, gunshot...) | {r['impact_clips']} | SOS raised "
                f"{r['impact_sos_rate']:.1%}; classed as crash {r['impact_predicted_crash']:.1%} "
                "(not car crashes, reported for information) |", ""]

    # ---------------- Dynamic-SUPERB screaming ----------------
    if "screaming" in want and (EXT / "Screaming-DynamicSuperb" / "test.parquet").exists():
        print("Screaming detection set ...", flush=True)
        s = load_screaming()
        mp, sp = score(model, list(s.src), cfg, device)
        b = binary(s.is_scream.values, sp >= thr)
        res["screaming_dynamicsuperb"] = b
        rep += ["## Human screaming detection set (Dynamic-SUPERB, yes/no per clip)", "",
                f"**Accuracy {b['accuracy']:.1%}**, recall {b['recall']:.1%}, precision {b['precision']:.1%}, "
                f"F1 {b['f1']:.3f}, false-positive rate {b['false_positive_rate']:.1%} "
                f"({b['positives']} scream clips, {b['negatives']} non-scream clips)", ""]

    (REPORTS / "external_test.json").write_text(json.dumps(res, indent=2, default=float))
    (REPORTS / "EXTERNAL_TEST.md").write_text("\n".join(rep), encoding="utf-8")
    print("\n".join(rep))


if __name__ == "__main__":
    main()

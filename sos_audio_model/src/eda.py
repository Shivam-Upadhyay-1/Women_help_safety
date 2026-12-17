"""Step 2: exploratory data analysis (EDA) and feature engineering (FE).

Reads data/index.csv and writes reports/eda/:
  EDA_REPORT.md            numbers + figures, generated
  *.png                    figures
  features.parquet         hand-crafted features per clip (FE), also used by the baseline model
  scream_audit.csv         AudioSet (AST) scream/shout/yell probability for every scream-labelled clip
  baseline_metrics.json    classical model on the hand-crafted features (score to beat)

Run:  python eda.py            (uses the GPU for the scream audit if available)
"""
import json
import warnings

import common  # noqa: F401  (sets caches to D:)
import librosa
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import seaborn as sns  # noqa: E402
import soundfile as sf  # noqa: E402
from joblib import Parallel, delayed  # noqa: E402
from sklearn.decomposition import PCA  # noqa: E402
from sklearn.ensemble import HistGradientBoostingClassifier  # noqa: E402
from sklearn.metrics import classification_report, confusion_matrix, f1_score  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402

from common import DATA, REPORTS, load_config  # noqa: E402

warnings.filterwarnings("ignore")
OUT = REPORTS / "eda"
OUT.mkdir(parents=True, exist_ok=True)
SR = 32000
CLASSES = ["background", "crash", "scream", "siren", "tire_skid"]
PALETTE = dict(zip(CLASSES, sns.color_palette("tab10", 5)))


def load_mono(path, max_s=None):
    y, sr = sf.read(path, dtype="float32", always_2d=True)
    y = y.mean(axis=1)
    if max_s:  # centre crop
        n = int(max_s * sr)
        if len(y) > n:
            s = (len(y) - n) // 2
            y = y[s:s + n]
    if sr != SR:
        y = librosa.resample(y, orig_sr=sr, target_sr=SR, res_type="soxr_hq")
    return y


def features(path):
    """Hand-crafted descriptors of one clip (centre 4 s). Grouped by what they capture."""
    y = load_mono(path, max_s=4.0)
    if len(y) < 2048:
        y = np.pad(y, (0, 2048 - len(y)))
    f = {}
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=320)[0]
    db = 20 * np.log10(rms + 1e-9)
    # loudness and dynamics: crashes are sudden and loud, backgrounds steady
    f["rms_db_mean"], f["rms_db_std"], f["rms_db_max"] = db.mean(), db.std(), db.max()
    f["crest_factor_db"] = 20 * np.log10(np.abs(y).max() / (np.sqrt((y ** 2).mean()) + 1e-9) + 1e-9)
    f["attack_time_s"] = np.argmax(rms) * 320 / SR                       # time to loudest frame
    f["dyn_range_db"] = np.percentile(db, 95) - np.percentile(db, 5)
    # spectral shape: screams/sirens are tonal and high, crashes broadband
    S = np.abs(librosa.stft(y, n_fft=1024, hop_length=320))
    for name, v in [("centroid", librosa.feature.spectral_centroid(S=S, sr=SR)[0]),
                    ("bandwidth", librosa.feature.spectral_bandwidth(S=S, sr=SR)[0]),
                    ("rolloff", librosa.feature.spectral_rolloff(S=S, sr=SR)[0]),
                    ("flatness", librosa.feature.spectral_flatness(S=S)[0]),
                    ("zcr", librosa.feature.zero_crossing_rate(y, frame_length=1024, hop_length=320)[0])]:
        f[f"{name}_mean"], f[f"{name}_std"] = v.mean(), v.std()
    contrast = librosa.feature.spectral_contrast(S=S, sr=SR, n_bands=6)
    for i, v in enumerate(contrast.mean(axis=1)):
        f[f"contrast_{i}"] = v
    # pitch: screams and sirens have a strong, high, moving pitch
    f0 = librosa.yin(y, fmin=80, fmax=2000, sr=SR, frame_length=2048, hop_length=640)
    f["f0_median"], f["f0_std"] = np.median(f0), np.std(f0)
    # timbre: MFCCs and their changes
    mfcc = librosa.feature.mfcc(S=librosa.power_to_db(librosa.feature.melspectrogram(S=S ** 2, sr=SR, n_mels=64)),
                                n_mfcc=20)
    d = librosa.feature.delta(mfcc, width=3 if mfcc.shape[1] < 9 else 9)
    for i in range(20):
        f[f"mfcc{i}_mean"], f[f"mfcc{i}_std"] = mfcc[i].mean(), mfcc[i].std()
        f[f"dmfcc{i}_mean_abs"] = np.abs(d[i]).mean()
    # rhythm / onsets: impacts produce sharp onsets
    onset = librosa.onset.onset_strength(S=librosa.amplitude_to_db(S), sr=SR, hop_length=320)
    f["onset_max"], f["onset_mean"] = onset.max(), onset.mean()
    return f


def mean_logmel(path):
    y = load_mono(path, max_s=4.0)
    m = librosa.feature.melspectrogram(y=y, sr=SR, n_fft=1024, hop_length=320, n_mels=64, fmax=15000)
    return librosa.power_to_db(m + 1e-10).mean(axis=1)


def scream_audit(df):
    """AudioSet AST probabilities of screaming/shouting/yelling for every scream-labelled clip."""
    import torch
    from transformers import ASTFeatureExtractor, ASTForAudioClassification
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    mid = "MIT/ast-finetuned-audioset-10-10-0.4593"
    fe = ASTFeatureExtractor.from_pretrained(mid)
    model = ASTForAudioClassification.from_pretrained(mid).to(dev).eval()
    lab = model.config.id2label
    want = {k: v for k, v in lab.items() if v in ("Screaming", "Shout", "Yell", "Children shouting")}
    rows = []
    sub = df[df.label == "scream"].reset_index(drop=True)
    for i in range(0, len(sub), 64):
        batch = sub.iloc[i:i + 64]
        xs = [librosa.resample(load_mono(p, max_s=10.0), orig_sr=SR, target_sr=16000) for p in batch.path]
        inp = fe(xs, sampling_rate=16000, return_tensors="pt").to(dev)
        with torch.no_grad(), torch.autocast(device_type=dev, dtype=torch.float16, enabled=dev == "cuda"):
            p = torch.sigmoid(model(**inp).logits.float()).cpu().numpy()
        for (_, r), row in zip(batch.iterrows(), p):
            rec = {"path": r.path, "dataset": r.dataset, "orig_label": r.orig_label,
                   "top_audioset_label": lab[int(row.argmax())]}
            rec.update({f"p_{v.lower().replace(' ', '_')}": float(row[k]) for k, v in want.items()})
            rec["p_scream_like"] = max(float(row[k]) for k in want)
            rows.append(rec)
    return pd.DataFrame(rows)


def main():
    cfg = load_config()
    idx = pd.read_csv(DATA / "index.csv")
    used = idx[idx.fold >= 0].reset_index(drop=True)
    rep = ["# EDA and feature engineering report", "",
           f"Generated by `src/eda.py` from `data/index.csv` ({len(idx)} clips indexed).", ""]

    # ---------- 1. composition ----------
    comp = pd.crosstab(used.dataset, used.label, margins=True)
    dur = used.groupby("label").duration_s.agg(["count", "sum", "min", "median", "max"])
    dur["sum"] = (dur["sum"] / 60).round(1)
    dur = dur.rename(columns={"sum": "total_min"})
    rep += ["## 1. What is in the training/test data", "", "Clips per dataset and class:", "",
            comp.to_markdown(), "", "Duration per class (seconds; total in minutes):", "",
            dur.round(2).to_markdown(), "",
            "Excluded (never used): " + ", ".join(f"{k} {v}" for k, v in
                                                  idx[idx.label == "excluded"].orig_label.value_counts().items()),
            "", "Mendeley (false-alarm test only): " + ", ".join(
                f"{k} {v}" for k, v in idx[idx.dataset == "mendeley"].label.value_counts().items()), ""]
    fmt = used.groupby(["dataset", "sample_rate", "channels"]).size().rename("clips").reset_index()
    rep += ["Audio formats (all resampled to 32 kHz mono in preprocessing):", "", fmt.to_markdown(index=False), ""]

    fig, ax = plt.subplots(1, 2, figsize=(13, 4.5))
    pd.crosstab(used.label, used.dataset).plot.bar(stacked=True, ax=ax[0], colormap="Set2")
    ax[0].set_title("Clips per class, by dataset"); ax[0].set_ylabel("clips"); ax[0].tick_params(axis="x", rotation=0)
    sns.boxplot(data=used, x="label", y="duration_s", order=CLASSES, palette=PALETTE, ax=ax[1], showfliers=False)
    ax[1].set_yscale("log"); ax[1].set_title("Clip duration per class (log scale)"); ax[1].axhline(4, ls="--", c="k")
    ax[1].text(4.4, 4.2, "4 s window", ha="right")
    fig.tight_layout(); fig.savefig(OUT / "01_composition.png", dpi=110); plt.close(fig)
    rep += ["![composition](01_composition.png)", ""]

    gfold = used.groupby(["fold", "label"]).group.nunique().unstack(fill_value=0)
    rep += ["Distinct source recordings (groups) per fold and class; a group never spans two folds:", "",
            gfold.to_markdown(), ""]

    # ---------- 2. features (FE) ----------
    print("extracting hand-crafted features ...", flush=True)
    features(used.path.iloc[0])  # compile librosa's numba functions once before the workers start
    feats = Parallel(n_jobs=16, batch_size=32)(delayed(features)(p) for p in used.path)
    F = pd.DataFrame(feats)
    F.insert(0, "path", used.path); F.insert(1, "dataset", used.dataset); F.insert(2, "label", used.label)
    F.insert(3, "fold", used.fold); F.insert(4, "duration_s", used.duration_s)
    F.to_parquet(OUT / "features.parquet", index=False)
    fcols = [c for c in F.columns if c not in ("path", "dataset", "label", "fold")]

    key = ["rms_db_mean", "crest_factor_db", "attack_time_s", "centroid_mean", "flatness_mean",
           "f0_median", "zcr_mean", "onset_max"]
    fig, axes = plt.subplots(2, 4, figsize=(17, 7.5))
    for a, c in zip(axes.flat, key):
        sns.boxplot(data=F, x="label", y=c, order=CLASSES, palette=PALETTE, ax=a, showfliers=False)
        a.set_title(c); a.set_xlabel(""); a.tick_params(axis="x", rotation=30)
    fig.tight_layout(); fig.savefig(OUT / "02_key_features.png", dpi=110); plt.close(fig)
    med = F.groupby("label")[key].median().round(3)
    rep += ["## 2. Feature engineering", "",
            f"{len(fcols)} hand-crafted features per clip (centre 4 s): loudness and dynamics (RMS, crest factor, "
            "attack time, dynamic range), spectral shape (centroid, bandwidth, roll-off, flatness, contrast, ZCR), "
            "pitch (YIN f0), timbre (20 MFCCs, their spread and change) and onsets.", "",
            "Median of the most telling features per class:", "", med.to_markdown(), "",
            "![key features](02_key_features.png)", ""]

    # correlation (redundancy) on the summary features
    corr = F[[c for c in fcols if not c.startswith(("mfcc", "dmfcc", "contrast"))]].corr()
    fig, ax = plt.subplots(figsize=(11, 9))
    sns.heatmap(corr, cmap="vlag", center=0, ax=ax, square=True, cbar_kws={"shrink": 0.7})
    ax.set_title("Correlation between summary features"); fig.tight_layout()
    fig.savefig(OUT / "03_feature_correlation.png", dpi=110); plt.close(fig)
    high = [(a, b, round(corr.loc[a, b], 2)) for i, a in enumerate(corr.columns) for b in corr.columns[i + 1:]
            if abs(corr.loc[a, b]) > 0.9]
    rep += ["Strongly correlated (|r| > 0.9, i.e. largely redundant) feature pairs: " +
            (", ".join(f"{a}~{b} ({r})" for a, b, r in high) or "none"), "",
            "![correlation](03_feature_correlation.png)", ""]

    # ---------- 3. domain gap ----------
    X = StandardScaler().fit_transform(F[fcols].fillna(0).values)
    Z = PCA(n_components=2, random_state=0).fit_transform(X)
    fig, ax = plt.subplots(1, 2, figsize=(14, 6))
    for lab in CLASSES:
        m = F.label == lab
        ax[0].scatter(Z[m, 0], Z[m, 1], s=6, alpha=0.5, color=PALETTE[lab], label=lab)
    for ds, mk in zip(sorted(F.dataset.unique()), "osx^"):
        m = F.dataset == ds
        ax[1].scatter(Z[m, 0], Z[m, 1], s=6, alpha=0.5, marker=mk, label=ds)
    ax[0].set_title("PCA of features, by class"); ax[1].set_title("Same points, by dataset (domain)")
    for a in ax:
        a.legend(markerscale=3)
    fig.tight_layout(); fig.savefig(OUT / "04_pca_class_vs_dataset.png", dpi=110); plt.close(fig)

    print("mean spectra per dataset/class ...", flush=True)
    spec_rows = []
    for (ds, lab), g in used.groupby(["dataset", "label"]):
        sample = g.sample(min(len(g), 60), random_state=0)
        ms = Parallel(n_jobs=16)(delayed(mean_logmel)(p) for p in sample.path)
        spec_rows.append((ds, lab, np.mean(ms, axis=0)))
    fig, axes = plt.subplots(1, 5, figsize=(22, 4), sharey=True)
    mel_f = librosa.mel_frequencies(n_mels=64, fmax=15000)
    for a, lab in zip(axes, CLASSES):
        for ds, l2, s in spec_rows:
            if l2 == lab:
                a.plot(mel_f / 1000, s, label=ds)
        a.set_title(lab); a.set_xlabel("kHz"); a.legend()
    axes[0].set_ylabel("mean log-mel (dB)")
    fig.tight_layout(); fig.savefig(OUT / "05_mean_spectrum_by_dataset.png", dpi=110); plt.close(fig)

    ds_clf = HistGradientBoostingClassifier(max_iter=200, random_state=0)
    tr, te = F.fold != 3, F.fold == 3
    ds_clf.fit(X[tr], F.dataset[tr])
    ds_acc = (ds_clf.predict(X[te]) == F.dataset[te]).mean()
    rep += ["## 3. Domain gap between datasets", "",
            f"A classifier can tell **which dataset** a clip came from with {ds_acc:.1%} accuracy from the features "
            "alone. The datasets sound different (microphone, recording chain, YouTube compression), so the model "
            "must not learn 'MIVIA = crash, NINA = siren'. Preprocessing answers this by resampling everything to one "
            "format and, in training, mixing events into backgrounds from every dataset.", "",
            "![pca](04_pca_class_vs_dataset.png)", "", "![spectra](05_mean_spectrum_by_dataset.png)", ""]

    # ---------- 4. scream label audit ----------
    print("scream audit with AST ...", flush=True)
    audit = scream_audit(used)
    audit.to_csv(OUT / "scream_audit.csv", index=False)
    thr = cfg["data"]["scream_audit_min_prob"]
    summ = audit.groupby("dataset").p_scream_like.describe(percentiles=[0.25, 0.5, 0.75])[
        ["count", "25%", "50%", "75%"]].round(3)
    summ["dropped (<%.2f)" % thr] = audit.groupby("dataset").p_scream_like.apply(lambda s: int((s < thr).sum()))
    summ["clearly scream (>0.3)"] = audit.groupby("dataset").p_scream_like.apply(lambda s: int((s > 0.3).sum()))
    fig, ax = plt.subplots(figsize=(8, 4))
    sns.histplot(data=audit, x="p_scream_like", hue="dataset", bins=40, ax=ax, element="step")
    ax.axvline(thr, c="k", ls="--"); ax.set_xscale("symlog", linthresh=0.01)
    ax.set_title("AudioSet scream/shout/yell probability of scream-labelled clips")
    fig.tight_layout(); fig.savefig(OUT / "06_scream_audit.png", dpi=110); plt.close(fig)
    rep += ["## 4. Scream label audit", "",
            "Every clip labelled scream was scored by an independent AudioSet model (AST). Clips it rates below "
            f"{thr} for screaming/shouting/yelling are treated as mislabelled and dropped from training "
            "(`data.scream_audit_min_prob` in config.yaml).", "", summ.to_markdown(), "",
            "Most common AudioSet label among dropped clips: " + ", ".join(
                f"{k} {v}" for k, v in audit[audit.p_scream_like < thr].top_audioset_label.value_counts()
                .head(6).items()), "", "![audit](06_scream_audit.png)", ""]

    # ---------- 5. baseline on hand-crafted features ----------
    keep = ~F.path.isin(audit[audit.p_scream_like < thr].path)
    Fb, Xb = F[keep].reset_index(drop=True), X[keep.values]
    tr, te = (Fb.fold != 3).values, (Fb.fold == 3).values
    clf = HistGradientBoostingClassifier(max_iter=400, learning_rate=0.06, class_weight="balanced", random_state=0)
    clf.fit(Xb[tr], Fb.label[tr])
    pred = clf.predict(Xb[te])
    y = Fb.label[te].values
    sos = cfg["data"]["sos_classes"]
    metrics = {"macro_f1": f1_score(y, pred, average="macro"),
               "sos_f1": f1_score(np.isin(y, sos), np.isin(pred, sos)),
               "report": classification_report(y, pred, output_dict=True, zero_division=0)}
    (OUT / "baseline_metrics.json").write_text(json.dumps(metrics, indent=2))
    cm = pd.DataFrame(confusion_matrix(y, pred, labels=CLASSES), index=CLASSES, columns=CLASSES)
    rep += ["## 5. Baseline: classical model on the hand-crafted features", "",
            "Gradient-boosted trees on the features above, trained on folds 0-2 and tested on fold 3 (same split "
            "as the neural model). This is the score the neural model has to beat.", "",
            f"- macro F1 (5 classes): **{metrics['macro_f1']:.3f}**",
            f"- SOS F1 (crash or scream vs the rest): **{metrics['sos_f1']:.3f}**", "",
            "Confusion matrix (rows = true, columns = predicted):", "", cm.to_markdown(), ""]

    (OUT / "EDA_REPORT.md").write_text("\n".join(rep), encoding="utf-8")
    print(f"done -> {OUT / 'EDA_REPORT.md'}")
    print(f"domain accuracy {ds_acc:.3f}; baseline macro F1 {metrics['macro_f1']:.3f}, SOS F1 {metrics['sos_f1']:.3f}")
    print(summ)


if __name__ == "__main__":
    main()

"""Step 6: evaluate a trained run on data it never saw.

    python evaluate.py --run final_model

Writes runs/<run>/evaluation/: EVALUATION.md, metrics.json, figures.
  1. Test fold (fold 3): per-class precision/recall/F1, confusion matrix, per-dataset breakdown
  2. SOS threshold sweep: detection rate vs false alarms (test fold + Mendeley), recommended threshold
  3. Live-style streams: the 15 one-minute MIVIA test recordings scanned window by window with the live rule
     (SOS when `consecutive` of the last `consecutive + 1` windows exceed the threshold)
  4. Mendeley false-alarm test (19k one-second clips of music/speech/film sound, never trained on)
"""
import argparse
import json

import common  # noqa: F401
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import seaborn as sns  # noqa: E402
import torch  # noqa: E402
import yaml  # noqa: E402
from sklearn.metrics import classification_report, confusion_matrix, f1_score  # noqa: E402

from common import DATA, RUNS  # noqa: E402
from data import Cache, build_windows, predict_clips, predict_windows  # noqa: E402
from model import load_run  # noqa: E402


def sos_scores(win_probs, sos_idx):
    return np.array([p[:, sos_idx].max() for p in win_probs])


def live_rule(trig, k):
    """SOS fires at window i if at least k of windows i-k..i triggered."""
    if k <= 1:
        return trig.copy()
    c = np.convolve(trig.astype(int), np.ones(k + 1, dtype=int), mode="full")[:len(trig)]
    return c >= k


def episodes(fire):
    """Start/end indices of consecutive firing runs."""
    idx = np.flatnonzero(np.diff(np.r_[0, fire.astype(int), 0]))
    return list(zip(idx[::2], idx[1::2] - 1))


def stream_eval(model, cfg, device, thr):
    d = cfg["data"]
    sr, W, hop = d["sample_rate"], int(d["window_s"] * d["sample_rate"]), int(d["eval_hop_s"] * d["sample_rate"])
    classes = d["classes"]
    sos_idx = [classes.index(c) for c in d["sos_classes"]]
    st = Cache("streams")
    st.df = st.df[st.df.fold == cfg["data"]["test_fold"]].reset_index(drop=True)
    ev = pd.read_csv(DATA / "cache" / "stream_events.csv")
    res = {"crash_events": 0, "crash_detected": 0, "tire_events": 0, "tire_triggered_sos": 0,
           "false_alarms": 0, "hours": 0.0, "delays_s": []}
    for _, r in st.df.iterrows():
        sig = np.asarray(st.audio[r.offset:r.offset + r.length], dtype=np.float32)
        starts = np.arange(0, len(sig) - W + 1, hop)
        wins = np.stack([sig[s:s + W] for s in starts])
        p = predict_windows(model, wins, device)
        fire = live_rule(p[:, sos_idx].max(1) >= thr, cfg["sos"]["consecutive"])
        t_end = (starts + W) / sr                        # a window is decided when its last sample arrives
        e = ev[ev.stream == r.stream]
        used = np.zeros(len(fire), bool)
        for _, x in e.iterrows():
            hit = fire & (t_end >= x.start_s) & (t_end <= x.end_s + d["window_s"])  # windows containing the event
            if x.label == "crash":
                res["crash_events"] += 1
                if hit.any():
                    res["crash_detected"] += 1
                    res["delays_s"].append(float(t_end[np.argmax(hit)] - x.start_s))
            else:
                res["tire_events"] += 1
                res["tire_triggered_sos"] += int(hit.any())
            used |= (t_end >= x.start_s) & (t_end <= x.end_s + d["window_s"])
        res["false_alarms"] += sum(1 for a, b in episodes(fire) if not used[a:b + 1].any())
        res["hours"] += len(sig) / sr / 3600
    res["crash_detection_rate"] = res["crash_detected"] / max(1, res["crash_events"])
    res["false_alarms_per_hour"] = res["false_alarms"] / max(1e-9, res["hours"])
    res["median_delay_s"] = float(np.median(res["delays_s"])) if res["delays_s"] else None
    res.pop("delays_s")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    args = ap.parse_args()
    run = RUNS / args.run
    cfg = yaml.safe_load((run / "config.yaml").read_text())
    d = cfg["data"]
    classes, sos = d["classes"], d["sos_classes"]
    sos_idx = [classes.index(c) for c in sos]
    out = run / "evaluation"
    out.mkdir(exist_ok=True)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model, _ = load_run(run, device)          # single model or ensemble (members.json)
    thr = cfg["sos"]["threshold"]
    rep = [f"# Evaluation of run `{args.run}`", "",
           "All numbers come from data the model never trained on and that tuning never looked at.", ""]

    # ---------- 1. test fold ----------
    cache = Cache("clips")
    rows = cache.df.index[cache.df.fold == d["test_fold"]].values
    tdf = cache.df.iloc[rows].reset_index(drop=True)
    wp = predict_clips(model, cache, rows, cfg, device)
    y = tdf.label_id.values
    pred = np.array([p.mean(0).argmax() for p in wp])
    s_score = sos_scores(wp, sos_idx)
    sos_true = np.isin(y, sos_idx)
    rpt = classification_report(y, pred, labels=range(len(classes)), target_names=classes, output_dict=True,
                                zero_division=0)
    cm = confusion_matrix(y, pred, labels=range(len(classes)))
    sos_pred = s_score >= thr
    metrics = {"test": {
        "macro_f1": f1_score(y, pred, average="macro"), "accuracy": float((pred == y).mean()),
        "sos_precision": float(sos_pred[sos_true].sum() / max(1, sos_pred.sum())),
        "sos_recall": float(sos_pred[sos_true].mean()), "sos_f1": f1_score(sos_true, sos_pred),
        "sos_false_trigger_rate": float(sos_pred[~sos_true].mean()),
        # same definition as the classical baseline: SOS = predicted class is crash or scream
        "sos_f1_by_class": f1_score(sos_true, np.isin(pred, sos_idx)), "per_class": rpt}}
    fig, ax = plt.subplots(figsize=(6.5, 5.5))
    sns.heatmap(pd.DataFrame(cm, classes, classes), annot=True, fmt="d", cmap="Blues", ax=ax, cbar=False)
    ax.set_xlabel("predicted"); ax.set_ylabel("true"); ax.set_title("Test fold confusion matrix")
    fig.tight_layout(); fig.savefig(out / "confusion_matrix.png", dpi=110); plt.close(fig)
    per_class = pd.DataFrame(rpt).T.loc[classes, ["precision", "recall", "f1-score", "support"]].round(3)
    rep += ["## 1. Test fold (clip level)", "",
            f"{len(rows)} clips. Class = highest average probability over the clip's 4 s windows; SOS = any window "
            f"with P(crash) or P(scream) >= {thr}.", "",
            f"- **Macro F1 (5 classes): {metrics['test']['macro_f1']:.3f}**, accuracy {metrics['test']['accuracy']:.3f}",
            f"- **SOS: recall {metrics['test']['sos_recall']:.3f}, precision {metrics['test']['sos_precision']:.3f}, "
            f"F1 {metrics['test']['sos_f1']:.3f}**; non-SOS clips that falsely trigger: "
            f"{metrics['test']['sos_false_trigger_rate']:.1%}",
            f"- SOS F1 counted like the classical baseline (predicted class is crash or scream): "
            f"{metrics['test']['sos_f1_by_class']:.3f}", "", per_class.to_markdown(), "",
            "![confusion](confusion_matrix.png)", ""]
    by_ds = []
    for ds, g in tdf.groupby("dataset"):
        i = g.index.values
        st = sos_true[i]
        by_ds.append({"dataset": ds, "clips": len(i), "accuracy": round(float((pred[i] == y[i]).mean()), 3),
                      "SOS clips": int(st.sum()),
                      "SOS recall": round(float(sos_pred[i][st].mean()), 3) if st.any() else None,
                      "false trigger rate": round(float(sos_pred[i][~st].mean()), 3) if (~st).any() else None})
    rep += ["Per dataset:", "", pd.DataFrame(by_ds).to_markdown(index=False), ""]

    # ---------- 4 (needed for the sweep). Mendeley ----------
    mend = Cache("mendeley")
    mw = build_windows(mend, np.arange(len(mend.df)), cfg)
    mp = predict_clips(model, mend, np.arange(len(mend.df)), cfg, device, windows=mw)
    m_score = sos_scores(mp, sos_idx)
    m_pred_cls = np.array([p.mean(0).argmax() for p in mp])

    # ---------- 2. threshold sweep ----------
    # The threshold is CHOSEN on the validation fold only (highest threshold that still catches >= 90% of
    # validation crashes/screams = fewest false alarms); the test fold and Mendeley only REPORT its effect.
    vrows = cache.df.index[cache.df.fold == d["val_fold"]].values
    v_score = sos_scores(predict_clips(model, cache, vrows, cfg, device), sos_idx)
    v_true = np.isin(cache.df.label_id.values[vrows], sos_idx)
    sweep = []
    for t in np.round(np.arange(0.3, 0.991, 0.05), 2):
        sp = s_score >= t
        sweep.append({"threshold": t, "val_sos_recall": float((v_score[v_true] >= t).mean()),
                      "test_sos_recall": float(sp[sos_true].mean()),
                      "test_sos_precision": float(sp[sos_true].sum() / max(1, sp.sum())),
                      "test_sos_f1": f1_score(sos_true, sp),
                      "test_false_trigger": float(sp[~sos_true].mean()),
                      "mendeley_normal_trigger": float((m_score[mend.df.label == "normal"] >= t).mean())})
    sw = pd.DataFrame(sweep)
    ok = sw[sw.val_sos_recall >= 0.9]
    rec_thr = float(ok.threshold.max()) if len(ok) else 0.5
    sw = sw.rename(columns={"test_sos_recall": "sos_recall", "test_sos_f1": "sos_f1"})
    fig, ax = plt.subplots(figsize=(7, 4.5))
    for c, lab in [("sos_recall", "SOS recall (test)"), ("test_false_trigger", "false triggers (test non-SOS)"),
                   ("mendeley_normal_trigger", "false triggers (Mendeley normal)"), ("sos_f1", "SOS F1")]:
        ax.plot(sw.threshold, sw[c], marker="o", label=lab)
    ax.axvline(rec_thr, ls="--", c="k"); ax.set_xlabel("SOS threshold"); ax.legend(); ax.grid(alpha=0.3)
    ax.set_title("Detection vs false alarms by threshold")
    fig.tight_layout(); fig.savefig(out / "threshold_sweep.png", dpi=110); plt.close(fig)
    metrics["threshold_sweep"] = sweep
    metrics["recommended_threshold"] = rec_thr
    rep += ["## 2. SOS threshold: detection vs false alarms", "",
            f"Recommended threshold **{rec_thr}**, chosen on the **validation** fold: the highest threshold (fewest "
            "false alarms) that still catches at least 90% of validation crashes/screams. The test and Mendeley "
            "columns show what that choice does on unseen data. Set it in `config.yaml` under `sos.threshold`.", "",
            sw.round(3).to_markdown(index=False), "", "![sweep](threshold_sweep.png)", ""]

    # ---------- 3. live-style streams ----------
    rows3 = []
    for t in sorted({thr, rec_thr}):
        r = stream_eval(model, cfg, device, t)
        r["threshold"] = t
        rows3.append(r)
    metrics["streams"] = rows3
    rep += ["## 3. Live-style test on continuous audio", "",
            "The 15 one-minute MIVIA test recordings (traffic with crashes and tire skids) are scanned like a live "
            f"microphone: a {d['window_s']} s window every {d['eval_hop_s']} s, SOS when {cfg['sos']['consecutive']} "
            f"of the last {cfg['sos']['consecutive'] + 1} windows exceed the threshold. Tire skids should **not** "
            "trigger SOS.", "",
            pd.DataFrame(rows3)[["threshold", "crash_events", "crash_detected", "crash_detection_rate",
                                 "median_delay_s", "tire_events", "tire_triggered_sos", "false_alarms",
                                 "false_alarms_per_hour", "hours"]].round(3).to_markdown(index=False), "",
            "`median_delay_s`: time from the start of a crash to the SOS decision.", ""]

    # ---------- 4. Mendeley ----------
    mrows = []
    for lab, g in mend.df.groupby("label"):
        i = g.index.values
        mrows.append({"Mendeley class": lab, "clips": len(i),
                      f"SOS triggered @ {thr}": round(float((m_score[i] >= thr).mean()), 4),
                      f"SOS triggered @ {rec_thr}": round(float((m_score[i] >= rec_thr).mean()), 4),
                      "predicted scream": round(float((m_pred_cls[i] == classes.index('scream')).mean()), 4),
                      "predicted crash": round(float((m_pred_cls[i] == classes.index('crash')).mean()), 4)})
    metrics["mendeley"] = mrows
    hours = len(mend.df) / 3600
    n_norm_trig = int((m_score[mend.df.label == "normal"] >= rec_thr).sum())
    rep += ["## 4. Mendeley false-alarm test", "",
            f"{len(mend.df)} one-second clips ({hours:.1f} h) of mostly music, speech and film sound, never used in "
            "training. 'normal' clips should not trigger; 'danger' clips are mostly not screams either (see the "
            "dataset analysis), so a low rate there is expected too.", "", pd.DataFrame(mrows).to_markdown(index=False),
            "", f"At the recommended threshold, {n_norm_trig} of {int((mend.df.label == 'normal').sum())} 'normal' "
            "clips trigger SOS (each clip is scored alone, without the live consecutive-window rule).", ""]

    # ---------- training curves ----------
    hist_path = run / "history.csv"
    if hist_path.exists():
        h = pd.read_csv(hist_path)
        cols = [c for c in ("macro_f1", "sos_f1", "val_score") if c in h]
        fig, ax = plt.subplots(1, 2, figsize=(12, 4))
        ax[0].plot(h.epoch, h.loss); ax[0].set_title("training loss"); ax[0].set_xlabel("epoch")
        for c in cols:
            ax[1].plot(h.epoch, h[c], label=c)
        ax[1].set_title("validation"); ax[1].legend(); ax[1].set_xlabel("epoch")
        fig.tight_layout(); fig.savefig(out / "training_curves.png", dpi=110); plt.close(fig)
        rep += ["## Training curves", "", "![curves](training_curves.png)", ""]

    (out / "metrics.json").write_text(json.dumps(metrics, indent=2, default=float))
    (out / "EVALUATION.md").write_text("\n".join(rep), encoding="utf-8")
    print("\n".join(rep))


if __name__ == "__main__":
    main()

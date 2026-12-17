"""Compare several trained runs (and their average = ensemble) with one protocol.

For each model: choose the SOS threshold on the validation fold (highest threshold keeping >= 90% validation SOS
recall), then report test-fold and Mendeley results at that threshold. Writes reports/run_comparison.md/.json.

    python compare_runs.py seed_tuned_42 seed_tuned_1 seed_tuned_2 seed_tuned_3
"""
import json
import sys

import numpy as np
import pandas as pd
import torch
import yaml
from sklearn.metrics import f1_score

from common import REPORTS, RUNS
from data import Cache, build_windows, predict_windows, split_by_owner
from model import SOSNet


def main(names):
    device = torch.device("cuda")
    cfg = yaml.safe_load((RUNS / names[0] / "config.yaml").read_text())
    d = cfg["data"]
    classes = d["classes"]
    sos_idx = [classes.index(c) for c in d["sos_classes"]]
    clips, mend = Cache("clips"), Cache("mendeley")
    sets = {}
    for key, cache, rows in [("val", clips, clips.df.index[clips.df.fold == d["val_fold"]].values),
                             ("test", clips, clips.df.index[clips.df.fold == d["test_fold"]].values),
                             ("mend", mend, mend.df.index[mend.df.label == "normal"].values)]:
        w, o = build_windows(cache, rows, cfg)
        sets[key] = (torch.from_numpy(w).to(device, dtype=torch.float16), o, rows, cache)
    probs = {n: {} for n in names}
    for n in names:
        c = yaml.safe_load((RUNS / n / "config.yaml").read_text())
        m = SOSNet(c, len(classes)).to(device)
        m.load_state_dict(torch.load(RUNS / n / "best.pt", map_location=device, weights_only=True))
        for key, (w, o, rows, _) in sets.items():
            probs[n][key] = split_by_owner(predict_windows(m, w, device), o, len(rows))
    probs["ensemble"] = {k: [np.mean([probs[n][k][i] for n in names], axis=0) for i in range(len(sets[k][2]))]
                         for k in sets}

    out = []
    for n, p in probs.items():
        def score(k):
            return np.array([x[:, sos_idx].max() for x in p[k]])
        yv = np.isin(clips.df.label_id.values[sets["val"][2]], sos_idx)
        yt_lab = clips.df.label_id.values[sets["test"][2]]
        yt = np.isin(yt_lab, sos_idx)
        sv, st, sm = score("val"), score("test"), score("mend")
        ths = [t for t in np.round(np.arange(0.3, 0.991, 0.05), 2) if (sv[yv] >= t).mean() >= 0.9]
        thr = max(ths) if ths else 0.5
        pred_t = np.array([x.mean(0).argmax() for x in p["test"]])
        yvl = clips.df.label_id.values[sets["val"][2]]
        pred_v = np.array([x.mean(0).argmax() for x in p["val"]])
        out.append({"model": n, "threshold (from val)": thr,
                    "val macro F1": f1_score(yvl, pred_v, average="macro"),
                    "test macro F1": f1_score(yt_lab, pred_t, average="macro"),
                    "test SOS recall": float((st[yt] >= thr).mean()),
                    "test SOS F1": f1_score(yt, st >= thr),
                    "test false trigger": float((st[~yt] >= thr).mean()),
                    "Mendeley normal false trigger": float((sm >= thr).mean())})
    df = pd.DataFrame(out)
    (REPORTS / "run_comparison.json").write_text(df.to_json(orient="records", indent=2))
    md = ["# Run comparison (threshold chosen on validation, results on test and Mendeley)", "",
          df.round(3).to_markdown(index=False)]
    (REPORTS / "run_comparison.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main(sys.argv[1:])

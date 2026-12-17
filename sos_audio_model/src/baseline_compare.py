"""Classical baseline vs neural model on the same tests.

Trains the EDA baseline (gradient-boosted trees on the 88 hand-crafted features) on folds 0-2 and scores it on
the test fold and on the Mendeley false-alarm set, with the same SOS definition (predicted class is crash or scream).
Writes reports/baseline_compare.json, read by the documentation.

    python baseline_compare.py
"""
import json

import common  # noqa: F401
import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import f1_score
from sklearn.preprocessing import StandardScaler

from common import DATA, REPORTS, load_config
from eda import features


def main():
    cfg = load_config()
    sos = cfg["data"]["sos_classes"]
    F = pd.read_parquet(REPORTS / "eda" / "features.parquet")
    clips = pd.read_csv(DATA / "cache" / "clips.csv")
    F = F[F.path.isin(clips.path)].reset_index(drop=True)            # same clips as the neural model
    cols = [c for c in F.columns if c not in ("path", "dataset", "label", "fold")]
    scaler = StandardScaler().fit(F[cols].fillna(0))
    X = scaler.transform(F[cols].fillna(0))
    tr, te = (F.fold != 3).values, (F.fold == 3).values
    clf = HistGradientBoostingClassifier(max_iter=400, learning_rate=0.06, class_weight="balanced", random_state=0)
    clf.fit(X[tr], F.label[tr])
    pred, y = clf.predict(X[te]), F.label[te].values
    res = {"test_macro_f1": f1_score(y, pred, average="macro"),
           "test_sos_f1": f1_score(np.isin(y, sos), np.isin(pred, sos)),
           "test_sos_recall": float(np.isin(pred, sos)[np.isin(y, sos)].mean()),
           "test_false_trigger": float(np.isin(pred, sos)[~np.isin(y, sos)].mean())}

    mend = pd.read_csv(DATA / "cache" / "mendeley.csv")
    features(mend.path.iloc[0])                                       # warm up numba before workers
    mf = pd.DataFrame(Parallel(n_jobs=16, batch_size=64)(delayed(features)(p) for p in mend.path))
    mf.insert(0, "duration_s", 1.0)
    mp = clf.predict(scaler.transform(mf[cols].fillna(0)))
    for lab in ("normal", "danger_women", "danger_child"):
        m = (mend.label == lab).values
        res[f"mendeley_{lab}_trigger"] = float(np.isin(mp[m], sos).mean())
    (REPORTS / "baseline_compare.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()

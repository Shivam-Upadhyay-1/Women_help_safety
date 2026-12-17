"""Step 4: train the SOS sound model on the GPU.

    python train.py                      # train with config.yaml, folds 0-1 train, fold 2 validation
    python train.py --name my_run        # run folder name under runs/
    python train.py --final --epochs N   # train on folds 0-2 (no validation) for N epochs

Each run writes runs/<name>/: config.yaml (exact settings), history.csv (per epoch), best.pt, summary.json.
"""
import argparse
import copy
import json
import math
import time

import numpy as np
import pandas as pd
import torch
import yaml
from sklearn.metrics import f1_score

from common import RUNS, load_config
from data import Cache, Prefetcher, TrainSampler, augment_gpu, build_windows, predict_clips
from model import SOSNet


def clip_metrics(win_probs, labels, cfg):
    """Clip-level scores. Class = argmax of the mean window probability. SOS = any window with
    P(crash) or P(scream) >= threshold (how live detection fires)."""
    classes, sos = cfg["data"]["classes"], cfg["data"]["sos_classes"]
    sos_idx = [classes.index(c) for c in sos]
    thr = cfg["sos"]["threshold"]
    pred = np.array([p.mean(0).argmax() for p in win_probs])
    sos_pred = np.array([p[:, sos_idx].max() >= thr for p in win_probs])
    sos_true = np.isin(labels, sos_idx)
    macro = f1_score(labels, pred, average="macro", labels=list(range(len(classes))), zero_division=0)
    sos_f1 = f1_score(sos_true, sos_pred, zero_division=0)
    return {"macro_f1": macro, "sos_f1": sos_f1, "val_score": 0.5 * macro + 0.5 * sos_f1,
            "sos_recall": float(sos_pred[sos_true].mean()) if sos_true.any() else 0.0,
            "sos_false_rate": float(sos_pred[~sos_true].mean()) if (~sos_true).any() else 0.0}


def make_schedule(opt, epochs, steps_per_epoch, warmup_epochs):
    total, warm = epochs * steps_per_epoch, max(1, warmup_epochs * steps_per_epoch)
    return torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: (s + 1) / warm if s < warm
        else 0.5 * (1 + math.cos(math.pi * (s - warm) / max(1, total - warm))))


def train(cfg, run_dir, train_folds, val_fold=None, trial=None, epochs=None, log=print):
    t0 = time.time()
    tr = cfg["train"]
    seed = cfg["data"]["seed"]
    torch.manual_seed(seed)
    device = torch.device(tr["device"] if torch.cuda.is_available() else "cpu")
    torch.backends.cudnn.benchmark = True
    torch.backends.cuda.matmul.allow_tf32 = torch.backends.cudnn.allow_tf32 = True

    cache = Cache("clips")
    sampler = TrainSampler(cache, train_folds, cfg, np.random.default_rng(seed))
    has_val = val_fold is not None
    val_rows = cache.df.index[cache.df.fold == val_fold].values if has_val else None
    val_labels = cache.df.label_id.values[val_rows] if has_val else None
    val_windows = None
    if has_val:                       # cut once and kept on the GPU (float16), reused every epoch
        w, owner = build_windows(cache, val_rows, cfg)
        val_windows = (torch.from_numpy(w).to(device, dtype=torch.float16), owner)

    n_cls = len(cfg["data"]["classes"])
    model = SOSNet(cfg, n_cls).to(device).to(memory_format=torch.channels_last)
    opt = torch.optim.AdamW(model.parameters(), lr=tr["lr"], weight_decay=tr["weight_decay"])
    epochs = epochs or tr["epochs"]
    steps = max(1, tr["samples_per_epoch"] // tr["batch_size"])
    sched = make_schedule(opt, epochs, steps, tr["warmup_epochs"])
    gen = torch.Generator(device=device).manual_seed(seed)
    smooth = tr["label_smoothing"]
    dtype = torch.bfloat16 if tr["precision"] == "bf16" else torch.float16

    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    hist, best, best_epoch, bad = [], -1.0, 0, 0
    prefetch = Prefetcher(sampler, tr["batch_size"])
    try:
        for ep in range(1, epochs + 1):
            model.train()
            losses = []
            for _ in range(steps):
                x, y = prefetch.next()
                x, y = x.to(device, non_blocking=True), y.to(device, non_blocking=True)
                y_soft = torch.full((len(y), n_cls), smooth / n_cls, device=device)
                y_soft.scatter_(1, y[:, None], 1 - smooth + smooth / n_cls)
                x, y_soft = augment_gpu(x, y_soft, cfg, gen)
                with torch.autocast(device_type=device.type, dtype=dtype, enabled=device.type == "cuda"):
                    logits = model(x)
                loss = torch.sum(-y_soft * torch.log_softmax(logits.float(), dim=1), dim=1).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
                opt.step()
                sched.step()
                losses.append(loss.item())
            row = {"epoch": ep, "loss": float(np.mean(losses)), "lr": sched.get_last_lr()[0]}
            if has_val:
                probs = predict_clips(model, cache, val_rows, cfg, device, windows=val_windows)
                row.update(clip_metrics(probs, val_labels, cfg))
                if row["val_score"] > best:
                    best, best_epoch, bad = row["val_score"], ep, 0
                    torch.save(model.state_dict(), run_dir / "best.pt")
                else:
                    bad += 1
                if trial is not None:
                    import optuna
                    trial.report(row["val_score"], ep)
                    if trial.should_prune():
                        raise optuna.TrialPruned()
            else:
                torch.save(model.state_dict(), run_dir / "best.pt")
            hist.append(row)
            log(" ".join(f"{k}={v:.4f}" if isinstance(v, float) else f"{k}={v}" for k, v in row.items()))
            if has_val and bad >= tr["early_stop_patience"]:
                log(f"early stop at epoch {ep} (best {best:.4f} at {best_epoch})")
                break
    finally:
        prefetch.close()
        pd.DataFrame(hist).to_csv(run_dir / "history.csv", index=False)

    summary = {"best_val_score": best, "best_epoch": best_epoch, "epochs_run": len(hist),
               "train_folds": [int(f) for f in train_folds], "val_fold": val_fold,
               "minutes": round((time.time() - t0) / 60, 2)}
    if has_val and best_epoch:
        summary["best_val_metrics"] = {k: v for k, v in hist[best_epoch - 1].items() if k not in ("epoch", "lr")}
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default=time.strftime("run_%Y%m%d_%H%M%S"))
    ap.add_argument("--config", default=None)
    ap.add_argument("--final", action="store_true", help="train on train+val folds, no validation")
    ap.add_argument("--epochs", type=int, default=None)
    ap.add_argument("--seed", type=int, default=None, help="override data.seed (weights init, sampling)")
    args = ap.parse_args()
    cfg = load_config(args.config) if args.config else load_config()
    if args.seed is not None:
        cfg["data"]["seed"] = args.seed
    d = cfg["data"]
    folds = [f for f in range(d["n_folds"]) if f != d["test_fold"]]
    if args.final:
        summary = train(copy.deepcopy(cfg), RUNS / args.name, folds, None, epochs=args.epochs)
    else:
        summary = train(copy.deepcopy(cfg), RUNS / args.name, [f for f in folds if f != d["val_fold"]],
                        d["val_fold"], epochs=args.epochs)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

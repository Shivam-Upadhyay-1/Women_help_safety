"""Training batches (with augmentation) and evaluation windows, built from the preprocessing cache.

Training windows (config `augment:`):
- class-balanced: each class is drawn equally often; within a class a source recording (group) is drawn first,
  then a clip, so the 5 ambulance videos cannot dominate the siren class
- events shorter than the window are placed at a random position inside a background window from the training
  folds (any dataset), at a random event-to-background ratio (snr_db_min..snr_db_max); longer events are mixed the
  same way with probability bg_mix_prob. Some short events are zero-padded instead (zero_pad_prob), matching how
  short test clips are scored.
- random gain, random low-pass (muffled microphone), waveform mixup; SpecAugment happens in the model front end.
"""
import threading

import numpy as np
import pandas as pd
import torch

from common import DATA

CACHE = DATA / "cache"


class Cache:
    def __init__(self, name):
        self.audio = np.load(CACHE / f"{name}_audio.npy", mmap_mode="r")
        self.df = pd.read_csv(CACHE / f"{name}.csv")

    def clip(self, i):
        r = self.df.iloc[i]
        return np.asarray(self.audio[r.offset:r.offset + r.length], dtype=np.float32)


class TrainSampler:
    def __init__(self, cache: Cache, folds, cfg, rng):
        d, a = cfg["data"], cfg["augment"]
        self.cache, self.a = cache, a
        self._seed_seq = np.random.SeedSequence(int(rng.integers(2 ** 31)))
        self._local = threading.local()                 # one random generator per prefetch thread
        self.audio = np.array(cache.audio)                # load fully into RAM (about 1.6 GB float16)
        self.W = int(d["window_s"] * d["sample_rate"])
        self.sr = d["sample_rate"]
        self.n_cls = len(d["classes"])
        df = cache.df[cache.df.fold.isin(folds)].reset_index()
        self.off, self.len = df.offset.values, df.length.values
        self.by_class = []                                # class -> list of arrays of row positions per group
        for c in range(self.n_cls):
            sub = df[df.label_id == c]
            self.by_class.append([g.index.values for _, g in sub.groupby("group")])
        bg = df[(df.label == "background")]
        self.bg_rows = bg.index.values
        self.bg_long = bg.index.values[bg.length.values >= self.W]

    @property
    def rng(self):
        if not hasattr(self._local, "g"):
            self._local.g = np.random.default_rng(self._seed_seq.spawn(1)[0])
        return self._local.g

    def _pick(self, c):
        groups = self.by_class[c]
        g = groups[self.rng.integers(len(groups))]
        return g[self.rng.integers(len(g))]

    def _crop(self, row, n):
        L, o = self.len[row], self.off[row]
        s = o + (self.rng.integers(L - n + 1) if L > n else 0)
        return np.asarray(self.audio[s:s + min(n, L)], dtype=np.float32)

    def _background(self):
        row = self.bg_long[self.rng.integers(len(self.bg_long))]
        return self._crop(row, self.W)

    def _mix(self, event, start, snr_db):
        """Place `event` at `start` inside a background window, scaled to the requested event/background ratio."""
        bg = self._background()
        out = bg.copy()
        e_rms = np.sqrt(np.mean(event ** 2)) + 1e-6
        b_rms = np.sqrt(np.mean(bg[start:start + len(event)] ** 2)) + 1e-6
        scale_bg = e_rms / (b_rms * 10 ** (snr_db / 20))
        out *= min(scale_bg, 10.0)
        out[start:start + len(event)] += event
        return out

    def sample(self, batch):
        a, W = self.a, self.W
        x = np.zeros((batch, W), dtype=np.float32)
        y = np.zeros(batch, dtype=np.int64)
        for i in range(batch):
            c = int(self.rng.integers(self.n_cls))
            row = self._pick(c)
            y[i] = c
            ev = self._crop(row, W)
            short = len(ev) < W
            if c == 0 and not short and self.rng.random() > a["bg_mix_prob"] * 0.5:
                x[i] = ev                                     # plain background window
                continue
            if short and self.rng.random() < a["zero_pad_prob"]:
                s = self.rng.integers(W - len(ev) + 1)
                x[i, s:s + len(ev)] = ev                      # zero padded, like short test clips
            elif short or self.rng.random() < a["bg_mix_prob"]:
                s = self.rng.integers(W - len(ev) + 1)
                x[i] = self._mix(ev, s, self.rng.uniform(a["snr_db_min"], a["snr_db_max"]))
            else:
                x[i] = ev
        return torch.from_numpy(x), torch.from_numpy(y)


def augment_gpu(x, y_soft, cfg, gen):
    """Gain, low-pass and mixup on the GPU. x: (B, W) float32, y_soft: (B, C)."""
    a = cfg["augment"]
    B, W = x.shape
    dev = x.device
    gain = 10 ** ((torch.rand(B, 1, device=dev, generator=gen) * 2 - 1) * a["gain_db"] / 20)
    x = x * gain
    lp = torch.rand(B, device=dev, generator=gen) < a["lowpass_prob"]
    if lp.any():                                           # smooth low-pass via an FFT-domain mask
        X = torch.fft.rfft(x[lp], dim=1)
        freqs = torch.fft.rfftfreq(W, 1 / cfg["data"]["sample_rate"]).to(dev)
        cut = a["lowpass_hz_min"] + torch.rand(int(lp.sum()), 1, device=dev, generator=gen) * (
            a["lowpass_hz_max"] - a["lowpass_hz_min"])
        mask = torch.sigmoid((cut - freqs.unsqueeze(0)) / (0.08 * cut))
        x[lp] = torch.fft.irfft(X * mask, n=W, dim=1)
    if torch.rand(1, device=dev, generator=gen).item() < a["mixup_prob"]:
        lam = torch.distributions.Beta(a["mixup_alpha"], a["mixup_alpha"]).sample((B, 1)).to(dev)
        lam = torch.maximum(lam, 1 - lam)                  # keep the first clip dominant
        perm = torch.randperm(B, device=dev, generator=gen)
        x = lam * x + (1 - lam) * x[perm]
        y_soft = lam * y_soft + (1 - lam) * y_soft[perm]
    return x.clamp(-1, 1), y_soft


def eval_windows(sig, W, hop):
    """Split one clip into fixed windows. Short clips are zero-padded (centred) to one window."""
    if len(sig) <= W:
        out = np.zeros(W, dtype=np.float32)
        s = (W - len(sig)) // 2
        out[s:s + len(sig)] = sig
        return out[None]
    starts = list(range(0, len(sig) - W + 1, hop))
    if starts[-1] + W < len(sig):
        starts.append(len(sig) - W)
    return np.stack([sig[s:s + W] for s in starts])


def build_windows(cache: Cache, rows, cfg):
    """All evaluation windows of the given clips, plus which clip each window belongs to."""
    d = cfg["data"]
    W, hop = int(d["window_s"] * d["sample_rate"]), int(d["eval_hop_s"] * d["sample_rate"])
    off, length = cache.df.offset.values, cache.df.length.values
    wins, owner = [], []
    for k, i in enumerate(rows):
        sig = np.asarray(cache.audio[off[i]:off[i] + length[i]], dtype=np.float32)
        w = eval_windows(sig, W, hop)
        wins.append(w)
        owner.append(np.full(len(w), k))
    return np.concatenate(wins), np.concatenate(owner)


@torch.no_grad()
def predict_windows(model, windows, device, batch=512):
    """Softmax probabilities for an array of windows (N, W)."""
    model.eval()
    probs = []
    for s in range(0, len(windows), batch):
        xb = windows[s:s + batch]
        xb = xb.float() if torch.is_tensor(xb) else torch.from_numpy(xb).to(device, non_blocking=True)
        with torch.autocast(device_type="cuda", dtype=torch.bfloat16, enabled=device.type == "cuda"):
            probs.append(torch.softmax(model(xb).float(), dim=1).cpu().numpy())
    return np.concatenate(probs)


def split_by_owner(probs, owner, n):
    order = np.argsort(owner, kind="stable")
    bounds = np.searchsorted(owner[order], np.arange(n + 1))
    return [probs[order[bounds[k]:bounds[k + 1]]] for k in range(n)]


def predict_clips(model, cache: Cache, rows, cfg, device, windows=None):
    """Window-level probabilities per clip: list of (n_windows, C). Pass `windows` to reuse precomputed ones."""
    allw, owner = windows if windows is not None else build_windows(cache, rows, cfg)
    return split_by_owner(predict_windows(model, allw, device), owner, len(rows))


class Prefetcher:
    """Builds training batches in a background thread so the GPU never waits for the CPU."""

    def __init__(self, sampler, batch, depth=4):
        import queue
        import threading
        self.q = queue.Queue(maxsize=depth)
        self.stop = False

        def work():
            while not self.stop:
                self.q.put(sampler.sample(batch))
        self.threads = [threading.Thread(target=work, daemon=True) for _ in range(2)]
        for t in self.threads:
            t.start()

    def next(self):
        return self.q.get()

    def close(self):
        self.stop = True

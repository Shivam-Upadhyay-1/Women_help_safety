"""Spectrogram front end + EfficientAT MobileNetV3 (mn10_as) with a 5-class head.

The front end reproduces EfficientAT's AugmentMelSTFT exactly (pre-emphasis, 1024-point STFT with an
800-sample window and 320-sample hop, Kaldi mel banks, log, (x + 4.5) / 5 scaling), because the pretrained
weights expect that input. It is rewritten here because the original uses torch/torchaudio calls that newer
versions removed. Original code: https://github.com/fschmid56/EfficientAT (MIT licence, third_party/EfficientAT).
"""
import contextlib
import io
import math
import os
import sys

import torch
from torch import nn

from common import ROOT

_EAT = ROOT / "third_party" / "EfficientAT"
sys.path.insert(0, str(_EAT))
_cwd = os.getcwd()
os.chdir(_EAT)   # EfficientAT's helpers read metadata/ by a relative path at import time
try:
    from models.mn.model import get_model as _get_mn  # noqa: E402
finally:
    os.chdir(_cwd)


def kaldi_mel_banks(n_mels, n_fft, sr, fmin, fmax):
    """Same triangles as torchaudio.compliance.kaldi.get_mel_banks (no VTLN warp), padded to n_fft//2 + 1 bins."""
    mel = lambda f: 1127.0 * math.log(1.0 + f / 700.0)  # noqa: E731
    n_bins = n_fft // 2
    fft_bin_width = sr / n_fft
    mel_low, mel_high = mel(fmin), mel(fmax)
    delta = (mel_high - mel_low) / (n_mels + 1)
    b = torch.arange(n_mels, dtype=torch.float64).unsqueeze(1)
    left, center, right = mel_low + b * delta, mel_low + (b + 1) * delta, mel_low + (b + 2) * delta
    freqs_mel = 1127.0 * torch.log1p(fft_bin_width * torch.arange(n_bins, dtype=torch.float64) / 700.0).unsqueeze(0)
    up = (freqs_mel - left) / (center - left)
    down = (right - freqs_mel) / (right - center)
    banks = torch.clamp(torch.minimum(up, down), min=0.0)
    return torch.nn.functional.pad(banks, (0, 1)).float()   # (n_mels, n_fft//2 + 1)


class MelFrontEnd(nn.Module):
    def __init__(self, sr=32000, n_mels=128, n_fft=1024, win_length=800, hop=320,
                 fmin=0.0, fmin_aug_range=10, fmax_aug_range=2000, freq_mask=0, time_mask=0):
        super().__init__()
        self.sr, self.n_mels, self.n_fft, self.win_length, self.hop = sr, n_mels, n_fft, win_length, hop
        self.fmin, self.fmax = fmin, sr // 2 - fmax_aug_range // 2
        self.fmin_aug_range, self.fmax_aug_range = fmin_aug_range, fmax_aug_range
        self.freq_mask, self.time_mask = freq_mask, time_mask
        self.register_buffer("window", torch.hann_window(win_length, periodic=False), persistent=False)
        self.register_buffer("preemph", torch.tensor([[[-0.97, 1.0]]]), persistent=False)
        self.register_buffer("mel_eval", kaldi_mel_banks(n_mels, n_fft, sr, self.fmin, self.fmax), persistent=False)

    def forward(self, wav):                                   # wav: (B, samples) float
        x = nn.functional.conv1d(wav.float().unsqueeze(1), self.preemph).squeeze(1)
        spec = torch.stft(x, self.n_fft, hop_length=self.hop, win_length=self.win_length, window=self.window,
                          center=True, normalized=False, return_complex=True)
        power = spec.real ** 2 + spec.imag ** 2              # (B, n_fft//2+1, T)
        if self.training:                                     # random mel range shift, as in pretraining
            fmin = self.fmin + int(torch.randint(self.fmin_aug_range, (1,)))
            fmax = self.fmax + self.fmax_aug_range // 2 - int(torch.randint(self.fmax_aug_range, (1,)))
            mel_basis = kaldi_mel_banks(self.n_mels, self.n_fft, self.sr, fmin, fmax).to(power.device)
        else:
            mel_basis = self.mel_eval
        mel = torch.log(torch.matmul(mel_basis, power) + 1e-5)
        if self.training:
            mel = self._spec_augment(mel)
        return ((mel + 4.5) / 5.0).unsqueeze(1)               # (B, 1, n_mels, T)

    def _spec_augment(self, mel):
        B, F, T = mel.shape
        dev = mel.device
        for size, axis_len, dim in ((self.freq_mask, F, 1), (self.time_mask, T, 2)):
            if size <= 0:
                continue
            w = torch.randint(0, size + 1, (B, 1), device=dev)
            start = (torch.rand(B, 1, device=dev) * (axis_len - w).clamp(min=1)).long()
            idx = torch.arange(axis_len, device=dev).unsqueeze(0)
            mask = (idx >= start) & (idx < start + w)          # (B, axis_len)
            mel = mel.masked_fill(mask.unsqueeze(2) if dim == 1 else mask.unsqueeze(1), 0.0)
        return mel


class SOSNet(nn.Module):
    """Waveform in, class logits out. Works on any window length (global pooling in the head)."""

    def __init__(self, cfg, n_classes):
        super().__init__()
        a, m, d = cfg["augment"], cfg["model"], cfg["data"]
        self.front = MelFrontEnd(sr=d["sample_rate"], n_mels=m["n_mels"],
                                 freq_mask=a["freq_mask"], time_mask=a["time_mask"])
        frames = int(d["window_s"] * d["sample_rate"] / 320) + 1
        width = {"mn04_as": 0.4, "mn05_as": 0.5, "mn10_as": 1.0, "mn20_as": 2.0}[m["name"]]
        with contextlib.redirect_stdout(io.StringIO()):          # get_model prints the whole architecture
            self.net = _get_mn(num_classes=527, pretrained_name=None, width_mult=width, head_type="mlp",
                               input_dim_f=m["n_mels"], input_dim_t=frames)
        if m.get("pretrained"):
            state = torch.load(ROOT / m["pretrained"], map_location="cpu", weights_only=True)
            self.net.load_state_dict(state)                     # AudioSet weights, all 527 outputs
        head_in = self.net.classifier[5].in_features
        self.net.classifier[4].p = m["head_dropout"]
        self.net.classifier[5] = nn.Linear(head_in, n_classes)  # new 5-class output layer

    def forward(self, wav):
        logits, _ = self.net(self.front(wav))
        return logits


class Ensemble(nn.Module):
    """Average of several trained SOSNets (same config, different seeds). Returns log of the mean probability,
    so softmax(output) = mean of the members' probabilities."""

    def __init__(self, members):
        super().__init__()
        self.members = nn.ModuleList(members)

    def forward(self, wav):
        p = torch.stack([torch.softmax(m(wav).float(), dim=1) for m in self.members]).mean(0)
        return torch.log(p.clamp_min(1e-8))


def load_run(run_dir, device="cpu"):
    """Load a run folder: a single model (best.pt) or an ensemble (members.json listing other run folders)."""
    import json
    import yaml
    cfg = yaml.safe_load((run_dir / "config.yaml").read_text())
    n_cls = len(cfg["data"]["classes"])
    members = [run_dir.parent / m for m in json.loads((run_dir / "members.json").read_text())] \
        if (run_dir / "members.json").exists() else [run_dir]
    nets = []
    for m in members:
        net = SOSNet(cfg, n_cls)
        net.load_state_dict(torch.load(m / "best.pt", map_location=device, weights_only=True))
        nets.append(net)
    model = nets[0] if len(nets) == 1 else Ensemble(nets)
    return model.to(device).eval(), cfg


if __name__ == "__main__":
    from common import load_config
    cfg = load_config()
    net = SOSNet(cfg, 5).eval()
    with torch.no_grad():
        out = net(torch.randn(2, int(cfg["data"]["window_s"] * cfg["data"]["sample_rate"])))
    print("output", tuple(out.shape), "params", sum(p.numel() for p in net.parameters()) / 1e6, "M")

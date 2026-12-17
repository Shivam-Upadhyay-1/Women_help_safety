"""Sentence embeddings with all-MiniLM-L6-v2, run in plain numpy (no torch).

The model's weights (~90 MB) are read from the local Hugging Face cache; the forward pass is the standard
BERT encoder (6 layers, 384 dims) + mean pooling + L2 normalisation, exactly as sentence-transformers does.
It uses ~100 MB of memory and loads in a few seconds, which suits this laptop. Matches the reference
model to cosine > 0.9999 (tests/test_companion_embedder.py).

Set HAVEN_EMBED_MODEL_DIR to a folder with model.safetensors + tokenizer.json to use a copy elsewhere.
"""
from __future__ import annotations

import glob
import json
import math
import os
import threading
from pathlib import Path

import numpy as np

DIM = 384
MAX_TOKENS = 256
_CACHE_GLOB = "~/.cache/huggingface/hub/models--sentence-transformers--all-MiniLM-L6-v2/snapshots/*/model.safetensors"


class EmbedderUnavailable(RuntimeError):
    pass


def find_model_dir() -> Path:
    env = os.getenv("HAVEN_EMBED_MODEL_DIR")
    if env and (Path(env) / "model.safetensors").exists():
        return Path(env)
    hits = sorted(glob.glob(os.path.expanduser(_CACHE_GLOB)))
    if not hits:
        raise EmbedderUnavailable("MiniLM model not found. Set HAVEN_EMBED_MODEL_DIR (see docs/COMPANION.md).")
    return Path(hits[-1]).parent


def _erf(x: np.ndarray) -> np.ndarray:
    # Abramowitz & Stegun 7.1.26 (max error 1.5e-7): exact-GELU quality without scipy.
    s = np.sign(x)
    a = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * a)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-a * a)
    return s * y


def _gelu(x: np.ndarray) -> np.ndarray:
    return 0.5 * x * (1.0 + _erf(x / math.sqrt(2.0)))


def _layer_norm(x: np.ndarray, w: np.ndarray, b: np.ndarray, eps: float) -> np.ndarray:
    mu = x.mean(-1, keepdims=True)
    var = ((x - mu) ** 2).mean(-1, keepdims=True)
    return (x - mu) / np.sqrt(var + eps) * w + b


class MiniLM:
    def __init__(self, model_dir: Path | None = None):
        from safetensors.numpy import load_file
        from tokenizers import Tokenizer

        d = Path(model_dir) if model_dir else find_model_dir()
        cfg = json.loads((d / "config.json").read_text(encoding="utf-8"))
        self.heads = cfg["num_attention_heads"]
        self.layers = cfg["num_hidden_layers"]
        self.eps = cfg.get("layer_norm_eps", 1e-12)
        self.w = {k: v.astype(np.float32) for k, v in load_file(str(d / "model.safetensors")).items()
                  if not k.startswith("pooler") and k != "embeddings.position_ids"}
        self.tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        self.tok.no_padding()             # tokenizer.json pads to 128 by default; padding is done per batch below
        self.tok.enable_truncation(MAX_TOKENS)

    def _encode(self, ids: np.ndarray, mask: np.ndarray) -> np.ndarray:
        w, n, h = self.w, ids.shape[1], self.heads
        x = (w["embeddings.word_embeddings.weight"][ids]
             + w["embeddings.position_embeddings.weight"][:n][None]
             + w["embeddings.token_type_embeddings.weight"][0][None, None])
        x = _layer_norm(x, w["embeddings.LayerNorm.weight"], w["embeddings.LayerNorm.bias"], self.eps)
        b, _, d = x.shape
        hd = d // h
        neg = (1.0 - mask[:, None, None, :].astype(np.float32)) * -1e9
        for i in range(self.layers):
            p = f"encoder.layer.{i}."
            def lin(v, name):
                return v @ w[p + name + ".weight"].T + w[p + name + ".bias"]
            q = lin(x, "attention.self.query").reshape(b, n, h, hd).transpose(0, 2, 1, 3)
            k = lin(x, "attention.self.key").reshape(b, n, h, hd).transpose(0, 2, 1, 3)
            v = lin(x, "attention.self.value").reshape(b, n, h, hd).transpose(0, 2, 1, 3)
            att = q @ k.transpose(0, 1, 3, 2) / math.sqrt(hd) + neg
            att = np.exp(att - att.max(-1, keepdims=True))
            att /= att.sum(-1, keepdims=True)
            ctx = (att @ v).transpose(0, 2, 1, 3).reshape(b, n, d)
            x = _layer_norm(x + lin(ctx, "attention.output.dense"),
                            w[p + "attention.output.LayerNorm.weight"], w[p + "attention.output.LayerNorm.bias"], self.eps)
            ff = lin(_gelu(lin(x, "intermediate.dense")), "output.dense")
            x = _layer_norm(x + ff, w[p + "output.LayerNorm.weight"], w[p + "output.LayerNorm.bias"], self.eps)
        m = mask[:, :, None].astype(np.float32)
        pooled = (x * m).sum(1) / np.maximum(m.sum(1), 1e-9)
        return pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)

    def embed(self, texts: list[str], batch: int = 16) -> np.ndarray:
        out = []
        for s in range(0, len(texts), batch):
            enc = self.tok.encode_batch(texts[s:s + batch])
            n = max(len(e.ids) for e in enc)
            ids = np.zeros((len(enc), n), dtype=np.int64)
            mask = np.zeros((len(enc), n), dtype=np.int64)
            for j, e in enumerate(enc):
                ids[j, :len(e.ids)] = e.ids
                mask[j, :len(e.ids)] = 1
            out.append(self._encode(ids, mask))
        return np.vstack(out) if out else np.zeros((0, DIM), dtype=np.float32)


_model: MiniLM | None = None
_lock = threading.Lock()


def get_embedder() -> MiniLM:
    global _model
    with _lock:
        if _model is None:
            _model = MiniLM()
        return _model


def embed(texts: list[str]) -> np.ndarray:
    return get_embedder().embed(texts)

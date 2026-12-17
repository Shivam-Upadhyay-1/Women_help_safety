"""The numpy MiniLM must give the same vectors as the real sentence-transformers model."""
import json
import time
from pathlib import Path

import numpy as np
import pytest

from app.companion import embedder

REF = json.loads((Path(__file__).parent / "data_minilm_reference.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def model():
    try:
        return embedder.get_embedder()
    except embedder.EmbedderUnavailable as e:
        pytest.skip(str(e))


def test_matches_the_reference_model(model):
    got = model.embed(REF["texts"])
    ref = np.array(REF["vectors"], dtype=np.float32)
    cos = (got * ref).sum(1)
    assert got.shape == (len(REF["texts"]), embedder.DIM)
    assert cos.min() > 0.9999, cos


def test_vectors_are_unit_length_and_meaningful(model):
    v = model.embed(["someone is following me", "a man keeps walking behind me", "recipe for banana bread"])
    assert np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=1e-5)
    assert v[0] @ v[1] > v[0] @ v[2] + 0.2


def test_fast_enough_on_this_laptop(model):
    model.embed(["warm up"])
    t = time.perf_counter()
    model.embed(["I think someone is following me near the metro station, what should I do?"])
    assert time.perf_counter() - t < 0.5

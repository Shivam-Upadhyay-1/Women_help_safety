"""Shared paths, config loading and environment for the SOS sound model.

Importing this module first keeps every cache and temp file on the D: drive (inside sos_audio_model/.cache),
because C: is nearly full.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # sos_audio_model/
PROJECT = ROOT.parent                                # repository root
CACHE = ROOT / ".cache"
for var, sub in [("HF_HOME", "huggingface"), ("TORCH_HOME", "torch"), ("PIP_CACHE_DIR", "pip"),
                 ("TMP", "tmp"), ("TEMP", "tmp"), ("TMPDIR", "tmp"), ("MPLCONFIGDIR", "matplotlib"),
                 ("NUMBA_CACHE_DIR", "numba")]:
    os.environ[var] = str(CACHE / sub)
    (CACHE / sub).mkdir(parents=True, exist_ok=True)

import yaml  # noqa: E402

DATA = ROOT / "data"
REPORTS = ROOT / "reports"
RUNS = ROOT / "runs"
for d in (DATA, REPORTS, RUNS):
    d.mkdir(exist_ok=True)

# Source datasets (outside this folder, never modified)
NINA = PROJECT / "NINA-Dataset" / "AudioFiles"
MIVIA = PROJECT / "MIVIA_ROAD_DB1" / "AudioFiles"
ASVP = PROJECT / "Scream-Datasets" / "ASVP-ESD" / "ASVP-ESD"
LAION = PROJECT / "Scream-Datasets" / "LAION-VocalBursts-Scream" / "clips"
MENDELEY = PROJECT / "Scream-Datasets" / "Mendeley-Danger"


def load_config(path=ROOT / "config.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)

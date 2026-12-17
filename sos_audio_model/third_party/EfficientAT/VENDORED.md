# Vendored copy of EfficientAT

Source: https://github.com/fschmid56/EfficientAT, commit a425fdce92572e602a1d5634799bd9f1f2efa806 (2024-11-20).
Licence: MIT (see LICENSE). Copied unmodified for the Haven SOS sound model; only the `.git` folder and the
`images/` documentation pictures were removed.

Haven uses `models/mn/` (the MobileNetV3 network), `helpers/utils.py` and `metadata/class_labels_indices.csv`.
The spectrogram front end is re-implemented in `sos_audio_model/src/model.py` (the original uses calls removed in
current PyTorch). The AudioSet weights `mn10_as_mAP_471.pt` come from this repository's v0.0.1 release.

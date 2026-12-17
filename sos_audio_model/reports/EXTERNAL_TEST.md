# External test: run `final_model` on datasets it has never seen

No retraining, no tuning, no threshold change (SOS threshold 0.55). Scoring identical to the internal evaluation: 4 s windows every 0.5 s; class = highest mean probability; SOS = any window with P(crash) or P(scream) >= threshold.

## ESC-50 (2,000 clips, 50 everyday sound categories, no screams or crashes)

- **Accuracy (siren vs background): 85.5%**
- Siren: recall 25.0% (40 clips), precision 20.8%
- **SOS false-trigger rate: 10.2%** of all 2,000 clips (none of them is a crash or scream)

Categories that most often (wrongly) trigger SOS:

| category       |   clips |   sos_rate | top_pred   |
|:---------------|--------:|-----------:|:-----------|
| rooster        |      40 |      0.825 | scream     |
| glass_breaking |      40 |      0.675 | background |
| cat            |      40 |      0.55  | scream     |
| thunderstorm   |      40 |      0.425 | background |
| crying_baby    |      40 |      0.425 | background |
| fireworks      |      40 |      0.325 | background |
| sheep          |      40 |      0.3   | background |
| sea_waves      |      40 |      0.25  | background |

## FSD50K evaluation set (10,231 real-world Freesound clips)

**Scream vs everyday sound (SOS decision): accuracy 92.3%, recall 87.8%, precision 14.4%, F1 0.247** (123 screams, 8372 everyday clips)

| Group | Clips | Result |
|---|---|---|
| Screaming | 123 | SOS raised for **87.8%**; classed as scream 81.3% |
| Siren | 55 | classed as siren **9.1%** |
| Shout / yell (not scream) | 164 | SOS raised 33.5% (borderline: not counted either way) |
| Everyday sounds (no distress/impact label) | 8372 | **false SOS 7.7%** (music 5.8%, speech 13.0%) |
| Impact sounds (explosion, shatter, slam, gunshot...) | 960 | SOS raised 27.5%; classed as crash 23.6% (not car crashes, reported for information) |

## Human screaming detection set (Dynamic-SUPERB, yes/no per clip)

**Accuracy 67.5%**, recall 70.0%, precision 66.7%, F1 0.683, false-positive rate 35.0% (20 scream clips, 20 non-scream clips)

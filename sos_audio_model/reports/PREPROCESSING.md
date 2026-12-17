# Preprocessing summary

- Format: mono, 32000 Hz, float16 (soxr_hq resampling). No loudness normalisation.
- Scream audit dropped 177 clips (laion 92, asvp 85).
- Training/validation/test clips: 5585 (7.11 h)
- Mendeley false-alarm test: 19339 clips (5.37 h)
- MIVIA streams for live-style evaluation: 29 files (0.51 h), 200 events

Clips per fold and class after filtering (fold 3 = test, fold 2 = validation):

| fold   |   background |   crash |   scream |   siren |   tire_skid |   All |
|:-------|-------------:|--------:|---------:|--------:|------------:|------:|
| 0      |         1103 |      50 |      163 |     125 |          51 |  1492 |
| 1      |         1045 |      58 |      169 |      43 |          54 |  1369 |
| 2      |         1024 |      52 |      160 |      44 |          50 |  1330 |
| 3      |         1077 |      50 |      173 |      44 |          50 |  1394 |
| All    |         4249 |     210 |      665 |     256 |         205 |  5585 |

Audio hours per class:

| label      |   hours |
|:-----------|--------:|
| background |   5.709 |
| crash      |   0.149 |
| scream     |   0.558 |
| siren      |   0.605 |
| tire_skid  |   0.092 |
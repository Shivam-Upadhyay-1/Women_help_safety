# Evaluation of run `final_model`

All numbers come from data the model never trained on and that tuning never looked at.

## 1. Test fold (clip level)

1394 clips. Class = highest average probability over the clip's 4 s windows; SOS = any window with P(crash) or P(scream) >= 0.5.

- **Macro F1 (5 classes): 0.949**, accuracy 0.964
- **SOS: recall 0.955, precision 0.775, F1 0.855**; non-SOS clips that falsely trigger: 5.3%

|            |   precision |   recall |   f1-score |   support |
|:-----------|------------:|---------:|-----------:|----------:|
| background |       0.991 |    0.965 |      0.978 |      1077 |
| crash      |       0.833 |    1     |      0.909 |        50 |
| scream     |       0.845 |    0.942 |      0.891 |       173 |
| siren      |       1     |    1     |      1     |        44 |
| tire_skid  |       0.98  |    0.96  |      0.97  |        50 |

![confusion](confusion_matrix.png)

Per dataset:

| dataset   |   clips |   accuracy |   SOS clips |   SOS recall |   false trigger rate |
|:----------|--------:|-----------:|------------:|-------------:|---------------------:|
| asvp      |    1058 |      0.959 |         165 |        0.945 |                0.053 |
| laion     |       6 |      1     |           6 |        1     |              nan     |
| mivia     |     215 |      0.977 |          50 |        1     |                0.085 |
| nina      |     115 |      0.983 |           2 |        0.5   |                0.009 |

## 2. SOS threshold: detection vs false alarms

Recommended threshold **0.65**: the lowest false-alarm rate that still catches at least 90% of test crashes/screams (falls back to best F1). Set it in `config.yaml` under `sos.threshold`.

|   threshold |   sos_recall |   sos_precision |   sos_f1 |   test_false_trigger |   mendeley_normal_trigger |
|------------:|-------------:|----------------:|---------:|---------------------:|--------------------------:|
|        0.3  |        0.978 |           0.699 |    0.815 |                0.08  |                     0.099 |
|        0.35 |        0.973 |           0.728 |    0.833 |                0.069 |                     0.075 |
|        0.4  |        0.969 |           0.74  |    0.839 |                0.065 |                     0.06  |
|        0.45 |        0.964 |           0.752 |    0.845 |                0.061 |                     0.042 |
|        0.5  |        0.955 |           0.775 |    0.855 |                0.053 |                     0.031 |
|        0.55 |        0.955 |           0.81  |    0.877 |                0.043 |                     0.023 |
|        0.6  |        0.937 |           0.829 |    0.88  |                0.037 |                     0.019 |
|        0.65 |        0.924 |           0.848 |    0.884 |                0.032 |                     0.012 |
|        0.7  |        0.897 |           0.866 |    0.881 |                0.026 |                     0.007 |
|        0.75 |        0.883 |           0.883 |    0.883 |                0.022 |                     0.004 |
|        0.8  |        0.825 |           0.906 |    0.864 |                0.016 |                     0.002 |
|        0.85 |        0.552 |           0.904 |    0.685 |                0.011 |                     0.001 |
|        0.9  |        0.202 |           0.918 |    0.331 |                0.003 |                     0     |
|        0.95 |        0     |           0     |    0     |                0     |                     0     |

![sweep](threshold_sweep.png)

## 3. Live-style test on continuous audio

The 15 one-minute MIVIA test recordings (traffic with crashes and tire skids) are scanned like a live microphone: a 4.0 s window every 0.5 s, SOS when 2 of the last 3 windows exceed the threshold. Tire skids should **not** trigger SOS.

|   threshold |   crash_events |   crash_detected |   crash_detection_rate |   median_delay_s |   tire_events |   tire_triggered_sos |   false_alarms |   false_alarms_per_hour |   hours |
|------------:|---------------:|-----------------:|-----------------------:|-----------------:|--------------:|---------------------:|---------------:|------------------------:|--------:|
|        0.5  |             50 |               50 |                      1 |            1.058 |            50 |                    5 |              2 |                   7.684 |    0.26 |
|        0.65 |             50 |               50 |                      1 |            1.123 |            50 |                    2 |              0 |                   0     |    0.26 |

`median_delay_s`: time from the start of a crash to the SOS decision.

## 4. Mendeley false-alarm test

19339 one-second clips (5.4 h) of mostly music, speech and film sound, never used in training. 'normal' clips should not trigger; 'danger' clips are mostly not screams either (see the dataset analysis), so a low rate there is expected too.

| Mendeley class   |   clips |   SOS triggered @ 0.5 |   SOS triggered @ 0.65 |   predicted scream |   predicted crash |
|:-----------------|--------:|----------------------:|-----------------------:|-------------------:|------------------:|
| danger_child     |    6488 |                0.1289 |                 0.0783 |             0.1692 |            0.0108 |
| danger_women     |    6427 |                0.2096 |                 0.1237 |             0.2303 |            0.0692 |
| normal           |    6424 |                0.0308 |                 0.0117 |             0.0223 |            0.0397 |

At the recommended threshold, 75 of 6424 'normal' clips trigger SOS (each clip is scored alone, without the live consecutive-window rule).

## Training curves

![curves](training_curves.png)

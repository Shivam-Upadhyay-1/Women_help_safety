# Evaluation of run `final_model`

All numbers come from data the model never trained on and that tuning never looked at.

## 1. Test fold (clip level)

1394 clips. Class = highest average probability over the clip's 4 s windows; SOS = any window with P(crash) or P(scream) >= 0.55.

- **Macro F1 (5 classes): 0.963**, accuracy 0.973
- **SOS: recall 0.942, precision 0.882, F1 0.911**; non-SOS clips that falsely trigger: 2.4%
- SOS F1 counted like the classical baseline (predicted class is crash or scream): 0.922

|            |   precision |   recall |   f1-score |   support |
|:-----------|------------:|---------:|-----------:|----------:|
| background |       0.99  |    0.979 |      0.984 |      1077 |
| crash      |       0.893 |    1     |      0.943 |        50 |
| scream     |       0.89  |    0.931 |      0.91  |       173 |
| siren      |       1     |    1     |      1     |        44 |
| tire_skid  |       1     |    0.96  |      0.98  |        50 |

![confusion](confusion_matrix.png)

Per dataset:

| dataset   |   clips |   accuracy |   SOS clips |   SOS recall |   false trigger rate |
|:----------|--------:|-----------:|------------:|-------------:|---------------------:|
| asvp      |    1058 |      0.969 |         165 |        0.927 |                0.028 |
| laion     |       6 |      1     |           6 |        1     |              nan     |
| mivia     |     215 |      0.991 |          50 |        1     |                0.018 |
| nina      |     115 |      0.983 |           2 |        0.5   |                0     |

## 2. SOS threshold: detection vs false alarms

Recommended threshold **0.55**, chosen on the **validation** fold: the highest threshold (fewest false alarms) that still catches at least 90% of validation crashes/screams. The test and Mendeley columns show what that choice does on unseen data. Set it in `config.yaml` under `sos.threshold`.

|   threshold |   val_sos_recall |   sos_recall |   test_sos_precision |   sos_f1 |   test_false_trigger |   mendeley_normal_trigger |
|------------:|-----------------:|-------------:|---------------------:|---------:|---------------------:|--------------------------:|
|        0.3  |            0.967 |        0.982 |                0.771 |    0.864 |                0.056 |                     0.139 |
|        0.35 |            0.958 |        0.978 |                0.801 |    0.881 |                0.046 |                     0.11  |
|        0.4  |            0.939 |        0.964 |                0.833 |    0.894 |                0.037 |                     0.084 |
|        0.45 |            0.934 |        0.951 |                0.851 |    0.898 |                0.032 |                     0.062 |
|        0.5  |            0.92  |        0.946 |                0.865 |    0.904 |                0.028 |                     0.045 |
|        0.55 |            0.91  |        0.942 |                0.882 |    0.911 |                0.024 |                     0.031 |
|        0.6  |            0.896 |        0.928 |                0.896 |    0.912 |                0.02  |                     0.022 |
|        0.65 |            0.873 |        0.924 |                0.924 |    0.924 |                0.015 |                     0.013 |
|        0.7  |            0.854 |        0.915 |                0.932 |    0.923 |                0.013 |                     0.008 |
|        0.75 |            0.835 |        0.874 |                0.951 |    0.911 |                0.009 |                     0.005 |
|        0.8  |            0.75  |        0.812 |                0.963 |    0.881 |                0.006 |                     0.004 |
|        0.85 |            0.627 |        0.547 |                0.984 |    0.703 |                0.002 |                     0.002 |
|        0.9  |            0.038 |        0.099 |                1     |    0.18  |                0     |                     0     |
|        0.95 |            0     |        0     |                0     |    0     |                0     |                     0     |

![sweep](threshold_sweep.png)

## 3. Live-style test on continuous audio

The 15 one-minute MIVIA test recordings (traffic with crashes and tire skids) are scanned like a live microphone: a 4.0 s window every 0.5 s, SOS when 2 of the last 3 windows exceed the threshold. Tire skids should **not** trigger SOS.

|   threshold |   crash_events |   crash_detected |   crash_detection_rate |   median_delay_s |   tire_events |   tire_triggered_sos |   false_alarms |   false_alarms_per_hour |   hours |
|------------:|---------------:|-----------------:|-----------------------:|-----------------:|--------------:|---------------------:|---------------:|------------------------:|--------:|
|        0.55 |             50 |               50 |                      1 |            1.112 |            50 |                    4 |              0 |                       0 |    0.26 |

`median_delay_s`: time from the start of a crash to the SOS decision.

## 4. Mendeley false-alarm test

19339 one-second clips (5.4 h) of mostly music, speech and film sound, never used in training. 'normal' clips should not trigger; 'danger' clips are mostly not screams either (see the dataset analysis), so a low rate there is expected too.

| Mendeley class   |   clips |   SOS triggered @ 0.55 |   predicted scream |   predicted crash |
|:-----------------|--------:|-----------------------:|-------------------:|------------------:|
| danger_child     |    6488 |                 0.1557 |             0.235  |            0.0037 |
| danger_women     |    6427 |                 0.2107 |             0.2886 |            0.0607 |
| normal           |    6424 |                 0.0313 |             0.03   |            0.0509 |

At the recommended threshold, 201 of 6424 'normal' clips trigger SOS (each clip is scored alone, without the live consecutive-window rule).

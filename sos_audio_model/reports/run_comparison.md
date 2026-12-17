# Run comparison (threshold chosen on validation, results on test and Mendeley)

| model         |   threshold (from val) |   val macro F1 |   test macro F1 |   test SOS recall |   test SOS F1 |   test false trigger |   Mendeley normal false trigger |
|:--------------|-----------------------:|---------------:|----------------:|------------------:|--------------:|---------------------:|--------------------------------:|
| seed_tuned_42 |                   0.55 |          0.954 |           0.949 |             0.955 |         0.877 |                0.043 |                           0.023 |
| seed_tuned_1  |                   0.5  |          0.949 |           0.954 |             0.951 |         0.887 |                0.037 |                           0.129 |
| seed_tuned_2  |                   0.6  |          0.956 |           0.962 |             0.919 |         0.911 |                0.019 |                           0.066 |
| seed_tuned_3  |                   0.6  |          0.952 |           0.971 |             0.955 |         0.928 |                0.02  |                           0.019 |
| ensemble      |                   0.55 |          0.953 |           0.963 |             0.942 |         0.911 |                0.024 |                           0.031 |
import time



import csv

import numpy as np

from datetime import datetime

import threading

# IMPORTANT: import your unchanged face analyzer

from multi import DriverMonitor   # <-- your file name confirmed

# ----------- CONFIG -------------

SAMPLE_INTERVAL = 1        # read emotions every 1 second

WINDOW_SECONDS = 10        # aggregate window = 10 seconds

CSV_FILE = "video_stress_10sec.csv"

# ----------- STRESS FORMULA ------------

def compute_stress(avg):

    """

    Cognitive stress formula (temporal emotion model):

    Higher angry/sad/neutral increase stress,

    Happy reduces stress.

    """

    stress = (

        avg["angry"]   * 1.0 +

        avg["sad"]     * 0.7 +

        avg["neutral"] * 0.4

    ) - (avg["happy"] * 0.9)

    # Clamp between 0–100

    return round(max(0, min(100, stress)), 2)

# ----------- CSV INIT ------------

with open(CSV_FILE, "w", newline="") as f:

    writer = csv.writer(f)

    writer.writerow([

        "timestamp",

        "avg_happy",

        "avg_sad",

        "avg_angry",

        "avg_neutral",

        "stress"

    ])

# ----------- LOGGER THREAD --------

def stress_logger(monitor):

    buffer = []

    window_start = time.time()

    print("\n✅ Stress Logger Started (10-second window)")

    print("📊 Reading emotions every second...\n")

    while True:

        time.sleep(SAMPLE_INTERVAL)

        # Read from live metrics displayed by your face analyzer

        emotions = {"happy":0, "sad":0, "angry":0, "neutral":0}

        for label, val in monitor.metrics:

            key = label.lower()

            if key in emotions:

                emotions[key] = float(val.replace("%",""))

        # Skip empty reads (camera not detecting yet)

        if sum(emotions.values()) == 0:

            continue

        buffer.append(emotions)

        # After 10 seconds, compute avg + stress

        if time.time() - window_start >= WINDOW_SECONDS:

            avg = {}

            for k in emotions:

                avg[k] = round(np.mean([x[k] for x in buffer]), 2)

            stress = compute_stress(avg)

            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # Save to CSV

            with open(CSV_FILE, "a", newline="") as f:

                writer = csv.writer(f)

                writer.writerow([

                    ts,

                    avg["happy"],

                    avg["sad"],

                    avg["angry"],

                    avg["neutral"],

                    stress

                ])

            # Print summary

            print("⏱️ 10-SECOND STRESS REPORT")

            print("---------------------------")

            print("Happy   :", avg["happy"], "%")

            print("Sad     :", avg["sad"], "%")

            print("Angry   :", avg["angry"], "%")

            print("Neutral :", avg["neutral"], "%")

            print("STRESS  :", stress)

            print("===========================\n")

            # Reset window

            buffer.clear()

            window_start = time.time()

# ----------- MAIN ----------------

if __name__ == "__main__":

    monitor = DriverMonitor()

    # Start stress logger in background

    logger = threading.Thread(target=stress_logger, args=(monitor,), daemon=True)

    logger.start()

    # Run your unchanged face analyzer

    monitor.start_monitoring()


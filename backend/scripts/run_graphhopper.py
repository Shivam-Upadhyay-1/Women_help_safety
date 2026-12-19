"""Start the local GraphHopper server (imports the city graph on first run).

Usage (from anywhere):  python backend/scripts/run_graphhopper.py
Set GRAPHHOPPER_JAR to the jar path if it is not in E:/tools/downloads.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
JAR = os.getenv("GRAPHHOPPER_JAR", "E:/tools/downloads/graphhopper-web-11.1.jar")
HEAP = os.getenv("GRAPHHOPPER_HEAP", "1536m")   # Bengaluru + Haryana; 1g was enough for Bengaluru alone

if not Path(JAR).exists():
    sys.exit(f"GraphHopper jar not found at {JAR}. Set GRAPHHOPPER_JAR.")
sys.exit(subprocess.call(["java", f"-Xmx{HEAP}", "-Xms256m", "-jar", JAR, "server", "graphhopper/config.yml"], cwd=ROOT))

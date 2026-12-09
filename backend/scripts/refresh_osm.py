"""Weekly OSM refresh (task 1.4).

1. Download the state extract to a temporary file.
2. Cut out the launch city.
3. Load it into the database (load_osm.py checks it and swaps only if it passes).
4. Build a new GraphHopper graph in data/gh-graph-next. Restart GraphHopper
   with  python scripts/run_graphhopper.py --next  to switch to it.

Any failure leaves the live data and graph untouched.

Schedule weekly on Windows (run once, as the user who runs Haven):
  schtasks /Create /SC WEEKLY /D SUN /ST 03:00 /TN "Haven OSM refresh" ^
    /TR "E:\\Projects\\hassan_hackathon\\backend\\.venv\\Scripts\\python.exe E:\\Projects\\hassan_hackathon\\backend\\scripts\\refresh_osm.py"
Or with cron:  0 3 * * 0  .../python backend/scripts/refresh_osm.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parents[1]))
from scripts.clip_city import main as clip  # noqa: E402
from scripts.load_osm import load  # noqa: E402
from app.settings import DATABASE_URL  # noqa: E402

SOURCE = os.getenv("OSM_SOURCE_URL", "https://download.openstreetmap.fr/extracts/asia/india/karnataka-latest.osm.pbf")
CITY_FILE = ROOT / "data" / "osm" / "bengaluru.osm.pbf"


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="haven-osm-"))
    try:
        src = work / "source.osm.pbf"
        print("downloading", SOURCE)
        with httpx.stream("GET", SOURCE, follow_redirects=True, timeout=600) as r:
            r.raise_for_status()
            with open(src, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        city = work / "city.osm.pbf"
        clip(str(src), str(city))
        load(str(city), DATABASE_URL)            # exits without swapping if checks fail
        shutil.copy2(city, CITY_FILE)
        jar = os.getenv("GRAPHHOPPER_JAR", "E:/tools/downloads/graphhopper-web-11.1.jar")
        next_dir = ROOT / "data" / "gh-graph-next"
        shutil.rmtree(next_dir, ignore_errors=True)
        cfg = (ROOT / "graphhopper" / "config.yml").read_text(encoding="utf-8").replace(
            "graph.location: data/gh-graph", "graph.location: data/gh-graph-next")
        cfg_path = work / "config-next.yml"
        cfg_path.write_text(cfg, encoding="utf-8")
        rc = subprocess.call(["java", "-Xmx1g", "-jar", jar, "import", str(cfg_path)], cwd=ROOT)
        if rc != 0:
            shutil.rmtree(next_dir, ignore_errors=True)
            sys.exit("GraphHopper import failed; live graph kept.")
        print("Done. Restart GraphHopper with --next to use the new graph.")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()

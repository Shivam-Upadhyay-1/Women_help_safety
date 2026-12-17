"""Cut the launch city out of a larger OSM extract (Phase 1.2).

Keeps roads and paths (for GraphHopper and the walking network) and the
places the safety score needs (police, hospitals, shops, parks, stations,
street lamps ...). Buildings and other detail are dropped to keep the file
small. Relations (multipolygons) are not kept: parks mapped as relations
are lost; parks mapped as closed ways are kept.

Usage:
    python clip_city.py <source.osm.pbf> <out.osm.pbf> [area key]
The bounding box comes from config/map_settings.json -> areas[key].bbox (default: city.bbox).
"""
import sys
import time
from pathlib import Path

import osmium

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.settings import SETTINGS  # noqa: E402

WAY_KEYS = ("highway", "amenity", "shop", "leisure", "public_transport", "railway", "landuse", "tourism", "emergency")
NODE_KEYS = WAY_KEYS + ("entrance",)
LANDUSE_KEEP = {"recreation_ground", "village_green", "grass", "retail", "religious"}


def relevant(tags, keys):
    for k in keys:
        v = tags.get(k)
        if v is None:
            continue
        if k == "landuse" and v not in LANDUSE_KEEP:
            continue
        return True
    return False


def main(src: str, dst: str, bbox: list[float] | None = None) -> None:
    west, south, east, north = bbox or SETTINGS["city"]["bbox"]
    t0 = time.time()

    inside = osmium.IdTracker()
    n_inside = 0
    for n in osmium.FileProcessor(src, osmium.osm.NODE):
        loc = n.location
        if loc.valid() and south <= loc.lat <= north and west <= loc.lon <= east:
            inside.add_node(n.id)
            n_inside += 1
    print(f"pass 1: {n_inside:,} nodes inside the box ({time.time() - t0:.0f}s)")

    keep = osmium.IdTracker()
    n_ways = 0
    for w in osmium.FileProcessor(src, osmium.osm.WAY):
        if relevant(w.tags, WAY_KEYS) and inside.contains_any_references(w):
            keep.add_way(w.id)
            keep.add_references(w)
            n_ways += 1
    print(f"pass 2: {n_ways:,} ways kept ({time.time() - t0:.0f}s)")

    needed_nodes = keep.node_ids()
    kept_ways = keep.way_ids()
    inside_nodes = inside.node_ids()
    n_nodes = 0
    Path(dst).unlink(missing_ok=True)
    with osmium.SimpleWriter(dst) as writer:
        for o in osmium.FileProcessor(src, osmium.osm.NODE | osmium.osm.WAY):
            if o.is_node():
                if needed_nodes.get(o.id) or (inside_nodes.get(o.id) and relevant(o.tags, NODE_KEYS)):
                    writer.add_node(o)
                    n_nodes += 1
            elif o.is_way() and kept_ways.get(o.id):
                writer.add_way(o)
    print(f"pass 3: wrote {n_nodes:,} nodes and {n_ways:,} ways to {dst} ({time.time() - t0:.0f}s)")


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    box = None
    if len(sys.argv) == 4:
        box = next(a["bbox"] for a in SETTINGS["areas"] if a["key"] == sys.argv[3])
    main(sys.argv[1], sys.argv[2], box)

"""Merge the clipped area files into one file for the database load and the route engine.

Usage:  python backend/scripts/merge_osm.py <out.osm.pbf> <area1.osm.pbf> <area2.osm.pbf> ...
All nodes are written first, then all ways (what both loaders expect). The areas do not overlap, so no
object appears twice; if one ever does, the first copy is kept.
"""
import sys
import time
from pathlib import Path

import osmium


def merge(out: str, sources: list[str]) -> None:
    t0 = time.time()
    Path(out).unlink(missing_ok=True)
    seen_nodes, seen_ways = osmium.index.IdSet(), osmium.index.IdSet()
    n = w = 0
    with osmium.SimpleWriter(out) as writer:
        for kind in (osmium.osm.NODE, osmium.osm.WAY):
            for src in sources:
                for o in osmium.FileProcessor(src, kind):
                    if o.is_node():
                        if not seen_nodes.get(o.id):
                            seen_nodes.set(o.id)
                            writer.add_node(o)
                            n += 1
                    elif not seen_ways.get(o.id):
                        seen_ways.set(o.id)
                        writer.add_way(o)
                        w += 1
    print(f"merged {len(sources)} files: {n:,} nodes, {w:,} ways -> {out} ({time.time() - t0:.0f}s)")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    merge(sys.argv[1], sys.argv[2:])

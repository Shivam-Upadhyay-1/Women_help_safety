"""Fill the local map cache (data/tile-cache) for the whole city once.

The map then loads from this machine instead of waiting on the public tile server.
Safe to re-run: tiles already in the cache are skipped. Run it again after the weekly
tile-set change (the API logs nothing special; new tiles simply fill in on first view).

Usage:  python backend/scripts/cache_tiles.py
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import tiles  # noqa: E402

# Latin, punctuation, and Kannada (street names in Bengaluru are often in both).
GLYPH_RANGES = ["0-255", "256-511", "3072-3327", "8192-8447"]


async def main() -> None:
    t0 = time.time()
    st = await tiles.style()
    version, _ = await tiles.tileset()
    fonts = set()
    for layer in st["layers"]:
        f = layer.get("layout", {}).get("text-font")
        if isinstance(f, list) and all(isinstance(x, str) for x in f):
            fonts.add(",".join(f))
    for name in ("ofm.json", "ofm.png", "ofm@2x.json", "ofm@2x.png"):
        await tiles.sprite(name)
    for fs in sorted(fonts):
        for rng in GLYPH_RANGES:
            try:
                await tiles.font(fs, rng)
            except Exception as e:  # a missing range is fine
                print(f"font {fs} {rng}: {e.__class__.__name__}")
    todo = list(tiles.tiles_for_city())
    print(f"tile set {version}: {len(todo)} tiles for the city area, {len(fonts)} font stacks")
    sem = asyncio.Semaphore(4)
    done = failed = 0

    async def one(z, x, y):
        nonlocal done, failed
        async with sem:
            for attempt in range(3):
                try:
                    await tiles.tile(version, z, x, y)
                    break
                except Exception:
                    if attempt == 2:
                        failed += 1
                    await asyncio.sleep(1 + attempt)
            done += 1
            if done % 100 == 0:
                print(f"  {done}/{len(todo)}")

    await asyncio.gather(*(one(*t) for t in todo))
    await tiles.close()
    print(f"done in {time.time() - t0:.0f} s; {failed} tiles failed (they will load on first view)")


if __name__ == "__main__":
    asyncio.run(main())

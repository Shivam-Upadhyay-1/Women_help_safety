"""Speed changes: map tiles served from the local cache, and the fast local part of search."""
import pytest
from fastapi.testclient import TestClient

from app import db, tiles
from app.main import app


@pytest.fixture
def client(conn, db_url):
    db.close_pool()
    db.init_pool(db_url)
    with TestClient(app) as c:
        yield c
    db.close_pool()


def test_only_city_tiles_are_served():
    # Bengaluru at zoom 14 is inside; a tile over London is not, so the cache is not an open proxy.
    inside = next(t for t in tiles.tiles_for_city() if t[0] == 14)
    assert tiles.tile_in_area(*inside)
    assert not tiles.tile_in_area(14, 8186, 5448)          # London
    assert not tiles.tile_in_area(15, 0, 0)                 # above the tile set's last zoom
    assert not tiles.tile_in_area(3, 9, 0)                  # x out of range for zoom 3
    assert tiles.tile_in_area(0, 0, 0)                      # the world tile is needed to start


def test_tile_endpoints_reject_bad_input(client):
    assert client.get("/v1/tiles/t/v1/14/8186/5448.pbf").status_code == 404
    assert client.get("/v1/tiles/fonts/..%2F..%2Fsecret/0-255.pbf").status_code == 404
    assert client.get("/v1/tiles/fonts/Noto Sans Regular/abc.pbf").status_code == 404
    assert client.get("/v1/tiles/sprite/other.json").status_code == 404


def test_local_search_finds_places_and_streets_without_the_outside_service(conn, client, monkeypatch):
    from app.services import misc

    def no_remote(*a, **k):
        raise AssertionError("local search must not call the outside service")
    monkeypatch.setattr(misc, "search_remote", no_remote)
    has_streets = conn.execute("SELECT count(*) AS n FROM osm.osm_streets").fetchone()["n"]
    if not has_streets:
        pytest.skip("test database has no street names loaded")
    name = conn.execute("SELECT name FROM osm.osm_streets ORDER BY name LIMIT 1").fetchone()["name"]
    r = client.get("/v1/search", params={"q": name[:12], "part": "local"})
    assert r.status_code == 200
    results = r.json()["results"]
    assert any(x["kind"] == "street" and x["detail"].startswith("street · ") for x in results)


def test_search_part_must_be_known(client):
    assert client.get("/v1/search", params={"q": "park", "part": "everything"}).status_code == 422

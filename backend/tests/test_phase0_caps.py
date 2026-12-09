"""Phase 0 DONE WHEN: a test proves that call number "cap + 1" is refused."""
import copy
from contextlib import contextmanager

import pytest

from app.providers.base import ProviderError
from app.providers.graphhopper import GraphHopperProvider
from app.settings import SETTINGS
from app.usage import CapReached, take, today


def small_cap(kind: str, cap: int) -> dict:
    s = copy.deepcopy(SETTINGS)
    s["external_caps"][kind] = cap
    return s


def test_call_cap_plus_one_is_refused(conn):
    s = small_cap("route_requests", 3)
    assert [take(conn, "route_requests", s) for _ in range(3)] == [1, 2, 3]
    with pytest.raises(CapReached):
        take(conn, "route_requests", s)
    assert today(conn, s)["route_requests"] == 3       # the refused call was not counted


def test_provider_refuses_before_sending(conn):
    """At the cap the provider raises CapReached without contacting the route engine."""
    s = small_cap("route_requests", 1)

    @contextmanager
    def factory():
        yield conn

    # An address where nothing listens: if the provider tried to send, it would raise ProviderError.
    p = GraphHopperProvider(base_url="http://127.0.0.1:9", conn_factory=factory, settings=s)
    with pytest.raises(ProviderError):
        p.get_routes((77.6, 12.97), (77.61, 12.96), "walk")   # call 1: allowed, engine unreachable
    with pytest.raises(CapReached):
        p.get_routes((77.6, 12.97), (77.61, 12.96), "walk")   # call 2 = cap + 1: refused first


def test_every_cap_comes_from_settings():
    for kind in ("drive", "walk", "two_wheeler", "shop_hours", "geocode", "route_requests"):
        assert kind in {**SETTINGS["daily_caps"], **SETTINGS["external_caps"]}

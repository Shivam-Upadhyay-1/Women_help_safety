from datetime import datetime

from app.geo import CITY_TZ, haversine, is_night, sample_points, sun_times
from app.opening_hours import is_open


def test_sample_every_200m():
    line = [(77.60, 12.97), (77.60, 12.98)]          # about 1.11 km north
    pts = sample_points(line, 200)
    assert len(pts) == 7                              # 0,200,...,1000 + end
    gaps = [haversine(a, b) for a, b in zip(pts, pts[1:-1])]
    assert all(abs(g - 200) < 1 for g in gaps)


def test_real_sunset_not_fixed_hours():
    sunrise, sunset = sun_times(datetime(2026, 12, 9, 12, 0, tzinfo=CITY_TZ))
    assert 6 <= sunrise.hour <= 7 and 17 <= sunset.hour <= 18
    assert is_night(datetime(2026, 12, 9, 22, 0, tzinfo=CITY_TZ))
    assert not is_night(datetime(2026, 12, 9, 12, 0, tzinfo=CITY_TZ))
    assert is_night(sunset.replace(minute=sunset.minute) if sunset.minute == 59 else sunset)


def test_opening_hours():
    wed_10pm = datetime(2026, 12, 9, 22, 0)       # a Wednesday
    sun_noon = datetime(2026, 12, 13, 12, 0)
    assert is_open("24/7", wed_10pm) is True
    assert is_open("Mo-Sa 09:00-21:00; Su off", wed_10pm) is False
    assert is_open("Mo-Sa 09:00-21:00; Su off", sun_noon) is False
    assert is_open("Mo-Su 10:00-23:00", wed_10pm) is True
    assert is_open("18:00-02:00", datetime(2026, 12, 10, 1, 0)) is True
    assert is_open("Mo-Fr 09:00-13:00,14:00-18:00", datetime(2026, 12, 9, 13, 30)) is False
    assert is_open("sunrise-sunset", wed_10pm) is None   # unreadable -> caller uses usual hours

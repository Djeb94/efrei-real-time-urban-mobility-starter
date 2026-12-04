import pytest

from data_pipeline import extract
from starter.api.dott_api import GBFSError
from starter.api.weather_api import WeatherAPIError


def flaky(failures, error, result="ok"):
    """Crée une fonction qui échoue `failures` fois avant de réussir."""
    calls = {"count": 0}

    def func():
        calls["count"] += 1
        if calls["count"] <= failures:
            raise error("indisponible")
        return result

    return func, calls


def test_with_retry_succeeds_after_failures():
    func, calls = flaky(2, GBFSError)
    waits = []
    assert extract.with_retry(func, attempts=3, delay=1, sleep=waits.append) == "ok"
    assert calls["count"] == 3
    assert waits == [1, 2]


def test_with_retry_raises_after_last_attempt():
    func, calls = flaky(5, WeatherAPIError)
    with pytest.raises(WeatherAPIError):
        extract.with_retry(func, attempts=2, sleep=lambda _: None)
    assert calls["count"] == 2


def test_with_retry_does_not_catch_other_errors():
    func, calls = flaky(1, KeyError)
    with pytest.raises(KeyError):
        extract.with_retry(func, sleep=lambda _: None)
    assert calls["count"] == 1


def test_with_retry_rejects_zero_attempts():
    with pytest.raises(ValueError):
        extract.with_retry(lambda: "ok", attempts=0)


def test_extract_vehicles(monkeypatch):
    monkeypatch.setattr(extract, "get_vehicles", lambda: [{"bike_id": "a"}])
    assert extract.extract_vehicles() == [{"bike_id": "a"}]


def test_extract_weather_passes_coordinates(monkeypatch):
    received = {}

    def fake_weather(latitude, longitude):
        received.update(latitude=latitude, longitude=longitude)
        return {"current": {}}

    monkeypatch.setattr(extract, "get_current_weather", fake_weather)
    assert extract.extract_weather(48.8, 2.3) == {"current": {}}
    assert received == {"latitude": 48.8, "longitude": 2.3}

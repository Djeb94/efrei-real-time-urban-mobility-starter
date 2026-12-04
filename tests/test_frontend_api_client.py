from datetime import datetime, timezone

import pytest
import requests

from frontend import api_client as api


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload, self.status_code = payload, status_code

    def json(self):
        return self.payload


@pytest.fixture
def calls(monkeypatch):
    """Intercepte requests.get et renvoie la réponse préparée dans calls['response']."""
    record = {"response": FakeResponse({})}

    def fake_get(url, params=None, timeout=None):
        record.update(url=url, params=params, timeout=timeout)
        return record["response"]

    monkeypatch.setattr(api.requests, "get", fake_get)
    monkeypatch.setenv("API_URL", "http://api:8000/")
    return record


def test_api_url_default(monkeypatch):
    monkeypatch.delenv("API_URL", raising=False)
    assert api.api_url() == "http://localhost:8000"


def test_get_json_drops_none_params(calls):
    calls["response"] = FakeResponse({"ok": True})
    assert api.get_json("/api/x", {"a": 1, "b": None}) == {"ok": True}
    assert calls["url"] == "http://api:8000/api/x"
    assert calls["params"] == {"a": 1}
    assert calls["timeout"] == api.TIMEOUT


def test_get_json_http_error(calls):
    calls["response"] = FakeResponse({"detail": "x"}, status_code=503)
    with pytest.raises(api.ApiError) as error:
        api.get_json("/api/kpis")
    assert error.value.status == 503


def test_get_json_network_error(monkeypatch):
    def down(*_args, **_kwargs):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(api.requests, "get", down)
    with pytest.raises(api.ApiError) as error:
        api.get_json("/api/kpis")
    assert error.value.status is None


def test_to_frame_parses_dates():
    df = api.to_frame([{"snapshot_ts": "2026-12-04T09:00:00Z", "v": 1}], ("snapshot_ts", "absent"))
    assert df["snapshot_ts"].iloc[0] == datetime(2026, 12, 4, 9, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "args, expected",
    [
        (((0, 100), (0, 100), "Tous", "Tous", False),
         {"battery_min": None, "battery_max": None, "range_min": None, "range_max": None,
          "available": None, "vehicle_type": None}),
        (((10, 50), (5, 60), "Disponibles", "dott_bicycle", True),
         {"battery_min": 10, "battery_max": 50, "range_min": 5, "range_max": 60,
          "available": True, "vehicle_type": "dott_bicycle", "battery_level": "critique"}),
        (((0, 100), (0, 100), "Indisponibles", "Tous", False),
         {"battery_min": None, "battery_max": None, "range_min": None, "range_max": None,
          "available": False, "vehicle_type": None}),
    ],
)
def test_vehicle_params(args, expected):
    assert api.vehicle_params(*args, range_slider_max=100) == expected


def test_fetch_functions(calls):
    calls["response"] = FakeResponse({"total": 3})
    assert api.fetch_kpis() == {"total": 3}

    calls["response"] = FakeResponse({"count": 1, "items": [{"bike_id": "a", "last_reported": None,
                                                             "snapshot_ts": "2026-12-04T09:00:00Z"}]})
    assert api.fetch_vehicles({"battery_max": 20})["bike_id"].tolist() == ["a"]
    assert calls["params"] == {"battery_max": 20}

    calls["response"] = FakeResponse({"vehicle": {"bike_id": "a/b"}, "history": []})
    detail = api.fetch_vehicle_detail("a/b", hours=6)
    assert calls["url"].endswith("/api/vehicles/a%2Fb")
    assert detail["history"].empty

    calls["response"] = FakeResponse([{"snapshot_ts": "2026-12-04T09:00:00Z", "critical": 4}])
    start, end = datetime(2026, 12, 4, tzinfo=timezone.utc), datetime(2026, 12, 5, tzinfo=timezone.utc)
    assert api.fetch_timeseries(start, end)["critical"].tolist() == [4]
    assert calls["params"]["start"] == "2026-12-04T00:00:00+00:00"

    calls["response"] = FakeResponse([{"observed_at": "2026-12-04T09:00:00Z", "temperature_c": 6}])
    assert api.fetch_weather(5)["temperature_c"].tolist() == [6]

    calls["response"] = FakeResponse(["dott_bicycle"])
    assert api.fetch_vehicle_types() == ["dott_bicycle"]


def test_fetch_latest_ingestion(calls):
    calls["response"] = FakeResponse({"status": "success"})
    assert api.fetch_latest_ingestion() == {"status": "success"}
    calls["response"] = FakeResponse({"detail": "none"}, status_code=404)
    assert api.fetch_latest_ingestion() is None
    calls["response"] = FakeResponse({"detail": "down"}, status_code=503)
    with pytest.raises(api.ApiError):
        api.fetch_latest_ingestion()

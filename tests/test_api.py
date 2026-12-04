from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.repository import DatabaseUnavailable

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
VEHICLE = {
    "bike_id": "a", "vehicle_type_id": "dott_bicycle", "lat": 48.85, "lon": 2.35,
    "battery_pct": 15.0, "battery_level": "critique", "range_km": 10.5,
    "is_disabled": False, "is_reserved": False, "is_available": True,
    "last_reported": NOW, "snapshot_ts": NOW,
}
FLEET_POINT = {
    "snapshot_ts": NOW, "total": 10, "available": 9, "disabled": 0, "reserved": 1,
    "critical": 2, "low": 3, "correct": 5, "unknown": 0, "avg_battery": 50.0, "avg_range_km": 35.0,
}
RUN = {
    "run_id": 3, "snapshot_ts": NOW, "finished_at": NOW, "status": "success", "vehicles_raw": 10,
    "vehicles_loaded": 10, "postgres_ok": True, "cassandra_ok": True, "error_message": None,
}


class FakeRepository:
    """Doublure du repository : renvoie des données fixes et enregistre les appels."""

    def __init__(self, postgres=True, cassandra=True):
        self.postgres, self.cassandra = postgres, cassandra
        self.calls = {}

    def postgres_ok(self):
        return self.postgres

    def cassandra_ok(self):
        return self.cassandra

    def kpis(self):
        return {"total": 10, "available": 9, "avg_battery": 50.0, "critical": 2, "disabled": 0,
                "reserved": 1, "avg_range_km": 35.0, "median_data_age_min": 8.5,
                "snapshot_ts": NOW, "last_ingestion_at": NOW}

    def vehicles(self, filters):
        self.calls["vehicles"] = filters
        return [VEHICLE]

    def vehicle(self, bike_id):
        return VEHICLE if bike_id == "a" else None

    def vehicle_history(self, bike_id, start, end):
        self.calls["history"] = (bike_id, start, end)
        return [{"snapshot_ts": NOW, "lat": 48.85, "lon": 2.35, "battery_pct": 15.0,
                 "battery_level": "critique", "range_km": 10.5, "is_available": True}]

    def timeseries(self, start, end):
        self.calls["timeseries"] = (start, end)
        return [FLEET_POINT]

    def weather(self, limit):
        self.calls["weather"] = limit
        return [{"observed_at": NOW, "temperature_c": 6.1, "humidity_pct": 93.0,
                 "precipitation_mm": 0.0, "wind_speed_kmh": 2.8}]

    def latest_ingestion(self):
        return RUN if self.postgres else None

    def vehicle_types(self):
        return ["dott_bicycle"]


@pytest.fixture
def repo():
    return FakeRepository()


@pytest.fixture
def client(repo):
    main.app.dependency_overrides[main.get_repository] = lambda: repo
    yield TestClient(main.app, raise_server_exceptions=False)
    main.app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "postgres, cassandra, code, status",
    [(True, True, 200, "ok"), (True, False, 200, "degraded"), (False, True, 503, "down")],
)
def test_health(client, repo, postgres, cassandra, code, status):
    repo.postgres, repo.cassandra = postgres, cassandra
    response = client.get("/api/health")
    assert response.status_code == code
    assert response.json() == {"status": status, "postgres": postgres, "cassandra": cassandra}


def test_live_does_not_query_databases(client, repo):
    repo.postgres = repo.cassandra = False
    response = client.get("/api/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_kpis(client):
    body = client.get("/api/kpis").json()
    assert body["total"] == 10
    assert body["critical"] == 2
    assert body["median_data_age_min"] == 8.5


def test_vehicles_without_filters(client, repo):
    body = client.get("/api/vehicles").json()
    assert body["count"] == 1
    assert body["items"][0]["bike_id"] == "a"
    assert repo.calls["vehicles"].battery_max is None
    assert repo.calls["vehicles"].limit == 10000


def test_vehicles_with_filters(client, repo):
    response = client.get(
        "/api/vehicles",
        params={"battery_max": 20, "range_min": 5, "available": "true", "vehicle_type": "dott_bicycle",
                "battery_level": "critique", "limit": 50},
    )
    assert response.status_code == 200
    filters = repo.calls["vehicles"]
    assert (filters.battery_max, filters.range_min, filters.available) == (20, 5, True)
    assert (filters.vehicle_type, filters.battery_level, filters.limit) == ("dott_bicycle", "critique", 50)


@pytest.mark.parametrize(
    "params", [{"battery_max": 101}, {"battery_min": -1}, {"range_min": -2}, {"battery_level": "vide"}, {"limit": 0}],
)
def test_vehicles_rejects_invalid_filters(client, params):
    assert client.get("/api/vehicles", params=params).status_code == 422


def test_vehicle_detail(client, repo):
    body = client.get("/api/vehicles/a", params={"hours": 6}).json()
    assert body["vehicle"]["bike_id"] == "a"
    assert len(body["history"]) == 1
    bike_id, start, end = repo.calls["history"]
    assert (bike_id, end - start) == ("a", timedelta(hours=6))


def test_vehicle_detail_unknown(client):
    assert client.get("/api/vehicles/zzz").status_code == 404


def test_vehicle_detail_without_cassandra(client, repo):
    def history_down(*_args):
        raise DatabaseUnavailable("Cassandra indisponible")

    repo.vehicle_history = history_down
    response = client.get("/api/vehicles/a")
    assert response.status_code == 200
    assert response.json()["history"] == []


def test_timeseries_default_period(client, repo):
    response = client.get("/api/timeseries")
    assert response.status_code == 200
    assert response.json()[0]["critical"] == 2
    start, end = repo.calls["timeseries"]
    assert end - start == timedelta(hours=24)


def test_timeseries_explicit_period(client, repo):
    client.get("/api/timeseries", params={"start": "2026-12-01T00:00:00Z", "end": "2026-12-02T00:00:00Z"})
    start, end = repo.calls["timeseries"]
    assert start == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 2, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "params",
    [{"start": "2026-12-02T00:00:00Z", "end": "2026-12-01T00:00:00Z"},
     {"start": "2026-11-01T00:00:00Z", "end": "2026-12-01T00:00:00Z"}],
)
def test_timeseries_invalid_period(client, params):
    assert client.get("/api/timeseries", params=params).status_code == 422


def test_weather(client, repo):
    body = client.get("/api/weather", params={"limit": 5}).json()
    assert body[0]["temperature_c"] == 6.1
    assert repo.calls["weather"] == 5


def test_latest_ingestion(client):
    assert client.get("/api/ingestions/latest").json()["status"] == "success"


def test_latest_ingestion_none(client, repo):
    repo.latest_ingestion = lambda: None
    assert client.get("/api/ingestions/latest").status_code == 404


def test_vehicle_types(client):
    assert client.get("/api/vehicle-types").json() == ["dott_bicycle"]


def test_database_unavailable_returns_503(client, repo):
    def down():
        raise DatabaseUnavailable("PostgreSQL indisponible : secret details")

    repo.kpis = down
    response = client.get("/api/kpis")
    assert response.status_code == 503
    assert "secret" not in response.text


def test_metrics_endpoint(client):
    client.get("/api/kpis")
    client.get("/route/inconnue")
    response = client.get("/metrics")
    assert response.status_code == 200
    text = response.text
    assert 'http_requests_total{method="GET",path="/api/kpis",status="200"}' in text
    assert 'path="unmatched",status="404"' in text
    assert 'mobility_database_up{database="postgres"} 1.0' in text
    assert "mobility_last_ingestion_vehicles 10.0" in text


def test_unexpected_error_is_counted_as_500(client, repo):
    def crash():
        raise RuntimeError("bug")

    repo.vehicle_types = crash
    assert client.get("/api/vehicle-types").status_code == 500
    assert 'path="/api/vehicle-types",status="500"' in client.get("/metrics").text


def test_openapi_documents_endpoints(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in ["/api/health", "/api/kpis", "/api/vehicles", "/api/vehicles/{bike_id}",
                 "/api/timeseries", "/api/weather", "/api/ingestions/latest", "/api/vehicle-types"]:
        assert path in paths


def test_lifespan_opens_and_closes_repository(monkeypatch):
    events = []

    class TrackingRepository(FakeRepository):
        def __init__(self, settings):
            super().__init__()

        def open(self):
            events.append("open")

        def close(self):
            events.append("close")

    monkeypatch.setattr(main, "Repository", TrackingRepository)
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    with TestClient(main.app) as client:
        assert client.get("/api/vehicle-types").status_code == 200
    assert events == ["open", "close"]

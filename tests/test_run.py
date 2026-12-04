from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from data_pipeline import run
from starter.api.dott_api import GBFSError
from starter.api.weather_api import WeatherAPIError

SNAPSHOT = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
VALID_BIKE = {
    "bike_id": "a", "vehicle_type_id": "dott_bicycle", "lat": 48.85, "lon": 2.35,
    "current_fuel_percent": 0.5, "current_range_meters": 30000,
    "is_disabled": False, "is_reserved": False, "last_reported": 1796375538,
}
WEATHER_PAYLOAD = {"utc_offset_seconds": 3600, "current": {"time": "2026-12-04T10:00", "temperature_2m": 5}}


@pytest.fixture
def settings():
    return run.Settings.from_env({"POSTGRES_PASSWORD": "test-only"})


@pytest.fixture
def pipeline(monkeypatch):
    """Remplace les accès réseau et bases par des doublures enregistrant les appels."""
    calls = {"current": [], "history": [], "reports": []}
    monkeypatch.setattr(run.extract, "extract_vehicles", lambda: [VALID_BIKE, {"bike_id": None}])
    monkeypatch.setattr(run.extract, "extract_weather", lambda lat, lon: WEATHER_PAYLOAD)
    monkeypatch.setattr(run, "load_current", lambda *args: calls["current"].append(args))
    monkeypatch.setattr(run, "load_history", lambda *args: calls["history"].append(args))
    monkeypatch.setattr(run, "save_report", lambda s, report: calls["reports"].append(dict(report)))
    return calls


def fail(*_args):
    raise RuntimeError("base injoignable")


def test_settings_defaults(settings):
    assert settings.postgres["host"] == "localhost"
    assert settings.postgres["password"] == "test-only"
    assert settings.cassandra_hosts == ["localhost"]
    assert settings.cassandra_replication == 1
    assert settings.cassandra_consistency == "QUORUM"
    assert "test-only" not in repr(settings)


def test_settings_from_env_overrides():
    settings = run.Settings.from_env({
        "POSTGRES_HOST": "postgres", "POSTGRES_PORT": "5433",
        "CASSANDRA_HOSTS": "cassandra-0, cassandra-1,", "CASSANDRA_REPLICATION_FACTOR": "3",
        "CASSANDRA_CONSISTENCY": "ONE", "WEATHER_LATITUDE": "48.9",
    })
    assert settings.postgres["host"] == "postgres"
    assert settings.postgres["port"] == 5433
    assert settings.cassandra_hosts == ["cassandra-0", "cassandra-1"]
    assert settings.cassandra_replication == 3
    assert settings.cassandra_consistency == "ONE"
    assert settings.weather_latitude == 48.9


@pytest.mark.parametrize(
    "postgres_ok, cassandra_ok, expected",
    [(True, True, "success"), (True, False, "partial"), (False, True, "partial"), (False, False, "failed")],
)
def test_run_status(postgres_ok, cassandra_ok, expected):
    assert run.run_status({"postgres_ok": postgres_ok, "cassandra_ok": cassandra_ok}) == expected


def test_attempt_records_errors():
    report = {"error_message": None}
    assert run.attempt(report, "A", lambda: None) is True
    assert run.attempt(report, "B", fail) is False
    assert run.attempt(report, "C", fail) is False
    assert report["error_message"] == "B: base injoignable | C: base injoignable"


def test_run_once_success(settings, pipeline):
    report = run.run_once(settings)
    assert report["status"] == "success"
    assert report["vehicles_raw"] == 2
    assert report["vehicles_loaded"] == 1
    records, weather = pipeline["current"][0][1], pipeline["current"][0][2]
    assert records[0]["bike_id"] == "a"
    assert weather["temperature_c"] == 5.0
    stats = pipeline["history"][0][2]
    assert stats["total"] == 1
    assert pipeline["reports"][0]["status"] == "success"


def test_run_once_partial_when_cassandra_down(settings, pipeline, monkeypatch):
    monkeypatch.setattr(run, "load_history", fail)
    report = run.run_once(settings)
    assert report["status"] == "partial"
    assert report["postgres_ok"] is True
    assert report["cassandra_ok"] is False
    assert report["error_message"] == "Cassandra: base injoignable"


def test_run_once_continues_without_weather(settings, pipeline, monkeypatch):
    def weather_down(lat, lon):
        raise WeatherAPIError("timeout")

    monkeypatch.setattr(run.extract, "extract_weather", weather_down)
    report = run.run_once(settings)
    assert report["status"] == "success"
    assert pipeline["current"][0][2] is None


def test_run_once_failed_when_dott_down(settings, pipeline, monkeypatch):
    def dott_down():
        raise GBFSError("HTTP 503")

    monkeypatch.setattr(run.extract, "extract_vehicles", dott_down)
    report = run.run_once(settings)
    assert report["status"] == "failed"
    assert report["error_message"] == "Dott: HTTP 503"
    assert pipeline["current"] == []
    assert pipeline["history"] == []
    assert pipeline["reports"][0]["status"] == "failed"


def test_run_once_failed_when_no_valid_vehicle(settings, pipeline, monkeypatch):
    monkeypatch.setattr(run.extract, "extract_vehicles", lambda: [{"bike_id": "x", "lat": 0, "lon": 0}])
    report = run.run_once(settings)
    assert report["status"] == "failed"
    assert report["vehicles_raw"] == 1
    assert "aucun véhicule valide" in report["error_message"]
    assert pipeline["current"] == []


def test_load_current(settings, monkeypatch):
    conn = MagicMock()
    lp = MagicMock()
    lp.connect.return_value.__enter__.return_value = conn
    monkeypatch.setattr(run, "load_postgres", lp)

    run.load_current(settings, [{"bike_id": "a"}], {"observed_at": SNAPSHOT}, SNAPSHOT)
    lp.ensure_schema.assert_called_once_with(conn)
    lp.replace_vehicles.assert_called_once_with(conn, [{"bike_id": "a"}], SNAPSHOT)
    lp.upsert_weather.assert_called_once_with(conn, {"observed_at": SNAPSHOT})

    lp.reset_mock()
    run.load_current(settings, [{"bike_id": "a"}], None, SNAPSHOT)
    lp.upsert_weather.assert_not_called()


def test_save_report(settings, monkeypatch):
    conn = MagicMock()
    lp = MagicMock()
    lp.connect.return_value.__enter__.return_value = conn
    monkeypatch.setattr(run, "load_postgres", lp)
    run.save_report(settings, {"status": "success"})
    lp.record_run.assert_called_once_with(conn, {"status": "success"})


def test_load_history_always_closes_cluster(settings, monkeypatch):
    cluster, session = MagicMock(), MagicMock()
    lc = MagicMock()
    lc.connect.return_value = (cluster, session)
    lc.load_snapshot.side_effect = RuntimeError("Unavailable")
    monkeypatch.setattr(run, "load_cassandra", lc)

    with pytest.raises(RuntimeError):
        run.load_history(settings, [], {}, SNAPSHOT)
    lc.ensure_schema.assert_called_once_with(session, "mobility", "datacenter1", 1)
    lc.consistency_from_name.assert_called_once_with("QUORUM")
    cluster.shutdown.assert_called_once()


@pytest.mark.parametrize(
    "argv, status, expected_code, expected_runs",
    [([], "success", 0, 1), ([], "partial", 0, 1), ([], "failed", 1, 1),
     (["--interval", "5", "--max-runs", "3"], "success", 0, 3)],
)
def test_main(monkeypatch, argv, status, expected_code, expected_runs):
    runs, waits = [], []
    monkeypatch.setattr(run, "load_dotenv", lambda: None)
    monkeypatch.setattr(run, "run_once", lambda s: runs.append(s) or {"status": status})
    assert run.main(argv, sleep=waits.append) == expected_code
    assert len(runs) == expected_runs
    assert waits == [5] * (expected_runs - 1)

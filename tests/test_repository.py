from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock

import psycopg
import pytest
from cassandra import ConsistencyLevel
from cassandra.cluster import NoHostAvailable

from backend.app import repository as r
from common.db import DatabaseSettings

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def settings():
    return DatabaseSettings.from_env({"POSTGRES_PASSWORD": "test-only"})


def make_pool(rows=None, error=None):
    """Crée un faux pool psycopg dont le curseur renvoie `rows` ou lève `error`."""
    pool = MagicMock()
    cursor = pool.connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = rows or []
    if error:
        cursor.execute.side_effect = error
    return pool, cursor


def test_build_vehicle_query_without_filters():
    sql, params = r.build_vehicle_query(r.VehicleFilters())
    assert "WHERE" not in sql
    assert sql.endswith("ORDER BY battery_pct ASC NULLS LAST, bike_id LIMIT %(limit)s")
    assert params == {"limit": 10000}


def test_build_vehicle_query_with_all_filters():
    filters = r.VehicleFilters(10, 20, 1, 50, True, "dott_bicycle", "critique", 5)
    sql, params = r.build_vehicle_query(filters)
    assert sql.count(" AND ") == 6
    assert "battery_pct < %(battery_max)s" in sql
    assert params == {"battery_min": 10, "battery_max": 20, "range_min": 1, "range_max": 50, "available": True,
                      "vehicle_type": "dott_bicycle", "battery_level": "critique", "limit": 5}


def test_build_vehicle_query_keeps_false_filter():
    sql, params = r.build_vehicle_query(r.VehicleFilters(available=False))
    assert "is_available = %(available)s" in sql
    assert params["available"] is False


def test_as_utc():
    assert r.as_utc(datetime(2026, 1, 1)) == datetime(2026, 1, 1, tzinfo=timezone.utc)
    paris = timezone(timedelta(hours=1))
    assert r.as_utc(datetime(2026, 1, 1, 1, tzinfo=paris)) == datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_resolve_period_defaults():
    assert r.resolve_period(None, None, now=NOW) == (NOW - timedelta(hours=24), NOW)


def test_resolve_period_explicit_naive_dates():
    start, end = r.resolve_period(datetime(2026, 12, 1), datetime(2026, 12, 2))
    assert start.tzinfo == timezone.utc
    assert end - start == timedelta(days=1)


@pytest.mark.parametrize("start, end", [(NOW, NOW), (NOW, NOW - timedelta(hours=1)), (NOW - timedelta(days=8), NOW)])
def test_resolve_period_invalid(start, end):
    with pytest.raises(ValueError):
        r.resolve_period(start, end)


def test_days_between():
    start = datetime(2026, 12, 3, 22, tzinfo=timezone.utc)
    assert r.days_between(start, start + timedelta(hours=4)) == [date(2026, 12, 3), date(2026, 12, 4)]
    assert r.days_between(start, start + timedelta(hours=1)) == [date(2026, 12, 3)]


def test_sort_by_time():
    rows = [{"snapshot_ts": datetime(2026, 1, 2), "v": 2}, {"snapshot_ts": datetime(2026, 1, 1), "v": 1}]
    result = r.sort_by_time(rows)
    assert [row["v"] for row in result] == [1, 2]
    assert result[0]["snapshot_ts"].tzinfo == timezone.utc


def test_repository_rejects_unsafe_keyspace():
    with pytest.raises(ValueError):
        r.Repository(DatabaseSettings.from_env({"CASSANDRA_KEYSPACE": "x;DROP"}))


def test_query_returns_rows(settings):
    pool, cursor = make_pool(rows=[{"x": 1}])
    repo = r.Repository(settings, pool=pool)
    assert repo.query("SELECT %(a)s", {"a": 1}) == [{"x": 1}]
    cursor.execute.assert_called_once_with("SELECT %(a)s", {"a": 1})


def test_query_wraps_postgres_errors(settings):
    pool, _ = make_pool(error=psycopg.OperationalError("connection refused"))
    repo = r.Repository(settings, pool=pool)
    with pytest.raises(r.DatabaseUnavailable):
        repo.query("SELECT 1")
    assert repo.postgres_ok() is False


def test_query_without_pool(settings):
    with pytest.raises(r.DatabaseUnavailable):
        r.Repository(settings).query("SELECT 1")


def test_postgres_ok(settings):
    pool, _ = make_pool(rows=[{"?column?": 1}])
    assert r.Repository(settings, pool=pool).postgres_ok() is True


def test_open_creates_pool_without_waiting(settings, monkeypatch):
    created = {}
    fake_pool = MagicMock()

    def fake_pool_factory(conninfo, **kwargs):
        created.update(kwargs)
        return fake_pool

    monkeypatch.setattr(r, "ConnectionPool", fake_pool_factory)
    repo = r.Repository(settings)
    repo.open()
    assert created["open"] is False
    assert created["kwargs"] == {"autocommit": True}
    fake_pool.open.assert_called_once_with(wait=False)


def test_close_releases_connections(settings, monkeypatch):
    pool, cluster = MagicMock(), MagicMock()
    monkeypatch.setattr(r, "connect_cassandra", lambda s: (cluster, MagicMock()))
    repo = r.Repository(settings, pool=pool)
    repo.session()
    repo.close()
    pool.close.assert_called_once()
    cluster.shutdown.assert_called_once()
    r.Repository(settings).close()


def test_session_is_opened_once(settings, monkeypatch):
    calls = []
    session = MagicMock()
    monkeypatch.setattr(r, "connect_cassandra", lambda s: calls.append(s) or (MagicMock(), session))
    repo = r.Repository(settings)
    assert repo.session() is session
    assert repo.session() is session
    assert len(calls) == 1
    assert session.row_factory is r.dict_factory


def test_cql_prepares_once_and_concatenates(settings, monkeypatch):
    session = MagicMock()
    session.execute.side_effect = [[{"v": 1}], [{"v": 2}], [{"v": 3}]]
    monkeypatch.setattr(r, "connect_cassandra", lambda s: (MagicMock(), session))
    repo = r.Repository(settings)

    assert repo.cql("SELECT * FROM {keyspace}.t WHERE day = ?", [(1,), (2,)]) == [{"v": 1}, {"v": 2}]
    assert repo.cql("SELECT * FROM {keyspace}.t WHERE day = ?", [(3,)]) == [{"v": 3}]
    session.prepare.assert_called_once_with("SELECT * FROM mobility.t WHERE day = ?")
    assert session.prepare.return_value.consistency_level == ConsistencyLevel.QUORUM


def test_cql_wraps_cassandra_errors(settings, monkeypatch):
    def unreachable(_settings):
        raise NoHostAvailable("down", {})

    monkeypatch.setattr(r, "connect_cassandra", unreachable)
    repo = r.Repository(settings)
    with pytest.raises(r.DatabaseUnavailable):
        repo.cql("SELECT 1", [()])
    assert repo.cassandra_ok() is False


def test_cassandra_ok(settings, monkeypatch):
    monkeypatch.setattr(r, "connect_cassandra", lambda s: (MagicMock(), MagicMock()))
    assert r.Repository(settings).cassandra_ok() is True


@pytest.fixture
def repo(settings):
    """Repository dont les accès bas niveau sont remplacés par des doublures."""
    repository = r.Repository(settings)
    repository.query = MagicMock(return_value=[{"vehicle_type_id": "dott_bicycle"}])
    repository.cql = MagicMock(return_value=[{"snapshot_ts": datetime(2026, 12, 4, 8)}])
    return repository


def test_kpis_and_vehicles(repo):
    assert repo.kpis() == {"vehicle_type_id": "dott_bicycle"}
    assert repo.query.call_args.args[0] == r.KPI_SQL
    repo.vehicles(r.VehicleFilters(battery_max=20))
    assert repo.query.call_args.args[1] == {"battery_max": 20, "limit": 10000}


def test_vehicle_found_and_missing(repo):
    assert repo.vehicle("a") == {"vehicle_type_id": "dott_bicycle"}
    repo.query.return_value = []
    assert repo.vehicle("zzz") is None


def test_vehicle_history_queries_each_day(repo):
    start = datetime(2026, 12, 3, 20, tzinfo=timezone.utc)
    rows = repo.vehicle_history("a", start, start + timedelta(hours=6))
    template, params = repo.cql.call_args.args
    assert template == r.HISTORY_CQL
    assert [p[1] for p in params] == [date(2026, 12, 3), date(2026, 12, 4)]
    assert rows[0]["snapshot_ts"].tzinfo == timezone.utc


def test_timeseries_queries_each_day(repo):
    repo.timeseries(NOW - timedelta(hours=2), NOW)
    template, params = repo.cql.call_args.args
    assert template == r.FLEET_CQL
    assert params == [(date(2026, 12, 4), NOW - timedelta(hours=2), NOW)]


def test_weather_ingestion_and_types(repo):
    repo.weather(3)
    assert repo.query.call_args.args == (r.WEATHER_SQL, {"limit": 3})
    assert repo.latest_ingestion() == {"vehicle_type_id": "dott_bicycle"}
    assert repo.vehicle_types() == ["dott_bicycle"]
    repo.query.return_value = []
    assert repo.latest_ingestion() is None

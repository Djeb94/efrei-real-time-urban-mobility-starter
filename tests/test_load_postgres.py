from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from data_pipeline import load_postgres as lp

SNAPSHOT = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


def make_record(bike_id="a"):
    """Construit un véhicule transformé minimal avec une colonne en trop."""
    record = {field: None for field in lp.VEHICLE_FIELDS}
    record.update(bike_id=bike_id, snapshot_ts=SNAPSHOT, extra="ignored")
    return record


def test_build_upsert():
    sql = lp.build_upsert("t", ["id", "a", "b"], "id")
    assert sql == (
        "INSERT INTO t (id, a, b) VALUES (%(id)s, %(a)s, %(b)s) "
        "ON CONFLICT (id) DO UPDATE SET a = EXCLUDED.a, b = EXCLUDED.b"
    )


def test_upsert_vehicle_covers_all_fields():
    for field in lp.VEHICLE_FIELDS:
        assert f"%({field})s" in lp.UPSERT_VEHICLE
    assert "bike_id = EXCLUDED" not in lp.UPSERT_VEHICLE


def test_connect_uses_autocommit(monkeypatch):
    calls = {}
    monkeypatch.setattr(lp.psycopg, "connect", lambda **kwargs: calls.update(kwargs) or "conn")
    assert lp.connect({"host": "db", "dbname": "mobility"}) == "conn"
    assert calls == {"host": "db", "dbname": "mobility", "autocommit": True, "connect_timeout": 10}


def test_ensure_schema_runs_init_sql():
    conn = MagicMock()
    lp.ensure_schema(conn)
    sql = conn.execute.call_args.args[0]
    assert "CREATE TABLE IF NOT EXISTS vehicles_current" in sql
    assert "CREATE TABLE IF NOT EXISTS ingestion_runs" in sql


def test_replace_vehicles_upserts_then_deletes_stale():
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    lp.replace_vehicles(conn, [make_record("a"), make_record("b")], SNAPSHOT)

    conn.transaction.assert_called_once()
    sql, rows = cursor.executemany.call_args.args
    assert sql == lp.UPSERT_VEHICLE
    assert [row["bike_id"] for row in rows] == ["a", "b"]
    assert "extra" not in rows[0]
    cursor.execute.assert_called_once_with(lp.DELETE_STALE_VEHICLES, (SNAPSHOT,))


def test_replace_vehicles_refuses_empty_snapshot():
    conn = MagicMock()
    with pytest.raises(ValueError):
        lp.replace_vehicles(conn, [], SNAPSHOT)
    conn.transaction.assert_not_called()


def test_upsert_weather():
    conn = MagicMock()
    weather = {"observed_at": SNAPSHOT, "snapshot_ts": SNAPSHOT}
    assert lp.upsert_weather(conn, weather) is True
    conn.execute.assert_called_once_with(lp.UPSERT_WEATHER, weather)


def test_upsert_weather_skips_unknown_time():
    conn = MagicMock()
    assert lp.upsert_weather(conn, {"observed_at": None}) is False
    conn.execute.assert_not_called()


def test_record_run():
    conn = MagicMock()
    report = {"status": "success"}
    lp.record_run(conn, report)
    conn.execute.assert_called_once_with(lp.INSERT_RUN, report)

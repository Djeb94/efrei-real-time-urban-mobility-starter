from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import pytest
from cassandra import ConsistencyLevel

from data_pipeline import load_cassandra as lc

SNAPSHOT = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


def test_split_statements():
    assert lc.split_statements("A;\n\n B ;  ") == ["A", "B"]


def test_ensure_schema_creates_keyspace_and_tables():
    session = MagicMock()
    lc.ensure_schema(session, "mobility", "datacenter1", 3)
    statements = [call.args[0] for call in session.execute.call_args_list]
    assert statements[0] == (
        "CREATE KEYSPACE IF NOT EXISTS mobility WITH replication = "
        "{'class': 'NetworkTopologyStrategy', 'datacenter1': 3}"
    )
    assert any("CREATE TABLE IF NOT EXISTS mobility.fleet_stats_by_day" in s for s in statements)
    assert any("CREATE TABLE IF NOT EXISTS mobility.vehicle_snapshots_by_day" in s for s in statements)
    session.set_keyspace.assert_not_called()


@pytest.mark.parametrize("keyspace, datacenter", [("x; DROP KEYSPACE y", "datacenter1"), ("mobility", "dc'1")])
def test_ensure_schema_rejects_unsafe_names(keyspace, datacenter):
    session = MagicMock()
    with pytest.raises(ValueError):
        lc.ensure_schema(session, keyspace, datacenter, 3)
    session.execute.assert_not_called()


def test_load_snapshot(monkeypatch):
    session = MagicMock()
    vehicle_stmt, stats_stmt = MagicMock(), MagicMock()
    session.prepare.side_effect = [vehicle_stmt, stats_stmt]
    concurrent = MagicMock()
    monkeypatch.setattr(lc, "execute_concurrent_with_args", concurrent)

    record = {"bike_id": "a", "lat": 48.8, "lon": 2.3, "battery_pct": 50.0,
              "battery_level": "correct", "range_km": 30.0, "is_available": True}
    stats = {field: index for index, field in enumerate(lc.STATS_FIELDS)}

    written = lc.load_snapshot(session, [record], stats, SNAPSHOT, "mobility", ConsistencyLevel.ONE)

    assert written == 1
    prepared = [call.args[0] for call in session.prepare.call_args_list]
    assert prepared[0].startswith("INSERT INTO mobility.vehicle_snapshots_by_day")
    assert prepared[1].startswith("INSERT INTO mobility.fleet_stats_by_day")
    assert vehicle_stmt.consistency_level == ConsistencyLevel.ONE
    assert stats_stmt.consistency_level == ConsistencyLevel.ONE
    rows = concurrent.call_args.args[2]
    assert rows == [("a", date(2026, 12, 4), SNAPSHOT, 48.8, 2.3, 50.0, "correct", 30.0, True)]
    session.execute.assert_called_once_with(stats_stmt, (date(2026, 12, 4), SNAPSHOT, *range(10)))


def test_insert_statements_match_field_count():
    assert lc.INSERT_STATS.count("?") == 2 + len(lc.STATS_FIELDS)
    assert lc.INSERT_VEHICLE.count("?") == 3 + len(lc.VEHICLE_FIELDS)

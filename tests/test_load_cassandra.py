from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import pytest
from cassandra import ConsistencyLevel

from data_pipeline import load_cassandra as lc

SNAPSHOT = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("value", ["mobility", "datacenter1", "dc-paris_1"])
def test_check_identifier_valid(value):
    assert lc.check_identifier(value) == value


@pytest.mark.parametrize("value", ["", "1abc", "ks; DROP", "a'b", "x" * 49])
def test_check_identifier_invalid(value):
    with pytest.raises(ValueError):
        lc.check_identifier(value)


@pytest.mark.parametrize(
    "name, expected",
    [("ONE", ConsistencyLevel.ONE), ("quorum", ConsistencyLevel.QUORUM), ("ALL", ConsistencyLevel.ALL)],
)
def test_consistency_from_name(name, expected):
    assert lc.consistency_from_name(name) == expected


def test_consistency_from_name_invalid():
    with pytest.raises(ValueError):
        lc.consistency_from_name("MAJORITY")


def test_connect(monkeypatch):
    fake_cluster = MagicMock()
    created = {}

    def fake_cluster_factory(**kwargs):
        created.update(kwargs)
        return fake_cluster

    monkeypatch.setattr(lc, "Cluster", fake_cluster_factory)
    cluster, session = lc.connect(["cassandra-0"], 9042, "datacenter1")
    assert cluster is fake_cluster
    assert session is fake_cluster.connect.return_value
    assert created["contact_points"] == ["cassandra-0"]
    assert created["port"] == 9042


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


def test_ensure_schema_rejects_unsafe_keyspace():
    session = MagicMock()
    with pytest.raises(ValueError):
        lc.ensure_schema(session, "x; DROP KEYSPACE y", "datacenter1", 3)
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

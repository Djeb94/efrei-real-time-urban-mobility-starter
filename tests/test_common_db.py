from unittest.mock import MagicMock

import pytest
from cassandra import ConsistencyLevel

from common import db


@pytest.fixture
def settings():
    return db.DatabaseSettings.from_env({"POSTGRES_PASSWORD": "test-only"})


def test_settings_defaults(settings):
    assert settings.postgres == {
        "host": "localhost", "port": 5432, "dbname": "mobility", "user": "mobility", "password": "test-only",
    }
    assert settings.cassandra_hosts == ["localhost"]
    assert settings.cassandra_replication == 1
    assert settings.cassandra_consistency == "QUORUM"
    assert "test-only" not in repr(settings)


def test_settings_from_env_overrides():
    settings = db.DatabaseSettings.from_env({
        "POSTGRES_HOST": "postgres", "POSTGRES_PORT": "5433",
        "CASSANDRA_HOSTS": "cassandra-0, cassandra-1,", "CASSANDRA_REPLICATION_FACTOR": "3",
        "CASSANDRA_CONSISTENCY": "ONE", "CASSANDRA_DATACENTER": "dc1",
    })
    assert settings.postgres["host"] == "postgres"
    assert settings.postgres["port"] == 5433
    assert settings.cassandra_hosts == ["cassandra-0", "cassandra-1"]
    assert settings.cassandra_replication == 3
    assert settings.cassandra_consistency == "ONE"
    assert settings.cassandra_datacenter == "dc1"


@pytest.mark.parametrize("value", ["mobility", "mobility_test"])
def test_check_identifier_valid(value):
    assert db.check_identifier(value) == value


@pytest.mark.parametrize("value", ["", "1abc", "ks; DROP", "a'b", "a-b", "x" * 49])
def test_check_identifier_invalid(value):
    with pytest.raises(ValueError):
        db.check_identifier(value)


@pytest.mark.parametrize("value", ["datacenter1", "dc-paris_1"])
def test_check_datacenter_valid(value):
    assert db.check_datacenter(value) == value


@pytest.mark.parametrize("value", ["", "dc'1", "dc 1"])
def test_check_datacenter_invalid(value):
    with pytest.raises(ValueError):
        db.check_datacenter(value)


@pytest.mark.parametrize(
    "name, expected",
    [("ONE", ConsistencyLevel.ONE), ("quorum", ConsistencyLevel.QUORUM), ("ALL", ConsistencyLevel.ALL)],
)
def test_consistency_from_name(name, expected):
    assert db.consistency_from_name(name) == expected


def test_consistency_from_name_invalid():
    with pytest.raises(ValueError):
        db.consistency_from_name("MAJORITY")


def test_postgres_conninfo(settings):
    conninfo = db.postgres_conninfo(settings)
    assert "host=localhost" in conninfo
    assert "connect_timeout=5" in conninfo


def test_connect_postgres_uses_autocommit(settings, monkeypatch):
    calls = {}
    monkeypatch.setattr(db.psycopg, "connect", lambda conninfo, **kwargs: calls.update(kwargs) or "conn")
    assert db.connect_postgres(settings) == "conn"
    assert calls == {"autocommit": True}


def test_connect_cassandra(settings, monkeypatch):
    fake_cluster = MagicMock()
    created = {}
    monkeypatch.setattr(db, "Cluster", lambda **kwargs: created.update(kwargs) or fake_cluster)
    cluster, session = db.connect_cassandra(settings)
    assert cluster is fake_cluster
    assert session is fake_cluster.connect.return_value
    assert created["contact_points"] == ["localhost"]
    assert created["port"] == 9042


def test_connect_cassandra_shuts_down_on_failure(settings, monkeypatch):
    fake_cluster = MagicMock()
    fake_cluster.connect.side_effect = RuntimeError("NoHostAvailable")
    monkeypatch.setattr(db, "Cluster", lambda **kwargs: fake_cluster)
    with pytest.raises(RuntimeError):
        db.connect_cassandra(settings)
    fake_cluster.shutdown.assert_called_once()

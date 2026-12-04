"""Historisation des snapshots de flotte dans Cassandra."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from cassandra import ConsistencyLevel
from cassandra.cluster import Cluster, Session
from cassandra.concurrent import execute_concurrent_with_args
from cassandra.policies import DCAwareRoundRobinPolicy

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "database" / "schema.cql"
IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")

STATS_FIELDS = [
    "total", "available", "disabled", "reserved", "critical", "low", "correct", "unknown",
    "avg_battery", "avg_range_km",
]
VEHICLE_FIELDS = ["lat", "lon", "battery_pct", "battery_level", "range_km", "is_available"]

INSERT_STATS = (
    f"INSERT INTO {{keyspace}}.fleet_stats_by_day (day, snapshot_ts, {', '.join(STATS_FIELDS)}) "
    f"VALUES (?, ?, {', '.join('?' for _ in STATS_FIELDS)})"
)
INSERT_VEHICLE = (
    f"INSERT INTO {{keyspace}}.vehicle_snapshots_by_day (bike_id, day, snapshot_ts, {', '.join(VEHICLE_FIELDS)}) "
    f"VALUES (?, ?, ?, {', '.join('?' for _ in VEHICLE_FIELDS)})"
)


def check_identifier(value: str) -> str:
    """Vérifie qu'un nom de keyspace ou de datacenter est sûr à insérer dans du CQL."""
    if not IDENTIFIER.match(value):
        raise ValueError(f"Identifiant Cassandra invalide : {value!r}")
    return value


def consistency_from_name(name: str) -> int:
    """Convertit un nom de niveau de cohérence (ONE, QUORUM, ALL...) en constante du pilote."""
    try:
        return ConsistencyLevel.name_to_value[name.upper()]
    except KeyError as exc:
        raise ValueError(f"Niveau de cohérence inconnu : {name}") from exc


def connect(hosts: list[str], port: int, datacenter: str) -> tuple[Cluster, Session]:
    """Ouvre une session Cassandra qui privilégie les nœuds du datacenter local."""
    cluster = Cluster(
        contact_points=hosts,
        port=port,
        load_balancing_policy=DCAwareRoundRobinPolicy(local_dc=datacenter),
        protocol_version=5,
    )
    return cluster, cluster.connect()


def split_statements(script: str) -> list[str]:
    """Découpe un script CQL en instructions individuelles."""
    return [statement.strip() for statement in script.split(";") if statement.strip()]


def ensure_schema(session: Session, keyspace: str, datacenter: str, replication_factor: int) -> None:
    """Crée le keyspace (NetworkTopologyStrategy) et les tables avec des noms qualifiés."""
    keyspace, datacenter = check_identifier(keyspace), check_identifier(datacenter)
    session.execute(
        f"CREATE KEYSPACE IF NOT EXISTS {keyspace} WITH replication = "
        f"{{'class': 'NetworkTopologyStrategy', '{datacenter}': {int(replication_factor)}}}"
    )
    for statement in split_statements(SCHEMA_PATH.read_text(encoding="utf-8")):
        session.execute(statement.replace("CREATE TABLE IF NOT EXISTS ", f"CREATE TABLE IF NOT EXISTS {keyspace}.", 1))


def load_snapshot(
    session: Session,
    records: list[dict[str, Any]],
    stats: dict[str, Any],
    snapshot_ts: datetime,
    keyspace: str,
    consistency: int = ConsistencyLevel.QUORUM,
) -> int:
    """Écrit l'historique des véhicules puis les agrégats du snapshot ; retourne le nombre de lignes."""
    keyspace = check_identifier(keyspace)
    day = snapshot_ts.date()
    vehicle_stmt = session.prepare(INSERT_VEHICLE.format(keyspace=keyspace))
    vehicle_stmt.consistency_level = consistency
    rows = [(r["bike_id"], day, snapshot_ts, *(r[f] for f in VEHICLE_FIELDS)) for r in records]
    execute_concurrent_with_args(session, vehicle_stmt, rows, concurrency=50, raise_on_first_error=True)

    stats_stmt = session.prepare(INSERT_STATS.format(keyspace=keyspace))
    stats_stmt.consistency_level = consistency
    session.execute(stats_stmt, (day, snapshot_ts, *(stats[f] for f in STATS_FIELDS)))
    return len(rows)

"""Accès en lecture aux données : état courant dans PostgreSQL, historique dans Cassandra."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import psycopg
from cassandra import DriverException, OperationTimedOut
from cassandra.cluster import Cluster, NoHostAvailable, Session
from cassandra.query import dict_factory
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from common.db import (
    DatabaseSettings,
    check_identifier,
    connect_cassandra,
    consistency_from_name,
    postgres_conninfo,
)

CASSANDRA_ERRORS = (DriverException, NoHostAvailable, OperationTimedOut)
MAX_PERIOD = timedelta(days=7)
DEFAULT_PERIOD = timedelta(hours=24)

VEHICLE_COLUMNS = (
    "bike_id, vehicle_type_id, lat, lon, battery_pct, battery_level, range_km, "
    "is_disabled, is_reserved, is_available, last_reported, snapshot_ts"
)
KPI_SQL = """
SELECT count(*) AS total,
       count(*) FILTER (WHERE is_available) AS available,
       round(avg(battery_pct)::numeric, 1) AS avg_battery,
       count(*) FILTER (WHERE battery_level = 'critique') AS critical,
       count(*) FILTER (WHERE is_disabled) AS disabled,
       count(*) FILTER (WHERE is_reserved) AS reserved,
       round(avg(range_km)::numeric, 2) AS avg_range_km,
       round((percentile_cont(0.5) WITHIN GROUP (
           ORDER BY extract(epoch FROM now() - last_reported)) / 60)::numeric, 1) AS median_data_age_min,
       max(snapshot_ts) AS snapshot_ts,
       (SELECT max(snapshot_ts) FROM ingestion_runs WHERE postgres_ok) AS last_ingestion_at
FROM vehicles_current
"""
VEHICLE_BY_ID_SQL = f"SELECT {VEHICLE_COLUMNS} FROM vehicles_current WHERE bike_id = %(bike_id)s"
VEHICLE_TYPES_SQL = "SELECT DISTINCT vehicle_type_id FROM vehicles_current ORDER BY vehicle_type_id"
WEATHER_SQL = (
    "SELECT observed_at, temperature_c, humidity_pct, precipitation_mm, wind_speed_kmh "
    "FROM weather_observations ORDER BY observed_at DESC LIMIT %(limit)s"
)
LATEST_INGESTION_SQL = (
    "SELECT run_id, snapshot_ts, finished_at, status, vehicles_raw, vehicles_loaded, "
    "postgres_ok, cassandra_ok, error_message FROM ingestion_runs ORDER BY run_id DESC LIMIT 1"
)
FLEET_CQL = (
    "SELECT snapshot_ts, total, available, disabled, reserved, critical, low, correct, unknown, "
    "avg_battery, avg_range_km FROM {keyspace}.fleet_stats_by_day "
    "WHERE day = ? AND snapshot_ts >= ? AND snapshot_ts <= ?"
)
HISTORY_CQL = (
    "SELECT snapshot_ts, lat, lon, battery_pct, battery_level, range_km, is_available "
    "FROM {keyspace}.vehicle_snapshots_by_day "
    "WHERE bike_id = ? AND day = ? AND snapshot_ts >= ? AND snapshot_ts <= ?"
)


class DatabaseUnavailable(RuntimeError):
    """Une base de données ne répond pas ou refuse la requête."""


@dataclass(frozen=True)
class VehicleFilters:
    """Filtres optionnels de la liste des véhicules."""

    battery_min: Optional[float] = None
    battery_max: Optional[float] = None
    range_min: Optional[float] = None
    range_max: Optional[float] = None
    available: Optional[bool] = None
    vehicle_type: Optional[str] = None
    battery_level: Optional[str] = None
    limit: int = 10000


FILTER_RULES = [
    ("battery_min", "battery_pct >= %(battery_min)s"),
    ("battery_max", "battery_pct < %(battery_max)s"),
    ("range_min", "range_km >= %(range_min)s"),
    ("range_max", "range_km <= %(range_max)s"),
    ("available", "is_available = %(available)s"),
    ("vehicle_type", "vehicle_type_id = %(vehicle_type)s"),
    ("battery_level", "battery_level = %(battery_level)s"),
]


def build_vehicle_query(filters: VehicleFilters) -> tuple[str, dict[str, Any]]:
    """Construit la requête filtrée des véhicules ; les valeurs passent en paramètres liés (pas d'injection)."""
    conditions, params = [], {}
    for name, condition in FILTER_RULES:
        value = getattr(filters, name)
        if value is not None:
            conditions.append(condition)
            params[name] = value
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    params["limit"] = filters.limit
    sql = (
        f"SELECT {VEHICLE_COLUMNS} FROM vehicles_current{where} "
        "ORDER BY battery_pct ASC NULLS LAST, bike_id LIMIT %(limit)s"
    )
    return sql, params


def as_utc(value: datetime) -> datetime:
    """Ajoute le fuseau UTC aux dates naïves renvoyées par Cassandra."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def resolve_period(
    start: Optional[datetime], end: Optional[datetime], now: Optional[datetime] = None
) -> tuple[datetime, datetime]:
    """Complète et valide une période : 24 h par défaut, 7 jours maximum (durée de vie de l'historique)."""
    end = as_utc(end) if end else (now or datetime.now(timezone.utc))
    start = as_utc(start) if start else end - DEFAULT_PERIOD
    if start >= end:
        raise ValueError("start doit être antérieur à end")
    if end - start > MAX_PERIOD:
        raise ValueError("la période ne peut pas dépasser 7 jours")
    return start, end


def days_between(start: datetime, end: datetime) -> list[date]:
    """Liste les jours UTC (partitions Cassandra) couverts par une période."""
    first, last = start.date(), end.date()
    return [first + timedelta(days=offset) for offset in range((last - first).days + 1)]


def sort_by_time(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalise snapshot_ts en UTC et trie les lignes par ordre chronologique."""
    normalized = [{**row, "snapshot_ts": as_utc(row["snapshot_ts"])} for row in rows]
    return sorted(normalized, key=lambda row: row["snapshot_ts"])


class Repository:
    """Point d'accès unique aux deux bases pour l'API."""

    def __init__(self, settings: DatabaseSettings, pool: Optional[ConnectionPool] = None):
        self.settings = settings
        self._pool = pool
        self._cluster: Optional[Cluster] = None
        self._session: Optional[Session] = None
        self._prepared: dict[str, Any] = {}
        self._keyspace = check_identifier(settings.cassandra_keyspace)
        self._consistency = consistency_from_name(settings.cassandra_consistency)

    def open(self) -> None:
        """Ouvre le pool PostgreSQL sans bloquer le démarrage si la base est absente."""
        if self._pool is None:
            self._pool = ConnectionPool(
                postgres_conninfo(self.settings), min_size=1, max_size=5, timeout=5,
                kwargs={"autocommit": True}, open=False,
            )
        self._pool.open(wait=False)

    def close(self) -> None:
        """Ferme le pool PostgreSQL et la session Cassandra."""
        if self._pool is not None:
            self._pool.close()
        if self._cluster is not None:
            self._cluster.shutdown()
        self._cluster, self._session, self._prepared = None, None, {}

    def query(self, sql: str, params: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
        """Exécute une requête SQL de lecture et retourne les lignes sous forme de dictionnaires."""
        if self._pool is None:
            raise DatabaseUnavailable("PostgreSQL : pool non initialisé")
        try:
            with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"PostgreSQL indisponible : {exc}") from exc

    def session(self) -> Session:
        """Retourne la session Cassandra, ouverte à la première utilisation."""
        if self._session is None:
            self._cluster, self._session = connect_cassandra(self.settings)
            self._session.row_factory = dict_factory
        return self._session

    def cql(self, template: str, params_list: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
        """Exécute une requête CQL préparée pour chaque jeu de paramètres et concatène les lignes."""
        try:
            session = self.session()
            statement = self._prepared.get(template)
            if statement is None:
                statement = session.prepare(template.format(keyspace=self._keyspace))
                statement.consistency_level = self._consistency
                self._prepared[template] = statement
            rows: list[dict[str, Any]] = []
            for params in params_list:
                rows.extend(session.execute(statement, params))
            return rows
        except CASSANDRA_ERRORS as exc:
            raise DatabaseUnavailable(f"Cassandra indisponible : {exc}") from exc

    def postgres_ok(self) -> bool:
        """Indique si PostgreSQL répond."""
        try:
            self.query("SELECT 1")
            return True
        except DatabaseUnavailable:
            return False

    def cassandra_ok(self) -> bool:
        """Indique si Cassandra répond."""
        try:
            self.session().execute("SELECT release_version FROM system.local")
            return True
        except CASSANDRA_ERRORS:
            return False

    def kpis(self) -> dict[str, Any]:
        """Calcule les indicateurs de la flotte courante."""
        return self.query(KPI_SQL)[0]

    def vehicles(self, filters: VehicleFilters) -> list[dict[str, Any]]:
        """Liste les véhicules courants correspondant aux filtres, batteries les plus faibles en premier."""
        sql, params = build_vehicle_query(filters)
        return self.query(sql, params)

    def vehicle(self, bike_id: str) -> Optional[dict[str, Any]]:
        """Retourne l'état courant d'un véhicule, ou None s'il est inconnu."""
        rows = self.query(VEHICLE_BY_ID_SQL, {"bike_id": bike_id})
        return rows[0] if rows else None

    def vehicle_history(self, bike_id: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Retourne l'historique d'un véhicule sur la période, partition par partition."""
        params = [(bike_id, day, start, end) for day in days_between(start, end)]
        return sort_by_time(self.cql(HISTORY_CQL, params))

    def timeseries(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Retourne les agrégats de flotte de chaque snapshot de la période."""
        params = [(day, start, end) for day in days_between(start, end)]
        return sort_by_time(self.cql(FLEET_CQL, params))

    def weather(self, limit: int) -> list[dict[str, Any]]:
        """Retourne les dernières observations météo, de la plus récente à la plus ancienne."""
        return self.query(WEATHER_SQL, {"limit": limit})

    def latest_ingestion(self) -> Optional[dict[str, Any]]:
        """Retourne le compte rendu de la dernière collecte, ou None si aucune."""
        rows = self.query(LATEST_INGESTION_SQL)
        return rows[0] if rows else None

    def vehicle_types(self) -> list[str]:
        """Liste les types de véhicules présents dans la flotte courante."""
        return [row["vehicle_type_id"] for row in self.query(VEHICLE_TYPES_SQL)]

"""Chargement de l'état courant, de la météo et du journal d'ingestion dans PostgreSQL."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "database" / "init.sql"

VEHICLE_FIELDS = [
    "bike_id", "vehicle_type_id", "lat", "lon", "battery_pct", "battery_level", "range_km",
    "is_disabled", "is_reserved", "is_available", "last_reported", "snapshot_ts",
]


def build_upsert(table: str, fields: list[str], key: str) -> str:
    """Construit une requête INSERT ... ON CONFLICT DO UPDATE à paramètres nommés."""
    columns = ", ".join(fields)
    values = ", ".join(f"%({field})s" for field in fields)
    updates = ", ".join(f"{field} = EXCLUDED.{field}" for field in fields if field != key)
    return (
        f"INSERT INTO {table} ({columns}) VALUES ({values}) "
        f"ON CONFLICT ({key}) DO UPDATE SET {updates}"
    )


UPSERT_VEHICLE = build_upsert("vehicles_current", VEHICLE_FIELDS, "bike_id")
DELETE_STALE_VEHICLES = "DELETE FROM vehicles_current WHERE snapshot_ts < %s"
UPSERT_WEATHER = build_upsert(
    "weather_observations",
    ["observed_at", "snapshot_ts", "temperature_c", "humidity_pct", "precipitation_mm", "wind_speed_kmh"],
    "observed_at",
)
INSERT_RUN = (
    "INSERT INTO ingestion_runs (snapshot_ts, status, vehicles_raw, vehicles_loaded, "
    "postgres_ok, cassandra_ok, error_message) VALUES (%(snapshot_ts)s, %(status)s, "
    "%(vehicles_raw)s, %(vehicles_loaded)s, %(postgres_ok)s, %(cassandra_ok)s, %(error_message)s)"
)


def connect(settings: dict[str, Any]) -> psycopg.Connection:
    """Ouvre une connexion PostgreSQL en autocommit (les transactions sont explicites)."""
    return psycopg.connect(**settings, autocommit=True, connect_timeout=10)


def ensure_schema(conn: psycopg.Connection) -> None:
    """Crée les tables et index s'ils n'existent pas encore."""
    conn.execute(SCHEMA_PATH.read_text(encoding="utf-8"))


def replace_vehicles(conn: psycopg.Connection, records: list[dict[str, Any]], snapshot_ts: datetime) -> None:
    """Upsert des véhicules du snapshot puis suppression des absents, en une seule transaction."""
    if not records:
        raise ValueError("Refus de remplacer l'état courant par un snapshot vide.")
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(UPSERT_VEHICLE, [{f: r[f] for f in VEHICLE_FIELDS} for r in records])
        cur.execute(DELETE_STALE_VEHICLES, (snapshot_ts,))


def upsert_weather(conn: psycopg.Connection, weather: dict[str, Any]) -> bool:
    """Enregistre une observation météo ; ignorée si son heure d'observation est inconnue."""
    if weather.get("observed_at") is None:
        return False
    conn.execute(UPSERT_WEATHER, weather)
    return True


def record_run(conn: psycopg.Connection, report: dict[str, Any]) -> None:
    """Ajoute le compte rendu d'une collecte au journal ingestion_runs."""
    conn.execute(INSERT_RUN, report)

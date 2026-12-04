"""Orchestration d'une collecte : extraction, transformation, puis chargement PostgreSQL et Cassandra."""
from __future__ import annotations

import argparse
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from dotenv import load_dotenv

from data_pipeline import extract, load_cassandra, load_postgres, transform
from starter.api.dott_api import GBFSError
from starter.api.weather_api import WeatherAPIError

logger = logging.getLogger("data_pipeline")


@dataclass(frozen=True)
class Settings:
    """Paramètres du pipeline, lus depuis les variables d'environnement."""

    postgres: dict[str, Any] = field(repr=False)
    cassandra_hosts: list[str]
    cassandra_port: int
    cassandra_keyspace: str
    cassandra_datacenter: str
    cassandra_replication: int
    cassandra_consistency: str
    weather_latitude: float
    weather_longitude: float

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        """Construit la configuration à partir de l'environnement, avec des valeurs locales par défaut."""
        return cls(
            postgres={
                "host": env.get("POSTGRES_HOST", "localhost"),
                "port": int(env.get("POSTGRES_PORT", "5432")),
                "dbname": env.get("POSTGRES_DB", "mobility"),
                "user": env.get("POSTGRES_USER", "mobility"),
                "password": env.get("POSTGRES_PASSWORD", ""),
            },
            cassandra_hosts=[h.strip() for h in env.get("CASSANDRA_HOSTS", "localhost").split(",") if h.strip()],
            cassandra_port=int(env.get("CASSANDRA_PORT", "9042")),
            cassandra_keyspace=env.get("CASSANDRA_KEYSPACE", "mobility"),
            cassandra_datacenter=env.get("CASSANDRA_DATACENTER", "datacenter1"),
            cassandra_replication=int(env.get("CASSANDRA_REPLICATION_FACTOR", "1")),
            cassandra_consistency=env.get("CASSANDRA_CONSISTENCY", "QUORUM"),
            weather_latitude=float(env.get("WEATHER_LATITUDE", "48.8566")),
            weather_longitude=float(env.get("WEATHER_LONGITUDE", "2.3522")),
        )


def run_status(report: dict[str, Any]) -> str:
    """Déduit le statut global : success (2 bases), partial (1 base) ou failed (aucune)."""
    loaded = [report["postgres_ok"], report["cassandra_ok"]]
    if all(loaded):
        return "success"
    return "partial" if any(loaded) else "failed"


def attempt(report: dict[str, Any], step: str, func: Callable[..., Any], *args: Any) -> bool:
    """Exécute une étape de chargement et consigne l'erreur dans le compte rendu sans l'interrompre."""
    try:
        func(*args)
        return True
    except Exception as exc:
        logger.error("Échec de l'étape %s : %s", step, exc)
        previous = report["error_message"]
        message = f"{step}: {exc}"
        report["error_message"] = f"{previous} | {message}" if previous else message
        return False


def collect_vehicles(snapshot_ts: datetime, report: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Extrait et transforme les véhicules ; retourne des listes vides si la source est inexploitable."""
    try:
        raw = extract.extract_vehicles()
    except GBFSError as exc:
        report["error_message"] = f"Dott: {exc}"
        logger.error("Extraction Dott impossible : %s", exc)
        return [], {}
    report["vehicles_raw"] = len(raw)
    df = transform.transform_vehicles(raw, snapshot_ts)
    report["vehicles_loaded"] = len(df)
    logger.info("Véhicules : %d bruts, %d valides", len(raw), len(df))
    if df.empty:
        report["error_message"] = "Dott: aucun véhicule valide dans le flux"
        return [], {}
    return transform.to_records(df), transform.compute_fleet_stats(df)


def collect_weather(settings: Settings, snapshot_ts: datetime) -> dict[str, Any] | None:
    """Extrait et transforme la météo ; une panne météo n'empêche pas la collecte des véhicules."""
    try:
        payload = extract.extract_weather(settings.weather_latitude, settings.weather_longitude)
    except WeatherAPIError as exc:
        logger.warning("Météo indisponible : %s", exc)
        return None
    return transform.transform_weather(payload, snapshot_ts)


def load_current(settings: Settings, records: list[dict[str, Any]], weather: dict[str, Any] | None,
                 snapshot_ts: datetime) -> None:
    """Met à jour l'état courant et la météo dans PostgreSQL."""
    with load_postgres.connect(settings.postgres) as conn:
        load_postgres.ensure_schema(conn)
        load_postgres.replace_vehicles(conn, records, snapshot_ts)
        if weather:
            load_postgres.upsert_weather(conn, weather)


def load_history(settings: Settings, records: list[dict[str, Any]], stats: dict[str, Any],
                 snapshot_ts: datetime) -> None:
    """Historise le snapshot dans Cassandra avec le niveau de cohérence configuré."""
    cluster, session = load_cassandra.connect(
        settings.cassandra_hosts, settings.cassandra_port, settings.cassandra_datacenter
    )
    try:
        load_cassandra.ensure_schema(
            session, settings.cassandra_keyspace, settings.cassandra_datacenter, settings.cassandra_replication
        )
        consistency = load_cassandra.consistency_from_name(settings.cassandra_consistency)
        load_cassandra.load_snapshot(session, records, stats, snapshot_ts, settings.cassandra_keyspace, consistency)
    finally:
        cluster.shutdown()


def save_report(settings: Settings, report: dict[str, Any]) -> None:
    """Enregistre le compte rendu de la collecte dans le journal PostgreSQL."""
    with load_postgres.connect(settings.postgres) as conn:
        load_postgres.ensure_schema(conn)
        load_postgres.record_run(conn, report)


def run_once(settings: Settings) -> dict[str, Any]:
    """Exécute une collecte complète et retourne son compte rendu."""
    snapshot_ts = datetime.now(timezone.utc)
    report: dict[str, Any] = {
        "snapshot_ts": snapshot_ts, "status": "failed", "vehicles_raw": 0, "vehicles_loaded": 0,
        "postgres_ok": False, "cassandra_ok": False, "error_message": None,
    }
    records, stats = collect_vehicles(snapshot_ts, report)
    if records:
        weather = collect_weather(settings, snapshot_ts)
        report["postgres_ok"] = attempt(report, "PostgreSQL", load_current, settings, records, weather, snapshot_ts)
        report["cassandra_ok"] = attempt(report, "Cassandra", load_history, settings, records, stats, snapshot_ts)
    report["status"] = run_status(report)
    attempt(report, "Journal", save_report, settings, report)
    logger.info("Collecte %s terminée : %s", snapshot_ts.isoformat(), report["status"])
    return report


def main(argv: list[str] | None = None, sleep: Callable[[float], None] = time.sleep) -> int:
    """Point d'entrée : une collecte unique (CronJob) ou une boucle (--interval, développement local)."""
    parser = argparse.ArgumentParser(description="Pipeline ETL Urban Mobility")
    parser.add_argument("--interval", type=int, default=0, help="secondes entre deux collectes (0 = une seule)")
    parser.add_argument("--max-runs", type=int, default=0, help="arrêt après N collectes (0 = sans limite)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    load_dotenv()
    settings = Settings.from_env()

    runs = 0
    while True:
        report = run_once(settings)
        runs += 1
        if args.interval <= 0 or runs == args.max_runs:
            return 1 if report["status"] == "failed" else 0
        sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())

"""Métriques Prometheus de l'API : trafic HTTP, état des bases et fraîcheur du pipeline."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional, Protocol

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    ProcessCollector,
    generate_latest,
)

REGISTRY = CollectorRegistry()
ProcessCollector(registry=REGISTRY)

HTTP_REQUESTS = Counter(
    "http_requests_total", "Requêtes HTTP traitées", ["method", "path", "status"], registry=REGISTRY
)
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds", "Durée de traitement des requêtes HTTP", ["method", "path"], registry=REGISTRY
)
DATABASE_UP = Gauge("mobility_database_up", "1 si la base répond, 0 sinon", ["database"], registry=REGISTRY)
LAST_INGESTION_AGE = Gauge(
    "mobility_last_ingestion_age_seconds", "Secondes écoulées depuis la dernière collecte", registry=REGISTRY
)
LAST_INGESTION_SUCCESS = Gauge(
    "mobility_last_ingestion_success", "1 si la dernière collecte a chargé les deux bases", registry=REGISTRY
)
LAST_INGESTION_VEHICLES = Gauge(
    "mobility_last_ingestion_vehicles", "Véhicules valides lors de la dernière collecte", registry=REGISTRY
)


class PipelineSource(Protocol):
    """Ce dont les métriques ont besoin : l'état des bases et la dernière collecte."""

    def postgres_ok(self) -> bool: ...

    def cassandra_ok(self) -> bool: ...

    def latest_ingestion(self) -> Optional[dict]: ...


def observe_request(method: str, path: str, status: int, duration: float) -> None:
    """Comptabilise une requête HTTP et sa durée."""
    HTTP_REQUESTS.labels(method=method, path=path, status=str(status)).inc()
    HTTP_LATENCY.labels(method=method, path=path).observe(duration)


def refresh_pipeline_metrics(source: PipelineSource, now: Optional[datetime] = None) -> None:
    """Met à jour les jauges d'état des bases et de la dernière collecte avant une lecture Prometheus."""
    postgres_up = source.postgres_ok()
    DATABASE_UP.labels(database="postgres").set(int(postgres_up))
    DATABASE_UP.labels(database="cassandra").set(int(source.cassandra_ok()))
    run = source.latest_ingestion() if postgres_up else None
    if run is None:
        return
    now = now or datetime.now(timezone.utc)
    LAST_INGESTION_AGE.set((now - run["snapshot_ts"]).total_seconds())
    LAST_INGESTION_SUCCESS.set(int(run["status"] == "success"))
    LAST_INGESTION_VEHICLES.set(run["vehicles_loaded"])


def render() -> tuple[bytes, str]:
    """Produit le texte d'exposition Prometheus et son type MIME."""
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST

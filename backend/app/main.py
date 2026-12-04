"""API REST de supervision de la flotte Dott : KPI, véhicules, historique, météo et métriques."""
from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Annotated, AsyncIterator, Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from backend.app import metrics
from backend.app.repository import DatabaseUnavailable, Repository, VehicleFilters, resolve_period
from backend.app.schemas import (
    BatteryLevel,
    FleetPoint,
    Health,
    Ingestion,
    Kpis,
    VehicleDetail,
    VehicleList,
    Weather,
)
from common.db import DatabaseSettings

logger = logging.getLogger("backend")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Ouvre les connexions au démarrage de l'API et les ferme à l'arrêt."""
    load_dotenv()
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    repository = Repository(DatabaseSettings.from_env())
    repository.open()
    app.state.repository = repository
    yield
    repository.close()


app = FastAPI(
    title="Urban Mobility Intelligence API",
    description="État courant (PostgreSQL) et historique (Cassandra) de la flotte Dott à Paris.",
    version="1.0.0",
    lifespan=lifespan,
)


def get_repository(request: Request) -> Repository:
    """Fournit le repository partagé aux routes (remplaçable dans les tests)."""
    return request.app.state.repository


RepositoryDep = Annotated[Repository, Depends(get_repository)]


@app.middleware("http")
async def track_requests(request: Request, call_next):
    """Mesure chaque requête (méthode, route, statut, durée) pour Prometheus."""
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        metrics.observe_request(request.method, path, status, time.perf_counter() - start)


@app.exception_handler(DatabaseUnavailable)
async def database_unavailable(_request: Request, exc: DatabaseUnavailable) -> JSONResponse:
    """Transforme une base indisponible en réponse HTTP 503 explicite."""
    logger.error("%s", exc)
    return JSONResponse(status_code=503, content={"detail": "Base de données indisponible, réessayez plus tard."})


@app.get("/api/health", response_model=Health, tags=["supervision"])
def health(repository: RepositoryDep) -> JSONResponse:
    """État de l'API et des bases : 200 si PostgreSQL répond, 503 sinon."""
    postgres, cassandra = repository.postgres_ok(), repository.cassandra_ok()
    if not postgres:
        status = "down"
    else:
        status = "ok" if cassandra else "degraded"
    body = Health(status=status, postgres=postgres, cassandra=cassandra)
    return JSONResponse(status_code=200 if postgres else 503, content=body.model_dump())


@app.get("/api/live", tags=["supervision"])
def live() -> dict:
    """Sonde de vivacité : répond tant que le processus tourne, sans interroger les bases."""
    return {"status": "alive"}


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics(repository: RepositoryDep) -> Response:
    """Expose les métriques au format Prometheus."""
    metrics.refresh_pipeline_metrics(repository)
    payload, content_type = metrics.render()
    return Response(content=payload, media_type=content_type)


@app.get("/api/kpis", response_model=Kpis, tags=["flotte"])
def kpis(repository: RepositoryDep) -> dict:
    """Indicateurs clés de la flotte courante et date de la dernière ingestion."""
    return repository.kpis()


@app.get("/api/vehicles", response_model=VehicleList, tags=["flotte"])
def vehicles(
    repository: RepositoryDep,
    battery_min: Annotated[Optional[float], Query(ge=0, le=100, description="batterie >= (%)")] = None,
    battery_max: Annotated[Optional[float], Query(ge=0, le=100, description="batterie < (%)")] = None,
    range_min: Annotated[Optional[float], Query(ge=0, description="autonomie >= (km)")] = None,
    range_max: Annotated[Optional[float], Query(ge=0, description="autonomie <= (km)")] = None,
    available: Optional[bool] = None,
    vehicle_type: Optional[str] = None,
    battery_level: Optional[BatteryLevel] = None,
    limit: Annotated[int, Query(ge=1, le=10000)] = 10000,
) -> dict:
    """Véhicules courants filtrés, batteries les plus faibles en premier."""
    filters = VehicleFilters(battery_min, battery_max, range_min, range_max, available, vehicle_type, battery_level, limit)
    items = repository.vehicles(filters)
    return {"count": len(items), "items": items}


@app.get("/api/vehicles/{bike_id}", response_model=VehicleDetail, tags=["flotte"])
def vehicle_detail(
    bike_id: str,
    repository: RepositoryDep,
    hours: Annotated[int, Query(ge=1, le=168, description="profondeur de l'historique")] = 24,
) -> dict:
    """Fiche d'un véhicule : état courant (PostgreSQL) et historique (Cassandra)."""
    vehicle = repository.vehicle(bike_id)
    if vehicle is None:
        raise HTTPException(status_code=404, detail="Véhicule inconnu")
    end = vehicle["snapshot_ts"]
    try:
        history = repository.vehicle_history(bike_id, end - timedelta(hours=hours), end)
    except DatabaseUnavailable as exc:
        logger.warning("Historique indisponible pour %s : %s", bike_id, exc)
        history = []
    return {"vehicle": vehicle, "history": history}


@app.get("/api/timeseries", response_model=list[FleetPoint], tags=["historique"])
def timeseries(
    repository: RepositoryDep,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> list[dict]:
    """Évolution des agrégats de flotte sur une période (24 h par défaut, 7 jours maximum)."""
    try:
        period = resolve_period(start, end)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return repository.timeseries(*period)


@app.get("/api/weather", response_model=list[Weather], tags=["météo"])
def weather(repository: RepositoryDep, limit: Annotated[int, Query(ge=1, le=2016)] = 96) -> list[dict]:
    """Dernières observations météo, la plus récente en premier."""
    return repository.weather(limit)


@app.get("/api/ingestions/latest", response_model=Ingestion, tags=["supervision"])
def latest_ingestion(repository: RepositoryDep) -> dict:
    """Compte rendu de la dernière collecte du pipeline."""
    run = repository.latest_ingestion()
    if run is None:
        raise HTTPException(status_code=404, detail="Aucune collecte enregistrée")
    return run


@app.get("/api/vehicle-types", response_model=list[str], tags=["flotte"])
def vehicle_types(repository: RepositoryDep) -> list[str]:
    """Types de véhicules présents, pour alimenter les filtres du dashboard."""
    return repository.vehicle_types()

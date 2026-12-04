"""Client HTTP du dashboard : seule porte d'accès aux données, via l'API FastAPI."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Optional
from urllib.parse import quote

import pandas as pd
import requests

TIMEOUT = 15


class ApiError(RuntimeError):
    """L'API est injoignable (status None) ou a renvoyé une erreur HTTP (status = code)."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def api_url() -> str:
    """Adresse de base de l'API, configurable par la variable API_URL."""
    return os.environ.get("API_URL", "http://localhost:8000").rstrip("/")


def get_json(path: str, params: Optional[dict[str, Any]] = None) -> Any:
    """Appelle un endpoint GET et retourne le JSON ; les paramètres None sont omis."""
    clean = {key: value for key, value in (params or {}).items() if value is not None}
    try:
        response = requests.get(f"{api_url()}{path}", params=clean, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise ApiError(f"API injoignable : {exc}") from exc
    if response.status_code >= 400:
        raise ApiError(f"Erreur {response.status_code} sur {path}", response.status_code)
    return response.json()


def to_frame(rows: list[dict[str, Any]], time_columns: tuple[str, ...]) -> pd.DataFrame:
    """Convertit une liste JSON en DataFrame en typant les colonnes de dates."""
    df = pd.DataFrame(rows)
    for column in time_columns:
        if column in df.columns:
            df[column] = pd.to_datetime(df[column], utc=True)
    return df


def vehicle_params(
    battery: tuple[float, float],
    range_km: tuple[float, float],
    availability: str,
    vehicle_type: str,
    critical_only: bool,
    range_slider_max: float,
) -> dict[str, Any]:
    """Traduit les filtres de l'interface en paramètres de /api/vehicles."""
    battery_min, battery_max = battery
    params: dict[str, Any] = {
        "battery_min": battery_min if battery_min > 0 else None,
        "battery_max": battery_max if battery_max < 100 else None,
        "range_min": range_km[0] if range_km[0] > 0 else None,
        "range_max": range_km[1] if range_km[1] < range_slider_max else None,
        "available": {"Disponibles": True, "Indisponibles": False}.get(availability),
        "vehicle_type": None if vehicle_type == "Tous" else vehicle_type,
    }
    if critical_only:
        params["battery_level"] = "critique"
    return params


def fetch_kpis() -> dict[str, Any]:
    """Indicateurs clés de la flotte."""
    return get_json("/api/kpis")


def fetch_vehicles(params: dict[str, Any]) -> pd.DataFrame:
    """Véhicules filtrés, sous forme de DataFrame."""
    return to_frame(get_json("/api/vehicles", params)["items"], ("last_reported", "snapshot_ts"))


def fetch_vehicle_detail(bike_id: str, hours: int = 24) -> dict[str, Any]:
    """Fiche d'un véhicule avec son historique en DataFrame."""
    detail = get_json(f"/api/vehicles/{quote(bike_id, safe='')}", {"hours": hours})
    detail["history"] = to_frame(detail["history"], ("snapshot_ts",))
    return detail


def fetch_timeseries(start: datetime, end: datetime) -> pd.DataFrame:
    """Agrégats de flotte sur la période."""
    return to_frame(get_json("/api/timeseries", {"start": start.isoformat(), "end": end.isoformat()}), ("snapshot_ts",))


def fetch_weather(limit: int = 96) -> pd.DataFrame:
    """Dernières observations météo."""
    return to_frame(get_json("/api/weather", {"limit": limit}), ("observed_at",))


def fetch_latest_ingestion() -> Optional[dict[str, Any]]:
    """Compte rendu de la dernière collecte, ou None si aucune."""
    try:
        return get_json("/api/ingestions/latest")
    except ApiError as exc:
        if exc.status == 404:
            return None
        raise


def fetch_vehicle_types() -> list[str]:
    """Types de véhicules disponibles pour le filtre."""
    return get_json("/api/vehicle-types")

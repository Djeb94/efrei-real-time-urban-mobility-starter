"""Transformations pures des données Dott GBFS et Open-Meteo (aucun accès réseau ni base)."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

LAT_MIN, LAT_MAX = 48.70, 49.00
LON_MIN, LON_MAX = 2.10, 2.60
CRITICAL_THRESHOLD = 20.0
LOW_THRESHOLD = 40.0

VEHICLE_COLUMNS = [
    "snapshot_ts",
    "bike_id",
    "vehicle_type_id",
    "lat",
    "lon",
    "battery_pct",
    "battery_level",
    "range_km",
    "is_disabled",
    "is_reserved",
    "is_available",
    "last_reported",
]


def to_float(value: Any) -> float | None:
    """Convertit une valeur en nombre fini, ou None si c'est impossible."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def to_bool(value: Any) -> bool:
    """Interprète un indicateur GBFS (booléen, 0/1 ou texte) en booléen strict."""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1"}


def normalize_battery(value: Any) -> float | None:
    """Ramène current_fuel_percent en pourcentage 0-100, ou None si invalide."""
    number = to_float(value)
    if number is None or number < 0 or number > 100:
        return None
    if number <= 1:
        number *= 100
    return round(number, 1)


def normalize_range_km(value: Any) -> float | None:
    """Convertit current_range_meters en kilomètres, ou None si invalide."""
    number = to_float(value)
    if number is None or number < 0:
        return None
    return round(number / 1000, 2)


def battery_level(battery_pct: float | None) -> str:
    """Classe un pourcentage de batterie : critique, faible, correct ou inconnu."""
    if battery_pct is None:
        return "inconnu"
    if battery_pct < CRITICAL_THRESHOLD:
        return "critique"
    if battery_pct < LOW_THRESHOLD:
        return "faible"
    return "correct"


def is_available(is_disabled: bool, is_reserved: bool) -> bool:
    """Règle simplifiée de disponibilité : ni désactivé, ni réservé."""
    return not is_disabled and not is_reserved


def is_valid_coordinates(lat: float | None, lon: float | None) -> bool:
    """Vérifie qu'un point se trouve dans l'emprise de Paris et sa proche couronne."""
    if lat is None or lon is None:
        return False
    return LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX


def epoch_to_utc(value: Any) -> datetime | None:
    """Convertit un epoch en secondes en datetime UTC, ou None si invalide."""
    number = to_float(value)
    if number is None or number < 0:
        return None
    try:
        return datetime.fromtimestamp(number, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def clean_vehicle(raw: Any, snapshot_ts: datetime) -> dict[str, Any] | None:
    """Valide et normalise un véhicule brut ; retourne None s'il doit être rejeté."""
    if not isinstance(raw, dict):
        return None
    bike_id = raw.get("bike_id")
    if bike_id is None or str(bike_id).strip() == "":
        return None
    lat, lon = to_float(raw.get("lat")), to_float(raw.get("lon"))
    if not is_valid_coordinates(lat, lon):
        return None

    battery_pct = normalize_battery(raw.get("current_fuel_percent"))
    disabled = to_bool(raw.get("is_disabled"))
    reserved = to_bool(raw.get("is_reserved"))
    return {
        "snapshot_ts": snapshot_ts,
        "bike_id": str(bike_id).strip(),
        "vehicle_type_id": raw.get("vehicle_type_id") or "inconnu",
        "lat": lat,
        "lon": lon,
        "battery_pct": battery_pct,
        "battery_level": battery_level(battery_pct),
        "range_km": normalize_range_km(raw.get("current_range_meters")),
        "is_disabled": disabled,
        "is_reserved": reserved,
        "is_available": is_available(disabled, reserved),
        "last_reported": epoch_to_utc(raw.get("last_reported")),
    }


def transform_vehicles(raw_vehicles: list[Any], snapshot_ts: datetime) -> pd.DataFrame:
    """Nettoie une liste de véhicules bruts et garde le relevé le plus récent par bike_id."""
    rows = [row for row in (clean_vehicle(item, snapshot_ts) for item in raw_vehicles) if row]
    df = pd.DataFrame(rows, columns=VEHICLE_COLUMNS)
    if df.empty:
        return df
    df["last_reported"] = pd.to_datetime(df["last_reported"], utc=True)
    df = df.sort_values("last_reported", na_position="first", kind="stable")
    df = df.drop_duplicates(subset="bike_id", keep="last")
    return df.reset_index(drop=True)


def mean_or_none(series: pd.Series) -> float | None:
    """Moyenne arrondie d'une série en ignorant les valeurs manquantes, ou None si vide."""
    value = series.mean()
    return None if pd.isna(value) else round(float(value), 2)


def compute_fleet_stats(df: pd.DataFrame) -> dict[str, Any]:
    """Calcule les agrégats d'un snapshot de flotte (comptages et moyennes)."""
    levels = df["battery_level"].value_counts()
    return {
        "total": int(len(df)),
        "available": int(df["is_available"].sum()),
        "disabled": int(df["is_disabled"].sum()),
        "reserved": int(df["is_reserved"].sum()),
        "critical": int(levels.get("critique", 0)),
        "low": int(levels.get("faible", 0)),
        "correct": int(levels.get("correct", 0)),
        "unknown": int(levels.get("inconnu", 0)),
        "avg_battery": mean_or_none(df["battery_pct"]),
        "avg_range_km": mean_or_none(df["range_km"]),
    }


def to_native(value: Any) -> Any:
    """Convertit une valeur pandas/numpy en type Python natif (NaN et NaT deviennent None)."""
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def to_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Transforme un DataFrame en liste de dictionnaires prêts pour les pilotes de base."""
    return [{key: to_native(value) for key, value in row.items()} for row in df.to_dict("records")]


def transform_weather(payload: dict[str, Any], snapshot_ts: datetime) -> dict[str, Any]:
    """Extrait et normalise la météo courante Open-Meteo, avec l'heure d'observation en UTC."""
    current = payload.get("current") or {}
    offset = timezone(timedelta(seconds=to_float(payload.get("utc_offset_seconds")) or 0))
    try:
        local_time = datetime.fromisoformat(str(current.get("time")))
        observed_at = local_time.replace(tzinfo=offset).astimezone(timezone.utc)
    except ValueError:
        observed_at = None
    return {
        "snapshot_ts": snapshot_ts,
        "observed_at": observed_at,
        "temperature_c": to_float(current.get("temperature_2m")),
        "humidity_pct": to_float(current.get("relative_humidity_2m")),
        "precipitation_mm": to_float(current.get("precipitation")),
        "wind_speed_kmh": to_float(current.get("wind_speed_10m")),
    }

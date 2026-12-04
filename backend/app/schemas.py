"""Modèles des réponses de l'API, utilisés pour la validation et la documentation OpenAPI."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel

BatteryLevel = Literal["critique", "faible", "correct", "inconnu"]


class Health(BaseModel):
    status: Literal["ok", "degraded", "down"]
    postgres: bool
    cassandra: bool


class Kpis(BaseModel):
    total: int
    available: int
    avg_battery: Optional[float]
    critical: int
    disabled: int
    reserved: int
    avg_range_km: Optional[float]
    median_data_age_min: Optional[float]
    snapshot_ts: Optional[datetime]
    last_ingestion_at: Optional[datetime]


class Vehicle(BaseModel):
    bike_id: str
    vehicle_type_id: str
    lat: float
    lon: float
    battery_pct: Optional[float]
    battery_level: BatteryLevel
    range_km: Optional[float]
    is_disabled: bool
    is_reserved: bool
    is_available: bool
    last_reported: Optional[datetime]
    snapshot_ts: datetime


class VehicleList(BaseModel):
    count: int
    items: list[Vehicle]


class VehicleHistoryPoint(BaseModel):
    snapshot_ts: datetime
    lat: Optional[float]
    lon: Optional[float]
    battery_pct: Optional[float]
    battery_level: Optional[str]
    range_km: Optional[float]
    is_available: Optional[bool]


class VehicleDetail(BaseModel):
    vehicle: Vehicle
    history: list[VehicleHistoryPoint]


class FleetPoint(BaseModel):
    snapshot_ts: datetime
    total: int
    available: int
    disabled: int
    reserved: int
    critical: int
    low: int
    correct: int
    unknown: int
    avg_battery: Optional[float]
    avg_range_km: Optional[float]


class Weather(BaseModel):
    observed_at: datetime
    temperature_c: Optional[float]
    humidity_pct: Optional[float]
    precipitation_mm: Optional[float]
    wind_speed_kmh: Optional[float]


class Ingestion(BaseModel):
    run_id: int
    snapshot_ts: datetime
    finished_at: datetime
    status: Literal["success", "partial", "failed"]
    vehicles_raw: int
    vehicles_loaded: int
    postgres_ok: bool
    cassandra_ok: bool
    error_message: Optional[str]

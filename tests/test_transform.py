from datetime import datetime, timezone

import pytest

from data_pipeline import transform as t

SNAPSHOT = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


def make_bike(**overrides):
    """Construit un véhicule GBFS valide, modifiable champ par champ."""
    bike = {
        "bike_id": "bike-1",
        "vehicle_type_id": "dott_bicycle",
        "lat": 48.8566,
        "lon": 2.3522,
        "current_fuel_percent": 0.53,
        "current_range_meters": 38258,
        "is_disabled": False,
        "is_reserved": False,
        "last_reported": 1796375538,
    }
    bike.update(overrides)
    return bike


@pytest.mark.parametrize(
    "value, expected",
    [(1, 1.0), ("2.5", 2.5), (None, None), (True, None), ("abc", None),
     ([1], None), (float("nan"), None), (float("inf"), None)],
)
def test_to_float(value, expected):
    assert t.to_float(value) == expected


@pytest.mark.parametrize(
    "value, expected",
    [(True, True), (False, False), ("true", True), (" TRUE ", True), (1, True),
     ("false", False), (0, False), (None, False)],
)
def test_to_bool(value, expected):
    assert t.to_bool(value) is expected


@pytest.mark.parametrize(
    "value, expected",
    [(0, 0.0), (0.18, 18.0), (0.533, 53.3), (1, 100.0), (1.0, 100.0), (45, 45.0),
     (100, 100.0), (-0.1, None), (100.5, None), (None, None), ("x", None)],
)
def test_normalize_battery(value, expected):
    assert t.normalize_battery(value) == expected


@pytest.mark.parametrize(
    "value, expected",
    [(38258, 38.26), (0, 0.0), ("2400", 2.4), (-1, None), (None, None), ("abc", None)],
)
def test_normalize_range_km(value, expected):
    assert t.normalize_range_km(value) == expected


@pytest.mark.parametrize(
    "pct, expected",
    [(None, "inconnu"), (0, "critique"), (19.9, "critique"), (20, "faible"),
     (39.9, "faible"), (40, "correct"), (100, "correct")],
)
def test_battery_level(pct, expected):
    assert t.battery_level(pct) == expected


@pytest.mark.parametrize(
    "disabled, reserved, expected",
    [(False, False, True), (True, False, False), (False, True, False), (True, True, False)],
)
def test_is_available(disabled, reserved, expected):
    assert t.is_available(disabled, reserved) is expected


@pytest.mark.parametrize(
    "lat, lon, expected",
    [(48.70, 2.10, True), (49.00, 2.60, True), (48.69, 2.35, False), (49.01, 2.35, False),
     (48.85, 2.09, False), (48.85, 2.61, False), (None, 2.35, False), (48.85, None, False)],
)
def test_is_valid_coordinates(lat, lon, expected):
    assert t.is_valid_coordinates(lat, lon) is expected


def test_epoch_to_utc_valid():
    assert t.epoch_to_utc(0) == datetime(1970, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("value", [None, "abc", -5, 1e20])
def test_epoch_to_utc_invalid(value):
    assert t.epoch_to_utc(value) is None


def test_clean_vehicle_valid():
    row = t.clean_vehicle(make_bike(bike_id=" bike-1 "), SNAPSHOT)
    assert row["bike_id"] == "bike-1"
    assert row["battery_pct"] == 53.0
    assert row["battery_level"] == "correct"
    assert row["range_km"] == 38.26
    assert row["is_available"] is True
    assert row["snapshot_ts"] == SNAPSHOT
    assert row["last_reported"].tzinfo == timezone.utc
    assert set(row) == set(t.VEHICLE_COLUMNS)


def test_clean_vehicle_keeps_row_with_invalid_measures():
    row = t.clean_vehicle(
        make_bike(current_fuel_percent=None, current_range_meters=-3,
                  vehicle_type_id=None, last_reported="bad"),
        SNAPSHOT,
    )
    assert row["battery_pct"] is None
    assert row["battery_level"] == "inconnu"
    assert row["range_km"] is None
    assert row["vehicle_type_id"] == "inconnu"
    assert row["last_reported"] is None


@pytest.mark.parametrize(
    "raw",
    ["not a dict", None, make_bike(bike_id=None), make_bike(bike_id="  "),
     make_bike(lat=45.0), make_bike(lon="abc")],
)
def test_clean_vehicle_rejected(raw):
    assert t.clean_vehicle(raw, SNAPSHOT) is None


def test_transform_vehicles_keeps_most_recent_duplicate():
    raw = [
        make_bike(bike_id="a", last_reported=200, current_fuel_percent=0.9),
        make_bike(bike_id="a", last_reported=100, current_fuel_percent=0.1),
        make_bike(bike_id="a", last_reported=None, current_fuel_percent=0.5),
        make_bike(bike_id="b"),
        make_bike(bike_id="c", lat=0),
    ]
    df = t.transform_vehicles(raw, SNAPSHOT)
    assert sorted(df["bike_id"]) == ["a", "b"]
    assert df.loc[df["bike_id"] == "a", "battery_pct"].item() == 90.0
    assert list(df.columns) == t.VEHICLE_COLUMNS


def test_transform_vehicles_empty():
    df = t.transform_vehicles([make_bike(bike_id=None)], SNAPSHOT)
    assert df.empty
    assert list(df.columns) == t.VEHICLE_COLUMNS


def test_transform_weather_valid():
    payload = {
        "utc_offset_seconds": 3600,
        "current": {"time": "2026-12-04T10:00", "temperature_2m": 5.6,
                    "relative_humidity_2m": 94, "precipitation": 0.0, "wind_speed_10m": 4.8},
    }
    weather = t.transform_weather(payload, SNAPSHOT)
    assert weather["observed_at"] == datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
    assert weather["temperature_c"] == 5.6
    assert weather["humidity_pct"] == 94.0
    assert weather["precipitation_mm"] == 0.0
    assert weather["wind_speed_kmh"] == 4.8
    assert weather["snapshot_ts"] == SNAPSHOT


def test_transform_weather_missing_fields():
    weather = t.transform_weather({"current": {"time": "pas une date"}}, SNAPSHOT)
    assert weather["observed_at"] is None
    assert weather["temperature_c"] is None


def test_transform_weather_without_current():
    weather = t.transform_weather({}, SNAPSHOT)
    assert weather["observed_at"] is None
    assert weather["wind_speed_kmh"] is None


def test_compute_fleet_stats():
    raw = [
        make_bike(bike_id="a", current_fuel_percent=0.10, current_range_meters=5000),
        make_bike(bike_id="b", current_fuel_percent=0.30, is_reserved=True, current_range_meters=None),
        make_bike(bike_id="c", current_fuel_percent=0.80, is_disabled=True, current_range_meters=55000),
        make_bike(bike_id="d", current_fuel_percent=None, current_range_meters=20000),
    ]
    stats = t.compute_fleet_stats(t.transform_vehicles(raw, SNAPSHOT))
    assert stats == {
        "total": 4, "available": 2, "disabled": 1, "reserved": 1,
        "critical": 1, "low": 1, "correct": 1, "unknown": 1,
        "avg_battery": 40.0, "avg_range_km": 26.67,
    }


def test_compute_fleet_stats_without_measures():
    raw = [make_bike(current_fuel_percent=None, current_range_meters=None)]
    stats = t.compute_fleet_stats(t.transform_vehicles(raw, SNAPSHOT))
    assert stats["avg_battery"] is None
    assert stats["avg_range_km"] is None
    assert stats["unknown"] == 1


def test_to_records_returns_native_types():
    raw = [make_bike(bike_id="a", current_fuel_percent=None, last_reported=None)]
    record = t.to_records(t.transform_vehicles(raw, SNAPSHOT))[0]
    assert record["battery_pct"] is None
    assert record["last_reported"] is None
    assert type(record["snapshot_ts"]) is datetime
    assert type(record["is_available"]) is bool
    assert type(record["lat"]) is float


def test_to_native_keeps_plain_values():
    assert t.to_native("texte") == "texte"
    assert t.to_native(None) is None


def test_to_native_converts_numpy_and_missing_values():
    import numpy as np
    import pandas as pd

    assert type(t.to_native(np.float64(1.5))) is float
    assert type(t.to_native(np.int64(3))) is int
    assert type(t.to_native(np.bool_(True))) is bool
    assert t.to_native(np.float64("nan")) is None
    assert t.to_native(float("nan")) is None
    assert t.to_native(pd.NaT) is None

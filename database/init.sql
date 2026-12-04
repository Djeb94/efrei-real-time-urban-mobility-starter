CREATE TABLE IF NOT EXISTS vehicles_current (
    bike_id         TEXT PRIMARY KEY,
    vehicle_type_id TEXT NOT NULL,
    lat             DOUBLE PRECISION NOT NULL,
    lon             DOUBLE PRECISION NOT NULL,
    battery_pct     REAL CHECK (battery_pct BETWEEN 0 AND 100),
    battery_level   TEXT NOT NULL CHECK (battery_level IN ('critique', 'faible', 'correct', 'inconnu')),
    range_km        REAL CHECK (range_km >= 0),
    is_disabled     BOOLEAN NOT NULL,
    is_reserved     BOOLEAN NOT NULL,
    is_available    BOOLEAN NOT NULL,
    last_reported   TIMESTAMPTZ,
    snapshot_ts     TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vehicles_current_battery ON vehicles_current (battery_pct);

CREATE TABLE IF NOT EXISTS weather_observations (
    observed_at      TIMESTAMPTZ PRIMARY KEY,
    snapshot_ts      TIMESTAMPTZ NOT NULL,
    temperature_c    REAL,
    humidity_pct     REAL,
    precipitation_mm REAL,
    wind_speed_kmh   REAL
);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    run_id          BIGSERIAL PRIMARY KEY,
    snapshot_ts     TIMESTAMPTZ NOT NULL,
    finished_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    status          TEXT NOT NULL CHECK (status IN ('success', 'partial', 'failed')),
    vehicles_raw    INTEGER NOT NULL DEFAULT 0,
    vehicles_loaded INTEGER NOT NULL DEFAULT 0,
    postgres_ok     BOOLEAN NOT NULL DEFAULT FALSE,
    cassandra_ok    BOOLEAN NOT NULL DEFAULT FALSE,
    error_message   TEXT
);

CREATE INDEX IF NOT EXISTS idx_ingestion_runs_snapshot ON ingestion_runs (snapshot_ts DESC);

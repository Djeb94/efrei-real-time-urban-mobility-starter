CREATE TABLE IF NOT EXISTS fleet_stats_by_day (
    day          date,
    snapshot_ts  timestamp,
    total        int,
    available    int,
    disabled     int,
    reserved     int,
    critical     int,
    low          int,
    correct      int,
    unknown      int,
    avg_battery  double,
    avg_range_km double,
    PRIMARY KEY ((day), snapshot_ts)
) WITH CLUSTERING ORDER BY (snapshot_ts DESC);

CREATE TABLE IF NOT EXISTS vehicle_snapshots_by_day (
    bike_id       text,
    day           date,
    snapshot_ts   timestamp,
    lat           double,
    lon           double,
    battery_pct   double,
    battery_level text,
    range_km      double,
    is_available  boolean,
    PRIMARY KEY ((bike_id, day), snapshot_ts)
) WITH CLUSTERING ORDER BY (snapshot_ts DESC)
  AND default_time_to_live = 604800;

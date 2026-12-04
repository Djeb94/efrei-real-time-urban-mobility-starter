from datetime import datetime, timedelta, timezone

from backend.app import metrics

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


class Source:
    """Source de métriques configurable."""

    def __init__(self, postgres=True, cassandra=True, run=None):
        self.postgres, self.cassandra, self.run = postgres, cassandra, run

    def postgres_ok(self):
        return self.postgres

    def cassandra_ok(self):
        return self.cassandra

    def latest_ingestion(self):
        return self.run


def sample(name, labels=None):
    return metrics.REGISTRY.get_sample_value(name, labels or {})


def test_observe_request():
    before = sample("http_requests_total", {"method": "GET", "path": "/t", "status": "200"}) or 0
    metrics.observe_request("GET", "/t", 200, 0.05)
    assert sample("http_requests_total", {"method": "GET", "path": "/t", "status": "200"}) == before + 1
    assert sample("http_request_duration_seconds_count", {"method": "GET", "path": "/t"}) >= 1


def test_refresh_with_recent_run():
    run = {"snapshot_ts": NOW - timedelta(minutes=5), "status": "partial", "vehicles_loaded": 4900}
    metrics.refresh_pipeline_metrics(Source(cassandra=False, run=run), now=NOW)
    assert sample("mobility_database_up", {"database": "postgres"}) == 1
    assert sample("mobility_database_up", {"database": "cassandra"}) == 0
    assert sample("mobility_last_ingestion_age_seconds") == 300
    assert sample("mobility_last_ingestion_success") == 0
    assert sample("mobility_last_ingestion_vehicles") == 4900


def test_refresh_when_postgres_down_keeps_last_values():
    metrics.LAST_INGESTION_VEHICLES.set(123)
    metrics.refresh_pipeline_metrics(Source(postgres=False, run={"never": "read"}))
    assert sample("mobility_database_up", {"database": "postgres"}) == 0
    assert sample("mobility_last_ingestion_vehicles") == 123


def test_refresh_without_any_run():
    metrics.refresh_pipeline_metrics(Source(run=None))
    assert sample("mobility_database_up", {"database": "postgres"}) == 1


def test_render():
    payload, content_type = metrics.render()
    assert b"http_requests_total" in payload
    assert content_type.startswith("text/plain")

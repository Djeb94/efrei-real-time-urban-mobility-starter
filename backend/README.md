# Backend : API FastAPI

API en lecture seule entre les bases et le dashboard. Elle lit l'état courant dans PostgreSQL et l'historique dans
Cassandra (`QUORUM`), et expose ses métriques à Prometheus.

| Fichier | Rôle |
|---|---|
| `app/main.py` | routes, middleware de mesure des requêtes, réponse `503` sans détail technique si une base est indisponible |
| `app/repository.py` | requêtes SQL et CQL paramétrées, pool de connexions psycopg, session Cassandra créée à la première utilisation |
| `app/schemas.py` | modèles Pydantic des réponses |
| `app/metrics.py` | registre Prometheus dédié |
| `Dockerfile` | image `djeb94/urban-mobility-api` (python:3.11-slim, utilisateur non-root, `HEALTHCHECK`) |

## Routes

| Route | Rôle |
|---|---|
| `GET /api/health` | `200 ok` ou `200 degraded` (Cassandra injoignable), `503` si PostgreSQL est injoignable : *readiness* Kubernetes |
| `GET /api/live` | vivacité du processus, sans base : *liveness* Kubernetes |
| `GET /api/kpis` | 8 indicateurs de la flotte (total, disponibles, batterie moyenne, critiques, désactivés, réservés, autonomie moyenne, âge médian des données) |
| `GET /api/vehicles` | véhicules filtrés : `battery_min`, `battery_max`, `range_min`, `range_max`, `available`, `vehicle_type`, `battery_level`, `limit` |
| `GET /api/vehicles/{bike_id}?hours=` | état courant d'un véhicule et son historique (Cassandra) |
| `GET /api/timeseries?start=&end=` | statistiques de flotte dans le temps (24 h par défaut, 7 jours maximum) |
| `GET /api/weather` | dernières observations météo |
| `GET /api/ingestions/latest` | dernière collecte : statut `success` / `partial` / `failed`, volumes, état de chaque base |
| `GET /api/vehicle-types` | types de véhicules présents |
| `GET /metrics` | métriques Prometheus |

Documentation interactive : `/docs` (Swagger).

## Métriques exposées

`http_requests_total` et `http_request_duration_seconds` (par route et statut), `mobility_database_up{database}`,
`mobility_last_ingestion_age_seconds`, `mobility_last_ingestion_success`, `mobility_last_ingestion_vehicles`.

`/api/health` vérifie que Cassandra est **joignable** (`system.local`, table locale du nœud), pas que le quorum est
disponible : une perte de quorum se lit dans le statut des collectes et dans Grafana
(voir [../docs/cassandra-coherence.md](../docs/cassandra-coherence.md), scénario 4).

## Lancer en local

```powershell
uvicorn backend.app.main:app --port 8000
```

Configuration par variables d'environnement (`POSTGRES_*`, `CASSANDRA_*`), lue par `common/db.py`.

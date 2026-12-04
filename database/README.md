# Stockage : PostgreSQL et Cassandra

Deux bases, deux usages. Le pipeline écrit dans les deux (pas de réplication native entre elles).

## PostgreSQL : état courant ([init.sql](init.sql))

| Table | Clé | Contenu |
|---|---|---|
| `vehicles_current` | `bike_id` | dernier état de chaque vélo (upsert idempotent), contraintes `CHECK` en seconde barrière |
| `weather_observations` | `observed_at` | observations Open-Meteo |
| `ingestion_runs` | `run_id` | journal des collectes : statut, volumes, `postgres_ok`, `cassandra_ok`, message d'erreur |

## Cassandra : historique ([schema.cql](schema.cql))

| Table | Partition | Clustering | Pourquoi |
|---|---|---|---|
| `fleet_stats_by_day` | `day` | `snapshot_ts DESC` | une partition par jour, bornée (288 collectes) ; une période se lit en quelques partitions déjà triées |
| `vehicle_snapshots_by_day` | `(bike_id, day)` | `snapshot_ts DESC` | historique d'un vélo sans partition qui grossit indéfiniment ; TTL 7 jours |

Le keyspace `mobility` (`NetworkTopologyStrategy`) est créé par le pipeline : RF = 1 en local, RF = 3 dans K3s.
Les tables sont toujours qualifiées `keyspace.table`. Réplication et niveaux de cohérence :
[../docs/cassandra-coherence.md](../docs/cassandra-coherence.md).

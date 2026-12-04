# Data pipeline : collecte, transformation, chargement

Chaque collecte récupère les vélos Dott (GBFS `free_bike_status`) et la météo Open-Meteo, applique les règles
métier, puis charge PostgreSQL (état courant) et Cassandra (historique). Dans K3s, elle tourne en CronJob toutes les
5 minutes.

| Fichier | Rôle |
|---|---|
| `extract.py` | appels aux clients du `starter/` avec relances (`with_retry`) |
| `transform.py` | règles métier en fonctions pures, testées à 100 % : batterie, autonomie, niveaux, disponibilité, rejets, doublons, statistiques |
| `load_postgres.py` | upsert sur `bike_id`, suppression des véhicules absents du relevé (même transaction), météo, journal |
| `load_cassandra.py` | création du keyspace (RF depuis l'environnement), snapshots et statistiques au niveau de cohérence `CASSANDRA_CONSISTENCY` |
| `run.py` | orchestration d'une collecte et gestion des erreurs ; `--interval N` pour boucler |
| `Dockerfile` | image `djeb94/urban-mobility-etl` |

## Règles métier

Batterie `current_fuel_percent` (fraction 0 à 1) × 100 ; autonomie `current_range_meters / 1000` ; niveaux critique
< 20 %, faible 20 à 40 %, correct ≥ 40 %, inconnu ; disponible = `not is_disabled and not is_reserved` (règle
simplifiée) ; rejet sans `bike_id` ou hors de Paris ; doublon : `last_reported` le plus récent gardé. Détail :
[../README.md](../README.md), §2.

## Ordre de chargement et pannes

PostgreSQL, puis Cassandra, puis le journal `ingestion_runs`. Une base en panne n'empêche pas l'autre d'être
chargée ; la collecte est alors `partial`. Elle est `failed` (code de sortie 1) seulement si rien n'a pu être chargé.
Une météo indisponible ne bloque pas la collecte.

## Lancer en local

```powershell
python -m data_pipeline.run                 # une collecte
python -m data_pipeline.run --interval 300  # une collecte toutes les 5 minutes
```

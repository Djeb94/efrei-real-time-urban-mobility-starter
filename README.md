# Real-Time Urban Mobility Intelligence
.
**EFREI M2 DE2 · Intégration et déploiement continu · Projet individuel · Gaël**

Plateforme de supervision de la flotte de vélos électriques Dott à Paris : collecte des données ouvertes
(Dott GBFS, Open-Meteo), historisation, API, tableau de bord métier, et chaîne CI/CD complète jusqu'à un
cluster Kubernetes avec Cassandra répliquée et supervision Prometheus/Grafana.

> Fork du [starter kit](https://github.com/Santoudllo/efrei-real-time-urban-mobility-starter) ; seuls
> `starter/api/*` et `starter/main.py` proviennent du starter.

## 1. Architecture

```mermaid
flowchart LR
    subgraph Sources
        D[Dott GBFS<br/>free_bike_status]
        M[Open-Meteo]
    end
    subgraph K3s["k8s-vm · K3s · namespace urban-mobility"]
        E[CronJob ETL<br/>*/5 min]
        P[(PostgreSQL<br/>état courant)]
        C[(Cassandra ×3<br/>RF = 3 · historique)]
        A[API FastAPI ×2<br/>NodePort 30080]
        S[Dashboard Streamlit<br/>NodePort 30501]
    end
    subgraph Supervision["namespace monitoring"]
        PR[Prometheus] --> G[Grafana]
    end
    D --> E
    M --> E
    E -->|upsert + journal| P
    E -->|snapshots QUORUM| C
    P --> A
    C --> A
    A -->|JSON| S
    A -.->|/metrics| PR
    subgraph CI["ci-vm · Docker"]
        GH[GitHub dev] -->|Poll SCM| J[Jenkins] --> SQ[SonarQube] 
        J --> DH[Docker Hub]
        J -->|kubectl set image| A
    end
```

| Couche | Technologie | Rôle |
|---|---|---|
| Collecte / ETL | Python, Pandas, requests | `data_pipeline/` : extraction avec relances, transformations pures, chargement des deux bases |
| État courant | PostgreSQL 16 | dernier état de chaque véhicule, météo, journal des collectes |
| Historique | Cassandra 4.1, 3 nœuds, RF = 3 | un snapshot par collecte, séries temporelles |
| API | FastAPI, Pydantic, psycopg 3, cassandra-driver | `backend/` : KPI, filtres, historique, santé, métriques Prometheus |
| Dashboard métier | Streamlit, Plotly, Folium | `frontend/` : 8 KPI, 7 graphiques, carte, filtres, actualisation |
| CI/CD | GitHub, Jenkins, SonarQube, Docker Hub | `Jenkinsfile`, `sonar-project.properties` |
| Orchestration | K3s (Kubernetes) dans la VM `k8s-vm` ; Jenkins, SonarQube et Docker dans la VM `ci-vm` | `k8s/`, `infra/` |
| Supervision technique | Prometheus, kube-state-metrics, Grafana | `monitoring/` |

**Dashboard métier ≠ supervision technique.** Le dashboard Streamlit répond aux questions de l'exploitant de la
flotte (combien de vélos à recharger, où ?). Grafana répond aux questions de l'équipe technique (les pods
sont-ils prêts, Cassandra est-elle joignable, l'API est-elle lente, la collecte est-elle à jour ?).

## 2. Données et règles métier

- **Source principale : `free_bike_status`** (environ 5 000 vélos `dott_bicycle`). `station_information` et
  `station_status` décrivent des **points virtuels** (`is_virtual_station: true`), pas des stations physiques : ils
  ne sont pas utilisés comme stocks de vélos.
- **Batterie** : `current_fuel_percent` est une fraction (0 à 1) → ×100. Une valeur entre 1 et 100 est conservée,
  une valeur absente, non numérique ou hors bornes devient inconnue.
- **Autonomie** : `current_range_meters / 1000` ; négative ou invalide → inconnue.
- **Niveaux** : critique < 20 % (rouge), faible 20 à 40 % (orange), correct ≥ 40 % (vert), inconnu (gris).
- **Disponible** = `not is_disabled and not is_reserved`. **Règle simplifiée** : elle ne garantit pas la
  disponibilité commerciale (zone interdite, panne non signalée…).
- **Rejets** : ligne sans `bike_id` ou hors de l'emprise lat [48,70 ; 49,00], lon [2,10 ; 2,60].
- **Doublons** : par `bike_id`, la ligne au `last_reported` le plus récent est conservée.
- **Horodatage** : chaque collecte porte un `snapshot_ts` UTC ; `last_reported` (epoch) est converti en UTC.
- Un vélo absent du dernier relevé est en course ou retiré : il est supprimé de l'état courant (même transaction
  que l'upsert), mais reste dans l'historique Cassandra.

## 3. Stockage et synchronisation

| Base | Tables | Clés et justification |
|---|---|---|
| PostgreSQL | `vehicles_current` | PK `bike_id`, upsert idempotent ; contraintes `CHECK` en seconde barrière |
| | `weather_observations` | PK `observed_at` (Open-Meteo actualise toutes les 15 min) |
| | `ingestion_runs` | journal : statut `success` / `partial` / `failed`, `postgres_ok`, `cassandra_ok` |
| Cassandra | `fleet_stats_by_day` | partition `day`, clustering `snapshot_ts DESC` : une partition bornée par jour (288 lignes), lecture d'une période = quelques partitions déjà triées |
| | `vehicle_snapshots_by_day` | partition `(bike_id, day)`, clustering `snapshot_ts DESC`, TTL 7 jours : historique d'un vélo sans partition qui grossit indéfiniment |

Il n'y a pas de réplication native PostgreSQL → Cassandra : **le pipeline écrit dans les deux bases**
(PostgreSQL, puis Cassandra, puis le journal). Si une base est indisponible, l'autre est quand même chargée et la
collecte est marquée `partial` dans `ingestion_runs`, ce qui rend tout écart visible.
Détails Cassandra : [docs/cassandra-coherence.md](docs/cassandra-coherence.md).

## 4. Organisation du dépôt

```text
starter/api/        clients Dott et Open-Meteo (starter)
common/db.py        configuration et connexions partagées par le pipeline et l'API
data_pipeline/      extract.py, transform.py, load_postgres.py, load_cassandra.py, run.py, Dockerfile
database/           init.sql (PostgreSQL), schema.cql (Cassandra)
backend/app/        main.py (routes), repository.py (SQL/CQL), schemas.py, metrics.py, Dockerfile
frontend/           app.py (page), charts.py (graphiques, carte), api_client.py (HTTP), Dockerfile
tests/              tests pytest (ETL, API, dashboard via AppTest, cas d'erreur)
k8s/                manifests de l'application
monitoring/         Prometheus, kube-state-metrics, Grafana (kustomize)
infra/              création des deux VM (cloud-init), scripts setup-ci.sh / setup-k8s.sh, procédure Jenkins/SonarQube
docs/               déploiement Kubernetes, scénarios Cassandra, captures d'écran
```

## 5. Lancer en local

Prérequis : Python 3.11, Docker Desktop.

```powershell
py -m venv .venv ; .venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env          # puis choisir un POSTGRES_PASSWORD
docker compose up -d --build         # postgres, cassandra, etl, api, dashboard
```

API : http://localhost:8000/docs · Dashboard : http://localhost:8501.
Pour développer sans conteneur applicatif : `docker compose up -d postgres cassandra`, puis
`python -m data_pipeline.run --interval 300`, `uvicorn backend.app.main:app --port 8000` et
`streamlit run frontend/app.py`.

### Variables d'environnement

| Variable | Exemple | Utilisée par |
|---|---|---|
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER` | `postgres`, `5432`, `mobility`, `mobility` | ETL, API |
| `POSTGRES_PASSWORD` | *secret* : `.env` local (ignoré par Git), Secret Kubernetes | ETL, API |
| `CASSANDRA_HOSTS`, `CASSANDRA_PORT` | `cassandra-0.cassandra,…`, `9042` | ETL, API |
| `CASSANDRA_KEYSPACE`, `CASSANDRA_DATACENTER` | `mobility`, `datacenter1` | ETL, API |
| `CASSANDRA_REPLICATION_FACTOR` | `1` en local, `3` dans K3s | ETL |
| `CASSANDRA_CONSISTENCY` | `QUORUM` | ETL, API |
| `WEATHER_LATITUDE`, `WEATHER_LONGITUDE` | `48.8566`, `2.3522` | ETL |
| `API_URL` | `http://api:8000` | dashboard |
| `LOG_LEVEL` | `INFO` | tous |

## 6. Tests, couverture et Quality Gate

- `pytest` exécute les tests et produit `coverage.xml` (configuration : `pytest.ini`, `.coveragerc`).
- Tests unitaires des transformations et règles métier (`transform.py` couvert à 100 %), des chargeurs avec bases
  simulées, de l'API avec `TestClient` et repository simulé (y compris 404, 422, 503, panne Cassandra), du
  dashboard avec `streamlit.testing.AppTest` et une fausse API.
- **Exclusion de couverture unique : `starter/main.py`**, script de démonstration du starter, sans logique
  applicative (affichage console). Les tests et l'environnement virtuel ne sont pas du code de production.
- **Quality Gate SonarQube** `Urban Mobility` sur le code global : couverture < 80 % → échec, duplication > 2,9 %
  → échec (seuil demandé : strictement inférieur à 3 %). `sonar.qualitygate.wait=true` fait échouer le pipeline
  si le Quality Gate est rouge, avant toute construction d'image.

## 7. Pipeline Jenkins

| Étape | Ce qu'elle fait |
|---|---|
| Checkout | `checkout scm` sur `dev`, calcul du tag = SHA court du commit |
| Préparation | venv recréé à chaque build (`--clear`) + `pip install -r requirements.txt` dans `python:3.11-slim` (même base que les images) |
| Tests | `pytest` → `reports/junit.xml` (publié) et `coverage.xml` (archivé) |
| Analyse SonarQube + Quality Gate | scanner en conteneur, attente du verdict, arrêt si échec |
| Build Docker | 3 images taguées `<sha>` et `latest` |
| Publication Docker Hub | `docker login --password-stdin`, push des deux tags |
| Déploiement Kubernetes | `kubectl set image` (api, dashboard, CronJob etl), `rollout status` ; `rollout undo` automatique si échec |
| Vérification | état des pods/services/PVC/endpoints, image déployée = `<sha>`, `curl` des health checks |

Déclenchement : Poll SCM `H/2 * * * *` (la VM n'est pas joignable par un webhook GitHub).
Credentials Jenkins (aucune valeur dans le dépôt) : `dockerhub` (utilisateur + access token), `sonar-token`
(secret text), `kubeconfig` (secret file). Mise en place : [infra/README.md](infra/README.md).

## 8. Images Docker

- https://hub.docker.com/r/djeb94/urban-mobility-api
- https://hub.docker.com/r/djeb94/urban-mobility-etl
- https://hub.docker.com/r/djeb94/urban-mobility-dashboard

Base `python:3.11-slim`, dépendances installées avant le code (cache de couches), utilisateur non-root,
`HEALTHCHECK` pour l'API et le dashboard, `.dockerignore` excluant `.env`, `.venv`, `.git` et les tests.
Tags : SHA court du commit (traçabilité) et `latest`.

## 9. Kubernetes, Cassandra et monitoring

- Déploiement, mise à jour, rollback, monitoring : [docs/deploiement-kubernetes.md](docs/deploiement-kubernetes.md)
- Réplication RF = 3, scénarios ONE / QUORUM / ALL : [docs/cassandra-coherence.md](docs/cassandra-coherence.md)
- Infrastructure (deux VM Multipass, Jenkins, SonarQube, K3s) : [infra/README.md](infra/README.md)

## 10. Résultats

| | |
|---|---|
| **Pipeline Jenkins** : de la vérification du code au déploiement, Quality Gate *Passed* | ![Jenkins](docs/captures/jenkins.png) |
| **SonarQube** : couverture 97,2 %, duplication 0,0 % | ![SonarQube](docs/captures/sonarqube.png) |
| **Docker Hub** : les trois images publiées | ![Docker Hub](docs/captures/dockerhub.png) |
| **Dashboard métier** (Streamlit, NodePort 30501) | ![Dashboard](docs/captures/dashboard.png) |
| **Supervision technique** (Grafana, NodePort 30300) | ![Grafana](docs/captures/grafana.png) |
| **Prometheus** : toutes les cibles *UP* | ![Prometheus](docs/captures/prometheus.png) |

### Incident réel : une dépendance publiée entre deux builds

Deux builds successifs (commits de documentation `9e1dabb`, `4414aed`) ont échoué au déploiement : les nouveaux
pods de l'API répondaient `500` sur toutes les routes, y compris `/api/live`, et la *liveness probe* les
redémarrait. Le **rollback automatique** du pipeline a remis la version précédente (`68d180f`) : l'application n'a
jamais été interrompue.

Cause : `opentelemetry-api` 1.46.0, publié entre les deux builds et tiré par FastAPI, est incompatible avec sa
télémétrie intégrée (`TypeError: get_logger()`). Les tests du pipeline passaient quand même, car l'environnement
virtuel `.venv-ci` était réutilisé d'un build à l'autre (`pip install` ne met pas à jour ce qui est déjà installé) :
**les tests ne validaient pas les mêmes versions que l'image construite**.

Correctifs : version bornée dans `backend/requirements.txt` (`opentelemetry-api<1.46`) et environnement de test
recréé à chaque build (`python -m venv --clear`), pour que les tests portent exactement sur ce qui est livré.

## 11. Sécurité

Aucun secret dans Git, les images ou les logs : `.env` ignoré, `.env.example` sans valeur réelle, Secrets
Kubernetes créés en ligne de commande, credentials Jenkins, `docker login --password-stdin`, mot de passe masqué
dans la représentation de la configuration, messages d'erreur 503 sans détail technique côté client, requêtes SQL
et CQL paramétrées, noms de keyspace validés.

## 12. Sources et licences

Données : [Dott GBFS](https://gbfs.api.ridedott.com/public/v2/paris/gbfs.json) (standard [GBFS](https://gbfs.org/)),
météo [Open-Meteo](https://open-meteo.com/) (CC BY 4.0), fond de carte © contributeurs
[OpenStreetMap](https://www.openstreetmap.org/copyright).

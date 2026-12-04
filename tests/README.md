# Tests et qualité

`pytest` (configuration : `../pytest.ini`, `../.coveragerc`) : **231 tests**, couverture **97 %**. Le rapport
`coverage.xml` est analysé par SonarQube.

| Fichier | Ce qui est testé |
|---|---|
| `test_transform.py` | règles métier : batterie, autonomie, niveaux, disponibilité, rejets, doublons, statistiques |
| `test_extract.py`, `test_dott_api.py`, `test_weather_api.py` | appels aux sources et relances, réponses invalides |
| `test_load_postgres.py`, `test_load_cassandra.py` | chargeurs avec bases simulées |
| `test_run.py` | orchestration, statuts `success` / `partial` / `failed`, panne d'une base |
| `test_common_db.py` | configuration et connexions partagées, masquage du mot de passe |
| `test_api.py`, `test_repository.py`, `test_metrics.py` | API avec `TestClient` : filtres, 404, 422, 503, panne Cassandra, métriques |
| `test_frontend_api_client.py`, `test_frontend_charts.py`, `test_frontend_app.py` | dashboard : client HTTP, graphiques, page complète avec `streamlit.testing.AppTest` et une fausse API |

**Seule exclusion de couverture** : `starter/main.py`, script de démonstration du starter (affichage console,
sans logique applicative).

**Quality Gate SonarQube** `Urban Mobility` (Overall Code) : couverture < 80 % ou duplication > 2,9 % → échec, et
le pipeline Jenkins s'arrête avant toute construction d'image.

```powershell
pytest
```

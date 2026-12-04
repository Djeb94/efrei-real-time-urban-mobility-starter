# Dashboard métier : Streamlit

Tableau de bord de l'exploitant de la flotte. Il consomme **uniquement** l'API FastAPI (`API_URL`), sans aucune
donnée en dur ni accès direct aux bases.

| Fichier | Rôle |
|---|---|
| `app.py` | mise en page : filtres, KPI, onglets |
| `charts.py` | graphiques Plotly et carte Folium (fonctions pures, testées) |
| `api_client.py` | appels HTTP à l'API et conversion en DataFrame |
| `Dockerfile` | image `djeb94/urban-mobility-dashboard` |

## Contenu

- **8 KPI** sur la flotte entière : véhicules, disponibles, batterie moyenne, critiques, désactivés, réservés,
  autonomie moyenne, âge médian des données.
- **Filtres** (barre latérale) : batterie < 20 %, plages de batterie et d'autonomie, disponibilité, type de
  véhicule, période de l'historique.
- **Onglet Carte** : les véhicules filtrés, colorés par niveau de batterie ; un clic ouvre la fiche du véhicule
  et son historique.
- **Onglet Graphiques** : répartition par niveau de batterie, histogramme de l'autonomie, répartition par statut, et
  4 courbes sur la période (batterie moyenne, critiques, disponibles, température).
- **Onglet Batterie < 20 %** : les véhicules à recharger en priorité.
- **Actualisation** : vérification chaque minute, rechargement si une nouvelle collecte existe, bouton manuel.

Couleurs : critique `#dc3c3d`, faible `#f18a59`, correct `#0aac23`, inconnu `#9c9c9c`, toujours accompagnées d'un
libellé. Fond de carte © OpenStreetMap.

## Lancer en local

```powershell
$env:API_URL = "http://127.0.0.1:8000"; streamlit run frontend/app.py
```

Dans K3s : http://10.97.1.11:30501.

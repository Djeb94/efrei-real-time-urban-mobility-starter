# Supervision technique : Prometheus et Grafana (namespace `monitoring`)

Déploiement : `kubectl apply -k monitoring/` (après création du Secret `grafana-admin`, voir
[../docs/deploiement-kubernetes.md](../docs/deploiement-kubernetes.md), §5).

| Fichier | Rôle |
|---|---|
| `10-kube-state-metrics.yaml` | état des objets Kubernetes (pods prêts, StatefulSets, redémarrages) |
| `20-prometheus.yaml` | Prometheus (NodePort 30090), configuration de collecte et règles d'alerte |
| `30-grafana.yaml` | Grafana (NodePort 30300), datasource et dashboard provisionnés |
| `dashboards/urban-mobility.json` | dashboard *Urban Mobility - Supervision technique* |
| `kustomization.yaml` | assemble le tout |

**Cibles collectées** : Prometheus, kube-state-metrics, cAdvisor (CPU et mémoire des conteneurs, via le kubelet),
les pods de l'API (`/metrics`, découverts automatiquement).

**Dashboard** : disponibilité des services (pods prêts, nœuds Cassandra prêts sur 3, bases joignables, âge et
volume de la dernière collecte) ; trafic HTTP par route, latence p95, taux d'erreurs 5xx ; CPU, mémoire et
redémarrages par pod.

**Alertes** : `PodNonPret`, `CassandraNoeudIndisponible` (< 3 nœuds prêts), `CassandraInjoignableDepuisApi`,
`ApiInjoignable`, `IngestionEnRetard` (dernière collecte > 15 min), `MemoireProcheDeLaLimite`.

Ce n'est pas le dashboard métier : Grafana répond aux questions de l'équipe technique, le dashboard Streamlit à
celles de l'exploitant de la flotte.

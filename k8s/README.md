# Manifests Kubernetes (K3s, namespace `urban-mobility`)

| Fichier | Objets |
|---|---|
| `00-namespace.yaml` | Namespace |
| `01-configmap.yaml` | ConfigMap `app-config` : configuration non sensible |
| `secret.example.yaml.txt` | modèle de Secret, **non appliqué** (le vrai est créé hors Git) |
| `10-postgres.yaml` | StatefulSet + Service, PVC 2 Gi |
| `20-cassandra.yaml` | StatefulSet × 3 + Service headless, PVC 3 Gi par pod |
| `30-api.yaml` | Deployment × 2 + Service NodePort 30080 |
| `40-dashboard.yaml` | Deployment + Service NodePort 30501 |
| `50-etl-cronjob.yaml` | CronJob toutes les 5 minutes, `concurrencyPolicy: Forbid` |

Chaque conteneur a des *requests* / *limits*, s'exécute en non-root, et l'API comme le dashboard ont des probes
de *readiness* et de *liveness*. Mises à jour en `RollingUpdate` sans indisponibilité.

Déploiement, mise à jour, rollback : [../docs/deploiement-kubernetes.md](../docs/deploiement-kubernetes.md).

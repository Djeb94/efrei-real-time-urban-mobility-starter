# Déploiement Kubernetes (K3s dans `k8s-vm`)

## 1. Ressources

| Fichier | Objets | Rôle |
|---|---|---|
| `k8s/00-namespace.yaml` | Namespace `urban-mobility` | isole l'application |
| `k8s/01-configmap.yaml` | ConfigMap `app-config` | configuration non sensible (hôtes, keyspace, RF, CL) |
| `k8s/secret.example.yaml.txt` | modèle de Secret | **non appliqué** ; le vrai Secret est créé hors Git |
| `k8s/10-postgres.yaml` | StatefulSet + Service `postgres`, PVC 2 Gi | état courant |
| `k8s/20-cassandra.yaml` | StatefulSet ×3 + Service headless, PVC 3 Gi par pod | historique répliqué (RF = 3) |
| `k8s/30-api.yaml` | Deployment ×2 + Service NodePort 30080 | API FastAPI (stateless) |
| `k8s/40-dashboard.yaml` | Deployment + Service NodePort 30501 | dashboard Streamlit (stateless) |
| `k8s/50-etl-cronjob.yaml` | CronJob `*/5 * * * *` | collecte périodique |

Choix :

- **Deployments** pour l'API et le dashboard (sans état, remplaçables), **StatefulSets** pour les bases (identité
  et volume stables par pod).
- **Probes** : *readiness* sur `/api/health` (un pod dont la base est injoignable sort du Service) et *liveness* sur
  `/api/live` (redémarrer l'API ne réparerait pas une base en panne).
- **Requests / limits** CPU et mémoire sur chaque conteneur : l'ordonnanceur place les pods en connaissant leurs
  besoins, et un pod qui fuit en mémoire est tué au lieu d'asphyxier la VM.
- **Redémarrage** : `restartPolicy: Always` (défaut des Deployments/StatefulSets) ; `Never` + `backoffLimit: 1` pour
  le CronJob, dont `concurrencyPolicy: Forbid` empêche deux collectes simultanées.
- **Mise à jour sans coupure** : `RollingUpdate` avec `maxUnavailable: 0`, `maxSurge: 1`.
- **Sécurité** : conteneurs non-root (`runAsUser: 10001`), `allowPrivilegeEscalation: false`.

## 2. Premier déploiement (🖥️ Terminal `k8s-vm`, dossier du dépôt)

Prérequis : les images `djeb94/urban-mobility-{api,etl,dashboard}:latest` existent sur Docker Hub (publiées une
première fois à la main ou par un premier build Jenkins). Sinon les pods restent en `ImagePullBackOff`. Ensuite
seulement, les builds Jenkins peuvent faire `kubectl set image` sur des workloads qui existent.

```bash
kubectl apply -f k8s/00-namespace.yaml
kubectl -n urban-mobility create secret generic postgres-credentials \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -base64 24)"
kubectl apply --dry-run=server -f k8s/
kubectl apply -f k8s/
kubectl -n urban-mobility rollout status statefulset cassandra --timeout=600s
kubectl -n urban-mobility create job etl-init --from=cronjob/etl
kubectl -n urban-mobility logs -f job/etl-init
kubectl -n urban-mobility get pods,svc,pvc,endpoints -o wide
```

Accès : API `http://10.97.1.11:30080/docs`, dashboard `http://10.97.1.11:30501`.

## 3. Mise à jour

Automatique : chaque commit sur `dev` déclenche Jenkins, qui publie `djeb94/urban-mobility-*:<sha>` puis exécute
`kubectl set image` et `kubectl rollout status`. En cas d'échec du rollout, le pipeline exécute `rollout undo`.

Manuelle :

```bash
kubectl -n urban-mobility set image deployment/api api=djeb94/urban-mobility-api:<sha>
kubectl -n urban-mobility rollout status deployment/api
```

Une modification des manifests eux-mêmes (probes, ressources, ConfigMap) s'applique avec `kubectl apply -f k8s/`.

## 4. Retour à une version précédente (rollback)

```bash
kubectl -n urban-mobility rollout history deployment/api
kubectl -n urban-mobility rollout undo deployment/api
kubectl -n urban-mobility rollout undo deployment/api --to-revision=<N>
kubectl -n urban-mobility rollout status deployment/api
kubectl -n urban-mobility get deployment api -o jsonpath='{.spec.template.spec.containers[0].image}'
```

Les Deployments conservent 5 révisions (`revisionHistoryLimit: 5`). Un CronJob n'a pas d'historique de rollout :
on le ramène à une version précédente en réappliquant l'ancien tag
(`kubectl -n urban-mobility set image cronjob/etl etl=djeb94/urban-mobility-etl:<sha-précédent>`).
Chaque tag correspond à un commit : `git show <sha>` montre exactement le code déployé.

## 5. Monitoring

```bash
kubectl apply -f monitoring/00-namespace.yaml
kubectl -n monitoring create secret generic grafana-admin \
  --from-literal=GF_SECURITY_ADMIN_USER=admin \
  --from-literal=GF_SECURITY_ADMIN_PASSWORD="$(openssl rand -base64 18)"
kubectl apply -k monitoring/
kubectl -n monitoring get pods,svc
```

Prometheus `http://10.97.1.11:30090` (*Status → Targets*, *Alerts*), Grafana `http://10.97.1.11:30300`
(dossier *Urban Mobility*, dashboard *Supervision technique*). Mot de passe Grafana :
`kubectl -n monitoring get secret grafana-admin -o jsonpath='{.data.GF_SECURITY_ADMIN_PASSWORD}' | base64 -d`.

# Cassandra : réplication RF = 3 et niveaux de cohérence

## 1. Configuration

| Élément | Valeur | Où |
|---|---|---|
| Déploiement | StatefulSet `cassandra`, 3 réplicas (`cassandra-0`, `-1`, `-2`), un PVC de 3 Gi par pod | `k8s/20-cassandra.yaml` |
| Découverte | Service headless `cassandra` (`clusterIP: None`) : chaque pod a un nom DNS stable `cassandra-N.cassandra` | idem |
| Seed | `cassandra-0.cassandra.urban-mobility.svc.cluster.local` | idem |
| Topologie | `GossipingPropertyFileSnitch`, datacenter `datacenter1`, rack `rack1` | idem |
| Mémoire | `MAX_HEAP_SIZE=512M`, `HEAP_NEWSIZE=128M`, limite pod 1,5 Gi | idem |
| Keyspace applicatif | `mobility`, `NetworkTopologyStrategy`, `{'datacenter1': 3}` | créé par l'ETL (`CASSANDRA_REPLICATION_FACTOR=3`) |
| Keyspace de test | `consistency_lab`, même stratégie, RF = 3 | créé ci-dessous |
| Cohérence de l'application | `QUORUM` en écriture (ETL) et en lecture (API) | `k8s/01-configmap.yaml` |

### RF et niveau de cohérence : la différence

- **Le facteur de réplication (RF)** est une propriété **du keyspace** : *combien de copies* de chaque ligne existent
  dans le cluster. Avec RF = 3 et 3 nœuds, chaque nœud possède une copie de chaque ligne.
- **Le niveau de cohérence (CL)** est choisi **à chaque requête** : *combien de réplicas doivent répondre* pour que la
  lecture ou l'écriture soit considérée comme réussie. ONE = 1, QUORUM = ⌊RF/2⌋ + 1 = 2, ALL = 3.
- Une écriture est toujours **envoyée** à tous les réplicas vivants ; le CL fixe seulement le nombre d'accusés de
  réception attendus avant de répondre au client.
- **Règle de cohérence forte** : si `réplicas lus + réplicas écrits > RF`, une lecture voit forcément la dernière
  écriture. QUORUM + QUORUM (2 + 2 > 3) est fort ; ONE + ONE (1 + 1 ≤ 3) ne l'est pas.

## 2. Préparation (🖥️ Terminal `k8s-vm`)

```bash
alias cq='kubectl -n urban-mobility exec -i cassandra-0 -- cqlsh -e'
kubectl -n urban-mobility get pods -l app=cassandra -o wide
kubectl -n urban-mobility exec cassandra-0 -- nodetool status
```

Attendu : trois lignes `UN` (Up / Normal) dans `Datacenter: datacenter1`, chacune avec `Owns (effective) 100.0%`
(RF = 3 sur 3 nœuds).

```bash
cq "CREATE KEYSPACE IF NOT EXISTS consistency_lab WITH replication = {'class': 'NetworkTopologyStrategy', 'datacenter1': 3};"
cq "CREATE TABLE IF NOT EXISTS consistency_lab.events (id text PRIMARY KEY, value text, written_at timestamp);"
cq "DESCRIBE KEYSPACE consistency_lab;"
kubectl -n urban-mobility exec cassandra-0 -- nodetool getendpoints consistency_lab events s1
```

`getendpoints` liste les 3 adresses IP qui détiennent la clé `s1` : la réplication est effective sur 3 nœuds.

## 3. Scénarios

Pour chaque scénario, noter : commande, CL, état des nœuds (`nodetool status`), résultat, interprétation.

### Scénario 1 : cluster sain (3 nœuds UN)

```bash
for cl in ONE QUORUM ALL; do
  cq "CONSISTENCY $cl; INSERT INTO consistency_lab.events (id, value, written_at) VALUES ('s1-$cl', 'ok', toTimestamp(now())); SELECT * FROM consistency_lab.events WHERE id = 's1-$cl';"
done
```

| CL | Réponses requises | Attendu | Observé |
|---|---|---|---|
| ONE | 1 | écriture et lecture OK | OK : `s1-ONE` relue |
| QUORUM | 2 | OK | OK : `s1-QUORUM` relue |
| ALL | 3 | OK | OK : `s1-ALL` relue |

Interprétation : les 3 réplicas répondent, tous les niveaux sont satisfaits.

### Scénario 2 : un nœud indisponible

```bash
kubectl -n urban-mobility scale statefulset cassandra --replicas=2
kubectl -n urban-mobility exec cassandra-0 -- nodetool status
for cl in ONE QUORUM ALL; do
  cq "CONSISTENCY $cl; INSERT INTO consistency_lab.events (id, value, written_at) VALUES ('s2-$cl', 'un-noeud-en-moins', toTimestamp(now())); SELECT * FROM consistency_lab.events WHERE id = 's2-$cl';"
done
```

`scale` supprime le pod de plus haut indice (`cassandra-2`). Sans `nodetool decommission`, le nœud reste dans
l'anneau avec l'état **DN** (Down / Normal) : le cluster le considère comme temporairement absent, pas retiré.

| CL | Attendu | Observé |
|---|---|---|
| ONE | OK (1 réplica sur 2 vivants suffit) | OK |
| QUORUM | OK (2 réplicas vivants = quorum de 2) | OK |
| ALL | **Échec** `Unavailable: Cannot achieve consistency level ALL` (3 requis, 2 vivants) | **Échec** `Cannot achieve consistency level ALL`, `required_replicas: 3, alive_replicas: 2` |

Interprétation : QUORUM tolère la perte d'un nœud, ALL non. C'est pourquoi l'application utilise QUORUM.
Les écritures de ce scénario ont été stockées comme *hints* par le coordinateur pour `cassandra-2`.

### Scénario 3 : retour du nœud

```bash
kubectl -n urban-mobility scale statefulset cassandra --replicas=3
kubectl -n urban-mobility rollout status statefulset cassandra --timeout=300s
kubectl -n urban-mobility exec cassandra-0 -- nodetool status
kubectl -n urban-mobility exec -i cassandra-2 -- cqlsh -e "CONSISTENCY ONE; TRACING ON; SELECT * FROM consistency_lab.events WHERE id = 's2-QUORUM';"
kubectl -n urban-mobility exec cassandra-0 -- nodetool repair consistency_lab
cq "CONSISTENCY ALL; SELECT * FROM consistency_lab.events;"
```

| Vérification | Attendu | Observé |
|---|---|---|
| `nodetool status` | 3 × UN : `cassandra-2` a réintégré l'anneau avec **son PVC** (mêmes données, même identité) | 3 × UN ; `cassandra-2` change d'IP (`10.42.0.17` → `10.42.0.40`) mais garde son **Host ID** `815d2b70…` et son PVC `data-cassandra-2` |
| Lecture depuis `cassandra-2` | la ligne `s2-QUORUM` est présente (hints rejoués à son retour) | présente ; log du coordinateur : `Finished hinted handoff of file 815d2b70-….hints to endpoint /10.42.0.40` ; `nodetool listpendinghints` : aucun hint en attente |
| `nodetool repair` puis lecture ALL | toutes les lignes, 3 réplicas convergents | `Repair completed successfully` ; lecture ALL : 5 lignes (`s1-*`, `s2-ONE`, `s2-QUORUM`). `s2-ALL` n'existe pas : une écriture refusée en `Unavailable` n'est pas écrite |

Interprétation : le *hinted handoff* rejoue les écritures manquées (fenêtre de 3 h par défaut) ; `nodetool repair`
garantit la convergence complète (anti-entropie).

### Scénario 4 : deux nœuds indisponibles

```bash
kubectl -n urban-mobility scale statefulset cassandra --replicas=1
kubectl -n urban-mobility exec cassandra-0 -- nodetool status
for cl in ONE QUORUM ALL; do
  cq "CONSISTENCY $cl; INSERT INTO consistency_lab.events (id, value, written_at) VALUES ('s4-$cl', 'un-seul-noeud', toTimestamp(now())); SELECT * FROM consistency_lab.events WHERE id = 's4-$cl';"
done
kubectl -n urban-mobility logs job/$(kubectl -n urban-mobility get jobs -l app=etl --sort-by=.metadata.creationTimestamp -o name | tail -1 | cut -d/ -f2) | tail -5
kubectl -n urban-mobility scale statefulset cassandra --replicas=3
```

| CL | Attendu | Observé |
|---|---|---|
| ONE | OK (le seul réplica vivant suffit) | OK |
| QUORUM | **Échec** `Unavailable` (2 requis, 1 vivant) | **Échec** `required_replicas: 2, alive_replicas: 1` |
| ALL | **Échec** `Unavailable` (3 requis, 1 vivant) | **Échec** `required_replicas: 3, alive_replicas: 1` |

Effet sur l'application (observé, collecte `etl-s4` lancée pendant la panne) : l'ETL écrit en QUORUM, la collecte
passe en **`partial`** (`Échec de l'étape Cassandra … Cannot achieve consistency level QUORUM`, PostgreSQL chargé) ;
Grafana affiche *Nœuds Cassandra prêts* = 1. `/api/health` reste `ok` : il interroge `system.local`, table locale
du nœud, et indique donc que Cassandra est **joignable**, pas que le **quorum** est disponible. La perte de quorum se
lit dans le journal des collectes (`partial`) et dans Grafana. Au retour des 3 nœuds : 3 × UN, collectes `success`.

### Scénario 5 : cohérence des lectures selon les niveaux

Objectif : montrer qu'une lecture ONE peut renvoyer une valeur périmée, alors qu'une lecture QUORUM ne le peut pas.

```bash
cq "CONSISTENCY ALL; INSERT INTO consistency_lab.events (id, value, written_at) VALUES ('s5', 'v1', toTimestamp(now()));"
kubectl -n urban-mobility exec cassandra-0 -- nodetool disablehandoff
kubectl -n urban-mobility exec cassandra-1 -- nodetool disablehandoff
kubectl -n urban-mobility scale statefulset cassandra --replicas=2
cq "CONSISTENCY ONE; UPDATE consistency_lab.events SET value = 'v2' WHERE id = 's5';"
kubectl -n urban-mobility scale statefulset cassandra --replicas=3
kubectl -n urban-mobility rollout status statefulset cassandra --timeout=300s
kubectl -n urban-mobility exec -i cassandra-2 -- cqlsh -e "CONSISTENCY ONE; TRACING ON; SELECT value FROM consistency_lab.events WHERE id = 's5';"
kubectl -n urban-mobility exec -i cassandra-2 -- cqlsh -e "CONSISTENCY QUORUM; SELECT value FROM consistency_lab.events WHERE id = 's5';"
kubectl -n urban-mobility exec -i cassandra-2 -- cqlsh -e "CONSISTENCY ONE; SELECT value FROM consistency_lab.events WHERE id = 's5';"
kubectl -n urban-mobility exec cassandra-0 -- nodetool enablehandoff
kubectl -n urban-mobility exec cassandra-1 -- nodetool enablehandoff
```

Les *hints* sont désactivés pour que `cassandra-2` revienne **sans** la valeur `v2`.

| Lecture | Attendu | Observé |
|---|---|---|
| ONE depuis `cassandra-2` | `v1` possible (périmée) si la trace montre que `cassandra-2` a répondu seul | 3 lectures : `v2`, **`v1`**, `v2`. La lecture `v1` a été servie par `cassandra-2` (`10.42.0.45`) seul ; les autres par un autre réplica (le *dynamic snitch* choisit le réplica) |
| QUORUM | `v2` : 2 réplicas comparés, le plus récent (horodatage) gagne, et la **read repair** corrige `cassandra-2` | `v2` ; trace : `Digest mismatch` puis `Sending read-repair-mutation to /10.42.0.45` |
| ONE à nouveau | `v2` : la read repair a fait converger le réplica | `v2` à chaque lecture, y compris servie par `cassandra-2` |

Interprétation : écrire en ONE et lire en ONE ne garantit pas de lire sa dernière écriture (1 + 1 ≤ 3).
QUORUM/QUORUM (2 + 2 > 3) le garantit, au prix d'une disponibilité moindre (scénario 4).
Les niveaux de cohérence ne remplacent pas une stratégie applicative : Cassandra résout les conflits par
*last write wins* (horodatage), il n'y a ni verrou ni transaction entre lignes.

## 4. Observation réelle au premier déploiement

Lors du premier `kubectl apply`, le CronJob a lancé une collecte (job `etl-29940010`, 04/12/2026 16:10 UTC) alors que
seul `cassandra-0` était démarré (`OrderedReady`) :

```text
WARNING  Server warning: Your replication factor 3 for keyspace mobility is higher than the number of nodes 1 for datacenter datacenter1
ERROR    Échec de l'étape Cassandra : … Unavailable … Cannot achieve consistency level QUORUM … 'required_replicas': 2, 'alive_replicas': 1
INFO     Collecte 2026-12-04T16:10:24.997486+00:00 terminée : partial
```

C'est le scénario 4 en conditions réelles : le keyspace RF = 3 est créé, QUORUM refuse d'écrire faute de réplicas,
PostgreSQL est tout de même chargé et l'écart est tracé dans `ingestion_runs`. Trois minutes plus tard, avec
3 nœuds UN, la collecte suivante (`etl-init`) est en `success`.

## 5. Nettoyage

```bash
kubectl -n urban-mobility scale statefulset cassandra --replicas=3
cq "DROP KEYSPACE IF EXISTS consistency_lab;"
```

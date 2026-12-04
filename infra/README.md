# Infrastructure : deux VM (intégration et cluster)

L'intégration continue et le cluster Kubernetes tournent dans **deux VM Ubuntu 24.04** créées avec
**Multipass** sur le PC hôte (Windows 11 Pro). Le PC ne sert qu'au développement.

| VM | Rôle | Contenu | RAM / vCPU / disque |
|---|---|---|---|
| `ci-vm` | intégration : tester, analyser, construire, publier, déployer | Docker, Jenkins (8080), SonarQube en conteneur (9000), kubectl | 5 Go / 3 / 30 Go |
| `k8s-vm` | exécution : le « serveur distant » | K3s : application (NodePorts 30080, 30501), Cassandra ×3, Prometheus (30090), Grafana (30300) | 7 Go / 4 / 40 Go |

Séparer les deux reproduit une organisation réelle : le serveur d'intégration déploie sur un cluster **distant**
à travers le réseau, avec un kubeconfig fourni comme credential, et la charge des builds (Docker, SonarQube)
n'impacte pas l'application en production.

## 1. Réseau

Multipass 1.17 (pilote `hcs`, Host Compute Service de Windows) fournit trois switches virtuels
« Multipass vNetwork (zone1/2/3) » (`10.97.0.0/24`, `10.97.1.0/24`, `10.97.2.0/24`, le PC en `.1`).
Chaque VM a deux cartes :

- **`eth0` sur zone1** (DHCP) : accès Internet (GitHub, Docker Hub, API Dott, Open-Meteo). Son adresse peut
  changer d'un démarrage à l'autre ;
- **`priv0` sur zone2**, adresse **fixe** posée par cloud-init ([cloud-init/](cloud-init/)) : le PC et les deux VM
  se joignent toujours aux mêmes adresses, ce qui garde valides le certificat K3s et le kubeconfig de Jenkins.

| Machine | Adresse fixe |
|---|---|
| PC | `10.97.1.1` |
| `ci-vm` (`CI_IP`) | `10.97.1.10` |
| `k8s-vm` (`K8S_IP`) | `10.97.1.11` |

Les scripts `setup-*.sh` cherchent l'adresse commençant par `10.97.1.` (variable `PRIVATE_PREFIX`).

## 2. Créer les VM (PC hôte, PowerShell, dossier du dépôt)

Multipass n'avait pas pu démarrer sur le premier PC (Windows 10 Famille) ; sur Windows 11 Pro il fonctionne
sans activer Hyper-V. Installation : `winget install --id Canonical.Multipass -e`. Fermer Docker Desktop et les
applications gourmandes : les deux VM réservent 12 Go.

```powershell
ssh-keygen -t ed25519 -f "$HOME\.ssh\id_ed25519" -C "pc-fixe"
multipass launch 24.04 --name k8s-vm --cpus 4 --memory 7G --disk 40G --zone zone1 --network "name=Multipass vNetwork (zone2),mode=manual,mac=52:54:00:56:00:11" --cloud-init infra\cloud-init\k8s-vm.yaml
multipass launch 24.04 --name ci-vm --cpus 3 --memory 5G --disk 30G --zone zone1 --network "name=Multipass vNetwork (zone2),mode=manual,mac=52:54:00:56:00:10" --cloud-init infra\cloud-init\ci-vm.yaml
foreach ($vm in 'k8s-vm','ci-vm') {
    multipass transfer "$HOME\.ssh\id_ed25519.pub" "${vm}:/home/ubuntu/pc.pub"
    multipass exec $vm -- bash -c "cat ~/pc.pub >> ~/.ssh/authorized_keys && rm ~/pc.pub"
}
multipass restart k8s-vm ci-vm
ssh ubuntu@10.97.1.11 "hostname; ip -4 -br addr; ping -c2 10.97.1.10"
ssh ubuntu@10.97.1.10 "hostname; ip -4 -br addr; ping -c2 10.97.1.11"
```

- La 2ᵉ carte est en `mode=manual` avec une **MAC fixe** : cloud-init écrit `/etc/netplan/60-private.yaml`, qui
  reconnaît la carte par sa MAC, la nomme `priv0` et lui donne son adresse.
- Ce fichier est appliqué au **redémarrage** et non à chaud : un `netplan apply` pendant le premier démarrage
  relance le DHCP de `eth0`, la VM change d'adresse et `multipass launch` échoue en *timeout*.
- Le nom `priv0` est stable : `setup-k8s.sh` le transmet à K3s (`--flannel-iface`), il ne doit pas changer.
- Accès : `ssh ubuntu@10.97.1.10` (ci-vm) et `ssh ubuntu@10.97.1.11` (k8s-vm), avec la clé du PC.

## 3. Installer le cluster (k8s-vm)

```bash
ssh ubuntu@K8S_IP
git clone https://github.com/Djeb94/efrei-real-time-urban-mobility-starter.git
cd efrei-real-time-urban-mobility-starter && git checkout dev
sudo bash infra/setup-k8s.sh
```

K3s est installé sans Traefik (économie de RAM), annoncé sur l'adresse du réseau privé (`--node-ip`) et son
certificat inclut cette adresse (`--tls-san`) pour accepter les connexions venant de `ci-vm`.
Le script produit `/home/ubuntu/kubeconfig-remote.yaml`, qui pointe vers `https://K8S_IP:6443`.
Déployer ensuite l'application et le monitoring : [../docs/deploiement-kubernetes.md](../docs/deploiement-kubernetes.md).

## 4. Installer l'intégration (ci-vm)

```bash
ssh ubuntu@CI_IP
git clone https://github.com/Djeb94/efrei-real-time-urban-mobility-starter.git
cd efrei-real-time-urban-mobility-starter && git checkout dev
sudo bash infra/setup-ci.sh
```

Copie du kubeconfig distant, depuis le PC (seul à avoir une clé SSH vers les deux VM ; `-3` fait transiter le
fichier par le PC sans l'y écrire) :

```powershell
scp -3 ubuntu@10.97.1.11:kubeconfig-remote.yaml ubuntu@10.97.1.10:kubeconfig-remote.yaml
```

Puis dans `ci-vm` :

```bash
chmod 600 ~/kubeconfig-remote.yaml
KUBECONFIG=~/kubeconfig-remote.yaml kubectl get nodes
```

La dernière commande doit lister le nœud `k8s-vm` : `ci-vm` pilote bien le cluster distant.

## 5. SonarQube (`http://CI_IP:9000`)

1. Connexion `admin` / `admin`, changer le mot de passe.
2. **Quality Gate** → *Create* `Urban Mobility` avec, sur **Overall Code** :
   - Coverage **is less than 80** → échec ;
   - Duplicated Lines (%) **is greater than 2.9** → échec (le seuil demandé est strictement inférieur à 3 %).
   Le définir **par défaut** (*Set as Default*).
3. *My Account → Security* : générer un token de type **Global Analysis Token**. Le copier (il ne sera plus affiché).

## 6. Jenkins (`http://CI_IP:8080`)

1. Mot de passe initial : `sudo cat /var/lib/jenkins/secrets/initialAdminPassword`, puis *Install suggested plugins*.
2. Plugins supplémentaires : **SonarQube Scanner**, **Pipeline: Stage View** (*Git*, *Credentials Binding*, *JUnit*
   et *Timestamper* font partie des plugins suggérés).
3. **Credentials** (*Manage Jenkins → Credentials → System → Global*), aucune valeur n'est versionnée :

| ID | Type | Contenu |
|---|---|---|
| `dockerhub` | Username with password | utilisateur `djeb94` + **Access Token** Docker Hub (Read & Write) |
| `sonar-token` | Secret text | token SonarQube de l'étape 5 |
| `kubeconfig` | Secret file | fichier `kubeconfig-remote.yaml` récupéré depuis `k8s-vm` |

4. *Manage Jenkins → System* :
   - *SonarQube servers* : nom **`sonarqube`**, URL `http://localhost:9000`, token `sonar-token` ;
   - *Global properties → Environment variables* : **`K8S_HOST`** = adresse de `k8s-vm` (utilisée par l'étape
     *Vérification* pour appeler les NodePorts ; ce n'est pas un secret mais elle dépend de l'installation).
5. *New Item* → **Pipeline** `urban-mobility` → *Pipeline script from SCM* → Git
   `https://github.com/Djeb94/efrei-real-time-urban-mobility-starter.git`, branche `*/dev`, script `Jenkinsfile`.
   Le déclencheur *Poll SCM* (`H/2 * * * *`) est déclaré dans le `Jenkinsfile` : il est activé au premier build manuel.

## 7. Pourquoi ces choix

- **Poll SCM** plutôt qu'un webhook : GitHub ne peut pas joindre une VM sans adresse publique ; Jenkins interroge
  donc GitHub toutes les 2 minutes.
- **Tests dans `python:3.11-slim`** : Ubuntu 24.04 fournit Python 3.12, les images de production utilisent 3.11.
  Tester dans la même image de base garantit le même comportement.
- **Scanner SonarQube en conteneur** avec `sonar.qualitygate.wait=true` : le scanner attend le verdict du Quality Gate
  et échoue s'il est rouge, ce qui arrête le pipeline avant toute construction d'image (pas de webhook à configurer).
- **Images taguées avec le SHA court du commit** + `latest` : chaque version déployée est reliée à un commit précis.

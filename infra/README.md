# Infrastructure : deux VM (intégration et cluster)

L'intégration continue et le cluster Kubernetes tournent dans **deux VM Ubuntu Server 24.04** créées avec
VirtualBox. Le PC hôte ne sert qu'au développement.

| VM | Rôle | Contenu | RAM / vCPU / disque |
|---|---|---|---|
| `ci-vm` | intégration : tester, analyser, construire, publier, déployer | Docker, Jenkins (8080), SonarQube en conteneur (9000), kubectl | 4,5 Go / 2 / 30 Go |
| `k8s-vm` | exécution : le « serveur distant » | K3s : application (NodePorts 30080, 30501), Cassandra ×3, Prometheus (30090), Grafana (30300) | 7 Go / 3 / 40 Go |

Séparer les deux reproduit une organisation réelle : le serveur d'intégration déploie sur un cluster **distant**
à travers le réseau, avec un kubeconfig fourni comme credential, et la charge des builds (Docker, SonarQube)
n'impacte pas l'application en production.

## 1. Réseau

Chaque VM a deux cartes :

- **NAT** : accès Internet (GitHub, Docker Hub, API Dott, Open-Meteo) ;
- **réseau privé hôte** `192.168.56.0/24` (DHCP `.101` à `.254`) : le PC et les deux VM se joignent à des
  adresses stables, quel que soit le réseau Wi-Fi. Dans la suite, `CI_IP` et `K8S_IP` désignent ces adresses.

## 2. Créer les VM (PC hôte Windows, VirtualBox 7)

Multipass 1.17 n'a pas pu démarrer son service sur Windows 10 Famille (pilote `hcs`) ; les VM sont donc créées
directement avec VirtualBox. Image : `ubuntu-24.04.5-live-server-amd64.iso` (https://releases.ubuntu.com/24.04/).
Docker Desktop doit être fermé (mémoire).

```powershell
$vb  = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
$iso = (Get-ChildItem "$HOME\Downloads" -Filter "ubuntu-24.04*-live-server-amd64.iso" | Select-Object -First 1).FullName
$vms = @(@("ci-vm", 4608, 2, 30720), @("k8s-vm", 7168, 3, 40960))
foreach ($v in $vms) {
    $name, $ram, $cpus, $disk = $v
    $vdi = "$HOME\VirtualBox VMs\$name\$name.vdi"
    & $vb createvm --name $name --ostype Ubuntu_64 --register
    & $vb modifyvm $name --memory $ram --cpus $cpus --nic1 nat --nic2 hostonly --hostonlyadapter2 "VirtualBox Host-Only Ethernet Adapter" --graphicscontroller vmsvga --vram 16 --audio-enabled off
    & $vb createmedium disk --filename $vdi --size $disk
    & $vb storagectl $name --name SATA --add sata --controller IntelAhci
    & $vb storageattach $name --storagectl SATA --port 0 --device 0 --type hdd --medium $vdi
    & $vb storageattach $name --storagectl SATA --port 1 --device 0 --type dvddrive --medium $iso
    & $vb startvm $name
}
```

Installation d'Ubuntu Server dans chaque fenêtre : clavier français, *Ubuntu Server*, disque entier **sans LVM**,
utilisateur `ubuntu`, nom `ci-vm` ou `k8s-vm`, **OpenSSH server** coché, aucun snap. Noter l'adresse
`192.168.56.x` affichée pour `enp0s8`.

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
scp ubuntu@K8S_IP:kubeconfig-remote.yaml ~/kubeconfig-remote.yaml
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

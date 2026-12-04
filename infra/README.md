# Infrastructure : VM, Jenkins, SonarQube et K3s

Toute la chaîne CI/CD et le cluster Kubernetes tournent dans **une seule VM Ubuntu 24.04** créée avec Multipass.
Le PC hôte ne sert qu'au développement.

| Service | Où | Port |
|---|---|---|
| Jenkins | paquet système dans la VM | 8080 |
| SonarQube Community | conteneur Docker dans la VM | 9000 |
| K3s (Kubernetes) | service système dans la VM | API 6443 |
| API (NodePort) | pod K3s | 30080 |
| Dashboard (NodePort) | pod K3s | 30501 |

## 1. Créer la VM (PC hôte)

```powershell
multipass launch 24.04 --name urban-vm --cpus 4 --memory 12G --disk 60G
multipass list
```

`multipass list` donne l'adresse IP de la VM (`VM_IP` ci-dessous).

## 2. Installer les outils (dans la VM)

```bash
multipass shell urban-vm
git clone https://github.com/Djeb94/efrei-real-time-urban-mobility-starter.git
cd efrei-real-time-urban-mobility-starter && git checkout dev
sudo bash infra/setup-vm.sh
```

Le script installe Docker, applique `vm.max_map_count=524288` (exigé par l'Elasticsearch embarqué de SonarQube),
démarre SonarQube en conteneur, installe Jenkins (ajouté au groupe `docker`) et K3s (sans Traefik).

## 3. SonarQube (`http://VM_IP:9000`)

1. Connexion `admin` / `admin`, changer le mot de passe.
2. **Quality Gate** → *Create* `Urban Mobility` avec, sur **Overall Code** :
   - Coverage **is less than 80** → échec ;
   - Duplicated Lines (%) **is greater than 2.9** → échec (le seuil demandé est strictement inférieur à 3 %).
   Le définir **par défaut** (*Set as Default*).
3. *My Account → Security* : générer un token de type **Global Analysis Token**. Le copier (il ne sera plus affiché).

## 4. Jenkins (`http://VM_IP:8080`)

1. Mot de passe initial : `sudo cat /var/lib/jenkins/secrets/initialAdminPassword`, puis *Install suggested plugins*.
2. Plugins supplémentaires : **SonarQube Scanner**, **Pipeline: Stage View** (les plugins *Git*, *Credentials Binding*,
   *JUnit* et *Timestamper* font partie des plugins suggérés).
3. **Credentials** (*Manage Jenkins → Credentials → System → Global*), aucune valeur n'est versionnée :

| ID | Type | Contenu |
|---|---|---|
| `dockerhub` | Username with password | utilisateur `djeb94` + **Access Token** Docker Hub (Read & Write) |
| `sonar-token` | Secret text | token SonarQube de l'étape 3 |
| `kubeconfig` | Secret file | fichier `/home/ubuntu/.kube/config` de la VM |

4. *Manage Jenkins → System → SonarQube servers* : nom **`sonarqube`**, URL `http://localhost:9000`,
   token `sonar-token`.
5. *New Item* → **Pipeline** `urban-mobility` → *Pipeline script from SCM* → Git
   `https://github.com/Djeb94/efrei-real-time-urban-mobility-starter.git`, branche `*/dev`, script `Jenkinsfile`.
   Le déclencheur *Poll SCM* (`H/2 * * * *`) est déclaré dans le `Jenkinsfile` : il est activé au premier build manuel.

## 5. Pourquoi ces choix

- **Poll SCM** plutôt qu'un webhook : GitHub ne peut pas joindre une VM sans adresse publique ; Jenkins interroge donc
  GitHub toutes les 2 minutes.
- **Tests dans `python:3.11-slim`** : Ubuntu 24.04 fournit Python 3.12, les images de production utilisent 3.11.
  Tester dans la même image de base garantit le même comportement.
- **Scanner SonarQube en conteneur** avec `sonar.qualitygate.wait=true` : le scanner attend le verdict du Quality Gate
  et échoue s'il est rouge, ce qui arrête le pipeline avant toute construction d'image (pas de webhook à configurer).
- **Images taguées avec le SHA court du commit** + `latest` : chaque version déployée est reliée à un commit précis.

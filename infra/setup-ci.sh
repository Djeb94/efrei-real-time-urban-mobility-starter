#!/usr/bin/env bash
# VM d'intégration (ci-vm) : Docker, SonarQube (conteneur), Jenkins et kubectl.
# Usage (dans ci-vm) : sudo bash infra/setup-ci.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Lancer avec sudo : sudo bash infra/setup-ci.sh" >&2
    exit 1
fi

step() { echo -e "\n=== $* ==="; }

step "Paquets de base"
apt-get update -q
apt-get install -y -q ca-certificates curl git gnupg fontconfig openjdk-21-jre-headless docker.io docker-compose-v2

step "Docker"
systemctl enable --now docker

step "Réglages noyau requis par SonarQube (Elasticsearch)"
cat > /etc/sysctl.d/99-sonarqube.conf <<'EOF'
vm.max_map_count=524288
fs.file-max=131072
EOF
sysctl --system > /dev/null

step "SonarQube Community sur le port 9000"
if ! docker ps -a --format '{{.Names}}' | grep -qx sonarqube; then
    docker run -d --name sonarqube --restart unless-stopped -p 9000:9000 \
        -v sonarqube_data:/opt/sonarqube/data \
        -v sonarqube_extensions:/opt/sonarqube/extensions \
        -v sonarqube_logs:/opt/sonarqube/logs \
        sonarqube:community
fi

step "Jenkins (dépôt officiel) sur le port 8080"
curl -fsSL https://pkg.jenkins.io/debian-stable/jenkins.io-2023.key -o /usr/share/keyrings/jenkins-keyring.asc
echo "deb [signed-by=/usr/share/keyrings/jenkins-keyring.asc] https://pkg.jenkins.io/debian-stable binary/" \
    > /etc/apt/sources.list.d/jenkins.list
apt-get update -q
apt-get install -y -q jenkins
usermod -aG docker jenkins
systemctl restart jenkins

step "kubectl (dépôt officiel Kubernetes v1.37)"
curl -fsSL https://pkgs.k8s.io/core:/stable:/v1.37/deb/Release.key | gpg --dearmor --yes -o /usr/share/keyrings/kubernetes.gpg
echo "deb [signed-by=/usr/share/keyrings/kubernetes.gpg] https://pkgs.k8s.io/core:/stable:/v1.37/deb/ /" \
    > /etc/apt/sources.list.d/kubernetes.list
apt-get update -q
apt-get install -y -q kubectl

step "Terminé"
PRIVATE_PREFIX="${PRIVATE_PREFIX:-10.97.1.}"   # réseau privé fixe (infra/cloud-init)
IP=$(hostname -I | tr ' ' '\n' | awk -v p="$PRIVATE_PREFIX" 'index($0, p) == 1' | head -1)
echo "Jenkins   : http://${IP}:8080  (mot de passe initial : sudo cat /var/lib/jenkins/secrets/initialAdminPassword)"
echo "SonarQube : http://${IP}:9000  (premier login admin/admin, à changer ; démarrage ~2 min)"

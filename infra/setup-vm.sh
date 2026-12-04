#!/usr/bin/env bash
# Installe dans la VM Ubuntu 24.04 : Docker, SonarQube (conteneur), Jenkins et K3s.
# Usage (dans la VM) : sudo bash infra/setup-vm.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Lancer avec sudo : sudo bash infra/setup-vm.sh" >&2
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

step "SonarQube (Community) sur le port 9000"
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

step "K3s (Kubernetes léger), sans Traefik pour économiser la RAM"
if ! command -v k3s > /dev/null; then
    curl -sfL https://get.k3s.io | INSTALL_K3S_EXEC="--disable traefik --write-kubeconfig-mode 600" sh -
fi
mkdir -p /home/ubuntu/.kube
cp /etc/rancher/k3s/k3s.yaml /home/ubuntu/.kube/config
chown -R ubuntu:ubuntu /home/ubuntu/.kube
chmod 600 /home/ubuntu/.kube/config

step "Terminé"
echo "Jenkins    : http://$(hostname -I | awk '{print $1}'):8080"
echo "SonarQube  : http://$(hostname -I | awk '{print $1}'):9000 (premier login admin/admin, à changer)"
echo "Mot de passe initial Jenkins : sudo cat /var/lib/jenkins/secrets/initialAdminPassword"
echo "Kubeconfig pour le credential Jenkins 'kubeconfig' : /home/ubuntu/.kube/config"
kubectl get nodes

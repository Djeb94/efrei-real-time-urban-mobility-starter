#!/usr/bin/env bash
# VM cluster (k8s-vm) : K3s joignable depuis ci-vm via le réseau privé hôte.
# Usage (dans k8s-vm) : sudo bash infra/setup-k8s.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Lancer avec sudo : sudo bash infra/setup-k8s.sh" >&2
    exit 1
fi

PRIVATE_PREFIX="${PRIVATE_PREFIX:-10.97.1.}"   # réseau privé fixe (infra/cloud-init)
NODE_IP=$(hostname -I | tr ' ' '\n' | awk -v p="$PRIVATE_PREFIX" 'index($0, p) == 1' | head -1)
IFACE=$(ip -o -4 addr show | awk -v ip="$NODE_IP" '$4 ~ "^"ip"/" {print $2}')
if [[ -z "$NODE_IP" || -z "$IFACE" ]]; then
    echo "Aucune adresse ${PRIVATE_PREFIX}x : vérifier la carte réseau privée de la VM." >&2
    exit 1
fi
echo "Adresse du nœud : $NODE_IP ($IFACE)"

echo "=== K3s, sans Traefik, annoncé sur le réseau privé et certifié pour cette adresse ==="
if ! command -v k3s > /dev/null; then
    curl -sfL https://get.k3s.io | INSTALL_K3S_EXEC="--disable traefik --node-ip $NODE_IP --flannel-iface $IFACE --tls-san $NODE_IP --write-kubeconfig-mode 600" sh -
fi

echo "=== Kubeconfigs ==="
mkdir -p /home/ubuntu/.kube
cp /etc/rancher/k3s/k3s.yaml /home/ubuntu/.kube/config
sed "s#https://127.0.0.1:6443#https://${NODE_IP}:6443#" /etc/rancher/k3s/k3s.yaml > /home/ubuntu/kubeconfig-remote.yaml
chown -R ubuntu:ubuntu /home/ubuntu/.kube /home/ubuntu/kubeconfig-remote.yaml
chmod 600 /home/ubuntu/.kube/config /home/ubuntu/kubeconfig-remote.yaml
grep -q 'KUBECONFIG=' /home/ubuntu/.bashrc || echo 'export KUBECONFIG=$HOME/.kube/config' >> /home/ubuntu/.bashrc

kubectl get nodes -o wide
echo "Kubeconfig distant (credential Jenkins 'kubeconfig') : /home/ubuntu/kubeconfig-remote.yaml"
echo "NodePorts : API http://${NODE_IP}:30080 · dashboard :30501 · Prometheus :30090 · Grafana :30300"

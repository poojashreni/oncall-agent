#!/usr/bin/env bash
# Build the shop image and start the shop on the local Kubernetes. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."

# Always name the cluster, so this can never touch another one by accident.
kube() { kubectl --context "${KUBE_CONTEXT:-orbstack}" "$@"; }

docker build -q -t oncall-shop:v1 -f docker/shop.Dockerfile .

kube create namespace shop --dry-run=client -o yaml | kube apply -f -
kube -n shop create configmap shop-db-init --from-file=db/init.sql --dry-run=client -o yaml |
  kube apply -f -
if ! kube -n shop get secret shop-db >/dev/null 2>&1; then
  # A random password, made once and kept only inside the cluster.
  openssl rand -hex 16 | tr -d '\n' |
    kube -n shop create secret generic shop-db --from-file=password=/dev/stdin
fi
kube apply -f k8s/shop/
for name in db catalog orders storefront traffic; do
  kube -n shop rollout status "deployment/$name" --timeout=90s
done

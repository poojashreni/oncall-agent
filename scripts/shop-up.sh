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
# Each service has its own copy of the password.
for name in catalog orders; do
  kube -n shop get secret shop-db -o 'jsonpath={.data.password}' | base64 -d |
    kube -n shop create secret generic "$name-db" --from-file=password=/dev/stdin \
      --dry-run=client -o yaml | kube apply -f -
done
kube apply -f k8s/shop/
# The tag stays v1, so tell Kubernetes when the image behind it changed. Same image: no restart.
image_id=$(docker image inspect -f '{{.Id}}' oncall-shop:v1)
for name in catalog orders storefront traffic; do
  kube -n shop patch deployment "$name" -p \
    "{\"spec\":{\"template\":{\"metadata\":{\"annotations\":{\"image-id\":\"$image_id\"}}}}}"
done
for name in db catalog orders storefront traffic; do
  kube -n shop rollout status "deployment/$name" --timeout=90s
done

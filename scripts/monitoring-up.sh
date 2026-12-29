#!/usr/bin/env bash
# Start Prometheus and Jaeger on the local Kubernetes. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."
kube() { kubectl --context "${KUBE_CONTEXT:-orbstack}" "$@"; }

kube create namespace monitoring --dry-run=client -o yaml | kube apply -f -
kube apply -f k8s/monitoring/
for name in prometheus jaeger; do
  kube -n monitoring rollout status "deployment/$name" --timeout=120s
done

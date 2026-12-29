#!/usr/bin/env bash
# Remove the shop from the local Kubernetes, including its demo data.
set -euo pipefail
kubectl --context "${KUBE_CONTEXT:-orbstack}" delete namespace shop --ignore-not-found

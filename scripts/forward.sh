#!/usr/bin/env bash
# Open the shop (8080), Prometheus (9090) and Jaeger (16686) on this Mac only. Ctrl+C to close.
set -uo pipefail

# kubectl only notices that a pod was replaced when somebody uses the connection. So knock every
# 2 seconds, on an address that is not counted as traffic, and open a new connection if needed.
forward() { # namespace, service, local port, port in the cluster, path to knock on
  trap 'kill "${pid:-}" 2>/dev/null; exit' TERM INT
  while true; do
    kubectl --context "${KUBE_CONTEXT:-orbstack}" -n "$1" port-forward "svc/$2" "$3:$4" >/dev/null 2>&1 &
    pid=$!
    sleep 1
    while kill -0 "$pid" 2>/dev/null; do
      curl -s -o /dev/null -m 2 "http://127.0.0.1:$3$5"
      sleep 2
    done
  done
}

trap 'kill $(jobs -p) 2>/dev/null' EXIT
trap exit INT TERM
forward shop storefront 8080 8000 /healthz &
forward monitoring prometheus 9090 9090 /-/ready &
forward monitoring jaeger 16686 16686 / &
echo "shop http://localhost:8080/products | metrics http://localhost:9090 | traces http://localhost:16686"
wait

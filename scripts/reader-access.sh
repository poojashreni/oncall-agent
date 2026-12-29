#!/usr/bin/env bash
# Create the read-only account and save a token for it, valid for 24 hours. Run again to renew.
set -euo pipefail
cd "$(dirname "$0")/.."
context="${KUBE_CONTEXT:-orbstack}"
kube() { kubectl --context "$context" "$@"; }

kube apply -f k8s/access/
umask 077 # only this user may read the file
mkdir -p .access
{
  kube config view --raw --minify -o jsonpath='{.clusters[0].cluster.server}{"\n"}{.clusters[0].cluster.certificate-authority-data}{"\n"}'
  kube -n monitoring create token oncall-reader --duration=24h
} | python3 -c '
import json, sys
server, ca, token = sys.stdin.read().split()
json.dump({"server": server, "ca": ca, "token": token}, open(".access/reader.json", "w"))
'
echo "saved .access/reader.json"

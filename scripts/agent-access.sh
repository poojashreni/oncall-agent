#!/usr/bin/env bash
# Create the two accounts (reader for the MCP server, fixer for approved fixes) and save a token
# for each, valid for 24 hours. Run again to renew.
set -euo pipefail
cd "$(dirname "$0")/.."
context="${KUBE_CONTEXT:-orbstack}"
kube() { kubectl --context "$context" "$@"; }

kube apply -f k8s/access/
umask 077 # only this user may read the files
mkdir -p .access
for name in reader fixer; do
  {
    kube config view --raw --minify -o jsonpath='{.clusters[0].cluster.server}{"\n"}{.clusters[0].cluster.certificate-authority-data}{"\n"}'
    kube -n monitoring create token "oncall-$name" --duration=24h
  } | python3 -c '
import json, sys
server, ca, token = sys.stdin.read().split()
json.dump({"server": server, "ca": ca, "token": token}, open(sys.argv[1], "w"))
' ".access/$name.json"
  echo "saved .access/$name.json"
done

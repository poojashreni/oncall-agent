"""Talks to the cluster and looks at the shop the way a customer does."""

import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

ROOT = Path(__file__).parents[1]
CONTEXT = os.environ.get("KUBE_CONTEXT", "orbstack")
SERVICES_WITH_DATABASE = ("catalog", "orders")
NORMAL_SECONDS = 0.5


@dataclass(frozen=True)
class Probe:
    """What a customer gets right now. Status 0 means no answer at all."""

    browse: int
    checkout: int
    browse_seconds: float

    @property
    def good(self) -> bool:
        return self.browse == 200 and self.checkout == 201 and self.browse_seconds < NORMAL_SECONDS


def kubectl(*args: str, stdin: str | None = None) -> str:
    command = ["kubectl", "--context", CONTEXT, "-n", "shop", *args]
    result = subprocess.run(command, input=stdin, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"kubectl {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def probe() -> Probe:
    """Visit the shop through a short-lived connection on a free port."""
    command = ["kubectl", "--context", CONTEXT, "-n", "shop"]
    forward = subprocess.Popen(
        [*command, "port-forward", "svc/storefront", ":8000"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        line = forward.stdout.readline()  # "Forwarding from 127.0.0.1:50123 -> 8000"
        if "127.0.0.1:" not in line:
            return Probe(0, 0, 0.0)
        port = line.split("127.0.0.1:")[1].split()[0]
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=8) as client:
            start = time.perf_counter()
            browse = _status(client, "GET", "/products")
            seconds = time.perf_counter() - start
            order = {"product_id": 1, "quantity": 1}
            return Probe(browse, _status(client, "POST", "/checkout", json=order), seconds)
    finally:
        forward.terminate()
        forward.wait()


def _status(client: httpx.Client, method: str, path: str, **kwargs) -> int:
    try:
        return client.request(method, path, **kwargs).status_code
    except httpx.HTTPError:
        return 0


def is_healthy() -> bool:
    """Every deployment runs its one copy, and three visits in a row go well."""
    for deployment in json.loads(kubectl("get", "deployments", "-o", "json"))["items"]:
        status = deployment["status"]
        if deployment["spec"]["replicas"] != 1 or status.get("readyReplicas") != 1:
            return False
        if status.get("observedGeneration") != deployment["metadata"]["generation"]:
            return False
        if status.get("updatedReplicas") != 1:
            return False
    return all(probe().good for _ in range(3))


def set_password(service: str, encoded: str) -> None:
    """Store a password (base64) for one service and restart it: it reads it only at start."""
    # Sent through stdin, so it never shows up in the list of running commands.
    patch = json.dumps({"data": {"password": encoded}})
    kubectl("patch", "secret", f"{service}-db", "--patch-file=/dev/stdin", stdin=patch)
    kubectl("rollout", "restart", f"deployment/{service}")


def _password(secret: str) -> str:
    return kubectl("get", "secret", secret, "-o", "jsonpath={.data.password}")


def restore() -> None:
    """Bring every setting back to what the files in k8s/shop say. Safe to run at any time."""
    kubectl("apply", "-f", str(ROOT / "k8s" / "shop"))
    correct = _password("shop-db")
    for service in SERVICES_WITH_DATABASE:
        if _password(f"{service}-db") != correct:
            set_password(service, correct)

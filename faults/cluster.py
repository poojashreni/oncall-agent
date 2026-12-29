"""Talks to the cluster and looks at the shop the way a customer does."""

import json
import os
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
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
    checkout_seconds: float = 0.0

    @property
    def good(self) -> bool:
        slowest = max(self.browse_seconds, self.checkout_seconds)
        return self.browse == 200 and self.checkout == 201 and slowest < NORMAL_SECONDS


def kubectl(*args: str, stdin: str | None = None, namespace: str = "shop") -> str:
    command = ["kubectl", "--context", CONTEXT, "-n", namespace, *args]
    result = subprocess.run(command, input=stdin, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"kubectl {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


@contextmanager
def visit() -> Iterator[httpx.Client | None]:
    """Visit the shop through a short-lived connection on a free port. None: no way in."""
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
            yield None
            return
        port = line.split("127.0.0.1:")[1].split()[0]
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=8) as client:
            yield client
    finally:
        forward.terminate()
        forward.wait()


def probe() -> Probe:
    if not _ready("storefront"):
        return Probe(0, 0, 0.0)  # visit() would still get in, but customers would not
    with visit() as client:
        if client is None:
            return Probe(0, 0, 0.0)
        start = time.perf_counter()
        browse = _status(client, "GET", "/products")
        browsed = time.perf_counter()
        checkout = _status(client, "POST", "/checkout", json={"product_id": 1, "quantity": 1})
        return Probe(browse, checkout, browsed - start, time.perf_counter() - browsed)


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


def password(secret: str) -> str:
    return kubectl("get", "secret", secret, "-o", "jsonpath={.data.password}")


def _ready(service: str) -> bool:
    ready = "jsonpath={.status.readyReplicas}"
    return kubectl("get", "deployment", service, "-o", ready) == "1"


def restore(restart_stuck: bool = True) -> None:
    """Bring every setting back to what the files in k8s/shop say. Safe to run at any time."""
    kubectl("apply", "-f", str(ROOT / "k8s" / "shop"))
    correct = password("shop-db")
    for service in SERVICES_WITH_DATABASE:
        if password(f"{service}-db") != correct:
            set_password(service, correct)
        elif restart_stuck and not _ready(service):
            # It may still use an old password, because it reads it only at start.
            kubectl("rollout", "restart", f"deployment/{service}")


def fresh() -> None:
    """A new shop without a past: no old versions, events, logs, metrics or traces."""
    kubectl("delete", "deployments", "--all", "--cascade=foreground", "--timeout=90s")
    kubectl("delete", "events", "--all")
    for name in ("prometheus", "jaeger"):
        kubectl("rollout", "restart", f"deployment/{name}", namespace="monitoring")
    restore(restart_stuck=False)  # everything has just been started
    for name in ("prometheus", "jaeger"):
        kubectl("rollout", "status", f"deployment/{name}", "--timeout=90s", namespace="monitoring")

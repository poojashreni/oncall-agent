"""The faults we can plant. Each one is a change that also happens by accident in real life."""

import base64
import secrets
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from faults.cluster import ROOT, Probe, kubectl, set_password


@dataclass(frozen=True)
class Case:
    name: str
    service: str  # where the cause is, which is often not where customers see the error
    cause: str
    plant: Callable[[], object]
    felt: Callable[[Probe], bool]  # do customers notice it?


def _cannot_browse(probe: Probe) -> bool:
    return probe.browse != 200


def _cannot_buy(probe: Probe) -> bool:
    return probe.browse == 200 and probe.checkout != 201


def _browsing_is_slow(probe: Probe) -> bool:
    return probe.browse_seconds > 1 and probe.browse in (200, 502)


def _wrong_password() -> None:
    set_password("catalog", base64.b64encode(secrets.token_hex(16).encode()).decode())


def _low_memory() -> None:
    kubectl(
        "set", "resources", "deployment/orders", "--limits=memory=48Mi", "--requests=memory=32Mi"
    )


def _missing_setting() -> None:
    kubectl("set", "env", "deployment/orders", "CATALOG_URL-")


def _service_off() -> None:
    kubectl("scale", "deployment/catalog", "--replicas=0")


def _slow_query() -> None:
    build_version_2()
    kubectl("set", "image", "deployment/catalog", "catalog=oncall-shop:v2")


def build_version_2() -> None:
    """Build a new shop version whose product list also shows how many were sold, but slowly."""
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder)
        for name in ("pyproject.toml", "uv.lock", "README.md", ".dockerignore"):
            shutil.copy(ROOT / name, copy)
        shutil.copytree(ROOT / "src", copy / "src")
        patch = (ROOT / "faults" / "shop_v2.patch").read_text()
        subprocess.run(["patch", "-p1", "-s"], cwd=copy, input=patch, text=True, check=True)
        dockerfile = str(ROOT / "docker" / "shop.Dockerfile")
        build = ["docker", "build", "-q", "-t", "oncall-shop:v2", "-f", dockerfile, folder]
        subprocess.run(build, check=True, capture_output=True)


CASES = {
    case.name: case
    for case in (
        Case(
            "wrong-password", "catalog", "wrong_database_password", _wrong_password, _cannot_browse
        ),
        Case("low-memory", "orders", "memory_limit_too_low", _low_memory, _cannot_buy),
        Case("missing-setting", "orders", "missing_setting", _missing_setting, _cannot_buy),
        Case("service-off", "catalog", "service_switched_off", _service_off, _cannot_browse),
        Case("slow-query", "catalog", "slow_database_query", _slow_query, _browsing_is_slow),
    )
}

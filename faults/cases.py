"""The 35 cases of the evaluation: ten kinds of faults, three versions of each, and five
healthy situations. Each fault is a change that also happens by accident in real life.

The first version of each fault is for building and tuning the agent. All others are the test
set: the agent sees them only once, when it is finished.
"""

import base64
import json
import secrets
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from faults.cluster import ROOT, Probe, kubectl, password, restore, set_password, visit


@dataclass(frozen=True)
class Case:
    name: str
    service: str | None  # where the cause is, which is often not where customers see the error
    cause: str | None  # None for a healthy situation
    plant: Callable[[], object]
    felt: Callable[[Probe], bool]  # do customers notice it?
    test_set: bool = True


# --- what customers notice ---


def _cannot_browse(seen: Probe) -> bool:
    return seen.browse != 200


def _cannot_buy(seen: Probe) -> bool:
    return seen.browse == 200 and seen.checkout != 201


def _browsing_is_slow(seen: Probe) -> bool:
    return seen.browse_seconds > 1 and seen.browse in (200, 502)


def _something_fails(seen: Probe) -> bool:
    return seen.browse != 200 or seen.checkout != 201


# --- the changes ---


def _password(service: str, make: Callable[[], bytes]) -> Callable[[], None]:
    return lambda: set_password(service, base64.b64encode(make()).decode())


def _with_line_break() -> bytes:
    """The right password, saved with "echo" instead of "echo -n"."""
    return base64.b64decode(password("shop-db")) + b"\n"


def _limit(service: str, resource: str, limit: str, request: str) -> Callable[[], str]:
    return lambda: kubectl(
        "set",
        "resources",
        f"deployment/{service}",
        f"--limits={resource}={limit}",
        f"--requests={resource}={request}",
    )


def _setting(service: str, change: str) -> Callable[[], str]:
    """NAME=value sets a setting, NAME- removes it."""
    return lambda: kubectl("set", "env", f"deployment/{service}", change)


def _off(service: str) -> Callable[[], str]:
    return lambda: kubectl("scale", f"deployment/{service}", "--replicas=0")


def _image(service: str, image: str) -> Callable[[], str]:
    return lambda: kubectl("set", "image", f"deployment/{service}", f"{service}={image}")


def _new_version(service: str, number: int) -> Callable[[], None]:
    def plant() -> None:
        build_version(number)
        _image(service, f"oncall-shop:v{number}")()

    return plant


def _port(service: str, port: int) -> Callable[[], None]:
    change = {"spec": {"ports": [{"port": 8000, "targetPort": port}]}}

    def plant() -> None:
        kubectl("patch", "service", service, "-p", json.dumps(change))
        # Open connections would keep working and hide the fault until the next restart.
        kubectl("rollout", "restart", f"deployment/{service}")

    return plant


def _in_container(service: str, **fields) -> Callable[[], str]:
    containers = [{"name": service} | fields]
    change = {"spec": {"template": {"spec": {"containers": containers}}}}
    return lambda: kubectl("patch", "deployment", service, "-p", json.dumps(change))


def _few_connections_in_the_database() -> None:
    args = ["-c", "max_connections=3", "-c", "superuser_reserved_connections=0"]
    _in_container("db", args=args)()
    # The restart of the database is an outage of its own. Wait until only the limit is left.
    kubectl("rollout", "status", "deployment/db", "--timeout=90s")


def build_version(number: int) -> None:
    """Build a new shop version that answers one more question, with a badly written query."""
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder)
        for name in ("pyproject.toml", "uv.lock", "README.md", ".dockerignore"):
            shutil.copy(ROOT / name, copy)
        shutil.copytree(ROOT / "src", copy / "src")
        patch = (ROOT / "faults" / f"shop_v{number}.patch").read_text()
        subprocess.run(["patch", "-p1", "-s"], cwd=copy, input=patch, text=True, check=True)
        dockerfile, image = str(ROOT / "docker" / "shop.Dockerfile"), f"oncall-shop:v{number}"
        build = ["docker", "build", "-q", "-t", image, "-f", dockerfile, folder]
        subprocess.run(build, check=True, capture_output=True)


# --- healthy situations, some with a past that could mislead ---


def _short_outage() -> None:
    _setting("orders", "CATALOG_URL-")()
    time.sleep(25)
    restore()


def _wrong_orders() -> None:
    """Somebody asks for products that do not exist. That is no fault of the shop."""
    with visit() as client:
        for number in range(40):
            client.post("/checkout", json={"product_id": 900 + number, "quantity": 1})


def _faults(cause: str, *versions: tuple) -> list[Case]:
    return [
        Case(name, service, cause, plant, felt, test_set=number > 0)
        for number, (name, service, plant, felt) in enumerate(versions)
    ]


FAULTS = [
    *_faults(
        "wrong_database_password",
        (
            "wrong-password",
            "catalog",
            _password("catalog", lambda: secrets.token_hex(16).encode()),
            _cannot_browse,
        ),
        (
            "wrong-password-orders",
            "orders",
            _password("orders", lambda: secrets.token_hex(16).encode()),
            _cannot_buy,
        ),
        (
            "password-line-break",
            "catalog",
            _password("catalog", _with_line_break),
            _cannot_browse,
        ),
    ),
    *_faults(
        "memory_limit_too_low",
        ("low-memory", "orders", _limit("orders", "memory", "48Mi", "32Mi"), _cannot_buy),
        (
            "low-memory-catalog",
            "catalog",
            _limit("catalog", "memory", "48Mi", "32Mi"),
            _cannot_browse,
        ),
        (
            "low-memory-storefront",
            "storefront",
            _limit("storefront", "memory", "40Mi", "32Mi"),
            _cannot_browse,
        ),
    ),
    *_faults(
        "cpu_limit_too_low",
        ("low-cpu", "catalog", _limit("catalog", "cpu", "30m", "20m"), _cannot_browse),
        ("low-cpu-orders", "orders", _limit("orders", "cpu", "25m", "20m"), _cannot_buy),
        (
            "low-cpu-storefront",
            "storefront",
            _limit("storefront", "cpu", "30m", "20m"),
            _cannot_browse,
        ),
    ),
    *_faults(
        "wrong_image_version",
        ("wrong-image", "orders", _image("orders", "oncall-shop:v1.1"), _cannot_buy),
        ("wrong-image-catalog", "catalog", _image("catalog", "oncall-shop:1"), _cannot_browse),
        (
            "wrong-image-name",
            "storefront",
            _image("storefront", "oncal-shop:v1"),
            _cannot_browse,
        ),
    ),
    *_faults(
        "wrong_port",
        ("wrong-port", "orders", _port("orders", 8080), _cannot_buy),
        ("wrong-port-catalog", "catalog", _port("catalog", 80), _cannot_browse),
        ("wrong-port-storefront", "storefront", _port("storefront", 8001), _cannot_browse),
    ),
    *_faults(
        "missing_setting",
        ("missing-setting", "orders", _setting("orders", "CATALOG_URL-"), _cannot_buy),
        ("missing-orders-url", "storefront", _setting("storefront", "ORDERS_URL-"), _cannot_browse),
        ("missing-db-host", "catalog", _setting("catalog", "DB_HOST-"), _cannot_browse),
    ),
    *_faults(
        "broken_health_check",
        (
            "wrong-check-path",
            "catalog",
            _in_container("catalog", readinessProbe={"httpGet": {"path": "/ready"}}),
            _cannot_browse,
        ),
        (
            "wrong-check-port",
            "orders",
            _in_container("orders", readinessProbe={"httpGet": {"port": 8080}}),
            _cannot_buy,
        ),
        (
            "wrong-startup-check",
            "storefront",
            _in_container("storefront", startupProbe={"httpGet": {"path": "/health"}}),
            _cannot_browse,
        ),
    ),
    *_faults(
        "slow_database_query",
        ("slow-query", "catalog", _new_version("catalog", 2), _browsing_is_slow),
        ("slow-query-orders", "orders", _new_version("orders", 3), _cannot_buy),
        ("slow-query-product", "catalog", _new_version("catalog", 4), _something_fails),
    ),
    *_faults(
        "too_few_database_connections",
        ("small-pool", "catalog", _setting("catalog", "DB_POOL_SIZE=1"), _cannot_browse),
        ("small-pool-orders", "orders", _setting("orders", "DB_POOL_SIZE=1"), _cannot_buy),
        ("few-db-connections", "db", _few_connections_in_the_database, _something_fails),
    ),
    *_faults(
        "service_switched_off",
        ("service-off", "catalog", _off("catalog"), _cannot_browse),
        ("orders-off", "orders", _off("orders"), _cannot_buy),
        ("storefront-off", "storefront", _off("storefront"), _cannot_browse),
    ),
]

HEALTHY = [
    Case(name, None, None, plant, lambda seen: not seen.good)
    for name, plant in (
        ("quiet", lambda: None),
        ("just-restarted", lambda: kubectl("rollout", "restart", "deployment/catalog")),
        ("short-outage", _short_outage),
        ("wrong-orders", _wrong_orders),
        ("more-memory", _limit("orders", "memory", "256Mi", "64Mi")),
    )
]

CASES = {case.name: case for case in FAULTS}
ALL_CASES = CASES | {case.name: case for case in HEALTHY}

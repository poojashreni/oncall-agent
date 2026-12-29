"""Break the shop, prove that customers feel it, and restore it."""

import time

from faults.cases import Case
from faults.cluster import Probe, fresh, is_healthy, probe, restore


class FaultError(Exception):
    pass


def break_shop(case: Case, wait_seconds: float = 60, lasts_seconds: float = 8) -> Probe:
    """Plant a fault. It counts only if customers feel it without a break for a while.

    Every change restarts a service, which causes a few seconds of errors on its own.
    """
    if not is_healthy():
        raise FaultError("the shop is not healthy, so restore it first")
    case.plant()
    end = time.monotonic() + wait_seconds
    felt_since = None
    while True:
        seen = probe()
        now = time.monotonic()
        if not case.felt(seen):
            felt_since = None
        elif felt_since is None:
            felt_since = now
        elif now - felt_since >= lasts_seconds:
            return seen
        if now >= end:
            restore()
            raise FaultError(f"{case.name} did not reach customers, so it was undone: {seen}")
        time.sleep(0.5)


def restore_shop(wait_seconds: float = 90) -> None:
    restore()
    wait_until_healthy(wait_seconds)


def fresh_shop(wait_seconds: float = 120) -> None:
    fresh()
    wait_until_healthy(wait_seconds)


def wait_until_healthy(wait_seconds: float = 90) -> None:
    end = time.monotonic() + wait_seconds
    while not is_healthy():
        if time.monotonic() >= end:
            raise FaultError("the shop did not recover, see: kubectl -n shop get pods")
        time.sleep(1)

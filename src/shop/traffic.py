"""Pretends to be customers, so there is always something to measure."""

import logging
import random
import time

import httpx

from shop.config import TrafficSettings
from shop.logs import setup_logs

log = logging.getLogger("shop")

PRODUCT_IDS = range(1, 6)
CHECKOUT_SHARE = 0.2


def step(client: httpx.Client, rng: random.Random) -> int:
    """Do one thing a customer would do. Returns the status, or 0 if the shop is unreachable."""
    try:
        if rng.random() < CHECKOUT_SHARE:
            order = {"product_id": rng.choice(PRODUCT_IDS), "quantity": rng.randint(1, 3)}
            return client.post("/checkout", json=order).status_code
        return client.get("/products").status_code
    except httpx.HTTPError as error:
        log.warning("shop unreachable: %s", type(error).__name__)
        return 0


def main() -> None:
    setup_logs("traffic")
    settings = TrafficSettings()
    rng = random.Random()
    with httpx.Client(base_url=settings.storefront_url, timeout=10) as client:
        while True:
            step(client, rng)
            time.sleep(settings.interval_seconds)


if __name__ == "__main__":
    main()

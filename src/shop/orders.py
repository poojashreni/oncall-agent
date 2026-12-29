"""Orders service: saves orders, using the price from the catalog."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

from shop.config import OrdersSettings
from shop.logs import setup_logs
from shop.store import OrderStore
from shop.telemetry import setup_telemetry, watch
from shop.web import Id, NewOrder, call, new_app, service_client


def create_app(store, catalog, lifespan=None) -> FastAPI:
    app = new_app("orders", ready=store.ping, lifespan=lifespan)

    @app.post("/orders", status_code=201)
    def add_order(order: NewOrder):
        product = call(catalog, "catalog", "GET", f"/products/{order.product_id}")
        return store.add_order(order.product_id, order.quantity, product["price_cents"])

    @app.get("/orders/{order_id}")
    def get_order(order_id: Id):
        order = store.get_order(order_id)
        if order is None:
            raise HTTPException(404, "order not found")
        return order

    return app


def main() -> FastAPI:
    setup_logs("orders")
    setup_telemetry("orders")
    settings = OrdersSettings()
    store = OrderStore(settings)

    @asynccontextmanager
    async def lifespan(_):
        store.open()
        yield
        store.close()

    return watch(create_app(store, service_client(settings.catalog_url), lifespan))

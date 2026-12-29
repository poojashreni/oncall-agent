"""Storefront service: the only one customers talk to. It passes work to catalog and orders."""

import httpx
from fastapi import FastAPI

from shop.config import StorefrontSettings
from shop.logs import setup_logs
from shop.telemetry import setup_telemetry, watch
from shop.web import Id, NewOrder, call, new_app, service_client


def create_app(catalog: httpx.Client, orders: httpx.Client) -> FastAPI:
    app = new_app("storefront")

    @app.get("/products")
    def list_products():
        return call(catalog, "catalog", "GET", "/products")

    @app.get("/products/{product_id}")
    def get_product(product_id: Id):
        return call(catalog, "catalog", "GET", f"/products/{product_id}")

    @app.post("/checkout", status_code=201)
    def checkout(order: NewOrder):
        return call(orders, "orders", "POST", "/orders", json=order.model_dump())

    return app


def main() -> FastAPI:
    setup_logs("storefront")
    setup_telemetry("storefront")
    settings = StorefrontSettings()
    return watch(
        create_app(service_client(settings.catalog_url), service_client(settings.orders_url))
    )

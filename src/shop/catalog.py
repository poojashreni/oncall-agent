"""Catalog service: which products exist and what they cost."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

from shop.config import DbSettings
from shop.logs import setup_logs
from shop.store import CatalogStore
from shop.telemetry import setup_telemetry, watch
from shop.web import Id, new_app


def create_app(store, lifespan=None) -> FastAPI:
    app = new_app("catalog", ready=store.ping, lifespan=lifespan)

    @app.get("/products")
    def list_products():
        return store.list_products()

    @app.get("/products/{product_id}")
    def get_product(product_id: Id):
        product = store.get_product(product_id)
        if product is None:
            raise HTTPException(404, "product not found")
        return product

    return app


def main() -> FastAPI:
    setup_logs("catalog")
    setup_telemetry("catalog")
    store = CatalogStore(DbSettings())

    @asynccontextmanager
    async def lifespan(_):
        store.open()
        yield
        store.close()

    return watch(create_app(store, lifespan))

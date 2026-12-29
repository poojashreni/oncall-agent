import httpx
import pytest
from fastapi.testclient import TestClient

from shop.orders import create_app


class FakeStore:
    def __init__(self):
        self.orders = {}

    def ping(self):
        pass

    def add_order(self, product_id, quantity, unit_price_cents):
        order = {
            "id": len(self.orders) + 1,
            "product_id": product_id,
            "quantity": quantity,
            "unit_price_cents": unit_price_cents,
        }
        self.orders[order["id"]] = order
        return order

    def get_order(self, order_id):
        return self.orders.get(order_id)


def catalog(handler):
    return httpx.Client(base_url="http://catalog", transport=httpx.MockTransport(handler))


def good_catalog(request):
    if request.url.path == "/products/1":
        return httpx.Response(200, json={"id": 1, "name": "Mug", "price_cents": 900})
    return httpx.Response(404, json={"detail": "product not found"})


def test_order_uses_the_catalog_price():
    client = TestClient(create_app(FakeStore(), catalog(good_catalog)))
    response = client.post("/orders", json={"product_id": 1, "quantity": 2})
    assert response.status_code == 201
    assert response.json()["unit_price_cents"] == 900
    assert client.get("/orders/1").json() == response.json()
    assert client.get("/orders/2").status_code == 404


def test_unknown_product_is_404_and_writes_nothing():
    store = FakeStore()
    client = TestClient(create_app(store, catalog(good_catalog)))
    assert client.post("/orders", json={"product_id": 9, "quantity": 1}).status_code == 404
    assert store.orders == {}


@pytest.mark.parametrize("quantity", [0, -1, 101])
def test_bad_quantity_is_rejected(quantity):
    store = FakeStore()
    client = TestClient(create_app(store, catalog(good_catalog)))
    response = client.post("/orders", json={"product_id": 1, "quantity": quantity})
    assert response.status_code == 422
    assert store.orders == {}


def test_catalog_failure_is_502_and_writes_nothing():
    store = FakeStore()
    client = TestClient(create_app(store, catalog(lambda r: httpx.Response(503))))
    assert client.post("/orders", json={"product_id": 1, "quantity": 1}).status_code == 502
    assert store.orders == {}

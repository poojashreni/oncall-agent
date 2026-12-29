import pytest
from fastapi.testclient import TestClient

from shop.catalog import create_app
from shop.store import DatabaseUnavailable

MUG = {"id": 1, "name": "Mug", "price_cents": 900}


class FakeStore:
    def __init__(self, down=False):
        self.down = down

    def _check(self):
        if self.down:
            raise DatabaseUnavailable("connection failed")

    def ping(self):
        self._check()

    def list_products(self):
        self._check()
        return [MUG]

    def get_product(self, product_id):
        self._check()
        return MUG if product_id == 1 else None


def test_lists_and_gets_products():
    client = TestClient(create_app(FakeStore()))
    assert client.get("/products").json() == [MUG]
    assert client.get("/products/1").json() == MUG
    assert client.get("/products/99").status_code == 404
    assert client.get("/readyz").status_code == 200


@pytest.mark.parametrize("path", ["/products", "/products/1", "/readyz"])
def test_database_down_gives_503(path):
    assert TestClient(create_app(FakeStore(down=True))).get(path).status_code == 503


def test_service_stays_alive_when_database_is_down():
    assert TestClient(create_app(FakeStore(down=True))).get("/healthz").status_code == 200

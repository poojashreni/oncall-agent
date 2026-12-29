import httpx
import pytest

pytestmark = pytest.mark.integration


@pytest.fixture
def shop():
    with httpx.Client(base_url="http://localhost:8080", timeout=10) as client:
        yield client


def test_browse_then_buy(shop):
    product = shop.get("/products").json()[0]
    assert shop.get(f"/products/{product['id']}").json() == product
    order = shop.post("/checkout", json={"product_id": product["id"], "quantity": 2})
    assert order.status_code == 201
    assert order.json()["unit_price_cents"] == product["price_cents"]


def test_unknown_product(shop):
    assert shop.get("/products/999999").status_code == 404
    assert shop.post("/checkout", json={"product_id": 999999, "quantity": 1}).status_code == 404

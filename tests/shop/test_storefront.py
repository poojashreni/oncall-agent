import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from shop.storefront import create_app


def fake(handler):
    return httpx.Client(base_url="http://service", transport=httpx.MockTransport(handler))


def ok(request):
    if request.method == "POST":
        return httpx.Response(201, json={"id": 7, **json.loads(request.content)})
    return httpx.Response(200, json=[{"id": 1}])


def timeout(request):
    raise httpx.ReadTimeout("too slow", request=request)


def refused(request):
    raise httpx.ConnectError("connection refused", request=request)


def test_browse_and_checkout():
    client = TestClient(create_app(fake(ok), fake(ok)))
    assert client.get("/products").json() == [{"id": 1}]
    response = client.post("/checkout", json={"product_id": 1, "quantity": 2})
    assert response.status_code == 201
    assert response.json() == {"id": 7, "product_id": 1, "quantity": 2}


@pytest.mark.parametrize("handler", [timeout, refused, lambda r: httpx.Response(500)])
def test_broken_neighbour_is_502_and_named_in_the_log(handler, caplog):
    client = TestClient(create_app(fake(handler), fake(ok)))
    with caplog.at_level(logging.ERROR):
        assert client.get("/products").status_code == 502
    assert "catalog" in caplog.text


def test_unknown_product_stays_404():
    client = TestClient(create_app(fake(lambda r: httpx.Response(404)), fake(ok)))
    assert client.get("/products/9").status_code == 404

import random

import httpx

from shop.traffic import step


def client(handler):
    return httpx.Client(base_url="http://storefront", transport=httpx.MockTransport(handler))


def test_mixes_browsing_and_checkouts():
    seen = []

    def handler(request):
        seen.append(request.method)
        return httpx.Response(200, json=[])

    rng = random.Random(1)
    for _ in range(200):
        assert step(client(handler), rng) == 200
    assert 20 <= seen.count("POST") <= 60


def test_unreachable_shop_does_not_crash():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    assert step(client(handler), random.Random(1)) == 0

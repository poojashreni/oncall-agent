"""Needs the shop, Prometheus and Jaeger: run scripts/forward.sh in another terminal."""

import time

import httpx
import pytest

pytestmark = pytest.mark.integration

SERVICES = {"storefront", "catalog", "orders"}


def wait_for(check, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(1)
    pytest.fail("the expected data did not arrive in time")


def metric(query: str) -> list[dict]:
    response = httpx.get("http://localhost:9090/api/v1/query", params={"query": query})
    return response.raise_for_status().json()["data"]["result"]


def test_every_service_reports_requests():
    query = "sum by (job) (rate(http_server_request_duration_seconds_count[1m])) > 0"
    wait_for(lambda: {row["metric"]["job"] for row in metric(query)} >= SERVICES)


def test_memory_is_known_for_every_service():
    query = 'container_memory_working_set_bytes{namespace="shop"}'
    wait_for(lambda: {row["metric"]["container"] for row in metric(query)} >= SERVICES | {"db"})


def test_health_checks_are_not_counted():
    assert (
        metric('http_server_request_duration_seconds_count{http_route=~"/(healthz|readyz)"}') == []
    )


def test_one_checkout_is_one_trace_through_all_services():
    order = {"product_id": 1, "quantity": 1}
    trace_id = f"{time.time_ns():032x}"
    header = {"traceparent": f"00-{trace_id}-00000000000000a1-01"}
    checkout = httpx.post("http://localhost:8080/checkout", json=order, headers=header)
    assert checkout.status_code == 201

    def complete_trace():
        response = httpx.get(f"http://localhost:16686/api/traces/{trace_id}")
        if response.status_code != 200:
            return None
        trace = response.json()["data"][0]
        names = {process["serviceName"] for process in trace["processes"].values()}
        return (response.text, trace) if names >= SERVICES else None

    text, trace = wait_for(complete_trace)
    assert any("INSERT" in str(span) for span in trace["spans"])
    assert "password" not in text.lower()

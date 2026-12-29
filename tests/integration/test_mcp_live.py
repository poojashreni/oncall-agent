"""Needs the shop, the monitoring, scripts/agent-access.sh and scripts/agent-db-up.sh."""

import asyncio
import json

import pytest
from mcp import Client, StdioServerParameters

from faults.cluster import ROOT
from oncall.access import ACCESS_FOLDER, AccessError, connect

pytestmark = pytest.mark.integration

SHOP = "/api/v1/namespaces/shop"


def ask(*questions: tuple[str, dict]) -> list:
    """Start the server as a separate program, like any MCP app would, and call tools."""

    async def run():
        command = StdioServerParameters(
            command="uv", args=["run", "python", "-m", "oncall.server"], cwd=str(ROOT)
        )
        async with Client(command) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            return names, [await client.call_tool(name, args) for name, args in questions]

    return asyncio.run(run())


def test_a_real_client_can_use_every_tool():
    names, answers = ask(
        ("list_services", {}),
        ("get_service_details", {"service": "catalog"}),
        ("get_events", {}),
        ("get_logs", {"service": "catalog", "lines": 5}),
        ("get_metrics", {"service": "catalog", "metric": "requests_per_second"}),
        ("search_guides", {"question": "the pod was OOMKilled"}),
        ("get_traces", {"kind": "failed"}),
    )
    assert len(names) == 7
    assert not any(answer.is_error for answer in answers)
    services, details, _, logs, metrics, found, _ = (json.loads(a.content[0].text) for a in answers)
    assert {s["name"] for s in services["services"]} >= {"storefront", "catalog", "orders", "db"}
    assert details["settings"]["DB_PASSWORD"] == "(from secret catalog-db)"
    assert '"service": "catalog"' in logs["log"]
    assert metrics["points"]
    assert "memory-limit-too-low" in [guide["guide"] for guide in found["guides"]]
    assert "not evidence" in found["note"]


def test_a_wrong_question_gets_a_helpful_answer():
    _, (unknown, too_many) = ask(
        ("get_logs", {"service": "payments"}),
        ("get_logs", {"service": "catalog", "lines": 100_000}),
    )
    assert unknown.is_error and "catalog" in unknown.content[0].text
    assert too_many.is_error


def test_the_account_cannot_read_secrets():
    with pytest.raises(AccessError):
        connect().get(f"{SHOP}/secrets/catalog-db")


def test_the_account_cannot_change_anything():
    client = connect()._client
    pod = client.get(f"{SHOP}/pods").json()["items"][0]["metadata"]["name"]
    deployment = "/apis/apps/v1/namespaces/shop/deployments/catalog"
    merge = {"Content-Type": "application/merge-patch+json"}
    # dryRun: even if the account were allowed to, nothing would happen.
    dry = {"dryRun": "All"}
    assert client.delete(f"{SHOP}/pods/{pod}", params=dry).status_code == 403
    body = '{"spec": {"replicas": 0}}'
    patch = client.patch(deployment, params=dry, headers=merge, content=body)
    assert patch.status_code == 403
    assert client.post(f"{SHOP}/pods/{pod}/exec", params={"command": "id"}).status_code == 403


def test_the_access_file_is_private():
    for name in ("reader", "fixer"):
        assert (ACCESS_FOLDER / f"{name}.json").stat().st_mode & 0o077 == 0


def test_memory_is_never_more_than_one_copy_may_use():
    """During a restart two copies exist. Added up, they look like a memory problem."""
    question = {"service": "catalog", "metric": "memory", "minutes": 60}
    _, (answer,) = ask(("get_metrics", question))
    found = json.loads(answer.content[0].text)
    assert max(p["value"] for p in found["points"]) <= found["limit"]

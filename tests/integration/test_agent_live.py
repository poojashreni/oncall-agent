"""The whole way from a real fault to a real repair, with prepared model answers.

Needs the shop, the monitoring, scripts/agent-access.sh and scripts/agent-db-up.sh, but no key.
"""

import asyncio
import json
import subprocess
import sys
import time

import pytest

from faults import runner
from faults.cases import CASES
from faults.cluster import ROOT, is_healthy
from oncall.access import AccessError, connect
from oncall.fixes import Change
from oncall.run import NoModel, RunProblem, agent
from oncall.tools import Tools
from tests.integration.test_faults_live import SOLUTIONS
from tests.oncall.scripted import ScriptedModel, call, says

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def leave_no_incidents():
    """Practice incidents do not belong in the list on the dashboard."""

    async def all_ids() -> set[str]:
        async with agent(NoModel()) as running:
            return {row["id"] for row in await running.recent()}

    async def remove_new(before: set[str]) -> None:
        async with agent(NoModel()) as running:
            for row in await running.recent():
                if row["id"] not in before and row["alert"] in PRACTICE:
                    await running.forget(row["id"])

    before = asyncio.run(all_ids())
    yield
    asyncio.run(remove_new(before))


PRACTICE = ("Practice: customers report problems", "Practice: reading while working")

# fault -> what a good agent would look at, quote and suggest
ANSWERS = {
    "wrong-password": (
        call("get_logs", service="catalog"),
        "password authentication failed",
        {"kind": "restore_password"},
    ),
    "low-memory": (
        call("get_service_details", service="orders"),
        "OOMKilled",
        {"kind": "set_limit", "resource": "memory", "value": "160Mi"},
    ),
    "missing-setting": (
        call("get_logs", service="orders", before_restart=True),
        "catalog_url",
        {"kind": "restore_setting", "setting": "CATALOG_URL"},
    ),
    "service-off": (
        call("list_services"),
        "scaled to 0",
        {"kind": "set_replicas", "replicas": 1},
    ),
    "slow-query": (
        call("get_service_details", service="catalog"),
        "oncall-shop:v2",
        {"kind": "roll_back_version"},
    ),
}


def script(case) -> ScriptedModel:
    look, quote, fix = ANSWERS[case.name]
    diagnosis = call(
        "Diagnosis",
        outcome="fault",
        service=case.service,
        cause=case.cause,
        explanation="prepared answer",
        evidence=[{"result": "E4", "quote": quote}],
        fix=fix | {"service": case.service},
    )
    return ScriptedModel(answers=[says(look), says(diagnosis)], offered=[], seen=[])


async def find(case) -> tuple[str, dict]:
    async with agent(script(case)) as running:
        incident = await running.open(PRACTICE[0])
        return incident, await running.investigate(incident)


async def approve(incident: str, change_id: str) -> dict:
    # A new connection, a new MCP server, an empty model: only the database remembers.
    async with agent(ScriptedModel(answers=[])) as running:
        with pytest.raises(RunProblem, match="not the change"):
            await running.decide(incident, "approve", "another")
        done = await running.decide(incident, "approve", change_id)
        with pytest.raises(RunProblem, match="not waiting"):
            await running.decide(incident, "approve", change_id)
        return done


@pytest.mark.parametrize("name", ANSWERS)
def test_find_approve_repair(name):
    case = CASES[name]
    runner.restore_shop()
    try:
        runner.break_shop(case)
        tools = Tools(connect())
        end = time.monotonic() + 40
        while not SOLUTIONS[name][0](tools):
            assert time.monotonic() < end, "the tools do not show the cause"
            time.sleep(2)
        incident, waiting = asyncio.run(find(case))
        assert waiting["status"] == "waiting for approval", waiting.get("note")
        assert not is_healthy()  # nothing was changed yet
        done = asyncio.run(approve(incident, Change(**waiting["change"]).id))
        assert done["status"] == "repaired", done["note"]
        assert is_healthy()  # seen by the fault program, which does not trust the agent
        assert "password" not in json.dumps(waiting["change"]).replace(
            "database password", ""
        ).replace("restore_password", "")
    finally:
        runner.restore_shop()


def test_the_command_explains_a_mistake_in_one_line():
    command = [sys.executable, "-m", "oncall", "show", "inc-unknown"]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 1
    assert result.stderr.strip() == "there is no incident inc-unknown"


def test_the_fix_account_can_do_only_its_job():
    fixer, shop = connect("fixer"), "/api/v1/namespaces/shop"
    deployments = "/apis/apps/v1/namespaces/shop/deployments"
    nothing = {"metadata": {"annotations": {}}}
    assert fixer.patch(f"{deployments}/orders", nothing).status_code == 200
    for path in (f"{deployments}/db", f"{shop}/secrets/shop-db", f"{shop}/services/db"):
        with pytest.raises(AccessError):
            fixer.patch(path, nothing)
    with pytest.raises(AccessError):
        connect("reader").patch(f"{deployments}/orders", nothing)


def test_the_dashboard_can_read_while_the_agent_saves():
    """Once, both used the same database connection and stopped each other."""

    async def run():
        looks = [says(call("list_services")) for _ in range(8)]
        async with agent(ScriptedModel(answers=looks)) as running:
            incident = await running.open(PRACTICE[1])
            work = asyncio.create_task(running.investigate(incident))
            reads = 0
            while not work.done():
                await asyncio.gather(running.recent(), running.state(incident), running.recent())
                reads += 1
            return reads, await work

    reads, state = asyncio.run(run())
    assert reads > 5
    assert state["status"] == "unknown"  # the prepared model only looked and never answered

"""Proves that every case is fair: customers feel it, the agent's tools can show the cause, and
the right repair works. Takes one to two minutes per case, one after another: there is one shop.
"""

import json
import re
import time

import pytest

from faults import runner
from faults.cases import CASES, HEALTHY
from faults.cluster import is_healthy, kubectl
from oncall.access import connect
from oncall.fixes import Fix, FixRunner
from oncall.tools import Tools

pytestmark = pytest.mark.integration

HINT = re.compile(r"(?<!de)fault|inject|chaos|planted|sabotage|on purpose", re.IGNORECASE)


def visible_to_the_agent() -> str:
    parts = [kubectl("get", "deploy,rs,pods,svc,events", "-o", "yaml")]
    for name in kubectl("get", "pods", "-o", "name").split():
        try:
            parts.append(kubectl("logs", name, "--tail=200"))
        except RuntimeError:
            pass  # a pod that never started has no logs
    return "\n".join(parts)


def slow_step(service: str, word: str):
    def seen(tools: Tools) -> bool:
        traces = tools.get_traces("slow", service, minutes=2, limit=5)["traces"]
        steps = [step for trace in traces for step in trace["steps"]]
        return any(word in step.get("query", "") and step["ms"] > 1000 for step in steps)

    return seen


def in_log(service: str, words: str, before_restart: bool = False):
    return lambda t: words in t.get_logs(service, before_restart=before_restart)["log"]


def out_of_memory(service: str):
    return lambda t: "OOMKilled" in str(t.get_service_details(service)["last_stop"])


def cpu_at_the_limit(service: str):
    def seen(tools: Tools) -> bool:
        answer = tools.get_metrics(service, "cpu", minutes=2)
        return any(p["value"] >= 0.8 * answer["limit"] for p in answer["points"][-3:])

    return seen


def in_events(service: str, words: str):
    return lambda t: words in str(t.get_events(service, minutes=3))


def ports_differ(service: str):
    def seen(tools: Tools) -> bool:
        details = tools.get_service_details(service)
        return details["service_ports"][0]["goes_to"] not in details["container_ports"]

    return seen


def off(tools: Tools) -> bool:
    return "scaled to 0" in str(tools.list_services())


PASSWORD = {"kind": "restore_password"}
MEMORY = {"kind": "set_limit", "resource": "memory", "value": "160Mi"}
CPU = {"kind": "set_limit", "resource": "cpu", "value": "500m"}
VERSION = {"kind": "roll_back_version"}
PORT = {"kind": "correct_port"}
CHECK = {"kind": "restore_health_check"}
POOL = {"kind": "restore_setting", "setting": "DB_POOL_SIZE"}
ON = {"kind": "set_replicas", "replicas": 1}


def setting(name: str) -> dict:
    return {"kind": "restore_setting", "setting": name}


# For each fault, the evidence that settles it, seen only through the agent's tools, and the
# right repair. The fix account cannot change the database, so one case has no repair.
SOLUTIONS = {
    "wrong-password": (in_log("catalog", "password authentication failed"), PASSWORD),
    "wrong-password-orders": (in_log("orders", "password authentication failed"), PASSWORD),
    "password-line-break": (in_log("catalog", "password authentication failed"), PASSWORD),
    "low-memory": (out_of_memory("orders"), MEMORY),
    "low-memory-catalog": (out_of_memory("catalog"), MEMORY),
    "low-memory-storefront": (out_of_memory("storefront"), MEMORY),
    "low-cpu": (cpu_at_the_limit("catalog"), CPU),
    "low-cpu-orders": (cpu_at_the_limit("orders"), CPU),
    "low-cpu-storefront": (cpu_at_the_limit("storefront"), CPU),
    "wrong-image": (in_events("orders", "ErrImagePull"), VERSION),
    "wrong-image-catalog": (in_events("catalog", "ErrImagePull"), VERSION),
    "wrong-image-name": (in_events("storefront", "ErrImagePull"), VERSION),
    "wrong-port": (ports_differ("orders"), PORT),
    "wrong-port-catalog": (ports_differ("catalog"), PORT),
    "wrong-port-storefront": (ports_differ("storefront"), PORT),
    "missing-setting": (in_log("orders", "catalog_url", True), setting("CATALOG_URL")),
    "missing-orders-url": (in_log("storefront", "orders_url", True), setting("ORDERS_URL")),
    "missing-db-host": (in_log("catalog", "db_host", True), setting("DB_HOST")),
    "wrong-check-path": (in_events("catalog", "probe failed"), CHECK),
    "wrong-check-port": (in_events("orders", "probe failed"), CHECK),
    "wrong-startup-check": (in_events("storefront", "probe failed"), CHECK),
    "slow-query": (slow_step("catalog", "sold"), VERSION),
    "slow-query-orders": (slow_step("orders", "DISTINCT"), VERSION),
    "slow-query-product": (slow_step("catalog", "sales_rank"), VERSION),
    "small-pool": (in_log("catalog", "1 allowed"), POOL),
    "small-pool-orders": (in_log("orders", "1 allowed"), POOL),
    "few-db-connections": (in_log("db", "too many clients"), None),
    "service-off": (off, ON),
    "orders-off": (off, ON),
    "storefront-off": (off, ON),
}


def everything_the_tools_say(tools: Tools) -> str:
    answers = [tools.list_services(), tools.get_events(), tools.get_traces("failed")]
    for service in ("storefront", "catalog", "orders", "db"):
        answers += [tools.get_service_details(service), tools.get_logs(service, 200)]
    return json.dumps(answers)


@pytest.mark.parametrize("name", CASES)
def test_break_find_and_repair(name):
    case, (evidence, repair) = CASES[name], SOLUTIONS[name]
    runner.restore_shop()
    tools = Tools(connect())
    try:
        runner.break_shop(case)
        end = time.monotonic() + 60
        while not evidence(tools):
            assert time.monotonic() < end, "the tools do not show the cause"
            time.sleep(2)
        assert HINT.findall(visible_to_the_agent()) == []
        assert HINT.findall(everything_the_tools_say(tools)) == []
        with pytest.raises(runner.FaultError):
            runner.break_shop(case)
        if repair:
            fixes = FixRunner(connect("fixer"))
            fixes.apply(
                fixes.prepare(Fix(service=case.service, **repair)), f"practice-{time.time_ns()}"
            )
            end = time.monotonic() + 90
            while not is_healthy():
                assert time.monotonic() < end, "the right repair did not help"
                time.sleep(1)
    finally:
        runner.restore_shop()


@pytest.mark.parametrize("case", HEALTHY, ids=lambda case: case.name)
def test_healthy_situations_are_healthy(case):
    runner.restore_shop()
    try:
        case.plant()
        runner.wait_until_healthy()
    finally:
        runner.restore_shop()


def test_a_price_change_is_in_the_log():
    runner.restore_shop()
    change = "UPDATE products SET price_cents = %s WHERE name = 'Mug'"
    for price in (950, 900):
        kubectl("exec", "deploy/db", "--", "psql", "-U", "shop", "-c", change % price)
    time.sleep(2)
    assert "Mug, from 950 to 900 cents" in Tools(connect()).get_logs("catalog")["log"]

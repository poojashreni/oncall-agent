"""Breaks and restores the real shop. Each case takes up to about a minute."""

import json
import re
import time

import pytest

from faults import runner
from faults.cases import CASES
from faults.cluster import kubectl
from oncall.access import connect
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


def slow_query_seen(tools: Tools) -> bool:
    traces = tools.get_traces("slow", "catalog", minutes=2, limit=5)["traces"]
    steps = [step for trace in traces for step in trace["steps"]]
    return any("sold" in step.get("query", "") and step["ms"] > 1000 for step in steps)


# For each fault, the evidence that settles it, seen only through the agent's tools.
EVIDENCE = {
    "wrong-password": lambda t: "password authentication failed" in t.get_logs("catalog")["log"],
    "low-memory": lambda t: "OOMKilled" in str(t.get_service_details("orders")["last_stop"]),
    "missing-setting": lambda t: "catalog_url" in t.get_logs("orders", before_restart=True)["log"],
    "service-off": lambda t: "scaled to 0" in str(t.list_services()),
    "slow-query": slow_query_seen,
}


def everything_the_tools_say(tools: Tools) -> str:
    answers = [tools.list_services(), tools.get_events(), tools.get_traces("failed")]
    for service in ("storefront", "catalog", "orders", "db"):
        answers += [tools.get_service_details(service), tools.get_logs(service, 200)]
    return json.dumps(answers)


@pytest.mark.parametrize("name", CASES)
def test_break_find_and_restore(name):
    runner.restore_shop()
    tools = Tools(connect())
    try:
        runner.break_shop(CASES[name])
        end = time.monotonic() + 40
        while not EVIDENCE[name](tools):
            assert time.monotonic() < end, "the tools do not show the cause"
            time.sleep(2)
        assert HINT.findall(visible_to_the_agent()) == []
        assert HINT.findall(everything_the_tools_say(tools)) == []
        with pytest.raises(runner.FaultError):
            runner.break_shop(CASES[name])
    finally:
        runner.restore_shop()

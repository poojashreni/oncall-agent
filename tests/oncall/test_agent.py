import asyncio
from typing import get_args

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from oncall.agent import CAUSES, MAX_TOOL_CALLS, Cause, Diagnosis, build_graph, start
from oncall.fixes import Change, FixProblem
from tests.oncall.scripted import ScriptedModel, call, says

LOG = '{"log": "{\\"message\\": \\"password authentication failed for user \\\\\\"shop\\\\\\"\\"}"}'
TOOLS = [{"type": "function", "function": {"name": "get_logs", "parameters": {}}}]


SERVICES = '{"services": [{"name": "catalog", "problem": null}]}'


async def call_tool(name, arguments):
    return {"list_services": SERVICES, "get_logs": LOG}.get(name, "{}")


class Fixes:
    def __init__(self):
        self.applied = []
        self.problem = None

    def prepare(self, fix):
        if fix.service != "catalog":
            raise FixProblem("only these services can be changed: catalog")
        return Change(fix.kind, fix.service, "database password", "a wrong one", "the correct one")

    def apply(self, change, incident):
        if self.problem:
            raise FixProblem(self.problem)
        self.applied.append((change, incident))


def submit(**changes):
    diagnosis = {
        "outcome": "fault",
        "service": "catalog",
        "cause": "wrong_database_password",
        "explanation": "catalog cannot log in",
        "evidence": [{"result": "E4", "quote": 'password authentication failed for user "shop"'}],
        "fix": {"kind": "restore_password", "service": "catalog"},
    }
    return says(call("Diagnosis", **diagnosis | changes))


class Run:
    """One incident with a scripted model."""

    def __init__(self, *answers, healthy_after=True):
        self.model = ScriptedModel(answers=list(answers), offered=[], seen=[])
        self.fixes = Fixes()
        self.saver = InMemorySaver()
        self.healthy_after = healthy_after

    def graph(self):
        async def is_healthy():
            return self.healthy_after

        return build_graph(self.model, call_tool, TOOLS, self.fixes, is_healthy, self.saver)

    def go(self, what=None):
        what = what or start("inc-1", "Customers see errors")
        config = {"configurable": {"thread_id": "inc-1"}, "recursion_limit": 100}
        return asyncio.run(self.graph().ainvoke(what, config))

    def decide(self, decision, change_id):
        return self.go(Command(resume={"decision": decision, "change_id": change_id}))


LOOK = says(call("get_logs", service="catalog"))


def test_from_alert_to_repair():
    run = Run(LOOK, submit())
    waiting = run.go()
    (question,) = waiting["__interrupt__"]
    assert question.value["change"]["after"] == "the correct one"
    assert run.fixes.applied == []  # nothing before the approval

    # A new graph with the same storage: as if the program had been restarted in between.
    done = run.decide("approve", question.value["change_id"])
    assert done["status"] == "repaired"
    ((change, incident),) = run.fixes.applied
    assert (change.service, incident) == ("catalog", "inc-1")
    assert done["requests"] == 2 and done["tokens"] == 220


def test_rejected_means_nothing_happens():
    run = Run(LOOK, submit())
    change_id = run.go()["__interrupt__"][0].value["change_id"]
    assert run.decide("reject", change_id)["status"] == "rejected"
    assert run.fixes.applied == []


@pytest.mark.parametrize("decision, change_id", [("approve", "another"), ("yes", None)])
def test_approval_must_name_exactly_this_change(decision, change_id):
    run = Run(LOOK, submit())
    right = run.go()["__interrupt__"][0].value["change_id"]
    again = run.decide(decision, change_id or right)
    assert run.fixes.applied == []
    assert again["__interrupt__"][0].value["change_id"] == right  # still waiting


def test_invented_quote_is_sent_back():
    invented = submit(evidence=[{"result": "E4", "quote": "disk is full"}])
    run = Run(LOOK, invented, submit())
    assert "__interrupt__" in run.go()
    assert "does not contain" in run.model.seen[-1][-1].content


@pytest.mark.parametrize(
    "wrong, reason",
    [
        ({"evidence": [{"result": "E9", "quote": "password authentication"}]}, "no result E9"),
        ({"evidence": []}, "evidence"),
        ({"cause": "bad luck"}, "cause"),
        ({"service": None}, "service"),
        ({"fix": {"kind": "delete_everything", "service": "catalog"}}, "kind"),
        ({"fix": {"kind": "restart", "service": "db"}}, "only these services"),
        ({"outcome": "healthy", "evidence": []}, "evidence"),
        ({"service": None, "cause": None, "evidence": []}, "service, cause, evidence"),
    ],
)
def test_a_poor_answer_gets_a_reason_and_another_try(wrong, reason):
    run = Run(LOOK, submit(**wrong), submit())
    assert "__interrupt__" in run.go()
    assert reason in run.model.seen[-1][-1].content


def test_without_proof_the_result_is_unknown():
    invented = [submit(evidence=[{"result": "E4", "quote": "disk is full"}]) for _ in range(5)]
    run = Run(LOOK, *invented)
    done = run.go()
    assert done["status"] == "unknown"
    assert "__interrupt__" not in done
    assert len(run.model.seen) == 4  # one look, three tries


def test_only_talking_ends_too():
    assert Run(says(text="Hmm."), says(text="Hmm."), says(text="Hmm.")).go()["status"] == "unknown"


def test_after_the_limit_only_an_answer_is_possible():
    looks = [says(*[call("get_logs", service="catalog") for _ in range(5)]) for _ in range(3)]
    run = Run(*looks, submit())
    waiting = run.go()
    assert "__interrupt__" in waiting
    assert waiting["tool_calls"] == MAX_TOOL_CALLS
    assert run.model.offered[0] == ["get_logs", "Diagnosis"]
    assert run.model.offered[-1] == ["Diagnosis"]


def test_healthy_never_leads_to_a_change():
    """Seen with a real model: healthy, but with an invented cause. The rest is dropped."""
    done = Run(LOOK, submit(outcome="healthy", cause="cross_version_incompatibility")).go()
    assert done["status"] == "healthy"
    assert done["change"] is None and done["diagnosis"]["cause"] is None


def test_healthy_and_unknown_are_allowed():
    fine = submit(
        outcome="healthy",
        service=None,
        cause=None,
        fix=None,
        evidence=[{"result": "E1", "quote": "services"}],
    )
    assert Run(fine).go()["status"] == "healthy"
    nothing = submit(outcome="unknown", service=None, cause=None, fix=None, evidence=[])
    assert Run(nothing).go()["status"] == "unknown"


@pytest.mark.parametrize("now", [SERVICES.replace("null", '"not ready"'), "Error: no answer"])
def test_healthy_is_refused_while_a_service_does_not_run(now, monkeypatch):
    """Seen with a real model: it described the fault, but called the shop healthy."""

    async def broken(name, arguments):
        return now if name == "list_services" else LOG

    monkeypatch.setattr("tests.oncall.test_agent.call_tool", broken)
    healthy = submit(outcome="healthy", evidence=[{"result": "E2", "quote": "password"}])
    run = Run(healthy, LOOK, submit())
    assert run.go()["status"] == "waiting for approval"
    assert "Not accepted" in run.model.seen[1][-1].content


def test_a_fault_without_a_fix_goes_to_a_person():
    assert Run(LOOK, submit(fix=None)).go()["status"] == "needs a person"


def test_a_failed_repair_is_reported():
    run = Run(LOOK, submit(), healthy_after=False)
    change_id = run.go()["__interrupt__"][0].value["change_id"]
    assert run.decide("approve", change_id)["status"] == "not repaired"

    run = Run(LOOK, submit())
    change_id = run.go()["__interrupt__"][0].value["change_id"]
    run.fixes.problem = "the shop has changed since"
    done = run.decide("approve", change_id)
    assert done["status"] == "not repaired" and "changed since" in done["note"]


def test_a_used_up_quota_loses_nothing():
    run = Run(LOOK, RuntimeError("429"), submit())
    with pytest.raises(RuntimeError):
        run.go()
    config = {"configurable": {"thread_id": "inc-1"}}
    waiting = asyncio.run(run.graph().ainvoke(None, config))
    assert "__interrupt__" in waiting
    assert waiting["tool_calls"] == 1  # the first look was not repeated


def test_a_tool_error_is_shown_to_the_model():
    async def broken(name, arguments):
        return "Error: unknown service"

    run = Run(LOOK, submit())

    async def is_healthy():
        return True

    graph = build_graph(run.model, broken, TOOLS, run.fixes, is_healthy, run.saver)
    config = {"configurable": {"thread_id": "x"}}
    asyncio.run(graph.ainvoke(start("x", "a"), config))
    assert any("unknown service" in str(m.content) for m in run.model.seen[1])


def test_a_fix_without_a_service_belongs_to_the_service_with_the_fault():
    given = {"outcome": "fault", "service": "catalog", "cause": "wrong_port", "explanation": "x"}
    given |= {"evidence": [{"result": "E1", "quote": "port"}], "fix": {"kind": "correct_port"}}
    assert Diagnosis.model_validate(given).fix.service == "catalog"
    given["fix"]["service"] = "orders"
    assert Diagnosis.model_validate(given).fix.service == "orders"


def test_every_cause_is_explained():
    assert all(cause in CAUSES for cause in get_args(Cause))

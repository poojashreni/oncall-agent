import asyncio

import pytest

from evals import run, score
from faults.cases import ALL_CASES
from tests.oncall.scripted import ScriptedModel, says
from tests.oncall.test_agent import TOOLS, Fixes, call, submit


def said(outcome="fault", service="catalog", cause="wrong_port", **more):
    numbers = {"seconds": 10, "tokens": 100, "requests": 2, "tool_calls": 1, "repaired": None}
    return {"outcome": outcome, "service": service, "cause": cause} | numbers | more


def row(answer, service="catalog", cause="wrong_port", **more):
    return {"case": "x", "service": service, "cause": cause, "agent": answer} | more


def test_only_the_right_service_with_the_right_cause_counts():
    assert score.right(row(said()), said())
    assert not score.right(row(None), said(service="orders"))
    assert not score.right(row(None), said(cause="missing_setting"))
    assert not score.right(row(None), said(outcome="unknown"))
    healthy = row(None, service=None, cause=None)
    assert score.right(healthy, said("healthy", None, None))
    assert not score.right(healthy, said("unknown", None, None))  # careful, but not right


def test_every_answer_is_counted_once():
    rows = [
        row(said(repaired=True)),
        row(said(repaired=False)),
        row(said(cause="other")),
        row(said("healthy", None, None)),
        row(said("unknown", None, None)),
        row(said(), None, None),
        row(said("healthy", None, None), None, None),
    ]
    result = score.score(rows, "agent")
    assert (result["right"], result["wrong"], result["gave_up"]) == (2, 2, 1)
    assert result["right"] + result["wrong"] + result["gave_up"] == result["broken"] == 5
    assert result["right_service"] == 3
    assert (result["healthy"], result["right_healthy"], result["false_alarms"]) == (2, 1, 1)
    assert (result["repaired"], result["repairs_tried"]) == (1, 2)


def test_a_right_answer_without_a_repair_does_not_count_as_repaired():
    other = {"one_question": said()}
    rows = [row(said(repaired=True), **other), row(said(), **other), row(said(), **other)]
    shown = {line["name"]: line["agent"] for line in score.lines(rows)}
    assert shown["Suggested repair worked"].startswith("1 of 1 ")
    assert shown["Shop repaired, of all faults"].startswith("1 of 3 ")
    one_question = {line["name"]: line["one_question"] for line in score.lines(rows)}
    assert one_question["Shop repaired, of all faults"] == "not measured"


def test_few_cases_give_a_wide_range():
    low, high = score.confidence_range(14, 20)
    assert (round(low, 2), round(high, 2)) == (0.48, 0.85)  # known values
    assert score.confidence_range(0, 5)[0] == 0 and score.confidence_range(5, 5)[1] == 1


def test_the_test_set_is_protected():
    old = [{"case": "quiet", "version": "abc"}]
    left = run.choose("test", "abc", True, old)
    assert len(left) == 24 and all(case.test_set for case in left)
    with pytest.raises(SystemExit, match="commit"):
        run.choose("test", "abc", False, [])
    with pytest.raises(SystemExit, match="already used"):
        run.choose("test", "new", True, old)
    for part, number in (("trial", 3), ("tuning", 10)):
        cases = run.choose(part, "abc", False, [])
        assert len(cases) == number and not any(case.test_set for case in cases)


def test_an_interrupted_tuning_run_continues_only_for_the_same_version():
    done = [{"case": "low-cpu", "version": "abc"}]
    assert len(run.choose("tuning", "abc", True, done)) == 9
    assert len(run.choose("tuning", "new", True, done)) == 10
    assert len(run.choose("tuning", "abc", False, done)) == 10


@pytest.mark.parametrize("broken", ["search_guides", "list_services"])
def test_a_case_does_not_count_if_a_tool_is_broken(broken):
    async def call_tool(name, arguments):
        return "Error: not available" if name == broken else "fine"

    world = run.World(ScriptedModel(answers=[]), TOOLS, call_tool, Fixes(), None)
    with pytest.raises(run.NotFair, match=broken):
        asyncio.run(run.one_case(ALL_CASES["wrong-password"], world, repair=False))


def test_sleep_of_the_computer_is_noticed():
    wall, awake = [1000.0], [50.0]
    watch = run.SleepWatch(lambda: wall[0], lambda: awake[0])
    wall[0] += 300
    awake[0] += 300
    watch.check()  # five normal minutes
    wall[0] += 580
    with pytest.raises(run.NotFair, match="580"):
        watch.check()


def test_the_comparison_sees_everything_at_once_and_has_no_tools():
    asked = []

    async def call_tool(name, arguments):
        asked.append(name)
        return "password authentication failed for user shop"

    evidence = [{"result": "E4", "quote": "password authentication failed"}]
    answers = [submit(evidence=evidence), says(call("get_logs")), submit(evidence=evidence)]
    model = ScriptedModel(answers=answers, offered=[], seen=[])
    fixes = Fixes()

    async def healthy():
        return True

    world = run.World(model, TOOLS, call_tool, fixes, healthy)
    result = asyncio.run(run.one_case(ALL_CASES["wrong-password"], world, repair=False))
    assert score.right(result, result["one_question"]) and score.right(result, result["agent"])
    assert model.offered[0] == ["Diagnosis"]  # nothing else to choose
    assert "cannot look any further" in model.seen[0][0].content
    assert "at most 12 tool calls" in model.seen[1][0].content
    assert result["one_question"]["tool_calls"] == 0 and result["agent"]["tool_calls"] == 1
    assert fixes.applied == [] and result["agent"]["repaired"] is None  # only on request


def test_the_suggested_repair_is_carried_out_if_wanted():
    async def call_tool(name, arguments):
        return "password authentication failed"

    async def healthy():
        return True

    evidence = [{"result": "E1", "quote": "password authentication failed"}]
    model = ScriptedModel(answers=[submit(evidence=evidence)] * 2, offered=[], seen=[])
    fixes = Fixes()
    world = run.World(model, TOOLS, call_tool, fixes, healthy)
    result = asyncio.run(run.one_case(ALL_CASES["wrong-password"], world, repair=True))
    assert result["agent"]["repaired"] is True and len(fixes.applied) == 1


def test_the_dashboard_gets_every_case():
    rows = [row(said(), one_question=said(service="orders"), model="m")]
    shown = score.overview(rows)
    assert shown["cases"][0]["agent"]["right"] and not shown["cases"][0]["one_question"]["right"]
    assert shown["lines"][0]["agent"].startswith("1 of 1")
    assert score.overview([]) is None


def test_a_case_starts_again_while_the_model_is_overloaded():
    answers = [RuntimeError("503 UNAVAILABLE"), RuntimeError("503 UNAVAILABLE"), {"case": "x"}]

    async def work():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert asyncio.run(run.patiently(work, pauses=(0, 0))) == {"case": "x"}
    answers[:] = [RuntimeError("something else"), {"case": "x"}]
    with pytest.raises(RuntimeError, match="something else"):
        asyncio.run(run.patiently(work, pauses=(0, 0)))

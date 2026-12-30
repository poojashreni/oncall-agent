"""Breaks the shop in many ways and lets the agent find out: uv run python -m evals.run PART

trial     3 of the tuning cases, to see how much of the model's quota a case needs
tuning    10 cases, one of each kind, for improving the agent. May be repeated
test      25 other cases for the score. Only with a finished, committed agent, and only once

Every case gets a completely new shop, so no clue from an earlier case is left. A finished case is
saved at once. After a used-up quota, start the same command again.
"""

import argparse
import asyncio
import json
import random
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from evals.score import RESULTS, by_case, read, right, table
from faults import runner
from faults.cases import ALL_CASES, Case
from faults.cluster import is_healthy
from oncall.access import connect
from oncall.agent import FIRST_LOOK, MAX_TOOL_CALLS, build_graph, start
from oncall.fixes import Change, FixRunner
from oncall.run import (
    ModelSettings,
    mcp_tools,
    overloaded,
    quota_used_up,
    real_model,
    wait_until_healthy,
)

ALERT = "Customers report problems with the shop"  # the same for all, so it gives nothing away
TRIAL = ("low-cpu", "wrong-port", "small-pool")
WARM_UP = 75  # seconds of normal life, so there is something to compare with
SETTLE = 45  # seconds until metrics and traces show the fault
DETAILS = Path(__file__).with_name("details")  # everything the agent saw, not in git
BUSY_PAUSES = (60, 180, 300, 600)  # seconds to wait while the model is overloaded
SERVICES = ("storefront", "catalog", "orders", "db")


@dataclass
class World:
    """Everything a case needs, so the tests can use a pretend one."""

    model: BaseChatModel
    tools: list[dict]
    call_tool: Callable[[str, dict], Awaitable[str]]
    fixes: FixRunner
    wait_until_healthy: Callable[[], Awaitable[bool]]


def snapshot_calls() -> list[tuple[str, dict]]:
    """What the model gets in one piece when it has no tools: the same tools, asked for all."""
    calls = [("list_services", {}), ("get_events", {})]
    for service in SERVICES:
        calls += [
            ("get_service_details", {"service": service}),
            ("get_logs", {"service": service}),
            ("get_logs", {"service": service, "before_restart": True}),
        ]
    for service in SERVICES[:3]:
        for metric in ("error_share", "response_time_p95", "cpu", "memory"):
            calls.append(("get_metrics", {"service": service, "metric": metric, "minutes": 5}))
    return calls + [("get_traces", {"kind": kind}) for kind in ("failed", "slow")]


async def answer(world: World, first_look: list, max_tool_calls: int, repair: bool) -> dict:
    """One investigation, and if wanted the suggested repair. There is no person in between."""
    graph = build_graph(
        world.model,
        world.call_tool,
        world.tools if max_tool_calls else [],
        world.fixes,
        world.wait_until_healthy,
        InMemorySaver(),
        first_look,
        max_tool_calls,
    )
    config = {"configurable": {"thread_id": "case"}, "recursion_limit": 100}
    begin = time.monotonic()
    await graph.ainvoke(start("case", ALERT), config)
    seconds = time.monotonic() - begin
    state = (await graph.aget_state(config)).values
    diagnosis = state.get("diagnosis") or {}
    repaired = None
    if repair and state["status"] == "waiting for approval":
        decision = {"decision": "approve", "change_id": Change(**state["change"]).id}
        await graph.ainvoke(Command(resume=decision), config)
        repaired = (await graph.aget_state(config)).values["status"] == "repaired"
    return {
        "outcome": diagnosis.get("outcome", "unknown"),
        "service": diagnosis.get("service"),
        "cause": diagnosis.get("cause"),
        "explanation": diagnosis.get("explanation") or state.get("note"),
        "evidence": diagnosis.get("evidence", []),
        "change": state.get("change"),
        "repaired": repaired,
        "seconds": round(seconds, 1),
        "requests": state["requests"],
        "tokens": state["tokens"],
        "tool_calls": state["tool_calls"],
        "refused": state["refused"],
        "looked_at": [
            [c["name"], c["args"]]
            for message in state["messages"]
            for c in getattr(message, "tool_calls", [])
            if c["name"] != "Diagnosis"
        ],
        "results": state["results"],
    }


class NotFair(Exception):
    """Something around the agent is broken, so the case says nothing about the agent."""


async def check_surroundings(world: World) -> None:
    for name, arguments in (
        ("list_services", {}),
        ("search_guides", {"question": "database"}),
        ("get_metrics", {"service": "storefront", "metric": "memory"}),
        ("get_traces", {"kind": "slow"}),
    ):
        text = await world.call_tool(name, arguments)
        if text.startswith("Error"):
            raise NotFair(f"{name} does not work: {text}")


class SleepWatch:
    """A sleeping computer stops one of these two clocks, but not the other."""

    def __init__(self, wall=time.time, awake=time.monotonic):
        self._wall, self._awake = wall, awake
        self._begin = wall() - awake()

    def check(self) -> None:
        slept = self._wall() - self._awake() - self._begin
        if slept > 5:
            raise NotFair(
                f"The computer slept for {slept:.0f} seconds. Keep it open and plugged in"
            )


async def one_case(case: Case, world: World, repair: bool) -> dict:
    """The shop is already broken. Returns the row for the results."""
    await check_surroundings(world)
    snapshot = {}
    for name, arguments in snapshot_calls():
        snapshot[(name, json.dumps(arguments))] = await world.call_tool(name, arguments)

    async def from_snapshot(name: str, arguments: dict) -> str:
        return snapshot[(name, json.dumps(arguments))]

    fixed = World(world.model, [], from_snapshot, world.fixes, world.wait_until_healthy)
    # First the one question: the agent may repair the shop, and then no fix would fit any more.
    one_question = await answer(fixed, snapshot_calls(), 0, repair=False)
    agent = await answer(world, FIRST_LOOK, MAX_TOOL_CALLS, repair)
    await check_surroundings(world)
    return {
        "case": case.name,
        "service": case.service,
        "cause": case.cause,
        "agent": agent,
        "one_question": one_question,
    }


async def patiently(work: Callable[[], Awaitable[dict]], pauses=BUSY_PAUSES) -> dict:
    """If the model is overloaded there is no answer to judge, so the case starts from zero."""
    for pause in pauses:
        try:
            return await work()
        except Exception as error:
            if not overloaded(error):
                raise
            print(f"the model is busy, this case starts again in {pause} s", flush=True)
            await asyncio.sleep(pause)
    return await work()


def prepare(case: Case) -> None:
    runner.fresh_shop()
    time.sleep(WARM_UP)
    if case.cause:
        runner.break_shop(case)
    else:
        case.plant()
        runner.wait_until_healthy()
    time.sleep(SETTLE)


def code_version() -> tuple[str, bool]:
    """The last commit, and whether the code is still the same. New results do not count."""

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout

    return git("rev-parse", "--short", "HEAD").strip(), not git(
        "status", "--porcelain", "--", ".", ":!evals/results"
    ).strip()


def choose(part: str, version: str, clean: bool, done: list[dict]) -> list[Case]:
    """Protects the test set: one version of the agent, every case once."""
    if part != "test":
        cases = [case for case in ALL_CASES.values() if not case.test_set]
        finished = already_done(version, clean, done)
        wanted = [c for c in cases if part == "tuning" or c.name in TRIAL]
        return [case for case in wanted if case.name not in finished]
    if not clean:
        raise SystemExit("commit your changes first: the score must belong to one version")
    if any(row["version"] != version for row in done):
        raise SystemExit("the test set was already used for another version of the agent")
    cases = [case for case in ALL_CASES.values() if case.test_set]
    random.Random(8).shuffle(cases)  # so that similar cases do not follow each other
    return [case for case in cases if case.name not in {row["case"] for row in done}]


def already_done(version: str, clean: bool, done: list[dict]) -> set[str]:
    """Finished cases of exactly this version. After any change, all count as new."""
    if not clean or any(row["version"] != version for row in done):
        return set()
    return {row["case"] for row in done}


def save(part: str, row: dict) -> None:
    folder = DETAILS / part
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{row['case']}.json").write_text(json.dumps(row, indent=1))
    small = row | {
        m: {k: v for k, v in row[m].items() if k != "results"} for m in ("agent", "one_question")
    }
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / f"{part}.jsonl").open("a") as file:
        file.write(json.dumps(small) + "\n")


async def from_zero(case: Case, model: BaseChatModel, repair: bool) -> dict:
    watch = SleepWatch()
    await asyncio.to_thread(prepare, case)
    # A new server per case: it keeps nothing from the last one.
    async with mcp_tools() as (tools, call_tool):
        fixes = FixRunner(connect("fixer"))
        world = World(model, tools, call_tool, fixes, wait_until_healthy)
        row = await one_case(case, world, repair)
    watch.check()
    return row


async def main(part: str, repair: bool) -> None:
    version, clean = code_version()
    cases = choose(part, version, clean, read(part))
    if part != "test" and not already_done(version, clean, read(part)):
        (RESULTS / f"{part}.jsonl").unlink(missing_ok=True)
    print(f"{len(cases)} cases, about {len(cases) * 5} minutes", flush=True)
    model = real_model()
    try:
        for number, case in enumerate(cases, 1):
            row = await patiently(partial(from_zero, case, model, repair))
            if row["agent"]["repaired"]:  # do not rely on the agent's own word
                row["agent"]["repaired"] = await asyncio.to_thread(is_healthy)
            row |= {
                "version": version if clean else f"{version}, changed",
                "model": ModelSettings().llm_model,
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
            save(part, row)
            verdict = "right" if right(row, row["agent"]) else "wrong"
            print(f"{number}/{len(cases)} {case.name}: agent {verdict}", flush=True)
    except NotFair as error:
        raise SystemExit(f"This case was not counted. {error}") from error
    except Exception as error:
        if not quota_used_up(error):
            raise
        raise SystemExit("The free quota is used up. Run the same command later.") from error
    finally:
        await asyncio.to_thread(runner.restore_shop)
    print(by_case(read(part)), table(read(part)), sep="\n\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("part", choices=("trial", "tuning", "test"))
    parser.add_argument(
        "--repair", action="store_true", help="also carry out the suggested repairs"
    )
    options = parser.parse_args()
    try:
        asyncio.run(main(options.part, options.repair))
    except KeyboardInterrupt:
        sys.exit(1)

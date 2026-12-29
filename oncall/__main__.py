"""The agent in the terminal: uv run python -m oncall --help"""

import argparse
import asyncio
import sys

from langchain_core.language_models import FakeListChatModel

from oncall.access import AccessError
from oncall.fixes import Change
from oncall.run import RunProblem, agent, real_model

ALERT = "Customers report problems with the shop."


def describe(incident: str, state: dict) -> str:
    lines = [f"{incident}: {state.get('status', 'not started')}"]
    if found := state.get("diagnosis"):
        if found["outcome"] == "fault":
            lines.append(f"Fault: {found['cause']} in {found['service']}")
        lines.append(found["explanation"])
        lines += [f"  {e['result']}: {e['quote']}" for e in found["evidence"]]
    if state.get("note"):
        lines.append(state["note"])
    if state.get("status") == "waiting for approval":
        change = Change(**state["change"])
        lines += [
            f"Suggested change: {change}",
            f"  uv run python -m oncall approve {incident} {change.id}",
            f"  uv run python -m oncall reject {incident} {change.id}",
        ]
    if "requests" in state:
        lines.append(
            f"({state['tool_calls']} tool calls, {state['requests']} model requests, "
            f"{state['tokens']} tokens)"
        )
    return "\n".join(lines)


async def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m oncall")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("investigate").add_argument("alert", nargs="?", default=ALERT)
    commands.add_parser("continue", help="after a stop or a used-up quota").add_argument("incident")
    commands.add_parser("show").add_argument("incident")
    commands.add_parser("list")
    for name in ("approve", "reject"):
        command = commands.add_parser(name)
        command.add_argument("incident")
        command.add_argument("change_id")
    wanted = parser.parse_args()

    # Only an investigation needs the language model. A decision works without it.
    needs_model = wanted.command in ("investigate", "continue")
    model = real_model() if needs_model else NoModel(responses=[""])
    async with agent(model) as running:
        if wanted.command == "list":
            for row in await running.list():
                print(f"{row['id']}  {row['opened_at']:%Y-%m-%d %H:%M}  {row['status']}")
            return
        if wanted.command == "investigate":
            incident = await running.open(wanted.alert)
            print(f"{incident}: investigating, this takes a minute or two")
        else:
            incident = wanted.incident
        try:
            if needs_model:
                state = await running.investigate(incident)
            elif wanted.command == "show":
                state = await running.state(incident)
            else:
                state = await running.decide(incident, wanted.command, wanted.change_id)
        except (RunProblem, AccessError):
            raise
        except Exception as error:
            # For example a used-up quota. Every finished step is saved.
            reason = f"{type(error).__name__}: {str(error)[:300]}"
            again = f"uv run python -m oncall continue {incident}"
            raise RunProblem(f"stopped: {reason}\nNothing is lost, go on with: {again}") from error
        print(describe(incident, state))


class NoModel(FakeListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (RunProblem, AccessError) as problem:
        sys.exit(f"{problem}")

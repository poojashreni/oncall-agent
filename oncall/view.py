"""Turns the saved state of an incident into what the dashboard shows."""

from oncall.agent import FIRST_LOOK, find_quote
from oncall.fixes import Change


def view(state: dict, working: bool, problem: str | None) -> dict:
    change = Change(**state["change"]) if state.get("change") else None
    return {
        "id": state["id"],
        "alert": state["alert"],
        "opened_at": state["opened_at"],
        "status": state.get("status", "investigating"),
        "working": working,
        "problem": problem,
        "steps": _steps(state),
        "diagnosis": state.get("diagnosis"),
        "change": {**state["change"], "id": change.id} if change else None,
        "note": state.get("note"),
        "tool_calls": state.get("tool_calls", 0),
        "requests": state.get("requests", 0),
        "tokens": state.get("tokens", 0),
    }


def _steps(state: dict) -> list[dict]:
    """Every tool result in order, and every answer that the check refused."""
    results = state.get("results", {})
    quotes: dict[str, list[str]] = {}
    for item in (state.get("diagnosis") or {}).get("evidence", []):
        quotes.setdefault(item["result"], []).append(item["quote"])

    def step(number: str, tool: str, arguments: dict) -> dict:
        parts = _parts(results[number], quotes.get(number, []))
        return {"result": number, "tool": tool, "arguments": arguments, "parts": parts}

    steps = [
        step(f"E{n}", tool, arguments)
        for n, (tool, arguments) in enumerate(FIRST_LOOK, 1)
        if f"E{n}" in results
    ]
    calls: dict[str, dict] = {}
    for message in state.get("messages", []):
        if message.type == "ai":
            calls |= {call["id"]: call for call in message.tool_calls}
        elif message.type == "tool":
            text, call = str(message.content), calls.get(message.tool_call_id, {})
            number = text.split(":", 1)[0]
            if number in results:
                steps.append(step(number, call["name"], call["args"]))
            elif text.startswith("Not accepted: "):
                steps.append({"refused": text.removeprefix("Not accepted: ")})
    return steps


def _parts(text: str, quotes: list[str]) -> list[dict]:
    """The text cut into pieces, so that the page can mark the quoted ones."""
    places = sorted(filter(None, (find_quote(quote, text) for quote in quotes)))
    parts, at = [], 0
    for start, end in places:
        start = max(start, at)
        if end <= start:
            continue
        parts += [
            {"text": text[at:start], "proof": False},
            {"text": text[start:end], "proof": True},
        ]
        at = end
    parts.append({"text": text[at:], "proof": False})
    return [part for part in parts if part["text"]]

"""Turns the results of the evaluation into numbers: uv run python -m evals.score tuning|test

Right means: the service and the kind of fault are both right. Decided by code, not by an AI.
"""

import json
import math
import sys
from pathlib import Path
from statistics import median

RESULTS = Path(__file__).with_name("results")
METHODS = {"agent": "Agent with tools", "one_question": "Same model, one question"}


def right(row: dict, answer: dict) -> bool:
    if row["cause"] is None:
        return answer["outcome"] == "healthy"
    return (answer["outcome"], answer["service"], answer["cause"]) == (
        "fault",
        row["service"],
        row["cause"],
    )


def confidence_range(good: int, total: int) -> tuple[float, float]:
    """Wilson's 95% range: where the true share probably lies, given so few cases."""
    if not total:
        return 0.0, 1.0
    z, share = 1.96, good / total
    middle = share + z * z / (2 * total)
    spread = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    below = 1 + z * z / total
    return max(0.0, (middle - spread) / below), min(1.0, (middle + spread) / below)


def score(rows: list[dict], method: str) -> dict:
    broken = [(row, row[method]) for row in rows if row["cause"]]
    healthy = [(row, row[method]) for row in rows if not row["cause"]]
    answers = [row[method] for row in rows]
    tried = [a for _, a in broken if a.get("repaired") is not None]
    return {
        "broken": len(broken),
        "right": sum(right(row, a) for row, a in broken),
        "right_service": sum(
            a["outcome"] == "fault" and a["service"] == row["service"] for row, a in broken
        ),
        "wrong": sum(a["outcome"] != "unknown" and not right(row, a) for row, a in broken),
        "gave_up": sum(a["outcome"] == "unknown" for _, a in broken),
        "healthy": len(healthy),
        "right_healthy": sum(right(row, a) for row, a in healthy),
        "false_alarms": sum(a["outcome"] == "fault" for _, a in healthy),
        "repairs_tried": len(tried),
        "repaired": sum(a["repaired"] for a in tried),
        **{
            f"typical_{name}": round(median(a[name] for a in answers)) if answers else 0
            for name in ("seconds", "tokens", "requests", "tool_calls")
        },
    }


def lines(rows: list[dict]) -> list[dict]:
    """One line per measure, with a value for each method."""
    scores = {method: score(rows, method) for method in METHODS}

    def share(good: str, total: str):
        def show(s: dict) -> str:
            if not s[total]:
                return "not measured"
            low, high = confidence_range(s[good], s[total])
            return f"{s[good]} of {s[total]} ({low:.0%} to {high:.0%})"

        return show

    measures = {
        "Right service and right cause": share("right", "broken"),
        "Right service": share("right_service", "broken"),
        "Wrong answer": lambda s: f"{s['wrong']} of {s['broken']}",
        "Said that it does not know": lambda s: f"{s['gave_up']} of {s['broken']}",
        "Healthy shop recognised": share("right_healthy", "healthy"),
        "False alarms": lambda s: f"{s['false_alarms']} of {s['healthy']}",
        "Suggested repair worked": share("repaired", "repairs_tried"),
        "Shop repaired, of all faults": lambda s: (
            share("repaired", "broken")(s) if s["repairs_tried"] else "not measured"
        ),
        "Seconds per case, median": lambda s: f"{s['typical_seconds']}",
        "Tokens per case, median": lambda s: f"{s['typical_tokens']:,}",
        "Model requests per case, median": lambda s: f"{s['typical_requests']}",
        "Tool calls per case, median": lambda s: f"{s['typical_tool_calls']}",
    }
    return [{"name": n} | {m: f(scores[m]) for m in METHODS} for n, f in measures.items()]


def table(rows: list[dict]) -> str:
    text = [f"| | {' | '.join(METHODS.values())} |", "|---|---|---|"]
    text += [f"| {' | '.join(line.values())} |" for line in lines(rows)]
    return "\n".join(text)


def overview(rows: list[dict]) -> dict | None:
    """For the dashboard."""
    if not rows:
        return None
    cases = [
        {"name": row["case"], "service": row["service"], "cause": row["cause"]}
        | {
            method: {
                "right": right(row, row[method]),
                **{key: row[method][key] for key in ("outcome", "service", "cause")},
            }
            for method in METHODS
        }
        for row in rows
    ]
    return {"model": rows[0]["model"], "lines": lines(rows), "cases": cases}


def by_case(rows: list[dict]) -> str:
    lines = []
    for row in rows:
        marks = " ".join(f"{'right' if right(row, row[m]) else 'WRONG':6}" for m in METHODS)
        lines.append(f"{row['case']:24}{marks}")
        for method in METHODS:
            answer = row[method]
            if not right(row, answer):
                said = (answer["outcome"], answer["service"], answer["cause"])
                lines.append(f"    {method}: {' '.join(filter(None, said))}")
    return "\n".join(lines)


def read(part: str) -> list[dict]:
    path = RESULTS / f"{part}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


if __name__ == "__main__":
    found = read(sys.argv[1])
    print(by_case(found), table(found), sep="\n\n")

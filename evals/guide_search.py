"""How often does the search find the right guide? uv run python -m evals.guide_search

Every question has exactly one right guide. "choose" may guide our choices, "report" may not.
"""

import json
from pathlib import Path
from typing import get_args

from oncall.guides import Method, search

QUESTIONS = Path(__file__).with_name("guide_questions.json")


def main() -> None:
    for part, questions in json.loads(QUESTIONS.read_text()).items():
        print(f"\n{part}: {len(questions)} questions")
        for method in get_args(Method):
            places = []
            for item in questions:
                names = [found["guide"] for found in search(item["question"], 3, method)]
                places.append(names.index(item["guide"]) + 1 if item["guide"] in names else None)
            first, top3 = places.count(1), sum(place is not None for place in places)
            print(f"  {method:<11} first {first:>2}   in the first three {top3:>2}")
            for item, place in zip(questions, places, strict=True):
                if place is None:
                    print(f"      missed: {item['guide']} | {item['question']}")


if __name__ == "__main__":
    main()

import json
import re

import pytest

from faults.cluster import ROOT
from oncall import guides
from oncall.guides import GUIDES_FOLDER, read_guides
from oncall.tools import ToolProblem

SECTIONS = ["What you see", "How to confirm", "How to fix", "Easily confused with"]


def test_every_guide_has_the_same_short_form():
    found = read_guides(GUIDES_FOLDER)
    assert len(found) == 15
    for guide in found:
        assert re.findall(r"^## (.+)$", guide.text, re.MULTILINE) == SECTIONS, guide.name
        assert len(guide.text.split()) < 200, guide.name  # the model reads 512 tokens at most


def test_guides_do_not_give_away_the_shop():
    names = re.compile(
        r"\b(catalog|orders|storefront|traffic generator|oncall-shop|CATALOG_URL)\b", re.I
    )
    assert [g.name for g in read_guides(GUIDES_FOLDER) if names.search(g.text)] == []


def test_every_question_belongs_to_a_guide():
    known = {g.name for g in read_guides(GUIDES_FOLDER)}
    questions = json.loads((ROOT / "evals" / "guide_questions.json").read_text())
    for part in ("choose", "report"):
        assert {q["guide"] for q in questions[part]} == known


def test_a_guide_without_title_is_refused(tmp_path):
    (tmp_path / "bad.md").write_text("no title here")
    with pytest.raises(ValueError, match="bad.md"):
        read_guides(tmp_path)


def test_database_not_running_says_what_to_do(monkeypatch):
    monkeypatch.setenv("ONCALL_DB_PORT", "1")  # nothing listens there
    monkeypatch.setattr(guides, "embed_question", lambda text: [0.0] * 384)
    with pytest.raises(ToolProblem, match="agent-db-up.sh"):
        guides.search("anything")

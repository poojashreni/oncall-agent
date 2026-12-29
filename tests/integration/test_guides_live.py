"""Needs the agent's database: scripts/agent-db-up.sh"""

import json

import psycopg
import pytest

from faults.cluster import ROOT
from oncall.guides import GUIDES_FOLDER, connect, load, read_guides, search

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module", autouse=True)
def loaded():
    load(read_guides(GUIDES_FOLDER))


def test_loading_again_leaves_no_duplicates_and_no_old_guides():
    everything = read_guides(GUIDES_FOLDER)
    try:
        load(everything[:3])
        assert len(search("a service is broken", limit=20)) == 3
    finally:
        load(everything)
        load(everything)
    assert len(search("a service is broken", limit=20)) == 15


@pytest.mark.parametrize("method", ["keywords", "embeddings", "both"])
def test_every_method_finds_an_obvious_guide(method):
    found = search("OOMKilled, exit code 137", method=method)
    assert found[0]["guide"] == "memory-limit-too-low"
    assert "Raise the memory limit" in found[0]["text"]


def test_a_rare_word_counts_more_than_a_common_one():
    # "pod" is in many guides, "OOMKilled" in few
    found = search("the pod was OOMKilled", method="keywords")
    assert found[0]["guide"] == "memory-limit-too-low"


@pytest.mark.parametrize("question", ["the and of", "?!", "'; DROP TABLE guides; --", "a & | ! b"])
def test_odd_questions_do_not_break_the_search(question):
    assert len(search(question)) == 3


def test_the_search_connection_cannot_write():
    with connect() as db, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        db.execute("DELETE FROM guides")


def test_the_right_guide_is_usually_found():
    # A guard against getting worse. The exact numbers come from evals.guide_search
    questions = json.loads((ROOT / "evals" / "guide_questions.json").read_text())["choose"]
    hits = [q["guide"] in [g["guide"] for g in search(q["question"])] for q in questions]
    assert sum(hits) >= len(hits) - 1

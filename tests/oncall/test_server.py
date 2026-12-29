import asyncio
import json

import pytest
from mcp import Client

from oncall import access, guides, server
from oncall.tools import ToolProblem


def ask(name: str, **arguments):
    async def run():
        async with Client(server.server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(run())


@pytest.fixture(autouse=True)
def no_cluster(monkeypatch, tmp_path):
    monkeypatch.setattr(access, "ACCESS_FILE", tmp_path / "missing.json")
    server._tools.cache_clear()


def test_guides_work_without_the_cluster(monkeypatch):
    monkeypatch.setattr(guides, "search", lambda question: [{"guide": "memory-leak"}])
    answer = json.loads(ask("search_guides", question="memory grows").content[0].text)
    assert answer["guides"] == [{"guide": "memory-leak"}]
    assert "not evidence" in answer["note"]


def test_missing_guides_give_a_clear_error(monkeypatch):
    def fail(question):
        raise ToolProblem("run scripts/agent-db-up.sh")

    monkeypatch.setattr(guides, "search", fail)
    answer = ask("search_guides", question="memory grows")
    assert answer.is_error and "agent-db-up.sh" in answer.content[0].text


def test_missing_cluster_access_gives_a_clear_error():
    answer = ask("list_services")
    assert answer.is_error and "reader-access.sh" in answer.content[0].text

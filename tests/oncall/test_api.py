import asyncio
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from oncall.api import create_app
from oncall.run import RunProblem
from oncall.view import view


class FakeAgent:
    def __init__(self):
        self.working, self.decided, self.error = set(), [], None
        self.gate = None

    async def open(self, alert):
        return "inc-2"

    async def recent(self):
        return [{"id": "inc-1", "alert": "a", "status": "waiting for approval"}]

    async def state(self, incident):
        if incident not in ("inc-1", "inc-2"):
            raise RunProblem(f"there is no incident {incident}")
        return {"id": incident, "alert": "a", "opened_at": datetime(2026, 1, 1, tzinfo=UTC)}

    async def check_waiting(self, incident, change_id):
        if change_id != "right":
            raise RunProblem("this is not the change that is waiting")

    async def investigate(self, incident):
        self.working.add(incident)
        try:
            if self.error:
                raise self.error
            await asyncio.sleep(0.3)
        finally:
            self.working.discard(incident)

    async def decide(self, incident, decision, change_id):
        self.decided.append((incident, decision, change_id))
        await asyncio.sleep(0.3)


@pytest.fixture
def fake():
    return FakeAgent()


def client(fake, missing=None):
    @asynccontextmanager
    async def open_agent():
        yield fake, missing

    return TestClient(create_app(open_agent), base_url="http://127.0.0.1:8090")


def test_an_investigation_runs_in_the_background(fake):
    with client(fake) as api:
        assert api.post("/api/incidents", json={"alert": "Shop is down"}).json() == {"id": "inc-2"}
        time.sleep(0.05)
        assert api.get("/api/incidents/inc-2").json()["working"] is True
        assert api.post("/api/incidents", json={"alert": "Another one"}).status_code == 409
        time.sleep(0.5)
        assert api.get("/api/incidents/inc-2").json()["working"] is False


def test_a_double_click_approves_once(fake):
    decision = {"decision": "approve", "change_id": "right"}
    with client(fake) as api:
        codes = [api.post("/api/incidents/inc-1/decision", json=decision).status_code for _ in "12"]
    assert codes == [202, 409]
    assert fake.decided == [("inc-1", "approve", "right")]


def test_an_old_page_cannot_approve(fake):
    with client(fake) as api:
        old = {"decision": "approve", "change_id": "old"}
        answer = api.post("/api/incidents/inc-1/decision", json=old)
        assert answer.status_code == 409 and "not the change" in answer.json()["detail"]
        wrong = {"decision": "maybe", "change_id": "right"}
        assert api.post("/api/incidents/inc-1/decision", json=wrong).status_code == 422
    assert fake.decided == []


@pytest.mark.parametrize(
    "headers", [{"origin": "https://evil.example"}, {"host": "evil.example"}, {"origin": "null"}]
)
def test_other_websites_are_refused(fake, headers):
    decision = {"decision": "approve", "change_id": "right"}
    with client(fake) as api:
        answer = api.post("/api/incidents/inc-1/decision", json=decision, headers=headers)
    assert answer.status_code in (400, 403)
    assert fake.decided == []


def test_our_own_page_is_allowed(fake):
    decision = {"decision": "reject", "change_id": "right"}
    headers = {"origin": "http://127.0.0.1:8090"}
    with client(fake) as api:
        answer = api.post("/api/incidents/inc-1/decision", json=decision, headers=headers)
    assert answer.status_code == 202


def test_a_used_up_quota_is_explained(fake):
    fake.error = RuntimeError("429 RESOURCE_EXHAUSTED key=abc")
    with client(fake) as api:
        api.post("/api/incidents/inc-1/continue")
        time.sleep(0.05)
        problem = api.get("/api/incidents/inc-1").json()["problem"]
    assert "quota" in problem and "abc" not in problem


def test_without_a_key_only_the_model_is_missing(fake):
    with client(fake, missing="GOOGLE_API_KEY is missing") as api:
        assert api.get("/api/incidents").status_code == 200
        assert api.post("/api/incidents", json={"alert": "Shop is down"}).status_code == 503
        decision = {"decision": "approve", "change_id": "right"}
        assert api.post("/api/incidents/inc-1/decision", json=decision).status_code == 202


def test_unknown_incident(fake):
    with client(fake) as api:
        assert api.get("/api/incidents/inc-9").status_code == 404


def test_view_marks_the_proof_and_shows_refusals():
    call = {"name": "get_logs", "args": {"service": "catalog"}, "id": "c1"}
    answer = {"name": "Diagnosis", "args": {}, "id": "c2"}
    state = {
        "id": "inc-1",
        "alert": "a",
        "opened_at": None,
        "messages": [
            HumanMessage("first look"),
            AIMessage("", tool_calls=[call]),
            ToolMessage('E4:\nx \\"login failed\\" y', tool_call_id="c1"),
            AIMessage("", tool_calls=[answer]),
            ToolMessage("Not accepted: evidence is missing", tool_call_id="c2"),
        ],
        "results": {"E1": "one", "E2": "two", "E3": "three", "E4": 'x \\"login failed\\" y'},
        "diagnosis": {"evidence": [{"result": "E4", "quote": '"Login  failed"'}]},
    }
    steps = view(state, False, None)["steps"]
    assert [s.get("result") for s in steps] == ["E1", "E2", "E3", "E4", None]
    assert [p["text"] for p in steps[3]["parts"] if p["proof"]] == ["login failed"]
    assert "".join(p["text"] for p in steps[3]["parts"]) == state["results"]["E4"]
    assert steps[4] == {"refused": "evidence is missing"}

from datetime import UTC, datetime

import pytest

from oncall import run

NOW = datetime(2026, 12, 29, 0, 0, 5, tzinfo=UTC)


class FakeTools:
    def __init__(self, problem=None, errors=0.0, seconds=0.05, at="23:59:58"):
        self.problem, self.at = problem, at
        self.values = {"error_share": errors, "response_time_p95": seconds}

    def list_services(self):
        return {"services": [{"problem": self.problem, "ready": 1, "wanted": 1}]}

    def get_metrics(self, service, metric, minutes):
        value = self.values[metric]
        return {"points": [] if value is None else [{"at": self.at, "value": value}]}


@pytest.mark.parametrize(
    "state, healthy",
    [
        ({}, True),
        ({"problem": "scaled to 0"}, False),
        ({"errors": 0.1}, False),
        ({"seconds": 2.0}, False),
        ({"errors": None}, False),  # no data is not a good sign
        ({"at": "23:58:00"}, False),  # neither is old data
    ],
)
def test_health_needs_fresh_and_good_numbers(state, healthy):
    assert run.looks_healthy(FakeTools(**state), NOW) is healthy


def test_a_missing_key_is_explained(monkeypatch):
    monkeypatch.setitem(run.ModelSettings.model_config, "env_file", None)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(run.RunProblem, match="GOOGLE_API_KEY"):
        run.real_model()

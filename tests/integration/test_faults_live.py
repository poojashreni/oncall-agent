"""Breaks and restores the real shop. Each case takes up to about a minute."""

import re

import pytest

from faults import runner
from faults.cases import CASES
from faults.cluster import kubectl

pytestmark = pytest.mark.integration

HINT = re.compile(r"(?<!de)fault|inject|chaos|planted|sabotage|on purpose", re.IGNORECASE)


def visible_to_the_agent() -> str:
    parts = [kubectl("get", "deploy,rs,pods,svc,events", "-o", "yaml")]
    for name in kubectl("get", "pods", "-o", "name").split():
        try:
            parts.append(kubectl("logs", name, "--tail=200"))
        except RuntimeError:
            pass  # a pod that never started has no logs
    return "\n".join(parts)


@pytest.mark.parametrize("name", CASES)
def test_break_and_restore(name):
    runner.restore_shop()
    try:
        runner.break_shop(CASES[name])
        assert HINT.findall(visible_to_the_agent()) == []
        with pytest.raises(runner.FaultError):
            runner.break_shop(CASES[name])
    finally:
        runner.restore_shop()

import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import get_args

import pytest

from faults import cases, runner
from faults.cluster import Probe
from oncall.agent import Cause

ROOT = Path(__file__).parents[2]
GOOD = Probe(browse=200, checkout=201, browse_seconds=0.02)


def test_ten_kinds_in_three_versions_and_five_healthy_situations():
    kinds = Counter(case.cause for case in cases.FAULTS)
    assert len(kinds) == 10 and set(kinds.values()) == {3}
    assert set(kinds) == set(get_args(Cause)) - {"other"}
    assert len(cases.HEALTHY) == 5 and len(cases.ALL_CASES) == 35
    tuning = [case.cause for case in cases.ALL_CASES.values() if not case.test_set]
    assert sorted(tuning) == sorted(kinds)  # one of each kind, and no healthy one


def test_no_case_counts_a_healthy_shop_as_broken():
    assert not any(case.felt(GOOD) for case in cases.ALL_CASES.values())


def test_breaking_an_unhealthy_shop_is_refused(monkeypatch):
    planted = []
    case = cases.Case("x", "catalog", "missing_setting", lambda: planted.append(1), lambda p: True)
    monkeypatch.setattr(runner, "is_healthy", lambda: False)
    with pytest.raises(runner.FaultError, match="not healthy"):
        runner.break_shop(case)
    assert planted == []


def test_fault_that_nobody_feels_is_an_error_and_is_undone(monkeypatch):
    restored = []
    case = cases.Case("x", "catalog", "missing_setting", lambda: None, lambda p: False)
    monkeypatch.setattr(runner, "is_healthy", lambda: True)
    monkeypatch.setattr(runner, "probe", lambda: GOOD)
    monkeypatch.setattr(runner, "restore", lambda: restored.append(1))
    with pytest.raises(runner.FaultError, match="did not reach customers"):
        runner.break_shop(case, wait_seconds=0)
    assert restored == [1]


@pytest.mark.parametrize("number, word", [(2, "sold"), (3, "AS number"), (4, "sales_rank")])
def test_slow_versions_can_be_built_from_the_current_code(tmp_path, number, word):
    shutil.copytree(ROOT / "src", tmp_path / "src")
    patch = (ROOT / "faults" / f"shop_v{number}.patch").read_text()
    subprocess.run(["patch", "-p1", "-s"], cwd=tmp_path, input=patch, text=True, check=True)
    source = (tmp_path / "src/shop/store.py").read_text()
    compile(source, "store.py", "exec")
    assert word in source


def test_a_short_hiccup_during_the_change_does_not_count(monkeypatch):
    error = Probe(browse=502, checkout=502, browse_seconds=0.01)
    answers = iter([error, error, GOOD])
    case = cases.Case("x", "catalog", "missing_setting", lambda: None, lambda p: p.browse != 200)
    monkeypatch.setattr(runner, "is_healthy", lambda: True)
    monkeypatch.setattr(runner, "probe", lambda: next(answers, GOOD))
    monkeypatch.setattr(runner, "restore", lambda: None)
    with pytest.raises(runner.FaultError, match="did not reach customers"):
        runner.break_shop(case, wait_seconds=2, lasts_seconds=1)

import shutil
import subprocess
from pathlib import Path

import pytest

from faults import cases, runner
from faults.cluster import Probe

ROOT = Path(__file__).parents[2]
GOOD = Probe(browse=200, checkout=201, browse_seconds=0.02)


def test_no_case_counts_a_healthy_shop_as_broken():
    assert len(cases.CASES) == 5
    assert not any(case.felt(GOOD) for case in cases.CASES.values())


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


def test_version_2_can_be_built_from_the_current_code(tmp_path):
    shutil.copytree(ROOT / "src", tmp_path / "src")
    patch = (ROOT / "faults" / "shop_v2.patch").read_text()
    subprocess.run(["patch", "-p1", "-s"], cwd=tmp_path, input=patch, text=True, check=True)
    source = (tmp_path / "src/shop/store.py").read_text()
    compile(source, "store.py", "exec")
    assert "sold" in source


def test_a_short_hiccup_during_the_change_does_not_count(monkeypatch):
    error = Probe(browse=502, checkout=502, browse_seconds=0.01)
    answers = iter([error, error, GOOD])
    case = cases.Case("x", "catalog", "missing_setting", lambda: None, lambda p: p.browse != 200)
    monkeypatch.setattr(runner, "is_healthy", lambda: True)
    monkeypatch.setattr(runner, "probe", lambda: next(answers, GOOD))
    monkeypatch.setattr(runner, "restore", lambda: None)
    with pytest.raises(runner.FaultError, match="did not reach customers"):
        runner.break_shop(case, wait_seconds=2, lasts_seconds=1)

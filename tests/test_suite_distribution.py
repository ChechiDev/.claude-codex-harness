"""xdist distribution (#118): a module that builds one legacy project stays on one worker."""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import cast

import pytest
from conftest import (
    ONE_WORKER_MODULES,
    TOOLKIT,
    distribution_scope,
    pytest_xdist_make_scheduler,
)

SHARED_LEGACY = re.compile(
    r'scope="module"\)\ndef \w+\([^)]*\)[^:]*:\n(?:    .*\n){0,3}?.*build_legacy'
)


def test_every_module_sharing_a_legacy_project_is_listed() -> None:
    sharing = {
        f"tests/{path.name}"
        for path in (TOOLKIT / "tests").glob("test_*.py")
        if SHARED_LEGACY.search(path.read_text(encoding="utf-8"))
    }
    assert sharing == ONE_WORKER_MODULES


@pytest.mark.parametrize("module", sorted(ONE_WORKER_MODULES))
def test_a_listed_module_is_one_unit(module: str) -> None:
    assert distribution_scope(f"{module}::test_a[x::y]") == module


def test_any_other_test_is_its_own_unit() -> None:
    nodeid = "tests/test_regate_inflight.py::test_a"
    assert distribution_scope(nodeid) == nodeid


@pytest.mark.parametrize(
    ("args", "dist", "keep"),
    [
        ((), "load", True),
        ((), "loadfile", False),
        (("--dist=load",), "load", False),
        (("--dist", "load"), "load", False),
        (("-d",), "load", False),
    ],
)
def test_the_default_scheduler_stays_for_repeated_ids_or_a_chosen_dist(
    args: tuple[str, ...], dist: str, keep: bool
) -> None:
    """Work units are keyed by test id: a test collected twice would run once."""
    options = {"dist": dist, "keepduplicates": keep}
    config = cast(
        pytest.Config,
        SimpleNamespace(
            getoption=options.__getitem__,
            getini=lambda name: [],
            invocation_params=SimpleNamespace(args=args),
        ),
    )
    assert pytest_xdist_make_scheduler(config, None) is None


def test_a_dist_chosen_in_pytest_addopts_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "-q --dist=load")
    options = {"dist": "load", "keepduplicates": False}
    config = SimpleNamespace(
        getoption=options.__getitem__,
        getini=lambda name: [],
        invocation_params=SimpleNamespace(args=()),
    )
    assert pytest_xdist_make_scheduler(cast(pytest.Config, config), None) is None

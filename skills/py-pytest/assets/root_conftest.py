"""Test selection rules of the Python profile (installed as the project's conftest.py).

Markers are the only criterion that sends a test to a job: `make test` runs
everything except `integration` and `e2e`; `make test-integration` and
`make test-e2e` run those. Two rules keep that honest:

- A test under tests/integration/ or tests/e2e/ must carry that marker: without it,
  it would run in `make test` (and its coverage) with no services. Collection fails.
- `make test` (REQUIRE_SELECTED_TESTS=1) fails when nothing ran because tests were
  deselected by anything other than the integration/e2e markers (a `-k` typo, a
  wrong `-m`): a suite deselected by mistake is red, never "no tests yet". A project
  whose only tests are integration/e2e stays green.

Both hold with pytest-xdist (`make test` runs `-n $(TEST_JOBS)`): there the workers
collect and deselect, not the controller, so each worker hands its findings to the
controller (`workeroutput`), which judges the run as a serial run would.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path

DIR_MARKERS = {"integration": "integration", "e2e": "e2e"}
NO_TESTS_COLLECTED = 5
UNMARKED = "tests outside make test's selection must carry their marker:\n  "
_DESELECTED: list[pytest.Item] = []
# Under xdist, the controller's copy of what the workers found (node ids).
_WORKER_LOST: dict[str, None] = {}
_WORKER_UNMARKED: dict[str, None] = {}


def _required_marker(item: pytest.Item, rootpath: Path) -> str | None:
    """The marker a test must carry because of where it lives, if any."""
    try:
        parts = item.path.relative_to(rootpath).parts
    except ValueError:
        return None
    if len(parts) > 2 and parts[0] == "tests":  # tests/<dir>/<file>
        return DIR_MARKERS.get(parts[1])
    return None


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Fail the collection when a test sits in a marker directory without it."""
    unmarked = [
        f"{item.nodeid} (add @pytest.mark.{marker})"
        for item in items
        if (marker := _required_marker(item, config.rootpath))
        and item.get_closest_marker(marker) is None
    ]
    if unmarked:
        workeroutput = _workeroutput(config)
        if workeroutput is not None:  # an xdist worker: the controller reports it
            workeroutput["unmarked"] = unmarked
            pytest.exit(UNMARKED + "\n  ".join(unmarked), pytest.ExitCode.USAGE_ERROR)
        raise pytest.UsageError(UNMARKED + "\n  ".join(unmarked))


def pytest_deselected(items: list[pytest.Item]) -> None:
    """Remember what -m/-k deselected, to judge an empty run."""
    _DESELECTED.extend(items)


def _workeroutput(config: pytest.Config) -> dict[str, Any] | None:
    """What an xdist worker sends its controller; None outside a worker."""
    output: dict[str, Any] | None = getattr(config, "workeroutput", None)
    return output


def _lost() -> list[str]:
    """Deselected tests that make test must run (not integration/e2e)."""
    return [
        item.nodeid
        for item in _DESELECTED
        if not any(item.get_closest_marker(m) for m in DIR_MARKERS.values())
    ]


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: object, error: object) -> None:  # noqa: ARG001  # xdist hook signature
    """xdist controller: keep what a worker found (it collected, not the controller)."""
    output: dict[str, Any] = getattr(node, "workeroutput", None) or {}
    _WORKER_LOST.update(dict.fromkeys(output.get("lost_deselected", ())))
    _WORKER_UNMARKED.update(dict.fromkeys(output.get("unmarked", ())))


def _red(session: pytest.Session, line: str) -> None:
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_line(line, red=True)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """An empty run is red when tests other than integration/e2e were deselected."""
    workeroutput = _workeroutput(session.config)
    if workeroutput is not None:  # an xdist worker: its controller judges the run
        workeroutput["lost_deselected"] = _lost()
        return
    if _WORKER_UNMARKED:
        _red(session, UNMARKED + "\n  ".join(_WORKER_UNMARKED))
        session.exitstatus = pytest.ExitCode.USAGE_ERROR
        return
    if (
        exitstatus != NO_TESTS_COLLECTED
        or os.environ.get("REQUIRE_SELECTED_TESTS") != "1"
    ):
        return
    lost = [*_lost(), *_WORKER_LOST]
    if lost:
        _red(
            session,
            f"no test ran: {len(lost)} test(s) deselected that make test must run "
            f"(e.g. {lost[0]}); check -k/-m/PYTEST_ADDOPTS",
        )
        session.exitstatus = pytest.ExitCode.TESTS_FAILED

"""The gates run project-sync (GitHub Project mirror, delivery 3): the pieces.

- `project_sync.py --gate`: silent without `[project]`; any failure is a WARN that
  names `make project-sync` (the gate's verdict and exit code are not its business).
- `--budget SECONDS`: the whole run is bounded; a run cut short resumes without
  duplicates on the next `make project-sync`.
- One sync at a time per checkout (a lock in the git dir); leftovers of a killed run
  (the map's temporary files) are swept by the next run.
- The close manifest (`_close_scope`) admits the map files `progress/project_items/`
  the sync writes, only with `[project]` and only valid entries of that Project, so
  they reach git in the close without the human committing them.

Nothing here reaches the network: GitHub is the in-memory fake of test_project_sync.
"""

from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import _close_scope as cs
import project_sync
import pytest
from conftest import TOOLKIT
from test_project_sync import BASIC, MAP_DIR, PROJECT_TOML, FakeGitHub, _map, _write_plan

ITEM = "PVTI_001"
ENTRY: dict[str, Any] = {
    "schema": 1,
    "project": "acme/7",
    "item": ITEM,
    "level": "Task",
    "plan_id": "1.1",
    "title": "Parser",
    "branch": "feat/1.1-parser",
    "pr": None,
    "superseded": False,
}


def _git(root: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return res.stdout


def _init_git(root: Path) -> None:
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _write_plan(root, BASIC)
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    return root


def _run(gh: FakeGitHub, *args: str) -> int:
    return project_sync.main(list(args), runner=gh)


# ── --gate: silent opt-in, WARN on failure ───────────────────────────────────


def test_gate_mode_without_project_prints_nothing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "harness.toml").unlink()
    gh = FakeGitHub()
    assert _run(gh, "--gate") == 0
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "")
    assert gh.calls == []


def test_gate_mode_failure_is_a_warn_naming_make_project_sync(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(argv: Sequence[str], timeout: float) -> project_sync.Result:
        return project_sync.Result(1, "", "HTTP 502: server error")

    assert project_sync.main(["--gate"], runner=broken) == project_sync.GATE_WARNED
    err = capsys.readouterr().err
    assert "[WARN]" in err and "[FAIL]" not in err
    assert "make project-sync" in err
    assert "verdict stands" in err


def test_gate_mode_invalid_config_is_a_warn(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "harness.toml").write_text('[project]\nowner = "acme"\n')  # no number
    gh = FakeGitHub()
    assert _run(gh, "--gate") == project_sync.GATE_WARNED
    err = capsys.readouterr().err
    assert "[WARN]" in err and "[FAIL]" not in err
    assert gh.calls == []


def test_gate_mode_success_syncs(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh, "--gate") == 0
    assert len(gh.items) == 7
    assert {e["plan_id"] for e in _map(project)} == {
        "01",
        "02",
        "1.1",
        "1.1.1",
        "1.1.2",
        "1.2",
        "1.2.1",
    }


# ── --budget: bounded, resumable ─────────────────────────────────────────────


class Clock:
    """A fake monotonic clock: every gh call costs `step` seconds."""

    def __init__(self, step: float) -> None:
        self.now, self.step = 1000.0, step

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock(step=1.0)
    monkeypatch.setattr(project_sync, "monotonic", fake)
    return fake


def _slow(gh: FakeGitHub, clock: Clock) -> project_sync.Runner:
    def runner(argv: Sequence[str], timeout: float) -> project_sync.Result:
        clock.now += clock.step
        return gh(argv, timeout)

    return runner


def test_budget_cuts_a_long_first_sync_and_the_next_run_resumes(
    project: Path, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    # a read, 9 field-creates, a re-read and pr list come first: 20 s stop inside the items
    assert project_sync.main(["--gate", "--budget", "20"], runner=_slow(gh, clock)) == 3
    err = capsys.readouterr().err
    assert "budget" in err and "make project-sync" in err and "[WARN]" in err
    assert len(gh.calls) <= 20
    created = set(gh.items)
    assert 0 < len(created) < 7
    assert {e["item"] for e in _map(project)} == created  # every created item mapped
    assert project_sync.main([], runner=_slow(gh, clock)) == 0
    assert len(gh.items) == 7  # resumed, no duplicates
    gh.calls.clear()
    assert project_sync.main([], runner=_slow(gh, clock)) == 0
    assert gh.writes == []


def test_budget_bounds_every_call_timeout(project: Path, clock: Clock) -> None:
    gh = FakeGitHub()
    start = clock.now
    assert project_sync.main(["--budget", "5"], runner=_slow(gh, clock)) == 1
    for at, timeout in zip(range(len(gh.timeouts)), gh.timeouts, strict=True):
        assert timeout <= 5 - at + 1e-9  # never past the deadline
    assert clock.now - start <= 5 + clock.step


def test_budget_used_up_is_never_swallowed_by_the_pr_lookup(
    project: Path, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    # read, 9 field-creates, re-read: the budget ends right before `gh pr list`
    assert project_sync.main(["--gate", "--budget", "11"], runner=_slow(gh, clock)) == 3
    err = capsys.readouterr().err
    assert "budget" in err
    assert "PR field is left" not in err
    assert gh.items == {}


def test_the_watchdog_stops_a_stalled_run(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(project_sync, "WATCHDOG_GRACE", 0)

    def stalled(argv: Sequence[str], timeout: float) -> project_sync.Result:
        time.sleep(30)  # ignores its timeout: only the watchdog can end it
        return project_sync.Result(0, "", "")

    started = time.monotonic()
    assert project_sync.main(["--gate", "--budget", "1"], runner=stalled) == 3
    assert time.monotonic() - started < 10
    assert "watchdog" in capsys.readouterr().err


def test_a_pending_close_repair_defers_every_map_write(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_git(project)
    git_dir = project / _git(project, "rev-parse", "--git-dir").strip()
    (git_dir / "harness-doc-repair-1.1.1.json").write_text("{}")
    gh = FakeGitHub()
    assert _run(gh, "--gate") == 3
    assert gh.calls == []
    assert not (project / MAP_DIR).exists()
    assert "close repair is pending" in capsys.readouterr().err
    assert _run(FakeGitHub(), "--dry-run") == 0  # a look changes nothing: allowed


@pytest.mark.parametrize("value", ["0", "601"])
def test_budget_out_of_range_is_usage(project: Path, value: str) -> None:
    assert _run(FakeGitHub(), "--budget", value) == 2


# ── one sync at a time; leftovers swept ──────────────────────────────────────


@pytest.fixture
def held_lock(project: Path) -> Iterator[None]:
    _init_git(project)
    path = Path(_git(project, "rev-parse", "--git-path", "harness-project-sync.lock").strip())
    lock = (project / path) if not path.is_absolute() else path
    with lock.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


@pytest.mark.usefixtures("held_lock")
def test_a_second_sync_in_the_same_checkout_waits_for_nothing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    assert _run(gh, "--gate") == project_sync.GATE_WARNED
    assert gh.calls == []
    err = capsys.readouterr().err
    assert "another project-sync" in err and "[WARN]" in err


def test_leftover_temporary_files_are_swept(project: Path) -> None:
    folder = project / MAP_DIR
    folder.mkdir(parents=True)
    leftover = folder / f".project-sync-{ITEM}.k3x9_q.tmp"
    leftover.write_text("{half")
    keep = folder / "notes.txt"  # not the sync's: never touched
    keep.write_text("x")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert not leftover.exists()
    assert keep.exists()


def test_a_tracked_file_with_the_temporary_shape_is_kept(project: Path) -> None:
    _init_git(project)
    folder = project / MAP_DIR
    folder.mkdir(parents=True)
    tracked = folder / f".project-sync-{ITEM}.k3x9_q.tmp"
    tracked.write_text("someone's\n")
    _git(project, "add", "-f", str(tracked))
    assert _run(FakeGitHub()) == 0
    assert tracked.exists()


def test_dry_run_sweeps_nothing(project: Path) -> None:
    folder = project / MAP_DIR
    folder.mkdir(parents=True)
    leftover = folder / f".project-sync-{ITEM}.k3x9_q.tmp"
    leftover.write_text("{half")
    assert _run(FakeGitHub(), "--dry-run") == 0
    assert leftover.exists()


# ── the close manifest admits the map ────────────────────────────────────────


def _leaf() -> dict[str, Any]:
    return {
        "id": "1.1.1",
        "phase": "01",
        "issue": "",
        "files": ["src/pkg/user.py"],
        "spec": "docs/plan/phase-01-p01/1.1.1-user.md",
        "migrates": [],
    }


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _init_git(root)
    (root / "README.md").write_text("x\n")
    (root / "harness.toml").write_text(PROJECT_TOML)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _write_entry(root: Path, name: str = ITEM, **change: Any) -> Path:
    path = root / MAP_DIR / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**ENTRY, "item": name, **change}, indent=2) + "\n")
    return path


def _config_commit(root: Path, text: str) -> None:
    (root / "harness.toml").write_text(text)
    _git(root, "commit", "-q", "-am", "config")


def test_close_admits_new_map_entries_of_the_project(repo: Path) -> None:
    _write_entry(repo)
    _write_entry(repo, "PVTI_002", level="Phase", plan_id="01", title="Base", branch="")
    report = cs.check(repo, "1.1.1", _leaf())
    assert report.ok, report.explain()
    assert {f"{MAP_DIR}/{ITEM}.json", f"{MAP_DIR}/PVTI_002.json"} <= set(report.allowed)


def test_close_admits_changed_and_deleted_map_entries(repo: Path) -> None:
    _write_entry(repo)
    _write_entry(repo, "PVTI_002")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "map")
    _write_entry(repo, pr=12)
    (repo / MAP_DIR / "PVTI_002.json").unlink()
    report = cs.check(repo, "1.1.1", _leaf())
    assert report.ok, report.explain()
    assert f"{MAP_DIR}/PVTI_002.json" in report.allowed


def test_deleting_an_entry_of_another_project_or_a_link_is_foreign(repo: Path) -> None:
    _write_entry(repo, project="acme/8")
    (repo / MAP_DIR / "PVTI_002.json").symlink_to("PVTI_001.json")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "map")
    (repo / MAP_DIR / f"{ITEM}.json").unlink()
    (repo / MAP_DIR / "PVTI_002.json").unlink()
    report = cs.check(repo, "1.1.1", _leaf())
    assert report.disallowed == (f"{MAP_DIR}/{ITEM}.json", f"{MAP_DIR}/PVTI_002.json")


def test_files_cannot_widen_the_map(repo: Path) -> None:
    """A `files:` entry in the map namespace admits nothing the map rule refuses."""
    rel = f"{MAP_DIR}/{ITEM}.json"
    path = _write_entry(repo)
    path.write_text("smuggled\n")
    report = cs.check(repo, "1.1.1", {**_leaf(), "files": [rel]})
    assert report.disallowed == (rel,)


def test_without_project_the_map_stays_foreign(repo: Path) -> None:
    _config_commit(repo, "")
    _write_entry(repo)
    report = cs.check(repo, "1.1.1", _leaf())
    assert report.disallowed == (f"{MAP_DIR}/{ITEM}.json",)


def test_invalid_project_config_keeps_the_map_foreign(repo: Path) -> None:
    _config_commit(repo, '[project]\nowner = "acme"\n')
    _write_entry(repo)
    assert cs.check(repo, "1.1.1", _leaf()).disallowed == (f"{MAP_DIR}/{ITEM}.json",)


@pytest.mark.parametrize(
    ("name", "change"),
    [
        (ITEM, {"project": "acme/8"}),  # another Project's entry
        (ITEM, {"item": "PVTI_009"}),  # name and item differ
        (ITEM, {"level": "Epic"}),  # no such level (Phase, Task and Subtask are)
        (ITEM, {"payload": "smuggled"}),  # extra key
        (ITEM, {"pr": "12"}),
        ("bad name", {}),
    ],
    ids=["other-project", "item-mismatch", "level", "extra-key", "pr-type", "name"],
)
def test_close_refuses_what_is_not_a_map_entry(
    repo: Path, name: str, change: dict[str, Any]
) -> None:
    path = _write_entry(repo, name, **change)
    if "item" in change:
        data = json.loads(path.read_text())
        data["item"] = change["item"]
        path.write_text(json.dumps(data))
    report = cs.check(repo, "1.1.1", _leaf())
    assert not report.ok
    assert report.disallowed == (path.relative_to(repo).as_posix(),)


@pytest.mark.parametrize(
    "rel",
    [
        f"{MAP_DIR}/{ITEM}.txt",
        f"{MAP_DIR}/.{ITEM}.k3x9_q.tmp",
        f"{MAP_DIR}/sub/{ITEM}.json",
        f"{MAP_DIR}/{ITEM}.json.bak",
        f"progress/project_items_x/{ITEM}.json",
    ],
)
def test_close_refuses_other_paths_under_the_map(repo: Path, rel: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ENTRY))
    assert cs.check(repo, "1.1.1", _leaf()).disallowed == (rel,)


def test_close_refuses_a_symlinked_map_entry(repo: Path, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps(ENTRY))
    link = repo / MAP_DIR / f"{ITEM}.json"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    assert not cs.check(repo, "1.1.1", _leaf()).ok


def test_close_refuses_entries_under_a_symlinked_map_dir(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / f"{ITEM}.json").write_text(json.dumps(ENTRY))
    (repo / "progress").mkdir()
    (repo / MAP_DIR).symlink_to(outside)
    assert not cs.check(repo, "1.1.1", _leaf()).ok


def test_issue_close_admits_the_map_too(repo: Path) -> None:
    _write_entry(repo)
    leaf = {**_leaf(), "id": "ISS-7.2", "phase": "", "issue": "ISS-7", "spec": ""}
    report = cs.check(repo, "ISS-7.2", leaf)
    assert f"{MAP_DIR}/{ITEM}.json" in report.allowed


def test_map_admission_without_a_root_fails_closed() -> None:
    """Pure evaluate() without a root admits no map file (fail closed)."""
    change = cs.Change(f"{MAP_DIR}/{ITEM}.json", None, "?", "?")
    report = cs.evaluate("1.1.1", _leaf(), [change], None)
    assert report.disallowed == (f"{MAP_DIR}/{ITEM}.json",)


# ── review_with_codex.sh: when the gates run it, and how its end is reported ─


GATE_SCRIPT = TOOLKIT / "lib" / "review_with_codex.sh"
# A stand-in project_sync.py answers --configured like the real one would here.
CONFIGURED = (
    "import sys\n"
    "if '--configured' in sys.argv:\n"
    "    sys.exit(0 if '[project]' in open('harness.toml').read().replace('# [', '')"
    " else 1)\n"
)


def _wrapper() -> str:
    """project_sync_due / project_sync_after, cut from the gate script as they are."""
    text = GATE_SCRIPT.read_text()
    start = text.index("PROJECT_SYNC_BUDGET=")
    end = text.index("\n}\n", text.index("project_sync_after_close() {")) + 3
    return text[start:end]


def _bash(tmp: Path, body: str, rc: int = 0, toml: str = PROJECT_TOML) -> Any:
    fake = tmp / "fakeharness"
    fake.mkdir(exist_ok=True)
    (fake / "project_sync.py").write_text(
        f"{CONFIGURED}open('ran', 'a').write(' '.join(sys.argv[1:]) + '\\n')\nsys.exit({rc})\n"
    )
    work = tmp / "work"
    work.mkdir(exist_ok=True)
    (work / "harness.toml").write_text(toml)
    script = (
        "set -uo pipefail\n"
        f". {TOOLKIT / 'lib' / '_colors.sh'}\n"
        f"HARNESS_DIR={fake}\n{_wrapper()}\n{body}\n"
    )
    return subprocess.run(
        ["bash", "-c", script], cwd=work, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    ("case", "due"),
    [
        (("code", "1.1.1", "APPROVED", ""), True),
        (("code", "1.1.1", "CHANGES_REQUESTED", ""), True),
        (("task-close", "1.1", "CHANGES_REQUESTED", ""), True),
        (("phase-close", "01", "PHASE_CLOSE_APPROVED", ""), True),
        (("plan", "1.1.1", "PLAN_APPROVED", "PLAN_APPROVED"), True),
        (("task", "1.1", "TASK_APPROVED", "TASK_APPROVED"), True),
        (("phase", "01", "PHASE_APPROVED", "PHASE_APPROVED"), True),
        (("roadmap", "roadmap", "ROADMAP_APPROVED", "ROADMAP_APPROVED"), True),
        (("close", "1.1.1", "", ""), True),
        (("close", "ISS-3.1", "", ""), False),
        (("plan", "1.1.1", "CHANGES_REQUESTED", "PLAN_APPROVED"), False),
        (("phase", "01", "CHANGES_REQUESTED", "PHASE_APPROVED"), False),
        (("code", "ISS-3.1", "APPROVED", ""), False),
        (("plan", "ISS-3.1", "PLAN_APPROVED", "PLAN_APPROVED"), False),
        (("issue", "ISS-3", "ISSUE_APPROVED", "ISSUE_APPROVED"), False),
        (("stack", "stack", "STACK_APPROVED", "STACK_APPROVED"), False),
        (("releases", "releases", "RELEASES_APPROVED", "RELEASES_APPROVED"), False),
        (("issue-draft", "draft", "DRAFT_APPROVED", "DRAFT_APPROVED"), False),
    ],
)
def test_which_gates_run_the_mirror(tmp_path: Path, case: tuple[str, ...], due: bool) -> None:
    gate, sid, token, approval = case
    res = _bash(tmp_path, f'project_sync_due {gate} {sid} "{token}" "{approval}"; echo "rc=$?"')
    assert ("rc=0" in res.stdout) is due, res.stdout + res.stderr


@pytest.mark.parametrize(
    ("rc", "warned"), [(0, False), (3, False), (1, True), (2, True), (139, True)]
)
def test_the_wrapper_never_changes_the_gate_exit_code(
    tmp_path: Path, rc: int, warned: bool
) -> None:
    res = _bash(tmp_path, 'project_sync_after; echo "after=$?"', rc=rc)
    assert "after=0" in res.stdout, res.stdout + res.stderr
    assert ("run make project-sync" in res.stderr) is warned, res.stderr
    ran = (tmp_path / "work" / "ran").read_text()
    assert ran == "--gate --budget 120\n"


def test_the_wrapper_survives_errexit(tmp_path: Path) -> None:
    res = _bash(tmp_path, 'set -e; project_sync_after; echo "after=$?"', rc=1)
    assert "after=0" in res.stdout, res.stdout + res.stderr


@pytest.mark.parametrize("toml", ["", '[pr]\ngh = "gh"\n', "# [project]\n"])
def test_without_project_nothing_is_launched_nor_printed(tmp_path: Path, toml: str) -> None:
    """(The stand-in answers --configured: `ran` records only a real mirror run.)"""
    res = _bash(tmp_path, 'project_sync_after; echo "after=$?"', rc=1, toml=toml)
    assert res.stdout == "after=0\n" and res.stderr == ""
    assert not (tmp_path / "work" / "ran").exists()


def test_the_gate_script_calls_it_only_after_the_final_verdict() -> None:
    text = GATE_SCRIPT.read_text()
    call = text.index(
        'if project_sync_due "$PHASE" "$ID" "$TOKEN" "$SEAL_ON"; then project_sync_after; fi'
    )
    assert text.index('attempt_end "$STEP" "$ID" ok "$TOKEN"') < call
    assert text.count("project_sync_after;") == 1


def test_every_close_runs_the_mirror_after_its_pr_step() -> None:
    """Both ways a subtask closes (the doc gate, `close` again): after the close commit
    and the PR step, which needs a clean tree and gives the card its PR."""
    text = GATE_SCRIPT.read_text()
    pr, mirror = 'open_pr_if_due "$1"', 'project_sync_after_close "$1"'
    retry = text.index("  close)   [ -n")
    assert text.index(pr, retry) < text.index(mirror, retry) < text.index("exit 0", retry)
    doc = text.index('  close_attempt "$ID" || exit 1')
    mirror = 'project_sync_after_close "$ID"'
    assert text.index('open_pr_if_due "$ID"', doc) < text.index(mirror, doc)
    assert text.index(mirror, doc) < text.index("exit 0", doc)


@pytest.mark.parametrize(
    ("sid", "rc", "ran"), [("1.1.1", 0, True), ("1.1.1", 1, True), ("ISS-3.1", 0, False)]
)
def test_the_mirror_after_a_close_never_changes_its_exit(
    tmp_path: Path, sid: str, rc: int, ran: bool
) -> None:
    (tmp_path / "work").mkdir()
    _init_git(tmp_path / "work")
    res = _bash(tmp_path, f'project_sync_after_close {sid}; echo "after=$?"', rc=rc)
    assert "after=0" in res.stdout, res.stdout + res.stderr
    assert (tmp_path / "work" / "ran").exists() is ran


@pytest.mark.parametrize("name", [f"{ITEM}.json", ".gitignore"])
def test_a_map_committed_by_an_old_release_waits_for_the_next_gate(
    tmp_path: Path, name: str
) -> None:
    """Its files are tracked: written after the close they would leave the tree dirty,
    and a PR step to retry refuses that."""
    work = tmp_path / "work"
    (work / MAP_DIR).mkdir(parents=True)
    _init_git(work)
    (work / MAP_DIR / name).write_text(json.dumps(ENTRY))
    _git(work, "add", "-f", ".")
    _git(work, "commit", "-qm", "map")
    res = _bash(tmp_path, 'project_sync_after_close 1.1.1; echo "after=$?"')
    assert "after=0" in res.stdout and not (work / "ran").exists()


def test_a_map_git_cannot_list_waits_with_a_warning(tmp_path: Path) -> None:
    body = 'git() { return 128; }; project_sync_after_close 1.1.1; echo "after=$?"'
    res = _bash(tmp_path, body)
    assert "after=0" in res.stdout and not (tmp_path / "work" / "ran").exists()
    assert "[WARN]" in res.stderr and "make project-sync" in res.stderr


def test_a_hangup_during_the_mirror_keeps_the_gate_exit_code(tmp_path: Path) -> None:
    fake = tmp_path / "fakeharness"
    fake.mkdir()
    (fake / "project_sync.py").write_text(f"{CONFIGURED}import time\ntime.sleep(30)\n")
    work = tmp_path / "work"
    work.mkdir()
    (work / "harness.toml").write_text(PROJECT_TOML)
    script = (
        f". {TOOLKIT / 'lib' / '_colors.sh'}\nHARNESS_DIR={fake}\n{_wrapper()}\n"
        'project_sync_after; echo "after=$?"\n'
    )
    proc = subprocess.Popen(
        ["bash", "-c", script],
        cwd=work,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    time.sleep(1.0)
    os.killpg(proc.pid, signal.SIGHUP)
    out, err = proc.communicate(timeout=20)
    assert "after=0" in out, out + err
    assert "run make project-sync" in err


# ── no map write under another harness run; the close and the PR wait for a sync ─


@pytest.fixture
def live_gate(project: Path) -> Iterator[int]:
    """A live process that looks like a gate run, marked as one of this project."""
    _init_git(project)
    proc = subprocess.Popen(["bash", "-c", "exec -a review_with_codex.sh sleep 60"])
    runs = project / _git(project, "rev-parse", "--git-path", "harness-gate-runs").strip()
    runs.mkdir(parents=True, exist_ok=True)
    (runs / f"run_{proc.pid}").write_text("")
    time.sleep(0.2)
    yield proc.pid
    proc.kill()
    proc.wait()


def test_no_map_write_while_another_gate_runs(
    project: Path, live_gate: int, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    assert _run(gh, "--gate") == project_sync.GATE_WARNED
    assert gh.calls == []
    assert f"a gate of this project is running (pid {live_gate})" in capsys.readouterr().err


def test_the_gate_that_launched_the_sync_does_not_stop_it(
    project: Path, live_gate: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "getppid", lambda: live_gate)
    gh = FakeGitHub()
    assert _run(gh, "--gate") == 0
    assert len(gh.items) == 7


@pytest.mark.usefixtures("held_lock")
def test_busy_while_a_sync_holds_the_lock(project: Path) -> None:
    assert project_sync.main(["--busy"]) == 0


def test_not_busy_without_a_sync(project: Path) -> None:
    _init_git(project)
    assert project_sync.main(["--busy"]) == 1


def test_a_symlinked_lock_is_refused(project: Path, tmp_path: Path) -> None:
    _init_git(project)
    target = tmp_path / "elsewhere.lock"
    lock = project / _git(project, "rev-parse", "--git-path", project_sync.LOCK_NAME).strip()
    lock.symlink_to(target)
    gh = FakeGitHub()
    assert _run(gh, "--gate") == project_sync.GATE_WARNED
    assert gh.calls == [] and not target.exists()


def test_a_gh_timeout_cut_by_the_budget_is_the_budget(
    project: Path, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    slow = _slow(gh, clock)

    def runner(argv: Sequence[str], timeout: float) -> project_sync.Result:
        if list(argv[1:3]) == ["pr", "list"]:
            raise subprocess.TimeoutExpired(argv, timeout)
        return slow(argv, timeout)

    assert project_sync.main(["--gate", "--budget", "12"], runner=runner) == 3
    err = capsys.readouterr().err
    assert "budget" in err and "PR field is left" not in err
    assert gh.items == {}


# ── the close re-checks what git staged under the map ────────────────────────


def test_staged_map_must_be_what_was_admitted(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    path = _write_entry(repo)
    _git(repo, "add", "-A")
    assert cs.staged_map_problems(repo) == []
    path.write_text("smuggled\n")
    _git(repo, "add", "-A")
    _write_entry(repo)  # the tree looks valid again; the index does not
    assert cs.staged_map_problems(repo) == [f"{MAP_DIR}/{ITEM}.json"]
    assert cs.main(["staged", "1.1.1"]) == 1


def test_staged_map_deletion_of_an_entry_is_admitted(repo: Path) -> None:
    _write_entry(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "map")
    _git(repo, "rm", "-q", f"{MAP_DIR}/{ITEM}.json")
    assert cs.staged_map_problems(repo) == []


def test_a_file_at_the_map_root_is_foreign_even_in_files(repo: Path) -> None:
    rel = MAP_DIR.as_posix()
    (repo / "progress").mkdir()
    (repo / rel).write_text(json.dumps(ENTRY))
    report = cs.check(repo, "1.1.1", {**_leaf(), "files": [rel]})
    assert report.disallowed == (rel,)


def test_a_term_to_the_gate_alone_stops_the_mirror(tmp_path: Path) -> None:
    fake = tmp_path / "fakeharness"
    fake.mkdir()
    (fake / "project_sync.py").write_text(f"{CONFIGURED}import time\ntime.sleep(30)\n")
    work = tmp_path / "work"
    work.mkdir()
    (work / "harness.toml").write_text(PROJECT_TOML)
    script = (
        f". {TOOLKIT / 'lib' / '_colors.sh'}\nHARNESS_DIR={fake}\n{_wrapper()}\n"
        'project_sync_after; echo "after=$?"\n'
    )
    proc = subprocess.Popen(
        ["bash", "-c", script], cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    time.sleep(1.0)
    started = time.monotonic()
    proc.send_signal(signal.SIGTERM)  # the gate only, not its process group
    out, err = proc.communicate(timeout=20)
    assert time.monotonic() - started < 10  # forwarded: the mirror did not run to its end
    assert "after=0" in out, out + err
    assert "run make project-sync" in err


def test_busy_is_not_even_asked_without_project(tmp_path: Path) -> None:
    res = _bash(tmp_path, 'project_sync_busy; echo "busy=$?"', rc=0, toml="")
    assert res.stdout == "busy=1\n"
    assert not (tmp_path / "work" / "ran").exists()


def test_legacy_temporary_files_are_swept_too(project: Path) -> None:
    folder = project / MAP_DIR
    folder.mkdir(parents=True)
    legacy = folder / f".{ITEM}.k3x9_q.tmp"  # what the first releases left
    legacy.write_text("{half")
    assert _run(FakeGitHub()) == 0
    assert not legacy.exists()


def test_git_queries_share_the_budget(
    project: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[float | None] = []
    real = subprocess.run

    def spy(argv: Sequence[str], *args: Any, **kwargs: Any) -> Any:
        if list(argv[:1]) == ["git"] and argv[1] == "log":
            seen.append(kwargs.get("timeout"))
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout") or 0)
        return real(argv, *args, **kwargs)

    _init_git(project)
    monkeypatch.setattr(subprocess, "run", spy)
    gh = FakeGitHub()
    assert project_sync.main(["--gate", "--budget", "60"], runner=_slow(gh, clock)) == 3
    assert seen and all(t is not None and 0 < t <= 60 for t in seen)
    assert "during git log" in capsys.readouterr().err


def test_staged_map_in_a_nested_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "mono"
    app = repo / "app"
    app.mkdir(parents=True)
    _init_git(repo)
    (app / "harness.toml").write_text(PROJECT_TOML)
    (repo / "README.md").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    path = _write_entry(app)
    path.write_text("smuggled\n")
    _git(repo, "add", "-A")
    _write_entry(app)  # valid on disk, not in the index
    monkeypatch.chdir(app)
    assert cs.staged_map_problems(app) == [f"{MAP_DIR}/{ITEM}.json"]


def test_no_map_change_after_the_budget(
    project: Path, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    assert project_sync.main([], runner=gh) == 0
    entry = next(e for e in _map(project) if e["plan_id"] == "1.2")
    _write_plan(project, {"01": ("Foundations", [("1.1", "Parser", []), ("1.3", "Graph", [])])})
    # every read in budget, then the clock jumps past it before the local re-pairing
    clock.step = 0.0

    def late(argv: Sequence[str], timeout: float) -> project_sync.Result:
        res = gh(argv, timeout)
        if list(argv[1:3]) == ["pr", "list"]:
            clock.now += 100
        return res

    before = {p.name: p.read_text() for p in (project / MAP_DIR).iterdir()}
    assert project_sync.main(["--gate", "--budget", "50"], runner=late) == 3
    assert "budget" in capsys.readouterr().err
    after = {p.name: p.read_text() for p in (project / MAP_DIR).iterdir()}
    assert after == before, entry


def test_sigterm_stops_the_gh_call_in_flight(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    _write_plan(root, BASIC)
    pid_file = tmp_path / "gh.pid"
    gh = tmp_path / "gh"
    gh.write_text(f"#!/bin/sh\necho $$ > {pid_file}\nexec sleep 60\n")
    gh.chmod(0o755)
    (root / "harness.toml").write_text(PROJECT_TOML + f"[pr]\ngh = {json.dumps(str(gh))}\n")
    proc = subprocess.Popen(
        [sys.executable, str(TOOLKIT / "lib" / "project_sync.py"), "--gate"],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text().strip():
            break
        time.sleep(0.1)
    gh_pid = int(pid_file.read_text())
    proc.send_signal(signal.SIGTERM)
    _, err = proc.communicate(timeout=20)
    assert proc.returncode == project_sync.GATE_WARNED, err
    assert "stopped by a signal" in err
    with pytest.raises(ProcessLookupError):
        os.kill(gh_pid, 0)


@pytest.mark.parametrize(
    ("toml", "configured"),
    [
        (PROJECT_TOML, 0),
        ('project.owner = "acme"\nproject.number = 7\n', 0),  # dotted keys
        ("['project']\nowner = \"acme\"\nnumber = 7\n", 0),
        ('note = """\n[project]\n"""\n', 1),  # a header inside a string
        ('[project]\nowner = "acme"\n', 0),  # invalid: the gate's sync warns
        ('[pr]\ngh = "gh"\n', 1),
    ],
)
def test_configured_follows_the_toml_parser(project: Path, toml: str, configured: int) -> None:
    (project / "harness.toml").write_text(toml)
    assert project_sync.main(["--configured"]) == configured


def test_a_signal_during_an_optional_lookup_stops_the_run(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    calls: list[list[str]] = []

    def runner(argv: Sequence[str], timeout: float) -> project_sync.Result:
        calls.append(list(argv))
        if list(argv[1:3]) == ["pr", "list"]:
            os.kill(os.getpid(), signal.SIGTERM)  # the gate forwards a TERM here
        return gh(argv, timeout)

    assert project_sync.main(["--gate"], runner=runner) == project_sync.GATE_WARNED
    after = calls[next(i for i, c in enumerate(calls) if c[1:3] == ["pr", "list"]) + 1 :]
    assert after == []
    assert "stopped by a signal" in capsys.readouterr().err


def test_a_head_entry_with_invalid_utf8_is_not_admitted(project: Path) -> None:
    path = _write_entry(project)
    path.write_bytes(path.read_bytes().replace(b'"title": "', b'"title": "\xff', 1))
    _init_git(project)
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "init")
    assert cs._head_regular_blob(project, f"{MAP_DIR}/{ITEM}.json") is None

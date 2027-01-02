"""A pair of parallel tasks on two clones, end to end (step 12b of the parallel design).

One bare origin, two clones, two GitHub logins and two machines. ana's project is the one
of test_parallel_real_e2e, with shared test services, so only the other machine lets bea
in. bea links her own clone and takes the line with `make parallel-join`. Both lines work
at the same time, mirror the same phase into one Project, and publish at the same time; a
commit of a third person on main makes bea solve a conflict in code (D6).

The machine of bea is a copy of the toolkit whose only change is where the machine id is
read from: the gates run as processes of their own.
"""

from __future__ import annotations

import json
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

import _config
import project_sync
import pytest
from conftest import AGENT_ENV, TOOLKIT
from test_parallel_real_e2e import (
    FIRST,
    REF,
    SECOND,
    Lab,
    Task,
    build,
    kickoff,
    make_lab,
    verify_the_end,
)
from test_project_sync import PROJECT_TOML, FakeGitHub

pytestmark = pytest.mark.e2e  # real install.sh / make check

MACHINE_ID = 'Path("/etc/machine-id"),'
BEA_MACHINE = "b" * 32
THEIRS = 'def part(name: str) -> str:\n    """Someone else."""\n    return name\n'


@dataclass
class Clones:
    ana: Lab
    bea: Lab  # main: her clone; second: her worktree of 1.3
    gh: FakeGitHub
    pcfg: _config.ProjectConfig

    def registry(self) -> dict[str, object]:
        lab = self.ana
        text = lab.git(lab.tmp, "--git-dir", str(lab.origin), "cat-file", "-p", REF)
        data: dict[str, object] = json.loads(text[text.index("\n\n") + 2 :])
        return data

    def lines(self) -> dict[str, dict[str, object]]:
        lines = self.registry()["lines"]
        assert isinstance(lines, list)
        return {line["id"]: line for line in lines}

    def sync(self, lab: Lab, where: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """project-sync of a checkout, with the PRs GitHub has now."""
        self.gh.prs = [dict(pull) for pull in lab.pulls()]
        monkeypatch.chdir(where)
        assert project_sync.sync(where, self.pcfg, self.gh, False, 30.0) == 0

    def phase(self) -> tuple[str, list[str]]:
        """(Subtasks, ticked tasks) of the phase card."""
        (card,) = [i for i in self.gh.items.values() if i["values"].get("Plan ID") == "01"]
        ticked = [row[6:] for row in card["body"].splitlines() if row.startswith("- [x] ")]
        return card["values"]["Subtasks"], ticked


def other_machine(tmp: Path) -> Path:
    """A toolkit that reads the machine id of bea."""
    toolkit = tmp / "toolkit-bea"
    shutil.copytree(
        TOOLKIT,
        toolkit,
        symlinks=True,
        ignore=shutil.ignore_patterns(".git", ".venv", "tests", ".*_cache", "*.pyc"),
    )
    machine = tmp / "machine-bea"
    machine.write_text(f"{BEA_MACHINE}\n")
    module = toolkit / "lib/_parallel_registry.py"
    text = module.read_text()
    assert text.count(MACHINE_ID) == 1
    module.write_text(text.replace(MACHINE_ID, f"Path({str(machine)!r}),"))
    return toolkit


@pytest.fixture
def clones(tmp_path: Path) -> Clones:
    ana = make_lab(tmp_path, tests="shared")
    toolkit = other_machine(tmp_path)
    project = replace(ana.project, root=tmp_path / "bea", repo=tmp_path / "bea")
    env = {k: v for k, v in ana.env.items() if k != "HERDR_ENV"} | {"FAKE_GH_ME": "bea"}
    bea = Lab(project, tmp_path, env, second_at=tmp_path / f"bea-{SECOND.tid}")
    bea.git(tmp_path, "clone", "-q", str(ana.origin), "bea")
    # make harness-link: bea's, from her own terminal, never a session's.
    link = ["bash", str(toolkit / "install.sh"), str(bea.main), "--link"]
    unset = [word for var in AGENT_ENV for word in ("-u", var)]
    bea.ok(tmp_path, "env", *unset, *link)
    bea.ok(bea.main, "uv", "sync", "--all-groups", "--quiet", "--offline")
    (tmp_path / "project.toml.d").mkdir()
    (tmp_path / "project.toml.d/harness.toml").write_text(PROJECT_TOML)
    pcfg = _config.load_project(tmp_path / "project.toml.d")
    assert pcfg is not None
    return Clones(ana, bea, FakeGitHub(page_size=100), pcfg)


def shown(lab: Lab, where: Path) -> str:
    found = re.search(r"APPROVED=([0-9a-f]{40})", lab.make(where, "parallel-update", "SHOW=1"))
    assert found
    return found.group(1)


def solve_the_conflict(lab: Lab, where: Path) -> None:
    """D6: main changed the code of 1.3 too. What is derived is solved alone, the code
    stops the merge, and only what was shown is committed."""
    before = lab.git(where, "rev-parse", "HEAD")
    res = lab.run(where, "make", "--no-print-directory", "parallel-update")
    assert res.returncode != 0 and SECOND.code in res.stdout + res.stderr, res.stdout
    main = lab.git(where, "rev-parse", "origin/main")
    assert lab.git(where, "rev-parse", "MERGE_HEAD") == main
    assert lab.git(where, "diff", "--name-only", "--diff-filter=U") == SECOND.code
    assert lab.git(where, "rev-parse", "HEAD") == before
    assert lab.guard_write(where, SECOND.code) == 0
    assert lab.guard_write(where, FIRST.code) == 2
    lab.write(where, SECOND.code, SECOND.code_text())
    approved = shown(lab, where)
    # What was not shown is not committed.
    lab.write(where, SECOND.code, SECOND.code_text() + "\n# later\n")
    res = lab.run(where, "make", "--no-print-directory", "parallel-update", f"APPROVED={approved}")
    assert res.returncode != 0 and lab.git(where, "rev-parse", "HEAD") == before, res.stdout
    lab.write(where, SECOND.code, SECOND.code_text())
    lab.make(where, "parallel-update", f"APPROVED={shown(lab, where)}")
    assert lab.git(where, "log", "-1", "--format=%P").split() == [before, main]
    assert lab.git(where, "status", "--porcelain") == ""


def open_the_pair(clones: Clones, branches: dict[Task, str]) -> None:
    ana, bea = clones.ana, clones.bea
    root, second = ana.main, bea.second
    # 1. ana opens the pair for bea; bea joins from her clone, on her machine.
    ana.git(root, "switch", "-qc", branches[FIRST])
    kickoff(ana, root, FIRST)
    started = ana.make(root, "parallel-start", f"T={SECOND.tid}", "FOR=bea")
    assert f"make parallel-join T={SECOND.tid}" in started
    assert not ana.second.exists() and not (ana.fake / "herdr.log").exists()
    assert clones.lines()[SECOND.tid]["state"] == "reserved"
    bea.make(bea.main, "parallel-join", f"T={SECOND.tid}")
    assert bea.git(second, "branch", "--show-current") == branches[SECOND]
    lines = clones.lines()
    assert [lines[t.tid]["owner"] for t in (FIRST, SECOND)] == ["ana", "bea"]
    assert lines[FIRST.tid]["host"] != lines[SECOND.tid]["host"]


def work_and_mirror(clones: Clones, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    ana, bea = clones.ana, clones.bea
    root, second = ana.main, bea.second
    # 2. Both lines work at the same time: every gate reserves by compare-and-swap.
    kickoff(bea, second, SECOND)
    with ThreadPoolExecutor(2) as both:
        for done in [
            both.submit(build, ana, root, FIRST),
            both.submit(build, bea, second, SECOND),
        ]:
            done.result()
    assert ana.claims() == {"refs/tags/claim/task-1.1", "refs/tags/claim/task-1.3"}
    lines = clones.lines()
    for task in (FIRST, SECOND):
        assert task.code in lines[task.tid]["files"]  # type: ignore[operator]

    # 3. Both mirror the phase: the card has the advance of the two.
    both_tasks = [f"{FIRST.tid} greet", f"{SECOND.tid} part"]
    clones.sync(ana, root, monkeypatch)
    clones.sync(bea, second, monkeypatch)
    assert clones.phase()[1] == both_tasks
    clones.sync(ana, root, monkeypatch)
    assert clones.phase()[1] == both_tasks
    return both_tasks


def publish_at_once(clones: Clones, branches: dict[Task, str]) -> None:
    ana, bea = clones.ana, clones.bea
    root, second = ana.main, bea.second
    # 4. Both publish at the same time: one PR, of the lower task.
    with ThreadPoolExecutor(2) as both:
        closes = [
            both.submit(lab.run, where, "bash", "harness/review_with_codex.sh", "task-close", tid)
            for lab, where, tid in ((ana, root, FIRST.tid), (bea, second, SECOND.tid))
        ]
        low, high = (close.result() for close in closes)
    assert low.returncode == 0, low.stdout + low.stderr
    assert high.returncode == 1 and "origin/main" in high.stdout + high.stderr, high.stdout
    assert [(p["headRefName"], p["state"]) for p in ana.pulls()] == [(branches[FIRST], "OPEN")]
    assert clones.registry()["pr"]["id"] == FIRST.tid  # type: ignore[index]
    ana.merge_pr(branches[FIRST])


def test_a_pair_of_two_clones_goes_to_the_end(
    clones: Clones, monkeypatch: pytest.MonkeyPatch
) -> None:
    ana, bea = clones.ana, clones.bea
    root, second = ana.main, bea.second
    branches = {
        t: ana.ok(root, "python3", "harness/_harness.py", "branch", t.tid).strip()
        for t in (FIRST, SECOND)
    }
    open_the_pair(clones, branches)
    both_tasks = work_and_mirror(clones, monkeypatch)
    publish_at_once(clones, branches)

    # 5. Someone else changes the code of 1.3 on main: bea solves it (D6).
    mate = ana.tmp / "mate"
    ana.git(mate, "pull", "-q", "--ff-only", "origin", "main")
    ana.write(mate, SECOND.code, THEIRS)
    ana.git(mate, "add", "-A")
    ana.git(mate, "commit", "-qm", "feat: part, by someone else")
    ana.git(mate, "push", "-q", "origin", "main")
    solve_the_conflict(bea, second)

    # 6. 1.3: task-close, PR and merge; the pair is released from ana's clone.
    bea.gate(second, "task-close", SECOND.tid)
    assert [(p["headRefName"], p["state"]) for p in bea.pulls()] == [
        (branches[FIRST], "MERGED"),
        (branches[SECOND], "OPEN"),
    ]
    assert clones.registry()["pr"]["id"] == SECOND.tid  # type: ignore[index]
    assert ana.claims() == set()
    bea.merge_pr(branches[SECOND])
    ana.make(root, "parallel-release")

    # The card, from main with the two lines in it.
    ana.git(root, "switch", "-q", "main")
    ana.git(root, "pull", "-q", "--ff-only", "origin", "main")
    clones.sync(ana, root, monkeypatch)
    assert clones.phase() == ("2/2", both_tasks)
    ana.git(root, "switch", "-q", branches[FIRST])

    verify_the_end(replace(ana, second_at=second), branches)

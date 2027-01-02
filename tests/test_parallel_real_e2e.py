"""A pair of parallel tasks on one machine, end to end (step 12a of the parallel design).

A project installed with the real install.sh and `[parallel] tests = "isolated"`, a bare
origin, and fakes for Codex, `gh` and herdr. Everything else is real: make, the gates, the
guards, check.sh and git. 1.1 runs in the main checkout, `make parallel-start` puts 1.3 in
a second worktree (1.2 is skipped), and both lines go to the end: gates, close, task-close,
PR and merge; the second one through `make parallel-update`; then the pair is released.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import _parallel_ledger as ledger
import pytest
from conftest import with_short_list
from i0_cycle import PLAN_MD, stack_step
from i0_projects import Installed, install_project
from test_parallel_publish_e2e import GH

pytestmark = pytest.mark.e2e  # real install.sh / make check

PHASE_MD = "# Phase 01 — Greetings\n- goal: say things.\n\n" + "\n".join(
    f"## 1.{n} {name}\n- layer: domain\n- goal: a {name} function.\n"
    for n, name in ((1, "greet"), (2, "wave"), (3, "part"))
)
PHASE_DIR = "docs/plan/phase-01-greetings"
REF = "refs/harness/parallel"


@dataclass(frozen=True)
class Task:
    tid: str
    name: str

    @property
    def sid(self) -> str:
        return f"{self.tid}.1"

    @property
    def spec(self) -> str:
        return f"{PHASE_DIR}/{self.sid}-{self.name}.md"

    @property
    def code(self) -> str:
        return f"src/demo/{self.name}.py"

    @property
    def test(self) -> str:
        return f"tests/acceptance/test_{self.sid}.py"

    def spec_text(self, status: str) -> str:
        return (
            f"# {self.sid} {self.name}\n- status: {status}\n- layer: domain\n- depends: none\n"
            f"- files:\n  - {self.code}\n- changelog: added\n- incompatible: no\n"
            f"- acceptance:\n  - AC1 | {self.name}s by name | {self.test}::test_ac1\n"
        )

    def code_text(self) -> str:
        return (
            f'"""{self.name}."""\n\n\ndef {self.name}(name: str) -> str:\n'
            f'    """Return the {self.name} of name."""\n'
            f'    return f"{self.name} {{name}}"\n'
        )

    def test_text(self) -> str:
        return (
            f'"""Acceptance test of {self.sid}."""\n\n'
            f"from demo.{self.name} import {self.name}\n\n\ndef test_ac1() -> None:\n"
            f'    """AC1: by name."""\n'
            f'    assert {self.name}("Ana") == "{self.name} Ana"\n'
        )


FIRST, SECOND = Task("1.1", "greet"), Task("1.3", "part")

CODEX = with_short_list(r"""#!/usr/bin/env bash
prompt="$(cat)"
phase="$(printf '%s\n' "$prompt" | sed -n 's/^Phase: //p' | head -1)"
id="$(printf '%s\n' "$prompt" | sed -n 's/^Feature: id=\([^ ]*\).*/\1/p' | head -1)"
printf '%s\n' "$phase $id" >> "$FAKE/codex.log"
printf '%s\n' "$prompt" > "$FAKE/prompt.$phase.$id"
verdict() { printf '# Review\n\n**Verdict:** %s\n' "$2" > "$1"; add_list "$2" "$1"; }
case "$phase" in
  stack)   verdict progress/stack_review.md STACK_APPROVED ;;
  roadmap) verdict progress/roadmap_review.md ROADMAP_APPROVED ;;
  phase)   verdict "progress/phase_review_$id.md" PHASE_APPROVED ;;
  task)    verdict "progress/task_review_$id.md" TASK_APPROVED
           # Answers the question of a pair only when it was asked, task by task.
           printf '%s\n' "$prompt" | grep -q '^  - 1\.2 wave: ' && printf '\n%s\n\n%s\n' \
             '## Skipped tasks' '- 1.2: not needed.' >> "progress/task_review_$id.md"
           true ;;
  plan)    mkdir -p tests/acceptance
           cp "$FAKE/test_$id.py" "tests/acceptance/test_$id.py"
           verdict "progress/plan_review_$id.md" PLAN_APPROVED ;;
  code)    verdict "progress/review_$id.md" APPROVED ;;
  doc)     spec="$(ls docs/plan/phase-01-*/"$id"-*.md)"
           sed -i 's/^- status: in_progress$/- status: done/' "$spec"
           mkdir -p docs/reference changelog.d
           { printf -- '---\nid: %s\ndate: 2026-12-27\nalias: a%s\ntags: [x]\n---\n' "$id" "$id"
             printf '<!-- section: %s -->\n' concept planning execution problems files
           } > "docs/reference/$id-sub.md"
           python3 harness/sync_plan.py >/dev/null
           if python3 harness/_changelog.py due "$id" >/dev/null 2>&1; then
             printf -- '- id: %s\n- incompatible: no\n\n### Added\n- Task %s.\n' \
               "${id%.*}" "${id%.*}" > "changelog.d/${id%.*}.md"
           fi
           printf 'feat(domain): it works [%s]\n\nWhy it matters.\n' "$id" \
             > "progress/close_$id.msg"
           printf '## Overview\nTask %s.\n' "${id%.*}" > "progress/pr_${id%.*}.md" ;;
  task-close)
    { printf '# Task close\n\n**Verdict:** TASK_CLOSE_APPROVED\n\n## Traceability\n\n'
      printf '| Point | Test | Status |\n|---|---|---|\n| goal | %s | met |\n' \
        "tests/acceptance/test_$id.1.py::test_ac1"
    } > "progress/task_close_$id.md" ;;
esac
""")

HERDR = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE/herdr.log"
[ "$1 $2" != "tab create" ] || echo '{"result":{"root_pane":{"pane_id":"w1:p9"}}}'
"""


@dataclass
class Lab:
    project: Installed
    tmp: Path
    env: dict[str, str]
    second_at: Path | None = None  # the worktree of 1.3 when it is not next to <main>

    @property
    def main(self) -> Path:
        return self.project.root

    @property
    def second(self) -> Path:
        return self.second_at or self.main.with_name(f"{self.main.name}-{SECOND.tid}")

    @property
    def origin(self) -> Path:
        return self.tmp / "origin.git"

    @property
    def fake(self) -> Path:
        return self.tmp / "fake"

    def run(self, where: Path, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(argv),
            cwd=where,
            env={**self.env, "CLAUDE_PROJECT_DIR": str(where)},
            text=True,
            capture_output=True,
            check=False,
            timeout=900,
        )

    def ok(self, where: Path, *argv: str) -> str:
        res = self.run(where, *argv)
        assert res.returncode == 0, f"{' '.join(argv)} (rc={res.returncode}):\n" + (
            res.stdout + res.stderr
        )
        return res.stdout + res.stderr

    def git(self, where: Path, *args: str) -> str:
        return self.ok(where, "git", *args).strip()

    def gate(self, where: Path, *args: str) -> str:
        return self.ok(where, "bash", "harness/review_with_codex.sh", *args)

    def make(self, where: Path, *args: str) -> str:
        return self.ok(where, "make", "--no-print-directory", *args)

    def write(self, where: Path, rel: str, text: str) -> None:
        path = where / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def guard_write(self, where: Path, rel: str) -> int:
        payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(where / rel)}})
        return subprocess.run(
            ["bash", "harness/guard_write.sh"],
            input=payload,
            cwd=where,
            env={**self.env, "CLAUDE_PROJECT_DIR": str(where)},
            text=True,
            capture_output=True,
            check=False,
        ).returncode

    # -- origin and GitHub ---------------------------------------------------------

    def refs(self) -> set[str]:
        out = self.git(
            self.tmp, "--git-dir", str(self.origin), "for-each-ref", "--format=%(refname)"
        )
        return set(out.splitlines())

    def in_main(self, rel: str) -> str:
        return self.git(self.tmp, "--git-dir", str(self.origin), "show", f"main:{rel}")

    def pulls(self) -> list[dict[str, object]]:
        return list(json.loads((self.tmp / "gh.json").read_text()).get("pulls", []))

    def claims(self) -> set[str]:
        return {ref for ref in self.refs() if ref.startswith("refs/tags/claim/")}

    def codex_runs(self) -> list[str]:
        return (self.fake / "codex.log").read_text().splitlines()

    def refused_close(self, where: Path, tid: str, why: str) -> None:
        """The task-close of <tid> refuses with <why>, before Codex, and opens no PR."""
        runs, pulls, head = self.codex_runs(), self.pulls(), self.git(where, "rev-parse", "HEAD")
        res = self.run(where, "bash", "harness/review_with_codex.sh", "task-close", tid)
        assert res.returncode == 1 and why in res.stdout + res.stderr, res.stdout + res.stderr
        assert (self.codex_runs(), self.pulls()) == (runs, pulls)
        assert self.git(where, "rev-parse", "HEAD") == head

    def merge_pr(self, branch: str) -> None:
        """The human merges the open PR of <branch> on GitHub."""
        data = json.loads((self.tmp / "gh.json").read_text())
        (pull,) = [p for p in data["pulls"] if p["headRefName"] == branch and p["state"] == "OPEN"]
        mate = self.tmp / "mate"
        if not mate.exists():
            self.git(self.tmp, "clone", "-q", str(self.origin), "mate")
        self.git(mate, "switch", "-q", "main")
        self.git(mate, "pull", "-q", "--ff-only", "origin", "main")
        self.git(mate, "fetch", "-q", "origin", branch)
        assert self.git(mate, "rev-parse", "FETCH_HEAD") == pull["headRefOid"]
        self.git(mate, "merge", "-q", "--no-ff", "-m", f"merge {branch}", "FETCH_HEAD")
        self.git(mate, "push", "-q", "origin", "main")
        pull["state"] = "MERGED"
        (self.tmp / "gh.json").write_text(json.dumps(data))


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    return make_lab(tmp_path)


def make_lab(tmp_path: Path, tests: str = "isolated") -> Lab:
    """The installed project with its plan (stack, roadmap and phase gates) in origin/main."""
    project = install_project(tmp_path, "python", changelog=True)
    fake, bin_dir = tmp_path / "fake", tmp_path / "fakebin"
    fake.mkdir()
    bin_dir.mkdir()
    for name, script in (("codex", CODEX), ("gh", GH), ("herdr", HERDR)):
        (bin_dir / name).write_text(script)
        (bin_dir / name).chmod(0o755)
    for task in (FIRST, SECOND):
        (fake / f"test_{task.sid}.py").write_text(task.test_text())
    origin = tmp_path / "origin.git"
    (tmp_path / "gh.json").write_text(json.dumps({"prs": [], "origin": str(origin)}))
    env = {k: v for k, v in project.env.items() if not k.startswith("HERDR_")}
    env |= {
        "PATH": f"{bin_dir}:{env['PATH']}",
        "FAKE": str(fake),
        "FAKE_GH_STATE": str(tmp_path / "gh.json"),
        "FAKE_GH_ME": "ana",
        "HERDR_ENV": "1",
    }
    lab = Lab(project, tmp_path, env)
    root = lab.main
    lab.git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    lab.git(root, "remote", "add", "origin", str(origin))
    lab.git(root, "switch", "-q", "main")
    lab.write(root, "harness.toml", f'[parallel]\ntests = "{tests}"\n')
    stack_step(project, {**env, "CLAUDE_PROJECT_DIR": str(root)})
    lab.write(root, "docs/plan/PLAN.md", PLAN_MD)
    lab.write(root, "docs/plan/phase-01-greetings.md", PHASE_MD)
    lab.make(root, "plan")
    lab.gate(root, "roadmap")
    lab.gate(root, "phase", "01")
    lab.git(root, "add", "-A")
    lab.git(root, "commit", "-qm", "docs(plan): phase 01")
    lab.git(root, "push", "-q", "origin", "main")
    lab.git(root, "remote", "set-head", "origin", "main")
    return lab


def kickoff(lab: Lab, where: Path, task: Task) -> None:
    lab.write(where, task.spec, task.spec_text("pending"))
    lab.make(where, "plan")
    lab.gate(where, "task", task.tid)


def build(lab: Lab, where: Path, task: Task) -> None:
    """The only subtask of <task>: plan gate, code, code gate and close."""
    lab.write(where, task.spec, task.spec_text("in_progress"))
    lab.make(where, "plan")
    lab.gate(where, "plan", task.sid)
    assert lab.guard_write(where, task.code) == 0
    other = FIRST if task == SECOND else SECOND
    assert lab.guard_write(where, other.code) == 2
    lab.write(where, task.code, task.code_text())
    # The bookkeeping of the leader, which both lines write and parallel-update solves.
    lab.write(where, "progress/current.md", f"# Current\n\n{task.sid} in progress.\n")
    with (where / "progress/history.md").open("a") as history:
        history.write(f"\n## {task.sid}\n\nDone.\n")
    lab.gate(where, "code", task.sid)
    pulls = len(lab.pulls())
    lab.gate(where, "doc", task.sid)
    assert lab.git(where, "log", "-1", "--format=%s") == f"feat(domain): it works [{task.sid}]"
    assert len(lab.pulls()) == pulls, "in a pair the PR waits for the task-close"


def start_the_pair(lab: Lab, branches: dict[Task, str]) -> Path:
    """1.1 in progress in the main checkout; `make parallel-start` opens the line of 1.3."""
    root = lab.main
    # 1. 1.1 in the queue, in the main checkout.
    lab.git(root, "switch", "-qc", branches[FIRST])
    kickoff(lab, root, FIRST)
    assert lab.claims() == {"refs/tags/claim/task-1.1"}

    # 2. parallel-start: the second worktree, installed, registered and launched.
    started = lab.make(root, "parallel-start", f"T={SECOND.tid}")
    second = lab.second
    assert lab.git(second, "branch", "--show-current") == branches[SECOND], started
    assert (second / "harness/review_with_codex.sh").is_file()
    assert (second / ".claude/settings.json").is_file()
    herdr = (lab.fake / "herdr.log").read_text().splitlines()
    assert herdr[0].startswith(f"tab create --cwd {second} --label {SECOND.tid} "), herdr
    assert herdr[1].startswith(f"pane run w1:p9 cd {second} && claude "), herdr
    assert SECOND.tid in herdr[1].split(" && ", 1)[1], herdr
    assert REF in lab.refs()
    return second


def verify_the_end(lab: Lab, branches: dict[Task, str]) -> None:
    root, second = lab.main, lab.second
    # Origin: no pair, no claim, both closes and both codes in main.
    assert lab.refs() == {"refs/heads/main", *(f"refs/heads/{b}" for b in branches.values())}
    for task in (FIRST, SECOND):
        assert "TASK_CLOSE_APPROVED" in lab.in_main(f"progress/task_close_{task.tid}.md")
        assert lab.in_main(task.code) == task.code_text().strip()
        assert "- status: done" in lab.in_main(task.spec)
    records = ledger.parse(lab.in_main(ledger.PATH.as_posix()))
    assert [(r.line, r.other, r.branch, r.skipped) for r in records] == [
        (FIRST.tid, SECOND.tid, branches[FIRST], ("1.2",)),
        (SECOND.tid, FIRST.tid, branches[SECOND], ("1.2",)),
    ]
    for task in (FIRST, SECOND):
        assert f"## {task.sid}" in lab.in_main("progress/history.md")
        assert f"- id: {task.tid}" in lab.in_main(f"changelog.d/{task.tid}.md")
    assert SECOND.sid in lab.in_main("progress/current.md")  # the last one merged

    # The two worktrees: clean, on their branches, and green.
    for where, task in ((root, FIRST), (second, SECOND)):
        assert lab.git(where, "branch", "--show-current") == branches[task]
        assert lab.git(where, "status", "--porcelain") == ""
        lab.make(where, "check")

    # And main itself, with the two merged: green, and 1.2 is the next in the queue.
    lab.git(root, "switch", "-q", "main")
    lab.git(root, "pull", "-q", "--ff-only", "origin", "main")
    lab.make(root, "check")
    skipped = Task("1.2", "wave")
    lab.git(root, "switch", "-qc", "feat/1.2-wave")
    lab.write(root, skipped.spec, skipped.spec_text("pending"))
    lab.make(root, "plan")
    lab.ok(root, "python3", "harness/_harness.py", "task-ready", skipped.tid)


def test_a_pair_of_tasks_goes_to_the_end_on_one_machine(lab: Lab) -> None:
    root = lab.main
    branches = {
        t: lab.ok(root, "python3", "harness/_harness.py", "branch", t.tid).strip()
        for t in (FIRST, SECOND)
    }

    second = start_the_pair(lab, branches)

    # 3. Both lines: task gate, plan gate, code gate and close.
    kickoff(lab, second, SECOND)
    prompt = (lab.fake / f"prompt.task.{SECOND.tid}").read_text()
    assert "## Skipped tasks" in prompt and "  - 1.2 wave: a wave function." in prompt
    assert lab.claims() == {"refs/tags/claim/task-1.1", "refs/tags/claim/task-1.3"}
    build(lab, root, FIRST)
    build(lab, second, SECOND)

    # 4. The higher one cannot close first.
    lab.refused_close(second, SECOND.tid, "is not TASK_CLOSE_APPROVED in origin/main")

    # 5. 1.1: task-close, its PR and the merge.
    lab.gate(root, "task-close", FIRST.tid)
    assert [(p["headRefName"], p["state"]) for p in lab.pulls()] == [(branches[FIRST], "OPEN")], (
        "no PR for the first line"
    )
    assert lab.claims() == {"refs/tags/claim/task-1.3"}
    lab.merge_pr(branches[FIRST])

    # Merged, but not yet in the branch of 1.3: it still cannot close.
    lab.refused_close(second, SECOND.tid, "this branch does not have origin/main")

    # 6. 1.3: update, task-close, PR and merge.
    before = lab.git(second, "rev-parse", "HEAD")
    updated = lab.make(second, "parallel-update")
    assert "origin/main is in this branch, and make check is green" in updated
    main = lab.git(second, "rev-parse", "origin/main")
    assert lab.git(second, "log", "-1", "--format=%P").split() == [before, main]
    assert (second / FIRST.code).is_file()
    lab.gate(second, "task-close", SECOND.tid)
    assert [(p["headRefName"], p["state"]) for p in lab.pulls()] == [
        (branches[FIRST], "MERGED"),
        (branches[SECOND], "OPEN"),
    ]
    assert lab.claims() == set()
    lab.merge_pr(branches[SECOND])

    # 7. Release, from the second line.
    lab.make(second, "parallel-release")

    verify_the_end(lab, branches)

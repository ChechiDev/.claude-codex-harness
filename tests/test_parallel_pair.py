"""Register, join and release a pair (step 7b of the parallel design).

ana runs 1.3 and bea takes 1.5, each in a clone of the same bare origin and on a machine of
their own. Every test ends in `World.holds`: the registry and the refs of origin, the PRs
of the fake `gh`, and the branch, the tree and the committed ledger of both clones.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import _config
import _issue
import _parallel
import _parallel_ledger as ledger
import _parallel_pair as pair
import _parallel_registry as registry
import pytest
import test_parallel_registry as registry_tests
from conftest import TOOLKIT, Plan
from test_parallel_registry import Crash

REF = registry.REF
ISOLATED = '[parallel]\ntests = "isolated"\n'
A_BRANCH, B_BRANCH = "feat/1.3-task-1-3", "feat/1.5-task-1-5"
MACHINES = {"ana": "a" * 32, "bea": "b" * 32, "carla": "c" * 32}

FAKE_GH = """#!/usr/bin/env python3
import json, os, sys

state = json.loads(open(os.environ["FAKE_GH_STATE"]).read())
args = sys.argv[1:]
if state.get("fail"):
    sys.exit("gh: network down")
if args[:2] == ["pr", "list"]:
    print(json.dumps([{"headRefName": h} for h in state["prs"]]))
elif args[:2] == ["api", "user"]:
    print(os.environ["FAKE_GH_ME"])
elif args[:2] == ["issue", "view"]:
    print(json.dumps({
        "number": int(args[2]), "title": "Fix thing", "state": "OPEN", "assignees": [],
        "labels": [{"name": "bug"}, {"name": "priority:next"}], "body": "",
        "url": "https://github.com/acme/app/issues/" + args[2], **state.get("issue", {}),
    }))
else:
    sys.exit("fake gh: unsupported " + " ".join(args))
"""


def git(where: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=where, text=True, capture_output=True, check=False)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


@dataclass
class World:
    tmp: Path
    patch: pytest.MonkeyPatch
    capsys: pytest.CaptureFixture[str]
    prs: list[str] = field(default_factory=list)
    extra: set[str] = field(default_factory=set)  # refs of origin a test put there itself

    @property
    def origin(self) -> Path:
        return self.tmp / "origin.git"

    def clone(self, who: str) -> Path:
        return self.tmp / who

    @contextlib.contextmanager
    def at(self, who: str, where: Path | None = None) -> Iterator[None]:
        """In the clone (or another worktree) and on the machine of <who>."""
        machine = self.tmp / f"machine-{who}"
        machine.write_text(MACHINES[who])
        before = registry.MACHINE_ID_FILES, os.environ.get("FAKE_GH_ME")
        registry.MACHINE_ID_FILES = (machine,)
        os.environ["FAKE_GH_ME"] = who
        try:
            with contextlib.chdir(where or self.clone(who)):
                yield
        finally:
            registry.MACHINE_ID_FILES = before[0]
            os.environ["FAKE_GH_ME"] = before[1] or ""

    def run(self, who: str, *args: str, where: Path | None = None) -> tuple[int, str]:
        with self.at(who, where):
            rc = pair.main(list(args))
        return rc, self.capsys.readouterr().out

    def ok(self, who: str, *args: str, where: Path | None = None) -> str:
        rc, out = self.run(who, *args, where=where)
        assert rc == 0, out
        assert re.fullmatch(r"(\[OK\] +parallel: .+\n)+", out), out
        return out

    def fails(self, who: str, *args: str, where: Path | None = None) -> str:
        rc, out = self.run(who, *args, where=where)
        assert rc == 1, out
        assert re.fullmatch(r"(\[FAIL\] +parallel: .+ → .+\n)+", out), out
        return out

    def gh(self, **changes: Any) -> None:
        path = self.tmp / "gh.json"
        data = {**json.loads(path.read_text()), **changes}
        self.prs = data["prs"]
        path.write_text(json.dumps(data))

    def fault(self, mode: str) -> None:
        (self.tmp / "faults/mode").write_text(mode)

    def pushes(self) -> int:
        log = self.tmp / "faults/pushes"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def heal(self) -> None:
        (self.tmp / "faults/mode").unlink(missing_ok=True)

    def put(self, ref: str) -> None:
        """A ref in origin, as another clone would leave it."""
        git(self.origin, "update-ref", ref, "refs/heads/main")
        self.extra.add(ref)

    def drop(self, ref: str) -> None:
        git(self.origin, "update-ref", "-d", ref)
        self.extra.discard(ref)

    def merge(self, rel: str, text: str) -> None:
        """A file that a merged PR left in main. No clone fetches it."""
        mate = self.tmp / "mate"
        if not mate.exists():
            git(self.tmp, "clone", "-q", str(self.origin), "mate")
        git(mate, "pull", "-q", "--ff-only", "origin", "main")
        (mate / rel).parent.mkdir(parents=True, exist_ok=True)
        (mate / rel).write_text(text)
        git(mate, "add", "-A")
        git(mate, "commit", "-qm", f"merge {rel}")
        git(mate, "push", "-q", "origin", "HEAD:main")

    def close(self, tid: str, verdict: str = "TASK_CLOSE_APPROVED") -> None:
        self.merge(f"progress/task_close_{tid}.md", f"# Close\n\n**Verdict:** {verdict}\n")

    def forget_branch(self, who: str, branch: str) -> None:
        git(self.clone(who), "switch", "-q", "--detach", "origin/main")
        git(self.clone(who), "branch", "-qD", branch)

    def registered(self) -> registry.Registry | None:
        with self.at("ana"):
            found = registry.read()
        return found.registry if found else None

    def entry(self, line: str) -> registry.Line:
        found = self.registered()
        assert found
        entry = found.line(line)
        assert entry
        return entry

    def token(self, who: str, line: str) -> str:
        text = (self.clone(who) / f".git/harness-parallel-{line}").read_text()
        return str(json.loads(text)["token"])

    def ledger(self, who: str) -> list[str]:
        listed = git(self.clone(who), "ls-tree", "--name-only", "HEAD", "--", str(ledger.PATH))
        if not listed:
            return []
        records = ledger.parse(git(self.clone(who), "show", f"HEAD:{ledger.PATH}"))
        return [record.line for record in records]

    def holds(self, *lines: str, ana: tuple[str, ...] = (), bea: tuple[str, ...] = ()) -> None:
        """Origin has these lines ("1.3 ana active"; none: no registry) and no ref nobody
        asked for; the PRs are the same; each clone is clean, with its records committed."""
        found = self.registered()
        seen = [f"{e.id} {e.owner} {e.state}" for e in found.lines] if found else []
        assert seen == list(lines)
        refs = set(git(self.origin, "for-each-ref", "--format=%(refname)").splitlines())
        assert refs == {"refs/heads/main", *([REF] if lines else []), *self.extra}
        assert json.loads((self.tmp / "gh.json").read_text())["prs"] == self.prs
        for who, records in (("ana", ana), ("bea", bea)):
            assert self.ledger(who) == list(records), who
            assert git(self.clone(who), "status", "--porcelain") == "", who
            assert git(self.clone(who), "for-each-ref", "refs/tags") == "", who


@pytest.fixture(scope="session")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """origin with phase 01 in the task flow (1.1 closed, 1.2-1.5 pending), and the clone
    of ana, who has 1.3 in progress in its branch."""
    top = tmp_path_factory.mktemp("parallel-pair")
    git(top, "init", "-q", "--bare", "-b", "main", "origin.git")
    git(top, "clone", "-q", str(top / "origin.git"), "ana")
    plan = Plan(top / "ana")
    plan.phase("01", "1.1", "1.2", "1.3", "1.4", "1.5").approve_roadmap().sync()
    assert plan.run_py("_guard.py", "seal", "roadmap").returncode == 0
    plan.approve_phase("01")
    assert plan.run_py("_guard.py", "seal", "phase", "01").returncode == 0
    plan.config(ISOLATED).verdict("task_close_1.1.md", "TASK_CLOSE_APPROVED")
    save(plan.root, "init")
    git(plan.root, "push", "-q", "origin", "HEAD:main")
    git(plan.root, "switch", "-q", "-c", A_BRANCH)
    plan.sub("1.3.1", "in_progress").sync()
    save(plan.root, "specs of 1.3")
    return top


def save(where: Path, message: str) -> None:
    who = ("-c", "user.name=x", "-c", "user.email=x@x")
    git(where, "add", "-A")
    git(where, *who, "commit", "-qm", message)


@pytest.fixture
def world(
    template: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> World:
    """bea has a clone too, on the branch her launcher made for 1.5."""
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Some One")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "one@x")
    for name in ("origin.git", "ana"):
        shutil.copytree(template / name, tmp_path / name)
    git(tmp_path / "ana", "remote", "set-url", "origin", str(tmp_path / "origin.git"))
    git(tmp_path / "ana", "fetch", "-q", "origin")
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), "bea")
    git(tmp_path / "bea", "switch", "-q", "--no-track", "-c", B_BRANCH, "origin/main")
    found = World(tmp_path, monkeypatch, capsys)
    (tmp_path / "gh.json").write_text(json.dumps({"prs": []}))
    (tmp_path / "bin").mkdir()
    (tmp_path / "faults").mkdir()
    real = shutil.which("git")
    assert real
    fake_git = registry_tests.FAULTY_GIT.format(git=real, faults=tmp_path / "faults")
    for name, text in (("git", fake_git), ("gh", FAKE_GH)):
        (tmp_path / "bin" / name).write_text(text)
        (tmp_path / "bin" / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}", prepend=":")
    monkeypatch.setenv("FAKE_GH_STATE", str(tmp_path / "gh.json"))
    monkeypatch.setenv("FAKE_GH_ME", "nobody")
    monkeypatch.setattr(_issue, "GH", str(tmp_path / "bin/gh"))
    return found


REGISTER = ("register", "1.3", "1.5", "--for", "bea")


@pytest.fixture
def registered(world: World) -> World:
    world.ok("ana", *REGISTER)
    return world


@pytest.fixture
def joined(registered: World) -> World:
    registered.ok("bea", "join", "1.5")
    return registered


RESERVED = ("1.3 ana active", "1.5 bea reserved")
BOTH = ("1.3 ana active", "1.5 bea active")


def crash_after(patch: pytest.MonkeyPatch, module: object, name: str) -> None:
    real = getattr(module, name)

    def run(*args: Any, **kwargs: Any) -> None:
        real(*args, **kwargs)
        raise Crash

    patch.setattr(module, name, run)


def once_before(world: World, module: object, name: str, rival: Callable[[], object]) -> None:
    """<rival> runs once, just before <module>.<name>."""
    real = getattr(module, name)

    def run(*args: Any, **kwargs: Any) -> Any:
        world.patch.setattr(module, name, real)
        rival()
        return real(*args, **kwargs)

    world.patch.setattr(module, name, run)


# ── register ─────────────────────────────────────────────────────────────────


def test_register_publishes_the_pair_and_commits_the_ledger(world: World) -> None:
    out = world.ok("ana", *REGISTER)
    assert "1.3 ana, 1.5 bea" in out and "skipped: 1.2, 1.4" in out
    found = world.registered()
    assert found and found.phase == "01" and found.pr is None
    assert found.base == git(world.origin, "rev-parse", "main")
    mine, other = found.lines
    assert mine.branch == A_BRANCH and "src/app/m131.py" in mine.files
    assert mine.token == world.token("ana", "1.3") and mine.host is not None
    assert (other.branch, other.host, other.files) == (B_BRANCH, None, ())
    record = ledger.parse((world.clone("ana") / ledger.PATH).read_text())[0]
    assert record == ledger.Record("1.3", "1.5", A_BRANCH, mine.token, ("1.2", "1.4"))
    world.holds(*RESERVED, ana=("1.3",))


def test_register_without_for_keeps_the_new_line_for_the_same_person(world: World) -> None:
    world.ok("ana", "register", "1.3", "1.5")
    world.holds("1.3 ana active", "1.5 ana reserved", ana=("1.3",))


@pytest.mark.parametrize("args", [REGISTER, ("register", "1.3", "1.5")])
def test_register_again_changes_nothing(world: World, args: tuple[str, ...]) -> None:
    world.ok("ana", *args)
    oid, head = git(world.origin, "rev-parse", REF), git(world.clone("ana"), "rev-parse", "HEAD")
    world.merge("README.md", "main moved on\n")
    world.ok("ana", *args)
    assert git(world.origin, "rev-parse", REF) == oid
    assert git(world.clone("ana"), "rev-parse", "HEAD") == head


def test_what_the_check_refuses_is_not_registered(world: World) -> None:
    git(world.clone("ana"), "branch", B_BRANCH)
    assert "already has a branch" in world.fails("ana", *REGISTER)
    world.gh(prs=["feat/1.4-task-1-4"])
    out = world.fails("ana", *REGISTER)
    assert "1.4 is already open (open PR)" in out and "already has a branch" in out
    assert not (world.clone("ana") / ".git/harness-parallel-1.3").exists()
    world.holds()


def test_one_machine_without_isolated_tests_is_refused(world: World) -> None:
    (world.clone("ana") / "harness.toml").write_text("")
    save(world.clone("ana"), "shared")
    assert "databases and ports" in world.fails("ana", "register", "1.3", "1.5")
    world.holds()


def test_only_the_running_line_opens_the_pair(world: World) -> None:
    """D8: from its own branch, not from any clone that has the plan."""
    assert "is not the branch of 1.3" in world.fails("bea", "register", "1.3", "1.4")
    world.holds()


def spec_with_migrates(world: World, who: str, line: str, branch: str) -> None:
    """A spec that rewrites sealed tests, committed in the branch of the line."""
    folder = world.clone(who) / "docs/plan/phase-01-p01"
    folder.mkdir(exist_ok=True)
    (folder / f"{line}.1-s.md").write_text(
        f"# {line}.1 Sub\n- status: pending\n- layer: domain\n- depends: none\n"
        f"- files:\n  - src/app/x{line}.py\n- migrates:\n  - tests/acceptance/test_1.1.1.py\n"
        f"- acceptance:\n  - AC1 | works | tests/acceptance/test_{line}.1.py::test_ac1_works\n"
    )
    save(world.clone(who), f"{branch}: migrates")


def test_a_running_line_with_migrates_is_not_registered(world: World) -> None:
    spec_with_migrates(world, "ana", "1.3", A_BRANCH)
    out = world.fails("ana", *REGISTER)
    assert "1.3 has migrates: (tests/acceptance/test_1.1.1.py)" in out
    assert world.pushes() == 0  # refused before writing, not taken back
    world.holds()


def test_a_pair_cannot_be_registered_twice(registered: World) -> None:
    git(registered.clone("bea"), "switch", "-q", "-c", A_BRANCH)
    out = registered.fails("bea", "register", "1.3", "1.5")
    assert "already registered" in out and "1.3 ana, 1.5 bea" in out
    git(registered.clone("bea"), "switch", "-q", B_BRANCH)
    assert "1.5 is already open (pair)" in registered.fails("ana", "register", "1.3", "1.4")
    registered.holds(*RESERVED, ana=("1.3",))


def test_an_issue_is_registered_with_the_branch_it_will_have(world: World) -> None:
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    assert world.entry("ISS-14").branch == "fix/ISS-14-fix-thing"
    world.holds("1.3 ana active", "ISS-14 bea reserved", ana=("1.3",))


def test_without_origin_there_is_no_pair(world: World) -> None:
    git(world.clone("ana"), "remote", "remove", "origin")
    for args in (REGISTER, ("join", "1.3"), ("release",), ("release", "--abandon", "1.3")):
        assert "no origin remote" in world.fails("ana", *args)


# ── write, then look: never three lines ──────────────────────────────────────


def claimer(world: World, checks: list[Callable[[], None]]) -> Callable[[], None]:
    """Another clone that claims ISS-9 by the rule everybody follows: write the claim, then
    list the live lines, and take it back when they are more than two. The second half is
    left in <checks>, to run when the test wants."""
    claim = "refs/tags/claim/ISS-9"

    def look() -> None:
        with world.at("carla", world.clone("bea")):
            origin = _parallel.read_origin()
            branches = _parallel.Branches(_config.load(Path.cwd()))
            if len(_parallel.live_lines(origin, branches)) > 2:
                world.drop(claim)

    def write() -> None:
        world.put(claim)
        checks.append(look)

    return write


def lines_in_origin(world: World) -> int:
    found = world.registered()
    claims = git(world.origin, "for-each-ref", "refs/tags/claim", "--format=x").split()
    return (2 if found else 0) + len(claims)


MOMENTS = {
    "before the check": (pair, "_fetch"),
    "before the create": (registry, "create"),
    "after the create": (pair, "_in_the_way"),
    "before the ledger": (ledger, "commit"),
    "before the activation": (registry, "update"),
}


@pytest.mark.parametrize("late", [False, True], ids=["looks at once", "looks at the end"])
@pytest.mark.parametrize("moment", MOMENTS)
def test_a_claim_at_the_same_time_never_makes_three_lines(
    world: World, moment: str, late: bool
) -> None:
    checks: list[Callable[[], None]] = []
    write = claimer(world, checks)

    def rival() -> None:
        written = moment not in ("before the check", "before the create")
        assert (world.registered() is not None) is written
        write()
        if not late:
            checks.pop()()

    once_before(world, *MOMENTS[moment], rival)
    rc, out = world.run("ana", *REGISTER)
    for look in checks:
        look()
    assert lines_in_origin(world) <= 2
    if rc:
        assert "ISS-9 is already open (claim)" in out
        world.holds()
    else:
        world.holds(*RESERVED, ana=("1.3",))


def test_a_claim_that_wins_takes_the_pair_back(world: World) -> None:
    once_before(world, registry, "create", lambda: world.put("refs/tags/claim/ISS-9"))
    assert "ISS-9 is already open (claim)" in world.fails("ana", *REGISTER)
    assert not (world.clone("ana") / ".git/harness-parallel-1.3").exists()
    world.holds()
    world.drop("refs/tags/claim/ISS-9")
    world.ok("ana", *REGISTER)
    world.holds(*RESERVED, ana=("1.3",))


def test_a_pr_opened_meanwhile_takes_the_pair_back(world: World) -> None:
    once_before(world, registry, "create", lambda: world.gh(prs=["feat/1.4-task-1-4"]))
    assert "1.4 is already open (open PR)" in world.fails("ana", *REGISTER)
    world.holds()


@pytest.mark.parametrize("new", ["1.5", "ISS-14"])
def test_a_new_line_that_somebody_starts_meanwhile_takes_the_pair_back(
    world: World, new: str
) -> None:
    """They are two lines by identity, but two people would do the same one."""
    claim = f"refs/tags/claim/{new if new.startswith('ISS') else f'task-{new}'}"
    once_before(world, registry, "create", lambda: world.put(claim))
    out = world.fails("ana", "register", "1.3", new, "--for", "bea")
    assert f"somebody else has started {new} (claim)" in out
    world.holds()


@pytest.mark.parametrize("who", ["ana", "bea"])
def test_giving_a_place_back_goes_on_after_a_crash(world: World, who: str) -> None:
    args: tuple[str, ...] = REGISTER
    if who == "bea":
        world.ok("ana", *REGISTER)
        args = ("join", "1.5")
    write = "create" if who == "ana" else "update"
    once_before(world, registry, write, lambda: world.put("refs/tags/claim/ISS-9"))
    with world.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, pair, "_given_back")
        world.run(who, *args)
    assert world.entry("1.3" if who == "ana" else "1.5").state == "provisional"
    with world.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, "update")
        world.run(who, *args)
    assert "ISS-9 is already open" in world.fails(who, *args)
    left = () if who == "ana" else RESERVED
    world.holds(*left, ana=() if who == "ana" else ("1.3",))


def test_a_pair_that_cannot_be_taken_back_stays_provisional_until_the_retry(world: World) -> None:
    def rival() -> None:
        world.put("refs/tags/claim/ISS-9")
        once_before(world, _parallel, "read_origin", lambda: world.fault("fail"))

    once_before(world, registry, "create", rival)
    out = world.fails("ana", *REGISTER)
    assert "ISS-9 is already open (claim)" in out and "unable to access origin" in out
    world.heal()
    world.holds("1.3 ana provisional", "1.5 bea reserved")
    assert "has not finished" in world.fails("bea", "join", "1.5")
    assert "ISS-9 is already open (claim)" in world.fails("ana", *REGISTER)
    world.holds()


# ── faults and crashes ───────────────────────────────────────────────────────


LOCAL_STEPS = {
    "token": (registry, "begin"),
    "create": (registry, "create"),
    "look": (_parallel, "read_origin"),
    "file": (ledger, "_write"),
    "ledger": (ledger, "commit"),
    "update": (registry, "update"),
}


@pytest.mark.parametrize("step", LOCAL_STEPS)
def test_register_goes_on_after_a_crash(world: World, step: str) -> None:
    with world.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, *LOCAL_STEPS[step])
        world.run("ana", *REGISTER)
    world.ok("ana", *REGISTER)
    world.holds(*RESERVED, ana=("1.3",))
    assert world.entry("1.3").token == world.token("ana", "1.3")


@pytest.mark.parametrize("step", [s for s in LOCAL_STEPS if s != "create"])
def test_join_goes_on_after_a_crash(registered: World, step: str) -> None:
    with registered.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, *LOCAL_STEPS[step])
        registered.run("bea", "join", "1.5")
    registered.ok("bea", "join", "1.5")
    registered.holds(*BOTH, ana=("1.3",), bea=("1.5",))
    assert registered.entry("1.5").token == registered.token("bea", "1.5")


@pytest.mark.parametrize("mode", ["lost", "fail-once"])
def test_a_push_that_fails_once_or_loses_its_answer_changes_nothing(
    world: World, mode: str
) -> None:
    world.fault(mode)
    world.ok("ana", *REGISTER)
    world.holds(*RESERVED, ana=("1.3",))
    world.fault(mode)
    world.ok("bea", "join", "1.5")
    world.holds(*BOTH, ana=("1.3",), bea=("1.5",))
    world.close("1.3")
    world.close("1.5")
    world.fault(mode)
    world.ok("bea", "release")
    world.holds(ana=("1.3",), bea=("1.5",))


def test_a_push_that_always_fails_registers_nothing(world: World) -> None:
    world.fault("fail")
    assert "unable to access origin" in world.fails("ana", *REGISTER)
    world.heal()
    world.holds()
    world.ok("ana", *REGISTER)
    world.holds(*RESERVED, ana=("1.3",))


@pytest.mark.parametrize("who", ["ana", "bea"])
def test_gh_lost_after_the_write_leaves_a_provisional_line(world: World, who: str) -> None:
    """Nobody could look at the open PRs: the line is taken, but it is not active."""
    args: tuple[str, ...] = REGISTER
    if who == "bea":
        world.ok("ana", *REGISTER)
        args = ("join", "1.5")
    write = "create" if who == "ana" else "update"
    once_before(world, registry, write, lambda: world.gh(fail=True))
    assert "gh pr list failed" in world.fails(who, *args)
    assert world.entry("1.3" if who == "ana" else "1.5").state == "provisional"
    world.gh(fail=False)
    world.ok(who, *args)
    expected = RESERVED if who == "ana" else BOTH
    world.holds(*expected, ana=("1.3",), bea=() if who == "ana" else ("1.5",))


def test_an_unreachable_origin_refuses_everything(joined: World) -> None:
    moved = joined.origin.rename(joined.tmp / "away")
    for who, args in (
        ("ana", REGISTER),
        ("bea", ("join", "1.5")),
        ("ana", ("release",)),
        ("ana", ("release", "--abandon", "1.5")),
    ):
        assert "cannot reach origin" in joined.fails(who, *args)
    moved.rename(joined.origin)
    joined.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_a_ledger_that_cannot_be_committed_keeps_the_line_provisional(world: World) -> None:
    hook = world.clone("ana") / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'no commits today' >&2\nexit 1\n")
    hook.chmod(0o755)
    assert "no commits today" in world.fails("ana", *REGISTER)
    assert world.entry("1.3").state == "provisional"
    hook.unlink()
    world.ok("ana", *REGISTER)
    world.holds(*RESERVED, ana=("1.3",))


# ── join ─────────────────────────────────────────────────────────────────────


def test_join_takes_the_line_with_its_own_token_and_machine(registered: World) -> None:
    born = registered.entry("1.5").token
    out = registered.ok("bea", "join", "1.5")
    assert "1.5" in out
    entry = registered.entry("1.5")
    assert entry.token == registered.token("bea", "1.5") != born
    assert entry.host not in (None, registered.entry("1.3").host)
    record = ledger.parse((registered.clone("bea") / ledger.PATH).read_text())[0]
    assert record == ledger.Record("1.5", "1.3", B_BRANCH, entry.token, ("1.2", "1.4"))
    registered.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_join_again_changes_nothing(joined: World) -> None:
    oid = git(joined.origin, "rev-parse", REF)
    joined.ok("bea", "join", "1.5")
    assert git(joined.origin, "rev-parse", REF) == oid
    joined.holds(*BOTH, ana=("1.3",), bea=("1.5",))


@pytest.mark.parametrize("who", ["ana", "bea"])
def test_the_ledger_is_never_committed_in_another_branch(joined: World, who: str) -> None:
    args = REGISTER if who == "ana" else ("join", "1.5")
    git(joined.clone(who), "switch", "-q", "--detach", "origin/main")
    assert "is registered on branch" in joined.fails(who, *args)
    assert joined.ledger(who) == []
    git(joined.clone(who), "switch", "-q", "-")
    joined.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_join_publishes_the_branch_and_the_footprint_it_has(registered: World) -> None:
    git(registered.clone("bea"), "branch", "-qm", "feat/1.5-renamed")
    (registered.clone("bea") / "extra.py").write_text("x = 1\n")
    registered.ok("bea", "join", "1.5")
    entry = registered.entry("1.5")
    assert (entry.branch, entry.files) == ("feat/1.5-renamed", ("extra.py",))
    (registered.clone("bea") / "extra.py").unlink()
    registered.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_a_line_is_joined_by_the_person_it_is_for(world: World) -> None:
    world.ok("ana", "register", "1.3", "1.5", "--for", "BEA")  # GitHub logins have no case
    with world.at("bea"):
        os.environ["FAKE_GH_ME"] = "carla"
        assert pair.main(["join", "1.5"]) == 1
    assert "1.5 is reserved for BEA" in world.capsys.readouterr().out
    world.ok("bea", "join", "1.5")
    world.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_a_line_that_somebody_has_is_not_joined(joined: World) -> None:
    git(joined.clone("ana"), "switch", "-q", "-c", B_BRANCH, "origin/main")
    assert "1.5 is already taken by bea" in joined.fails("ana", "join", "1.5")
    git(joined.clone("ana"), "switch", "-q", A_BRANCH)
    joined.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_join_needs_the_pair_the_line_and_its_branch(world: World) -> None:
    assert "no pair is registered" in world.fails("bea", "join", "1.5")
    world.ok("ana", *REGISTER)
    assert "1.4 is not in the pair" in world.fails("bea", "join", "1.4")
    git(world.clone("bea"), "switch", "-q", "main")
    assert "is not the branch of 1.5" in world.fails("bea", "join", "1.5")
    assert not (world.clone("bea") / ".git/harness-parallel-1.5").exists()
    world.holds(*RESERVED, ana=("1.3",))


def test_a_new_line_with_migrates_is_not_joined(registered: World) -> None:
    spec_with_migrates(registered, "bea", "1.5", B_BRANCH)
    before = registered.pushes()
    assert "1.5 has migrates:" in registered.fails("bea", "join", "1.5")
    assert registered.pushes() == before
    registered.holds(*RESERVED, ana=("1.3",))


def test_join_of_an_issue_that_has_no_header_yet(world: World) -> None:
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    git(world.clone("bea"), "switch", "-q", "-c", "fix/ISS-14-fix-thing")
    world.ok("bea", "join", "ISS-14")
    record = ledger.parse((world.clone("bea") / ledger.PATH).read_text())[0]
    assert (record.line, record.other, record.skipped) == ("ISS-14", "1.3", ())
    world.holds("1.3 ana active", "ISS-14 bea active", ana=("1.3",), bea=("ISS-14",))


def own_claim(world: World, who: str, n: int, **changes: Any) -> None:
    """What `issue-start` leaves: the tag in origin, and its token in the clone."""
    clone, tag = world.clone(who), f"refs/tags/claim/ISS-{n}"
    git(clone, "tag", "-a", f"claim/ISS-{n}", "-m", f"{who} host 1", "origin/main")
    git(clone, "push", "-q", "origin", tag)
    git(clone, "tag", "-d", f"claim/ISS-{n}")
    world.extra.add(tag)
    claim = {"token": f"{who} host 1", **changes}
    (clone / f".git/harness-claim-ISS-{n}").write_text(json.dumps(claim))


@pytest.fixture
def with_issue(world: World) -> World:
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    git(world.clone("bea"), "switch", "-q", "-c", "fix/ISS-14-fix-thing")
    return world


def test_an_issue_that_this_clone_claimed_is_joined(with_issue: World) -> None:
    own_claim(with_issue, "bea", 14)
    with_issue.ok("bea", "join", "ISS-14")
    with_issue.holds("1.3 ana active", "ISS-14 bea active", ana=("1.3",), bea=("ISS-14",))


@pytest.mark.parametrize("whose", ["carla", "bea, releasing"])
def test_an_issue_that_somebody_else_claimed_is_not_joined(with_issue: World, whose: str) -> None:
    if whose == "carla":
        with_issue.put("refs/tags/claim/ISS-14")
    else:
        own_claim(with_issue, "bea", 14, releasing=True)
    assert "ISS-14 is" in with_issue.fails("bea", "join", "ISS-14")
    with_issue.holds("1.3 ana active", "ISS-14 bea reserved", ana=("1.3",))


def test_an_issue_claimed_during_the_join_is_given_back(with_issue: World) -> None:
    claim = "refs/tags/claim/ISS-14"
    once_before(with_issue, registry, "update", lambda: with_issue.put(claim))
    assert "not claimed by this clone" in with_issue.fails("bea", "join", "ISS-14")
    with_issue.holds("1.3 ana active", "ISS-14 bea reserved", ana=("1.3",))


def test_an_issue_that_cannot_start_any_more_is_not_joined(with_issue: World) -> None:
    with_issue.gh(issue={"state": "CLOSED"})
    assert "issue #14 is closed" in with_issue.fails("bea", "join", "ISS-14")
    with_issue.holds("1.3 ana active", "ISS-14 bea reserved", ana=("1.3",))


@pytest.mark.parametrize("line", ["1.5", "ISS-14"])
@pytest.mark.parametrize("late", [False, True])
def test_a_line_with_an_open_pr_is_not_joined(world: World, line: str, late: bool) -> None:
    branch = B_BRANCH if line == "1.5" else "fix/ISS-14-fix-thing"
    world.ok("ana", "register", "1.3", line, "--for", "bea")
    if line != "1.5":
        git(world.clone("bea"), "switch", "-q", "-c", branch)
        own_claim(world, "bea", 14)
    if late:
        once_before(world, registry, "update", lambda: world.gh(prs=[branch]))
    else:
        world.gh(prs=[branch])
    assert f"{line} already has an open PR" in world.fails("bea", "join", line)
    world.holds("1.3 ana active", f"{line} bea reserved", ana=("1.3",))


def crashed(world: World, who: str, step: str, *args: str) -> None:
    """Its provisional entry landed, and the process died."""
    with world.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, step)
        world.run(who, *args)


def test_an_issue_closed_before_the_retry_is_given_back(with_issue: World) -> None:
    crashed(with_issue, "bea", "update", "join", "ISS-14")
    assert with_issue.entry("ISS-14").state == "provisional"
    with_issue.gh(issue={"state": "CLOSED"})
    assert "issue #14 is closed" in with_issue.fails("bea", "join", "ISS-14")
    with_issue.holds("1.3 ana active", "ISS-14 bea reserved", ana=("1.3",))


def test_a_running_issue_that_lost_its_claim_takes_the_pair_back(world: World) -> None:
    git(world.clone("ana"), "switch", "-q", "-c", "fix/ISS-14-fix-thing", "origin/main")
    own_claim(world, "ana", 14)
    args = ("register", "ISS-14", "1.5", "--for", "bea")
    crashed(world, "ana", "create", *args)
    world.holds("ISS-14 ana provisional", "1.5 bea reserved")
    world.drop("refs/tags/claim/ISS-14")
    assert "not claimed by this clone" in world.fails("ana", *args)
    world.holds()
    own_claim(world, "ana", 14)
    world.ok("ana", *args)
    world.holds("ISS-14 ana active", "1.5 bea reserved", ana=("ISS-14",))


def test_shared_services_before_the_retry_give_the_place_back(world: World) -> None:
    world.ok("ana", "register", "1.3", "1.5")
    tree = world.tmp / "ana-1.5"
    git(world.clone("ana"), "worktree", "add", "-q", "-b", B_BRANCH, str(tree), "origin/main")
    with world.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, "update")
        world.run("ana", "join", "1.5", where=tree)
    (tree / "harness.toml").write_text("")
    save(tree, "shared")
    assert "databases and ports" in world.fails("ana", "join", "1.5", where=tree)
    world.holds("1.3 ana active", "1.5 ana reserved", ana=("1.3",))


def test_a_join_does_not_finish_the_register_of_an_issue_without_its_claim(world: World) -> None:
    git(world.clone("ana"), "switch", "-q", "-c", "fix/ISS-14-fix-thing", "origin/main")
    own_claim(world, "ana", 14)
    crashed(world, "ana", "create", "register", "ISS-14", "1.5", "--for", "bea")
    world.drop("refs/tags/claim/ISS-14")
    assert "not claimed by this clone" in world.fails("ana", "join", "ISS-14")
    world.holds()


def test_a_reserved_issue_is_checked_for_the_person_it_is_for(world: World) -> None:
    args = ("register", "1.3", "ISS-14", "--for", "bea")
    crashed(world, "ana", "create", *args)
    world.gh(issue={"assignees": [{"login": "bea"}]})  # of the person it is for: fine
    crashed(world, "ana", "update", *args)
    world.holds("1.3 ana active", "ISS-14 bea reserved", ana=("1.3",))
    abandon(world, "ISS-14")
    world.close("1.3")
    world.ok("ana", "release")


def test_a_reserved_issue_that_cannot_start_any_more_is_not_registered(world: World) -> None:
    args = ("register", "1.3", "ISS-14", "--for", "bea")
    crashed(world, "ana", "create", *args)
    world.gh(issue={"state": "CLOSED"})
    assert "issue #14 is closed" in world.fails("ana", *args)
    world.holds()


@pytest.mark.parametrize("who", ["ana", "bea"])
def test_the_specs_are_read_again_before_a_line_goes_active(world: World, who: str) -> None:
    """They changed between a crash and the retry: a file more is published, and a
    `migrates:` gives the place back."""
    args: tuple[str, ...] = REGISTER
    if who == "bea":
        world.ok("ana", *REGISTER)
        args = ("join", "1.5")
    line, branch = ("1.3", A_BRANCH) if who == "ana" else ("1.5", B_BRANCH)

    def crash() -> None:
        with world.patch.context() as patch, pytest.raises(Crash):
            crash_after(patch, registry, "create" if who == "ana" else "update")
            world.run(who, *args)
        assert world.entry(line).state == "provisional"

    crash()
    spec_with_migrates(world, who, line, branch)
    assert f"{line} has migrates:" in world.fails(who, *args)
    left = () if who == "ana" else RESERVED
    world.holds(*left, ana=() if who == "ana" else ("1.3",))
    git(world.clone(who), "reset", "-q", "--hard", "HEAD~1")
    crash()
    (world.clone(who) / "more.py").write_text("x = 1\n")
    save(world.clone(who), "more")
    world.ok(who, *args)
    assert "more.py" in world.entry(line).files


def test_join_on_one_machine_needs_isolated_tests(world: World) -> None:
    """C9 waits for the join: only then the machine is known."""
    world.merge("harness.toml", "")
    git(world.clone("ana"), "fetch", "-q")
    world.ok("ana", "register", "1.3", "1.5", "--for", "ana")
    tree = world.tmp / "ana-1.5"
    git(world.clone("ana"), "worktree", "add", "-q", "-b", B_BRANCH, str(tree), "origin/main")
    assert "databases and ports" in world.fails("ana", "join", "1.5", where=tree)
    assert not list((world.clone("ana") / ".git/worktrees").glob("*/harness-parallel-*"))
    (tree / "harness.toml").write_text(ISOLATED)
    save(tree, "isolated")
    world.ok("ana", "join", "1.5", where=tree)
    world.holds("1.3 ana active", "1.5 ana active", ana=("1.3",))


def test_the_machine_is_checked_again_when_origin_changes(registered: World) -> None:
    """The other line moves to this machine between the look and the push."""
    registered.merge("harness.toml", "")
    git(registered.clone("bea"), "reset", "-q", "--hard", "origin/main")
    git(registered.clone("bea"), "pull", "-q", "--ff-only", "origin", "main")
    with registered.at("bea"):
        host = registry.host_id()

    def move() -> None:
        def change(found: registry.Registry) -> registry.Registry:
            return found.with_line(replace(found.lines[0], host=host))

        with registered.at("ana"):
            registry.update("1.3", "move", change)

    once_before(registered, registry, "update", move)
    before = registered.pushes()
    assert "databases and ports" in registered.fails("bea", "join", "1.5")
    assert registered.pushes() == before + 1  # only the move
    registered.holds(*RESERVED, ana=("1.3",))


def test_two_clones_that_join_at_once_leave_one(registered: World) -> None:
    other = registered.tmp / "bea2"
    git(registered.tmp, "clone", "-q", str(registered.origin), "bea2")
    git(other, "switch", "-q", "-c", B_BRANCH)

    def rival() -> None:
        registered.ok("bea", "join", "1.5")

    once_before(registered, registry, "update", rival)
    assert "1.5" in registered.fails("bea", "join", "1.5", where=other)
    assert registered.entry("1.5").token == registered.token("bea", "1.5")
    registered.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_a_third_line_gives_the_place_back_to_its_owner(registered: World) -> None:
    registered.put("refs/tags/claim/ISS-9")
    assert "ISS-9 is already open (claim)" in registered.fails("bea", "join", "1.5")
    registered.holds(*RESERVED, ana=("1.3",))
    registered.drop("refs/tags/claim/ISS-9")
    registered.ok("bea", "join", "1.5")
    registered.holds(*BOTH, ana=("1.3",), bea=("1.5",))


@pytest.mark.parametrize("step", [None, "_push", "_settle", "_given_back"])
def test_an_abandoned_line_is_given_back_to_anybody(joined: World, step: str | None) -> None:
    """Not to whoever tried, and it does not hold the pair again. Also when the process
    died after taking it, or while it was giving it back."""
    joined.forget_branch("bea", B_BRANCH)
    abandon(joined, "1.5")
    git(joined.tmp, "clone", "-q", str(joined.origin), "carla")
    git(joined.clone("carla"), "switch", "-q", "-c", B_BRANCH)
    joined.put("refs/tags/claim/ISS-9")
    if step:
        with joined.patch.context() as patch, pytest.raises(Crash):
            crash_after(patch, pair if step == "_given_back" else registry, step)
            joined.run("carla", "join", "1.5")
        assert joined.entry("1.5").state == "provisional"
        joined.fault("fail")  # the first retry cannot give it back either
        joined.fails("carla", "join", "1.5")
        joined.heal()
    joined.fails("carla", "join", "1.5")
    joined.holds("1.3 ana active", "1.5 carla abandoned", ana=("1.3",))
    joined.close("1.3")
    joined.ok("ana", "release")


# ── release ──────────────────────────────────────────────────────────────────


def test_the_pair_is_released_by_what_main_proves(joined: World) -> None:
    """From a clone that has no line, with every branch of the pair deleted."""
    joined.close("1.3")
    out = joined.fails("bea", "release")
    assert "1.5 (bea) is not closed in origin/main" in out and "1.3" not in out
    joined.holds(*BOTH, ana=("1.3",), bea=("1.5",))
    joined.close("1.5")
    joined.forget_branch("ana", A_BRANCH)
    joined.forget_branch("bea", B_BRANCH)
    git(joined.tmp, "clone", "-q", str(joined.origin), "carla")
    assert "released" in joined.ok("carla", "release")
    joined.holds()
    assert "no pair is registered" in joined.ok("carla", "release")
    joined.holds()


def test_a_task_closed_with_baseline_leaves_is_proved_by_its_close(joined: World) -> None:
    plan = json.loads(git(joined.clone("ana"), "show", "HEAD:feature_list.json"))
    task = next(t for t in plan["features"] if t["id"] == "1.3")
    task["subtasks"][0]["status"] = "baseline"
    joined.merge("feature_list.json", json.dumps(plan))
    joined.close("1.5")
    assert "1.3 (ana) is not closed" in joined.fails("ana", "release")
    joined.close("1.3")
    joined.ok("ana", "release")
    joined.holds(ana=("1.3",), bea=("1.5",))


def test_only_an_approved_close_in_main_is_a_proof(joined: World) -> None:
    joined.close("1.3")
    joined.close("1.5", "CHANGES_REQUESTED")
    (joined.clone("bea") / "progress/task_close_1.5.md").write_text(
        "**Verdict:** TASK_CLOSE_APPROVED\n"
    )
    save(joined.clone("bea"), "approved, not merged")
    assert "1.5 (bea) is not closed" in joined.fails("bea", "release")
    joined.holds(*BOTH, ana=("1.3",), bea=("1.5",))


@pytest.mark.parametrize(
    ("leaves", "released"),
    [(["done", "done"], True), (["done", "pending"], False), (["baseline"], False), ([], False)],
)
def test_an_issue_is_proved_by_its_leaves(world: World, leaves: list[str], released: bool) -> None:
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    git(world.clone("bea"), "switch", "-q", "-c", "fix/ISS-14-fix-thing")
    world.ok("bea", "join", "ISS-14")
    world.close("1.3")
    plan = json.loads(git(world.clone("bea"), "show", "origin/main:feature_list.json"))
    subtasks = [{"id": f"ISS-14.{i}", "status": s} for i, s in enumerate(leaves, 1)]
    plan["issues"] = [{"id": "ISS-14", "title": "x", "subtasks": subtasks}]
    assert "ISS-14 (bea) is not closed" in world.fails("ana", "release")  # not in main at all
    world.merge("feature_list.json", json.dumps(plan))
    if released:
        world.ok("ana", "release")
        world.holds(ana=("1.3",), bea=("ISS-14",))
    else:
        assert "ISS-14 (bea) is not closed" in world.fails("ana", "release")
        world.holds("1.3 ana active", "ISS-14 bea active", ana=("1.3",), bea=("ISS-14",))


def test_release_goes_on_after_a_crash(joined: World) -> None:
    joined.close("1.3")
    joined.close("1.5")
    with joined.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, "_push")
        joined.run("ana", "release")
    joined.ok("ana", "release")
    joined.holds(ana=("1.3",), bea=("1.5",))


def test_release_does_not_need_github(joined: World) -> None:
    joined.close("1.3")
    joined.close("1.5")
    joined.gh(fail=True)
    joined.ok("ana", "release")
    joined.holds(ana=("1.3",), bea=("1.5",))


def test_no_command_copies_the_claims_of_others(registered: World) -> None:
    """`git push --tags` from this clone would bring them back after their release."""
    git(registered.clone("bea"), "config", "remote.origin.tagOpt", "--tags")
    registered.put("refs/tags/claim/ISS-9")
    registered.fails("bea", "join", "1.5")
    registered.fails("bea", "release")
    registered.holds(*RESERVED, ana=("1.3",))


def test_two_releases_at_once_are_one(joined: World) -> None:
    joined.close("1.3")
    joined.close("1.5")
    once_before(joined, registry, "update", lambda: joined.ok("bea", "release"))
    joined.ok("ana", "release")
    joined.holds(ana=("1.3",), bea=("1.5",))


def test_an_unreadable_plan_in_main_releases_nothing(world: World) -> None:
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    world.close("1.3")
    world.merge("feature_list.json", "{broken")
    assert "feature_list.json" in world.fails("ana", "release")
    world.holds("1.3 ana active", "ISS-14 bea reserved", ana=("1.3",))


def test_a_new_pair_starts_after_the_release(joined: World) -> None:
    joined.close("1.3")
    joined.close("1.5")
    joined.ok("ana", "release")
    git(joined.clone("ana"), "fetch", "-q")
    git(joined.clone("ana"), "switch", "-q", "--no-track", "-c", "feat/1.2-task-1-2", "origin/main")
    joined.ok("ana", "register", "1.2", "1.4", "--for", "bea")
    joined.holds("1.2 ana active", "1.4 bea reserved", ana=("1.2",), bea=("1.5",))


# ── release --abandon ────────────────────────────────────────────────────────


def abandon(world: World, line: str, who: str = "ana") -> str:
    return world.ok(who, "release", "--abandon", line)


def test_an_abandoned_line_must_have_left_nothing(joined: World) -> None:
    """Its branch here and in origin, its worktree and its PR: the person deletes them."""
    who, args = "ana", ("release", "--abandon", "1.5")
    tree = joined.tmp / "tree"
    git(joined.clone("ana"), "worktree", "add", "-q", "-b", "feat/1.5-mine", str(tree))
    assert "branch feat/1.5-mine is still here" in joined.fails(who, *args)
    git(joined.clone("ana"), "worktree", "remove", "-f", str(tree))
    git(joined.clone("ana"), "branch", "-qD", "feat/1.5-mine")
    joined.put(f"refs/heads/{B_BRANCH}")
    joined.gh(prs=[B_BRANCH])
    out = joined.fails(who, *args)
    assert f"branch {B_BRANCH} is still in origin" in out and "open PR" in out
    joined.drop(f"refs/heads/{B_BRANCH}")
    assert "open PR" in joined.fails(who, *args)
    joined.holds(*BOTH, ana=("1.3",), bea=("1.5",))
    joined.gh(prs=[])
    assert "another machine" in abandon(joined, "1.5")
    entry = joined.entry("1.5")
    assert (entry.host, entry.files, entry.token) == (None, (), joined.token("bea", "1.5"))
    joined.holds("1.3 ana active", "1.5 bea abandoned", ana=("1.3",), bea=("1.5",))


def test_a_worktree_without_its_branch_is_still_a_worktree(world: World) -> None:
    world.ok("ana", "register", "1.3", "1.5")
    tree = world.tmp / "tree"
    git(world.clone("ana"), "worktree", "add", "-q", "-b", B_BRANCH, str(tree), "origin/main")
    world.ok("ana", "join", "1.5", where=tree)
    git(tree, "switch", "-q", "--detach")
    git(tree, "branch", "-qD", B_BRANCH)
    out = world.fails("ana", "release", "--abandon", "1.5")
    assert f"worktree {tree} is still here" in out
    world.holds("1.3 ana active", "1.5 ana active", ana=("1.3",))
    shutil.rmtree(tree)  # deleted by hand, without telling git
    abandon(world, "1.5")
    world.holds("1.3 ana active", "1.5 ana abandoned", ana=("1.3",))


def test_the_pair_ends_with_the_merge_of_the_lower_line(registered: World) -> None:
    """The higher one is abandoned: nobody is left to wait for."""
    abandon(registered, "1.5")
    assert "1.3 (ana) is not closed" in registered.fails("ana", "release")
    registered.holds("1.3 ana active", "1.5 bea abandoned", ana=("1.3",))
    registered.close("1.3")
    registered.ok("ana", "release")
    registered.holds(ana=("1.3",))


def test_the_lock_outlives_an_abandoned_lower_line(joined: World) -> None:
    """1.5 still cannot close before 1.3: the pair stays in origin, and nobody else gets
    the place, until 1.3 is done again in it."""
    joined.forget_branch("ana", A_BRANCH)
    old = joined.entry("1.3").token
    out = abandon(joined, "1.3", "bea")
    assert "1.5 (bea) is still open" in out and "join 1.3" in out
    assert "1.5 (bea) is not closed" in joined.fails("bea", "release")
    now = ("1.3 ana abandoned", "1.5 bea active")
    joined.holds(*now, bea=("1.5",))
    git(joined.clone("ana"), "switch", "-q", "--no-track", "-c", "feat/1.2-x", "origin/main")
    assert "is already open (pair)" in joined.fails("ana", "register", "1.2", "1.4")
    git(joined.clone("ana"), "switch", "-q", "--no-track", "-c", A_BRANCH, "origin/main")
    joined.ok("ana", "join", "1.3")
    assert joined.entry("1.3").token != old
    joined.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_somebody_else_can_take_an_abandoned_line(joined: World) -> None:
    joined.forget_branch("bea", B_BRANCH)
    abandon(joined, "1.5")
    git(joined.tmp, "clone", "-q", str(joined.origin), "carla")
    git(joined.clone("carla"), "switch", "-q", "-c", B_BRANCH)
    joined.ok("carla", "join", "1.5")
    joined.holds("1.3 ana active", "1.5 carla active", ana=("1.3",))
    assert "already taken by carla" in joined.fails("bea", "join", "1.5")


@pytest.mark.parametrize("order", [("1.3", "1.5"), ("1.5", "1.3")])
def test_two_abandoned_lines_free_the_place(joined: World, order: tuple[str, str]) -> None:
    joined.forget_branch("ana", A_BRANCH)
    joined.forget_branch("bea", B_BRANCH)
    abandon(joined, order[0])
    assert "released" in abandon(joined, order[1])
    joined.holds()
    assert "no pair is registered" in abandon(joined, order[1])


def test_abandoning_the_higher_line_after_the_merge_of_the_lower_one(registered: World) -> None:
    registered.close("1.3")
    abandon(registered, "1.5")
    registered.holds(ana=("1.3",))


def test_a_line_closed_in_main_is_not_abandoned(joined: World) -> None:
    joined.close("1.3")
    joined.forget_branch("ana", A_BRANCH)
    assert "1.3 is closed in origin/main" in joined.fails("ana", "release", "--abandon", "1.3")
    joined.holds(*BOTH, bea=("1.5",))


def test_a_line_that_is_joined_meanwhile_is_not_abandoned(registered: World) -> None:
    once_before(registered, registry, "update", lambda: registered.ok("bea", "join", "1.5"))
    registered.fails("ana", "release", "--abandon", "1.5")
    registered.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_the_state_that_was_seen_counts_too(registered: World) -> None:
    """The same token, but its join has finished since."""
    with registered.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, ledger, "commit")
        registered.run("bea", "join", "1.5")
    assert registered.entry("1.5").state == "provisional"
    once_before(registered, registry, "update", lambda: registered.ok("bea", "join", "1.5"))
    out = registered.fails("ana", "release", "--abandon", "1.5")
    assert "1.5 is active now" in out
    registered.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_a_pair_that_was_never_confirmed_is_cancelled_without_touching_the_work(
    world: World,
) -> None:
    """The register died and its clone is gone or does not want it: 1.3 goes on alone."""
    with world.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, "create")
        world.run("ana", *REGISTER)
    world.put(f"refs/heads/{A_BRANCH}")  # its work is in origin too, and it stays there
    world.holds("1.3 ana provisional", "1.5 bea reserved")
    assert "released" in abandon(world, "1.3", "bea")
    assert git(world.clone("ana"), "branch", "--show-current") == A_BRANCH
    world.holds()


@pytest.mark.parametrize("owner", ["1.3", "1.5"])
def test_abandoning_gives_back_the_pr_slot_of_its_own_line(joined: World, owner: str) -> None:
    entry = joined.entry(owner)
    slot = registry.PullRequest(owner, entry.token, entry.branch, "a" * 40, "pending")
    who = "ana" if owner == "1.3" else "bea"
    with joined.at(who):
        registry.update(owner, "publish", lambda found: replace(found, pr=slot))
    joined.forget_branch("bea", B_BRANCH)
    abandon(joined, "1.5")
    found = joined.registered()
    assert found and found.pr == (None if owner == "1.5" else slot)


@pytest.mark.parametrize("step", ["_save", "_push", "_settle"])
def test_abandon_goes_on_after_a_crash(registered: World, step: str) -> None:
    with registered.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, step)
        registered.run("ana", "release", "--abandon", "1.5")
    abandon(registered, "1.5")
    registered.holds("1.3 ana active", "1.5 bea abandoned", ana=("1.3",))


def test_an_old_abandon_does_not_take_the_next_attempt(registered: World) -> None:
    """It landed and nobody could tell. Somebody joined since: the retry was not about them."""
    with registered.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, "_push")
        registered.run("ana", "release", "--abandon", "1.5")
    registered.ok("bea", "join", "1.5")
    git(registered.clone("ana"), "gc", "-q", "--prune=now")
    out = registered.fails("ana", "release", "--abandon", "1.5")
    assert "an earlier --abandon of 1.5 was about another attempt" in out and "bea" in out
    registered.holds(*BOTH, ana=("1.3",), bea=("1.5",))
    abandon(registered, "1.5")  # said once: now it is about this one
    registered.holds("1.3 ana active", "1.5 bea abandoned", ana=("1.3",), bea=("1.5",))


def test_an_old_abandon_does_not_take_a_line_that_went_active_since(registered: World) -> None:
    """The same attempt, but what was seen was a join that had not finished."""
    with registered.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, ledger, "commit")
        registered.run("bea", "join", "1.5")
    with registered.patch.context() as patch, pytest.raises(Crash):
        crash_after(patch, registry, "_save")
        registered.run("ana", "release", "--abandon", "1.5")
    registered.ok("bea", "join", "1.5")
    out = registered.fails("ana", "release", "--abandon", "1.5")
    assert "an earlier --abandon of 1.5" in out and "(active)" in out
    registered.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_the_commands_run_in_the_project_root(joined: World) -> None:
    """In another directory, the proofs would be the ones of that directory."""
    joined.close("1.3")
    joined.close("1.5")
    where = joined.clone("ana") / "docs"
    for args in (("release",), ("release", "--abandon", "1.5"), ("join", "1.5"), REGISTER):
        assert "project root" in joined.fails("ana", *args, where=where)
    joined.holds(*BOTH, ana=("1.3",), bea=("1.5",))


def test_a_line_outside_the_pair_is_not_abandoned(registered: World) -> None:
    assert "1.4 is not in the pair" in registered.fails("ana", "release", "--abandon", "1.4")
    registered.holds(*RESERVED, ana=("1.3",))


# ── command line ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "args",
    [(), ("register", "1.3"), ("register", "1.3", "x"), ("join",), ("join", "x"), ("nope",)]
    + [("release", "1.3"), ("release", "--abandon"), ("release", "--abandon", "x")]
    + [("register", "1.3", "1.5", "--for"), ("check", "1.3", "1.5")],
)
def test_bad_usage(world: World, args: tuple[str, ...]) -> None:
    assert world.run("ana", *args)[0] == 2
    world.holds()


def test_the_script_runs_on_its_own(registered: World) -> None:
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib/_parallel_pair.py"), "release"],
        cwd=registered.clone("ana"),
        env={**os.environ, "FAKE_GH_ME": "ana", "HARNESS_GH": str(registered.tmp / "bin/gh")},
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 1 and "parallel: 1.3 (ana) is not closed" in res.stdout
    registered.holds(*RESERVED, ana=("1.3",))

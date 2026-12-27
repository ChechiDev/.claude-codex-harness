"""The footprint of a line at its gates, through the real `review_with_codex.sh` with a fake
Codex: which gates reserve it, always before the reviewer, and the prompt of the task gate.
The rules and the faults of the reservation itself are in test_parallel_gates.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import TOOLKIT, Plan, bind_code_approval
from test_parallel_gates import A_FILE, A_SPEC, B_FILE, B_SPEC, clash_by_hand, declare, edit, oid
from test_parallel_kickoff import CLAIM_5, plan_at, specs
from test_parallel_lock import finish, issue_specs, refused
from test_parallel_pair import (
    BOTH,
    World,
    git,
    joined,
    registered,
    save,
    template,
    world,
)

__all__ = ["joined", "registered", "template", "world"]  # fixtures of the module of the pair

pytestmark = pytest.mark.e2e  # real make check

SID = "1.5.1"
MSG, DOC = f"progress/close_{SID}.msg", f"docs/reference/{SID}-sub.md"
SUBJECT = f"feat(domain): it works [{SID}]"
FRONT = f"---\nid: {SID}\ndate: 2026-12-26\nalias: sub\ntags: [x]\n---\n"
SECTIONS = ("concept", "planning", "execution", "problems", "files")
GOOD_DOC = FRONT + "".join(f"<!-- section: {name} -->\ntext\n" for name in SECTIONS)

# Keeps what origin says of the pair while the reviewer runs, and the prompt.
CODEX = r"""#!/usr/bin/env bash
prompt="$(cat)"
echo run >> "$FAKE/runs"
printf '%s\n' "$prompt" > "$FAKE/prompt"
git ls-remote origin refs/harness/parallel 2>/dev/null | cut -f1 > "$FAKE/seen"
case "$(printf '%s\n' "$prompt" | sed -n 's/^Phase: //p' | head -1)" in
  doc)
    mkdir -p docs/reference; cp "$FAKE/first.md" "$CODEX_DOC"
    sed -i 's/^- status: in_progress$/- status: done/' "$CODEX_SPEC"
    python3 harness/sync_plan.py >/dev/null
    [ -z "${CODEX_ALSO:-}" ] || { mkdir -p docs; echo changed >> "$CODEX_ALSO"; }
    printf '%s\n\nWhy it matters.\n' "$CODEX_SUBJECT" > "$CODEX_MSG" ;;
  "doc (repair)") cp "$FAKE/doc.md" "$CODEX_DOC" ;;
  *) printf '# Review\n\n**Verdict:** %s\n\n## Traceability\n\n%s\n%s\n%s\n' "$CODEX_TOKEN" \
       '| Point | Test | Status |' '|---|---|---|' '| goal | t | met |' > "$CODEX_VERDICT" ;;
esac
"""


def gate(
    world: World,
    who: str,
    *args: str,
    token: str = "CHANGES_REQUESTED",
    also: str = "",
    first: str = GOOD_DOC,
) -> subprocess.CompletedProcess[str]:
    """One gate as <who> runs it. A rejection by default: nothing is sealed after it. The
    documenter writes <first>, changes <also>, and makes the doc right in a repair."""
    root, fake = installed(world, who), world.tmp / "fake"
    fake.mkdir(exist_ok=True)
    (fake / "doc.md").write_text(GOOD_DOC)
    (fake / "first.md").write_text(first)
    codex = world.tmp / "bin/codex"
    codex.write_text(CODEX)
    codex.chmod(0o755)
    kinds = {"task": "task_review", "plan": "plan_review", "issue": "issue_review"}
    verdict = f"progress/{kinds.get(args[0], args[0].replace('-', '_'))}_{args[-1]}.md"
    env = {k: v for k, v in os.environ.items() if not k.startswith("HARNESS_")}
    env |= {"CLAUDE_PROJECT_DIR": str(root), "PYTHONDONTWRITEBYTECODE": "1", "FAKE": str(fake)}
    env |= {"CODEX_TOKEN": token, "CODEX_VERDICT": verdict, "CODEX_ALSO": also}
    env |= {"CODEX_DOC": DOC, "CODEX_SPEC": B_SPEC, "CODEX_MSG": MSG, "CODEX_SUBJECT": SUBJECT}
    with world.at(who):
        return subprocess.run(
            ["bash", str(root / "harness/review_with_codex.sh"), *args],
            cwd=root,
            env={**env, "FAKE_GH_ME": who},
            text=True,
            capture_output=True,
            check=False,
        )


def installed(world: World, who: str) -> Path:
    root = world.clone(who)
    if not (root / "harness").exists():
        (root / ".git/info/exclude").write_text("/harness\n/.claude\n/progress/\n/Makefile\n")
        (root / "harness").symlink_to(TOOLKIT / "lib")
        (root / ".claude").mkdir()
        (root / ".claude/codex").symlink_to(TOOLKIT / "codex")
        (root / "Makefile").write_text("check:\n\t@true\n")
    return root


def reviewed(world: World) -> int:
    path = world.tmp / "fake/runs"
    return len(path.read_text().splitlines()) if path.exists() else 0


def prompt(world: World) -> str:
    return (world.tmp / "fake/prompt").read_text()


def passed(res: subprocess.CompletedProcess[str]) -> None:
    assert res.returncode == 0, res.stdout + res.stderr


def verdict(world: World, who: str, name: str, text: str) -> None:
    (installed(world, who) / f"progress/{name}.md").write_text(f"# R\n\n**Verdict:** {text}\n")


def paired(world: World) -> None:
    world.holds(*BOTH, ana=("1.3",), bea=("1.5",))


@pytest.fixture
def ready(joined: World) -> World:
    """bea has the specs of 1.5, approved, and its only subtask in progress."""
    specs(joined, "bea", "1.5")
    edit(joined.clone("bea"), B_SPEC, "- status: pending", "- status: in_progress")
    verdict(joined, "bea", "task_review_1.5", "TASK_APPROVED")
    return joined


def for_task(world: World) -> None:
    (world.clone("bea") / "progress/task_review_1.5.md").unlink()


def for_plan(world: World) -> None:
    pass


def for_doc(world: World) -> None:
    """Its code is written and approved."""
    code = world.clone("bea") / B_FILE
    code.parent.mkdir(parents=True, exist_ok=True)
    code.write_text("x = 1\n")
    verdict(world, "bea", f"review_{SID}", "APPROVED")
    bind_code_approval(world.clone("bea"), SID)


def for_repair(world: World) -> None:
    """A close that waits because of its doc: the message is there and the spec is done."""
    for_doc(world)
    for_close(world, doc=FRONT)


def for_close(world: World, doc: str = GOOD_DOC) -> None:
    for_doc(world)
    bea = world.clone("bea")
    (bea / DOC).parent.mkdir(parents=True, exist_ok=True)
    (bea / DOC).write_text(doc)
    (bea / MSG).write_text(f"{SUBJECT}\n\nWhy it matters.\n")
    spec = bea / B_SPEC
    spec.write_text(spec.read_text().replace("in_progress", "done"))
    assert Plan.run_py(plan_at(bea), "sync_plan.py").returncode == 0


def for_task_close(world: World) -> None:
    finish(world, "bea", "1.5")


Setup = Callable[[World], None]
GATES: dict[str, tuple[tuple[str, ...], Setup]] = {
    "task": (("task", "1.5"), for_task),
    "plan": (("plan", SID), for_plan),
    "doc": (("doc", SID), for_doc),
    "repair": (("doc", SID), for_repair),
    "close": (("close", SID), for_close),
}


def clean(world: World) -> None:
    git(world.clone("bea"), "reset", "-q", "--hard")
    git(world.clone("bea"), "clean", "-qfd")


# ── a clash stops the gate before the reviewer ───────────────────────────────


@pytest.mark.parametrize("name", GATES)
def test_a_clash_stops_the_gate_before_the_reviewer(ready: World, name: str) -> None:
    args, setup = GATES[name]
    clash_by_hand(ready)
    setup(ready)
    before, head = oid(ready), git(ready.clone("bea"), "rev-parse", "HEAD")
    tree = git(ready.clone("bea"), "status", "--porcelain")
    res = gate(ready, "bea", *args)
    refused((res.returncode, res.stdout), "1.3 and 1.5 both touch", A_FILE)
    assert reviewed(ready) == 0
    assert (oid(ready), git(ready.clone("bea"), "rev-parse", "HEAD")) == (before, head)
    assert git(ready.clone("bea"), "status", "--porcelain") == tree
    if name in ("repair", "close"):
        assert (ready.clone("bea") / MSG).read_text().startswith(SUBJECT)
    clean(ready)
    paired(ready)  # no claim of 1.5 either


def test_a_clash_stops_the_task_close(ready: World) -> None:
    """The lower one: nothing else holds it."""
    declare(ready, "ana", A_SPEC, "src/app/shared.py")
    finish(ready, "ana", "1.3")
    declare(ready, "bea", B_SPEC, "src/app/shared.py")
    passed(gate(ready, "bea", "plan", SID))
    before = oid(ready)
    res = gate(ready, "ana", "task-close", "1.3")
    refused((res.returncode, res.stdout), "1.3 and 1.5 both touch src/app/shared.py")
    assert (reviewed(ready), oid(ready)) == (1, before)
    paired(ready)


@pytest.mark.parametrize("path", [A_FILE, "src/app/fix.py"])
def test_the_gate_of_the_issue_of_the_pair(world: World, path: str) -> None:
    world.ok("ana", "register", "1.3", "ISS-14", "--for", "bea")
    git(world.clone("bea"), "switch", "-q", "-c", "fix/ISS-14-fix-thing")
    world.ok("bea", "join", "ISS-14")
    issue_specs(world, "bea", path)
    res = gate(world, "bea", "issue", "ISS-14")
    if path == A_FILE:
        refused((res.returncode, res.stdout), "1.3 and ISS-14 both touch", A_FILE)
        assert reviewed(world) == 0
    else:
        passed(res)
        assert path in world.entry("ISS-14").files
    world.holds("1.3 ana active", "ISS-14 bea active", ana=("1.3",), bea=("ISS-14",))


# ── the reservation comes first ──────────────────────────────────────────────


@pytest.mark.parametrize("name", ["task", "plan"])
def test_the_footprint_is_in_origin_before_the_reviewer_runs(ready: World, name: str) -> None:
    args, setup = GATES[name]
    setup(ready)
    before = oid(ready)
    passed(gate(ready, "bea", *args))
    assert reviewed(ready) == 1
    assert (ready.tmp / "fake/seen").read_text().strip() == oid(ready) != before
    assert set(ready.entry("1.5").files) == {B_FILE, B_SPEC}
    if name == "task":
        ready.extra.add(CLAIM_5)
    paired(ready)


@pytest.mark.parametrize("name", ["plan", "doc", "close"])
def test_a_push_that_fails_stops_the_gate_until_the_retry(ready: World, name: str) -> None:
    args, setup = GATES[name]
    setup(ready)
    before, head = oid(ready), git(ready.clone("bea"), "rev-parse", "HEAD")
    ready.fault("fail")
    res = gate(ready, "bea", *args)
    refused((res.returncode, res.stdout), "origin does not show the change")
    assert (reviewed(ready), oid(ready)) == (0, before)
    assert git(ready.clone("bea"), "rev-parse", "HEAD") == head
    ready.heal()
    ready.fault("lost")  # and an answer that is lost is not a refusal
    passed(gate(ready, "bea", *args))
    assert B_FILE in ready.entry("1.5").files
    paired(ready)


def test_an_unreachable_origin_stops_the_close(ready: World) -> None:
    for_close(ready)
    bea = ready.clone("bea")
    head = git(bea, "rev-parse", "HEAD")
    git(bea, "remote", "set-url", "origin", str(ready.tmp / "gone.git"))
    res = gate(ready, "bea", "close", SID)
    refused((res.returncode, res.stdout), "cannot reach origin")
    assert git(bea, "rev-parse", "HEAD") == head
    git(bea, "remote", "set-url", "origin", str(ready.origin))
    passed(gate(ready, "bea", "close", SID))
    assert git(bea, "rev-parse", "HEAD~1") == head
    paired(ready)


@pytest.mark.parametrize("name", ["doc", "close"])
def test_a_gate_that_stops_after_its_reservation_goes_on(ready: World, name: str) -> None:
    """The footprint is in origin, and the check of the close is red: nothing is committed."""
    args, setup = GATES[name]
    setup(ready)
    bea = ready.clone("bea")
    head = git(bea, "rev-parse", "HEAD")
    makefile = installed(ready, "bea") / "Makefile"
    makefile.write_text("check:\n\t@false\n")
    res = gate(ready, "bea", *args)
    assert res.returncode == 1 and "nothing committed" in res.stderr, res.stderr
    assert git(bea, "rev-parse", "HEAD") == head
    held = oid(ready)
    assert set(ready.entry("1.5").files) == {B_FILE, B_SPEC, DOC}
    makefile.write_text("check:\n\t@true\n")
    passed(gate(ready, "bea", "close", SID))
    assert git(bea, "rev-parse", "HEAD~1") == head
    assert oid(ready) == held
    paired(ready)


# ── the close: what the documenter changed counts too ────────────────────────


def test_the_close_publishes_what_the_documenter_wrote(ready: World) -> None:
    for_doc(ready)
    passed(gate(ready, "bea", "doc", SID))
    assert git(ready.clone("bea"), "log", "-1", "--format=%s") == SUBJECT
    assert set(ready.entry("1.5").files) == {B_FILE, B_SPEC, DOC}
    paired(ready)


def ana_holds_the_architecture(world: World) -> None:
    (world.clone("ana") / "docs/architecture.md").write_text("of 1.3\n")
    save(world.clone("ana"), "architecture")
    verdict(world, "ana", "task_review_1.3", "TASK_APPROVED")
    passed(gate(world, "ana", "plan", "1.3.1"))
    for_doc(world)


def test_a_repair_is_not_launched_over_a_clash(ready: World) -> None:
    """The documenter clashed and its doc is not whole: it does not run again."""
    ana_holds_the_architecture(ready)
    bea, runs = ready.clone("bea"), reviewed(ready)
    head = git(bea, "rev-parse", "HEAD")
    res = gate(ready, "bea", "doc", SID, also="docs/architecture.md", first=FRONT)
    refused((res.returncode, res.stdout), "1.3 and 1.5 both touch docs/architecture.md")
    assert f"review_with_codex.sh doc {SID}" in res.stderr
    assert reviewed(ready) == runs + 1
    assert git(bea, "rev-parse", "HEAD") == head
    (bea / "docs/architecture.md").unlink()
    passed(gate(ready, "bea", "doc", SID))  # repairs the doc that waits, and closes
    assert "Repair mode" in prompt(ready)
    assert (bea / DOC).read_text() == GOOD_DOC
    assert git(bea, "rev-parse", "HEAD~1") == head
    paired(ready)


def test_a_refused_repair_is_done_once_the_clash_is_undone(ready: World) -> None:
    """The refusal comes before the snapshot that says what a repair may change."""
    ana_holds_the_architecture(ready)
    for_repair(ready)
    bea, runs = ready.clone("bea"), reviewed(ready)
    (bea / "docs/architecture.md").write_text("of 1.5\n")
    res = gate(ready, "bea", "doc", SID)
    refused((res.returncode, res.stdout), "1.3 and 1.5 both touch docs/architecture.md")
    assert reviewed(ready) == runs
    (bea / "docs/architecture.md").unlink()
    passed(gate(ready, "bea", "doc", SID))
    assert (bea / DOC).read_text() == GOOD_DOC
    assert git(bea, "log", "-1", "--format=%s") == SUBJECT
    paired(ready)


def test_what_the_check_of_the_close_changes_counts_too(ready: World) -> None:
    ana_holds_the_architecture(ready)
    for_close(ready)
    bea = ready.clone("bea")
    head = git(bea, "rev-parse", "HEAD")
    makefile = installed(ready, "bea") / "Makefile"
    makefile.write_text("check:\n\t@echo generated > docs/architecture.md\n")
    res = gate(ready, "bea", "close", SID)
    refused((res.returncode, res.stdout), "1.3 and 1.5 both touch docs/architecture.md")
    assert git(bea, "rev-parse", "HEAD") == head
    assert (bea / MSG).read_text().startswith(SUBJECT)
    makefile.write_text("check:\n\t@true\n")
    (bea / "docs/architecture.md").unlink()
    passed(gate(ready, "bea", "close", SID))
    paired(ready)


def test_a_documenter_that_clashes_commits_nothing(ready: World) -> None:
    ana_holds_the_architecture(ready)
    bea = ready.clone("bea")
    head = git(bea, "rev-parse", "HEAD")
    res = gate(ready, "bea", "doc", SID, also="docs/architecture.md")
    refused((res.returncode, res.stdout), "1.3 and 1.5 both touch docs/architecture.md")
    assert f"review_with_codex.sh close {SID}" in res.stderr
    assert git(bea, "rev-parse", "HEAD") == head
    assert (bea / MSG).read_text().startswith(SUBJECT)
    assert "docs/architecture.md" not in ready.entry("1.5").files
    (bea / "docs/architecture.md").unlink()  # the person undoes it, as the refusal says
    passed(gate(ready, "bea", "close", SID))
    assert git(bea, "rev-parse", "HEAD~1") == head
    assert not (bea / MSG).exists()
    paired(ready)


# ── the prompt of the task gate ──────────────────────────────────────────────


def test_the_task_gate_asks_codex_about_the_skipped_tasks(ready: World) -> None:
    for_task(ready)
    passed(gate(ready, "bea", "task", "1.5"))
    text = prompt(ready)
    assert "## Skipped tasks" in text and "1.3 ana, 1.5 bea" in text
    assert re.findall(r"^  - (1\.\d) .+: .+$", text, re.M) == ["1.2", "1.4"]
    for_plan(ready)
    verdict(ready, "bea", "task_review_1.5", "TASK_APPROVED")
    passed(gate(ready, "bea", "plan", SID))
    assert "Skipped tasks" not in prompt(ready)
    ready.extra.add(CLAIM_5)
    paired(ready)


def test_a_question_that_cannot_be_asked_stops_the_task_gate(ready: World) -> None:
    """The registry is read for the reservation and is gone for the question."""
    for_task(ready)
    root = installed(ready, "bea")
    (root / "harness").unlink()
    (root / "harness").mkdir()
    for path in (TOOLKIT / "lib").iterdir():
        (root / "harness" / path.name).symlink_to(path)
    script = root / "harness/_parallel_pair.py"
    script.unlink()
    script.write_text(
        'import sys\nif sys.argv[1] == "skipped":\n    sys.exit("[FAIL]  parallel: x → y")\n'
        f"sys.path.insert(0, {str(TOOLKIT / 'lib')!r})\nimport _parallel_pair\n"
        "raise SystemExit(_parallel_pair.main(sys.argv[1:]))\n"
    )
    res = gate(ready, "bea", "task", "1.5")
    assert res.returncode == 1 and "[FAIL]  parallel: x → y" in res.stderr, res.stderr
    assert reviewed(ready) == 0
    paired(ready)


# ── in the queue nothing changes ─────────────────────────────────────────────


RE_CHANGING = re.compile(r"/tmp/harness-[a-z-]+\.\w+|(?<=commit )[0-9a-f]{7,}")  # names, ids


def in_the_queue(world: World) -> list[tuple[int, str, str, str]]:
    """What the plan gate, the doc gate and the close of 1.5.1 answer and ask Codex, each time
    from the same state, without the names that change on every run."""
    bea = installed(world, "bea")
    start = git(bea, "rev-parse", "HEAD")
    found = []
    for name in ("plan", "doc", "close"):
        args, setup = GATES[name]
        setup(world)
        res = gate(world, "bea", *args)
        said = (res.stdout, res.stderr, prompt(world) if reviewed(world) else "")
        out, err, asked = (RE_CHANGING.sub("_", text) for text in said)
        found.append((res.returncode, out, err, asked))
        assert (git(bea, "rev-parse", "HEAD") != start) == (name != "plan")  # it did commit
        git(bea, "reset", "-q", "--hard", start)
        shutil.rmtree(world.tmp / "fake")
        shutil.rmtree(bea / ".git/harness-gate-runs")
        shutil.rmtree(bea / "progress/review_history", ignore_errors=True)
        (bea / f"progress/plan_review_{SID}.md").unlink(missing_ok=True)
    return found


def test_without_a_pair_the_gates_answer_as_without_an_origin(world: World) -> None:
    """Nor does an origin that does not answer stop them, as it never did."""
    bea = world.clone("bea")
    specs(world, "bea", "1.5")
    more = (bea / B_SPEC).read_text().replace(SID, "1.5.2").replace("m151", "m152")
    (bea / B_SPEC.replace(SID, "1.5.2")).write_text(more)  # so that no PR is due yet
    edit(bea, B_SPEC, "- status: pending", "- status: in_progress")
    verdict(world, "bea", "task_review_1.5", "TASK_APPROVED")
    with_origin = in_the_queue(world)
    assert [rc for rc, *_ in with_origin] == [0, 0, 0], with_origin
    assert not any("parallel" in text for _, *texts in with_origin for text in texts)
    assert not any("Skipped tasks" in text for _, *texts in with_origin for text in texts)
    git(bea, "remote", "set-url", "origin", str(world.tmp / "gone.git"))
    assert in_the_queue(world) == with_origin
    git(bea, "remote", "remove", "origin")
    assert in_the_queue(world) == with_origin
    git(bea, "remote", "add", "origin", str(world.origin))
    assert world.pushes() == 0
    world.holds()

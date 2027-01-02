"""`make checks-propose` (Track 2, E4): Codex, read-only, says which checks and packs fit the
project and why, and the harness keeps it as a proposal. Nothing reaches harness.toml here
(test_checks_apply.py), and what Codex answers is data to check, not to trust."""

from __future__ import annotations

import json
import re
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

import _checks_propose
import pytest
from checks_proposal_world import CHECKS, Answer, World, base, entry, library, make_world, says
from conftest import AGENT_ENV


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    made = make_world(tmp_path, monkeypatch)
    made.write("pyproject.toml", '[project]\nname = "dates"\n')
    made.write("docs/stack.md", "# Stack\n")
    made.answers(library())
    for name in AGENT_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    return made


def propose() -> int:
    return _checks_propose.main(["propose"])


# ── what the human gets ──────────────────────────────────────────────────────


def test_a_library_without_api_gets_no_contract_nor_ui_and_is_told_why(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert propose() == 0
    data = tomllib.loads(world.proposal.read_text())
    out = capsys.readouterr().out
    for name, why in (("contract", "it has no API: nothing listens"), ("ui", "no interface")):
        assert data["checks"][name]["use"] is False and why in data["checks"][name]["reason"]
        assert name in out and why in out
    assert data["packs"]["react"]["use"] is False and data["packs"]["secure"]["use"] is True
    assert "make checks-apply" in out and str(world.proposal) in out
    assert not world.toml.exists()


def test_what_does_not_wait_for_the_network_has_timeouts_as_not_applicable(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert propose() == 0
    stability = tomllib.loads(world.proposal.read_text())["checks"]["stability"]
    assert stability["use"] is True
    assert stability["not_applicable"] == {"timeouts": "it makes no network calls"}
    assert "stability.timeouts: it makes no network calls" in capsys.readouterr().out


def test_a_base_check_left_without_points_is_pointed_out(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert propose() == 0
    warnings = [x for x in capsys.readouterr().out.splitlines() if "[WARN]" in x]
    assert any("component" in line for line in warnings)
    assert not any("stability" in line for line in warnings)


def test_the_points_of_a_check_that_is_not_used_do_not_matter(world: World) -> None:
    answer = library()
    answer["checks"][0] = says("contract", False, "no API", schema="no API")
    world.answers(answer)
    assert propose() == 0
    assert "not_applicable" not in tomllib.loads(world.proposal.read_text())["checks"]["contract"]


# ── what Codex gets ──────────────────────────────────────────────────────────


def test_codex_is_read_only_whatever_harness_toml_says(world: World) -> None:
    world.write("harness.toml", '[codex]\nsandbox = "danger-full-access"\nnetwork = true\n')
    assert propose() == 0
    args = world.got("args").splitlines()
    assert args[0] == "exec" and args[args.index("--sandbox") + 1] == "read-only"
    assert "danger-full-access" not in args and not any("network" in arg for arg in args)
    assert args[args.index("--model") + 1].startswith("gpt-")


def test_the_prompt_has_the_two_indexes_the_stack_and_the_manifest(world: World) -> None:
    world.write("web/package.json", "{}\n")
    assert propose() == 0
    prompt = world.got("prompt")
    for text in ("docs/stack.md", "pyproject.toml", "web/package.json", "contract", "react",
                 "The API keeps its contract", "How to write React",
                 "timeouts: waits for something outside: network, process"):  # fmt: skip
        assert text in prompt, text
    named = set(re.findall(r"[\w/.-]+\.md", prompt))
    assert named == {"docs/stack.md", "AGENTS.md", "CLAUDE.md"}  # no text of a check


def test_the_schema_only_takes_the_names_that_exist(world: World) -> None:
    assert propose() == 0
    kinds = json.loads(world.got("schema"))["properties"]
    names = kinds["checks"]["items"]["properties"]["name"]["enum"]
    assert names == ["contract", "ui"]
    assert kinds["base"]["items"]["properties"]["name"]["enum"] == ["stability", "component"]
    assert "use" not in kinds["base"]["items"]["properties"]  # not there to be false
    assert kinds["packs"]["items"]["properties"]["name"]["enum"] == ["react", "secure"]


def test_what_only_runs_at_releases_needs_a_release_plan(world: World) -> None:
    assert propose() == 0
    assert "canary" not in world.got("prompt")
    world.write("docs/releases.md", "# Releases\n")
    world.answers(
        {**library(), "checks": [*library()["checks"], says("canary", False, "one user")]}
    )
    assert propose() == 0
    assert "canary" in world.got("prompt")


def test_the_session_of_codex_goes_to_a_file_that_claude_cannot_open(
    world: World, capfd: pytest.CaptureFixture[str]
) -> None:
    assert propose() == 0
    seen = capfd.readouterr()
    assert "SESSION OF CODEX" not in seen.out + seen.err
    (log,) = world.logs.glob("harness-codex-*")  # the name that _read_guard.py closes
    assert "SESSION OF CODEX" in log.read_text() and str(log) in seen.out


# ── without docs/stack.md ────────────────────────────────────────────────────


def test_without_a_stack_document_it_works_and_says_so(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.root / "docs/stack.md").unlink()
    assert propose() == 0
    assert "There is no docs/stack.md" in world.got("prompt")
    assert "pyproject.toml" in world.got("prompt")
    based = tomllib.loads(world.proposal.read_text())["based_on"]
    assert "no docs/stack.md" in based and "pyproject.toml" in based
    out = capsys.readouterr().out
    assert "[WARN]" in out and "no docs/stack.md" in out


def test_without_a_manifest_either_it_uses_the_files(world: World) -> None:
    (world.root / "docs/stack.md").unlink()
    (world.root / "pyproject.toml").unlink()
    assert propose() == 0
    based = tomllib.loads(world.proposal.read_text())["based_on"]
    assert "no docs/stack.md" in based and "no dependency manifest" in based


def test_a_project_with_many_manifests_can_be_applied(world: World) -> None:
    (world.root / "docs/stack.md").unlink()
    for n in range(50):
        world.write(f"packages/customer-portal-with-a-long-name-{n}/package.json", "{}\n")
    world.write("packages/web/pyproject.toml", "")
    assert propose() == 0
    kept = _checks_propose.read(world.root, _checks_propose.offer(world.root))
    assert "and 49 more" in kept.based_on
    assert "and 12 more, deeper in the tree: look for package.json, pyproject.toml" in world.got(
        "prompt"
    )


def test_two_projects_of_a_monorepo_have_a_proposal_each(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert propose() == 0
    before = world.proposal.read_bytes()
    world.write("backend/pyproject.toml", "")
    monkeypatch.chdir(world.root / "backend")
    world.answers({**library(), "project": "the backend"})
    assert propose() == 0
    assert world.proposal.read_bytes() == before
    assert "the backend" in (world.proposal.parent / "backend/proposal.toml").read_text()


def test_a_stack_document_that_is_not_approved_is_said(world: World) -> None:
    assert propose() == 0
    assert "not approved" in tomllib.loads(world.proposal.read_text())["based_on"]


# ── an answer is not trusted ─────────────────────────────────────────────────


def _edit(kind: str, name: str, /, **values: object) -> Callable[[Answer], None]:
    return lambda answer: entry(answer, kind, name).update(values)


def _left_out(point: str, reason: str) -> list[dict[str, str]]:
    return [{"point": point, "reason": reason}]


WRONG: dict[str, tuple[Callable[[Answer], None], str]] = {
    "a base check taken away": (_edit("base", "stability", use=False), "unknown key(s) ['use']"),
    "a base check among those to choose": (
        lambda a: a["checks"].append(says("stability", False, "x")),
        "'stability' is a base check",
    ),
    "a base check only among those to choose": (
        lambda a: a.update(
            base=a["base"][1:], checks=[*a["checks"], says("stability", False, "x")]
        ),
        "'stability' is a base check",
    ),
    "a check to choose among the base ones": (
        lambda a: a.update(base=[*a["base"], base("contract", "x")], checks=a["checks"][1:]),
        "'contract' is not a base check",
    ),
    "a check that does not say its points": (
        lambda a: a["base"][0].pop("not_applicable"),
        "missing or unknown key(s) ['not_applicable']",
    ),
    "a point with another key": (
        _edit("base", "stability", not_applicable=[{"point": "timeouts", "reason": "a", "x": 1}]),
        "missing or unknown key(s) ['x']",
    ),
    "no base checks": (lambda a: a.pop("base"), "base must be a list"),
    "a point that every project has": (
        _edit("base", "stability", not_applicable=_left_out("errors", "it never fails")),
        "'errors' applies to any project",
    ),
    "a point that does not exist": (
        _edit("base", "stability", not_applicable=_left_out("timeout", "no network")),
        "unknown point 'timeout'",
    ),
    "an unknown point of a check that is not used": (
        _edit("checks", "contract", not_applicable=_left_out("typo", "no API")),
        "unknown point 'typo'",
    ),
    "a point twice": (
        _edit("base", "stability", not_applicable=_left_out("timeouts", "a") * 2),
        "twice",
    ),
    "a check that does not exist": (_edit("checks", "ui", name="uy"), "unknown check 'uy'"),
    "a pack that does not exist": (_edit("packs", "react", name="vue"), "unknown pack 'vue'"),
    "a check twice": (lambda a: a["checks"].append(a["checks"][0]), "twice"),
    "a check without an answer": (lambda a: a["checks"].pop(), "nothing of the check 'ui'"),
    "a pack without an answer": (lambda a: a["packs"].pop(), "nothing of the pack 'secure'"),
    "no reason": (_edit("checks", "ui", reason="  "), "reason"),
    "a reason of two lines": (_edit("checks", "ui", reason="a\n[checks]\noff = []"), "reason"),
    "a reason with terminal codes": (_edit("checks", "ui", reason="a\x1b[2Jb"), "reason"),
    "a reason too long": (_edit("packs", "react", reason="x" * 2_000), "reason"),
    "a point without a reason": (
        _edit("base", "stability", not_applicable=_left_out("timeouts", "")),
        "reason",
    ),
    "use that is not true or false": (_edit("checks", "ui", use="no"), "true or false"),
    "another key": (_edit("checks", "ui", off=True), "unknown key"),
    "no packs": (lambda a: a.pop("packs"), "packs"),
    "a list that is not one": (lambda a: a.update(checks="all"), "checks"),
    "an entry that is not a table": (lambda a: a["checks"].append("all"), "checks"),
}


@pytest.mark.parametrize("case", WRONG)
def test_a_wrong_answer_leaves_no_proposal(
    world: World, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    edit, message = WRONG[case]
    answer = library()
    edit(answer)
    world.answers(answer)
    assert propose() == 1
    err = capsys.readouterr().err
    assert "[FAIL]" in err and message in err and "\x1b[2J" not in err, err
    assert not world.proposal.exists()


def test_a_key_twice_is_not_half_read(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    text = json.dumps(library())
    world.answers(
        text.replace('"not_applicable": [', '"not_applicable": [], "not_applicable": [', 1)
    )
    assert propose() == 1 and not world.proposal.exists()
    assert "twice" in capsys.readouterr().err


def test_with_nothing_to_choose_codex_is_not_asked_for_it(world: World, tmp_path: Path) -> None:
    """An empty list with no names in the schema took any: a real run put a base check there."""
    (tmp_path / "checks.toml").write_text(CHECKS.split("[contract]")[0])
    (tmp_path / "packs.toml").write_text("")
    answer = library()
    world.answers({"project": answer["project"], "base": answer["base"]})
    assert propose() == 0
    assert set(json.loads(world.got("schema"))["properties"]) == {"project", "base"}
    assert '"checks": [' not in world.got("prompt")
    assert _checks_propose.read(world.root, _checks_propose.offer(world.root)).packs == {}


def test_files_that_git_cannot_list_are_not_no_files(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.root / ".git/index").write_text("broken")
    assert propose() == 1
    assert "git" in capsys.readouterr().err and not (world.bin / "prompt").exists()


@pytest.mark.parametrize("answer", ["", "I think that it is fine", "[]", "{" * 50_000])
def test_an_answer_that_is_not_the_json_asked_for(world: World, answer: str) -> None:
    world.answers(answer)
    assert propose() == 1 and not world.proposal.exists()


def test_a_failed_run_keeps_the_proposal_there_was_and_says_so(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert propose() == 0
    before = world.proposal.read_bytes()
    monkeypatch.setenv("FAKE_CODEX_RC", "3")
    assert propose() == 1
    err = capsys.readouterr().err
    assert "exit 3" in err and "earlier proposal" in err
    assert world.proposal.read_bytes() == before


def test_codex_that_answers_nothing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    (world.bin / "answer").unlink()
    assert propose() == 1
    assert "answer" in capsys.readouterr().err


def test_without_codex_it_says_what_to_do(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (world.bin / "codex").unlink()
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert propose() == 1
    assert "manual" in capsys.readouterr().err


def test_a_name_of_the_toolkit_cannot_be_read(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    (tmp_path / "checks.toml").write_text("[broken\n")
    assert propose() == 1
    assert "[FAIL]" in capsys.readouterr().err and not (world.bin / "prompt").exists()


# ── manual mode ──────────────────────────────────────────────────────────────


def test_in_manual_mode_the_human_launches_codex_and_brings_the_answer(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    world.write("harness.toml", '[codex]\nmode = "manual"\n')
    assert propose() == 0
    out = capsys.readouterr().out
    assert not (world.bin / "prompt").exists() and not world.proposal.exists()
    assert "codex exec" in out and "--sandbox read-only" in out
    assert "The API keeps its contract" in out and "_checks_propose.py import" in out
    answer = world.proposal.with_name("manual-answer.json")  # one for each project
    assert out.count(str(answer)) == 2
    answer.write_text(json.dumps(library()))
    assert _checks_propose.main(["import", str(answer)]) == 0
    assert tomllib.loads(world.proposal.read_text())["checks"]["contract"]["use"] is False


def test_the_proposal_says_what_codex_had_and_not_what_there_is_now(
    world: World, tmp_path: Path
) -> None:
    (tmp_path / "a.json").write_text(json.dumps(library()))
    assert _checks_propose.main(["import", str(tmp_path / "a.json")]) == 1  # nobody asked
    world.write("harness.toml", '[codex]\nmode = "manual"\n')
    (world.root / "docs/stack.md").unlink()
    assert propose() == 0
    world.write("docs/stack.md", "# Stack\n")
    assert _checks_propose.main(["import", str(tmp_path / "a.json")]) == 0
    assert "no docs/stack.md" in tomllib.loads(world.proposal.read_text())["based_on"]


@pytest.mark.parametrize("who", ["an agent", "no terminal"])
def test_only_the_human_imports_an_answer(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    who: str,
) -> None:
    """It may be any file: what is in it would be taken for what Codex said."""
    (tmp_path / "a.json").write_text(json.dumps(library()))
    world.write("harness.toml", '[codex]\nmode = "manual"\n')
    assert propose() == 0
    if who == "an agent":
        monkeypatch.setenv("CLAUDECODE", "1")
    else:
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert _checks_propose.main(["import", str(tmp_path / "a.json")]) == 1
    assert "human" in capsys.readouterr().err and not world.proposal.exists()


def test_importing_checks_the_answer_too(world: World, tmp_path: Path) -> None:
    world.write("harness.toml", '[codex]\nmode = "manual"\n')
    assert propose() == 0
    answer = library()
    entry(answer, "checks", "ui")["use"] = "no"
    (tmp_path / "a.json").write_text(json.dumps(answer))
    assert _checks_propose.main(["import", str(tmp_path / "a.json")]) == 1
    assert _checks_propose.main(["import", str(tmp_path / "none.json")]) == 1
    assert not world.proposal.exists()


@pytest.mark.parametrize("argv", [[], ["apply"], ["propose", "x"], ["import"]])
def test_usage(argv: list[str]) -> None:
    assert _checks_propose.main(argv) == 2

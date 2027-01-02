"""`make checks-apply` (Track 2, E4): the human, and nobody else, takes the proposal of Codex to
harness.toml. It shows each change and asks; it never takes a base check away, never drops what
the human chose, and the rest of the file stays as it was."""

from __future__ import annotations

import json
import os
import pty
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

import _checks_apply
import _checks_propose
import _config
import _guard
import pytest
from checks_proposal_world import World, base, library, make_world, says
from conftest import AGENT_ENV, Project, bash_payload, human_env, write_payload
from i0_projects import install_project

BLOCKED = 2

PROPOSED = ".git/harness-checks/proposal.toml"
GIT_PATH = '"$(git rev-parse --git-path harness-checks/proposal.toml)"'


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    made = make_world(tmp_path, monkeypatch)
    made.write("pyproject.toml", '[project]\nname = "dates"\n')
    for name in AGENT_ENV:
        monkeypatch.delenv(name, raising=False)
    made.answers(library())
    assert _checks_propose.main(["propose"]) == 0
    return made


def apply(
    monkeypatch: pytest.MonkeyPatch,
    answer: str | Callable[[str], str] = "y",
    terminal: bool = True,
) -> int:
    """As the human does: what they type, or what happens when it asks."""
    monkeypatch.setattr("builtins.input", answer if callable(answer) else lambda _: answer)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: terminal, raising=False)
    return _checks_apply.main(["apply"])


def chosen(root: Path) -> tuple[_config.ChecksChoice | None, tuple[str, ...] | None]:
    return _config.load_checks(root), _config.load_standards(root)


TIMEOUTS = {"stability.timeouts": "it makes no network calls"}
STATES = {"component.states": "it has no interface"}


# ── what it writes ───────────────────────────────────────────────────────────


def test_it_writes_the_sections_in_a_project_without_file(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert apply(monkeypatch) == 0
    checks, packs = chosen(world.root)
    assert checks == _config.ChecksChoice((), (), {**TIMEOUTS, **STATES})
    assert packs == ("secure",)
    out = capsys.readouterr().out
    assert "stability.timeouts" in out and "it makes no network calls" in out and "secure" in out
    assert "make harness-link" in out and "commit" in out


def test_a_project_with_the_single_link_is_told_how_the_packs_get_to_claude(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mine = world.root.rename(world.root.with_name("My API"))
    monkeypatch.chdir(mine)
    (mine / ".claude").mkdir()
    (mine / ".claude/skills").symlink_to("/nonexistent")
    capsys.readouterr()
    assert apply(monkeypatch) == 0
    out = capsys.readouterr().out
    assert f"'{mine}' --migrate-skills" in out and "--apply" in out and "harness-link" not in out


def test_the_rest_of_the_file_stays_byte_for_byte(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = b'# mine  \r\n[codex]\r\nmode = "auto" # why\r\n'
    world.toml.write_bytes(before)
    world.toml.chmod(0o600)
    assert apply(monkeypatch) == 0
    after = world.toml.read_bytes()
    assert after.startswith(before) and b"\n" not in after.replace(b"\r\n", b"")
    assert world.toml.stat().st_mode & 0o777 == 0o600
    assert chosen(world.root)[1] == ("secure",)


def test_a_section_at_the_end_without_a_last_newline(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.toml.write_bytes(b'[standards]\r\npacks = ["secure"]\r\n[checks]\r\nuse = ["ui"]')
    assert apply(monkeypatch) == 0
    written = world.toml.read_bytes()
    assert not written.endswith((b"\r", b"\n")) and b"\r" not in written.replace(b"\r\n", b"")
    checks, _ = chosen(world.root)
    assert checks is not None and checks.use == ("ui",) and len(checks.not_applicable) == 2


@pytest.mark.parametrize(
    ("folder", "command"),
    [
        ("backend", "sed -i 's/true/false/' ../.git/harness-checks/proposal.toml"),
        (".git", "rm harness-checks/proposal.toml"),
        (".git/harness-checks", "sed -i 's/true/false/' proposal.toml"),
    ],
)
def test_nor_from_where_an_earlier_command_left_the_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str, command: str
) -> None:
    (tmp_path / folder).mkdir(parents=True)
    monkeypatch.setattr(_guard, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    where = {"cwd": str(tmp_path / folder)}
    with pytest.raises(_guard.Blocked):
        _guard.guard_bash({**bash_payload(command), **where})
    _guard.guard_bash({**bash_payload("cat proposal.toml; ls harness-checks"), **where})


def test_a_section_in_the_middle_is_changed_in_its_place(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = '# Mine\n[codex]\nmode = "auto"\n\n'
    tail = '\n# Areas of the plan\n[[areas]]\nname = "Input"\npaths = ["src/**"]\n'
    world.toml.write_text(
        head + '[checks]\nuse = [\n  "ui",\n]\n\n[checks.not_applicable]\n'
        '"stability.timeouts" = "mine: issue #12"\n' + tail
    )
    assert apply(monkeypatch) == 0
    text = world.toml.read_text()
    assert text.startswith(head + "[checks]\n") and tail in text
    checks, _ = chosen(world.root)
    assert checks is not None and checks.use == ("ui",)  # chosen by the human: it stays
    assert checks.not_applicable == {"stability.timeouts": "mine: issue #12", **STATES}


def test_reasons_with_any_text_read_back_the_same(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    reason = 'says "none" in C:\\docs # not [a] table, niño — 日本'
    answer = library()
    answer["base"][0] = base("stability", "x", timeouts=reason)
    world.answers(answer)
    assert _checks_propose.main(["propose"]) == 0 and apply(monkeypatch) == 0
    checks, _ = chosen(world.root)
    assert checks is not None and checks.not_applicable["stability.timeouts"] == reason


def test_what_codex_proposes_to_use_is_added(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    answer = library()
    answer["checks"][0] = says("contract", True, "src/api", versions="it has one version")
    world.answers(answer)
    assert _checks_propose.main(["propose"]) == 0 and apply(monkeypatch) == 0
    checks, _ = chosen(world.root)
    assert checks is not None and checks.use == ("contract",)
    assert checks.not_applicable["contract.versions"] == "it has one version"


# ── what the human had decided ───────────────────────────────────────────────


def test_it_never_touches_off_nor_drops_what_was_chosen(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world.toml.write_text(
        '[standards]\npacks = ["react"]\n\n[checks]\nuse = ["ui"]\noff = ["component"]\n'
    )
    assert apply(monkeypatch) == 0
    assert chosen(world.root) == (
        _config.ChecksChoice(("ui",), ("component",), TIMEOUTS),
        ("react", "secure"),
    )
    out = capsys.readouterr().out
    assert "stays" in out and "ui" in out and "react" in out


def test_an_exception_that_no_longer_holds_is_removed_and_shown(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world.toml.write_text('[checks.not_applicable]\n"stability.timeouts" = "no network"\n')
    answer = library()
    answer["base"][0] = base("stability", "it calls an API now")
    world.answers(answer)
    assert _checks_propose.main(["propose"]) == 0
    capsys.readouterr()
    assert apply(monkeypatch) == 0
    checks, _ = chosen(world.root)
    assert checks is not None and "stability.timeouts" not in checks.not_applicable
    assert "stability.timeouts" in capsys.readouterr().out


def test_names_that_the_toolkit_does_not_have_stay(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`make check` warns about them; taking them away is the human's."""
    world.toml.write_text('[checks]\nuse = ["old"]\n\n[checks.not_applicable]\n"old.x" = "why"\n')
    assert apply(monkeypatch) == 0
    checks, _ = chosen(world.root)
    assert checks is not None and checks.use == ("old",) and checks.not_applicable["old.x"] == "why"


def test_a_second_time_there_is_nothing_to_change(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert apply(monkeypatch) == 0
    before = world.toml.read_bytes()
    capsys.readouterr()

    def nobody(_: str) -> str:
        raise AssertionError("it asked")

    assert apply(monkeypatch, nobody) == 0
    assert "nothing to change" in capsys.readouterr().out and world.toml.read_bytes() == before


# ── when it writes nothing ───────────────────────────────────────────────────


@pytest.mark.parametrize("answer", ["", "n", "no", "yes please"])
def test_without_a_yes_nothing_is_written(
    world: World, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    assert apply(monkeypatch, answer) == 1
    assert not world.toml.exists()


def test_an_end_of_input_is_a_no(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def closed(_: str) -> str:
        raise EOFError

    assert apply(monkeypatch, closed) == 1 and not world.toml.exists()


@pytest.mark.parametrize("name", AGENT_ENV)
def test_an_agent_session_cannot_apply(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    monkeypatch.setenv(name, "1")
    assert apply(monkeypatch) == 1
    assert "human" in capsys.readouterr().err and not world.toml.exists()


def test_without_a_terminal_it_does_not_apply(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert apply(monkeypatch, terminal=False) == 1
    assert "terminal" in capsys.readouterr().err and not world.toml.exists()


def test_without_a_proposal_it_says_how_to_get_one(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world.proposal.unlink()
    assert apply(monkeypatch) == 1
    assert "make checks-propose" in capsys.readouterr().err


@pytest.mark.parametrize(
    "section",
    [
        '[checks]\n# why ui: the client asked\nuse = ["ui"]\n',
        '[checks]\nuse = ["ui"]  # the client asked\n',
        '[checks]\nuse = ["ui"]\n\n# exceptions\n[checks.not_applicable]\n"ui.x" = "why"\n',
        'checks.use = ["ui"]\n',
        'checks = { use = ["ui"] }\n',
        '[checks.not_applicable]\n"ui.x" = "issue \\u002342" # for now\n',
    ],
)
def test_a_section_it_cannot_rewrite_whole_is_left_to_the_human(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], section: str
) -> None:
    """A comment of theirs would be lost."""
    world.toml.write_text(section)
    capsys.readouterr()
    assert apply(monkeypatch) == 1
    seen = capsys.readouterr()
    assert world.toml.read_text() == section
    assert (
        "by hand" in seen.err and '"stability.timeouts" = "it makes no network calls"' in seen.out
    )


def test_a_comment_in_a_section_that_does_not_change_is_no_problem(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    packs = '[standards]\npacks = ["secure"]  # audit of May\n'
    world.toml.write_text(packs)
    assert apply(monkeypatch) == 0
    assert world.toml.read_text().startswith(packs)


@pytest.mark.parametrize("text", ["[broken\n", "[checks]\nuse = 3\n", "[standards]\npack = []\n"])
def test_a_wrong_harness_toml_is_not_touched(
    world: World, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    world.toml.write_text(text)
    assert apply(monkeypatch) == 1 and world.toml.read_text() == text


def test_a_link_is_not_followed(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    other = tmp_path / "other.toml"
    other.write_text("")
    world.toml.symlink_to(other)
    assert apply(monkeypatch) == 1
    assert other.read_text() == "" and world.toml.is_symlink()


def test_a_file_that_changes_while_it_asks_is_not_overwritten(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def edits(_: str) -> str:
        world.toml.write_text("[review]\nmax_rounds = 2\n")
        return "y"

    assert apply(monkeypatch, edits) == 1
    assert "changed" in capsys.readouterr().err
    assert world.toml.read_text() == "[review]\nmax_rounds = 2\n"


# ── the proposal is not trusted ──────────────────────────────────────────────

TAMPERED = {
    "a base check taken away": ("use = true", "use = false", "base check"),
    "an off of its own": ("[checks.stability]", 'off = ["stability"]\n[checks.stability]', "off"),
    "an off in a check": ("[checks.stability]", "[checks.stability]\noff = true", "unknown key"),
    "a point that every project has": ("timeouts =", "errors =", "any project"),
    "a point that does not exist": ("timeouts =", "timeout =", "unknown point"),
    "a check that does not exist": ("[checks.ui]", "[checks.uy]", "unknown check"),
    "a reason with terminal codes": ("it makes no", "\\u001b[2Jit makes no", "reason"),
    "a reason that is a table": ('"it makes no network calls"', "{ a = 1 }", "reason"),
    "a version that is not a number": ("version = 1", "version = true", "version"),
    "a version with decimals": ("version = 1", "version = 1.0", "version"),
    "an unknown point of a check that is not used": (
        "[checks.ui]",
        '[checks.contract.not_applicable]\ntypo = "x"\n[checks.ui]',
        "unknown point",
    ),
    "another version": ("version = 1", "version = 2", "version"),
    "not TOML": ("version = 1", "version", "TOML"),
}


@pytest.mark.parametrize("case", TAMPERED)
def test_a_proposal_that_was_changed_for_the_worse_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    old, new, message = TAMPERED[case]
    text = world.proposal.read_text()
    assert old in text
    world.proposal.write_text(text.replace(old, new, 1))
    capsys.readouterr()
    assert apply(monkeypatch) == 1
    err = capsys.readouterr().err
    assert message in err and "\x1b[2J" not in err, err
    assert not world.toml.exists()


def test_the_human_can_edit_it(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    text = world.proposal.read_text()
    world.proposal.write_text(
        text.replace("[packs.secure]\nuse = true", "[packs.secure]\nuse = false")
    )
    assert apply(monkeypatch) == 0
    assert chosen(world.root)[1] is None


def test_a_proposal_older_than_the_toolkit_asks_for_another(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    index = tmp_path / "checks.toml"
    index.write_text(index.read_text() + '\n[fuzz]\nsummary = "Random input"\nglobs = ["**"]\n'
                     'gates = ["code"]\nsize = 1\n')  # fmt: skip
    assert apply(monkeypatch) == 1
    err = capsys.readouterr().err
    assert "'fuzz'" in err and "make checks-propose" in err


def test_a_link_in_the_place_of_the_proposal_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    copy = tmp_path / "copy.toml"
    world.proposal.rename(copy)
    world.proposal.symlink_to(copy)
    assert apply(monkeypatch) == 1 and not world.toml.exists()


def test_a_base_check_left_without_points_is_pointed_out(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert apply(monkeypatch) == 0
    warnings = [x for x in capsys.readouterr().out.splitlines() if "[WARN]" in x]
    assert any("component" in line for line in warnings)
    assert not any("stability" in line for line in warnings)


# ── Claude ───────────────────────────────────────────────────────────────────


def _judge(command: str) -> str | None:
    try:
        _guard.guard_bash(bash_payload(command))
    except _guard.Blocked as blocked:
        return str(blocked)
    return None


@pytest.mark.parametrize(
    "command",
    [
        "make checks-apply",
        "make -s checks-apply",
        "make -C . checks-apply",
        "make check checks-apply",
        "make FOO=1 checks-apply",
        "gmake checks-apply",
        "env -u CLAUDECODE make checks-apply",
        "env -u CLAUDECODE script -qc 'make checks-apply' /dev/null",
        "bash -c 'yes | make checks-apply'",
        "T=checks-apply; make $T",
        "make ./checks-apply",
        "make $(echo checks-apply)",
        "read -r T <<< checks-apply; make $T",
        'read -r T <<< checks-apply; make "$T"',
        "read -r T <<< checks-apply; make -s $T",
        "read -r T <<< checks-apply; make -j $T",
        "make -C . -sf Makefile -- checks-apply",
        "make -j4 -O checks-apply",
        "make LINT=$(echo x checks-apply)",
        "read -r T <<< checks-propose; make -s $T PATH=/tmp/fake",
        "make -j 4 checks-propose",
        'make -j "$(printf checks-propose)" PATH=/tmp/fake',
        "ARGS='-s checks-propose'; make $ARGS PATH=/tmp/fake",
        "make -f <(cat Makefile) checks-propose PATH=/tmp/fake",
        "make {checks-propose,PATH=/tmp/fake}",
        'make -j "$(printf checks-apply)"',
        "ARGS='-s checks-apply'; make $ARGS",
        "make -f <(cat Makefile) checks-apply",
        "find README.md -exec make checks-apply \\;",
        "find . -name checks-apply -exec make {} \\;",
        "make PATH=/tmp/fake checks-propose",
        "make -s checks-propose PATH=/tmp/fake",
        "make check ./checks-propose",
        "make $(echo checks-propose) PATH=/tmp/fake",
        "find README.md -exec make PATH=/tmp/fake checks-propose \\;",
        # a copy of another script with one of these names
        "cp harness/_changelog.py docs/_checks_apply.py && "
        "python3 docs/_checks_apply.py consolidate --apply",
        "cp harness/_changelog.py docs/_checks_propose.py && "
        "python3 docs/_checks_propose.py consolidate --apply",
        "echo checks-apply | xargs make",
        "if true; then make checks-apply; fi",
        'echo "${x:-\'}"; make checks-apply; echo "\'"',
        "python3 harness/_checks_apply.py apply",
        "cd harness && python3 -B _checks_apply.py apply",
        "python3 -c 'import _checks_apply; _checks_apply.main([\"apply\"])'  # harness",
        "python3 harness/_checks_propose.py import /tmp/mine.json",
        "PATH=/tmp/fake:$PATH python3 harness/_checks_propose.py propose",
        "PATH=/tmp/fake:$PATH make checks-propose",
        "export PATH=/tmp/fake; make checks-propose",
        "make checks-propose SHELL=/tmp/fake",
        "echo x > .git/harness-checks/proposal.toml",
        "sed -i 's/true/false/' .git/harness-checks/proposal.toml",
        "cp /tmp/mine.toml .git/harness-checks/proposal.toml",
        "rm .git/harness-checks/proposal.toml",
        'cp /tmp/mine.toml "$(git rev-parse --git-path harness-checks/proposal.toml)"',
        "sed -i 's/true/false/' \"$(git rev-parse --git-path harness-checks)/proposal.toml\"",
        'p=$(git rev-parse --git-path harness-checks); cp /tmp/mine.toml "$p/proposal.toml"',
        "env PATH=/tmp/fake sh -c 'make checks-propose'",
        f"if [ -f {PROPOSED} ]; then sed -i 's/true/false/' {PROPOSED}; fi",
        f"if true; then cp /tmp/mine.toml {GIT_PATH}; fi",
        f"for f in a b; do rm {PROPOSED}; done",
        f"{{ cp /tmp/mine.toml {PROPOSED}; }}",
        "if true; then env PATH=/tmp/fake sh -c 'make checks-propose'; fi",
        f"bash <<'EOF'\nsed -i 's/true/false/' {PROPOSED}\nEOF",
        f"if true; then bash -s <<< 'rm {PROPOSED}'; fi",
        "bash <<'EOF'\nmake checks-apply\nEOF",
        "sh <<'EOF'\nmake checks-propose PATH=/tmp/fake\nEOF",
        "make -C $dir checks-apply",
        "python3 -c 'from pathlib import Path; "
        'Path("docs/_checks_apply.py").symlink_to("../harness/_legacy.py")\' '
        "&& python3 docs/_checks_apply.py seal",
        "ln -s ../harness/_legacy.py docs/_checks_apply.py; python3 docs/_checks_apply.py seal",
        f"[ -d no ] && cd no; sed -i 's/true/false/' {PROPOSED}",
        "cd -- .git/harness-checks && sed -i 's/true/false/' proposal.toml",
        "PATH=/tmp/fake:$PATH; sh -c 'make checks-propose'",
        "env -S 'make checks-apply'",
        "env -S 'make checks-propose PATH=/tmp/fake'",
        f"curl -o {PROPOSED} file:///tmp/proposal.toml",
        f"vim -es -c '%s/true/false/' -c wq {PROPOSED}",
        "echo 'make checks-apply' | bash",
        "echo 'make checks-propose PATH=/tmp/fake' | sh -s",
        f"echo 'rm {PROPOSED}' | bash",
        f"if [ -d no ]; then cd no; fi; sed -i 's/true/false/' {PROPOSED}",
        "if [ -d no ]; then cd no; fi; make checks-propose; echo x > harness.toml",
        "if true; then cd .git; fi; rm harness-checks/proposal.toml",
        f"if [ -d no ]; then cd no; fi; if true; then rm {PROPOSED}; fi",
        "python3 harness/_checks_propose.py \\\n    import /tmp/answer.json",
        "python3 \\\n harness/_checks_propose.py import /tmp/answer.json",
        "if true; then python3 harness/_checks_propose.py import /tmp/answer.json; fi",
        "if [ -d /tmp/fake ]; then PATH=/tmp/fake:$PATH; fi; make checks-propose",
        "{ PATH=/tmp/fake:$PATH; make checks-propose; }",
        "if true; then export PATH=/tmp/fake; fi; make checks-propose",
        "uv --directory backend run make checks-apply",
        "uv --directory backend run make checks-propose PATH=/tmp/fake",
        'make {checks-propose,X="$Y"}',
        'make -C "$dir" checks-apply',
        "timeout 9 env PATH=/tmp/fake bash -c 'make -s checks-propose'",
        "echo '[checks]' >> harness.toml",
        # a value that the same line sets, or that Bash takes from what ran before
        'read -r T <<< checks-apply; make -j 4 "${T}"',
        'for T in checks-apply; do make "$T"; done',
        ': ${T:=checks-apply}; make "$T"',
        'echo checks-apply; make "$_"',
        'make "${T:-checks-apply}"',
        'make -j "${T:-checks-propose}" PATH=/tmp/fake',
        'read -r T <<< checks-apply; make "${T:-4}"',
        "make -j $(nproc; echo checks-apply)",
        "make -j $(nproc || echo checks-apply)",
        "make -j $((echo 4); echo checks-apply)",
        "echo checks-apply > t; make $(cat t)",
        'read -r <<< checks-apply; make "$REPLY"',
        "bash -c 'make \"$1\"' _ checks-apply",
        'make -j "$JOBS" "$(echo checks-propose)" PATH=/tmp/fake',
        # a `cd` that may not have moved the shell
        f"! cd docs && sed -i 's/true/false/' {PROPOSED}",
        f"false && cd docs; sed -i 's/true/false/' {PROPOSED}",
        f"true || cd docs && sed -i 's/true/false/' {PROPOSED}",
        f"cd docs | cat && sed -i 's/true/false/' {PROPOSED}",
        f"(cd docs); rm {PROPOSED}",
        f"(cd docs && ls) && rm {PROPOSED}",
        f"env cd docs; rm {PROPOSED}",
        f"cd docs more; sed -i 's/true/false/' {PROPOSED}",
        f"cd no; sed -i 's/true/false/' {PROPOSED}",
        f"cd docs && sed -i 's/true/false/' ../{PROPOSED}",
        f"cd docs && cp /tmp/mine.toml ../{PROPOSED}",
        # a name that only looks like a number of jobs
        'sysctl() { echo checks-apply; }; make "$(nproc || sysctl -n hw.ncpu)"',
        'nproc() { echo checks-apply; }; make "$(nproc)"',
        'function nproc { echo checks-apply; }; make -j 4 "$(nproc)"',
        "shopt -s expand_aliases\nalias nproc='echo checks-apply'\nmake \"$(nproc)\"",
        'make "$(nproc || echo checks-apply)"',
        'make "$(nproc || sysctl -n hw.ncpu || echo checks-apply)"',
        # the name of a variable, where something on the line could set it
        'f() { read -r $1 <<< checks-apply; }; f JOBS; make "$JOBS"',
        'grep() { read -r $2 <<< checks-apply; }; grep -e JOBS; make "$JOBS"',
        'grep -o JOBS a | { read -r n; read -r "$n" <<< checks-apply; make "$JOBS"; }',
        'echo "$(grep -o JOBS a | { read n; read "$n" <<< checks-apply; make "$JOBS"; })"',
        'grep -o JOBS a | bash -c \'read n; read "$n" <<< checks-apply; make "$JOBS"\'',
        'cat <(grep -o JOBS a | (read n; read "$n" <<< checks-apply; make "$JOBS"))',
        'echo "${JOBS:=checks-apply}"; make "$JOBS"',
        'echo "${JOBS=checks-apply}" && make -j 4 "$JOBS"',
        'printf -v JOBS checks-apply; make "$JOBS"',
        'JOBS=checks-apply; grep -e JOBS a; make "$JOBS"',
        'export JOBS=checks-apply && make "$JOBS"',
        # braces that give a goal, besides an assignment or in the place of one
        "make lint FILES=src/{foo,bar}.py checks-apply",
        "make {FILES=a,checks-apply}",
        "make {checks-apply,FILES=a}",
        "make -C {docs,checks-apply}",
        "make FILES={a,b} {check,checks-apply}",
        "T='x checks-apply'; make FILES={a,$T}",
        "Ta='x checks-apply'; make FILES=$T{a,b}",
        "Ta=checks-apply; T=X=; make $T{a,b}",
        "make .DEFAULT_GOAL={checks-apply,checks-apply}",
        "make MAKEFLAGS={checks-apply,checks-apply}",
        "make checks-propose FILES={a,b}",
        # an expansion that may give nothing, next to the name
        "echo JOBS; make ${JOBS}checks-apply",
        'make "${JOBS}checks-apply"',
        "make checks-apply$JOBS",
        "make -s checks${A}-${B}apply; echo checks-apply",
        "make ./${JOBS}checks-apply",
        "make $(sysctl -n hw.ncpu || sysctl -n hw.foo)checks-apply",
        "make $(sysctl -n hw.foo)checks-apply",
        "make ${JOBS}checks-propose PATH=/tmp/fake",
    ],
)
def test_claude_can_neither_apply_nor_write_the_proposal(command: str) -> None:
    assert _judge(command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "make checks-propose",
        "make check",
        "make -j$(nproc) check && grep checks-apply docs/configuration.md",
        "make -j $(nproc) check && grep checks-apply docs/configuration.md",
        "make \"LINT_FILES=$(git ls-files '*checks-apply*')\" lint",
        'make -j "$(nproc)" check; grep checks-propose docs/configuration.md',
        "make V=$FOO check",
        "make $TARGET && make -j $JOBS check",
        "make -C checks-apply check",
        "make -sC checks-propose check",
        "make lint LINT_FILES=\"$(git ls-files '*checks-apply*')\"",
        "make lint LINT_FILES=docs/checks-apply",
        "find docs -name '*.md' -exec grep -l checks-apply {} +",
        "cat .git/harness-checks/proposal.toml",
        'cat "$(git rev-parse --git-path harness-checks/proposal.toml)"',
        'p=$(git rev-parse --git-path harness-checks); cat "$p/proposal.toml"',
        "env FOO=1 true; make checks-propose",
        f"if [ -f {PROPOSED} ]; then cat {PROPOSED}; fi",
        f"if [ -f {PROPOSED} ]; then make checks-propose; fi",
        f"bash <<'EOF'\ncat {PROPOSED}\nEOF",
        "cat <<'EOF'\nmake checks-apply\nEOF",
        'make -C "$dir" lint LINT_FILES=tests/checks-apply.py',
        """make check REPORT='{"target":"checks-apply"}'""",
        "if [ -d backend ]; then cd backend; fi; make checks-propose",
        "make \\\n  checks-propose",
        f"cat {PROPOSED}; echo 'ls docs' | bash --version",
        "echo 'make checks-apply' | grep make",
        "cd backend && make checks-propose > out.txt",
        'make -j"$JOBS" check && grep checks-apply docs/configuration.md',
        "bash -c 'make checks-propose'",
        "FILES='src/checks-apply.py src/a.py'; make lint LINT_FILES=\"$FILES\"",
        "FILES='src/checks-apply.py src/a.py'; make lint \"LINT_FILES=$FILES\"",
        "grep -rn checks-apply docs",
        "echo 'run make checks-apply in your terminal'",
        "git log --grep 'make checks-apply'",
        'make -j "$JOBS" check && grep checks-apply docs/configuration.md',
        "make -j ${JOBS} check && grep checks-propose docs/configuration.md",
        'make "$TARGET"; grep checks-apply docs/configuration.md',
        # how many jobs, and where
        'make -j "${JOBS:-4}" check && grep checks-apply docs/configuration.md',
        "make -j ${JOBS:-$(nproc)} check && grep checks-apply docs/configuration.md",
        'make -j "$(getconf _NPROCESSORS_ONLN)" check && grep checks-apply docs/configuration.md',
        "make -j$(nproc --all) check && grep checks-propose docs/usage.md",
        "make -j $(nproc --ignore=2) check && grep checks-propose docs/usage.md",
        "make -j $(nproc 2>/dev/null || echo 4) check && grep checks-apply docs/usage.md",
        "make -j $(sysctl -n hw.ncpu) check && grep checks-apply docs/usage.md",
        "make -j `nproc` check && grep checks-apply docs/usage.md",
        "make -j $(( $(nproc) - 1 )) check && grep checks-apply docs/usage.md",
        "make -j$(($(nproc)/2)) check && grep checks-apply docs/usage.md",
        "make -j $((JOBS * 2)) check && grep checks-apply docs/usage.md",
        "make -C $(git rev-parse --show-toplevel) check && grep checks-apply docs/usage.md",
        "make -C $(pwd) check && grep checks-apply docs/usage.md",
        f"cd docs && cp ../{PROPOSED} backup.toml",
        f"cd docs; cp ../{PROPOSED} backup.toml",
        f"(cd docs && cp ../{PROPOSED} backup.toml)",
        "cd docs && grep -rn checks-apply . > found.txt",
        'make -j "$(nproc || sysctl -n hw.ncpu)" check && grep checks-apply docs/usage.md',
        "make -j $(nproc 2>/dev/null || sysctl -n hw.ncpu || echo 4) check; grep checks-apply a",
        "make -j `nproc || getconf _NPROCESSORS_ONLN` check && grep checks-propose docs/usage.md",
        'make -C "$(git rev-parse --show-toplevel || pwd)" check && grep checks-apply a',
        'make -j "$JOBS" check && grep -e JOBS -e checks-apply docs/configuration.md',
        "grep -nE 'JOBS|checks-apply' docs/usage.md | head -5; make -j \"$JOBS\" check",
        'cd backend && make -j ${JOBS:-4} check 2>&1 | tail -3; rg "JOBS=" checks-apply.md',
        "make lint FILES=src/{foo,bar}.py && grep checks-apply docs/configuration.md",
        "make lint FILES={src,tests}/{a,b}.py; grep checks-propose docs/configuration.md",
        "make lint FILES+=src/a{1..3}.py && grep checks-apply docs/configuration.md",
    ],
)
def test_claude_can_ask_for_a_proposal_and_read_it(command: str) -> None:
    assert _judge(command) is None


@pytest.mark.parametrize("line", ["make checks-apply", "PATH=/tmp/fake make checks-propose"])
def test_a_script_of_the_project_does_not_hide_it(project: Project, line: str) -> None:
    (project.root / "go.sh").write_text(f"#!/bin/sh\n{line}\n")
    res = project.run("guard_bash.sh", bash_payload("sh ./go.sh"))
    assert res.returncode == BLOCKED, res.stderr


def test_the_file_tools_do_not_write_it_either(project: Project) -> None:
    for rel in (".git/harness-checks/proposal.toml", "harness.toml"):
        res = project.run("guard_write.sh", write_payload(project.root / rel))
        assert res.returncode == BLOCKED, rel


def test_the_proposal_of_a_linked_worktree_is_closed_too(project: Project, tmp_path: Path) -> None:
    """Its git dir is outside the worktree."""
    tree = tmp_path / "other"
    subprocess.run(["git", "worktree", "add", "-q", str(tree)], cwd=project.root, check=True)
    proposal = f"{_checks_propose.FOLDER}/backend/{_checks_propose.PROPOSAL}"
    where = subprocess.run(
        ["git", "rev-parse", "--git-path", proposal],
        cwd=tree, text=True, capture_output=True, check=True,
    ).stdout.strip()  # fmt: skip
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(tree)}
    res = subprocess.run(
        ["bash", str(_guard.TOOLKIT / "lib" / "guard_write.sh")],
        cwd=tree, env=env, input=json.dumps(write_payload(where)), text=True, capture_output=True,
    )  # fmt: skip
    assert res.returncode == BLOCKED, res.stderr


# ── whole, in an installed project ───────────────────────────────────────────

CODEX = """#!/usr/bin/env python3
import json, pathlib, sys
args = sys.argv[1:]
sys.stdin.read()
kinds = json.loads(pathlib.Path(args[args.index("--output-schema") + 1]).read_text())["properties"]
names = lambda kind: kinds[kind]["items"]["properties"]["name"]["enum"]
left = {"stability": [{"point": "timeouts", "reason": "a CLI without network"}]}
pathlib.Path(args[args.index("-o") + 1]).write_text(json.dumps({
    "project": "a command line tool",
    "base": [{"name": n, "reason": "base", "not_applicable": left.get(n, [])}
             for n in names("base")],
    "checks": [],
    "packs": [{"name": n, "use": False, "reason": "no input of others"} for n in names("packs")],
}))
"""


@pytest.mark.e2e
def test_from_the_proposal_to_what_a_subtask_gets(tmp_path: Path) -> None:
    made = install_project(tmp_path, "python")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "codex").write_text(CODEX)
    (bin_dir / "codex").chmod(0o755)
    env = human_env({**made.env, "PATH": f"{bin_dir}:{made.env['PATH']}"})
    run = ["make", "-s", "--no-print-directory"]
    res = subprocess.run(
        [*run, "checks-propose"], cwd=made.root, env=env, text=True, capture_output=True
    )
    assert res.returncode == 0, res.stdout + res.stderr
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=made.root, env=env, text=True, capture_output=True
    )
    assert "proposal" not in status.stdout

    refused = subprocess.run(
        [*run, "checks-apply"], cwd=made.root, env=env, text=True, capture_output=True,
        stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert refused.returncode != 0 and "terminal" in refused.stderr

    master, slave = pty.openpty()
    os.write(master, b"y\n")
    res = subprocess.run(
        [*run, "checks-apply"], cwd=made.root, env=env, text=True, capture_output=True, stdin=slave
    )
    os.close(slave)
    os.close(master)
    assert res.returncode == 0, res.stdout + res.stderr
    written = tomllib.loads((made.root / "harness.toml").read_text())
    assert written["checks"] == {"not_applicable": {"stability.timeouts": "a CLI without network"}}
    shown = subprocess.run(
        ["python3", "harness/_checks.py", "check"],
        cwd=made.root, env=env, text=True, capture_output=True,
    )  # fmt: skip
    assert "not applicable: stability.timeouts (a CLI without network)" in shown.stdout

"""The format of a pack and what it may cite (Track 2, E2).

The rules are in `pack_rules.py`. Here they are proved with test packs, and applied to what
the toolkit has in `packs/` and `codex/checks/`.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import _standards
import pytest
from conftest import TOOLKIT
from pack_rules import (
    CODE_WORDS,
    NAMES,
    ORDINARY,
    Names,
    check_faults,
    ecc_references,
    ours_of,
    pack_faults,
    packs_faults,
    unknown_references,
)

OURS = ours_of(TOOLKIT)
SKILL = """---
name: react
description: Components, hooks and state in React.
---

# React

Call hooks at the top level. Codex reviews it in the `code` gate; write the tests as the
`py-pytest` skill says and run `make test`.
"""
PROVENANCE = """repo = "https://github.com/affaan-m/ECC"
commit = "d2ea884e813acaef74362f09a53f4a5d6626ecdd"
license = "MIT"
sources = ["skills/react-patterns", "agents/react-build-resolver"]

[review]
verdict = "APPROVED"
date = 2027-01-02
sha256 = "{sha}"

[[changes]]
before = "`react-reviewer`"
after = "the `code` gate"

[[changes]]
before = "/react-review"
after = ""
"""


def _pack(
    packs: Path, text: str = SKILL, name: str = "react", provenance: str = PROVENANCE
) -> Path:
    folder = packs / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(text, "utf-8")
    sha = hashlib.sha256(text.encode()).hexdigest()
    (folder / "PROVENANCE.toml").write_text(provenance.replace("{sha}", sha), "utf-8")
    return folder


def _index(packs: Path, size: int, name: str = "react") -> None:
    (packs / "index.toml").write_text(
        f'[{name}]\nsummary = "x"\nglobs = ["**/*.tsx"]\ngates = ["code"]\nsize = {size}\n'
    )


# ── what the toolkit has ─────────────────────────────────────────────────────


def test_the_packs_of_the_toolkit_are_right() -> None:
    assert packs_faults(TOOLKIT / "packs", OURS) == []


def test_the_checks_of_the_toolkit_are_right() -> None:
    assert check_faults(TOOLKIT / "codex" / "checks", OURS) == []


def test_what_the_harness_has_is_read_from_the_harness() -> None:
    assert {"leader", "claude-planner", "implementer"} <= OURS.agents
    assert {"reviewer", "documenter", "codex-planner"} <= OURS.agents  # the roles of Codex
    assert {"plan", "code", "task-close", "phase-close", "releases", "issue"} <= OURS.gates
    assert not {"close", "pr", "seal", "security"} & OURS.gates
    assert {"check", "test", "lint", "plan", "harness-link"} <= OURS.targets
    assert {"py-style", "docs", "implement", "github"} <= OURS.skills


# ── a reference to ECC ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Ask `react-reviewer` to look at it.", "react-reviewer"),
        ("Ask react-reviewer to look at it.", "react-reviewer"),  # no other meaning
        ("Ask the React-Reviewer.", "react-reviewer"),
        ("Then run /react-review on it.", "react-review"),
        ("Then run `/react-review src/`.", "react-review"),
        ("See `react-testing`.", "react-testing"),
        ("See **react-testing**.", "react-testing"),
        ("See [react-testing](https://x.test).", "react-testing"),
        ("See [tests](../react-testing/SKILL.md).", "react-testing"),
        ("See skills/react-testing for more.", "react-testing"),
        ("The react-testing skill has more.", "react-testing"),
        ("Two skills help: vite-patterns,\nvue-patterns and react-testing.", "react-testing"),
        ("## Related\n\n- react-testing: how to test", "react-testing"),
        ("## Related\n\n- react-testing", "react-testing"),
        ("| react-testing | how to test |", "react-testing"),
        ("Load ecc:react-testing first.", "react-testing"),
        ("Start with react-testing.", "react-testing"),
        ("| React | react-patterns, react-testing, vue-patterns |", "react-testing"),
        ("```text\n/project:gan-build x\n```", "gan-build"),
        ("The security-review skill has more.", "security-review"),
        ("Two skills help: api-design and error-handling.", "error-handling"),
        ("See `error-handling`.", "error-handling"),
        ("Skills: `py-style`, api-design, error-handling.", "error-handling"),
        ("Run `tdd` before editing.", "tdd"),
        ("Use `/planner` first.", "planner"),
        ("See [details](../planner.md).", "planner"),
        ("See [the command](../tdd.md).", "tdd"),
        ("```text\n/project:tdd x\n```", "tdd"),
        ("Run ecc:docs.", "docs"),  # ECC's, though we have one
        ("The observer agent, or ecc:observer.", "observer"),
        ("Run `/observer`.", "observer"),
        ("The `benchmark` skill.", "benchmark"),
        ("Run /blueprint.", "blueprint"),
        ("Delegate to the planner agent.", "planner"),
        ("Delegate to the `planner`.", "planner"),
        ("Agent: planner", "planner"),
        ('Agent(subagent_type="planner")', "planner"),
        ("Use the tdd command.", "tdd"),
        ("Start with /tdd.", "tdd"),
        ("The gateguard-fact-force hook stops it.", "gateguard-fact-force"),
        ("It runs in `pre:bash:dispatcher`.", "pre:bash:dispatcher"),
        ("See scripts/hooks/session-start.js.", "session-start"),
        ("```text\n/react-review src/\n```", "react-review"),
        ("```sh\n/tdd\n```", "tdd"),
        ("```ts\n// see the react-testing skill\n```", "react-testing"),
        ("~~~\nreact-reviewer\n~~~", "react-reviewer"),
    ],
)
def test_a_reference_to_ecc_is_found(text: str, name: str) -> None:
    assert name in ecc_references(text, NAMES, OURS)


@pytest.mark.parametrize(
    "text",
    [
        "Verify that the plan has docs, and learn to prune it.",
        "Good error-handling code has one place for database-migrations.",
        "Never call `eval` on what a user sends.",
        "Put it in an `aside`, and let `pm2` start it; `verify` the token.",
        "Use `observer` from mobx, or `const [observer] = useState(null)`.",
        "Time it with the `benchmark` fixture, and group the routes in a `Blueprint`.",
        "Use a custom skill for error-handling, and an agent for code-review.",
        "Keep them in the `plan` gate; the `docs` skill says how to write it.",
        "Turn `/docs` off in production.",  # the skill of ours has that name
        "Verify hooks with a custom hook for error-handling.",
        "`GET /projects` lists them and `POST /sessions` opens one.",
        '```py\n@router.get("/projects")\n@router.get("/plan/{id}")\n```',
        "```sh\nmake verify\nmake plan\n```",
        "The claude-planner agent writes it.",
        "`make project-init` and `make plan` do it.",
        "| error-handling | one place |\n\n- code-review findings: fix them",
        "`react-testing-library` and `@testing-library/react`",
        "`mysql-patterns-extra`",
        "See https://x.test/react-testing-tips.",
        "```ts\nconst observer = new IntersectionObserver(show)\n```",
    ],
)
def test_an_ordinary_word_is_not_a_reference(text: str) -> None:
    assert ecc_references(text, NAMES, OURS) == []


def test_a_name_that_ecc_dropped_is_still_found() -> None:
    names = Names(agents=frozenset({"old-helper"}), skills=frozenset({"old-patterns"}))
    assert ecc_references("`old-patterns`, old-helper", names, OURS) == [
        "old-helper",
        "old-patterns",
    ]


def test_the_ordinary_names_are_names_of_ecc() -> None:
    every = NAMES.agents | NAMES.commands | NAMES.hooks | NAMES.skills
    assert (ORDINARY | CODE_WORDS) - every == set()


ALL_KINDS = ("agents", "commands", "hooks", "skills")


@pytest.mark.parametrize(
    ("form", "kinds"),
    [
        ("Use the {} {kind} now.", ALL_KINDS),
        ("The {kind} {} does it.", ALL_KINDS),
        ("Run /{} now.", ("agents", "commands", "skills")),
        ("See {kind}s/{}.", ALL_KINDS),
        ("See `{}`.", ALL_KINDS),
        ("See **{}**.", ALL_KINDS),
        ("See [{}](https://x.test).", ALL_KINDS),
        ("See ../{}.md.", ("agents", "skills")),
        ("Load ecc:{} now.", ALL_KINDS),
    ],
)
def test_every_name_of_ecc_is_found_in_each_form(form: str, kinds: tuple[str, ...]) -> None:
    """Each form alone. Left out: what is ours too, and the words that are also code."""
    marked = form.startswith("See ") and "{kind}" not in form and ".md" not in form
    excused = OURS.skills | (CODE_WORDS if marked else frozenset())
    lost = [
        (kind, name)
        for kind in kinds
        for name in getattr(NAMES, kind) - excused
        if name not in ecc_references(form.format(name, kind=kind[:-1]), NAMES, OURS)
    ]
    assert lost == []


# ── a reference to something of ours ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "fault"),
    [
        ("Ask the `react-expert` agent.", "agent react-expert"),
        ("Ask the agent `react-expert`.", "agent react-expert"),
        ("Codex sees it in the `style` gate.", "gate style"),
        ("Codex sees it in the `plan` and `style` gates.", "gate style"),
        ("The Codex security gate sees it.", "gate security"),
        ("See the `go-style` skill.", "skill go-style"),
        ("See the skills `py-style` and `go-style`.", "skill go-style"),
        ("See the **`go-style`** skill.", "skill go-style"),
        ("Ask the react-expert agent.", "agent react-expert"),
        ("Agent: react-expert", "agent react-expert"),
        ("Use the go-style skill.", "skill go-style"),
        ("Run `make vet`.", "target vet"),
        ("Run `make lint && make vet`.", "target vet"),
        ("Run `cd x; make -C src vet`.", "target vet"),
        ("Run `make -j vet`.", "target vet"),
        ("Run `make --directory src vet`.", "target vet"),
        ("```sh\nCI=1 make test vet # both\n```", "target vet"),
        ("Run `make lint vet`.", "target vet"),
        ("```sh\n$ make vet\n```", "target vet"),
        ("See skills/go-style/SKILL.md.", "path skills/go-style/SKILL.md"),
        ("See `.claude/agents/react-expert.md`.", "path .claude/agents/react-expert.md"),
        ("See packs/vue.", "path packs/vue"),
        ("See ./.claude/skills/go-style/SKILL.md.", "path .claude/skills/go-style/SKILL.md"),
        ("See [it](./packs/vue/SKILL.md).", "path packs/vue/SKILL.md"),
        ("See [it](../packs/vue/SKILL.md).", "path packs/vue/SKILL.md"),
        ("See [it](../../skills/go-style/SKILL.md).", "path skills/go-style/SKILL.md"),
        ("See [it](../go-style/SKILL.md).", "path ../go-style/SKILL.md"),
        ("See [it](../github/SKILL.md).", "path ../github/SKILL.md"),  # a group of skills
        ("See [it](../commit/SKILL.md).", "path ../commit/SKILL.md"),  # inside that group
        ("See packs/py-style/SKILL.md.", "path packs/py-style/SKILL.md"),
        ("See .claude/skills/py-style/gone.md.", "path .claude/skills/py-style/gone.md"),
        ('Agent(subagent_type="react-expert")', "agent react-expert"),
    ],
)
def test_a_reference_to_what_the_harness_lacks_is_found(text: str, fault: str) -> None:
    assert unknown_references(text, OURS) == [fault]


@pytest.mark.parametrize(
    "text",
    [
        SKILL,
        "The `implementer` agent, the `documenter` agent and the `plan`, `code` gates.",
        "Run `make check`, `make lint type` or `make test ARGS=-x`.",
        "See ./.claude/skills/py-style/SKILL.md.",
        "See [it](../../skills/py-style/SKILL.md) and [it](../py-style/SKILL.md).",
        "Run `make --directory src --jobs 4 test`.",
        "Run `make -C src -j 4 test ARGS='-k x'` or `make <target>`.",
        "A third-party skill, a multi-agent system and the user-agent are fine.",
        "See `.claude/skills/py-style/SKILL.md` and agents/leader.md.",
        "```go\nm := make(map[string]int)\nmake([]int, 3)\n```",
        "Put hooks in src/hooks/useAuth.ts, and make sure that it has tests.",
        "Set the `target` to `ES2022`.",
        "Send a `User-Agent` header. A user agent `curl/8` is fine.",
        "src/agents/runner.py is yours.",
    ],
)
def test_what_exists_or_is_of_the_project_is_right(text: str) -> None:
    assert unknown_references(text, OURS) == []


# ── the format of a pack ─────────────────────────────────────────────────────


def test_a_right_pack_has_no_faults(tmp_path: Path) -> None:
    _pack(tmp_path)
    _index(tmp_path, len(SKILL))
    assert pack_faults(tmp_path / "react", OURS) == []
    assert packs_faults(tmp_path, OURS) == []


@pytest.mark.parametrize("name", ["react-reviewer", "/react-review", "`react-testing`"])
def test_a_pack_that_keeps_a_reference_is_rejected(tmp_path: Path, name: str) -> None:
    (fault,) = pack_faults(_pack(tmp_path, f"{SKILL}\nThen use {name}.\n"), OURS)
    assert "ECC" in fault and name.strip("/`") in fault


def test_the_provenance_may_name_what_it_replaced(tmp_path: Path) -> None:
    assert "react-reviewer" in PROVENANCE
    assert pack_faults(_pack(tmp_path), OURS) == []


def test_a_pack_that_cites_an_agent_that_does_not_exist_is_rejected(tmp_path: Path) -> None:
    (fault,) = pack_faults(_pack(tmp_path, f"{SKILL}\nAsk the `react-expert` agent.\n"), OURS)
    assert "agent react-expert" in fault


@pytest.mark.parametrize(("extra", "faults"), [(0, 0), (1, 1)])
def test_the_limit_is_of_bytes_not_letters(tmp_path: Path, extra: int, faults: int) -> None:
    left = _standards.MAX_PACK_BYTES - len(SKILL)
    text = SKILL + "é" * (left // 2) + "x" * (left % 2 + extra)
    found = pack_faults(_pack(tmp_path, text), OURS)
    assert len(found) == faults and all("bytes" in fault for fault in found)


@pytest.mark.parametrize(
    ("old", "new", "fault"),
    [
        ("name: react", "name: vue", "name"),
        ("name: react\n", "", "name"),
        ("description: Components, hooks and state in React.\n", "", "description"),
        ("Components,", "'Components,", "description"),
        ("Components,", "Components: a,", "description"),
        ("Components, hooks and state in React.", "null", "description"),
        ("Components, hooks and state in React.", "True", "description"),
        ("---\n\n# React", "tools: Bash\n---\n\n# React", "tools"),
        ("---\n\n# React", "hooks:\n  Stop: x\n---\n\n# React", "hooks"),
        ("---\nname", "name", "front matter"),
        ("name: react", "name:react", "name"),
        ("description: C", "description:C", "description"),
        ("name: react", "name: vue\nname: react", "name"),
        ("# React", "# Re\u200bact", "hidden"),
        ("# React", "# Re\u202eact", "hidden"),
        ("# React", "!`date`", "runs a command"),
        ("# React", "```!\ndate\n```", "runs a command"),
    ],
)
def test_a_wrong_skill_is_rejected(tmp_path: Path, old: str, new: str, fault: str) -> None:
    assert old in SKILL
    found = pack_faults(_pack(tmp_path, SKILL.replace(old, new, 1)), OURS)
    assert any(fault in line for line in found)


@pytest.mark.parametrize(
    ("old", "new", "fault"),
    [
        ("affaan-m/ECC", "someone/else", "repo"),
        ("d2ea884e", "main", "commit"),
        ('"MIT"', '"CC-BY-SA-4.0"', "license"),
        ('["skills/react-patterns", "agents/react-build-resolver"]', "[]", "sources"),
        ("skills/react-patterns", "skills/no-such-thing", "sources"),
        ("skills/react-patterns", "../react-patterns", "sources"),
        ("skills/react-patterns", "skills/osint-investigation", "sources"),  # not MIT
        ("APPROVED", "CHANGES_REQUESTED", "verdict"),
        ("2027-01-02", '"today"', "date"),
        ("{sha}", "0" * 64, "sha256"),
        ('before = "/react-review"', 'before = ""', "changes"),
        ('after = ""', "", "changes"),
        ('license = "MIT"', 'license = "MIT"\nextra = 1', "extra"),
        ('license = "MIT"', "license = ", "PROVENANCE.toml"),
        ("[review]", "[reviewed]", "review"),
    ],
)
def test_a_wrong_provenance_is_rejected(tmp_path: Path, old: str, new: str, fault: str) -> None:
    assert old in PROVENANCE
    found = pack_faults(_pack(tmp_path, provenance=PROVENANCE.replace(old, new, 1)), OURS)
    assert found and any(fault in line for line in found)


def test_a_pack_without_text_is_rejected(tmp_path: Path) -> None:
    (fault,) = pack_faults(_pack(tmp_path, SKILL.partition("# React")[0]), OURS)
    assert "no text" in fault


def test_an_edit_after_the_review_is_rejected(tmp_path: Path) -> None:
    pack = _pack(tmp_path)
    (pack / "SKILL.md").write_text(f"{SKILL}\nOne more rule.\n")
    (fault,) = pack_faults(pack, OURS)
    assert "sha256" in fault


def test_a_pack_has_only_its_two_files(tmp_path: Path) -> None:
    pack = _pack(tmp_path)
    (pack / "PROVENANCE.toml").rename(tmp_path / "moved.toml")
    assert any("PROVENANCE.toml" in fault for fault in pack_faults(pack, OURS))
    (pack / "PROVENANCE.toml").symlink_to(tmp_path / "moved.toml")
    assert any("PROVENANCE.toml" in fault for fault in pack_faults(pack, OURS))
    (pack / "PROVENANCE.toml").unlink()
    (tmp_path / "moved.toml").rename(pack / "PROVENANCE.toml")
    (pack / "SKILL.md").chmod(0o755)
    assert any("SKILL.md" in fault for fault in pack_faults(pack, OURS))
    (pack / "SKILL.md").chmod(0o644)
    (pack / "run.sh").write_text("x")
    (pack / "assets").mkdir()
    found = pack_faults(pack, OURS)
    assert any("run.sh" in fault for fault in found) and any("assets" in fault for fault in found)


def test_a_pack_that_is_a_link_is_rejected(tmp_path: Path) -> None:
    _pack(tmp_path / "elsewhere")
    (tmp_path / "packs").mkdir()
    (tmp_path / "packs/react").symlink_to(tmp_path / "elsewhere/react")
    _index(tmp_path / "packs", len(SKILL))
    assert any("link" in fault for fault in packs_faults(tmp_path / "packs", OURS))


def test_the_index_and_the_folders_say_the_same(tmp_path: Path) -> None:
    _pack(tmp_path)
    (tmp_path / "index.toml").write_text("")
    assert any("index.toml" in fault for fault in packs_faults(tmp_path, OURS))
    _index(tmp_path, len(SKILL) + 1)
    assert any("size" in fault for fault in packs_faults(tmp_path, OURS))
    _index(tmp_path, len(SKILL), name="vue")
    assert len([f for f in packs_faults(tmp_path, OURS) if "vue" in f or "react" in f]) == 2
    _index(tmp_path, len(SKILL))
    (tmp_path / "notes.md").write_text("x")
    assert any("notes.md" in fault for fault in packs_faults(tmp_path, OURS))


def test_a_pack_may_cite_another_pack(tmp_path: Path) -> None:
    text = f"{SKILL}\nThe `vue` skill is for the others.\n"
    _pack(tmp_path, text)
    assert pack_faults(tmp_path / "react", OURS) != []
    _pack(tmp_path, SKILL.replace("name: react", "name: vue"), name="vue")
    _index(tmp_path, len(text))
    react = (tmp_path / "index.toml").read_text()
    _index(tmp_path, len(SKILL) - 2, name="vue")
    (tmp_path / "index.toml").write_text(react + (tmp_path / "index.toml").read_text())
    assert packs_faults(tmp_path, OURS) == []


# ── the checks of Codex ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "fault"),
    [
        ("As react-reviewer says.", "ECC"),
        ("Ask the `react-expert` agent.", "agent react-expert"),
        ("!`date`", "runs a command"),
        ("Re\u200bact", "hidden"),
    ],
)
def test_a_wrong_check_is_rejected(tmp_path: Path, text: str, fault: str) -> None:
    (tmp_path / "index.toml").write_text("")
    (tmp_path / "good.md").write_text("# Errors\n\nThe `code` gate reads this.\n")
    assert check_faults(tmp_path, OURS) == []
    (tmp_path / "bad.md").write_text(text)
    (found,) = check_faults(tmp_path, OURS)
    assert "bad.md" in found and fault in found


def test_a_check_in_a_folder_or_a_link_is_not_overlooked(tmp_path: Path) -> None:
    (tmp_path / "more").mkdir()
    (tmp_path / "more/bad.md").write_text("As react-reviewer says.")
    os.symlink("/nowhere", tmp_path / "gone.md")
    found = check_faults(tmp_path, OURS)
    assert any("more" in fault for fault in found) and any("gone.md" in fault for fault in found)

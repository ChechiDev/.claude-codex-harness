"""Shared harness Make targets (lib/harness.mk) and the one-time migration of
existing projects (install.sh --migrate): what is shared is reached through the
harness/ symlink, so a new harness target reaches every project with no edit."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
from conftest import AGENT_ENV, TOOLKIT, human_env

HARNESS_TARGETS = (
    "plan",
    "status",
    "status-area",
    "status-json",
    "status-issues",
    "check",
    "issue",
    "issue-start",
    "issue-new",
    "harness-link",
)
OWN_TARGETS = ("lint", "type", "test", "env-check")  # verify has no recipe of its own
TEMPLATES = ("templates", "templates-c")


def _old_template(template: str) -> str:
    """The template Makefile as installed before harness.mk existed."""
    return subprocess.run(
        ["git", "show", f"54ca858:{template}/Makefile"],
        cwd=TOOLKIT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout


def _project(tmp_path: Path, makefile: str, link: bool = True) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "Makefile").write_text(makefile)
    (root / "CLAUDE.md").write_text("# Project instructions for Claude\n\n## Project context\nx\n")
    (root / "AGENTS.md").write_text("# AGENTS.md — Navigation map for agents\n")
    if link:
        (root / "harness").symlink_to(TOOLKIT / "lib")
    return root


def _origins(root: Path) -> dict[str, str]:
    """Target -> the makefile that defines its recipe, from `make -pn` (GNU make)."""
    out = subprocess.run(
        ["make", "-pn", "-f", "Makefile", "__harness_none__"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    ).stdout
    found: dict[str, str] = {}
    current = None
    for line in out.splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+):", line)
        if m:
            current = m.group(1)
            continue
        src = re.match(r"^#\s+recipe to execute \(from '([^']+)', line \d+\):", line)
        if src and current:
            found[current] = src.group(1)
    return found


# The links install.sh creates: the migration only verifies them (M0a, #14).
LINKS = {
    ".claude/agents": "agents",
    ".claude/codex": "codex",
    ".claude/skills": "skills",
    ".claude/settings.json": "settings.json",
    "harness": "lib",
}


def _migrate(root: Path) -> subprocess.CompletedProcess[str]:
    for rel, target in LINKS.items():
        if not (root / rel).is_symlink():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).symlink_to(TOOLKIT / target)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HARNESS_")}
    env["CLAUDE_HOME"] = str(root.parent / "claude-home")
    return subprocess.run(
        ["bash", str(TOOLKIT / "install.sh"), str(root), "--migrate", "--apply", "--yes"],
        text=True,
        capture_output=True,
        check=False,
        env=env,
    )


# ── harness.mk and the templates ─────────────────────────────────────────────


@pytest.mark.parametrize("template", TEMPLATES)
def test_templates_take_the_harness_targets_from_harness_mk(tmp_path: Path, template: str) -> None:
    root = _project(tmp_path, (TOOLKIT / template / "Makefile").read_text())
    origins = _origins(root)
    for target in HARNESS_TARGETS:
        assert origins.get(target) == "harness/harness.mk", target
    for target in OWN_TARGETS:
        assert origins.get(target) == "Makefile", target


@pytest.mark.parametrize("template", TEMPLATES)
def test_the_default_goal_stays_the_projects(tmp_path: Path, template: str) -> None:
    root = _project(tmp_path, (TOOLKIT / template / "Makefile").read_text())
    out = subprocess.run(["make", "-pn"], cwd=root, text=True, capture_output=True).stdout
    assert ".DEFAULT_GOAL := lint" in out


def test_a_missing_harness_link_says_how_to_fix_it(tmp_path: Path) -> None:
    root = _project(tmp_path, (TOOLKIT / "templates/Makefile").read_text(), link=False)
    res = subprocess.run(["make", "status"], cwd=root, text=True, capture_output=True)
    assert res.returncode != 0
    assert "harness/ is not linked on this machine: run make harness-link" in res.stderr
    assert "HARNESS_HOME=<toolkit>" in res.stderr


@pytest.mark.parametrize("template", TEMPLATES)
def test_harness_link_without_a_toolkit_says_where_it_looked(tmp_path: Path, template: str) -> None:
    root = _project(tmp_path, (TOOLKIT / template / "Makefile").read_text(), link=False)
    res = subprocess.run(
        ["make", "harness-link", "HARNESS_HOME=/nonexistent/toolkit"],
        cwd=root,
        text=True,
        capture_output=True,
        env=human_env(),
    )
    assert res.returncode != 0
    assert "no harness toolkit at /nonexistent/toolkit" in res.stderr
    assert not os.path.lexists(root / "harness")


def _git_env(tmp_path: Path) -> dict[str, str]:
    cfg = tmp_path / "empty.gitconfig"
    cfg.touch()
    base = {k: v for k, v in human_env().items() if not k.startswith(("GIT_", "HARNESS_"))}
    ident = {
        f"GIT_{who}_{what}": val
        for who in ("AUTHOR", "COMMITTER")
        for what, val in (("NAME", "dev"), ("EMAIL", "dev@example.com"))
    }
    return {**base, **ident, "GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1"}


@pytest.mark.e2e
@pytest.mark.parametrize("template", TEMPLATES)
def test_make_harness_link_links_a_fresh_clone(tmp_path: Path, template: str) -> None:
    env = _git_env(tmp_path)
    origin = _project(tmp_path, (TOOLKIT / template / "Makefile").read_text(), link=False)
    (origin / "harness").symlink_to(".harness/toolkit/lib")
    (origin / ".gitignore").write_text(".harness/toolkit\n")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "root"]):
        subprocess.run(["git", *args], cwd=origin, env=env, check=True, capture_output=True)
    clone = tmp_path / "other-machine" / "proj"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], env=env, check=True)
    assert not (clone / "harness/harness.mk").exists()  # versioned, dangling here
    res = subprocess.run(
        ["make", "harness-link", f"HARNESS_HOME={TOOLKIT}"],
        cwd=clone,
        text=True,
        capture_output=True,
        env=env,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert (clone / "harness/harness.mk").is_file()
    assert (clone / ".claude/settings.json").resolve() == (TOOLKIT / "settings.json").resolve()
    status = subprocess.run(
        ["git", "status", "--porcelain", "-uall"],
        cwd=clone,
        env=env,
        text=True,
        capture_output=True,
    )
    assert status.stdout == ""
    dry = subprocess.run(["make", "-n", "harness-link"], cwd=clone, text=True, capture_output=True)
    assert f"{TOOLKIT}/install.sh" in dry.stdout  # linked: harness.mk relinks to its toolkit


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("var", AGENT_ENV)
def test_make_harness_link_is_the_humans(
    tmp_path: Path, template: str, linked: bool, var: str
) -> None:
    root = _project(tmp_path, (TOOLKIT / template / "Makefile").read_text(), link=linked)
    env = {**human_env(), var: "1"}
    res = subprocess.run(
        ["make", "harness-link", "HARNESS_HOME=/tmp/some-copy"],
        cwd=root,
        text=True,
        capture_output=True,
        env=env,
    )
    assert res.returncode != 0
    assert "refused inside an agent session" in res.stderr
    assert not os.path.lexists(root / ".harness")


def test_issue_targets_call_the_issue_script(tmp_path: Path) -> None:
    root = _project(tmp_path, (TOOLKIT / "templates/Makefile").read_text())

    def dry(*args: str) -> str:
        res = subprocess.run(["make", "-n", *args], cwd=root, text=True, capture_output=True)
        return res.stdout + res.stderr

    assert "harness/issue.sh queue '14' 'now'" in dry("issue", "N=14", "PRIORITY=now")
    assert "harness/issue.sh queue '14' 'next'" in dry("issue", "N=14")
    assert "harness/issue.sh start '14'" in dry("issue-start", "N=14")
    assert "harness/issue.sh new" in dry("issue-new")
    assert "N=<issue number> is required" in dry("issue")


# ── command-line variables never run as Make or shell code (issue #135) ──────

# Each one creates `hacked` if Make or the shell runs it.
INJECTIONS = (
    "$(shell touch hacked)",
    "${shell touch hacked}",
    "$$(touch hacked)",
    "$(touch hacked)",
    "`touch hacked`",
    "14; touch hacked",
    "14 && touch hacked",
    "14\ntouch hacked",
    "14' ; touch hacked ; '",
    '14" ; touch hacked ; "',
)
BAD_NUMBERS = ("14 15", " 14", "14 ", "14\n", " ", "-14", "+14", "1.4", "0x1", "#14", "14a", "%")
UNICODE_DIGITS = ("\u00b2", "\uff11\uff14", "\u0661")  # str.isdigit() takes them
BAD_PRIORITIES = (
    "high",
    "NOW",
    "now next",
    "nownow",
    "now ",
    " now",
    "x xnowx",
    "nowx ",
    "nextx ",
    "x now",
    "no",
    "nowbacklog",
    "n%",
    "%",
    " ",
)


def _issue_project(tmp_path: Path) -> Path:
    """A project whose issue.sh only records its arguments, one per line."""
    root = tmp_path / "proj"
    (root / "harness").mkdir(parents=True)
    (root / "Makefile").write_text("verify:\n\t@true\ninclude harness/harness.mk\n")
    (root / "harness/harness.mk").symlink_to(TOOLKIT / "lib/harness.mk")
    script = root / "harness/issue.sh"
    script.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > called\n")
    script.chmod(0o755)
    return root


def _make_in(
    root: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    names = ("N", "PRIORITY", "HARNESS_HOME", "MAKEFLAGS", "MAKELEVEL")
    base = {k: v for k, v in human_env().items() if k not in names}
    return subprocess.run(
        ["make", *args], cwd=root, text=True, capture_output=True, env={**base, **(env or {})}
    )


def _refused(root: Path, res: subprocess.CompletedProcess[str], text: str) -> None:
    assert not (root / "hacked").exists(), res.stdout + res.stderr
    assert not (root / "called").exists(), (root / "called").read_text()
    assert res.returncode == 2 and text in res.stderr, res.stdout + res.stderr


@pytest.mark.parametrize("target", ["issue", "issue-start"])
@pytest.mark.parametrize("value", [*INJECTIONS, *BAD_NUMBERS, *UNICODE_DIGITS])
def test_issue_targets_refuse_a_number_that_is_not_digits(
    tmp_path: Path, value: str, target: str
) -> None:
    root = _issue_project(tmp_path)
    _refused(root, _make_in(root, target, env={"N": value}), f"make {target}: N must be")
    if not value.startswith(" "):  # make drops the blanks after the `=` of its command line
        _refused(root, _make_in(root, target, f"N={value}"), f"make {target}: N must be")


@pytest.mark.parametrize("target", ["issue", "issue-start"])
@pytest.mark.parametrize("args", [(), ("N=",)])
def test_issue_targets_need_a_number(tmp_path: Path, target: str, args: tuple[str, ...]) -> None:
    root = _issue_project(tmp_path)
    _refused(root, _make_in(root, target, *args), f"make {target}: N=<issue number> is required")


NO_NUMBER = ((), ("N=",), ("PRIORITY=now",), ("PRIORITY=",))


@pytest.mark.parametrize("target", ["issue", "issue-start"])
@pytest.mark.parametrize("args", NO_NUMBER)
def test_a_dry_run_without_a_number_shows_the_check(
    tmp_path: Path, target: str, args: tuple[str, ...]
) -> None:
    """Regression of #198: installed projects have sealed tests that need this dry run."""
    root = _issue_project(tmp_path)
    for env in ({}, {"N": ""}):
        res = _make_in(root, "-n", target, *args, env=env)
        assert res.returncode == 0, res.stdout + res.stderr
        assert res.stderr == ""
        check, call = res.stdout.splitlines()
        message = f"make {target}: N=<issue number> is required"
        assert check == f'[ -n "" ] || {{ echo "{message}" >&2; exit 2; }}'
        assert call.startswith(f"harness/issue.sh {'queue' if target == 'issue' else 'start'} ")
        assert not (root / "called").exists()


@pytest.mark.parametrize("target", ["issue", "issue-start"])
@pytest.mark.parametrize("args", NO_NUMBER)
def test_a_real_run_without_a_number_fails_in_the_shell(
    tmp_path: Path, target: str, args: tuple[str, ...]
) -> None:
    root = _issue_project(tmp_path)
    for env in ({}, {"N": ""}):
        res = _make_in(root, target, *args, env=env)
        _refused(root, res, f"make {target}: N=<issue number> is required\n")
        assert res.stdout == ""
        said, stopped = res.stderr.splitlines()
        assert said == f"make {target}: N=<issue number> is required"
        assert stopped.startswith("make: *** [") and stopped.endswith(f": {target}] Error 2")


@pytest.mark.parametrize("target", ["issue", "issue-start"])
@pytest.mark.parametrize("value", [*INJECTIONS, *BAD_NUMBERS, *UNICODE_DIGITS])
def test_a_dry_run_refuses_a_bad_number_too(tmp_path: Path, value: str, target: str) -> None:
    """`make -n` still runs a $(shell ...) that it expands."""
    root = _issue_project(tmp_path)
    res = _make_in(root, "-n", target, env={"N": value})
    _refused(root, res, f"make {target}: N must be")
    if not value.startswith(" "):
        _refused(root, _make_in(root, "-n", target, f"N={value}"), f"make {target}: N must be")


@pytest.mark.parametrize("dry", [(), ("-n",)])
@pytest.mark.parametrize("number", [(), ("N=14",)])
@pytest.mark.parametrize("value", [*INJECTIONS, "high"])
def test_a_bad_priority_stops_make_with_or_without_a_number(
    tmp_path: Path, value: str, number: tuple[str, ...], dry: tuple[str, ...]
) -> None:
    root = _issue_project(tmp_path)
    res = _make_in(root, *dry, "issue", *number, f"PRIORITY={value}")
    _refused(root, res, "make issue: PRIORITY must be now|next|backlog")
    assert res.stdout == ""


@pytest.mark.parametrize("value", [*INJECTIONS, *BAD_PRIORITIES])
def test_issue_refuses_an_unknown_priority(tmp_path: Path, value: str) -> None:
    root = _issue_project(tmp_path)
    res = _make_in(root, "issue", "N=14", env={"PRIORITY": value})
    _refused(root, res, "make issue: PRIORITY must be now|next|backlog")
    if not value.startswith(" "):
        res = _make_in(root, "issue", "N=14", f"PRIORITY={value}")
        _refused(root, res, "make issue: PRIORITY must be now|next|backlog")


@pytest.mark.parametrize("target", ["issue-start", "issue-new"])
def test_an_unused_variable_of_the_lane_is_not_expanded(tmp_path: Path, target: str) -> None:
    """make expands the variables of its command line to export them to a recipe."""
    root = _issue_project(tmp_path)
    number = "$(shell touch hacked)" if target == "issue-new" else "14"
    res = _make_in(root, target, f"N={number}", "PRIORITY=$(shell touch hacked)")
    assert res.returncode == 0, res.stderr
    assert (root / "called").exists() and not (root / "hacked").exists()


@pytest.mark.parametrize(
    ("args", "called"),
    [
        (("issue", "N=14"), ["queue", "14", "next"]),
        (("issue", "N=14", "PRIORITY="), ["queue", "14", "next"]),
        (("issue", "N=14", "PRIORITY=now"), ["queue", "14", "now"]),
        (("issue", "N=14", "PRIORITY=next"), ["queue", "14", "next"]),
        (("issue", "N=1234567890", "PRIORITY=backlog"), ["queue", "1234567890", "backlog"]),
        (("issue-start", "N=14"), ["start", "14"]),
        (("issue-new",), ["new"]),
    ],
)
def test_issue_targets_pass_valid_values(
    tmp_path: Path, args: tuple[str, ...], called: list[str]
) -> None:
    root = _issue_project(tmp_path)
    res = _make_in(root, *args)
    assert res.returncode == 0, res.stderr
    assert (root / "called").read_text().splitlines() == called


@pytest.mark.parametrize("line", ["export", ".EXPORT_ALL_VARIABLES:"])
def test_a_project_that_exports_every_variable_still_works(tmp_path: Path, line: str) -> None:
    """make expands what it exports: the checks of N must not run for other targets."""
    root = _issue_project(tmp_path)
    (root / "Makefile").write_text(line + "\n" + (root / "Makefile").read_text())
    res = _make_in(root, "verify")
    assert res.returncode == 0, res.stderr
    assert _make_in(root, "issue", "N=14").returncode == 0
    assert (root / "called").read_text().splitlines() == ["queue", "14", "next"]


def test_a_value_the_project_makefile_computes_stays_as_it_was(tmp_path: Path) -> None:
    root = _issue_project(tmp_path)
    own = (
        "WAIT = 30\nHARNESS_CHECK_LOCK_TIMEOUT = $(WAIT)\n"
        "N = $(error this project needs N)\nPRIORITY = $(if $(filter issue,$@),now,next)\n"
    )
    (root / "Makefile").write_text(own + (root / "Makefile").read_text())
    res = _make_in(root, "verify")  # nothing of the issue targets is expanded here
    assert res.returncode == 0, res.stderr
    assert _make_in(root, "issue", "N=14").returncode == 0
    assert (root / "called").read_text().splitlines() == ["queue", "14", "now"]
    database = _make_in(root, "-pn", "__harness_none__").stdout
    assert "\nHARNESS_CHECK_LOCK_TIMEOUT = $(WAIT)\n" in database


def test_a_project_priority_may_use_any_variable_name(tmp_path: Path) -> None:
    root = _issue_project(tmp_path)
    own = "p = backlog\nPRIORITY = $(p)\n"
    (root / "Makefile").write_text(own + (root / "Makefile").read_text())
    assert _make_in(root, "issue", "N=14").returncode == 0
    assert (root / "called").read_text().splitlines() == ["queue", "14", "backlog"]


def test_a_project_value_that_uses_a_typed_one_does_not_run_it(tmp_path: Path) -> None:
    root = _issue_project(tmp_path)
    own = "N = $(if $(filter now,$(PRIORITY)),14,15)\n"
    (root / "Makefile").write_text(own + (root / "Makefile").read_text())
    res = _make_in(root, "issue", "PRIORITY=$(shell touch hacked)now")
    _refused(root, res, "make issue: PRIORITY must be now|next|backlog")


@pytest.mark.parametrize("source", ["command line", "environment"])
@pytest.mark.parametrize("value", INJECTIONS)
def test_harness_link_takes_the_toolkit_path_literally(
    tmp_path: Path, value: str, source: str
) -> None:
    root = _issue_project(tmp_path)
    if source == "command line":
        res = _make_in(root, "harness-link", f"HARNESS_HOME={value}")
    else:
        res = _make_in(root, "harness-link", env={"HARNESS_HOME": value})
    assert res.returncode == 2, res.stdout + res.stderr
    assert not (root / "hacked").exists(), res.stdout + res.stderr
    said = "a value has a newline" if "\n" in value else f"no harness toolkit at {value}:"
    assert said in res.stderr


def test_harness_link_runs_a_toolkit_with_quotes_in_its_path(tmp_path: Path) -> None:
    root = _issue_project(tmp_path)
    toolkit = tmp_path / "it's a $HOME `x`"
    toolkit.mkdir()
    (toolkit / "install.sh").write_text('printf \'%s\\n\' "$@" > "$1/called"\n')
    res = _make_in(root, "harness-link", f"HARNESS_HOME={toolkit}")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (root / "called").read_text().splitlines() == [str(root), "--link"]


@pytest.mark.parametrize("template", TEMPLATES)
def test_claude_md_template_imports_the_shared_workflow(template: str) -> None:
    text = (TOOLKIT / template / "CLAUDE.md").read_text()
    assert "\n@.harness/WORKFLOW.md\n" in text
    assert "## Project context" in text
    assert "Hard harness rules" not in text  # now shared, in WORKFLOW.md


def test_workflow_describes_the_issues_lane() -> None:
    text = (TOOLKIT / "lib/WORKFLOW.md").read_text()
    for needle in (
        "Hard harness rules",
        "Startup protocol",
        "Issues lane",
        "make issue N=",
        "make issue-start N=",
        "ISS-<n>.<k>",
        "review_with_codex.sh issue",
    ):
        assert needle in text, needle


@pytest.mark.parametrize("template", TEMPLATES)
def test_agents_md_points_to_the_shared_workflow(template: str) -> None:
    assert "harness/WORKFLOW.md" in (TOOLKIT / template / "AGENTS.md").read_text()


# ── install.sh --migrate (existing projects, once) ───────────────────────────


@pytest.mark.e2e
@pytest.mark.parametrize("template", TEMPLATES)
def test_migrate_moves_an_untouched_project_to_harness_mk(tmp_path: Path, template: str) -> None:
    root = _project(tmp_path, _old_template(template))
    res = _migrate(root)
    assert res.returncode == 0, res.stdout + res.stderr
    text = (root / "Makefile").read_text()
    assert "include harness/harness.mk" in text
    assert not re.search(r"^(plan|status|check):", text, re.MULTILINE)
    origins = _origins(root)
    assert all(origins.get(t) == "harness/harness.mk" for t in HARNESS_TARGETS)
    assert (root / "CLAUDE.md").read_text().startswith("@.harness/WORKFLOW.md\n")
    assert "harness/WORKFLOW.md" in (root / "AGENTS.md").read_text()


@pytest.mark.e2e
def test_migrate_is_idempotent(tmp_path: Path) -> None:
    root = _project(tmp_path, _old_template("templates"))
    assert _migrate(root).returncode == 0
    before = {p: (root / p).read_text() for p in ("Makefile", "CLAUDE.md", "AGENTS.md")}
    res = _migrate(root)
    assert res.returncode == 0, res.stdout + res.stderr
    assert {p: (root / p).read_text() for p in before} == before
    assert "already migrated" in res.stdout + res.stderr


@pytest.mark.e2e
def test_migrate_stops_on_a_customised_harness_target(tmp_path: Path) -> None:
    custom = _old_template("templates").replace(
        "\t./harness/check.sh || rc=1; \\", "\t./harness/check.sh || rc=1; ./extra.sh; \\"
    )
    root = _project(tmp_path, custom)
    res = _migrate(root)
    assert res.returncode == 1
    assert "check: customised in Makefile" in res.stdout + res.stderr
    assert (root / "Makefile").read_text() == custom  # nothing changed
    assert not (root / "CLAUDE.md").read_text().startswith("@harness")


@pytest.mark.e2e
def test_migrate_keeps_project_targets_and_variables(tmp_path: Path) -> None:
    extra = "\n# project target\ndocker:\n\tdocker compose up\n"
    root = _project(tmp_path, _old_template("templates") + extra)
    assert _migrate(root).returncode == 0
    text = (root / "Makefile").read_text()
    assert "docker:\n\tdocker compose up" in text
    assert "STATUS := ./harness/status.sh" in text
    assert _origins(root).get("docker") == "Makefile"


@pytest.mark.parametrize("template", TEMPLATES)
def test_new_projects_ship_the_issues_lane_on(template: str) -> None:
    readme = TOOLKIT / template / "docs/plan/issues/README.md"
    assert "Issues lane" in readme.read_text()


@pytest.mark.e2e
def test_migrate_turns_the_issues_lane_on(tmp_path: Path) -> None:
    root = _project(tmp_path, _old_template("templates"))
    assert _migrate(root).returncode == 0
    assert (root / "docs/plan/issues/README.md").is_file()


# ── CI: harness/ is per machine, a checkout elsewhere has it dangling ────────

OLD_GUARD = (
    "\n# Harness targets, shared by every project (keep this block last).\n"
    "ifeq ($(wildcard harness/harness.mk),)\n"
    "$(error harness/ is missing on this machine: run install.sh <project> first)\n"
    "endif\n"
    "include harness/harness.mk\n"
)


@pytest.mark.e2e
@pytest.mark.parametrize("template", TEMPLATES)
def test_project_targets_work_without_the_harness_link(tmp_path: Path, template: str) -> None:
    root = _project(tmp_path, (TOOLKIT / template / "Makefile").read_text(), link=False)
    (root / "harness").symlink_to("/nonexistent/lib")  # as in a CI checkout
    res = subprocess.run(["make", "-n", "verify"], cwd=root, text=True, capture_output=True)
    assert "harness/ is not linked" not in res.stdout + res.stderr
    assert "uv run" in res.stdout or "cc " in res.stdout or res.returncode == 0
    res = subprocess.run(["make", "check"], cwd=root, text=True, capture_output=True)
    assert res.returncode != 0
    assert "harness/ is not linked on this machine: run make harness-link" in res.stderr


@pytest.mark.e2e
def test_migrate_replaces_the_first_guard_block(tmp_path: Path) -> None:
    first = _old_template("templates")
    for target in ("plan", "status", "check"):  # drop the copied targets, as --migrate did
        first = re.sub(rf"(# [^\n]*\n)*{target}:\n(\t[^\n]*\n)+\n?", "", first)
    root = _project(tmp_path, first + OLD_GUARD)
    res = _migrate(root)
    assert res.returncode == 0, res.stdout + res.stderr
    text = (root / "Makefile").read_text()
    assert "$(error" not in text
    assert text.count("harness/harness.mk") >= 2
    assert _migrate(root).returncode == 0  # idempotent
    assert (root / "Makefile").read_text() == text


@pytest.mark.e2e
def test_the_fallback_still_fails_when_a_file_has_a_target_name(tmp_path: Path) -> None:
    root = _project(tmp_path, (TOOLKIT / "templates/Makefile").read_text(), link=False)
    (root / "harness").symlink_to("/nonexistent/lib")
    (root / "check").write_text("not a target\n")
    res = subprocess.run(["make", "check"], cwd=root, text=True, capture_output=True)
    assert res.returncode != 0
    assert "harness/ is not linked on this machine" in res.stderr


@pytest.mark.e2e
@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("version", ["2", "3"])
def test_migrate_upgrades_an_earlier_guard(tmp_path: Path, template: str, version: str) -> None:
    current = (TOOLKIT / template / "Makefile").read_text()
    earlier = (TOOLKIT / template / "_bases/makefile-guard" / version).read_text()
    v4 = (TOOLKIT / template / "_bases/makefile-guard/4").read_text()
    assert v4 in current
    root = _project(tmp_path, current.replace(v4, earlier))
    res = _migrate(root)
    assert res.returncode == 0, res.stdout + res.stderr
    assert (root / "Makefile").read_text() == current
    assert _migrate(root).returncode == 0  # idempotent
    assert (root / "Makefile").read_text() == current

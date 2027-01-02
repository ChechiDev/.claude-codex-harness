#!/usr/bin/env python3
"""Harness guard decisions: PreToolUse hooks + the check.sh integrity backstop.
The Bash hook enters by _bash_guard.py, which calls guard_bash.

Usage: python3 _guard.py <command> [args]
Commands:
  write        PreToolUse (Edit|Write|MultiEdit|NotebookEdit); hook JSON on stdin
  integrity    backstop for check.sh: src/ scope vs plan + sealed acceptance tests
               + sealed (approved) roadmap and phase breakdowns
  seal <id>         record progress/acceptance_<id>.sha256 (needs PLAN_APPROVED) and
                    re-seal its spec in the phase seal
  seal roadmap      record progress/plan_roadmap.sha256 (needs ROADMAP_APPROVED)
  seal stack        record progress/stack.sha256 (needs STACK_APPROVED, issue #115)
  seal releases     record progress/releases.sha256 (needs RELEASES_APPROVED; releases)
  seal task <N.M>   record progress/plan_task_N.M.sha256 (needs TASK_APPROVED) and
                    freeze its `migrates:` lists (progress/task_migrations_N.M.json)
  seal phase <NN>   record progress/plan_phase_<NN>.sha256 (needs PHASE_APPROVED)
  seal issue <ISS-n>  record progress/plan_issue_<ISS-n>.sha256 (needs ISSUE_APPROVED)
  seal draft        record progress/issue_draft.sha256 (needs DRAFT_APPROVED)
  fingerprint  print a hash of the git working-tree state, the files that drive the
               check (ignored or not) and the toolkit: the green-record key
  setup-pending  exit 1 if the setup branch (harness.toml [git] setup_branch) has
                 changes main does not contain yet (squash merges count as merged)
  commit-message <file> <N.M.K>  exit 1 unless <file> is a close-commit message for
                 subtask <N.M.K>: subject ending in [N.M.K], no agent attribution

Guards exit 0 to allow and 2 to block (reason on stderr). The Bash guard is a
best-effort shell parser: it cannot see every way a program may write a file,
which is why `integrity` (run by `make check` and the Stop hook) re-verifies the
outcome from disk and git, independently of how the write happened.
"""

from __future__ import annotations

import fnmatch
import glob
import hashlib
import importlib.util
import json
import marshal
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.parse
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from functools import cache, partial
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _changelog
import _config
import _harness
import _migrate
import _parallel
import _parallel_guard
import _parallel_ledger
import _plan_seal
import _pywrites
import _read_rules
import _releases
import _seal_required
import _shell
import _skill_links
import _stack
import _supersede
import _upgrade
import _verdict
import sync_plan
from _attribution import RE_ATTRIBUTION
from _status import say

BLOCK = 2
ROOT = Path(os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()))
# Project config (human-owned): [scope] src_dirs lists the production-code dirs,
# relative to the project root. Without it, any src/ or include/ segment counts.
CONFIG_FILE = _config.CONFIG_FILE
ConfigError = _config.ConfigError
DEFAULT_SRC_DIRS = ("src", "include")
# Roots besides the source dirs whose deletion destroys protected state.
STATE_ROOTS = ("tests/acceptance", "progress", ".harness")
# The plan (decision 2026-12-12, with issue #134): a destructive operation on it, or on
# an ancestor, is refused, except `rm` / `mv` / `git rm` of an obsolete spec (see
# _prunable_spec). Plain writes stay open: the leader and claude-planner write it.
PLAN_DIR = "docs/plan"
# The changelog (docs/design/releases.md) is protected only in an activated project
# (review rel1rev #2): before that, a started project keeps its own CHANGELOG.md and
# changelog.d/ (towncrier, …) as they were. See changelog_protected().
CHANGELOG_ROOTS = ("changelog.d",)
RE_CHANGELOG = re.compile(r"^(CHANGELOG\.md|changelog\.d(/.*)?)$")
RE_MENTIONS_CHANGELOG = r"CHANGELOG\.md|changelog\.d\b"
CHANGELOG_TEMPLATES = ("CHANGELOG.md", "changelog.d", "changelog.d/**")
SKIP_DIRS = {"node_modules", "site-packages"}
# Gate verdicts (roadmap, phase, plan, code), their history, the task PR
# narrative and every seal under progress/.
RE_CODEX_OWNED = re.compile(
    r"^(progress/(plan_review|review|phase_review|issue_review|task_review|task_close"
    r"|phase_close)_[^/]+\.md"
    # Legacy record of a phase broken down whole (issue #62), sealed in its phase seal.
    r"|progress/task_flow_legacy_[^/]+\.json"
    r"|progress/(roadmap_review|issue_draft_review|legacy_inventory_review"
    r"|oracle_contract_review|config_contract_review|stack_review|releases_review)\.md"
    # Sealed I4 baseline (issue #65): written only by the human-run _oracle.py.
    r"|progress/(oracle|contract)_baseline\.json"
    # Sealed legacy inventory (M0b): written only by the human-run legacy_inventory.sh.
    r"|progress/legacy_inventory\.json"
    # Directories of Codex-owned records: the directory itself and everything in it, so
    # an operation on the whole directory is refused like one on its files (issue #162).
    r"|progress/review_history(?:/.*)?|progress/pr_[^/]+\.md"
    r"|progress/(?:issue|task)_migrations_[^/]+\.json|progress/oracle_migrations(?:/.*)?"
    # The GitHub Project mirror's map: only project-sync writes it (the close commits it).
    r"|progress/project_items(?:/[^/]+\.json)?"
    r"|progress/[^/]+\.sha256|progress/close_[^/]+\.msg|\.git/harness-[^/]+(/.*)?"
    # The project's .git entry itself (a file in a linked worktree): it says where the
    # git dir, and so every .git/harness-* record, lives (issue #130).
    r"|\.git"
    # Migration record and backups (M0a): written only by the human-run migrator.
    r"|\.harness(/.*)?)$"
)

# Harness-owned entries (I3a): the links install.sh creates, the anchor every link goes
# through (repointing it redirects them all) and the local settings, matched lexically
# (links NOT followed). A fixed list, whatever harness.toml chooses: .claude/skills covers
# the links of a project with one per skill. The notices of its packs go by their name
# (NOTICES, _skill_links.is_notice).
HARNESS_ENTRIES = (*_upgrade.LINKS, _upgrade.ANCHOR, _read_rules.LOCAL)
NOTICES = f"{_skill_links.RULES}/{_skill_links.NOTICE_PREFIX}"  # + <pack>.md
HARNESS_GLOBAL = ("skills", "CLAUDE.md")  # machine-level links under $CLAUDE_HOME
TOOLKIT = _upgrade.TOOLKIT  # the checkout that supplies the running guard
# Codex-owned git-path entries, outside the root in a linked worktree: the verdict slots,
# the supersede tickets and the re-plan snapshots (issue #130).
VERDICT_SLOTS = (
    "harness-verdict-slot",
    "harness-verdict-partial",
    "harness-supersede-ticket",
    "harness-replan",
    # The green record and the output of its run (run_check.sh --record).
    "harness-check.ok",
    "harness-check.log",
    # The record of a partial check (run_check.sh --subset), never valid as the green one.
    "harness-check-partial.log",
    # What Codex proposes for [checks] and [standards] (_checks_propose.py).
    "harness-checks",
)

MSG_HARNESS = (
    "BLOCKED: '{target}' is harness-owned (toolkit links, hook settings or the toolkit files "
    "behind them). Claude never changes it: ask the human; changes go through the toolkit "
    "repository."
)
MSG_ACCEPTANCE = (
    "BLOCKED: tests/acceptance/ is the independent oracle written by Codex and is READ-ONLY "
    "for Claude. If you think an acceptance test is wrong, stop and report it as a blocker in "
    "progress/current.md — do not edit it."
)
MSG_CODEX_OWNED = (
    "BLOCKED: '{rel}' is owned by Codex (gate verdicts, acceptance seals) or by the harness. "
    "Claude never writes it; run the corresponding ./harness/review_with_codex.sh gate instead."
)
MSG_CONFIG = (
    f"BLOCKED: {CONFIG_FILE} is the human-owned harness config (which dirs hold production "
    "code). Claude never edits it: ask the human to change it."
)
MSG_NO_LEAF = (
    "BLOCKED: there is no in_progress feature in feature_list.json. The leader must pick and "
    "plan a feature before implementing."
)
MSG_NO_PLAN = (
    "BLOCKED: feature {id} has no plan approved by Codex ({review} = PLAN_APPROVED). The leader "
    "must pass the plan gate before the implementer touches src/."
)
MSG_BAD_PLAN = (
    "BLOCKED: the approval of the plan of {id} ({review}) is not valid: {problem}. Its plan gate "
    "has to run again: ./harness/review_with_codex.sh plan {id}"
)
MSG_NO_FILES = (
    "BLOCKED: subtask {id} declares no 'files:' in docs/plan/. Micro-task rule: the leader must "
    "list the exact files (1-3) this subtask will create/modify, run 'make plan', and re-pass "
    "the plan gate before any src/ write."
)
MSG_OUT_OF_SCOPE = (
    "BLOCKED: '{rel}' is NOT in the declared 'files:' of subtask {id}. Allowed files:\n{files}\n"
    "If this file is genuinely needed, STOP: the leader must add it to docs/plan/ (keep the "
    "subtask micro — 1-3 files), run 'make plan', and re-pass the plan gate. Do not implement "
    "anything outside the plan."
)
MSG_SHELL_WRITE = (
    "BLOCKED: this Bash command would modify '{target}' ({kind}). Protected paths are never "
    "written from the shell: use the Edit/Write tools for declared src/ files (so the plan scope "
    "is enforced); tests/acceptance/ and the Codex verdicts are read-only for Claude. A declared "
    "file the subtask deletes: `rm <path>` or `git rm <path>` (its exact path; no options but "
    "-f/-v/-q), then `rmdir <dir>` for a directory left empty."
)
MSG_SHELL_OPAQUE = (
    "BLOCKED: '{cmd}' writes files the harness cannot inspect (patches, xargs, interpreters "
    "touching protected paths). Use the Edit/Write tools so the plan scope is enforced."
)
MSG_SEAL = (
    "BLOCKED: sealing (acceptance tests, the approved roadmap, a phase, the release plan, "
    "the legacy inventory or the attempt ledger) is done by the Codex gate itself (or by the "
    "human in manual mode), never by Claude. The changelog activation (install.sh "
    "--changelog), linking a clone to a toolkit (install.sh --link, make harness-link), the "
    "links and skills migrations (install.sh --migrate-links, --migrate-skills), "
    "`_changelog.py consolidate --apply` and taking the proposal of checks to harness.toml "
    "(make checks-apply) are the human's too."
)
MSG_DELEGATED = (
    "BLOCKED: '{cmd}' runs work in another terminal, pane or agent session, where neither "
    "this guard nor the project's hooks see it. Claude never drives a multiplexer or pane "
    "manager (herdr, tmux, screen, zellij, …) nor starts an agent CLI (claude, codex) from "
    "Bash: the harness's own launchers (harness/session_launch.sh, the Codex gates) do it."
)
MSG_ATTRIBUTION = (
    "BLOCKED: the commit/PR contains agent attribution (Co-Authored-By / 'Generated with' / "
    "mention of Claude/Codex). Present it as the human author's work, with no attribution."
)
MSG_COMMIT = (
    "BLOCKED: Claude does not commit in the harness. The single per-subtask commit is made by "
    "the close (./harness/review_with_codex.sh doc <N.M.K>). If you really need a manual "
    "commit outside the flow, the human must start Claude Code with HARNESS_ALLOW_COMMIT=1."
)
# Issue #61 item 5: a manual commit (HARNESS_ALLOW_COMMIT=1) needs a green record of the
# tree being committed, the same check as the PR barrier of #55. WARN for now; it moves
# to BLOCK in the WARN->FAIL calendar. HARNESS_ALLOW_COMMIT=force is the human valve.
GREEN_RECORD = "harness-check.ok"  # git-path of the record run_check.sh --record writes
FORCE_LOG = "harness-commit-force.log"  # git-path of the force audit log
MSG_WARN_COMMIT_RECORD = (
    "[WARN] HARNESS_ALLOW_COMMIT=1 commit (#61): {problem}. Get one first with "
    "`bash harness/run_check.sh --record` (a green check of an unchanged tree), then commit "
    "that same state. Allowed for now (WARN); it becomes a BLOCK in the WARN->FAIL calendar. "
    "The human valve HARNESS_ALLOW_COMMIT=force skips this check and logs its use."
)
MSG_WARN_COMMIT_FORCE = (
    "[WARN] HARNESS_ALLOW_COMMIT=force: this commit skips the green record check (#61); "
    "its use is logged in {log}."
)

# I8: operations accepted today that create, move or publish commits outside the
# harness step. WARN first (plan v5 0.5): allowed, with one note per operation.
MSG_WARN_COMMIT = (
    "[WARN] '{op}' creates or moves commits outside the harness close (I8): the single "
    "per-subtask commit is the close's (./harness/review_with_codex.sh doc <N.M.K>). "
    "Allowed for now (WARN, plan 0.5); make check reports every commit on the branch "
    "that the close did not make."
)
MSG_WARN_PUBLISH = (
    "[WARN] '{op}' publishes outside the harness step (I8): the harness pushes the branch "
    "and opens the PR itself (./harness/review_with_codex.sh pr <id>), and only the human "
    "merges. Allowed for now (WARN, plan 0.5)."
)
# git subcommands that create or move commits, and the options with which they do not.
COMMIT_OPS: dict[str, frozenset[str]] = {
    "commit-tree": frozenset(),
    "update-ref": frozenset(),
    "revert": frozenset({"--abort", "--quit", "-n", "--no-commit"}),
    "cherry-pick": frozenset({"--abort", "--quit", "-n", "--no-commit"}),
    "pull": frozenset(),
    "merge": frozenset({"--abort", "--quit"}),
    "rebase": frozenset({"--abort", "--quit", "--edit-todo", "--show-current-patch"}),
}
PUSH_DRY_RUN = frozenset({"-n", "--dry-run"})
# Where git reads its config from: global options and variables (I8 aliases).
GIT_WHERE = "\0where"  # key in the inline config map: the location options
GIT_WHERE_OPTS = frozenset({"-C", "--git-dir", "--work-tree"})
# Wrapper options that run the command in another directory or project.
WRAPPER_CHDIR = frozenset({"--chdir", "-D", "--directory", "--project"})
GIT_LOCATION_VARS = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM",
    "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG", "HOME", "XDG_CONFIG_HOME",
)  # fmt: skip
# A same-line write to a git config file changes the aliases of the git calls after it.
RE_GIT_CONFIG_FILE = re.compile(r"(^|/)(\.git/config(\.worktree)?|\.gitconfig|git/config)$")
RE_GIT_TEXT = re.compile(r"\bgit\b")  # fallback for a script the guard cannot follow
# git config options that take the next word as their value.
GIT_CONFIG_VALUE_OPTS = frozenset(
    {"-f", "--file", "--blob", "--type", "--default", "--comment", "--value", "--url"}
)


# Gate controls (issue #90): the gates read them from harness.toml and ignore the
# environment; an inline assignment next to a gate call is refused outright.
RE_CONTROL_ASSIGN = re.compile(
    r"\b(HARNESS_CODEX_SANDBOX|HARNESS_CODEX_MODE|HARNESS_CODEX_NETWORK|HARNESS_GH|"
    r"HARNESS_AUTO_PR)\+?="
)
RE_GATE_CALL = re.compile(r"review_with_codex\.sh|\bmake\b")
MSG_CONTROL = (
    "BLOCKED: {name} steers how the harness gates run Codex or publish the PR; the gates "
    "ignore it from the environment. The human sets it in harness.toml ([codex] "
    "mode/sandbox/network, [pr] auto/gh)."
)


# Exporting a shell function hands it to every child Bash, the harness scripts
# included, where it could replace a command of a decision-making check.
RE_EXPORT_FUNCTION = re.compile(
    r"BASH_FUNC_|\bexport\s+(?:-\w*\s+)*-\w*f|\b(?:declare|typeset|local)\s+(?:-\w*\s+)*-\w*(?:fx|xf)"
)
# A Bash startup file runs in every child Bash before its first line.
RE_STARTUP = re.compile(r"\bBASH_ENV\b")
# The trusted launcher's counterfactual option: only a gate passes it (best effort).
RE_RUN_CHECK_ASSUME = re.compile(r"run_check(?:\.sh)?\b.*--assume\b", re.S)
# A green record that later steps reuse, made with tools the command itself puts first on
# PATH (best effort: the environment saved with it does not match a gate's either).
RE_RUN_CHECK_RECORD = re.compile(r"run_check(?:\.sh)?\b.*--record\b", re.S)
# Its path as git gives it (outside the root in a linked worktree), unresolved for the guard.
RE_RECORD_GIT_PATH = re.compile(r"--git-path\b[^;|&\n]*harness-check[.-]", re.S)
MSG_RECORD_WRITE = (
    "BLOCKED: .git/harness-check* is the green record: only harness/run_check.sh writes it. "
    "The Stop hook says whether it matches this tree."
)
RE_PATH_ASSIGN = re.compile(r"\bPATH\+?=")
MSG_RECORD_PATH = (
    "BLOCKED: run_check.sh --record with a PATH of its own: the green record vouches for "
    "the project's real tools. Run `bash harness/run_check.sh --record` as it is."
)
MSG_STARTUP = (
    "BLOCKED: BASH_ENV is not allowed: the startup file it names runs inside the "
    "harness scripts before their first line."
)
MSG_EXPORT_FUNCTION = (
    "BLOCKED: exporting shell functions (export -f, declare -fx, BASH_FUNC_*) is not "
    "allowed: they reach the harness scripts and could replace a command of the check."
)


MSG_EXPECT_RED = (
    "BLOCKED: HARNESS_EXPECT_RED is set only by the issue gate for its third run "
    "(review_with_codex.sh). Run `make check` without it."
)


MSG_NO_COV_THRESHOLD = (
    "BLOCKED: HARNESS_NO_COV_THRESHOLD is set only by the issue gate for its third run "
    "(review_with_codex.sh) and by a partial check (run_check.sh --subset), which leave tests "
    "out by design. Run `make check` without it."
)


MSG_ASSUME = (
    "BLOCKED: HARNESS_ASSUME_APPROVED is set only by the stack/roadmap/phase/task/issue gate "
    "and the re-plan's plan gate for "
    "its counterfactual run (review_with_codex.sh). Run `make check` without it."
)


MSG_PLANNER_SCOPE = (
    "BLOCKED: the claude-planner subagent may write only docs/plan/**, docs/stack.md, "
    "docs/releases.md and "
    "CLAUDE.md (target: {target}). Return the request to the leader instead."
)

# Per-agent write scopes (#63): an agent listed here may write only inside its
# project-relative prefixes / exact files; every other path is blocked for it.
# Claude Code sets `agent_type` in the hook payload for calls made by a subagent.
AGENT_WRITE_SCOPES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "claude-planner": (("docs/plan/",), ("CLAUDE.md", "docs/stack.md", "docs/releases.md")),
}


# The make targets that settings.json runs without a prompt or outside the sandbox
# (issue #199), with the variables of their documented form. The rules there match the start
# of the line, and make takes options and variables that act before harness.mk is read
# (`--eval`, `-f`, `N:=$(shell …)`, `SHELL=`): what follows the target is judged here.
# Keep in sync with excludedCommands and permissions.allow.
MAKE_FORMS: dict[str, tuple[tuple[str, ...], str]] = {
    "issue": (("N", "PRIORITY"), "N=<n> [PRIORITY=now|next|backlog]"),
    "issue-start": (("N",), "N=<n>"),
    "issue-new": ((), ""),
    "plan": ((), ""),
    "parallel-start": (("T", "FOR"), "T=<N.M|ISS-n> [FOR=<login>]"),
    "parallel-join": (("T",), "T=<N.M|ISS-n>"),
    "parallel-update": (("SHOW", "APPROVED"), "[SHOW=1 | APPROVED=<print>]"),
    "parallel-release": (("ABANDON",), "[ABANDON=<N.M|ISS-n>]"),
}
# No rule of settings.json covers this one: it leaves a file that is the harness's, so it runs
# as it is, with no PATH that has another codex, wherever the target goes in the command.
PROPOSE = "checks-propose"
JUDGED_FORMS = {**MAKE_FORMS, PROPOSE: ((), "")}
# The target that only the human runs, in any form of the call.
APPLY = "checks-apply"
RE_CHECKS_CALL = re.compile(rf"\bg?make\b[^;&|\n]*[\s'\"\\](?:\./+)*({APPLY}|{PROPOSE})(?![\w-])")
# A line about the proposal of checks: it is judged a second time, strictly (`strict`).
RE_CHECKS_LINE = re.compile(
    rf"\b(?:harness-checks|{APPLY}|{PROPOSE}|_checks_propose|_checks_apply)\b"
)
RE_NEGATED = re.compile(r"(?<!\S)!\s")  # `! cd x && y`: y runs if the shell did not move
RE_HERE = re.compile(r"(?:\./+)+")  # make reads the goal `./x` as `x`
# Substitutions that only give a number or the path of a folder, never a goal.
PLAIN_COMMAND = (
    r"(?:nproc(?: --all| --ignore[= ]\d+)?|getconf _?NPROCESSORS_(?:ONLN|CONF)"
    r"|sysctl -n hw\.\w+|pwd|git rev-parse --show-toplevel)(?: 2> ?/dev/null)?"
)
PLAIN_OUTPUT = rf"{PLAIN_COMMAND}(?: \|\| {PLAIN_COMMAND})*(?: \|\| echo \d+)?"
RE_PLAIN_OUTPUT = re.compile(rf"\$\( ?{PLAIN_OUTPUT} ?\)|`{PLAIN_OUTPUT}`")
# A line that gives one of those names another meaning.
PLAIN_NAMES = r"(?:nproc|getconf|sysctl|pwd|git|echo)"
RE_PLAIN_REDEFINED = re.compile(
    rf"(?<![\w-]){PLAIN_NAMES}\s*\(\s*\)|\bfunction\s+{PLAIN_NAMES}\b"
    rf"|\balias\b[^;&|]*\b{PLAIN_NAMES}="
)
RE_ARITHMETIC = re.compile(r"\$\(\([\w\s$+*/%<>?:-]*\)\)")
RE_VARIABLE = re.compile(r"\$(?:\{([A-Za-z]\w*)(?::?-\w*)?\}|([A-Za-z]\w*))")
# Commands that set no variable of the shell and run no text that they read: on a line with
# nothing else, the name of a variable is only text (`_sets_no_variable`).
SETS_NOTHING = frozenset(
    {"make", "gmake", "grep", "egrep", "fgrep", "rg", "cat", "head", "tail", "sort", "uniq", "wc"}
    | {"echo", "cd", "ls", "true"}
)
# An assignment of make whose braces, out of quotes, only give more assignments to the same
# variable: `FILES=src/{a,b}.py`. Not one of the variables that say what make runs.
RE_BRACED_SET = re.compile(r"(?!\w*(?:MAKE|SHELL))[A-Za-z_]\w*[:+?]?=[\w./,{}*@%+:=-]*", re.ASCII)
# Those that Bash itself sets, from what ran before on the line.
RE_BASH_SETS = re.compile(r"REPLY|MAPFILE|OPTARG|COPROC|BASH\w*")
# What each word of a make command is: a goal, the value of the option before it, the number
# that -j and -l may have, or an option or assignment.
GOAL, VALUE, NUMBER, OPTION = "goal", "value", "number", "option"
MAKE_VALUE_LETTERS = frozenset("CEfIoW")
MAKE_LONG_OPTIONS = {
    **dict.fromkeys(("--directory", "--file", "--makefile", "--include-dir", "--eval"), VALUE),
    **dict.fromkeys(("--old-file", "--assume-old", "--new-file", "--assume-new"), VALUE),
    "--what-if": VALUE,
    **dict.fromkeys(("--jobs", "--load-average", "--max-load"), NUMBER),
}
RE_MAKE_SET = re.compile(r"\"?[^=\s$\"'`]+=")
RE_MAKE_NUMBER = re.compile(r"[0-9]")
RE_DOUBLE_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
MAKES = frozenset({"make", "gmake"})
# Text that is neither Make nor shell code. Which value is right, the target itself says.
RE_MAKE_VALUE = re.compile(r"([A-Z]+)=[A-Za-z0-9._@-]*")
RE_MAKE_GOAL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*")
# `make plan` has only exact rules: with another goal it asks the human, as any command.
MAKE_WITH_GOALS = frozenset({"plan"})
# An assignment the analyser does not track: `X+=y`, `X[0]=y`.
RE_OTHER_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^]]*\]\+?|\+)=")
RE_ANY_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^]]*\])?\+?=")
# On a line the lexer may misread: a call to one of them, by its text.
RE_MAKE_CALL = re.compile(
    r"\bg?make\b[\s'\"\\]+(" + "|".join(sorted(JUDGED_FORMS, key=len, reverse=True)) + r")(?![\w-])"
)
MSG_MAKE = (
    "BLOCKED: `make {target}` runs outside the sandbox or without a prompt, or writes what is "
    "the harness's, so Claude may run only its documented form: `{form}`. Not accepted: {what}. "
    "Run it alone, with literal values; anything else is the human's to run."
)


class Blocked(Exception):
    """A guard decision to block, carrying the message Claude reads."""


class Refused(Blocked):
    """A block that holds even inside a project script read leniently for its commits:
    a sealing call or delegated execution (BashAnalyzer.lenient never skips it)."""


@cache
def config() -> _config.Config:
    """The project's harness.toml (raises ConfigError: callers fail closed)."""
    return _config.load(ROOT)


def src_dirs() -> tuple[str, ...] | None:
    """Configured source dirs (root-relative), or None to use the src/ include/ default."""
    return config().src_dirs


@cache
def changelog_protected() -> bool:
    """CHANGELOG.md and changelog.d/ are Codex's and the human's: the project is
    activated (here or on its base branch). Fail-closed: a record that exists in any
    form but cannot be read counts as activated."""
    if os.path.lexists(ROOT / _changelog.RECORD):
        return True
    try:
        return _changelog.activated(ROOT)
    except Exception:  # noqa: BLE001 - fail-closed on any surprise reading the record
        return True


def _protected_roots() -> tuple[str, ...]:
    """Roots whose deletion (or deletion of an ancestor) destroys protected state."""
    changelog = CHANGELOG_ROOTS if changelog_protected() else ()
    return (*(src_dirs() or DEFAULT_SRC_DIRS), *STATE_ROOTS, *changelog)


def _mentions_protected(command: str) -> bool:
    dirs = "|".join(re.escape(d) + "/" for d in src_dirs() or DEFAULT_SRC_DIRS)
    state = RE_MENTIONS_STATE
    if changelog_protected():
        state = f"{RE_MENTIONS_CHANGELOG}|{state}"
    # `<>`: a perl mode glued to the path, open(F, ">progress/x")
    return re.search(rf"(^|[\s'\"(=/<>`])({dirs}|{state})", command) is not None


def _mentions_harness(command: str) -> bool:
    """The command text names a harness-owned path (interpreter writes: opaque targets)."""
    entries = "|".join(re.escape(e) for e in HARNESS_ENTRIES)
    home = os.path.abspath(_upgrade._claude_home())
    globs = "|".join(re.escape(f"{home}/{g}") for g in HARNESS_GLOBAL)
    root = re.escape(f"{ROOT}/")
    before = rf"(^|[\s'\"(=<>`]|\./|{root})"
    lexical = rf"{before}({entries})($|[/\s'\")`])"
    # With notices, their folder too: the name of the file may come from elsewhere.
    rules = _skill_links.RULES if _skill_links.existing_notices(ROOT) else NOTICES
    if re.search(lexical, command) or re.search(before + re.escape(rules), command):
        return True
    if re.search(globs, command):
        return True
    return not ROOT.is_relative_to(TOOLKIT) and str(TOOLKIT) in command


# ── The pair of parallel lines (_parallel_guard.py) ───────────────────────────


@cache
def pair() -> _parallel_guard.Clone | None:
    """This clone, when it has marks of parallel lines; None: every rule is as without."""
    return _parallel_guard.look(ROOT)


def _check_pair_path(raw: str, paths: set[Path], destructive: bool = False) -> None:
    """A write to one of <paths> (what <raw> stands for) that the pair forbids."""
    clone = pair()
    if clone is None:
        return
    for path in paths:
        if other := clone.other(path, destructive):
            raise Refused(_parallel_guard.MSG_OTHER.format(target=raw, worktree=other))
        if clone.record(path, destructive):
            raise Refused(_parallel_guard.MSG_RECORD.format(target=raw))


def _parked() -> _parallel_guard.Parked | None:
    clone = pair()
    return clone.parked() if clone else None


def _parked_files() -> str:
    """The files in conflict of a stopped merge of the pair, one per line; "" without it."""
    parked = _parked()
    return "\n".join(f"  - {f}" for f in sorted(parked.paths)) if parked else ""


def _check_parked(raw: str, path: Path) -> bool:
    """Whether <path> is a file in conflict of a stopped merge of the pair, which Claude may
    write; meanwhile any other file of the project is refused."""
    clone, parked = pair(), _parked()
    if clone is None or parked is None or parked.why:
        return False
    if clone.conflict(path, parked):
        return True
    if project_rel(path) is None:
        return False
    raise Refused(_parallel_guard.MSG_PARKED.format(target=raw, files=_parked_files()))


# ── Path classification ──────────────────────────────────────────────────────


def resolve(raw: str, cwd: Path) -> Path:
    """Absolute, symlink-resolved, ..-free path (works for not-yet-existing files)."""
    path = Path(os.path.expanduser(raw))
    return Path(os.path.realpath(path if path.is_absolute() else cwd / path))


def project_rel(path: Path) -> str | None:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return None


def _segment_index(parts: tuple[str, ...], needle: tuple[str, ...]) -> int:
    """Index where `needle` starts in `parts` outside tool/hidden dirs, or -1."""
    for i in range(len(parts) - len(needle) + 1):
        if any(p.startswith(".") or p in SKIP_DIRS for p in parts[:i]):
            return -1
        if parts[i : i + len(needle)] == needle:
            return i
    return -1


def classify(rel: str) -> str | None:
    """'acceptance' | 'codex-owned' | 'src' | None for a project-relative path."""
    if RE_CODEX_OWNED.match(rel) or (RE_CHANGELOG.match(rel) and changelog_protected()):
        return "codex-owned"
    if rel == CONFIG_FILE:
        return "config"
    parts = tuple(Path(rel).parts)
    if _segment_index(parts, ("tests", "acceptance")) >= 0:
        return "acceptance"
    dirs = src_dirs()
    if dirs is not None:
        return "src" if any(rel == d or rel.startswith(f"{d}/") for d in dirs) else None
    # include/ holds C public headers: same micro-task scope as src/.
    if any(_segment_index(parts, (d,)) >= 0 for d in DEFAULT_SRC_DIRS):
        return "src"
    return None


def protected_kind(path: Path, destructive: bool = False, plan: bool = True) -> str | None:
    """Why `path` is protected, or None. Destructive ops also protect ancestors, and
    the plan unless `plan` is False (a tree copy only writes there: no removal)."""
    rel = project_rel(path)
    if destructive and any(slot.is_relative_to(path) for slot in verdict_slots()):
        return "ancestor of a harness record dir"  # e.g. a linked worktree's git dir
    if rel is None:
        if destructive and ROOT.is_relative_to(path):
            return "ancestor"
        return "codex-owned" if in_verdict_slot(path) else None
    kind = classify(rel) if rel != "." else None
    if kind or not destructive:
        return kind
    return _destroys(path, rel, plan)


def _destroys(path: Path, rel: str, plan: bool) -> str | None:
    """Why removing `path` (project path `rel`, not protected itself) destroys
    protected state: it is in the plan, or an ancestor of a protected root."""
    if plan and (rel == PLAN_DIR or rel.startswith(f"{PLAN_DIR}/")):
        return "the plan: only an obsolete unversioned spec may be removed"
    for root in (*_protected_roots(), *((PLAN_DIR,) if plan else ())):
        if (ROOT / root).is_relative_to(path):
            return f"ancestor of {root}/"
    return None


@cache
def verdict_slots() -> tuple[Path, ...]:
    """Resolved verdict slot dirs of this checkout (outside the root in a linked worktree)."""
    slots = []
    for name in VERDICT_SLOTS:
        raw = _git_out("rev-parse", "--git-path", name)
        if raw is not None and raw.strip():
            slots.append(resolve(raw.strip(), ROOT))
    return tuple(slots)


def in_verdict_slot(path: Path) -> bool:
    """`path` (resolved) is a verdict slot dir or lies under one."""
    return any(path.is_relative_to(slot) for slot in verdict_slots())


def _lexical(raw: str, cwd: Path) -> Path:
    """Absolute, ..-free path WITHOUT following links (the shell's view of `raw`)."""
    path = Path(os.path.expanduser(raw))
    return Path(os.path.normpath(path if path.is_absolute() else cwd / path))


def _lstat_spellings(raw: str, cwd: Path) -> set[Path]:
    """The lexical path, and the same with every component but the last resolved (lstat)."""
    lex = _lexical(raw, cwd)
    return {lex, Path(os.path.realpath(lex.parent)) / lex.name}


def _harness_bases() -> list[Path]:
    home = Path(os.path.abspath(_upgrade._claude_home()))
    homes = {home, Path(os.path.realpath(home))}
    entries = (*HARNESS_ENTRIES, *_skill_links.existing_notices(ROOT))
    return [ROOT / e for e in entries] + [h / g for h in homes for g in HARNESS_GLOBAL]


def harness_kind(raw: str, cwd: Path, destructive: bool = False) -> bool:
    """True when `raw` names a harness-owned path (I3a). Lexical: a harness entry or
    under one (links not followed), and destructive ops also on an ancestor (.claude/,
    $CLAUDE_HOME). Resolved: the local settings or a notice through an alias, or anything
    inside the toolkit unless the project itself lies inside it."""
    spellings = _lstat_spellings(raw, cwd)
    for base in _harness_bases():
        for path in spellings:
            if path.is_relative_to(base) or (destructive and base.is_relative_to(path)):
                return True
    real = resolve(raw, cwd)
    if any(_skill_links.is_notice(project_rel(path) or "") for path in {*spellings, real}):
        return True
    if real == resolve(".claude/settings.local.json", ROOT):
        return True
    return real.is_relative_to(TOOLKIT) and not ROOT.is_relative_to(TOOLKIT)


# ── Write guard ──────────────────────────────────────────────────────────────


def _tool_input(payload: object) -> dict[str, Any]:
    """The payload's tool_input; raises (the guard then blocks) if it is malformed (I9)."""
    if not isinstance(payload, dict):
        raise ValueError("the hook payload is not a JSON object")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        raise ValueError("the hook payload has no tool_input object")
    return tool_input


def _shell_cwd(payload: object) -> Path | None:
    """Where an earlier call left the shell. Only with marks of a pair: without them the
    guard starts from the project, as before."""
    cwd = payload.get("cwd") if isinstance(payload, dict) else None
    return resolve(cwd, ROOT) if isinstance(cwd, str) and cwd and pair() is not None else None


def guard_write(payload: object) -> None:
    tool_input = _tool_input(payload)
    raw = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(raw, str) or not raw:
        raise ValueError("the write payload has no file_path/notebook_path string")
    if (cwd := _shell_cwd(payload)) is not None and not os.path.isabs(os.path.expanduser(raw)):
        raw = str(cwd / raw)
    if harness_kind(raw, ROOT):
        raise Blocked(MSG_HARNESS.format(target=raw))
    path = resolve(raw, ROOT)
    rel = project_rel(path)
    _check_pair_path(raw, {path, _entry(raw, ROOT)})
    _check_agent_scope(payload, raw, rel)
    if rel is None:
        if in_verdict_slot(path):
            raise Blocked(MSG_CODEX_OWNED.format(rel=raw))
        return
    kind = classify(rel)
    if kind == "acceptance":
        raise Blocked(MSG_ACCEPTANCE)
    if kind == "codex-owned":
        raise Blocked(MSG_CODEX_OWNED.format(rel=rel))
    if kind == "config":
        raise Blocked(MSG_CONFIG)
    if not _check_parked(raw, path) and kind == "src":
        _check_src_scope(rel)
    _warn_selection_input(rel)


def _warn_selection_input(rel: str) -> None:
    """WARN (issues #65/#66, plan 0.5): an edit to a test selection input while the I4
    baseline exists, or to a lint/type/build config input while the I5 baseline exists.
    Allowed, with one note to Claude and the user; blocking is I4-fail/I5-fail."""
    import _contract
    import _oracle

    notes: list[str] = []
    base = _oracle.baseline()[0]
    if base is not None and _oracle.selection_input(rel, base.get("selection")):
        notes.append(
            f"[WARN] '{rel}' is a test selection input (it decides which tests the check "
            f"runs): a change outside the contract flow is reported by every check — "
            f"{_oracle.FIX_CONTRACT}"
        )
    sealed = _contract.baseline()[0]
    if sealed is not None and _contract.config_input(rel, sealed.get("inputs")):
        notes.append(
            f"[WARN] '{rel}' is a lint/type/build config input (sealed verification "
            f"contract, issue #66): a change outside the contract flow is reported by every "
            f"check — {_contract.FIX}"
        )
    if not notes:
        return
    _emit_warning("\n".join(notes))


def _check_agent_scope(payload: object, raw: str, rel: str | None) -> None:
    """Restrict a scoped subagent (AGENT_WRITE_SCOPES) to its own paths; the
    other rules still apply on top. `rel` is the resolved project path."""
    agent = payload.get("agent_type") if isinstance(payload, dict) else None
    if not isinstance(agent, str) or agent not in AGENT_WRITE_SCOPES:
        return
    prefixes, exact = AGENT_WRITE_SCOPES[agent]
    if rel is not None and (rel in exact or any(rel.startswith(p) for p in prefixes)):
        return
    raise Blocked(MSG_PLANNER_SCOPE.format(target=raw))


# Per-agent Bash allowlists (#63): the whole command must be one of these
# make targets, alone or joined by `&&` (no other shell syntax at all).
AGENT_BASH_TARGETS: dict[str, frozenset[str]] = {
    "claude-planner": frozenset({"plan", "check"}),
}
RE_MAKE_TARGET = re.compile(r"make ([a-z]+)")
MSG_PLANNER_BASH = (
    "BLOCKED: the claude-planner subagent may run only `make plan` and `make check` "
    "(command: {command!r}). Return the request to the leader instead."
)


def _check_agent_bash(payload: object, command: str) -> None:
    agent = payload.get("agent_type") if isinstance(payload, dict) else None
    if not isinstance(agent, str) or agent not in AGENT_BASH_TARGETS:
        return
    allowed = AGENT_BASH_TARGETS[agent]
    parts = command.strip().split(" && ")
    for part in parts:
        m = RE_MAKE_TARGET.fullmatch(part.strip(" "))
        if m is None or m.group(1) not in allowed:
            raise Blocked(MSG_PLANNER_BASH.format(command=command))


def _current_leaf() -> str | None:
    try:
        return _harness.current_leaf_id()
    except (OSError, ValueError, KeyError):
        return None


def _check_src_scope(rel: str) -> None:
    parked = _parked()
    try:
        _check_leaf_scope(rel)
    except Blocked as blocked:
        if parked is None or not parked.why:
            raise
        why = _parallel_guard.MSG_UNPARKED.format(why=parked.why)
        raise Blocked(f"{blocked}\n{why}") from blocked


def _check_leaf_scope(rel: str) -> None:
    leaf = _current_leaf()
    if not leaf:
        raise Blocked(MSG_NO_LEAF)
    review = f"progress/plan_review_{leaf}.md"
    if _harness.read_verdict(ROOT / review) != "PLAN_APPROVED":
        raise Blocked(MSG_NO_PLAN.format(id=leaf, review=review))
    if problem := _verdict.plan_approval_problem(ROOT, leaf):
        raise Blocked(MSG_BAD_PLAN.format(id=leaf, review=review, problem=problem))
    files = _harness.leaf_files(leaf) or []
    if not files:
        raise Blocked(MSG_NO_FILES.format(id=leaf))
    if rel not in files:
        listing = "\n".join(f"  - {f}" for f in files)
        raise Blocked(MSG_OUT_OF_SCOPE.format(rel=rel, id=leaf, files=listing))


# ── Bash guard: tokenizer ────────────────────────────────────────────────────


@dataclass
class Frame:
    """One shell's state while the analyser walks a call (I3b): cwd and variables."""

    cwd: Path
    vars: dict[str, str | None] = field(default_factory=dict)  # None: unresolved
    exported: set[str] = field(default_factory=set)
    tainted: bool = False  # after `source`: every variable is unresolved
    cwd_dynamic: bool = False  # after a `cd` to an unresolved directory
    # every directory this shell may have been in: a `cd` may be skipped or undone
    # (`false && cd x`, `(cd x)`). Only the rules of the pair look at it.
    visited: tuple[Path, ...] = ()
    previous: Path | None = None  # where `cd -` goes back to
    # `cwd` as the shell spells it, links kept: (cwd, spelling). `cd ..` starts from it.
    logical: tuple[Path, Path] | None = None

    def lookup(self, name: str) -> str | None:
        if self.tainted:
            return None
        if name in self.vars:
            return self.vars[name]
        if name == "PWD":
            return None if self.cwd_dynamic else str(self.cwd)
        if name == "OLDPWD" and self.previous is not None:  # tracked only with a pair
            return None if self.cwd_dynamic or self.visited else str(self.previous)
        return os.environ.get(name) if name in ENV_VARS else None

    def child(self, everything: bool) -> Frame:
        """A substitution (`everything`: all variables) or a nested shell (exported only)."""
        names = self.vars if everything else {n for n in self.vars if n in self.exported}
        return Frame(
            self.cwd,
            {n: self.vars[n] for n in names},
            set(self.exported),
            self.tainted,
            self.cwd_dynamic,
            self.visited,
            self.previous,
            self.logical,
        )


# D2: the only variables resolved from the guard's environment ($PWD tracks `cd`).
ENV_VARS = frozenset({"HOME", "CLAUDE_PROJECT_DIR", "CLAUDE_HOME"})
DECLARERS = frozenset({"export", "declare", "typeset", "local", "readonly"})


WRAPPERS = {"builtin", "nohup"}  # no options: the next word is the command
# I8: wrappers whose options are skipped before the command they run. Per wrapper:
# (options taking the next word as their value, options with no value, operands that
# precede the command). Any other option counts as unknown (see _skip_flags).
OPTION_WRAPPERS: dict[str, tuple[frozenset[str], frozenset[str], int]] = {
    "command": (frozenset(), frozenset({"-p", "-v", "-V"}), 0),  # -v/-V: NO_RUN_OPTIONS
    "exec": (frozenset({"-a"}), frozenset({"-c", "-l"}), 0),
    "time": (
        frozenset({"-f", "--format", "-o", "--output"}),
        frozenset({"-p", "--portability", "-a", "--append", "-v", "--verbose", "-q", "--quiet"}),
        0,
    ),
    "nice": (frozenset({"-n", "--adjustment"}), frozenset(), 0),
    "stdbuf": (
        frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}), frozenset(), 0
    ),
    "sudo": (
        frozenset(
            {
                "-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir",
                "-h", "--host", "-p", "--prompt", "-r", "--role", "-t", "--type",
                "-U", "--other-user", "-T", "--command-timeout",
            }
        ),
        frozenset(
            {
                "-E", "--preserve-env", "-H", "--set-home", "-n", "--non-interactive",
                "-S", "--stdin", "-b", "--background", "-i", "--login", "-s", "--shell",
                "-k", "--reset-timestamp", "-P", "--preserve-groups", "-A", "--askpass",
            }
        ),
        0,
    ),
    "timeout": (
        frozenset({"-k", "--kill-after", "-s", "--signal"}),
        frozenset({"--foreground", "--preserve-status", "-v", "--verbose"}),
        1,
    ),
    "setsid": (frozenset(), frozenset({"-c", "--ctty", "-f", "--fork", "-w", "--wait"}), 0),
    "ionice": (
        frozenset({"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid",
                   "-u", "--uid"}),
        frozenset({"-t", "--ignore"}),
        0,
    ),
    "flock": (
        frozenset({"-w", "--timeout", "--wait", "-E", "--conflict-exit-code"}),
        frozenset(
            {
                "-s", "--shared", "-x", "-e", "--exclusive", "-u", "--unlock", "-n", "--nb",
                "--nonblock", "-o", "--close", "-F", "--no-fork", "--verbose",
            }
        ),
        1,
    ),
}  # fmt: skip
# Options after which a wrapper runs nothing (it prints or checks instead).
NO_RUN_OPTIONS = {"command": frozenset({"-v", "-V"})}
SCRIPT_VALUE_FLAGS = frozenset(
    {"-E", "--echo", "-I", "--log-in", "-O", "--log-out", "-B", "--log-io", "-T",
     "--log-timing", "-m", "--logging-format", "-o", "--output-limit"}
)  # fmt: skip
RE_NICE_ADJUST = re.compile(r"^-\d+$")  # `nice -5 cmd`: the historical adjustment form
RE_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


# Flags of `env` / `uv run` that take the next word as their value (the `--flag=value`
# form is a single word). Any other flag is unknown: it may hide a value, so a command
# behind it that names a sealer is blocked (fail-closed, see BashAnalyzer.run).
ENV_VALUE_FLAGS = frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"})
ENV_FLAGS = frozenset({"-i", "--ignore-environment", "-0", "--null", "-v", "--debug", "-"})
UV_RUN_VALUE_FLAGS = frozenset(
    {
        "-p", "--python", "-w", "--with", "--with-editable", "--with-requirements",
        "--project", "--directory", "--package", "--extra", "--group", "--only-group",
        "--no-group", "--env-file", "--index", "--default-index", "--index-url",
        "--extra-index-url", "-f", "--find-links", "--cache-dir", "--config-file",
        "--python-preference", "--color",
    }
)  # fmt: skip
UV_RUN_FLAGS = frozenset(
    {
        "--no-project", "--isolated", "--frozen", "--locked", "--no-sync", "--all-extras",
        "--no-dev", "--dev", "-q", "--quiet", "-v", "--verbose", "--offline", "--no-cache",
        "--active", "--no-env-file",
    }
)  # fmt: skip
OPAQUE_FLAGS = frozenset({"-S", "--split-string"})  # env: the value is the command line
SEALER_NAMES = (
    r"(_legacy|_guard|_verdict|_oracle|_contract|_gate_run|legacy_inventory|review_with_codex"
    r"|_resume|_changelog|_releases|_green_seal|_checks_propose|_checks_apply|install\.sh)\b"
)
RE_SEALER_NAME = re.compile(r"(^|[\s/'\"=])" + SEALER_NAMES)
RE_SEALER_ANYWHERE = re.compile(SEALER_NAMES)
# A sealer in code: imported as a module (`import sys, _guard`, `from _verdict import`,
# `import_module("_legacy")`), or its script named (`'harness/_legacy.py'`). A lookalike
# module of the project (`app._contract`) or a data file (`legacy_inventory.json`) is not.
SEALER_STEMS = SEALER_NAMES.replace(r"|install\.sh)", r"|install)")
RE_SEALER_IMPORT = re.compile(
    r"\b(?:import|from)\s+(?:[\w.]+\s*,\s*)*(?:lib\.|harness\.)?" + SEALER_STEMS
    + r"|(?:import_module|__import__)\(\s*['\"](?:lib\.|harness\.)?" + SEALER_STEMS
)  # fmt: skip
RE_SEALER_SCRIPT = re.compile(r"(?<![\w.-])" + SEALER_STEMS.removesuffix(r"\b") + r"\.(py|sh)\b")
RE_SEALER_MODULE_ARG = re.compile(r"(?:^|\s)-\w*m\s*(?:lib\.|harness\.)?" + SEALER_STEMS)
# Code that runs something else: a sealer script or a delegator it names only counts
# next to one of these (reading `harness/_guard.py` or printing "tmux" does not).
RE_EXEC = re.compile(
    r"\b(?:runpy|exec\w*|compile|subprocess|system|popen|Popen|spawn\w*|pty|child_process"
    r"|eval|IPC|qx)\b|`"
)

# Delegated execution: programs that run work in another terminal, pane or agent
# session, out of this guard's sight (an agent CLI may also skip the project's hooks).
# Blocked for Claude, fail closed. The harness's own launchers (session_launch.sh, the
# Codex gates) are toolkit scripts the guard does not follow, so they keep working.
DELEGATORS = frozenset(
    {"herdr", "tmux", "screen", "zellij", "byobu", "dtach", "abduco", "kitty", "wezterm",
     "claude", "codex"}
)  # fmt: skip
DELEGATOR_INFO = (["--version"], ["--help"])  # the only calls allowed: they print and exit
RE_DELEGATOR = re.compile(r"(?<![\w.-])(" + "|".join(sorted(DELEGATORS)) + r")(?![\w.-])")
# Programs that run a command given in their arguments, which the guard does not parse:
# one that names a delegator or a sealer is blocked (fail closed on a mention).
RUNNERS = frozenset(
    {"watch", "parallel", "ssh", "su", "runuser", "doas", "pkexec", "chroot", "unshare",
     "nsenter", "firejail", "bwrap", "strace", "ltrace", "valgrind", "gdb", "busybox", "at",
     "batch", "systemd-run", "xvfb-run", "dbus-run-session", "chrt", "taskset", "numactl",
     "prlimit", "faketime", "proxychains", "proxychains4", "torsocks", "unbuffer", "rlwrap",
     "expect", "entr", "catchsegv", "cgexec", "sg", "sshpass", "coverage", "xterm",
     "gnome-terminal", "konsole", "alacritty", "foot", "tilix", "terminator", "urxvt",
     "x-terminal-emulator", "npx", "bunx", "uvx", "pipx"}
)  # fmt: skip
# python -m modules that run another script or module named in their arguments.
PY_RUNNER_MODULES = frozenset({"runpy", "pdb", "trace", "cProfile", "profile", "coverage"})
MAX_CWDS = 64  # with a pair: directories one line may move through (they multiply)
SCRIPT_READ_LIMIT = 4 * 1024 * 1024  # a Python file larger than this is not read


def _skip_flags(
    words: list[str], i: int, value_flags: frozenset[str], flags: frozenset[str]
) -> tuple[int, bool]:
    """Skip the flags of a wrapper from words[i]; True when one of them is unknown."""
    unknown = False
    while i < len(words) and words[i].startswith("-"):
        if words[i] == "--":
            return i + 1, unknown
        flag = words[i].split("=", 1)[0]
        unknown |= flag in OPAQUE_FLAGS or words[i].startswith("-S")  # value is a command
        if "=" not in words[i] and flag in value_flags:
            i += 2
        else:
            unknown |= flag not in value_flags and flag not in flags
            i += 1
    return i, unknown


def strip_wrappers_checked(words: list[str]) -> tuple[list[str], bool]:
    """Drop env assignments and transparent wrappers (env, command, uv run, …).
    Also says whether a wrapper flag was unknown (its value may have been taken as the
    command). `uv run -m mod` / `--module mod` becomes `python -m mod`."""
    i, unknown = 0, False
    while i < len(words):
        word = words[i]
        name = os.path.basename(word)
        if RE_ASSIGNMENT.match(word) or name in WRAPPERS:
            i += 1
        elif name == "env":
            i, unsure = _skip_flags(words, i + 1, ENV_VALUE_FLAGS, ENV_FLAGS)
            unknown |= unsure
        elif name == "uv" and words[i + 1 : i + 2] == ["run"]:
            i, unsure = _skip_flags(
                words, i + 2, UV_RUN_VALUE_FLAGS, UV_RUN_FLAGS | {"-m", "--module"}
            )
            unknown |= unsure
            if words[i - 1 : i] in (["-m"], ["--module"]):
                return ["python", "-m", *words[i:]], unknown
        elif name in OPTION_WRAPPERS:
            body = _wrapper_body(name, words[i + 1 :])
            if body is not None:  # `flock … -c CMD` / `script -c CMD`: a shell string
                return ["sh", "-c", body], unknown
            start = i + 1
            i, unsure = _wrapper_options(name, words, start)
            unknown |= unsure
            if _no_run(name, words[start:i]):
                return [], unknown  # `command -v git`: prints, runs nothing
        elif name == "script":
            body = _wrapper_body(name, words[i + 1 :])
            return (["sh", "-c", body] if body is not None else words[i:]), unknown
        else:
            break
    return words[i:], unknown


def _opaque_wrapper(words: list[str]) -> None:
    """Fail closed when a wrapper flag the guard cannot parse (`env -S CMD`, an unknown
    one that may take a value) hides the command: refuse it if the words name a sealer
    or a delegator."""
    # `-S'cmd'`: the opaque value starts inside the flag's word
    joined = " ".join(re.sub(r"^-S(?=.)", "-S ", w) for w in words)
    if RE_SEALER_NAME.search(joined) or RE_CHECKS_CALL.search(joined):
        raise Refused(MSG_SEAL)
    if found := RE_DELEGATOR.search(joined):  # `env -S "tmux …"`
        raise Refused(MSG_DELEGATED.format(cmd=f"{words[0]} … {found.group(1)}"))


def _checked_strip(words: list[str]) -> list[str]:
    """strip_wrappers, failing closed on an opaque wrapper flag (_opaque_wrapper)."""
    stripped, unsure = strip_wrappers_checked(words)
    if unsure:
        _opaque_wrapper(words)
    return stripped


def _no_run(name: str, options: list[str]) -> bool:
    """The wrapper's options make it print instead of run (`command -v`, `-pV`)."""
    no_run = NO_RUN_OPTIONS.get(name, frozenset())
    return any(
        word in no_run
        or (word[:1] == "-" and word[:2] != "--" and any(f"-{ch}" in no_run for ch in word[1:]))
        for word in options
    )


def _wrapper_options(name: str, words: list[str], i: int) -> tuple[int, bool]:
    """Skip a wrapper's options and leading operands from words[i] (I8)."""
    value_flags, flags, operands = OPTION_WRAPPERS[name]
    unknown = False
    while i < len(words) and name == "nice" and RE_NICE_ADJUST.match(words[i]):
        i += 1
    letters = {f[1] for f in value_flags if len(f) == 2}  # short options taking a value
    while i < len(words) and words[i].startswith("-") and words[i] != "--":
        word = words[i]
        flag = word.split("=", 1)[0]
        if word.startswith("--") or len(word) == 2:
            unknown |= flag not in value_flags | flags
            i += 2 if "=" not in word and flag in value_flags else 1
            continue
        # a bundle (`-vk 1`, `-o0`, `-Eu dev`): the first value option takes the rest
        # of the word, or the next word when it ends the bundle
        at = next((n for n, ch in enumerate(word[1:], 2) if ch in letters), None)
        unknown |= any(f"-{ch}" not in value_flags | flags for ch in word[1 : at or None])
        i += 2 if at is not None and at == len(word) else 1
    i += 1 if i < len(words) and words[i] == "--" else 0
    if name == "flock" and i == len(words) - 1 and words[i].isdigit():
        return len(words), unknown  # `flock FD`: locks a descriptor, runs nothing
    return min(i + operands, len(words)), unknown


def _wrapper_body(name: str, args: list[str]) -> str | None:
    """The command string of `flock [opts] FILE -c CMD` and `script [opts] -c CMD`."""
    if name not in ("flock", "script"):
        return None
    value_flags = OPTION_WRAPPERS["flock"][0] if name == "flock" else SCRIPT_VALUE_FLAGS
    letters = {f[1] for f in value_flags if len(f) == 2}  # short options taking a value
    operand, i = False, 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            break
        if arg.startswith("--"):
            body, i = _long_option(args, i, value_flags)
            if body is not None:
                return body
            continue
        if len(arg) > 1 and arg[0] == "-":  # a short-option bundle
            kind, rest = _short_bundle(arg, letters)
            if kind == "c":
                return rest if rest else (args[i + 1] if i + 1 < len(args) else None)
            i += 2 if kind == "value" and not rest else 1
            continue
        if not arg.startswith("-"):
            if operand or name == "script":
                break  # flock: the command after FILE; script: its log file
            operand = True
        i += 1
    return None


def _long_option(args: list[str], i: int, value_flags: frozenset[str]) -> tuple[str | None, int]:
    """(the command of `--command CMD` / `--command=CMD`, else None; the next index) for
    the long option args[i]. `--timeout 5`: the next word is its value, not an operand."""
    arg = args[i]
    if arg == "--command":
        return (args[i + 1] if i + 1 < len(args) else None), i + 2
    if arg.startswith("--command="):
        return arg.split("=", 1)[1], i + 1
    return None, i + (2 if "=" not in arg and arg in value_flags else 1)


def _short_bundle(arg: str, value_letters: set[str]) -> tuple[str, str]:
    """(kind, attached text) of a short-option bundle such as `-qc'cmd'` or `-w5`:
    kind "c" (the command option), "value" (an option taking a value) or "flags"."""
    for idx, ch in enumerate(arg[1:], start=2):
        if ch == "c":
            return "c", arg[idx:]
        if ch in value_letters:
            return "value", arg[idx:]
    return "flags", ""


def strip_wrappers(words: list[str]) -> list[str]:
    """Drop env assignments and transparent wrappers (env, command, uv run, …)."""
    return strip_wrappers_checked(words)[0]


def _env_chdir(wrappers: list[str]) -> str | None:
    """The directory `env -C DIR` / `env --chdir[=]DIR` runs the command from, given the
    wrapper words strip_wrappers_checked dropped; None when no env moves it. Within one
    env the last -C wins; a nested env's directory is relative to the outer one."""
    chdir: str | None = None
    outer: str | None = None  # where the current env starts from
    in_env, i = False, 0
    while i < len(wrappers):
        word = wrappers[i]
        moved = None
        if os.path.basename(word) == "env":
            in_env, outer = True, chdir
        elif in_env and word in ENV_VALUE_FLAGS:
            if word in ("-C", "--chdir") and i + 1 < len(wrappers):
                moved = wrappers[i + 1]
            i += 1  # its value
        elif in_env and word.startswith("--chdir="):
            moved = word.split("=", 1)[1]
        elif in_env and word.startswith("-C"):
            moved = word[2:]
        elif not word.startswith("-") and not RE_ASSIGNMENT.match(word):
            in_env = False  # the next wrapper
        if moved is not None:  # within one env the last -C wins
            chdir = moved if outer is None else os.path.join(outer, moved)
        i += 1
    return chdir


# ── Bash guard: analysis ─────────────────────────────────────────────────────


@dataclass
class Findings:
    commits: bool = False
    publishes: bool = False  # merge / PR: attribution applies
    mentions_protected: bool = False
    warnings: dict[str, str] = field(default_factory=dict)  # I8: one per operation

    def merge(self, other: Findings) -> None:
        self.commits |= other.commits
        self.publishes |= other.publishes
        self.warnings.update(other.warnings)


GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
ANY_ARG_VERBS = {
    "rm",
    "rmdir",
    "unlink",
    "shred",
    "truncate",
    "touch",
    "mkdir",
    "chmod",
    "chown",
    "chgrp",
    "tee",
    "mv",
}
DESTRUCTIVE_VERBS = {"rm", "rmdir", "shred", "mv", "unlink"}
DEST_ARG_VERBS = {"cp", "install", "ln", "rsync"}
# Issue #134: the only options a removal of a declared file (or of a directory it left
# empty) may carry. Anything else (recursive, directories, interactive, …) is checked
# as before.
REMOVAL_FLAGS: dict[str, tuple[frozenset[str], str]] = {
    "rm": (frozenset({"-f", "--force", "-v", "--verbose"}), "fv"),
    "rmdir": (frozenset({"-v", "--verbose", "--ignore-fail-on-non-empty"}), "v"),
    "git rm": (frozenset({"-f", "--force", "-q", "--quiet"}), "fq"),
    "mv": (frozenset({"-f", "--force", "-v", "--verbose"}), "fv"),
}
# git variables that change which files a pathspec names, or which repository.
GIT_PATHSPEC_VARS = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_ICASE_PATHSPECS", "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS", "GIT_LITERAL_PATHSPECS",
)  # fmt: skip
GIT_PATH_SUBS = frozenset({"checkout", "restore", "rm", "mv", "clean"})
# Issue #162: directories of protected state below the protected roots. An unresolved
# spelling that ends in one of them (or in an ancestor) is refused for a destructive
# operation, like the static spelling.
STATE_DIRS = (
    "progress/review_history",
    "progress/oracle_migrations",
    "progress/project_items",
    ".git",
    ".git/harness-*",
)
RE_DYNAMIC_PART = re.compile(r"\$\{[^}]*\}|\$\([^)]*\)|`[^`]*`|\$[A-Za-z_][A-Za-z0-9_]*|\$.")
INPLACE_VERBS = {"sed", "perl"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
INTERPRETERS = re.compile(r"^(python[0-9.]*|perl|ruby|node|deno|php|[gmn]?awk)$")
AWKS = re.compile(r"^[gmn]?awk$")  # their stdin is data, never their program
RE_INPLACE_FLAG = re.compile(r"^(-[a-zA-Z]*i.*|--in-place.*)$")
RE_MENTIONS_STATE = (
    r"tests/acceptance|progress/(plan_review|review|phase_review|roadmap_review|stack_review|releases_review"
    r"|acceptance_|plan_"
    r"|pr_|legacy_inventory|issue_review|issue_draft_review|verdict_|review_history\b"
    r"|task_review|task_close|phase_close|task_flow_legacy"
    r"|issue_migrations_|task_migrations_|oracle_migrations\b|project_items\b|close_"
    r"|[^/\s'\"]*\.sha256)|\.harness\b"
    r"|\.git/harness-"
    r"|harness-checks\b"  # as git names it: $(git rev-parse --git-path harness-checks)
)
RE_WRITE_CALL = re.compile(
    r"\b(write|write_text|write_bytes|unlink|remove|rename|replace|rmtree|truncate|chmod|"
    r"makedirs|mkdir|touch|copy|copyfile|copy2|move|symlink|rmdir)\b"
    r"|open\([^)]*,\s*['\"][rbt]*[wax+][rbtwax+]*['\"]"  # a whole mode string: 'w', 'rb+'
    r"|open\([^)]*,\s*['\"](?:>>?|\+<)"  # perl: open(F, ">path"), open(F, '>', $p)
    r"|\.open\(|\bmode\s*="  # Path(p).open(...), open(p, mode=…)
    # Node fs (also the Sync and promise forms)
    r"|\b(writeFile|appendFile|createWriteStream|rm|unlink|rename|copyFile|cp|symlink|mkdir"
    r"|chmod|truncate|rmdir)(Sync)?\s*\("
)
# A line with nothing in it that Bash expands or that the lexer may split otherwise: words
# of plain characters and quoted text (no `$` nor backtick in double quotes), `>` to such a
# word and `&&`, `||`, `|`, `;` or newlines. No here-doc, `<`, `( … )`, `&`, glob or brace;
# a line continuation only between two words, after a blank. A `cd` only first, to a plain
# absolute path without `..` (links): it fails only if the directory is not there.
_WORD = r"""(?:[A-Za-z0-9_./,:=@%+-]|'[^']*'|"(?:[^"\\$`]|\\[^\n])*")+"""
_BLANK = r"[ \t]+(?:\\\n[ \t]*)?"
_REDIRECT = rf"[0-9]?>>?[ \t]*{_WORD}|[0-9]?>&[0-9]"
_COMMAND = rf"(?!cd[ \t]){_WORD}(?:[ \t]+(?:{_REDIRECT})|{_BLANK}{_WORD})*"
_CD = r"""cd[ \t]+(?P<quote>['"]?)(?:/(?!\.\.)[A-Za-z0-9_.,:=@%+-]*)+(?P=quote)[ \t]*(?:&&|[;\n])"""
RE_LITERAL_LINE = re.compile(
    rf"[ \t\n]*(?:{_CD}[ \t\n]*)?"
    rf"{_COMMAND}(?:[ \t]*(?:&&|\|\||[|;\n])[ \t\n]*{_COMMAND})*[ \t\n;]*"
)
# Harness scripts that run a program named in their arguments (`--hook PROGRAM`).
PROGRAM_STARTERS = frozenset({"_session_launch.py"})
# Unmatched glob targets (I3b B) are matched lexically against these templates, one
# fnmatch pattern per component; `**` spans any number of components. Keep in sync with
# RE_CODEX_OWNED / classify / HARNESS_ENTRIES.
PROTECTED_TEMPLATES = (
    *(
        f"progress/{n}_*.md"
        for n in (
            "plan_review",
            "review",
            "phase_review",
            "issue_review",
            "task_review",
            "task_close",
            "phase_close",
        )
    ),
    "progress/task_flow_legacy_*.json",
    "progress/roadmap_review.md",
    "progress/stack_review.md",
    "progress/releases_review.md",
    "progress/issue_draft_review.md",
    "progress/legacy_inventory_review.md",
    "progress/legacy_inventory.json",
    "progress/oracle_contract_review.md",
    "progress/oracle_baseline.json",
    "progress/config_contract_review.md",
    "progress/contract_baseline.json",
    "progress/review_history/**",
    "progress/pr_*.md",
    "progress/issue_migrations_*.json",
    "progress/task_migrations_*.json",
    "progress/oracle_migrations/**",
    "progress/project_items/**",
    "progress/*.sha256",
    "progress/close_*.msg",
    ".git/harness-*/**",
    ".git",
    ".harness/**",
    "**/tests/acceptance/**",
)

SEALERS: dict[str, frozenset[str]] = {
    "review_with_codex.sh": frozenset({"seal"}),
    "_guard.py": frozenset({"seal"}),
    "legacy_inventory.sh": frozenset({"create", "review", "seal"}),
    "_legacy.py": frozenset({"create", "review", "seal"}),
    "_verdict.py": frozenset({"begin", "commit", "abort", "receipt"}),
    # Code-gate attempt records (issue #39): written only by review_with_codex.sh code.
    "_gate_run.py": frozenset({"record", "approve", "drop"}),
    # I4b (issue #65): the baseline, its contract reseal and the plan gate's red record.
    "_oracle.py": frozenset(
        {
            "baseline-create",
            "baseline-seal",
            "contract-review",
            "contract-approve",
            "red-record",
            "red-drop",
            # What a rejected re-plan left as the oracle (fly-in 3.4.5).
            "replan-record",
        }
    ),
    "_migrate_replan.py": frozenset({"put-back"}),
    # I5 (issue #66): the verification contract baseline and its reseal.
    "_contract.py": frozenset(
        {"baseline-create", "baseline-seal", "contract-review", "contract-approve"}
    ),
    # The output of the green check that later steps reuse: only run_check.sh saves it.
    "_green_seal.py": frozenset({"write"}),
    # Attempt ledger (issue #46): an attempt is begun/ended only by the harness step, so
    # Claude cannot reset the budget. `budget` and the read-only next action stay open.
    "_resume.py": frozenset({"begin", "end"}),
    # Releases (docs/design/releases.md): the human-run activation and install record,
    # the release plan's seal, and `consolidate --apply` (SEAL_WITH_FLAG); the
    # consolidation dry-run, `due` and the release plan's ready/check stay open.
    "_changelog.py": frozenset({"activate", "install"}),
    "_releases.py": frozenset({"seal"}),
    # Only with a flag (SEAL_WITH_FLAG): the changelog activation, and --link /
    # --migrate-links, which point every harness link (hooks included) at a toolkit, and
    # --migrate-skills, which replaces .claude/skills.
    "install.sh": frozenset(),
    "_migrate_skills.py": frozenset({"convert", "undo"}),
    # The proposal of checks: Claude only gets one with `make checks-propose` as it is (no
    # PATH with another codex), and only the human brings an answer or applies it.
    "_checks_propose.py": frozenset({"propose", "import"}),
    "_checks_apply.py": frozenset({"apply"}),
}
# A subcommand that seals only with one of these flags, anywhere after it ("" = no
# subcommand).
SEAL_WITH_FLAG: dict[str, tuple[str, frozenset[str]]] = {
    "_changelog.py": ("consolidate", frozenset({"--apply"})),
    "install.sh": (
        "",
        frozenset({"--changelog", "--link", "--migrate-links", "--migrate-skills"}),
    ),
}


# Scripts whose sealing subcommand counts anywhere in the call, not only first (review
# rel1rev #1): their main() is strict, but the guard stays fail-closed on the order.
SEAL_ANYWHERE = frozenset({"_changelog.py", "_migrate_skills.py"})


def _seals(script: str, tail: list[str], unknown: frozenset[str] = frozenset()) -> bool:
    """`script tail…` is a sealing call of a SEALERS script. A word of `unknown` (a
    substitution, an operand xargs or find supplies) where the sealing subcommand or
    flag may stand counts as one: fail closed."""
    sub, flags = SEAL_WITH_FLAG.get(script, ("\0", frozenset()))
    anywhere = script in SEAL_ANYWHERE
    if unknown.intersection(tail if anywhere or flags else tail[:1]):
        return True
    if flags.intersection(tail) and (not sub or (sub in tail if anywhere else tail[:1] == [sub])):
        return True
    if anywhere:
        return any(arg in SEALERS[script] for arg in tail)
    return bool(tail) and tail[0] in SEALERS[script]


PY_NOVALUE_FLAGS = frozenset("bBdEhiIOPqsSuvVx?R")
PY_VALUE_FLAGS = frozenset("XW")
PY_LONG_VALUE_FLAGS = frozenset({"--check-hash-based-pycs"})
PY_LONG_FLAGS = frozenset({"--help", "--version", "--help-env", "--help-xoptions", "--help-all"})


def _py_short(arg: str) -> tuple[str, str]:
    """Classify one combined short-flag token (`-IBm_legacy`).

    Returns (kind, rest): kind is "m"/"c" (rest = attached value, may be empty),
    "value" (an X/W flag; rest = attached value), "flags" or "unknown"."""
    for j, ch in enumerate(arg[1:], start=1):
        if ch in ("m", "c"):
            return ch, arg[j + 1 :]
        if ch in PY_VALUE_FLAGS:
            return "value", arg[j + 1 :]
        if ch not in PY_NOVALUE_FLAGS:
            return "unknown", ""
    return "flags", ""


def _py_long(arg: str) -> int:
    """Tokens a long python option consumes, or 0 if it is unknown."""
    key = arg.split("=", 1)[0]
    if key in PY_LONG_VALUE_FLAGS:
        return 1 if "=" in arg else 2
    return 1 if key in PY_LONG_FLAGS else 0


def _python_module(args: list[str]) -> tuple[str | None, list[str], bool]:
    """Parse python's options as CPython does: return (module of -m, its args, unsure).

    Short flags may be combined (`-IBm_legacy`); `m` takes the rest of the token or the
    next one; `X`/`W` take a value likewise. An unknown flag makes the result unsure."""
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-", "--") or not arg.startswith("-"):
            return None, [], False  # a script, stdin, or end of options
        if arg.startswith("--"):
            step = _py_long(arg)
            if not step:
                return None, [], True
            i += step
            continue
        kind, rest = _py_short(arg)
        if kind == "unknown":
            return None, [], True
        if kind in ("m", "c"):
            if not rest and i + 1 >= len(args):
                return None, [], False
            value, tail = (rest, args[i + 1 :]) if rest else (args[i + 1], args[i + 2 :])
            return (value, tail, False) if kind == "m" else (None, [], False)
        i += 2 if kind == "value" and not rest else 1
    return None, [], False


def _runs_sealer(text: str, command: bool) -> bool:
    """`text` (a command line, else code) loads or runs a harness sealer."""
    if RE_SEALER_IMPORT.search(text):
        return True
    if command and RE_SEALER_MODULE_ARG.search(text):
        return True
    return bool(RE_SEALER_SCRIPT.search(text)) and (command or bool(RE_EXEC.search(text)))


def _runs_delegator(text: str, command: bool) -> str | None:
    """The delegator `text` (a command line, else code) runs, if any."""
    found = RE_DELEGATOR.search(text)
    if found is None or not (command or RE_EXEC.search(text)):
        return None
    return found.group(1)


def _sealer_names(word: str) -> list[str]:
    """The SEALERS scripts a word runs: its basename, or each one its glob matches
    (`_change?og.py`, `review_with_codex*.sh`)."""
    base = os.path.basename(word)
    if base in SEALERS:
        return [base]
    if re.search(r"[*?\[]", base):
        return [name for name in SEALERS if fnmatch.fnmatchcase(name, base)]
    return []


def _is_seal(name: str, args: list[str], unknown: frozenset[str] = frozenset()) -> bool:
    """A sealing command, run directly, through a shell/python or as `python -m`: `seal` of
    review_with_codex.sh or _guard.py, and `create|review|seal` of the legacy
    inventory (legacy_inventory.sh / _legacy.py; `verify` stays allowed). `unknown`:
    words whose value the guard cannot know (see _seals)."""
    if scripts := _sealer_names(name):
        return any(_seals(script, args, unknown) for script in scripts)
    if name.startswith("python") and INTERPRETERS.match(name):
        module, tail, unsure = _python_module(args)  # python -IBm_legacy seal
        if unsure and RE_SEALER_ANYWHERE.search(" ".join(args)):  # also -m_legacy
            return True  # fail-closed: an unknown python flag may hide the module form
        script = f"{module.rpartition('.')[2]}.py" if module is not None else ""
        if script in SEALERS:  # also a dotted name: python -m lib._verdict
            return _seals(script, tail, unknown)
    if name in SHELLS or INTERPRETERS.match(name):
        return any(
            _seals(script, args[i + 1 :], unknown)
            for i, a in enumerate(args)
            for script in _sealer_names(a)
        )
    return False


RE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
XARGS_OPERAND = "__XARGS_OPERAND__"  # never assigned: an operand xargs reads from stdin
XARGS_VALUE_FLAGS = frozenset({"-n", "-L", "-s", "-d", "-E", "-P", "-a"})
XARGS_LONG_VALUE_FLAGS = frozenset(
    {"--arg-file", "--delimiter", "--max-args", "--max-lines", "--max-chars", "--max-procs",
     "--eof", "--process-slot-var"}
)  # fmt: skip


def _inplace_files(args: list[str]) -> list[str]:
    """The files `sed -i` / `perl -i` edit: the operands, minus the script. The script is
    the value of -e/-f (or --expression/--file), or else the first operand."""
    files: list[str] = []
    script_given, i = False, 0
    while i < len(args):
        arg = args[i]
        if arg in ("-e", "-f", "--expression", "--file"):
            script_given, i = True, i + 2
            continue
        if arg.startswith(("--expression=", "--file=")):
            script_given, i = True, i + 1
            continue
        if re.match(r"-[a-zA-Z]*[ef]", arg):
            # a bundle ending in e/f (`-pie`) takes the next word; `-eSCRIPT` carries it.
            # `-ie` (GNU sed: suffix "e") is read as a script too: stricter, never looser.
            script_given = True
            i += 2 if re.fullmatch(r"-[a-zA-Z]*[ef]", arg) else 1
            continue
        if not arg.startswith("-"):
            files.append(arg)
        i += 1
    return files if script_given else files[1:]


def _shell_body(args: list[str]) -> int | None:
    """Index of the command string of `bash|sh|… [options] -c… string`, or None.
    `c` may sit in any short-flag bundle (`-lc`, `-ec`, `-xc`, `-e -c`)."""
    has_c, i = False, 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            i += 1
            break
        if arg in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            i += 2
        elif arg.startswith("--"):
            i += 1
        elif len(arg) > 1 and arg[0] in "-+":
            has_c |= arg[0] == "-" and "c" in arg[1:]
            i += 1
        else:
            break
    return i if has_c and i < len(args) else None


def _xargs_options(args: list[str]) -> tuple[int, str | None]:
    """(index of the verb, replacement string of -I/-i/--replace or None)."""
    i, replace = 0, None
    while i < len(args) and args[i].startswith("-"):
        arg = args[i]
        if arg == "--":
            return i + 1, replace
        if arg.startswith("-I"):
            replace = arg[2:] or (args[i + 1] if i + 1 < len(args) else "")
            i += 1 if arg[2:] else 2
        elif arg.startswith("-i") or arg.startswith("--replace"):
            replace = (arg[2:] if arg.startswith("-i") else arg.partition("=")[2]) or "{}"
            i += 1
        elif arg in XARGS_VALUE_FLAGS or (arg in XARGS_LONG_VALUE_FLAGS and "=" not in arg):
            i += 2
        else:
            i += 1
    return i, replace


# ── Unmatched globs: lexical matching against protected / harness names (I3b B) ──


def _glob_tokens(pattern: str) -> list[str]:
    tokens, i = [], 0
    while i < len(pattern):
        if pattern[i] == "[":
            end = pattern.find("]", i + 2)
            if end > 0:
                tokens.append(pattern[i : end + 1])
                i = end + 1
                continue
        tokens.append(pattern[i])
        i += 1
    return tokens


def _token_meet(a: str, b: str) -> bool:
    if a == "?" or b == "?" or (a.startswith("[") and b.startswith("[") and len(a) > 1):
        return True
    if a.startswith("[") and len(a) > 1:
        return fnmatch.fnmatchcase(b, a)
    if b.startswith("[") and len(b) > 1:
        return fnmatch.fnmatchcase(a, b)
    return a == b


def _glob_meet(a: str, b: str) -> bool:
    """Some string matches both fnmatch patterns `a` and `b` (one path component)."""
    ta, tb = _glob_tokens(a), _glob_tokens(b)

    @cache
    def go(i: int, j: int) -> bool:
        if i == len(ta) and j == len(tb):
            return True
        if i < len(ta) and ta[i] == "*":
            return go(i + 1, j) or (j < len(tb) and go(i, j + 1))
        if j < len(tb) and tb[j] == "*":
            return go(i, j + 1) or (i < len(ta) and go(i + 1, j))
        if i == len(ta) or j == len(tb):
            return False
        return _token_meet(ta[i], tb[j]) and go(i + 1, j + 1)

    return go(0, 0)


def _path_meet(parts: tuple[str, ...], template: tuple[str, ...]) -> bool:
    """A path matching the pattern components `parts` can match `template` (`**` in the
    template spans any number of components)."""

    @cache
    def go(i: int, j: int) -> bool:
        if j == len(template):
            return i == len(parts)
        if template[j] == "**":
            return go(i, j + 1) or (i < len(parts) and go(i + 1, j))
        return i < len(parts) and _glob_meet(parts[i], template[j]) and go(i + 1, j + 1)

    return go(0, 0)


@cache
def _template_parts(template: str) -> tuple[str, ...]:
    return tuple(template.split("/"))


def _protected_templates() -> tuple[str, ...]:
    dirs = src_dirs()
    sources = (
        tuple(f"{d}/**" for d in dirs)
        if dirs is not None
        else tuple(f"**/{d}/**" for d in DEFAULT_SRC_DIRS)
    )
    changelog = CHANGELOG_TEMPLATES if changelog_protected() else ()
    return (*PROTECTED_TEMPLATES, *changelog, CONFIG_FILE, *sources)


def _harness_templates() -> tuple[str, ...]:
    return (*(f"{e}/**" for e in HARNESS_ENTRIES), f"{NOTICES}*/**")


def _executed_harness(command: str, depth: int = 0) -> list[str]:
    """Spellings of harness paths the line runs as a command or as a script operand
    of a shell/interpreter, including inside `$(…)`."""
    found: list[str] = []
    if depth > 4:
        return found
    for cmd in _shell.split(command):
        for word in (*cmd.words, *cmd.out_targets, *cmd.in_targets):
            for part in word.parts:
                if part.kind in (_shell.CMD, _shell.PROC):
                    found += _executed_harness(part.text, depth + 1)
        words = strip_wrappers([w.raw for w in cmd.words if not RE_ASSIGNMENT.match(w.raw)])
        if not words:
            continue
        name = os.path.basename(words[0])
        if name in SHELLS or INTERPRETERS.match(name):
            script = _script_operand(name, words[1:])
            runs = [script] if script is not None else []
        else:
            runs = [words[0]]
        found += [w for w in runs if _mentions_harness(w)]
    return found


def _script_operand(name: str, args: list[str]) -> str | None:
    """The script file a shell or interpreter runs, past its options; None for
    `-c`/`-m`/stdin or options the guard cannot parse."""
    if name in SHELLS:
        return _shell_script(args)
    if name.startswith("python"):
        return _python_script(args)
    return args[0] if args and not args[0].startswith("-") else None


def _shell_script(args: list[str]) -> str | None:
    if _shell_body(args) is not None:
        return None
    i = 0
    while i < len(args) and args[i][:1] in "-+" and args[i] != "--":
        if args[i].startswith("-") and "n" in args[i][1:] and not args[i].startswith("--"):
            return None  # -n: syntax check only, nothing runs
        i += 2 if args[i] in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file") else 1
    i += 1 if i < len(args) and args[i] == "--" else 0
    return args[i] if i < len(args) else None


def _python_script(args: list[str]) -> str | None:
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-h", "-?", "--help", "--help-all", "-V", "--version"):
            return None  # prints and exits: the script never runs
        if arg == "--" or not arg.startswith("-"):
            script = i + 1 if arg == "--" else i
            return args[script] if script < len(args) else None
        step = _py_long(arg) if arg.startswith("--") else 0
        kind, rest = ("long", "") if step else _py_short(arg)
        if arg == "-" or kind in ("c", "m", "unknown") or (arg.startswith("--") and not step):
            return None
        i += step or (2 if kind == "value" and not rest else 1)
    return None


def _mask_executed(text: str, executed: list[str]) -> str:
    """Blank one whole-word occurrence of `text` per executed harness path. Any other
    occurrence (an argument, a string) still counts as a mention."""
    for spelled in executed:
        text = re.sub(rf"(?<![\w./-]){re.escape(spelled)}(?![\w./-])", " ", text, count=1)
    return text


class _Subshells:
    """`(cd ../b && git log); make`: what a subshell changes ends with it. Only with marks
    of a pair, or strictly; without them its `cd` still counts for the rest of the line, as
    before. A `)` that closes a `case` pattern looks the same: such a line is not followed
    either."""

    def __init__(self, analyzer: BashAnalyzer, commands: list[_shell.Command]) -> None:
        self.analyzer = analyzer
        cases = any(c.words and c.words[0].raw == "case" for c in commands)
        self.on = (pair() is not None or analyzer.strict) and not cases
        self.saved: list[tuple[int, Frame]] = []  # each open subshell, the frame outside it

    def enter(self, subshell: tuple[int, ...]) -> None:
        if not self.on:
            return
        while tuple(n for n, _ in self.saved) != subshell[: len(self.saved)]:
            self.analyzer.frame = self.saved.pop()[1]
        for number in subshell[len(self.saved) :]:
            self.saved.append((number, self.analyzer.frame))
            self.analyzer.frame = self.analyzer.frame.child(everything=True)


class BashAnalyzer:
    """Walks the simple commands of one Bash call, tracking `cd` and variables per shell
    frame (I3b), and raises Blocked."""

    def __init__(self, command: str) -> None:
        self.raw = command
        self.frame = Frame(ROOT)
        self.found = Findings()
        self._dynamic: set[str] = set()  # spellings of the current command's dynamic words
        self._stdin: list[str] = []  # here-doc / here-string bodies of the current command
        self._stdin_expands: list[bool] = []  # per body: Bash expands `$…` in it
        self._stdin_code: str | None = None  # the stdin code _python_code returned
        self._in_files: list[str] = []  # the current command's `<` input files, as spelled
        # I8: git config set earlier on this line (key -> value; None: unknown value)
        self._git_config: dict[str, str | None] = {}
        # I8: a script read for its commits keeps going past a blocked write
        self.lenient = False
        self._wrapped_cwd = False  # the current command runs where a wrapper put it
        self._git_config_files: set[str] = set()  # `git config -f FILE` writes (I8)
        self._written: set[Path] = set()  # write targets of earlier commands on this line
        self._via_operands = False  # the git call runs with paths xargs / find -exec add
        self._wrapped = False  # the current command runs under a wrapper (env, command, …)
        self._expanded: set[str] = set()  # the current command's words made by expansion
        self._unquoted: set[str] = set()  # those of them that Bash splits at their blanks
        self._braced: set[str] = set()  # the current command's words with a `{` out of quotes
        # A second reading of a line of RE_CHECKS_LINE, which only adds what it refuses: what
        # follows a shell word (`then rm x`) and the here-doc of a shell are commands too.
        self.strict = False
        self._env_set = False  # `env X=y` before the command, or before the shell it is in
        self._cwd_moved = False  # a `cd` / `pushd` ran on this line (see _sure_path)
        # a literal line, of `cd DIR` and `python3 ARG…` alone up to the current command:
        # nothing changed the shell or what `python3` is
        self._all_plain = RE_LITERAL_LINE.fullmatch(command) is not None
        self._sure_cd = True  # with a pair: every `cd` of the line surely runs
        self._wrappers: list[str] = []  # the words before the current command (env, X=y)
        self._assigned = False  # `X+=y` / `X[0]=y` on this line (RE_OTHER_ASSIGNMENT)

    @property
    def cwd(self) -> Path:
        return self.frame.cwd

    @cwd.setter
    def cwd(self, value: Path) -> None:
        self.frame.cwd = value

    def run(self, command: str | None = None, depth: int = 0) -> Findings:
        if depth > 4:
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd="deeply nested shell"))
        text = self.raw if command is None else command
        lexer = _shell.Lexer(text)
        commands, misread = lexer.run(), lexer.unsure
        cut = command is not None and _shell.RE_UNSURE_BODY.search(command) is not None
        if misread or cut:
            self._lenient_call(self._unfollowed)
        self._lenient_call(
            partial(self._hidden_make, text, commands, misread or lexer.mispaired, cut)
        )
        subshells = _Subshells(self, commands)
        sure = self._sure_cd
        self._sure_cd = sure and _parallel_guard.sure_cd(text)
        for simple in commands:
            subshells.enter(simple.subshell)
            if simple.whole is not None:
                self._lenient_call(partial(self._whole, simple.whole, depth))
            self._lenient_call(partial(self._simple, simple, depth))
        subshells.enter(())
        self._sure_cd = sure
        return self.found

    def _whole(self, simple: _shell.Command, depth: int) -> None:
        """A command that a `&>FILE` splits, as Bash runs it: judged besides its pieces, in
        a frame of its own, so that it only adds what it refuses."""
        saved = self.frame
        self.frame = saved.child(everything=True)
        try:
            self._simple(simple, depth)
        finally:
            self.frame = saved

    def _lenient_call(self, call: Callable[[], None]) -> None:
        """Run one analysis step; a lenient analyser skips a step's write block."""
        try:
            call()
        except Refused:
            raise  # a sealing call or delegated execution: never skipped
        except Blocked:
            if not self.lenient:
                raise

    def _unfollowed(self) -> None:
        """Fail closed like D1: a construct the lexer may misread, on a call that names
        a protected or harness path."""
        what = "shell construct the guard cannot follow"
        self._pair_unresolved(what, self.raw, target=False)
        if _mentions_harness(_mask_executed(self.raw, _executed_harness(self.raw))):
            raise Blocked(MSG_HARNESS.format(target=what))
        if _mentions_protected(self.raw):
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd=what))

    def _nested(self, body: str, depth: int, everything: bool, cwd: Path | None = None) -> None:
        """Analyse `body` in its own frame: its `cd` and assignments do not leak."""
        saved, dynamic, stdin = self.frame, self._dynamic, (self._stdin, self._stdin_expands)
        expanded, unquoted, env_set = self._expanded, self._unquoted, self._env_set
        braced = self._braced
        self.frame = saved.child(everything or self.strict)  # PATH is exported already
        if cwd is not None:
            self.frame.cwd, self.frame.cwd_dynamic = cwd, False
        try:
            self.run(body, depth + 1)
        finally:
            self.frame, self._dynamic, (self._stdin, self._stdin_expands) = saved, dynamic, stdin
            self._expanded, self._unquoted, self._env_set = expanded, unquoted, env_set
            self._braced = braced

    def _word(self, word: _shell.Word, depth: int) -> tuple[str, bool]:
        """(text, dynamic): the word expanded in the current frame. Substitutions are
        analysed as nested commands; a dynamic word keeps its spelling."""
        text: list[str] = []
        dynamic = False
        for part in word.parts:
            if part.kind in (_shell.LIT, _shell.QUOTED):
                text.append(part.text)
            elif part.kind == _shell.VAR:
                value = self.frame.lookup(part.text) if part.text else None
                dynamic |= value is None
                text.append("" if value is None else value)
            else:  # CMD / PROC: substitutions see every variable of the parent (C)
                self._nested(part.text, depth, everything=True)
                known = self._pair_known(part.text)
                dynamic |= known is None
                text.append(known or "")
        return (word.raw, True) if dynamic else ("".join(text), False)

    def _words(
        self, simple: _shell.Command, depth: int, frame: Frame
    ) -> tuple[list[str], set[str], dict[str, str | None]]:
        """(words, dynamic spellings, prefix assignments). Prefix assignments go to a
        temporary frame that the rest of the command (and its children) sees."""
        words: list[str] = []
        dynamic: set[str] = set()
        prefix: dict[str, str | None] = {}
        for word in simple.words:
            text, is_dynamic = self._word(word, depth)
            if word.is_proc:  # <(…) / >(…) operand: a nested command, not a file
                continue
            if not words and RE_ASSIGNMENT.match(word.raw):
                name, _, value = (word.raw if is_dynamic else text).partition("=")
                prefix[name] = None if is_dynamic else value
                if self.frame is frame:  # later prefix words see it (`D=x F=$D/y cmd`)
                    self.frame = frame.child(everything=True)
                self.frame.vars[name] = prefix[name]
                self.frame.exported.add(name)
            else:
                words.append(text)
                if is_dynamic:
                    dynamic.add(text)
                braces = any(part.kind == _shell.LIT and "{" in part.text for part in word.parts)
                if braces and not RE_BRACED_SET.fullmatch(word.raw):
                    self._braced.add(text)
                if any(part.kind not in (_shell.LIT, _shell.QUOTED) for part in word.parts):
                    self._expanded.add(text)  # a variable's value: it may be a skipped one
                    if re.search(r"[$`]", RE_DOUBLE_QUOTED.sub("", word.raw)):
                        self._unquoted.add(text)  # Bash splits it in words
        if self.strict:
            words = _parallel_guard.uv_run(words, UV_RUN_VALUE_FLAGS)
        return words, dynamic, prefix

    def _targets(self, simple: _shell.Command, depth: int) -> list[tuple[str, bool]]:
        """Expanded output targets; `> >(cmd)` is analysed as a command, not a file."""
        for word in simple.in_targets:
            self._word(word, depth)
        targets = [(word, self._word(word, depth)) for word in simple.out_targets]
        return [expanded for word, expanded in targets if not word.is_proc]

    def _past_keywords(self, simple: _shell.Command) -> _shell.Command:
        """Strict: the command after shell words, without the words of a line continuation."""
        if not self.strict:
            return simple
        words = [word for word in simple.words if word.parts]
        first = next(
            (i for i, w in enumerate(words) if w.raw not in _parallel_guard.KEYWORDS), len(words)
        )
        return replace(simple, words=words[first:])

    def _simple(self, simple: _shell.Command, depth: int) -> None:
        frame = self.frame
        simple = self._past_keywords(simple)
        first = simple.words[0].raw if len(simple.words) > 1 else ""
        self._all_plain &= depth == 0 and first in ("cd", "python3")
        self._expanded, self._unquoted, env_set = set(), set(), self._env_set
        self._braced = set()
        words, dynamic, prefix = self._words(simple, depth, frame)
        if self._all_plain and first == "cd":  # the path as written: does the `cd` work?
            self._all_plain = os.path.isdir(words[1]) and os.access(words[1], os.X_OK)
        targets = self._targets(simple, depth)
        if not words:  # a plain assignment statement: it stays in this shell
            self.frame = frame
            frame.vars.update(prefix)
        self._dynamic = dynamic | {t for t, d in targets if d}
        self._stdin = simple.stdin
        self._stdin_expands = simple.stdin_expands
        self._in_files = [word.raw for word in simple.in_targets]
        for body, expands in zip(simple.stdin, simple.stdin_expands, strict=True):
            for inner in _shell.substitutions(body) if expands else ():
                self._nested(inner, depth, everything=True)  # Bash runs them first
        try:
            for target, _ in targets:
                self._check(target, destructive=False)
            self._make_form(simple, words)
            words = self._pair_words(words, prefix)
            if words:
                stripped, unsure = strip_wrappers_checked(words)
                self._wrappers += words[: len(words) - len(stripped)]
                self._wrapped = len(stripped) != len(words)  # env/command/…: git env unknown
                self._wrapped_cwd = any(  # I8: a wrapper moved the command elsewhere
                    w.split("=", 1)[0] in WRAPPER_CHDIR or w.startswith("-C")
                    for w in words[: len(words) - len(stripped)]
                )
                # `-S'cmd'`: the opaque value starts inside the flag's word
                if unsure:
                    _opaque_wrapper(words)
                if stripped:
                    before = words[: len(words) - len(stripped)]
                    self._env_set |= any(RE_ASSIGNMENT.match(word) for word in before)
                    chdir = self._pair_chdir(before, _env_chdir(before))
                    self._command_in(chdir, stripped, depth)
        finally:
            self._env_set = env_set
            if self.frame is not frame:  # prefix assignments end with the command
                frame.cwd, frame.cwd_dynamic = self.frame.cwd, self.frame.cwd_dynamic
                self.frame = frame

    def _command_in(self, chdir: str | None, words: list[str], depth: int) -> None:
        """Analyse a command that `env -C DIR` runs from DIR; the shell stays put."""
        if chdir is None:
            self._command(words, depth)  # a `cd` here moves the shell itself
            return
        frame = self.frame
        cwd, cwd_dynamic = frame.cwd, frame.cwd_dynamic
        if chdir in self._dynamic:
            frame.cwd_dynamic = True
        else:
            frame.cwd_dynamic &= not os.path.isabs(os.path.expanduser(chdir))
            frame.cwd = resolve(chdir, cwd)
        try:
            self._command(words, depth)
        finally:
            frame.cwd, frame.cwd_dynamic = cwd, cwd_dynamic

    # ── the pair of parallel lines ───────────────────────────────────────────

    def _cwds(self) -> tuple[Path, ...]:
        return tuple(dict.fromkeys((self.cwd, *self.frame.visited)))

    def _pair_words(self, words: list[str], prefix: dict[str, str | None]) -> list[str]:
        """The command after shell words (`then rm x`), so that it is judged. Only with
        marks of a pair: without them the words stay as they are."""
        self._wrappers = [f"{name}={value}" for name, value in prefix.items() if value]
        if pair() is None:
            return words
        first = next((i for i, w in enumerate(words) if w not in _parallel_guard.KEYWORDS), None)
        return [] if first is None else _parallel_guard.uv_run(words[first:], UV_RUN_VALUE_FLAGS)

    def _pair_known(self, command: str) -> str | None:
        """What `$(pwd)` or `$(git rev-parse --show-toplevel)` prints, when it is known."""
        clone = pair()
        if clone is None or self.frame.cwd_dynamic:
            return None
        words = command.split()
        if words in (["pwd"], ["pwd", "-P"]):
            return str(self.cwd)
        in_top = self.cwd.is_relative_to(clone.top) and clone.other(self.cwd) is None
        if in_top and words == ["git", "rev-parse", "--show-toplevel"]:
            return str(clone.top)
        return None

    def _pair_cd(self, args: list[str]) -> list[str]:
        """The operand of `cd`, past its options; `-` is where the shell was before: if an
        earlier call left it there, it may be any worktree."""
        clone = pair()
        if clone is None:
            return args
        args = [a for a in args if a not in ("-P", "-L", "-e", "-@", "--")]
        if args != ["-"]:
            return args
        if self.frame.previous is None:
            self.frame.visited = (*self.frame.visited, *clone.trees)
            return ["."]
        return [str(self.frame.previous)]

    def _pair_spelled(self, target: str) -> Path | None:
        """Where `cd <target>` goes: Bash takes `..` off the spelling, links included."""
        if pair() is None:
            return None
        cwd, spelled = self.frame.logical or (self.cwd, self.cwd)
        base = spelled if cwd == self.cwd else self.cwd
        return Path(os.path.normpath(base / os.path.expanduser(target)))

    def _pair_chdir(self, wrappers: list[str], moved: str | None) -> str | None:
        """`uv run --directory DIR` runs the command there, from where `env -C` <moved> it.
        uv may also create or update the environment and the lock of that project."""
        clone = pair()
        if clone is None or not any(os.path.basename(w) == "uv" for w in wrappers):
            return moved
        named = {}
        for word, following in zip(wrappers, [*wrappers[1:], ""], strict=False):
            option, _, value = word.partition("=")
            if option in ("--directory", "--project"):
                named[option] = value or following
        upgrades = any(_parallel_guard.RE_UV_UPGRADES.fullmatch(w) for w in wrappers)
        for cwd in (resolve(moved or ".", cwd) for cwd in self._cwds()):
            places = [cwd, *(resolve(value, cwd) for value in named.values())]
            if other := next(filter(None, map(clone.other, places)), None):
                raise Refused(_parallel_guard.MSG_OTHER.format(target="uv run", worktree=other))
            if upgrades:  # it writes the lock too
                _check_parked("uv.lock", places[-1] / "uv.lock")
        directory = named.get("--directory")
        return moved if directory is None else os.path.join(moved or "", directory)

    def _pair_moved(self, target: str, place: Path) -> None:
        """A `cd` to <target>, <place> from here, which the shell may skip or undo later."""
        if pair() is None:
            return
        cwds = self._cwds()
        self.frame.previous = self.cwd
        known = len(cwds) == 1 or os.path.isabs(os.path.expanduser(target))
        if self._sure_cd and known and place.is_dir():
            self.frame.visited = ()
            return
        self.frame.visited = (*cwds, place, *(resolve(target, cwd) for cwd in cwds))
        if len(self._cwds()) > MAX_CWDS:
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd="a line with so many cd"))

    def _pair_target(self, spelled: str, raw: str, destructive: bool) -> None:
        for cwd in self._cwds():
            paths = {resolve(spelled, cwd), _entry(spelled, cwd)}
            _check_pair_path(raw, paths, destructive)
        for cwd in self._cwds():
            _check_parked(raw, resolve(spelled, cwd))

    def _pair_unresolved(
        self,
        raw: str,
        text: str,
        destructive: bool = False,
        target: bool = True,
        lists: bool = True,
    ) -> None:
        """A target the guard cannot resolve is judged by what <text> names."""
        clone = pair()
        if clone is None:
            return
        other = clone.beside(raw, self._cwds(), destructive)
        if other := other or clone.mentioned(text, self._cwds()):
            raise Refused(_parallel_guard.MSG_OTHER.format(target=raw, worktree=other))
        listed = target and lists and _parallel_guard.RE_SUBSTITUTED_LIST.search(raw)
        if listed and _parallel_guard.lists_ledger(clone, raw):  # `rm $(git ls-files)`
            raise Refused(_parallel_guard.MSG_RECORD.format(target=raw))
        if _parallel_ledger.PATH.name in text or _parallel_guard.RE_RECORD_FILE.search(raw):
            raise Refused(_parallel_guard.MSG_RECORD.format(target=raw))
        if target and (files := _parked_files()):
            raise Refused(_parallel_guard.MSG_PARKED.format(target=raw, files=files))

    def _pair_output(self, raw: str, paths: set[Path], lists: bool = True) -> None:
        """A file an option names: `sort -o F`, `git diff --output=F`."""
        lost = self.frame.cwd_dynamic and not os.path.isabs(os.path.expanduser(raw))
        if lost or any(word.endswith(raw) for word in self._dynamic):
            self._pair_unresolved(raw, self.raw, lists=lists)
            return
        _check_pair_path(raw, paths)
        for path in paths:
            _check_parked(raw, path)

    def _pair_call(self, words: list[str]) -> _parallel_guard.Call:
        name, args = os.path.basename(words[0]), words[1:]
        code = name in SHELLS or INTERPRETERS.match(name) is not None
        return _parallel_guard.Call(
            words=words,
            cwds=self._cwds(),
            line=self.raw,
            wrappers=self._wrappers,
            dynamic=frozenset(self._dynamic),
            lost=self.frame.cwd_dynamic,
            appended=self._via_operands,
            stdin=self._stdin,
            env=self.frame.vars,
            checked=name in ANY_ARG_VERBS | DEST_ARG_VERBS | {"dd"},
            nested=name == "eval" or (name in SHELLS and _shell_body(args) is not None),
            runs=self._runs_text(name, args),
            script=_script_operand(name, args) if code else None,
        )

    def _pair_into(self, name: str, args: list[str], targets: int) -> bool:
        """`cp F DIR/` where every name it writes in DIR is known: those are judged."""
        sources = _destination(args, target_flag=name != "rsync")[1]
        opaque = any(s in self._dynamic or os.path.basename(s) in ("", ".", "..") for s in sources)
        return name != "rsync" and not opaque and targets == len(sources) + 1

    def _pair_command(self, words: list[str]) -> None:
        clone = pair()
        if os.path.basename(words[0]) == "git":  # _pair_git, past its alias
            return
        if clone is None:
            self._strict_outputs(words)
            return
        call = self._pair_call(words)
        if why := _parallel_guard.judge(clone, call):
            raise Refused(why)
        lists = not _parallel_guard.leaves_json(call)
        written = (_parallel_guard.outputs, _parallel_guard.rewritten, _parallel_guard.backups)
        for raw in (raw for files in written for raw in files(call)):
            self._pair_output(raw, {resolve(raw, cwd) for cwd in self._cwds()}, lists)
        if _parallel_guard.runs_piped_python(call):
            self._pair_unresolved(self.raw, self.raw)  # `… | python3`
        if _parallel_guard.script_writes(call):
            program = " ".join(call.args)
            self._pair_unresolved(program, program)

    def _strict_outputs(self, words: list[str]) -> None:
        """Strict: the files that the options of a command write (`curl -o FILE`)."""
        call = self._pair_call(words) if self.strict else None
        written = (_parallel_guard.outputs, _parallel_guard.rewritten, _parallel_guard.backups)
        for raw in (raw for files in written for raw in files(call)) if call else ():
            self._check(raw, destructive=False)

    def _pair_stdin(self, args: list[str], depth: int) -> None:
        """`bash <<EOF`: its here-doc is judged like the body of `bash -c`; what comes from
        a pipe, by the line."""
        if _shell_script(args) is not None and "-s" not in args:
            return
        if pair() is None and not self.strict:
            return
        if not self._stdin and not any(re.match(r"-[a-z]*n|--(?:version|help)", a) for a in args):
            self._pair_unresolved(self.raw, self.raw)
            self._piped_checks()
        for body in self._stdin:
            self._nested(body, depth, everything=True)

    def _piped_checks(self) -> None:
        """Strict: `… | bash` runs what the line says, as far as the guard can know."""
        if not self.strict:
            return
        self._unresolved(self.raw)
        if RE_CHECKS_CALL.search(self.raw):
            raise Refused(MSG_SEAL)

    def _pair_fed(self, words: list[str]) -> None:
        """`… | xargs rm`: the files come from the line, which says what they may be."""
        clone, verb = pair(), os.path.basename(words[0])
        if clone is None:
            return
        writes = verb in ANY_ARG_VERBS | DEST_ARG_VERBS
        if verb in INPLACE_VERBS:
            writes = any(re.match(r"-[a-zA-Z]*i|--in-place", a) for a in words[1:])
        elif verb == "git":
            writes = bool(GIT_PATH_SUBS.intersection(words[1:]))
        call = self._pair_call(words)
        if not writes and not _parallel_guard.rewritten(call):
            return
        shown = f"xargs {' '.join(words)}"
        copies = verb in DEST_ARG_VERBS  # what it reads may be there
        if not copies and (other := clone.mentioned(self.raw, self._cwds())):
            raise Refused(_parallel_guard.MSG_OTHER.format(target=shown, worktree=other))
        files = _parked_files()
        conflicts = files and _parallel_guard.RE_LISTS_CONFLICTS.fullmatch(self.raw)
        if conflicts and _parallel_ledger.PATH.as_posix() not in files:
            return
        json_too = not _parallel_guard.leaves_json(call)
        if json_too and _parallel_guard.lists_ledger(clone, self.raw):
            raise Refused(_parallel_guard.MSG_RECORD.format(target=shown))
        if files:
            raise Refused(_parallel_guard.MSG_PARKED.format(target=shown, files=files))

    def _pair_git(self, sub: str, rest: list[str], inline: dict[str, str | None]) -> None:
        clone = pair()
        if clone is None:
            return
        env, where = self._env_config(), inline.get(GIT_WHERE, "")
        git = _parallel_guard.GitCall(
            call=self._pair_call(["git", sub, *rest]),
            sub=sub,
            rest=rest,
            where=None if where is None else where.split("\0") if where else [],
            config=None if env is None else {**env, **inline},
        )
        if why := _parallel_guard.judge_git(clone, git):
            raise Refused(why)
        for raw, paths in _parallel_guard.git_outputs(git):
            self._pair_output(raw, set(paths))
        if (files := _parked_files()) and _parallel_guard.ends_merge(git):
            raise Refused(_parallel_guard.MSG_PARKED.format(target=f"git {sub}", files=files))

    def _pair_code(self, name: str, text: str) -> None:
        """A Python file of the project, judged like code given on the line."""
        clone = pair()
        if clone is None:
            return
        if _parallel_guard.code_writes_records(clone, text):
            raise Refused(_parallel_guard.MSG_RECORD.format(target=name))
        if other := _parallel_guard.code_acts_on(clone, text, self._cwds()):
            raise Refused(_parallel_guard.MSG_OTHER.format(target=name, worktree=other))

    # ── targets ──────────────────────────────────────────────────────────────

    def _check(self, raw: str, destructive: bool, plan: bool = True, reads: bool = False) -> None:
        """Refuse a write (`destructive`: a removal or replacement) to `raw`. Bash
        expands `{a,b}` / `{1..3}` before the command runs: each word is checked.
        `reads`: the pair does not judge it (a find that removes nothing; the directory of
        a copy, whose files are judged one by one)."""
        alternatives = _shell.brace_alternatives(raw)
        if raw in self._dynamic:
            self._dynamic |= set(alternatives)
        for alternative in alternatives:
            if not reads:
                self._pair_check(alternative, destructive)
            self._check_one(alternative, destructive, plan)

    def _pair_check(self, raw: str, destructive: bool) -> None:
        if pair() is None:
            return
        relative = not os.path.isabs(os.path.expanduser(raw))
        if raw in self._dynamic or (self.frame.cwd_dynamic and relative):
            self._pair_unresolved(raw, self.raw, destructive)
            return
        for spelled in self._expand(raw):
            self._pair_target(spelled, raw, destructive)

    def _check_one(self, raw: str, destructive: bool, plan: bool) -> None:
        if RE_GIT_CONFIG_FILE.search(raw):
            self._git_config["include.path"] = None  # its aliases are unknown from here on
        relative = not os.path.isabs(os.path.expanduser(raw))
        if raw in self._dynamic or (self.frame.cwd_dynamic and relative):
            self._unresolved(raw)
            if destructive and _dynamic_names_state_dir(raw, raw not in self._dynamic, plan):
                raise Blocked(MSG_SHELL_WRITE.format(target=raw, kind="unresolved state directory"))
            return
        for spelled in self._expand(raw):
            self._written |= {resolve(spelled, self.cwd), _lexical(spelled, self.cwd)}
            # the path the link leads to, and the entry itself (`rm link` removes it)
            for path in {resolve(spelled, self.cwd), _entry(spelled, self.cwd)}:
                kind = protected_kind(path, destructive, plan)
                if kind:
                    raise Blocked(MSG_SHELL_WRITE.format(target=raw, kind=kind))
            if harness_kind(spelled, self.cwd, destructive):
                raise Blocked(MSG_HARNESS.format(target=raw))
        if any(ch in raw for ch in "*?[") and not glob.glob(raw, root_dir=self.cwd):
            self._unmatched_glob(raw)

    def _unresolved(self, raw: str, text: str | None = None) -> None:
        """D1: a target the guard cannot resolve blocks only when the call (or the
        interpreter code) names a harness or protected path. Running a harness script
        (`./harness/x.sh`, `python3 harness/x.py`) does not count as naming it."""
        text = self.raw if text is None else text
        if _mentions_harness(_mask_executed(text, _executed_harness(self.raw))):
            raise Blocked(MSG_HARNESS.format(target=raw))
        if _mentions_protected(text):
            raise Blocked(MSG_SHELL_WRITE.format(target=raw, kind="unresolved target"))

    def _unmatched_glob(self, raw: str) -> None:
        """B: a pattern with no match blocks when it could name a protected or harness path."""
        lexical = _lexical(raw, self.cwd)
        rel = project_rel(lexical)
        if rel is not None:
            parts = tuple(Path(rel).parts)
            if any(_path_meet(parts, _template_parts(t)) for t in _harness_templates()):
                raise Blocked(MSG_HARNESS.format(target=raw))
            if any(_path_meet(parts, _template_parts(t)) for t in _protected_templates()):
                raise Blocked(
                    MSG_SHELL_WRITE.format(target=raw, kind="pattern of a protected path")
                )
        home = Path(os.path.abspath(_upgrade._claude_home()))
        if lexical.is_relative_to(home):
            parts = tuple(lexical.relative_to(home).parts)
            for name in HARNESS_GLOBAL:
                if _path_meet(parts, (name, "**")):
                    raise Blocked(MSG_HARNESS.format(target=raw))

    def _expand(self, raw: str) -> Iterator[str]:
        """The spellings `raw` stands for: its glob matches, or itself."""
        if any(ch in raw for ch in "*?["):
            matches = glob.glob(raw, root_dir=self.cwd)
            if matches:
                yield from matches
                return
        yield raw

    # ── commands ─────────────────────────────────────────────────────────────

    def _command(self, words: list[str], depth: int) -> None:
        name, args = os.path.basename(words[0]), words[1:]
        self._pair_command(words)
        handler = {
            "cd": self._cd,
            "pushd": self._pushd,
            "popd": self._pushd,
            "git": self._git,
            "gh": self._gh,
            "find": self._find,
            "xargs": self._xargs,
            "dd": self._dd,
        }.get(name)
        self._delegation(name, words)
        self._indirect_seal(name, args, frozenset(a for a in args if a in self._dynamic), words[0])
        self.found.mentions_protected |= any(self._is_protected(a) for a in args)
        body = _shell_body(args) if name in SHELLS else None
        self._scripts(name, words, body, depth)
        if handler:
            handler(args, depth)
        elif body is not None:
            if args[body] in self._dynamic:
                self._unresolved(args[body])
            self._nested(args[body], depth, everything=False)
        elif name == "eval":
            self.run(" ".join(args), depth + 1)
        elif name in ("patch",):
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd=name))
        elif name in DECLARERS or name in ("unset", "read", "printf", "for", "select"):
            self._variables(name, args)
            self._file_verbs(name, args)
        elif name in ("source", "."):
            self.frame.tainted = True
        else:
            self._file_verbs(name, args)

    def _make_form(self, simple: _shell.Command, words: list[str]) -> None:
        """Issue #199: a call to a target of JUDGED_FORMS, past shell words and wrappers, has
        its documented form and nothing on the line sets a variable that make could read.
        After a `source` the variables are unknown, but no rule covers that line. A project
        script (`lenient`) is no such call either: the rules see its name."""
        # `\\` and a newline between words is one here, with no text: Bash has none
        words = [word for word in words if word]
        command, before = self._past_shell_words(words)
        hidden = any(word.is_proc for word in simple.words)  # not among the words
        self._checks_goals(command, before, hidden)
        is_make = len(command) > 1 and os.path.basename(command[0]) in MAKES
        if self.lenient or not is_make:
            return
        at = next((at for at, goal in _make_goals(command).items() if goal == PROPOSE), 1)
        target = PROPOSE if at > 1 else RE_HERE.sub("", command[1], count=1)
        if target not in JUDGED_FORMS:
            return
        if "xargs" in before:
            raise Blocked(_make_refusal(target, "arguments from xargs"))
        if any(word.is_proc for word in simple.words):
            raise Blocked(_make_refusal(target, "a process substitution"))
        for arg in (*command[1:at], *command[at + 1 :]):
            if arg in self._dynamic or not _documented_argument(target, arg):
                raise Blocked(_make_refusal(target, repr(arg)))
        set_before = any(RE_ANY_ASSIGNMENT.match(word) for word in before)
        if set_before or self._env_set or self._assigned or self.frame.vars or self.frame.exported:
            raise Blocked(_make_refusal(target, "a variable set on the same line"))

    def _checks_goals(self, command: list[str], before: list[str], more: bool = False) -> None:
        """A call to APPLY is refused wherever the target goes, also from a script of the
        project or `find -exec`; one to PROPOSE, if it is in one of those. If the goals cannot
        be known for sure (`more`: the caller says so), a line that names the target is taken
        for a call to it."""
        if not command or os.path.basename(command[0]) not in MAKES:
            return
        words = zip(command[1:], _make_kinds(command[1:]), strict=True)
        more = more or "xargs" in before or any(self._may_be_goals(w, kind) for w, kind in words)
        goals = _make_goals(command).values()
        if APPLY in goals or (more and APPLY in self.raw):
            raise Refused(MSG_SEAL)
        if more and PROPOSE in self.raw:
            raise Refused(_make_refusal(PROPOSE, "a value that the guard cannot know"))
        if PROPOSE in goals and self.lenient:
            raise Refused(_make_refusal(PROPOSE, "a script"))

    def _may_be_goals(self, word: str, kind: str) -> bool:
        """Whether Bash may make of this argument of make one or more goals that are not
        written there. Not from a number of jobs or the path of a folder (`$(nproc)`, `$(pwd)`),
        nor from an option, its value or an assignment, if it stays one word."""
        bare = RE_VARIABLE.sub("", RE_PLAIN_OUTPUT.sub("", word)).strip('"')
        if (
            kind == GOAL
            and word in self._dynamic
            and RE_HERE.sub("", bare, count=1) in (APPLY, PROPOSE)
        ):
            return True  # the expansion may give nothing
        text = RE_VARIABLE.sub(self._from_outside, _plain_outputs(word, self.raw))
        text = RE_ARITHMETIC.sub("4", text)
        if word in self._braced:
            return True
        if word in self._dynamic:
            unquoted = RE_DOUBLE_QUOTED.sub("", text)
            return bool(re.search(r"[$`]", text if kind == GOAL else unquoted))
        return word in self._unquoted and len(word.split()) != 1

    def _from_outside(self, variable: re.Match[str]) -> str:
        """A variable that the line only reads has nothing of what the line names: a plain
        word takes its place."""
        name, line = variable[1] or variable[2], _plain_outputs(self.raw, self.raw)
        if RE_BASH_SETS.fullmatch(name):
            return variable[0]
        reads = sum(name in found.groups() for found in RE_VARIABLE.finditer(line))
        named = len(re.findall(rf"(?<!\w){name}(?!\w)", line))
        return variable[0] if named > reads and not _sets_no_variable(line) else "4"

    def _hidden_make(
        self, text: str, commands: list[_shell.Command], misread: bool, cut: bool
    ) -> None:
        """Issue #199: where the lexer may lose a command, a call to a target of JUDGED_FORMS
        is refused by its text. A here-doc that mentions one (a commit message, a report)
        is data: it counts only if the lexer may have misplaced the here-doc itself."""
        outside = text
        for body in (body for simple in commands for body in simple.stdin if body):
            outside = outside.replace(f"\n{body}\n", "\n\n", 1)
        if self.lenient or not (misread or cut):
            return
        if call := RE_CHECKS_CALL.search(text if misread else outside):
            if call.group(1) == APPLY:
                raise Refused(MSG_SEAL)
            raise Blocked(_make_refusal(PROPOSE, "a line the guard cannot follow"))
        if call := RE_MAKE_CALL.search(text if misread else outside):
            what = "a shell construct the guard cannot follow on the same line"
            raise Blocked(_make_refusal(call.group(1), what))

    def _past_shell_words(self, words: list[str]) -> tuple[list[str], list[str]]:
        """(the command after `then`, `X+=y`, `timeout 5`, `xargs`…, the words before it)."""
        rest = words
        while rest:
            if RE_ANY_ASSIGNMENT.match(rest[0]) or rest[0] in _parallel_guard.KEYWORDS:
                following = rest[1:]
            elif rest[0] in ("coproc", "function") and "{" in rest[1:3]:
                following = rest[rest.index("{") + 1 :]  # `function f { make …; }`
            elif rest[0] == "coproc":
                following = rest[1:]
            elif os.path.basename(rest[0]) == "xargs":
                following = rest[1 + _xargs_options(rest[1:])[0] :]
            else:
                following = strip_wrappers(rest)
            if following == rest:
                break
            rest = following
        # with no command after them, the assignments stay in the shell
        self._assigned |= not rest and any(RE_OTHER_ASSIGNMENT.match(word) for word in words)
        return rest, words[: len(words) - len(rest)]

    def _delegation(self, name: str, words: list[str]) -> None:
        """Delegated execution (MSG_DELEGATED): a delegator run directly, as a command
        whose name is a substitution, through a runner, or from an interpreter's code."""
        args = words[1:]
        if name in DELEGATORS and args not in DELEGATOR_INFO:
            raise Refused(MSG_DELEGATED.format(cmd=name))
        if words[0] in self._dynamic and RE_DELEGATOR.search(words[0]):
            raise Refused(MSG_DELEGATED.format(cmd=words[0]))
        runs = self._runs_text(name, args)
        if runs is not None and (found := _runs_delegator(*runs)):
            raise Refused(MSG_DELEGATED.format(cmd=f"{name} … {found}"))

    def _runs_text(self, name: str, args: list[str]) -> tuple[str, bool] | None:
        """(text, is a command line) of what a runner, a python -m runner module or an
        interpreter's inline code runs: the guard judges it by what it names, fail
        closed. None for anything else, such as a Python script file (_python_file)
        or `python -m` of an ordinary module."""
        if name in RUNNERS:
            return " ".join(args), True
        if not INTERPRETERS.match(name):
            return None
        if name.startswith("python"):
            if _python_script(args) is not None:
                return None
            module, tail, _ = _python_module(args)
            if module is not None:
                return (" ".join(tail), True) if module in PY_RUNNER_MODULES else None
        stdin = [] if AWKS.match(name) else self._stdin  # awk's stdin is data
        return "\n".join([" ".join(args), *stdin]), False

    def _indirect_seal(
        self, name: str, args: list[str], unknown: frozenset[str], spelled: str
    ) -> None:
        """A sealing call (MSG_SEAL), also through a glob, a substitution, an operand that
        xargs/find supply, a runner, an interpreter's code, a script read from stdin, or a
        Python file in the project that loads a sealer (a copy of one included)."""
        if _is_seal(name, args, unknown):
            raise Refused(MSG_SEAL)
        linked = self._followed_links([spelled, *args], unknown)
        if linked is not None and _is_seal(os.path.basename(linked[0]), linked[1:], unknown):
            raise Refused(MSG_SEAL)  # `ln -s harness/_changelog.py x.py; python3 x.py …`
        runs = self._runs_text(name, args)
        if runs is not None and _runs_sealer(*runs):
            raise Refused(MSG_SEAL)
        if "/" in spelled and not (name in SHELLS or INTERPRETERS.match(name)):
            self._fresh_script(spelled)  # `ln -s … r.sh && ./r.sh seal`
        if not (name in SHELLS or INTERPRETERS.match(name)):
            return
        if not AWKS.match(name) and any(RE_SEALER_NAME.search(f) for f in self._in_files):
            raise Refused(MSG_SEAL)  # `python3 - … < harness/_changelog.py`
        script = _script_operand(name, args)
        unknown_script = script is not None and (script in unknown or "{}" in script)
        if unknown_script and RE_SEALER_NAME.search(self.raw):
            raise Refused(MSG_SEAL)  # the script itself is unknown: judge by the line
        if name in SHELLS and script is not None and not unknown_script:
            self._fresh_script(script)
        if name.startswith("python") and script is not None and not unknown_script:
            self._python_file(script)

    def _followed_links(self, words: list[str], unknown: frozenset[str]) -> list[str] | None:
        """The words with each symbolic link replaced by the file it points to, or None
        when no word is a link: a link to a sealer is judged as the sealer (M1)."""
        out, changed = [], False
        for word in words:
            if word in unknown or word.startswith("-") or "\n" in word or len(word) > 1024:
                out.append(word)
                continue
            real = resolve(word, self.cwd)
            changed |= real.name != os.path.basename(word)
            out.append(str(real) if real.name != os.path.basename(word) else word)
        return out if changed else None

    def _fresh_script(self, raw: str) -> None:
        """A script that is not there yet or that an earlier command on this line wrote
        (`cp harness/_changelog.py y.py && python3 y.py …`, a link made with `ln -s`):
        the guard cannot read what will run, so it judges by the line, fail closed."""
        if raw in self._dynamic:
            return
        path = resolve(raw, self.cwd)
        written = bool({path, _lexical(raw, self.cwd)} & self._written)
        fresh = written or not os.path.lexists(_lexical(raw, self.cwd))
        own = _sealer_names(raw) and not (fresh and RE_CHECKS_LINE.search(raw))
        if own and not written:
            return  # a sealer's own name: _is_seal judges its subcommand
        if fresh and RE_SEALER_NAME.search(self.raw):
            raise Refused(MSG_SEAL)

    def _python_file(self, raw: str) -> None:
        """A Python file that is not the toolkit's own and loads a harness sealer (it
        names one, and the harness shows in the file or on the line: `sys.path.insert(0,
        'harness')`, `PYTHONPATH=harness`, a copy of a sealer) or starts a delegator. A
        file that is not there yet (made on this line: `cp … && python3 y.py`) is judged
        by the line, fail closed."""
        if raw in self._dynamic:
            return
        path = resolve(raw, self.cwd)
        if path.parent in (TOOLKIT / "lib", TOOLKIT):
            return  # the harness itself: _is_seal judges its subcommand, links included
        self._fresh_script(raw)
        try:
            if not path.is_file() or path.stat().st_size > SCRIPT_READ_LIMIT:
                return
            text = path.read_text(errors="replace")
        except OSError:
            return
        if ("harness" in text or "harness" in self.raw) and _runs_sealer(text, command=False):
            raise Refused(MSG_SEAL)
        if found := _runs_delegator(text, command=False):
            raise Refused(MSG_DELEGATED.format(cmd=f"{raw} … {found}"))
        self._pair_code(raw, text)

    def _scripts(self, name: str, words: list[str], body: int | None, depth: int) -> None:
        """I8: the project shell script this command runs, if any."""
        args = words[1:]
        if name in SHELLS and body is None:
            self._pair_stdin(args, depth)
        if name in SHELLS and body is None and (script := _shell_script(args)) is not None:
            self._script_file(script, depth)
        elif name in ("source", ".") and args:
            self._script_file(args[0], depth, sourced=True)
        elif "/" in words[0] and name not in SHELLS and not INTERPRETERS.match(name):
            self._script_file(words[0], depth, direct=True)

    def _variables(self, name: str, args: list[str]) -> None:
        """Track declarations and the builtins that set a variable at runtime."""
        frame = self.frame
        if name in DECLARERS:
            self._declare(name, args)
        elif name == "unset":
            for arg in args:
                frame.vars.pop(arg, None)
        elif name == "read":
            for arg in (a for a in args if RE_NAME.fullmatch(a)):
                frame.vars[arg] = None
        elif name == "printf" and "-v" in args[:-1]:
            frame.vars[args[args.index("-v") + 1]] = None
        elif name in ("for", "select") and args and RE_NAME.fullmatch(args[0]):
            frame.vars[args[0]] = None

    def _declare(self, name: str, args: list[str]) -> None:
        """export / declare / typeset / local / readonly NAME[=value] (-x exports)."""
        export = name == "export" or any(a.startswith("-") and "x" in a for a in args)
        for arg in (a for a in args if not a.startswith("-")):
            var, eq, value = arg.partition("=")
            if not RE_NAME.fullmatch(var):
                continue
            if eq:
                self.frame.vars[var] = None if arg in self._dynamic else value
            if export:
                self.frame.exported.add(var)

    def _is_protected(self, arg: str) -> bool:
        return not arg.startswith("-") and any(
            protected_kind(resolve(p, self.cwd), destructive=True)
            or harness_kind(p, self.cwd, destructive=True)
            for p in self._expand(arg)
        )

    def _file_verbs(self, name: str, args: list[str]) -> None:
        operands = _operands(args)
        if name in INPLACE_VERBS and any(RE_INPLACE_FLAG.match(a) for a in args):
            for arg in _inplace_files(args):
                self._check(arg, destructive=False)
        elif name in ANY_ARG_VERBS:
            if name == "mv":  # `-t DIR` / `--target-directory=DIR`: a destination too
                target = _copy_options(args)[2]
                operands += [] if target is None else [target]
            declared = self._declared_removals(name, args) if name in REMOVAL_FLAGS else set()
            declared |= self._prunable_specs(name, args) if name in ("rm", "mv") else set()
            for arg in operands:
                if arg not in declared:
                    self._check(arg, destructive=name in DESTRUCTIVE_VERBS)
        elif name in DEST_ARG_VERBS:
            self._copy(name, args)
        elif INTERPRETERS.match(name):
            self._interpreter(name, args)

    def _interpreter(self, name: str, args: list[str]) -> None:
        """E: Python code is parsed and its write calls checked. A plain run of a harness
        script has no code on the line (_plain_harness_run). Anything else (other
        interpreters, `-m`, code that does not parse) keeps the fail-closed regex rule."""
        code = self._python_code(args) if name.startswith("python") else None
        dynamic = False
        if code is not None and code is self._stdin_code:
            code, dynamic = self._expand_body(code)
        writes = _pywrites.analyze(code) if code is not None else None
        if code is not None and writes is not None:
            for write in writes:
                if dynamic and write.writes is not False:
                    # Bash rewrote the code before Python ran: no target is trusted
                    write = _pywrites.Write(write.op, None, write.writes, write.destructive)
                self._python_write(name, write, code)
            return
        if name == "python3" and self._plain_harness_run(args):
            return
        if RE_WRITE_CALL.search(self.raw):
            if _mentions_harness(self.raw):
                raise Blocked(MSG_HARNESS.format(target=name))
            if _mentions_protected(self.raw):
                raise Blocked(MSG_SHELL_OPAQUE.format(cmd=name))

    def _plain_harness_run(self, args: list[str]) -> bool:
        """`python3 harness/x.py ARG…` in a literal line (RE_LITERAL_LINE), after nothing
        but `cd` and other `python3` runs: the code that runs is the installed toolkit's,
        so a word such as `write` in an argument is text. False, and the fail-closed rule
        stays, for an interpreter option (`-i` runs stdin) and a script that starts the
        program its arguments name."""
        if not self._all_plain or args[0].startswith(("-", "~")):
            return False
        if ".." in Path(args[0]).parts:
            return False  # through a link it is another file than its normalized path
        script, real = _lexical(args[0], self.cwd), resolve(args[0], self.cwd)
        return (
            script.parent in (ROOT / "harness", TOOLKIT / "lib")
            and real.suffix == ".py"
            and real.name not in PROGRAM_STARTERS
            and real.is_file()
            and _harness_script(real)
        )

    def _python_write(self, name: str, write: _pywrites.Write, code: str) -> None:
        if write.writes is False:
            return  # a read
        if write.target is None:
            # the call and the code: a target may arrive as an argument (sys.argv)
            self._pair_unresolved(f"{name}: {write.op}(…)", f"{self.raw}\n{code}")
            self._unresolved(f"{name}: {write.op}(…)", f"{self.raw}\n{code}")
            return
        if "chdir" in code and not os.path.isabs(write.target):
            self._pair_unresolved(write.target, f"{self.raw}\n{code}")
        self._pair_target(write.target, write.target, write.destructive)
        self._written |= {resolve(write.target, self.cwd), _lexical(write.target, self.cwd)}
        kind = protected_kind(resolve(write.target, self.cwd), write.destructive)
        if kind:
            raise Blocked(MSG_SHELL_WRITE.format(target=write.target, kind=kind))
        if harness_kind(write.target, self.cwd, write.destructive):
            raise Blocked(MSG_HARNESS.format(target=write.target))

    def _python_code(self, args: list[str]) -> str | None:
        """The code python runs: `-c` text, stdin (`-` or no script) from a here-doc or
        here-string, or a literal script file inside the project. None: not analysable."""
        i = 0
        while i < len(args):
            arg = args[i]
            if arg == "-":
                break
            if arg == "--" or not arg.startswith("-"):
                script = args[i + 1] if arg == "--" and i + 1 < len(args) else arg
                return self._script(script)
            if arg.startswith("--"):
                step = _py_long(arg)
                if not step:
                    return None
                i += step
                continue
            kind, rest = _py_short(arg)
            if kind == "c":
                return rest or (args[i + 1] if i + 1 < len(args) else None)
            if kind in ("m", "unknown"):
                return None
            i += 2 if kind == "value" and not rest else 1
        if not self._stdin:
            return None
        self._stdin_code = "\n".join(self._stdin)
        return self._stdin_code

    def _expand_body(self, code: str) -> tuple[str, bool]:
        """Expand an unquoted here-doc / here-string the way Bash does before Python
        reads it: `$NAME`/`${NAME}` from the frame. Anything else (`$(…)`, backticks,
        `${X%y}`, an unknown name) leaves the body dynamic."""
        if not any(self._stdin_expands):
            return code, False
        dynamic = "`" in code or "$(" in code or re.search(r"\$[0-9@*#?$!-]", code) is not None

        def sub(match: re.Match[str]) -> str:
            nonlocal dynamic
            value = self.frame.lookup(match.group(1) or match.group(2))
            if value is None:
                dynamic = True
                return match.group(0)
            return value

        code = re.sub(r"\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)", sub, code)
        return code, dynamic or "${" in code

    def _script(self, raw: str) -> str | None:
        if raw in self._dynamic:
            return None
        path = resolve(raw, self.cwd)
        if project_rel(path) is None or not path.is_file():
            return None
        try:
            return path.read_text(errors="replace")
        except OSError:
            return None

    def _copy(self, name: str, args: list[str]) -> None:
        """cp/install/ln/rsync. A tree copy writes into the plan; only rsync's
        --delete* removes there, and --remove-source-files removes its sources."""
        deletes = name == "rsync" and any(a.startswith("--del") for a in args)
        replaces = name != "rsync" and _replaces(name, args)  # the entry goes first
        targets = self._destinations(name, args)
        for target, tree in targets:
            into = target == targets[0][0] and self._pair_into(name, args, len(targets))
            self._check(target, destructive=tree or replaces, plan=deletes or replaces, reads=into)
        for side in _rsync_side_writes(args) if name == "rsync" else []:
            self._check(side, destructive=True, plan=False)
        if name == "rsync" and {"--remove-source-files", "--remove-sent-files"} & set(args):
            for source in _destination(args, target_flag=False)[1]:
                self._check(source, destructive=True)

    def _destinations(self, name: str, args: list[str]) -> list[tuple[str, bool]]:
        """(target, writes a tree) of cp/install/ln/rsync: the destination, plus
        `dir/<source name>` for each source when it is a directory (`-t`, a trailing
        `/` or an existing dir, unless `-T`). A copy whose names cannot be known (any
        rsync, a `src/.` contents copy, `-T`) writes into the destination itself.
        A recursive copy (issue #162) writes a tree, so its targets are checked as
        destructive: a protected path, or an ancestor of one, is refused.
        A copy whose names cannot be known into a dir that directly holds a harness
        entry is blocked outright (fail-closed)."""
        dest, sources, is_dir = _destination(args, target_flag=name != "rsync")
        if not dest:
            return []
        tree = _copies_tree(name, args)
        whole = name != "rsync" and _no_target_dir(args)
        if not whole and (is_dir or dest.endswith("/") or resolve(dest, self.cwd).is_dir()):
            opaque = name == "rsync" or any(s == "." or s.endswith("/.") for s in sources)
            opaque |= any(s in self._dynamic for s in sources)  # its name is not known
            if opaque and self._holds_harness(dest):
                raise Blocked(MSG_HARNESS.format(target=dest))
            base = dest.rstrip("/") or "/"
            names = (os.path.basename(s.rstrip("/")) for s in sources)
            return [(dest, tree and opaque), *((f"{base}/{n}", tree) for n in names if n)]
        return [(dest, tree)]

    def _declared_removals(self, verb: str, args: list[str]) -> set[str]:
        """Issue #134: the operands of `rm` / `git rm` that are exactly a declared file
        of the in-progress subtask with its plan approved, and of `rmdir` that are a
        directory above one (rmdir removes only an empty one). Any other option, a
        glob, an unresolved word, a link anywhere in the path or a path that is not
        production code admits nothing for that operand: it is checked as before."""
        operands = _removal_operands(verb, args)
        files = _declared_files() if operands else None
        if not operands or files is None:
            return set()
        return {raw for raw in operands if self._declared_removal(verb, raw, files)}

    def _prunable_specs(self, verb: str, args: list[str]) -> set[str]:
        """The operands of `rm` / `mv` / `git rm` that are an obsolete plan spec
        (_prunable_spec), when the call carries only REMOVAL_FLAGS. A plain (non-plan)
        operand of the same call is checked as usual."""
        operands = _removal_operands(verb, args) or []
        return {raw for raw in operands if self._prunable(verb, raw)}

    def _sure_path(self, verb: str, raw: str) -> bool:
        """`raw` names one path the guard knows for sure (issue #134 allowances): no
        unresolved word, no glob or brace, no pathspec magic, no operand appended by
        xargs / find -exec, and relative only from the project root with no `cd` on
        the line (the shell may skip one: `false && cd x; rm y`)."""
        if raw in self._dynamic or raw in self._expanded or self.frame.cwd_dynamic:
            return False
        if self._via_operands or ".." in Path(raw).parts:
            return False
        if any(c in raw for c in "*?[]{}\\") or (verb == "git rm" and raw.startswith(":")):
            return False
        relative = not os.path.isabs(os.path.expanduser(raw))
        return not relative or (self.cwd == ROOT and not self._cwd_moved)

    def _prunable(self, verb: str, raw: str) -> bool:
        # The index and the plan are read before the line runs: the removal must be the
        # whole line, so nothing on it changes them first.
        if not self._sure_path(verb, raw) or not _alone(self.raw, verb):
            return False
        real = resolve(raw, self.cwd)
        rel = project_rel(real)
        if real != _lexical(raw, self.cwd) or rel is None:
            return False
        return _prunable_spec(rel, real)

    def _declared_removal(self, verb: str, raw: str, files: list[str]) -> bool:
        if not self._sure_path(verb, raw):
            return False
        real = resolve(raw, self.cwd)
        rel = project_rel(real)
        if real != _lexical(raw, self.cwd) or rel is None or classify(rel) != "src":
            return False
        if verb == "rmdir":
            above = any(f.startswith(f"{rel}/") for f in files)
            shape = real.is_dir() or not os.path.lexists(real)
            return above and shape and rel not in _protected_roots()
        return rel in files and (real.is_file() or not os.path.lexists(real))

    def _holds_harness(self, raw: str) -> bool:
        """`raw` (as spelled, or through a directory alias) is the directory that
        directly contains a harness entry."""
        spellings = _lstat_spellings(raw, self.cwd) | {resolve(raw, self.cwd)}
        return any(base.parent in spellings for base in _harness_bases())

    def _cd(self, args: list[str], depth: int) -> None:
        self._cwd_moved = True  # the shell may skip it (`false && cd x`): see _sure_path
        physical = "-P" in args
        args = self._pair_cd(args)
        target = args[0] if args else str(Path.home())
        if target in self._dynamic:
            self.frame.cwd_dynamic = True
            return
        if os.path.isabs(os.path.expanduser(target)):
            self.frame.cwd_dynamic = False
        spelled = None if physical else self._pair_spelled(target)
        place = resolve(target, self.cwd) if spelled is None else resolve(str(spelled), self.cwd)
        self._pair_moved(target, place)
        self.cwd = place
        if self.strict:  # Bash may skip it, or it may fail
            sure = self._sure_cd and not self._wrapped and len(args) == 1 and place.is_dir()
            self.frame.cwd_dynamic |= not sure or RE_NEGATED.search(self.raw) is not None
        self.frame.logical = (self.cwd, spelled) if spelled else None

    def _pushd(self, args: list[str], depth: int) -> None:
        """pushd / popd: where the shell ends up depends on the directory stack, which
        the guard does not track (relative targets after it count as unresolved)."""
        self._cwd_moved = True
        self.frame.cwd_dynamic = True

    def _dd(self, args: list[str], depth: int) -> None:
        for arg in args:
            if arg.startswith("of="):
                self._check(arg[3:], destructive=False)

    def _find(self, args: list[str], depth: int) -> None:
        if not {"-delete", "-exec", "-execdir", "-ok", "-okdir"} & set(args):
            return
        roots = []
        for arg in args:
            if arg.startswith(("-", "(", "!")):
                break
            roots.append(arg)
        removes = _find_removes(args)
        for root in roots or ["."]:
            self._check(root, destructive=True, plan=removes, reads=not removes)
        i = 0
        while i < len(args):
            if args[i] in ("-exec", "-execdir", "-ok", "-okdir"):
                j = i + 1
                while j < len(args) and args[j] not in (";", "+"):
                    j += 1
                self._run_verb(_checked_strip(args[i + 1 : j]), depth)
                i = j
            i += 1

    def _run_verb(self, words: list[str], depth: int, placeholder: str = "{}") -> None:
        """I8: the command xargs / find -exec runs, for its commits and publications."""
        if not words:
            return
        verb, verb_args = os.path.basename(words[0]), words[1:]
        self._delegation(verb, words)
        self._checks_goals(words, [])
        if verb in MAKES and PROPOSE in _make_goals(words).values():
            raise Blocked(_make_refusal(PROPOSE, "a call from another command"))
        self._pair_appended(words)
        # xargs appends its operands, find -exec puts the path at `{}`: both unknown
        operands = [*verb_args, XARGS_OPERAND]
        unknown = frozenset(a for a in operands if "{}" in a) | {XARGS_OPERAND}
        self._indirect_seal(verb, operands, unknown, words[0])
        if verb == "git":
            i = self._git_globals(verb_args)[0]
            if i >= len(verb_args) or "{" in verb_args[i]:
                self.found.commits = True  # fail closed: the subcommand comes from input
                return
            self._via_operands = True  # xargs / find -exec add paths the guard cannot see
            try:
                self._git(verb_args, depth)
            finally:
                self._via_operands = False
        elif verb == "gh":
            self._gh(verb_args, depth)
        elif verb in SHELLS and (body := _shell_body(verb_args)) is not None:
            self._nested(verb_args[body], depth, everything=False)
        else:
            self._scripts(verb, words, None, depth)  # a project script it runs
            if verb in ANY_ARG_VERBS | DEST_ARG_VERBS | INPLACE_VERBS:
                # a path built around the placeholder stands for any name there
                self._explicit_operands(verb, [a.replace(placeholder, "*") for a in verb_args])

    def _pair_appended(self, words: list[str]) -> None:
        self._via_operands = True
        try:
            self._pair_command(words)
        finally:
            self._via_operands = False

    def _explicit_operands(self, verb: str, args: list[str]) -> None:
        """The operands written after the verb find -exec / xargs runs are its targets
        too; no removal allowance applies (more operands come from input)."""
        self._via_operands = True
        try:
            self._file_verbs(verb, args)
        finally:
            self._via_operands = False

    def _xargs(self, args: list[str], depth: int) -> None:
        i, replace = _xargs_options(args)
        words = _checked_strip(args[i:]) or ["echo"]
        verb, verb_args = os.path.basename(words[0]), words[1:]
        body = _shell_body(verb_args) if verb in SHELLS else None
        self._pair_fed(words)
        if body is None:
            self._run_verb(words, depth, replace or "{}")  # git / gh / a project script (I8)
        if body is not None:  # C: the shell body runs with operands we cannot know
            text = verb_args[body]
            if replace:
                text = text.replace(replace, "$" + XARGS_OPERAND)
            self._nested(text, depth, everything=False)
            return
        writes = verb in ANY_ARG_VERBS | DEST_ARG_VERBS | INPLACE_VERBS | SHELLS
        if writes and _mentions_harness(self.raw):
            raise Blocked(MSG_HARNESS.format(target=f"xargs {verb}"))
        # xargs takes its operands from stdin, so judge by what the whole line touches.
        if writes and (self.found.mentions_protected or _mentions_protected(self.raw)):
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd=f"xargs {verb}"))

    def _gh(self, args: list[str], depth: int) -> None:
        if args[:1] == ["pr"] and args[1:2] in (["create"], ["edit"], ["merge"]):
            self.found.publishes = True
            if args[1] != "edit":
                self._warn(f"gh pr {args[1]}", MSG_WARN_PUBLISH)

    def _warn(self, op: str, template: str) -> None:
        self.found.warnings.setdefault(op, template.format(op=op))

    def _git(self, args: list[str], depth: int) -> None:
        i, inline = self._git_globals(args)
        if i >= len(args):
            return
        sub, rest = args[i], args[i + 1 :]
        plain = i == 0 and not self._via_operands and not self._wrapped and self._plain_git_env()
        icase = "--icase-pathspecs" in args[:i] or self._icase_env()
        for _ in range(8):  # an alias may name another alias
            if sub in _git_builtins():
                break  # git ignores an alias that shadows a git command
            alias = self._alias(sub, inline)
            if alias is None:  # fail closed: an alias whose value the guard cannot know
                self.found.commits = True
                return
            if not alias:
                break
            if alias.startswith("!"):  # git runs it from the top of the work tree
                top = self._git_top(inline)
                if top is None:
                    self.found.commits = True  # fail closed: where it runs is not knowable
                    return
                self._nested(alias[1:], depth, everything=False, cwd=top)
                return
            alias_words = _split_alias(alias)
            if not alias_words:
                return
            sub, rest = alias_words[0], alias_words[1:] + rest
            plain = False
        if icase and sub in GIT_PATH_SUBS:  # git matches the paths case-insensitively
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd=f"git {sub} with case-insensitive paths"))
        self._pair_git(sub, rest, inline)
        self._git_sub(sub, rest, plain, inline.get(GIT_WHERE, ""))

    def _icase_env(self) -> bool:
        return (
            "GIT_ICASE_PATHSPECS" in self.raw
            or "GIT_ICASE_PATHSPECS" in self.frame.vars
            or bool(os.environ.get("GIT_ICASE_PATHSPECS"))
        )

    def _plain_git_env(self) -> bool:
        """No variable on this line or in the hook's environment changes the repository
        git works on or how it matches a pathspec (issue #134)."""
        if "GIT_" in self.raw or any(name.startswith("GIT_") for name in self.frame.vars):
            return False
        return not any(os.environ.get(name) for name in GIT_PATHSPEC_VARS)

    def _git_top(self, inline: dict[str, str | None]) -> Path | None:
        """The work tree top git would run a `!` alias from; None if not knowable."""
        where = inline.get(GIT_WHERE, "")
        overrides = {n: self.frame.vars[n] for n in GIT_LOCATION_VARS if n in self.frame.vars}
        if (
            where is None
            or None in overrides.values()
            or self.frame.cwd_dynamic
            or self._wrapped_cwd
            or not self.cwd.is_dir()
        ):
            return None
        env = {**os.environ, **{n: v for n, v in overrides.items() if v is not None}}
        res = subprocess.run(
            ["git", *(where.split("\0") if where else []), "rev-parse", "--show-toplevel"],
            cwd=self.cwd,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        return Path(res.stdout.strip()) if res.returncode == 0 and res.stdout.strip() else None

    def _git_globals(self, args: list[str]) -> tuple[int, dict[str, str | None]]:
        """(index of the subcommand, config given by -c / --config-env) (I8). The
        options that pick another repository go to `inline` under GIT_WHERE."""
        inline: dict[str, str | None] = {}
        where: list[str] = []
        i = 0
        while i < len(args) and args[i].startswith("-"):
            opt = args[i]
            if opt in ("-c", "--config-env") and i + 1 < len(args):
                self._git_option(opt, args[i + 1], inline)
            elif opt.startswith("-c") and len(opt) > 2:  # `-cname=value`: one word
                self._git_option("-c", opt[2:], inline)
            elif opt.startswith("--config-env="):
                self._git_option("--config-env", opt.split("=", 1)[1], inline)
            elif opt.split("=", 1)[0] in GIT_WHERE_OPTS:
                value = args[i + 1 : i + 2] if "=" not in opt else []
                if any(w in self._dynamic for w in (opt, *value)):
                    inline[GIT_WHERE] = None
                where += [opt, *value]
            i += 2 if opt in GIT_VALUE_OPTS else 1
        if where and GIT_WHERE not in inline:
            inline[GIT_WHERE] = "\0".join(where)
        return i, inline

    def _git_option(self, opt: str, value: str, inline: dict[str, str | None]) -> None:
        key, has_value, val = value.partition("=")
        if opt == "--config-env":  # the value is the named environment variable's
            inline[key.lower()] = self.frame.lookup(val) if has_value else None
        else:
            inline[key.lower()] = None if value in self._dynamic else (val if has_value else "")

    def _env_config(self) -> dict[str, str | None] | None:
        """Config git takes from GIT_CONFIG_PARAMETERS / GIT_CONFIG_COUNT (frame first,
        then the hook's environment). None: present but not knowable."""

        def get(name: str) -> tuple[bool, str | None]:
            if name in self.frame.vars:
                return True, self.frame.vars[name]
            if self.frame.tainted:
                return name.startswith("GIT_CONFIG"), None
            return (name in os.environ), os.environ.get(name)

        out: dict[str, str | None] = {}
        present, count = get("GIT_CONFIG_COUNT")
        if present:
            if count is None or not count.strip().isdigit():
                return None
            for n in range(int(count)):
                (_, key), (_, val) = get(f"GIT_CONFIG_KEY_{n}"), get(f"GIT_CONFIG_VALUE_{n}")
                if key is None:
                    return None
                out[key.lower()] = val
        present, params = get("GIT_CONFIG_PARAMETERS")  # wins over GIT_CONFIG_COUNT
        if present:
            parsed = _config_parameters(params)
            if parsed is None:
                return None
            out.update(parsed)
        return out

    def _alias(self, sub: str, inline: dict[str, str | None]) -> str | None:
        """The alias `sub` stands for ("" if none); None when its source is unknowable:
        a dynamic value, an include, or a config file written earlier on the line."""
        env = self._env_config()
        if env is None:
            return None
        key = f"alias.{sub}".lower()
        for source in (inline, env, self._git_config):
            if any(k.startswith("include") for k in source):
                return None
            if key in source:
                return source[key]
        where = inline.get(GIT_WHERE, "")
        overrides = {n: self.frame.vars[n] for n in GIT_LOCATION_VARS if n in self.frame.vars}
        unknowable = (
            where is None
            or None in overrides.values()
            or self.frame.cwd_dynamic
            or self._wrapped_cwd
            or not self.cwd.is_dir()
            # a config file written on this line may be the one the variables select
            or bool(self._git_config_files and overrides)
        )
        if unknowable:
            return None  # the config git would read is not knowable
        env_over = {n: v for n, v in overrides.items() if v is not None}
        return _git_alias(sub, self.cwd, where.split("\0") if where else [], env_over)

    def _git_config_write(self, rest: list[str]) -> None:
        """Track `git config [set|--add|…] alias.X VALUE` for the git calls after it."""
        args = rest[1:] if rest[:1] in (["set"], ["--add"]) else rest
        operands: list[str] = []
        i = 0
        while i < len(args):
            arg = args[i]
            if arg.startswith("-"):
                if arg in (
                    "--unset",
                    "--unset-all",
                    "--get",
                    "--get-all",
                    "--list",
                    "-l",
                    "--get-regexp",
                    "--edit",
                    "-e",
                    "--remove-section",
                    "--rename-section",
                ):
                    if arg in ("--edit", "-e"):
                        self._git_config["include.path"] = None  # opaque edit
                    return
                name, _, attached = arg.partition("=")
                target = attached or (args[i + 1] if i + 1 < len(args) else "")
                if name == "--blob" or (
                    name in ("-f", "--file") and not RE_GIT_CONFIG_FILE.search(target)
                ):
                    if name != "--blob":  # git reads it if a variable names it later
                        self._git_config_files.add(str(resolve(target, self.cwd)))
                    return  # read-only, or a file git does not read for this repo
                i += 2 if arg in GIT_CONFIG_VALUE_OPTS else 1
                continue
            operands.append(arg)
            i += 1
        if len(operands) >= 2:
            key = operands[0].lower()
            if key.startswith(("alias.", "include")):
                self._git_config[key] = None if operands[1] in self._dynamic else operands[1]

    def _commit_op(self, sub: str, rest: list[str]) -> bool:
        """I8: commit / commit-producing / publishing subcommands; True when handled."""
        if sub == "commit":
            self.found.commits = True
        elif sub in COMMIT_OPS:
            self.found.publishes |= sub == "merge"
            if not COMMIT_OPS[sub] & set(rest):
                self._warn(f"git {sub}", MSG_WARN_COMMIT)
        elif sub == "push":
            modes = [a for a in rest if a in PUSH_DRY_RUN or a == "--no-dry-run"]
            if not modes or modes[-1] == "--no-dry-run":  # the last one wins
                self._warn("git push", MSG_WARN_PUBLISH)
        elif sub == "config":
            self._git_config_write(rest)
        else:
            return False
        return True

    def _git_sub(
        self, sub: str, rest: list[str], plain: bool = False, where: str | None = ""
    ) -> None:
        if self._commit_op(sub, rest):
            return
        if sub in ("apply", "am"):
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd=f"git {sub}"))
        elif sub in GIT_PATH_SUBS:
            cwd = self._git_cwd(sub, where)
            saved = self.frame.cwd
            self.frame.cwd = cwd
            try:
                self._git_paths(sub, rest, plain)
            finally:
                self.frame.cwd = saved

    def _git_cwd(self, sub: str, where: str | None) -> Path:
        """Where git resolves the paths of a path subcommand: `-C` dirs taken in turn.
        --git-dir / --work-tree, or a location the guard cannot resolve, is refused."""
        cwd = self.cwd
        words = where.split("\0") if where else []
        if where is None or any(w.split("=", 1)[0] in ("--git-dir", "--work-tree") for w in words):
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd=f"git {sub} in another work tree"))
        for opt, value in zip(words[::2], words[1::2], strict=False):
            if opt == "-C":
                cwd = resolve(value, cwd)
        return cwd

    def _pair_git_path(self, sub: str, path: str, pattern: bool) -> None:
        """`git checkout main F` writes F whether it is there or not."""
        if pattern:
            self._pair_pattern(sub, path)
        place = resolve(path, self.cwd)
        _check_pair_path(path, {place})
        if _parked_files() and not _parallel_guard.is_commit(ROOT, path):
            _check_parked(path, place)

    def _pair_pattern(self, sub: str, pattern: str) -> None:
        clone = pair()
        if clone is None:
            return
        shown = f"git {sub} {pattern}"
        if _parallel_guard.git_pattern_reaches_ledger(clone, pattern, self.cwd):
            raise Refused(_parallel_guard.MSG_RECORD.format(target=shown))
        if files := _parked_files():
            raise Refused(_parallel_guard.MSG_PARKED.format(target=shown, files=files))

    def _pair_pathspecs(self, sub: str, rest: list[str]) -> list[str]:
        """The words without the revision they take the files from, which is not a path."""
        if pair() is None:
            return rest
        if sub == "restore":  # `--source HEAD F`
            words = zip(["", *rest], rest, strict=False)
            return [a for before, a in words if before not in ("-s", "--source")]
        if sub == "clean":  # `-e PATTERN`: what it leaves
            words = zip(["", *rest], rest, strict=False)
            return [a for before, a in words if before not in ("-e", "--exclude")]
        if sub == "checkout" and "--" in rest:  # `MERGE_HEAD -- F`
            return rest[rest.index("--") :]
        return rest

    def _git_paths(self, sub: str, rest: list[str], plain: bool) -> None:
        """git checkout/restore/rm/mv/clean: each path operand is a destructive target.
        Paths git reads from a file, or that xargs / find -exec append, are unknown."""
        if any(_long_is(a.split("=", 1)[0], "--pathspec-from-file", 6) for a in rest):
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd=f"git {sub} --pathspec-from-file"))
        if self._via_operands and (self.found.mentions_protected or _mentions_protected(self.raw)):
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd=f"git {sub} with appended paths"))
        paths = _operands(self._pair_pathspecs(sub, rest))
        if any(p.startswith(":") for p in paths):  # pathspec magic: `:/`, `:(glob)…`
            raise Blocked(MSG_SHELL_OPAQUE.format(cmd=f"git {sub} with a magic pathspec"))
        previews = sub == "clean" and _parallel_guard.git_previews(rest)
        if sub == "clean" and not paths:
            paths = ["."]
        declared = set()
        if sub == "rm" and plain:
            declared = self._declared_removals("git rm", rest) | self._prunable_specs(
                "git rm", rest
            )
        for path in paths:
            if path in declared:
                continue
            pattern = any(c in path for c in "*?[")
            if not previews:
                self._pair_git_path(sub, path, pattern)
            if sub != "checkout" or "--" in rest or pattern or (self.cwd / path).exists():
                self._check(path, destructive=True, reads=previews)

    def _script_file(
        self, raw: str, depth: int, direct: bool = False, sourced: bool = False
    ) -> None:
        """I8: a project shell script run by this call (`bash f.sh`, `./f.sh`,
        `source f.sh`) is read for its commits and publications. Its file writes are
        left to the integrity backstop, as before (shell-script writes are I3c)."""
        if raw in self._dynamic or _harness_script(resolve(raw, self.cwd)):
            return  # the harness's own scripts make the close commit and the PR
        text = self._script(raw)
        if text is None or "\0" in text:
            return  # not a file in the project, or a binary
        first = text.split("\n", 1)[0]
        if direct and first.startswith("#!") and re.search(r"\bpython", first):
            self._python_file(raw)
            if pair() is not None:
                self._interpreter("python3", [raw])
            return
        if direct and first.startswith("#!") and not re.search(r"\b(ba|z|k|da)?sh\b", first):
            return  # another interpreter: not a shell script
        child = BashAnalyzer(text)
        child.frame = self.frame.child(everything=sourced)
        child._git_config = dict(self._git_config)
        child._git_config_files = set(self._git_config_files)
        child.lenient = True
        try:
            found = child.run(None, depth + 1)
        except Refused:
            raise
        except Exception:  # too deep, or a script the lexer cannot read
            if RE_GIT_TEXT.search(text):
                self.found.commits = True  # fail closed: the script could not be followed
            return
        self.found.merge(found)
        # its `git config alias.…` writes persist for the git calls after it
        self._git_config.update(child._git_config)
        self._git_config_files |= child._git_config_files


def _plain_outputs(text: str, line: str) -> str:
    """`text` with a number in the place of each substitution of RE_PLAIN_OUTPUT, unless the
    line gives one of its commands another meaning."""
    return text if RE_PLAIN_REDEFINED.search(line) else RE_PLAIN_OUTPUT.sub("4", text)


def _sets_no_variable(line: str) -> bool:
    """Whether nothing on the line can set a variable: only commands of SETS_NOTHING, with no
    substitution, here-doc or expansion other than a plain read."""
    text = RE_VARIABLE.sub("4", RE_ARITHMETIC.sub("4", line))
    if re.search(r"[$`]|[<>]\(", text):
        return False
    lexer = _shell.Lexer(text)
    commands = lexer.run()
    known = all(c.words and c.words[0].raw in SETS_NOTHING and not c.stdin for c in commands)
    return known and not (lexer.unsure or lexer.mispaired)


def _make_kinds(args: list[str]) -> list[str]:
    """What each argument of a make command is, as make reads them."""
    kinds: list[str] = []
    expected, only_goals = GOAL, False
    for arg in args:
        if expected == VALUE or (expected == NUMBER and RE_MAKE_NUMBER.match(arg)):
            kinds.append(expected)
            expected = GOAL
            continue
        expected = GOAL
        if RE_MAKE_SET.match(arg):
            kinds.append(OPTION)
        elif only_goals or not arg.startswith("-"):
            kinds.append(GOAL)
        else:
            kinds.append(OPTION)
            only_goals, expected = arg == "--", _make_expects(arg)
    return kinds


def _make_expects(option: str) -> str:
    """What may come after an option as its own word: VALUE, NUMBER or, if nothing, GOAL."""
    if option.startswith("--"):
        return MAKE_LONG_OPTIONS.get(option, GOAL)
    for at, letter in enumerate(option[1:], start=2):
        if letter in MAKE_VALUE_LETTERS:
            return VALUE if at == len(option) else GOAL
        if letter in "jl":
            return NUMBER if at == len(option) else GOAL
    return GOAL


def _make_goals(command: list[str]) -> dict[int, str]:
    """The goals of `make …`, by their place in it."""
    kinds = _make_kinds(command[1:])
    return {
        at: RE_HERE.sub("", command[at], count=1)
        for at, kind in enumerate(kinds, start=1)
        if kind == GOAL
    }


def _documented_argument(target: str, arg: str) -> bool:
    """Whether <arg> belongs to the documented form of `make <target>`."""
    if target in MAKE_WITH_GOALS and RE_MAKE_GOAL.fullmatch(arg):
        return True
    value = RE_MAKE_VALUE.fullmatch(arg)
    return value is not None and value.group(1) in JUDGED_FORMS[target][0]


def _make_refusal(target: str, what: str) -> str:
    form = f"make {target} {JUDGED_FORMS[target][1]}".rstrip()
    return MSG_MAKE.format(target=target, form=form, what=what)


def _destination(args: list[str], target_flag: bool = True) -> tuple[str, list[str], bool]:
    """(destination, source operands, destination given as a target directory).
    `target_flag`: `-t`/`--target-directory` name the destination (cp, install, ln;
    not rsync, where `-t` preserves times), and option values are taken apart."""
    if target_flag:
        _, _, target, operands = _copy_options(args)
        if target is not None:
            return target, operands, True
        return (operands[-1], operands[:-1], False) if operands else ("", [], False)
    operands = _rsync_operands(args)
    return (operands[-1], operands[:-1], False) if operands else ("", [], False)


# rsync options whose value may be the next word (short ones also glued).
RSYNC_SHORT_VALUES = frozenset("BefMT@")
RSYNC_LONG_VALUES = (
    "--exclude", "--include", "--exclude-from", "--include-from", "--files-from",
    "--filter", "--rsh", "--rsync-path", "--block-size", "--temp-dir", "--compare-dest",
    "--copy-dest", "--link-dest", "--backup-dir", "--suffix", "--chmod", "--chown",
    "--usermap", "--groupmap", "--max-size", "--min-size", "--partial-dir", "--log-file",
    "--log-file-format", "--out-format", "--password-file", "--bwlimit", "--timeout",
    "--contimeout", "--port", "--sockopts", "--address", "--iconv", "--checksum-choice",
    "--compress-choice", "--compress-level", "--skip-compress", "--max-delete",
    "--modify-window", "--protocol", "--outbuf", "--remote-option", "--write-batch",
    "--only-write-batch", "--read-batch", "--info", "--debug", "--stop-after", "--stop-at",
    "--max-alloc", "--early-input", "--checksum-seed", "--copy-as",
)  # fmt: skip


RSYNC_SIDE_WRITES = (
    "--backup-dir", "--partial-dir", "--temp-dir", "--log-file", "--write-batch",
    "--only-write-batch",
)  # fmt: skip


def _rsync_side_writes(args: list[str]) -> list[str]:
    """Paths rsync writes besides its destination (backups, partial and temporary
    files, logs, batches): the value of those options and of -T."""
    found: list[str] = []
    for i, arg in enumerate(args):
        name, eq, value = arg.partition("=")
        if name in RSYNC_SIDE_WRITES or name == "-T":
            value = value if eq else (args[i + 1] if i + 1 < len(args) else "")
        elif arg.startswith("-T") and not arg.startswith("--"):
            value = arg[2:]
        else:
            continue
        found += [value] if value else []
    return found


def _rsync_operands(args: list[str]) -> list[str]:
    """rsync's operands, option values (glued or the next word) taken apart."""
    operands: list[str] = []
    i, ended = 0, False
    while i < len(args):
        arg = args[i]
        if ended or arg == "-" or not arg.startswith("-"):
            operands.append(arg)
        elif arg == "--":
            ended = True
        elif arg.startswith("--"):
            i += "=" not in arg and arg in RSYNC_LONG_VALUES
        else:
            letters = arg[1:]
            cut = next((j for j, c in enumerate(letters) if c in RSYNC_SHORT_VALUES), None)
            i += cut is not None and cut == len(letters) - 1
        i += 1
    return operands


def _replaces(name: str, args: list[str]) -> bool:
    """The existing destination entry is removed or renamed first: `ln -f`, a backup
    (`-b` / `--backup`, cp / install / ln), `cp --remove-destination`."""
    letters, longs, _, _ = _copy_options(args)
    if "b" in letters or any(_long_is(n, "--backup", 4) for n in longs):
        return True
    if name == "ln":
        return "f" in letters or any(_long_is(n, "--force", 4) for n in longs)
    return name == "cp" and any(_long_is(n, "--remove-destination", 4) for n in longs)


def _alone(raw: str, verb: str) -> bool:
    """`raw` is one plain call of `verb` (rm, mv, git): nothing else runs on the line."""
    if any(t in raw for t in ("$(", "`", "<(", ">(")):
        return False
    commands, unsure = _shell.split_checked(raw)
    if unsure or len(commands) != 1 or not commands[0].words:
        return False
    first = commands[0].words[0].raw
    return first == verb.split()[0]


def _operands(args: list[str]) -> list[str]:
    """The words that are not options: every word after `--` counts."""
    if "--" not in args:
        return [a for a in args if not a.startswith("-")]
    end = args.index("--")
    return [a for a in args[:end] if not a.startswith("-")] + args[end + 1 :]


def _entry(raw: str, cwd: Path) -> Path:
    """The directory entry `raw` names: its parent resolved, its last name kept."""
    lex = _lexical(raw, cwd)
    return Path(os.path.realpath(lex.parent)) / lex.name


# Words find -exec / -ok may run on the plan without removing from it (anything else
# counts as a removal there: fail closed).
READ_ONLY_VERBS = frozenset(
    {"cat", "grep", "egrep", "fgrep", "rg", "head", "tail", "wc", "ls", "stat", "file",
     "sha256sum", "md5sum", "echo", "printf", "test", "[", "basename", "dirname",
     "realpath", "readlink", "du", "diff", "cmp", "true"}
)  # fmt: skip


def _find_removes(args: list[str]) -> bool:
    """find may remove files under its roots: -delete, or a command that is not a
    known reader (git counts as a reader unless its subcommand takes paths)."""
    if "-delete" in args:
        return True
    i = 0
    while i < len(args):
        if args[i] in ("-exec", "-execdir", "-ok", "-okdir"):
            words = strip_wrappers(args[i + 1 : i + 2] + [a for a in args[i + 2 :]])
            verb = os.path.basename(words[0]) if words else ""
            sub = next((w for w in words[1:] if not w.startswith("-")), "")
            if verb not in READ_ONLY_VERBS and not (verb == "git" and sub not in GIT_PATH_SUBS):
                return True
        i += 1
    return False


# cp / install / ln short options that take a value (the rest of the word, or the next).
SHORT_VALUES = frozenset("tSmog")
LONG_VALUES = ("--suffix", "--sparse", "--mode", "--owner", "--group", "--strip-program")


def _long_is(name: str, full: str, minimum: int) -> bool:
    """`name` is `full` or an abbreviation GNU getopt accepts (at least `minimum` chars)."""
    return len(name) >= minimum and full.startswith(name)


def _copy_options(args: list[str]) -> tuple[set[str], set[str], str | None, list[str]]:
    """(short letters, long option names, -t / --target-directory value, operands) of
    cp / install / ln, with option values (glued or the next word) taken apart."""
    letters: set[str] = set()
    longs: set[str] = set()
    target: str | None = None
    operands: list[str] = []
    i, ended = 0, False
    while i < len(args):
        arg = args[i]
        if ended or arg == "-" or not arg.startswith("-"):
            operands.append(arg)
            i += 1
            continue
        ended = arg == "--"
        step, value = _copy_option(arg, args[i + 1 : i + 2], letters, longs)
        target = value if value is not None else target
        i += step
    return letters, longs, target, operands


def _copy_option(
    arg: str, following: list[str], letters: set[str], longs: set[str]
) -> tuple[int, str | None]:
    """One option word of cp / install / ln: (words it takes, its -t value or None)."""
    if arg == "--":
        return 1, None
    if arg.startswith("--"):
        name, eq, value = arg.partition("=")
        longs.add(name)
        target = _long_is(name, "--target-directory", 4)
        takes = target or any(_long_is(name, full, 5) for full in LONG_VALUES)
        step = 1
        if takes and not eq and following:
            step, value = 2, following[0]
        return step, value if target else None
    for j, letter in enumerate(arg[1:], start=2):
        letters.add(letter)
        if letter in SHORT_VALUES:
            value, step = arg[j:], 1
            if not value and following:
                step, value = 2, following[0]
            return step, value if letter == "t" else None
    return 1, None


def _copies_tree(name: str, args: list[str]) -> bool:
    """The copy may write a directory tree: any rsync, a recursive cp."""
    if name == "rsync":
        return True
    if name != "cp":
        return False
    letters, longs, _, _ = _copy_options(args)
    tree = ("--recursive", "--archive")
    return bool(letters & set("rRa")) or any(_long_is(n, f, 3) for n in longs for f in tree)


def _no_target_dir(args: list[str]) -> bool:
    """`-T` / `--no-target-directory`: the destination is the copy itself."""
    letters, longs, _, _ = _copy_options(args)
    return "T" in letters or any(_long_is(n, "--no-target-directory", 6) for n in longs)


def _removal_operands(verb: str, args: list[str]) -> list[str] | None:
    """Operands of a removal that carries only REMOVAL_FLAGS, else None (issue #134)."""
    flags, letters = REMOVAL_FLAGS[verb]
    operands: list[str] = []
    ended = False
    for arg in args:
        if ended or arg == "-" or not arg.startswith("-"):
            operands.append(arg)
        elif arg == "--":
            ended = True
        elif arg not in flags and (arg.startswith("--") or not set(arg[1:]) <= set(letters)):
            return None
    return operands


def _prunable_spec(rel: str, real: Path) -> bool:
    """An obsolete plan spec (decision 2026-12-12): a subtask spec file (or a name not
    on disk) that is in neither HEAD nor the index, in no seal manifest under
    progress/, and named by neither feature_list.json nor a plan file that is not a
    spec. Any doubt reading git or those files keeps it (fail closed)."""
    if not _spec_name(rel) or (os.path.lexists(real) and not real.is_file()):
        return False
    return not (_versioned(rel) or _in_a_seal(rel) or _plan_names(rel))


def _spec_name(rel: str) -> bool:
    """`rel` is where sync_plan.py reads a subtask spec: a phase or issue folder, and a
    spec file name whose id belongs to that folder."""
    parts = rel.split("/")
    if parts[:2] != ["docs", "plan"]:
        return False
    if len(parts) == 4 and sync_plan.RE_PHASE_DIR.match(parts[2]):
        spec = sync_plan.RE_SPEC_FILE.match(parts[3])
        return spec is not None and int(parts[2][6:8]) == int(spec.group(1).split(".")[0])
    if len(parts) == 5 and parts[2] == "issues" and sync_plan.RE_ISSUE_DIR.match(parts[3]):
        spec = sync_plan.RE_ISSUE_SPEC_FILE.match(parts[4])
        return spec is not None and parts[3].startswith(f"{spec.group(1)}-")
    return False


def _versioned(rel: str) -> bool:
    """In the index or in HEAD; a git failure (no HEAD yet included) counts as yes."""
    env = {**os.environ, "GIT_LITERAL_PATHSPECS": "1"}
    for args in (
        ["ls-files", "-z", "--", rel],
        ["ls-tree", "-z", "--name-only", "HEAD", "--", rel],
    ):
        res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False, env=env)
        if res.returncode != 0 or res.stdout:
            return True
    return False


def _text_or_none(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return None


def _names(path: Path, spellings: tuple[str, ...], index: bool = False) -> bool:
    """`path` exists in any form and names one of `spellings`, or cannot be read.
    `index`: PLAN.md, whose generated index does not count."""
    if not os.path.lexists(path):
        return False
    text = _text_or_none(path)
    if text is None:
        return True
    return _text_names(_without_index(text) if index else text, spellings)


def _in_a_seal(rel: str) -> bool:
    return any(_names(m, (rel,)) for m in (ROOT / "progress").glob("*.sha256"))


def _plan_names(rel: str) -> bool:
    """The plan names `rel` (decision 2026-12-12, option 1): the versioned plan
    (feature_list.json and PLAN.md in HEAD), or any file under docs/plan/ that is not
    derived (another spec, a phase file, an issue header, PLAN.md without its
    generated index). The working feature_list.json and the index do not count: `make
    plan` derives them from every spec on disk. A name counts as a project path,
    from docs/plan/, by its file name, JSON-escaped or URL-encoded."""
    short = rel.removeprefix(f"{PLAN_DIR}/")
    name = short.rsplit("/", 1)[-1]
    spellings = (rel, short, name, json.dumps(rel)[1:-1], json.dumps(short)[1:-1])
    for head in ("feature_list.json", f"{PLAN_DIR}/PLAN.md"):
        text = _head_text(head)
        if text is None or _text_names(text, spellings):
            return True
    plan_md = ROOT / PLAN_DIR / "PLAN.md"
    others = (f for f in (ROOT / PLAN_DIR).rglob("*") if f != ROOT / rel and not f.is_dir())
    return any(_names(f, spellings, index=f == plan_md) for f in others)


def _text_names(text: str, spellings: tuple[str, ...]) -> bool:
    """`text` names one of `spellings`: as written, URL-decoded or JSON-decoded (a JSON
    text that does not parse is only read as written)."""
    decoded = (urllib.parse.unquote(text), _json_strings(text) or "")
    return any(s in t for s in spellings for t in (text, *decoded))


def _json_strings(text: str) -> str | None:
    """Every string of the JSON `text`, one per line; None when it is not JSON."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return "\n".join(_strings(data))


def _strings(data: object) -> Iterator[str]:
    if isinstance(data, str):
        yield data
    elif isinstance(data, dict):
        for key, value in data.items():
            yield str(key)
            yield from _strings(value)
    elif isinstance(data, list):
        for item in data:
            yield from _strings(item)


def _head_text(rel: str) -> str | None:
    """`rel` as HEAD has it ('' when HEAD has no such file); None when git cannot say."""
    listed = _git_out("ls-tree", "--name-only", "HEAD", "--", rel)
    if listed is None:
        return None
    if not listed.strip():
        return ""
    return _git_out("show", f"HEAD:./{rel}")


def _without_index(text: str) -> str:
    """PLAN.md without the index sync_plan.py generates between its markers."""
    start, end = text.find(sync_plan.INDEX_START), text.find(sync_plan.INDEX_END)
    if start < 0 or end < start:
        return text
    return text[:start] + text[end + len(sync_plan.INDEX_END) :]


def _declared_files() -> list[str] | None:
    """The `files:` of the in-progress subtask while its plan is approved, else None. While
    a merge of the pair is stopped: its files in conflict."""
    clone, parked = pair(), _parked()
    if clone and parked and not parked.why:
        return [rel for f in parked.paths if (rel := project_rel(clone.top / f)) is not None]
    leaf = _current_leaf()
    if not leaf:
        return None
    if _harness.read_verdict(ROOT / f"progress/plan_review_{leaf}.md") != "PLAN_APPROVED":
        return None
    if _verdict.plan_approval_problem(ROOT, leaf):
        return None
    return _harness.leaf_files(leaf) or None


def _dynamic_names_state_dir(raw: str, cwd_unknown: bool, plan: bool = True) -> bool:
    """Issue #162: the literal tail of an unresolved spelling (`$D/progress`,
    `${X}/review_history/`, `progress` after a `cd $D`) may name a protected root or
    state directory, or an ancestor of one. `..` in the tail is not followed (True)."""
    text = re.sub(r"['\"]", "", raw)
    parts = RE_DYNAMIC_PART.split(text)
    tail = parts[-1].lstrip(")}`") if len(parts) > 1 else text
    glued = len(parts) > 1 and not tail.startswith("/")  # `$Xprogress`: a partial name
    names = [n for n in tail.split("/") if n and n != "."]
    if not names or (not cwd_unknown and len(parts) == 1):
        return False
    if ".." in names:
        return True
    plans = (PLAN_DIR,) if plan else ()
    for template in (*_protected_roots(), *STATE_DIRS, *plans):
        full = (*ROOT.parts, *template.split("/"))
        for end in range(len(ROOT.parts) + 1, len(full) + 1):
            if _tail_meets(names, full[:end], glued):
                return True
    # inside a directory every entry of which is protected (not progress/ itself)
    insides = [t for t in (*_protected_roots(), *STATE_DIRS, *plans) if t != "progress"]
    for cut in range(1, len(names)):
        head = names[:cut]
        if any(_tail_meets(head, (*ROOT.parts, *t.split("/")), glued) for t in insides):
            return True
    return False


def _tail_meets(names: list[str], path: tuple[str, ...], glued: bool) -> bool:
    """`names` can be the last components of `path` (fnmatch patterns allowed in
    `path`); a glued first name only needs to end the component."""
    if len(names) > len(path):
        return False
    for i, (name, comp) in enumerate(zip(names, path[len(path) - len(names) :], strict=True)):
        if not _glob_meet(f"*{name}" if i == 0 and glued else name, comp):
            return False
    return True


def _harness_script(path: Path) -> bool:
    """A script of the installed toolkit (harness/ link) in a project that is not the
    toolkit checkout itself: it is the harness, not project code."""
    return path.parent == TOOLKIT / "lib" and not ROOT.is_relative_to(TOOLKIT)


def _split_alias(alias: str) -> list[str]:
    """An alias's words; [] when its quoting is broken: git refuses such an alias
    (split_cmdline fails on an unclosed quote) and runs nothing."""
    try:
        return shlex.split(alias)
    except ValueError:
        return []


def _config_parameters(value: str | None) -> dict[str, str | None] | None:
    """GIT_CONFIG_PARAMETERS (`'key'='value' …`) as a dict; None if not parseable."""
    if value is None:
        return None
    try:
        items = shlex.split(value)
    except ValueError:
        return None
    out: dict[str, str | None] = {}
    for item in items:
        key, _, val = item.partition("=")
        out[key.lower()] = val
    return out


@cache
def _git_builtins() -> frozenset[str]:
    """git's commands (built in or git-* programs): git runs them before an alias."""
    res = subprocess.run(
        ["git", "--list-cmds=main,others"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return frozenset(res.stdout.split()) if res.returncode == 0 else frozenset()


def _git_alias(
    sub: str,
    cwd: Path = ROOT,
    where: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """alias.<sub> as git would read it there (cwd, -C/--git-dir, GIT_DIR/HOME…)."""
    res = subprocess.run(
        ["git", *(where or []), "config", "--get", f"alias.{sub}"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **(env or {})},
    )
    if res.returncode == 0:
        return res.stdout.strip()
    if res.returncode == 1:  # the alias is not set
        return ""
    raise RuntimeError(f"git config alias.{sub} failed: {res.stderr.strip()}")  # fail closed (I9)


def guard_bash(payload: object) -> None:
    command = _tool_input(payload).get("command")
    if not isinstance(command, str):
        raise ValueError("the Bash payload has no command string")
    _check_agent_bash(payload, command)
    if not command.strip():
        return
    _precheck(command)
    analyzer = BashAnalyzer(command)
    analyzer.frame.cwd = _shell_cwd(payload) or analyzer.frame.cwd
    found = analyzer.run()
    _judge_strictly(payload, command)
    if (found.commits or found.publishes) and RE_ATTRIBUTION.search(command):
        raise Blocked(MSG_ATTRIBUTION)
    notes = list(found.warnings.values())
    if found.commits:
        note = _commit_valve()
        notes = [note, *notes] if note else notes
    if notes:
        _emit_warning("\n".join(notes))


def _judge_strictly(payload: object, command: str) -> None:
    """The second reading of a line about the proposal of checks (RE_CHECKS_LINE), from where
    the shell really is."""
    cwd = payload.get("cwd") if isinstance(payload, dict) else None
    where = str(resolve(cwd, ROOT)) if isinstance(cwd, str) and cwd else str(ROOT)
    if RE_CHECKS_LINE.search(command) or RE_CHECKS_LINE.search(where):
        analyzer = BashAnalyzer(command)
        analyzer.frame.cwd, analyzer.strict = Path(where), True
        analyzer.run()


def _commit_valve() -> str | None:
    """A commit passes only with HARNESS_ALLOW_COMMIT set to 1 or force in the hook's
    environment. Returns the WARN it carries: with 1, a missing or stale green record
    (issue #61 item 5); with force, that the check was skipped (and the use is logged)."""
    allow = os.environ.get("HARNESS_ALLOW_COMMIT")
    if allow == "force":
        return MSG_WARN_COMMIT_FORCE.format(log=_log_forced_commit())
    if allow != "1":
        raise Blocked(MSG_COMMIT)
    problem = green_record_problem()
    return MSG_WARN_COMMIT_RECORD.format(problem=problem) if problem else None


def _git_path(name: str) -> Path | None:
    rel = _git_out("rev-parse", "--git-path", name)
    return ROOT / rel.strip() if rel and rel.strip() else None


def _index_flags_clear() -> bool:
    """No tracked file marked assume-unchanged or skip-worktree: those flags hide edits
    from status and the fingerprint (issue #55). An unreadable index counts as flagged."""
    flags = _git_out("ls-files", "-v")
    return flags is not None and not re.search(r"^([a-z]|S)", flags, re.MULTILINE)


def green_record_problem() -> str | None:
    """Why the green record does not vouch for the current tree, or None when it does:
    the PR barrier of #55 (record == fingerprint, index flags clear)."""
    record = _git_path(GREEN_RECORD)
    shown = f".git/{GREEN_RECORD}"
    fp = working_tree_fingerprint()
    if fp is None or record is None:
        return (
            f"the tree's fingerprint cannot be computed, so no green record ({shown}) "
            "vouches for it"
        )
    if not _index_flags_clear():
        return (
            "tracked files are marked assume-unchanged or skip-worktree, so no green record "
            f"({shown}) can vouch for this tree"
        )
    try:
        recorded = record.read_bytes().decode("utf-8", "replace").strip()
    except OSError:
        return f"there is no green record ({shown}) for this tree"
    if recorded != fp:
        return f"the green record ({shown}) does not match the tree being committed"
    return None


def _log_forced_commit() -> str:
    """Append one line (UTC time, HEAD, fingerprint; never the command) to the force log.
    Returns where it went, or why it could not be written: the valve is the human's, so a
    failed log never blocks the commit, it shows in the WARN instead."""
    path = _git_path(FORCE_LOG)
    if path is None:
        return "nowhere (not a git repository)"
    head = _git_out("rev-parse", "-q", "--verify", "HEAD")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    line = (
        f"{stamp}\tHEAD={(head or '').strip() or 'none'}"
        f"\tfingerprint={working_tree_fingerprint() or 'unknown'}\n"
    )
    try:
        with path.open("a", encoding="utf-8") as log:
            log.write(line)
    except OSError as exc:
        return f".git/{FORCE_LOG} — NOT logged ({exc.strerror or exc})"
    return f".git/{FORCE_LOG}"


def _precheck(command: str) -> None:
    """Line-level rules checked before the shell analysis."""
    if "HARNESS_ASSUME_APPROVED" in command:  # best effort (issue #27)
        raise Blocked(MSG_ASSUME)
    if RE_RUN_CHECK_ASSUME.search(command):  # best effort: the launcher sets it
        raise Blocked(MSG_ASSUME)
    if RE_RECORD_GIT_PATH.search(command):
        raise Blocked(MSG_RECORD_WRITE)
    if RE_RUN_CHECK_RECORD.search(command) and RE_PATH_ASSIGN.search(command):
        raise Blocked(MSG_RECORD_PATH)
    if "HARNESS_EXPECT_RED" in command:  # best effort (issue #31)
        raise Blocked(MSG_EXPECT_RED)
    if "HARNESS_NO_COV_THRESHOLD" in command:  # best effort (Python profile v4)
        raise Blocked(MSG_NO_COV_THRESHOLD)
    control = RE_CONTROL_ASSIGN.search(command)
    if control and RE_GATE_CALL.search(command):  # best effort (issue #90)
        raise Blocked(MSG_CONTROL.format(name=control.group(1)))
    if RE_STARTUP.search(command):  # best effort (issue #31)
        raise Blocked(MSG_STARTUP)
    if RE_EXPORT_FUNCTION.search(command):  # best effort (issue #31)
        raise Blocked(MSG_EXPORT_FUNCTION)


def _emit_warning(msg: str) -> None:
    """A PreToolUse WARN: the call is allowed; Claude and the user both read `msg`."""
    print(
        json.dumps(
            {
                "systemMessage": msg,
                "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": msg},
            }
        )
    )


# ── Integrity backstop (check.sh) ────────────────────────────────────────────


def _git_out(*args: str) -> str | None:
    res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False)
    return res.stdout.decode("utf-8", "surrogateescape") if res.returncode == 0 else None


def changed_paths() -> list[str] | None:
    """Project-relative paths changed vs HEAD (incl. untracked); None without history."""
    top = _git_out("rev-parse", "--show-toplevel")
    if top is None or _git_out("rev-parse", "--verify", "-q", "HEAD") is None:
        return None
    status = _git_out("status", "--porcelain=v1", "-z", "-uall", "--", ".") or ""
    entries = status.split("\0")
    paths: list[str] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in "RC" and i < len(entries):  # rename/copy: next entry is the origin
            paths.append(entries[i])
            i += 1
    base = Path(top.strip())
    rels = (project_rel(Path(os.path.realpath(base / p))) for p in paths)
    return sorted({r for r in rels if r is not None})


def _committed_status() -> dict[str, str]:
    """Leaf id -> status as recorded in HEAD's feature_list.json (empty if absent)."""
    raw = _git_out("show", "HEAD:./feature_list.json")
    try:
        return {
            str(leaf["id"]): leaf["status"] for leaf in _harness.leaves(json.loads(raw or "{}"))
        }
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


def _closing_leaves() -> list[str]:
    """Leaves in the close window: done in the tree, not yet in HEAD, code APPROVED.

    The documenter marks the leaf done and runs make check before its commit;
    once that commit lands the leaf is done in HEAD and its files close again.
    """
    try:
        current = _harness.leaves()
    except (OSError, ValueError, KeyError):
        return []
    committed = _committed_status()
    return [
        str(leaf["id"])
        for leaf in current
        if leaf["status"] == "done"
        and committed.get(str(leaf["id"])) != "done"
        and _harness.read_verdict(ROOT / f"progress/review_{leaf['id']}.md") == "APPROVED"
    ]


def _not_from_the_merge(stray: list[str]) -> list[str]:
    """Those of <stray> that a stopped merge of the pair does not explain. It explains a path
    that is as the merge left it, and its files in conflict, whose resolution the human
    approves. Never a test selection or lint/type/build input (I4, I5), which only its
    contract changes; and nothing at all without such a merge."""
    clone = pair() if stray else None
    left = _parallel_guard.left_by_merge(clone) if clone else None
    if clone is None or left is None:
        return stray
    tree, conflicts = left
    diff = ("diff", "--name-only", "--no-renames", "--no-ext-diff", "-z")
    listed = (
        _git_out(*diff, tree),
        _git_out(*diff, "--cached", tree),
        _git_out("ls-files", "-o", "--exclude-standard", "--full-name", "-z", "--", ":/"),
    )
    changed = _git_out(*diff, "--relative", "HEAD")  # a link by its own name, not its target
    links = [name for name in (changed or "").split("\0") if name]
    try:
        sealed = _parallel.sealed_among(frozenset([*stray, *links]))
    except _parallel.ParallelError:
        return stray
    if changed is None or None in listed:
        return stray
    # By what each one is and by what it leads to, as changed_paths names a link.
    names = [clone.top / name for part in listed for name in (part or "").split("\0") if name]
    touched = {project_rel(path) for name in names for path in (name, name.resolve())}
    solved = {project_rel(clone.top / name) for name in conflicts}
    return [rel for rel in stray if rel in sealed or (rel in touched and rel not in solved)]


def check_scope() -> int:
    changed = changed_paths()
    if changed is None:
        say("WARN", "src/ scope check skipped (not a git repo or no commits yet)")
        return 0
    leaf = _current_leaf()
    owners = ([leaf] if leaf else []) + _closing_leaves()
    allowed = {f for fid in owners for f in _harness.leaf_files(fid) or []}
    try:
        src_dirs()  # validate even when no changed path reaches the src/ test
        stray = [p for p in changed if classify(p) == "src" and p not in allowed]
        stray = _not_from_the_merge(stray)
    except ConfigError as exc:
        say("FAIL", str(exc))
        return 1
    for path in stray:
        owner = f"subtask {', '.join(owners)}" if owners else "no in_progress subtask"
        say("FAIL", f"{path} changed outside the declared files: ({owner})")
    if not stray:
        say("OK", "src/ changes are within the in_progress/closing subtask's declared files")
    return 1 if stray else 0


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assumed_oracle(leaf: str, rel: str, target: Path) -> bool:
    """The re-plan's counterfactual run (HARNESS_ASSUME_APPROVED=oracle:<leaf>): only the
    leaf's own oracle files (tests/acceptance/test_<leaf>.*) in its own manifest read
    matching, and only while they exist as regular files. Every other entry, and every
    other manifest, is checked as usual."""
    path = Path(rel)
    return (
        _harness.assumed("oracle", leaf)
        and path.parent.as_posix() == "tests/acceptance"
        and path.stem == f"test_{leaf}"
        and target.is_file()
        and _unlinked(path)
    )


def _unlinked(path: Path) -> bool:
    here = ROOT
    for part in path.parts:  # no link anywhere below the root: no aliased read
        here = here / part
        if here.is_symlink():
            return False
    return True


def _assumed_migrations() -> dict[str, str]:
    """path -> leaf of the oracles a plan gate's counterfactual run assumes sealed
    (HARNESS_ASSUME_APPROVED=migrates:<leaf>, fly-in 2.7.3): the approved `migrates:` of
    that in-progress subtask, while they exist as regular files. Any other seal is
    checked as usual."""
    if "migrates:" not in os.environ.get(_harness.ASSUME_VAR, ""):
        return {}
    ids = [str(x["id"]) for x in _harness.leaves() if x["status"] == "in_progress"]
    return {
        rel: leaf
        for leaf in ids
        if _harness.assumed("migrates", leaf)
        for rel in _migrate.assumable(ROOT, leaf)
        if (ROOT / rel).is_file() and _unlinked(Path(rel))
    }


def check_seals() -> int:
    rc = 0
    migrated = _assumed_migrations()
    manifests = sorted((ROOT / "progress").glob("acceptance_*.sha256"))
    for manifest in manifests:
        leaf = manifest.name.removeprefix("acceptance_").removesuffix(".sha256")
        entries, malformed = _seal_required.read_manifest(manifest)
        for problem in malformed:
            say("FAIL", problem)
            rc = 1
        for rel, digest in entries.items():
            target = ROOT / rel
            if _assumed_oracle(leaf, rel, target):
                say("OK", f"[ASSUMED] {rel} reads matching its seal (oracle:{leaf})")
                continue
            if rel in migrated:
                say("OK", f"[ASSUMED] {rel} reads matching its seal (migrates:{migrated[rel]})")
                continue
            if not target.is_file() or _sha256(target) != digest:
                say(
                    "FAIL",
                    f"{rel} no longer matches its seal ({manifest.name}): "
                    "acceptance tests are Codex-owned and must not change",
                )
                rc = 1
    if rc == 0 and not _seal_required.has_unlisted_tests(ROOT):
        say("OK", f"sealed acceptance tests intact ({len(manifests)} seal(s))")
    return rc


def check_plan_seals(exempt: _seal_required.Exemptions) -> int:
    problems, warnings = _plan_seal.verify(ROOT, exempt)
    for msg in problems:
        say("FAIL", msg)
    for msg in warnings:
        say("WARN", msg)
    if not problems:
        say("OK", "approved plan intact (roadmap and phase seals)")
    return 1 if problems else 0


def _branch_to_check(leaf: str) -> str | None:
    """The branch <leaf> must be on, or None when it is not enforced. Raises ValueError."""
    try:
        cfg = config()
    except ConfigError:
        return None  # check_scope already reports it
    kind, owner = _harness.parse_id(leaf)
    if kind == "task" and not cfg.git_configured:
        return None
    if _git_out("rev-parse", "--git-dir") is None:
        say("WARN", f"{kind} branch check skipped (not a git repo)")
        return None
    return _harness.task_branch(owner, cfg)


def check_branch() -> int:
    """The in_progress subtask must be on its branch: an issue subtask always (its
    branch is created by `make issue-start`), a task subtask only with [git]."""
    leaf = _current_leaf()
    if not leaf:
        return 0
    kind = _harness.parse_id(leaf)[0]
    try:
        expected = _branch_to_check(leaf)
    except ValueError as exc:
        say("FAIL", str(exc))
        return 1
    if expected is None:
        return 0
    current = (_git_out("branch", "--show-current") or "").strip() or "a detached HEAD"
    rule = "<type>/ISS-<n>-<slug>" if kind == "issue" else "harness.toml [git] branch"
    if current != expected:
        say(
            "FAIL",
            f"subtask {leaf} is in_progress on '{current}', but its {kind} branch is "
            f"'{expected}' ({rule})",
        )
        return 1
    say("OK", f"subtask {leaf} is on its {kind} branch {expected}")
    return 0


def check_required_seals(exempt: _seal_required.Exemptions) -> int:
    """Seals the state requires (I1): gaps WARN first (plan 0.5)."""
    findings = _seal_required.check(ROOT, exempt)
    for msg in findings.problems:
        say("FAIL", msg)
    for msg in findings.warnings:
        say("WARN", msg)
    return 1 if findings.problems else 0


def check_verdict_receipts(warnings: list[str]) -> int:
    """Verdict receipts (I2): WARN only, the exit code never changes."""
    for msg in warnings:
        say("WARN", msg)
    return 0


# Base links whose absence check.sh / the project Makefile already FAIL (unchanged).
BASE_LINKS = frozenset({"harness", ".claude/agents", ".claude/codex"})


def _link_findings() -> tuple[list[str], list[str]]:
    """(warnings, refusals): the link set vs what install.sh creates (I3a, the
    check_links() comparison). Only a link of .claude/skills that leaves packs/ and
    skills/ is refused, and only in a project that chooses its standards."""
    fix = f"run make harness-link (bash {TOOLKIT}/install.sh {ROOT} --link)"
    want, found = _skills_wanted()
    found += _versioned_absolute_links(want)
    for rel, entry in _upgrade.project_links(want).items():
        if want is not None and rel in want.links:
            continue  # one line for all of them, below
        path, target = ROOT / rel, TOOLKIT / entry
        if rel in BASE_LINKS and not path.exists():
            continue  # already a FAIL elsewhere
        if not path.is_symlink():
            state = "missing" if not os.path.lexists(path) else "not a symlink"
            found.append(f"{rel}: {state} (expected a link to {target}); {fix}")
        elif path.resolve() != target.resolve():
            found.append(f"{rel}: points to {os.readlink(path)} (expected {target}); {fix}")
    if want is None:
        unlinked = _upgrade.unlinked_packs(ROOT)
        return found + ([unlinked] if unlinked else []), []
    warnings, refusals = _skill_links.review(
        ROOT, want, lambda rel: bool(_git_out("ls-files", "--", rel)), fix
    )
    if _chosen_packs() is None:
        return found + warnings + refusals, []
    return found + warnings, refusals


def _skills_wanted() -> tuple[_skill_links.Wanted | None, list[str]]:
    """What .claude/skills must have (None: the single link), and why it is not known."""
    try:
        return _upgrade.skills_wanted(ROOT), []
    except _upgrade.MigrationError as exc:
        return _skill_links.Wanted({}, {}, unknown=(str(exc),)), [
            f".claude/skills not checked: {exc}"
        ]


def _chosen_packs() -> tuple[str, ...] | None:
    """The packs of [standards]; None without the section. What cannot be read is said by
    the step of the standards."""
    try:
        return _config.load_standards(ROOT)
    except ConfigError:
        return ()


def _versioned_absolute_links(want: _skill_links.Wanted | None) -> list[str]:
    """Links git tracks with an absolute target: one machine's path, broken in every
    other clone (portable links: relative, through .harness/toolkit)."""
    links = _upgrade.project_links(want)
    tracked = set(filter(None, (_git_out("ls-files", "-z", "--", *links) or "").split("\0")))
    absolute = [
        rel
        for rel in links
        if rel in tracked and (ROOT / rel).is_symlink() and os.path.isabs(os.readlink(ROOT / rel))
    ]
    if not absolute:
        return []
    return [
        f"harness links versioned with an absolute path ({', '.join(absolute)}): they break "
        f"on every other clone, machine or login; run once bash {TOOLKIT}/install.sh {ROOT} "
        "--migrate-links (dry-run), then with --apply, and commit it"
    ]


def _local_settings_warnings() -> list[str]:
    path = ROOT / ".claude/settings.local.json"
    if not os.path.lexists(path):
        return []
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        return ["settings.local.json (.claude/): cannot verify local settings (not a JSON object)"]
    if data.get("disableAllHooks") or "hooks" in data:
        return [
            "settings.local.json (.claude/) disables or overrides the harness hooks "
            "(disableAllHooks / hooks): remove those keys"
        ]
    return []


def _read_rules_warnings() -> list[str]:
    """Claude needs this machine's path to read the files of the skills through their links.
    Only where the harness is installed; Claude Code also reads the file of the main
    checkout from a worktree."""
    if not (ROOT / _skill_links.SKILLS).exists():
        return []
    common = _git_out("rev-parse", "--path-format=absolute", "--git-common-dir")
    clones = [ROOT, *([Path(common.strip()).parent] if common else [])]
    if any(_has_read_rules(clone) for clone in clones):
        return []
    return [
        f"{_read_rules.LOCAL}: Claude cannot read the files of the toolkit's skills here: "
        "run make harness-link"
    ]


def _has_read_rules(clone: Path) -> bool:
    try:
        return not _read_rules.missing(clone, TOOLKIT)
    except _read_rules.LocalSettingsError:
        return False


def _templates_record_warnings() -> list[str]:
    path = ROOT / _upgrade.RECORD
    if not os.path.lexists(path):
        return []
    if path.is_symlink() or not path.is_file():
        return ["templates.json record (.harness/) is not a regular file; resolve by hand"]
    try:
        _upgrade._read_record(ROOT)
    except _upgrade.MigrationError as exc:
        return [f"templates.json record: {exc}"]
    return []


def check_harness_state() -> int:
    """Links, local settings and templates record (I3a): WARN only (plan 0.5), but for a
    link that would give Claude instructions from outside the toolkit's skills."""
    warnings, refusals = _link_findings()
    warnings += _local_settings_warnings() + _read_rules_warnings()
    for msg in warnings + _templates_record_warnings():
        say("WARN", msg)
    for msg in refusals:
        say("FAIL", msg)
    return 1 if refusals else 0


# I8 outcome check: a close commit's subject ends with its leaf id, and the commit is
# the one that marks that leaf done in feature_list.json.
RE_CLOSE_SUBJECT = re.compile(r"\[(\d+\.\d+\.\d+|ISS-\d+\.\d+)\]\s*$")


def _base_ref() -> str | None:
    """The branch the work merges into (origin/HEAD, else main), remote first."""
    head = _git_out("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD") or ""
    base = head.strip().removeprefix("origin/") or "main"
    for ref in (f"origin/{base}", base):
        if _git_out("rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is not None:
            return ref
    return None


def _leaf_done(rev: str, leaf: str) -> bool:
    raw = _git_out("show", f"{rev}:./feature_list.json")
    try:
        return any(
            str(item["id"]) == leaf and item["status"] == "done"
            for item in _harness.leaves(json.loads(raw or "{}"))
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def _is_close(sha: str, parent: str | None, subject: str) -> bool:
    match = RE_CLOSE_SUBJECT.search(subject)
    if not match:
        return False
    leaf = match.group(1)
    return _leaf_done(sha, leaf) and not (parent and _leaf_done(parent, leaf))


# The commit of a task close in a pair, as the harness makes it.
RE_TASK_CLOSE_SUBJECT = re.compile(r"chore\(parallel\): close task (\d+\.\d+) \[\1\]")
RE_TASK_CLOSE_ROUND = re.compile(r"^## Round \d+: task-close gate, (\S+).*", re.MULTILINE)


def _is_task_close(sha: str, parent: str | None, subject: str) -> bool:
    """Exactly the three files of that close, each a regular file: the approval, with every
    point of its matrix met, the receipt of those bytes and a history whose last round is
    that approval."""
    match = RE_TASK_CLOSE_SUBJECT.fullmatch(subject)
    if not match or parent is None:
        return False
    verdict = _verdict.verdict_path("task-close", match.group(1))
    receipt = _verdict.receipt_rel(verdict)
    prefix = (_git_out("rev-parse", "--show-prefix") or "").rstrip("\n")
    history = f"progress/review_history/{match.group(1)}.md"
    files = {f"{prefix}{rel}" for rel in (verdict, receipt, history)}
    real = "--no-replace-objects"  # as other clones see it
    fields = (_git_out(real, "diff-tree", "-r", "-z", "--no-renames", parent, sha) or "").split(
        "\0"
    )
    changes = dict(zip(fields[1::2], fields[::2], strict=False))  # path: ":mode mode oid oid X"
    if set(changes) != files or any(row.split()[1] != "100644" for row in changes.values()):
        return False
    text = _git_out(real, "show", f"{sha}:./{verdict}") or ""
    found = _harness.RE_VERDICT.search(text)
    digest = hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()
    seal = _verdict.receipt_line(digest, verdict, "task-close").decode()
    approved = _verdict.GATE_TOKENS["task-close"]
    kept = _git_out(real, "show", f"{sha}:./{history}") or ""
    rounds = [m.group(1) for m in RE_TASK_CLOSE_ROUND.finditer(kept)]
    whole = re.sub(r"^#", "###", text.strip(), flags=re.MULTILINE)  # as _pr.record writes it
    last = RE_TASK_CLOSE_ROUND.split(kept)[-1].lstrip()
    return (
        found is not None
        and found.group(1) == approved
        and set(_verdict.matrix_statuses(text)) == {"met"}
        and rounds[-1:] == [approved]
        and last.startswith(whole)
        and _git_out(real, "show", f"{sha}:./{receipt}") == seal
    )


def _is_ledger_commit(sha: str, parent: str | None, subject: str) -> bool:
    """Exactly the ledger, with the record of the line that enters a pair (§5)."""
    if parent is None or not _parallel_guard.RE_LEDGER_SUBJECT.fullmatch(subject):
        return False
    prefix = (_git_out("rev-parse", "--show-prefix") or "").rstrip("\n")
    real, rel = "--no-replace-objects", _parallel_ledger.PATH.as_posix()
    rows = _git_out(real, "diff-tree", "-r", "-z", "--no-renames", parent, sha) or ""
    row, _, path = rows.rstrip("\0").partition("\0")
    if path != f"{prefix}{rel}" or row.split()[1] != "100644":
        return False
    before = _git_out(real, "show", f"{parent}:./{rel}") or ""
    after = _git_out(real, "show", f"{sha}:./{rel}") or ""
    return _parallel_guard.is_ledger_change(subject, before, after)


def stray_commits() -> list[str]:
    """Commits on HEAD past the base that the harness close did not make: no
    `[<leaf>]` subject that marks that leaf done, nor the exact commit of a task close or
    of the ledger of a pair, or a merge of a non-base branch.
    A merge that only brings the base in is not reported."""
    base = _base_ref()
    if base is None:
        return []
    log = ("--no-replace-objects", "log", "-z", "--format=%H %P%x1f%s")
    listing = _git_out(*log, f"{base}..HEAD") or ""
    found = []
    for record in filter(None, listing.split("\0")):
        head, _, subject = record.partition("\x1f")
        sha, *parents = head.split()
        if len(parents) > 1:
            if all(
                _git_out("merge-base", "--is-ancestor", p, base) is not None for p in parents[1:]
            ):
                continue
            found.append(f"{sha[:10]} {subject!r}")
            continue
        parent = parents[0] if parents else None
        made_by = (_is_close, _is_task_close, _is_ledger_commit)
        if not any(is_ours(sha, parent, subject) for is_ours in made_by):
            found.append(f"{sha[:10]} {subject!r}")
    return found


def check_commits() -> int:
    """I8 outcome check vs git: WARN only (plan 0.5), the exit code never changes."""
    for commit in stray_commits():
        say(
            "WARN",
            f"commit {commit} on this branch was not made by the harness close (I8). "
            f"If the human made it on purpose, nothing to do; otherwise review it "
            f"(git show {commit.split()[0]}) and revert it.",
        )
    return 0


def integrity() -> int:
    exempt = _seal_required.Exemptions(ROOT)
    # Before the required seals: a receipt gap must count for their legacy inventory WARN.
    receipts = _verdict.receipt_warnings(ROOT, exempt)
    rc = (
        check_scope()
        | check_branch()
        | check_seals()
        | check_plan_seals(exempt)
        | check_required_seals(exempt)
        | check_verdict_receipts(receipts)
        | check_harness_state()
        | check_commits()
    )
    if exempt.exempt:
        say("OK", f"{len(exempt.exempt)} legacy item(s) exempt (legacy_inventory)")
    return rc


def setup_pending() -> int:
    """Exit 1 while the setup branch holds changes main does not have yet."""
    try:
        branch = config().setup_branch
    except ConfigError as exc:
        say("FAIL", str(exc))
        return 1
    if _git_out("rev-parse", "-q", "--verify", f"refs/heads/{branch}") is None:
        return 0  # never created, or deleted after its merge
    if _harness.branch_merged(branch, "main", ROOT):
        return 0  # merged (merge commit, fast forward or squash) or empty
    say(
        "FAIL",
        f"the setup branch '{branch}' has changes main does not contain yet: merge it "
        "(PR / squash) before the first subtask, or delete it if it is obsolete",
    )
    return 1


def _acceptance_files(leaf: str) -> list[Path]:
    return _harness.acceptance_files(ROOT, leaf)


def _manifest_rel(leaf: str) -> str:
    return f"progress/acceptance_{leaf}.sha256"


def _is_approved_baseline(leaf: str) -> bool:
    item = next((x for x in _harness.leaves() if str(x["id"]) == leaf), None)
    return item is not None and item["status"] == "baseline" and _harness.complete(item)


def _sealable(leaf: str, baseline: bool) -> list[Path] | None:
    """The acceptance files to seal, or None (reason printed) when it cannot be sealed."""
    plan = _harness.read_verdict(ROOT / f"progress/plan_review_{leaf}.md")
    if plan != "PLAN_APPROVED" and not baseline:
        say("FAIL", f"cannot seal {leaf}: its plan review is not PLAN_APPROVED", sys.stderr)
        return None
    if plan == "PLAN_APPROVED" and (problem := _verdict.plan_approval_problem(ROOT, leaf)):
        again = (
            f"write its receipt (python3 harness/_verdict.py receipt plan {leaf}), which makes it "
            f"a rejection, and run its gate again: ./harness/review_with_codex.sh plan {leaf}"
        )
        say("FAIL", f"cannot seal {leaf}: in its plan review, {problem}; {again}", sys.stderr)
        return None
    files = _acceptance_files(leaf)
    if not files:
        say("FAIL", f"cannot seal {leaf}: no tests/acceptance/test_{leaf}.*", sys.stderr)
        return None
    if _done_oracle_changed(leaf, files):
        say(
            "FAIL",
            f"cannot seal {leaf}: {leaf} is done and its sealed oracle changed; a done "
            "subtask's oracle changes only through the `migrates:` of a later subtask "
            "(task or issue), approved at its gate. Restore the file from git.",
            sys.stderr,
        )
        return None
    return files


def seal(leaf: str) -> int:
    baseline = _is_approved_baseline(leaf)
    files = _sealable(leaf, baseline)
    if files is None:
        return 1
    ticket = _supersede.read(leaf, ROOT / f"progress/plan_review_{leaf}.md")
    fresh = None
    if ticket is not None:
        if ticket.get("entries") == _supersede.plan_entries(ROOT, leaf):
            fresh = dict(ticket.get("files") or {})
        else:
            _supersede.remove(leaf)  # spec or acceptance changed after the commit
    problems = _migrate.seal(ROOT, leaf, ROOT / _manifest_rel(leaf), fresh)
    for problem in problems:
        say("FAIL", f"cannot seal {leaf}: {problem}", sys.stderr)
    if problems or not _write_acceptance_seal(leaf, files):
        return 1
    if ticket is not None:
        _supersede.remove(leaf)
    if baseline:
        return 0  # no plan gate approved a spec change: its phase seal stays as it is
    spec, phase = _leaf_spec(leaf)
    if spec and _plan_seal.reseal_spec(ROOT, spec, phase):
        say("OK", f"re-sealed its approved spec {spec}")
    return 0


def _done_oracle_changed(leaf: str, files: list[Path]) -> bool:
    """A done subtask whose oracle manifest exists and no longer matches its files: its
    plan gate never runs again (rega), so a manual `seal <leaf>` must not re-seal it."""
    item = next((x for x in _harness.leaves() if str(x["id"]) == leaf), None)
    manifest = ROOT / _manifest_rel(leaf)
    if item is None or item["status"] != "done":
        return False
    if not manifest.is_file():  # gone: refuse when it was committed (Codex review)
        return _in_head(_manifest_rel(leaf))
    text = "".join(f"{_sha256(f)}  {f.relative_to(ROOT).as_posix()}\n" for f in files)
    return manifest.read_text(encoding="utf-8") != text


def _in_head(rel: str) -> bool:
    res = subprocess.run(
        ["git", "cat-file", "-e", f"HEAD:./{rel}"], cwd=ROOT, capture_output=True, check=False
    )
    return res.returncode == 0


def _write_acceptance_seal(leaf: str, files: list[Path]) -> bool:
    """Write the oracle manifest. A re-seal is a re-plan (issue #125): its spec or its
    oracle may have changed, so it voids the code approval first; if that fails,
    nothing is sealed (fail closed)."""
    text = "".join(f"{_sha256(f)}  {f.relative_to(ROOT).as_posix()}\n" for f in files)
    manifest = ROOT / _manifest_rel(leaf)
    before = manifest.read_text(encoding="utf-8") if manifest.is_file() else None
    if before is not None and not _void_code_approval(leaf):
        return False
    manifest.write_text(text, encoding="utf-8")
    say("OK", f"sealed {len(files)} acceptance file(s) -> {_manifest_rel(leaf)}")
    return True


def _void_code_approval(leaf: str) -> bool:
    """A re-plan (issue #125): an earlier code approval no longer covers the subtask,
    so the close needs a new code gate. False if it could not."""
    import _gate_run

    if _outside_any_git_repo():
        say("OK", f"{leaf} re-planned: no git repository, so no code approval record to void")
        return True
    if _gate_run.main(["drop", leaf]) != 0:
        say(
            "FAIL", f"cannot seal {leaf}: its earlier code approval could not be voided", sys.stderr
        )
        return False
    say("OK", f"{leaf} re-planned: any earlier code approval is void (code gate again)")
    return True


_GIT_DISCOVERY_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
)


def _outside_any_git_repo() -> bool:
    """True only when there is conclusively no git repository here, so no code approval
    record can exist: they live only under `git rev-parse --git-path` (_gate_run.py).
    That needs all three: no variable that steers or narrows git's discovery, no .git
    entry in the working directory or any parent, and git's own discovery (which also
    finds a bare repository; here across filesystems too) failing with "not a git
    repository". Anything else (a broken .git, a bad GIT_DIR, dubious ownership, no
    git at all) may hide records."""
    if any(var in os.environ for var in _GIT_DISCOVERY_VARS):
        return False
    here = Path.cwd().resolve()
    if any(os.path.lexists(d / ".git") for d in (here, *here.parents)):
        return False
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--git-dir"],
            capture_output=True,
            text=True,
            check=False,
            # past filesystem boundaries too: a repository there may hold the records
            env={
                **os.environ,
                "LC_ALL": "C",
                "LANGUAGE": "C",
                "GIT_DISCOVERY_ACROSS_FILESYSTEM": "1",
            },
        )
    except OSError:
        return False
    return res.returncode == 128 and "not a git repository" in res.stderr


def _leaf_spec(leaf: str) -> tuple[str, str]:
    """(spec, owner) of a leaf: the owner is its phase (NN) or its issue (ISS-n)."""
    item = next((s for s in _harness.leaves() if s["id"] == leaf), None)
    if item is None:
        return ("", "")
    return str(item["spec"]), str(item.get("issue") or item["phase"])


def seal_roadmap() -> int:
    if _harness.read_verdict(ROOT / _harness.ROADMAP_REVIEW) != "ROADMAP_APPROVED":
        say("FAIL", "cannot seal the roadmap: it is not ROADMAP_APPROVED", sys.stderr)
        return 1
    entries = _plan_seal.roadmap_entries(ROOT)
    _plan_seal.write(_plan_seal.roadmap_manifest(ROOT), entries)
    say("OK", f"sealed the approved roadmap ({len(entries)} file(s))")
    return 0


def seal_phase(pid: str) -> int:
    if _harness.read_verdict(ROOT / _harness.phase_review(pid)) != "PHASE_APPROVED":
        say("FAIL", f"cannot seal phase {pid}: it is not PHASE_APPROVED", sys.stderr)
        return 1
    entries = _plan_seal.phase_entries(ROOT, pid)
    if not entries:
        say("FAIL", f"cannot seal phase {pid}: no docs/plan/phase-{pid}-*.md", sys.stderr)
        return 1
    _plan_seal.write(_plan_seal.phase_manifest(ROOT, pid), entries)
    say("OK", f"sealed the approved phase {pid} ({len(entries)} file(s))")
    return 0


def seal_task(tid: str) -> int:
    """Task gate (issue #62): seal the subtask specs of task N.M it approved."""
    if _harness.read_verdict(ROOT / _harness.task_review(tid)) != "TASK_APPROVED":
        say("FAIL", f"cannot seal task {tid}: it is not TASK_APPROVED", sys.stderr)
        return 1
    if not _plan_seal.task_entries(ROOT, tid):
        say("FAIL", f"cannot seal task {tid}: it has no subtask specs", sys.stderr)
        return 1
    lists = _migrate.owner_lists(tid)  # issue #149: freeze its migrates: lists
    problems = _migrate.stale_records(ROOT, tid, lists)
    for problem in problems:
        say("FAIL", f"cannot seal task {tid}: {problem}", sys.stderr)
    if problems:
        return 1
    if lists or _migrate.snapshot_path(ROOT, tid).is_file():
        _migrate.write_snapshot(ROOT, tid, lists)
    entries = _plan_seal.task_entries(ROOT, tid)
    _plan_seal.write(_plan_seal.task_manifest(ROOT, tid), entries)
    say("OK", f"sealed the approved task {tid} ({len(entries)} spec(s))")
    return 0


def seal_issue(iid: str) -> int:
    if _harness.read_verdict(ROOT / _harness.issue_review(iid)) != "ISSUE_APPROVED":
        say("FAIL", f"cannot seal issue {iid}: it is not ISSUE_APPROVED", sys.stderr)
        return 1
    if not _plan_seal.issue_entries(ROOT, iid):
        say("FAIL", f"cannot seal issue {iid}: no docs/plan/issues/{iid}-*.md", sys.stderr)
        return 1
    ticket = _supersede.read(iid, ROOT / _harness.issue_review(iid))
    lists = None
    if ticket is not None:  # a fresh gate approval (issue #30): read everything once
        leaves, lists = _supersede.issue_subtasks(iid)
        base = _supersede.issue_entries(ROOT, iid)
        bound = _supersede.issue_digests(base, leaves, lists)
        if {k: ticket.get(k) for k in bound} != bound:
            _supersede.remove(iid)
            say("FAIL", f"issue {iid} changed after its approval; re-run its gate", sys.stderr)
            return 1
        problems = _migrate.supersede(ROOT, leaves, lists)
        for problem in problems:
            say("FAIL", f"cannot seal issue {iid}: {problem}", sys.stderr)
        if problems:
            return 1
    _migrate.write_snapshot(ROOT, iid, lists)  # freeze its migrates: lists with the breakdown
    if lists is None:
        entries = _plan_seal.issue_entries(ROOT, iid)
    else:
        snapshot = _migrate.snapshot_path(ROOT, iid)
        entries = {**base, snapshot.relative_to(ROOT).as_posix(): _supersede.text_digest(snapshot)}
    _plan_seal.write(_plan_seal.issue_manifest(ROOT, iid), entries)
    if ticket is not None:
        _supersede.remove(iid)  # only once the seal is written
    say("OK", f"sealed the approved issue {iid} ({len(entries)} file(s))")
    return 0


ISSUE_DRAFT = "progress/issue_draft.md"
ISSUE_DRAFT_REVIEW = "progress/issue_draft_review.md"
ISSUE_DRAFT_SEAL = "progress/issue_draft.sha256"


def seal_draft() -> int:
    if _harness.read_verdict(ROOT / ISSUE_DRAFT_REVIEW) != "DRAFT_APPROVED":
        say("FAIL", "cannot seal the issue draft: it is not DRAFT_APPROVED", sys.stderr)
        return 1
    draft = ROOT / ISSUE_DRAFT
    if not draft.is_file():
        say("FAIL", f"cannot seal the issue draft: no {ISSUE_DRAFT}", sys.stderr)
        return 1
    (ROOT / ISSUE_DRAFT_SEAL).write_text(f"{_sha256(draft)}  {ISSUE_DRAFT}\n", encoding="utf-8")
    say("OK", f"sealed the approved issue draft -> {ISSUE_DRAFT_SEAL}")
    return 0


def seal_command(args: list[str]) -> int:
    if args in (["roadmap"], ["draft"]):
        return seal_roadmap() if args == ["roadmap"] else seal_draft()
    if args == ["stack"]:  # issue #115
        return _stack.seal(ROOT)
    if args == ["releases"]:  # the release plan (docs/design/releases.md)
        return _releases.seal(ROOT)
    owned = {"phase": seal_phase, "issue": seal_issue, "task": seal_task}
    if len(args) == 2 and args[0] in owned:
        return owned[args[0]](args[1])
    if len(args) == 1:
        return seal(args[0])
    print(
        "usage: _guard.py seal <N.M.K|ISS-n.k> | roadmap | phase <NN> | task <N.M> | issue <ISS-n>"
        " | draft | stack | releases",
        file=sys.stderr,
    )
    return 2


# The toolkit code `make check` runs, reached through the project's links. Git tracks a
# link as its target path only, so their contents go into the fingerprint explicitly.
TOOLKIT_LINKS = ("harness", ".claude/settings.json")
# Files that drive the check (issue #61 item 4), hashed by content whether git tracks,
# ignores or never sees them: an ignored harness.toml or Makefile changes what the
# check runs without moving the status or the diff. A fixed list (user decision); a
# directory (docs/plan) is hashed whole.
CHECK_INPUTS = (
    "Makefile",
    "GNUmakefile",
    "makefile",
    "harness.toml",
    "feature_list.json",
    "docs/plan",
    "pyproject.toml",
    "setup.cfg",
    "tox.ini",
    "pytest.ini",
    "conftest.py",
    "uv.lock",
    ".python-version",
)


def _fs_bytes(text: str) -> bytes:
    """A path-bearing string as bytes: names git and the OS allow may hold bytes that
    are not UTF-8 (decoded with surrogateescape), and must hash, not raise."""
    return text.encode("utf-8", "surrogateescape")


def _mode(path: Path) -> str:
    """The permission bits: a script that can no longer run is another check."""
    return f"{path.stat().st_mode & 0o7777:o}"


PYC_HEADER = 16  # magic, flags, mtime of the source, size of the source


# The marshal format of a code object: the bytes of each plain constant, the width of the
# length of each text and of the count of each container, and the parts of a code object
# ("i": 4 bytes, "o": an object). Any other type is no constant: nothing vouches for it.
MARSHAL_FIXED = {"N": 0, "F": 0, "T": 0, ".": 0, "S": 0, "i": 4, "g": 8, "y": 16}
MARSHAL_TEXT = {"s": 4, "t": 4, "u": 4, "a": 4, "A": 4, "z": 1, "Z": 1}
MARSHAL_MANY = {"(": 4, ")": 1, ">": 4}
MARSHAL_CODE = "iiiii" + "oooooooo" + "i" + "oo"
MARSHAL_REF = 0x80
MARSHAL_UNMARKED = frozenset("NFT.Sr")  # Python writes no mark on them and reads none


def _marshal_item(data: bytes, at: int, kind: str) -> tuple[int, str]:
    """(where the item of <kind> at <at> ends, the parts that follow as items of it)."""
    if kind in MARSHAL_FIXED:
        return at + MARSHAL_FIXED[kind], ""
    if kind == "c":
        return at, MARSHAL_CODE
    if kind == ":":  # a slice (Python 3.14)
        return at, "ooo"
    width = 4 if kind == "l" else {**MARSHAL_TEXT, **MARSHAL_MANY}[kind]
    size = int.from_bytes(data[at : at + width], "little", signed=kind == "l")
    if kind == "l":  # digits of 15 bits, the sign in their number
        return at + width + 2 * abs(size), ""
    if size > len(data):
        raise ValueError("a marshal size past the end")
    return (at + width, "o" * size) if kind in MARSHAL_MANY else (at + width + size, "")


def _marshal_items(data: bytes) -> list[tuple[str, bytes | int]]:
    """Marshalled code, item by item as it is in the file, nothing loaded: two files with
    the same items load as the same code. Only what may differ between two runs of the
    same compiler is left out: the mark on an object that nothing refers to later (it says
    who else held it), and so the numbers of the references, which are given here by the
    position of their object. Raises on anything else than one whole code object."""
    items: list[tuple[str, bytes | int]] = []
    marked: list[int] = []
    at, todo = 0, ["o"]
    while todo:
        kind = todo.pop()
        if kind == "o":
            kind = chr(data[at] & ~MARSHAL_REF)
            if data[at] & MARSHAL_REF:
                if kind in MARSHAL_UNMARKED:
                    raise ValueError("a mark no writer makes")
                marked.append(len(items))
            at += 1
        if kind == "r":
            items.append((kind, marked[int.from_bytes(data[at : at + 4], "little")]))
            at += 4
            continue
        end, parts = _marshal_item(data, at, kind)
        items.append((kind, data[at:end]))
        todo.extend(reversed(parts))
        at = end
    if at != len(data) or items[0][0] != "c":
        raise ValueError("not one whole code object")
    return items


# Compiles stdin (a source, its name, the texts to intern first) in a process of its own.
COMPILER = """
import marshal, sys
source, name, texts = marshal.load(sys.stdin.buffer)
interned = [sys.intern(text) for text in texts]
code = compile(source, name, "exec", dont_inherit=True, optimize=0)
sys.stdout.buffer.write(marshal.dumps(code))
"""


def _interned_letters(items: list[tuple[str, bytes | int]]) -> list[str]:
    """The texts of one character, or none, that are marked as interned."""
    texts = (
        item[MARSHAL_TEXT[kind] :].decode("utf-8", "surrogatepass")
        for kind, item in items
        if kind in {"Z", "t"} and isinstance(item, bytes) and len(item) <= MARSHAL_TEXT[kind] + 2
    )
    return sorted({text for text in texts if len(text) <= 1})


def _compiles_to(source: bytes, name: str, items: list[tuple[str, bytes | int]]) -> bool:
    """This interpreter writes <items> for <source>. Python has one object for each text of
    one character, and whether something in the process interned it shows in the .pyc (its
    mark, its place in a set). So when they are not what this process writes, a new one
    tries, with the same of those texts interned as the writer had."""
    code = compile(source, name, "exec", dont_inherit=True, optimize=0)
    if items == _marshal_items(marshal.dumps(code)):
        return True
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", COMPILER],
        input=marshal.dumps((source, name, _interned_letters(items))),
        capture_output=True,
        check=True,
        timeout=60,
    )
    return items == _marshal_items(done.stdout)


def _pyc_header(source: Path) -> bytes:
    """The header this interpreter writes in the .pyc of <source> as it is now."""
    info = source.stat()
    words = (0, int(info.st_mtime) & 0xFFFFFFFF, info.st_size & 0xFFFFFFFF)
    return importlib.util.MAGIC_NUMBER + b"".join(word.to_bytes(4, "little") for word in words)


def _source_of(pyc: Path) -> Path | None:
    """The source this interpreter compiles into <pyc>, by its name. None when it is the
    file of another one, or no regular file: a pipe may say something else next time."""
    stem, tag, rest = pyc.name.rpartition(f".{sys.implementation.cache_tag}.pyc")
    if not stem or not tag or rest or pyc.is_symlink() or not pyc.is_file():
        return None
    return pyc.parent.parent / f"{stem}.py"


def _is_own_bytecode(pyc: Path, sums: dict[str, str]) -> bool:
    """A .pyc of a __pycache__ that is what this interpreter compiles from the source next
    to that directory, the one hashed in <sums>: running it is running that source. False
    in any doubt: planted, stale, orphan, of another interpreter or optimisation, a link."""
    source = _source_of(pyc)
    if source is None or str(source) not in sums:
        return False
    try:
        data, text = pyc.read_bytes(), source.read_bytes()
        if data[:PYC_HEADER] != _pyc_header(source):
            return False
        if hashlib.sha256(text).hexdigest() != sums[str(source)]:
            return False
        items = _marshal_items(data[PYC_HEADER:])
        # Its own file name: Python replaces it on load, wherever it is the module's.
        name = marshal.loads(data[PYC_HEADER:]).co_filename
        return _compiles_to(text, name, items)
    except Exception:  # whatever a file that is not ours raises: it is hashed instead
        return False


def _tree_entries(path: Path, sums: dict[str, str]) -> list[str] | None:
    """The entries of a directory that count, in name order, its __pycache__ last (it is
    compared with the sources hashed before). In a __pycache__, not the bytecode that says
    nothing its source does not (issue #140: Python writes it when it first imports a
    module); None when it holds nothing else, as if it was not there."""
    entries = sorted(os.listdir(path), key=lambda entry: (entry == "__pycache__", entry))
    if path.name != "__pycache__" or path.is_symlink():
        return entries
    return [entry for entry in entries if not _is_own_bytecode(path / entry, sums)] or None


def _hash_tree(
    digest: Any, name: str, path: Path, seen: frozenset[str], sums: dict[str, str]
) -> None:
    """Hash a file, or every entry of a directory in a fixed order, following links into
    directories; <sums> gets the content hash of each file. A directory already on the
    current path (a link loop) is hashed as a link to its target instead of walked. Raises
    OSError on anything unreadable (a dangling link, a directory it cannot list, a file it
    cannot read)."""
    real = os.path.realpath(path)
    if path.is_symlink() and not path.exists():
        raise OSError(f"dangling link: {path}")
    if path.is_file():
        sums[str(path)] = _sha256(path)
        digest.update(_fs_bytes(f"f\0{name}\0{_mode(path)}\0{sums[str(path)]}\0"))
    elif path.is_dir():
        if real in seen:
            digest.update(_fs_bytes(f"loop\0{name}\0{os.readlink(path)}\0"))
            return
        entries = _tree_entries(path, sums)
        if entries is None:
            return
        digest.update(_fs_bytes(f"d\0{name}\0"))
        for entry in entries:
            _hash_tree(digest, f"{name}/{entry}", path / entry, seen | {real}, sums)
    else:
        raise OSError(f"not a file or directory: {path}")


def _paths_part(digest: Any, section: str, names: tuple[str, ...]) -> bool:
    """Hash each of `names` (a file or a whole directory, links followed; bytecode
    included, as Python may run a .pyc instead of its source, unless it is exactly what
    that source compiles to), or mark it absent.
    False when any part cannot be read: no fingerprint then, never a stale green."""
    digest.update(f"{section}\0".encode())
    for name in names:
        path = ROOT / name
        try:
            if _absent(path):
                digest.update(_fs_bytes(f"absent\0{name}\0"))
                continue
            _hash_tree(digest, name, path, frozenset(), {})
        except OSError:
            return False
    return True


def _absent(path: Path) -> bool:
    """True only when nothing is there (no entry, or a parent that is a file). An entry
    that cannot be looked at (an untraversable parent) raises: it is unreadable, not
    absent."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    return False


def _untracked_part(digest: Any, rel: str) -> None:
    """An untracked file: git status gives only its name, so its content, whether it can be
    executed and, of a link, its target. Raises OSError when it cannot be read."""
    path = ROOT / rel
    if path.is_symlink():
        digest.update(_fs_bytes(f"link\0{rel}\0{os.readlink(path)}\0"))
    if path.is_file():
        digest.update(_fs_bytes(f"{rel}\0{_mode(path)}\0") + _sha256(path).encode())


def _unborn_head() -> str | None:
    """ "no-head" on a branch without a first commit; None when git cannot say what HEAD is."""
    branch = (_git_out("symbolic-ref", "-q", "HEAD") or "").strip()
    unborn = bool(branch) and _git_out("for-each-ref", branch) == ""
    return "no-head" if unborn else None


def _git_parts() -> tuple[list[str], list[str]] | None:
    """([HEAD, status, diff...], untracked names) as git tells them; None outside a git
    repo, or when any of its commands fails: a part of the tree is unknown then."""
    status = _git_out("status", "--porcelain=v1", "-z", "-uall")
    head = _git_out("rev-parse", "-q", "--verify", "HEAD")
    # The bytes themselves: no external diff or textconv filter of the user's git.
    raw = ("diff", "--binary", "--no-ext-diff", "--no-textconv")
    if head is not None:
        parts = [head, status, _git_out(*raw, "HEAD")]
    else:
        parts = [_unborn_head(), status, _git_out(*raw, "--cached"), _git_out(*raw)]
    untracked = _git_out("ls-files", "-o", "--exclude-standard", "-z")
    known = [part for part in parts if part is not None]
    if untracked is None or len(known) != len(parts):
        return None
    return known, [rel for rel in untracked.split("\0") if rel]


def working_tree_fingerprint() -> str | None:
    """Hash HEAD + status + diff + untracked contents + the check inputs + the toolkit
    behind the links; None outside a git repo or when a part cannot be read."""
    known = _git_parts()
    if known is None:
        return None
    parts, untracked = known
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode("utf-8", "surrogateescape"))
    try:
        for rel in untracked:
            _untracked_part(digest, rel)
    except OSError:  # an unreadable untracked file: no fingerprint, never a stale green
        return None
    if not _paths_part(digest, "check-inputs", CHECK_INPUTS):
        return None
    if not _paths_part(digest, "toolkit", TOOLKIT_LINKS):
        return None
    return digest.hexdigest()


def fingerprint() -> int:
    """Print the working-tree fingerprint; exit 1 when it cannot be computed."""
    fp = working_tree_fingerprint()
    if fp is None:
        return 1
    print(fp)
    return 0


# ── Entry point ──────────────────────────────────────────────────────────────


def _run_guard() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        payload = None  # fail closed (I9): an unreadable payload is a guard error
    try:
        guard_write(payload)
    except Blocked as blocked:
        print(blocked, file=sys.stderr)
        return BLOCK
    except Exception as exc:  # fail closed: a broken guard must not silently allow
        print(
            f"BLOCKED: harness guard error ({type(exc).__name__}: {exc}). "
            "Report it; do not work around it.",
            file=sys.stderr,
        )
        return BLOCK
    return 0


def commit_message(path: str, leaf: str) -> int:
    """Validate the documenter's close message before the harness commits it."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        say("FAIL", f"no close message at {path}: the close did not finish", sys.stderr)
        return 1
    subject = text.strip().splitlines()[0] if text.strip() else ""
    problems = []
    if not subject.endswith(f"[{leaf}]"):
        problems.append(f"the subject must end with [{leaf}]: {subject!r}")
    if RE_ATTRIBUTION.search(text):
        problems.append("it contains agent attribution")
    for problem in problems:
        say("FAIL", f"close message {path}: {problem}", sys.stderr)
    return 1 if problems else 0


COMMANDS: dict[str, Callable[[list[str]], int]] = {
    "write": lambda _: _run_guard(),
    "integrity": lambda _: integrity(),
    "seal": seal_command,
    "fingerprint": lambda _: fingerprint(),
    "setup-pending": lambda _: setup_pending(),
    "commit-message": lambda rest: commit_message(*rest) if len(rest) == 2 else _usage(),
}


def _usage() -> int:
    print(__doc__, file=sys.stderr)
    return 2


def main(argv: list[str]) -> int:
    os.chdir(ROOT)
    cmd, *rest = argv or [""]
    command = COMMANDS.get(cmd)
    return command(rest) if command else _usage()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

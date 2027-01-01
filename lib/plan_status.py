#!/usr/bin/env python3
"""`make status`: the whole plan at a glance — what is planned, done, in progress,
pending or blocked, every Codex gate verdict, and the next step to take.

Read-only and live: it reads feature_list.json (run `make plan` after editing
docs/plan/) and the verdict files in progress/ as they are now.

The NEXT STEP block (the step to take, from `next_step`) sits between the status
lines (Stack, Changelog, Releases, Roadmap, Parallel) and the first phase. Just above
it, a [WARN] names the untracked files that the close of the subtask in progress, or of
the one to start, would refuse (`_close_scope`, the rule of the close); without any, the
output is the same.

Parallel lines: while origin has a registered pair, `Parallel` shows both (owner, branch,
state). It only reads; without a pair the output is the same. When origin cannot be
asked, it says so in a clone that has seen the pair and stays silent in any other.

Issues lane: `make status` sums the issues planned on this branch (docs/plan/issues/)
up in one line, apart from the phases and their counters; `make status-issues`
breaks them down in the project view's format, then the shared queue read from
GitHub (open issues labelled priority:* and not status:in-progress). Without gh or
network the queue line says so and the rest prints as usual.

Phases, tasks and subtasks (and issues) print in ascending number, a blank line
between phases (and between issues).

Areas (GitHub Project mirror, opt-in): with `[[areas]]` in harness.toml each subtask
line shows its own Area, upper case and colored on a terminal (`task_area` on its own
files:, tests/ ignored, a tie to the first Area listed, no match = General). A task's
Area is the same rule on all its subtasks' files.

  plan_status.py [--by-area | --json | --issues]
                  (make status-area | make status-json | make status-issues)

--by-area groups whole tasks by Area (General last) instead of by phase; it needs
[[areas]]. --json prints the plan as data (`plan_json`): phases, tasks with their
Area (null without [[areas]]) and subtasks, and the issues. Invalid [[areas]] (or an
unreadable harness.toml) fail closed: --by-area / --json exit 1, the plain view
prints without any Area and names an [[areas]] error.
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import subprocess
import sys
import textwrap
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _changelog
import _close_scope
import _config
import _gate_run
import _harness
import _parallel
import _parallel_registry
import _pr
import _releases
import _resume
import _session_launch
import _stack
import _test_select
import _verdict as _verdicts
from _status import Kind, colored, paint, tag

Item = dict[str, Any]
OUT = sys.stdout
GH = os.environ.get("HARNESS_GH", "gh")
PRIORITIES = ("now", "next", "backlog")
TAGS: dict[str, tuple[str, Kind | None]] = {
    "done": ("[DONE]", "OK"),
    "baseline": ("[BASE]", "OK"),
    "in_progress": ("[WIP]", "WARN"),
    "blocked": ("[BLOCK]", "FAIL"),
    "pending": ("[TODO]", None),
}
GATE = "./harness/review_with_codex.sh"
GENERAL = _config.GENERAL
# An Area's color is its position in [[areas]] (cycling); General stays neutral grey.
AREA_COLORS = (
    "\033[0;36m",
    "\033[0;35m",
    "\033[0;34m",
    "\033[0;96m",
    "\033[0;95m",
    "\033[0;94m",
)
GENERAL_COLOR = "\033[0;90m"
STATUS_WIDTH = 8  # "[BLOCK] ": the subtask titles line up whatever the tag
ZERO_WIDTH = frozenset({"Mn", "Me", "Cf"})  # marks drawn over the previous character
JSON_SCHEMA = 1
TESTS_DIR = "tests"  # files under it never decide an Area
NEXT_TITLE = "NEXT STEP"
ORIGIN_TIMEOUT = 10  # seconds: `make status` never hangs on origin
PAIR_STATES = {"reserved": "reserved (not joined)"}
NEXT_INDENT = "  "
NEXT_WIDTH = 80  # the wrapped step, indent included, fits an 80-column terminal
NO_ISSUES = "No issues planned on this branch (docs/plan/issues/)."
RULE = "─" * 60
RE_START = re.compile(r"start subtask (\S+) \(")  # _start_step


def _verdict(path: Path) -> str:
    return _harness.read_verdict(path)


def _gate_state(path: Path, approved: str) -> str:
    verdict = _verdict(path)
    if verdict == approved:
        return paint(verdict, "OK", OUT)
    if verdict:
        return paint(f"{verdict} ({path})", "FAIL", OUT)
    return "pending Codex review"


def _subs(data: Item, pid: str) -> list[Item]:
    return [s for t in data["features"] if t["phase"] == pid for s in t["subtasks"]]


def _complete(sub: Item, pid: str) -> bool:
    return _harness.complete({**sub, "phase": pid})


def _complete_ids(data: Item) -> set[str]:
    return {s["id"] for t in data["features"] for s in t["subtasks"] if _complete(s, t["phase"])}


def _phase_line(data: Item, phase: Item) -> str:
    pid, subs = phase["id"], _subs(data, phase["id"])
    head = f"Phase {pid} — {phase['title']}"
    if not phase["tasks"]:
        return f"{head} · not broken down yet"
    done = sum(_complete(s, pid) for s in subs)
    if subs and done == len(subs):
        state = paint("done", "OK", OUT)
    else:
        state = _gate_state(_harness.phase_review(pid), "PHASE_APPROVED")
    line = f"{head} · {state} · {done}/{len(subs)} done"
    if subs and done == len(subs) and _shows_task_flow(pid):
        line += f" · close: {_verdict(_harness.phase_close(pid)) or '—'}"
    return line


def _shows_task_flow(pid: str) -> bool:
    """Task-flow columns only for a phase sealed tasks-only: every other phase prints
    exactly as before #62."""
    sealed = _harness.phase_seal(pid).is_file()
    return sealed and _harness.phase_flow(pid) == _harness.TASK_FLOW


def _task_line(task: Item, indent: str = "  ") -> str:
    line = f"{indent}{task['id']} {task['title']} · {task['status'].replace('_', ' ')}"
    if _shows_task_flow(str(task["phase"])):
        gate = _verdict(_harness.task_review(task["id"])) or "—"
        close = _verdict(_harness.task_close(task["id"])) or "—"
        line += f" · task gate: {gate} · close: {close}"
    return line


def _area_paint(text: str, name: str, areas: Sequence[_config.Area]) -> str:
    """`text` in the color of Area `name` (its place in [[areas]]; General neutral)."""
    names = [a.name for a in areas]
    code = AREA_COLORS[names.index(name) % len(AREA_COLORS)] if name in names else GENERAL_COLOR
    return colored(text, code, OUT)


def _area_tag(sub: Item, areas: Sequence[_config.Area]) -> str:
    """`[AREA] ` of the subtask's own files:, padded to the widest Area; "" without Areas."""
    name = task_area([str(f) for f in sub.get("files") or []], areas)
    if name is None:
        return ""
    label = f"[{name.upper()}]"
    width = max(_columns(f"[{n.upper()}]") for n in [*(a.name for a in areas), GENERAL]) + 1
    return _area_paint(label, name, areas) + " " * (width - _columns(label))


def _columns(text: str) -> int:
    """Terminal columns of `text`: wide (CJK) characters take two; combining,
    enclosing and format marks none."""
    return sum(
        0
        if unicodedata.category(c) in ZERO_WIDTH
        else 2
        if unicodedata.east_asian_width(c) in "WF"
        else 1
        for c in text
    )


def _sub_line(sub: Item, areas: Sequence[_config.Area] = (), indent: str = "    ") -> str:
    label, kind = TAGS.get(sub["status"], ("[?]", None))
    tag = paint(label, kind, OUT) + " " * (STATUS_WIDTH - len(label))
    line = f"{indent}{tag}{_area_tag(sub, areas)}{sub['id']} {sub['title']}"
    if sub["status"] == "in_progress":
        plan = _verdict(Path(f"progress/plan_review_{sub['id']}.md")) or "—"
        if plan == "PLAN_APPROVED" and _verdicts.plan_approval_problem(Path.cwd(), str(sub["id"])):
            plan += " (not valid)"
        code = _verdict(Path(f"progress/review_{sub['id']}.md")) or "—"
        line += f" · plan: {plan} · code: {code}"
    return line


def _stack_lines() -> list[str]:
    """The `Stack` line (issue #115), only in a project that uses the stack step."""
    state = _stack.label(Path("."))
    if state is None:
        return []
    kind: Kind = "OK" if state == _stack.APPROVED else "WARN"
    return [f"Stack      {paint(state, kind, OUT)}"]


def _release_lines() -> list[str]:
    """`Changelog` and `Releases` (docs/design/releases.md), activated projects only:
    a project that is not keeps its output as is (its one WARN is in `make check`)."""
    root = Path(".").resolve()
    if not _changelog.activated(root):
        return []
    pending = len(_changelog.fragment_paths(root))
    lines = [f"Changelog  {paint('activated', 'OK', OUT)} · {pending} fragment(s) to consolidate"]
    state = _releases.label(root)
    if state is not None:
        kind: Kind = "OK" if state == _releases.APPROVED else "WARN"
        lines.append(f"Releases   {paint(state, kind, OUT)}")
    return lines


def _roadmap_line() -> str:
    return f"Roadmap    {_gate_state(_harness.ROADMAP_REVIEW, 'ROADMAP_APPROVED')}"


def _ask_origin(*args: str) -> str | None:
    """Output of a git command that talks to origin, None when it fails. It never prompts
    (no terminal) and never takes longer than ORIGIN_TIMEOUT."""
    try:
        res = subprocess.run(
            ["git", *args],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            timeout=ORIGIN_TIMEOUT,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return res.stdout if res.returncode == 0 else None


def _closed_here(line: str) -> bool:
    """Closed in the origin/main this clone has: `make status` does not fetch it."""
    try:
        return _parallel.closed_in_main(line)
    except Exception:  # a plan of origin/main in any shape: status never fails on it
        return False


def _line_state(entry: _parallel_registry.Line) -> str:
    state = entry.state
    if state != "abandoned" and _closed_here(entry.id):
        state = "closed in origin/main"
    elif state != "abandoned" and entry.interrupt:
        state = f"paused by {entry.interrupt.id} ({entry.interrupt.branch})"
    return PAIR_STATES.get(state, state)


def _unknown_pair(reason: str) -> list[str]:
    return [f"Parallel   {paint(f'unknown: {reason}', 'WARN', OUT)}"]


def _pair_tag(oid: str) -> str | None:
    """The text of the pair's tag. Missing objects are downloaded, and no ref is written."""
    local = _parallel_registry._git("cat-file", "tag", oid)
    if local.returncode == 0:
        return local.stdout
    quiet = ("--quiet", "--no-tags", "--no-prune", "--no-write-fetch-head", "--refmap=")
    ref = _parallel_registry.REF
    if _ask_origin("fetch", *quiet, "--no-recurse-submodules", "origin", ref) is None:
        return None
    fetched = _parallel_registry._git("cat-file", "tag", oid)
    return fetched.stdout if fetched.returncode == 0 else None


def _pair_rows(tag: str) -> list[str]:
    try:
        found = _parallel_registry._read_message(tag)
    except _parallel_registry.RegistryError as exc:
        return _unknown_pair(exc.reason)
    rows = [f"{e.id} · {e.owner} · {e.branch} · {_line_state(e)}" for e in found.lines]
    return [f"{label:<11}{row}" for label, row in zip(("Parallel", ""), rows, strict=True)]


def _parallel_lines() -> list[str]:
    """Both lines of the pair that origin has now, [] when it has none. A clone that never
    saw a pair also prints nothing when origin cannot be asked."""
    if "origin" not in (_git_line("remote") or "").split():
        return []
    ref = _parallel_registry.REF
    listed = _ask_origin("ls-remote", "origin", ref)
    if listed is None:
        seen = _git_line("for-each-ref", _parallel_registry.CACHE)
        return _unknown_pair("cannot reach origin") if seen else []
    oid = next((row.split()[0] for row in listed.splitlines() if row.endswith(f"\t{ref}")), "")
    if not oid:
        return []
    tag = _pair_tag(oid)
    return _unknown_pair("cannot read the pair in origin") if tag is None else _pair_rows(tag)


def _number(item: Item) -> tuple[int, ...]:
    """The sort key of a phase, task or subtask id: 1.2 before 1.10."""
    return tuple(int(p) if p.isdigit() else 0 for p in str(item["id"]).split("."))


def _phases(data: Item) -> list[Item]:
    return sorted(data["phases"], key=_number)


def _tasks(data: Item, pid: str) -> list[Item]:
    return sorted((t for t in data["features"] if t["phase"] == pid), key=_number)


def _subs_of(task: Item) -> list[Item]:
    return sorted(task["subtasks"], key=_number)


def _next_block(step: str) -> list[str]:
    """`NEXT STEP` and the step under it, wrapped (whole words: a command or a path is
    never cut) and indented; both in the color the `Next:` line had."""
    wrapped = textwrap.wrap(
        step,
        NEXT_WIDTH - len(NEXT_INDENT),
        break_long_words=False,
        break_on_hyphens=False,
    )
    return [paint(NEXT_TITLE, "SKIP", OUT), *(NEXT_INDENT + paint(w, "SKIP", OUT) for w in wrapped)]


def _with_next(lines: list[str], at: int, step: str) -> list[str]:
    """`lines` with the NEXT STEP block at index `at`, a blank line above and below it
    (never at the very start or end, and never two blank lines in a row)."""
    before, after = lines[:at], lines[at:]
    above = [""] if before and before[-1] != "" else []
    below = [""] if after and after[0] != "" else []
    return [*before, *above, *_next_block(step), *below, *after]


def _tree(data: Item, areas: Sequence[_config.Area]) -> list[str]:
    lines: list[str] = []
    for index, phase in enumerate(_phases(data)):
        lines += [""] * bool(index) + [_phase_line(data, phase)]
        for task in _tasks(data, phase["id"]):
            lines.append(_task_line(task))
            lines += [_sub_line(s, areas) for s in _subs_of(task)]
    return lines


def _area_tree(data: Item, areas: Sequence[_config.Area], by_task: dict[str, str]) -> list[str]:
    """`--by-area`: whole tasks grouped by their Area, in the configured order, General
    last. Inside an Area each phase with tasks of that Area is a subtitle (the plain
    view's phase header, counts included), then its tasks one level down."""
    lines: list[str] = []
    for name in [*(a.name for a in areas), GENERAL]:
        tasks = [t for t in data["features"] if by_task.get(str(t["id"])) == name]
        if not tasks:
            continue
        head = _area_paint(name.upper(), name, areas)
        lines.append(f"Area {head} · {len(tasks)} task{'s' * (len(tasks) != 1)}")
        for phase in _phases(data):
            mine = sorted((t for t in tasks if t["phase"] == phase["id"]), key=_number)
            if not mine:
                continue
            lines.append(f"  {_phase_line(data, phase)}")
            for task in mine:
                lines.append(_task_line(task, indent="    "))
                lines += [_sub_line(s, areas, "      ") for s in _subs_of(task)]
    return lines


# ── Areas (GitHub Project mirror) ────────────────────────────────────────────


def _area_path(raw: str) -> str | None:
    """The project-relative path that may decide an Area: None for tests/ and for a
    path outside the project."""
    path = posixpath.normpath(raw)
    if path in (".", "..") or path.startswith(("/", "../")):
        return None
    return None if path.split("/", 1)[0] == TESTS_DIR else path


def _area_index(path: str, areas: Sequence[_config.Area]) -> int | None:
    """The first Area (in the configured order) whose globs match the path."""
    for index, area in enumerate(areas):
        if any(_session_launch.matches(path, glob) for glob in area.paths):
            return index
    return None


def task_area(files: Iterable[str], areas: Sequence[_config.Area]) -> str | None:
    """The Area of a task from its subtasks' files: the one that gathers most distinct
    files (each counts for its first matching Area; tests/ are ignored), a tie to the
    first Area listed, General when none matches; None without Areas (opt-in).
    Pure: no I/O, the single rule for `make status` and the Project sync."""
    if not areas:
        return None
    counts = [0] * len(areas)
    for path in dict.fromkeys(p for p in map(_area_path, files) if p is not None):
        index = _area_index(path, areas)
        if index is not None:
            counts[index] += 1
    best = max(counts)
    return areas[counts.index(best)].name if best else GENERAL


def _unit_files(unit: Item) -> list[str]:
    return [str(f) for sub in unit.get("subtasks") or [] for f in sub.get("files") or []]


def plan_areas(data: Item, areas: Sequence[_config.Area]) -> dict[str, str]:
    """Task id (and issue id) -> its Area, from feature_list.json data; {} without Areas."""
    if not areas:
        return {}
    units = [*data.get("features", []), *data.get("issues", [])]
    return {str(u["id"]): task_area(_unit_files(u), areas) or GENERAL for u in units}


def _sub_json(sub: Item) -> Item:
    return {
        "id": sub["id"],
        "title": sub.get("title", ""),
        "status": sub.get("status", "pending"),
        "files": list(sub.get("files") or []),
    }


def _task_json(task: Item, area: str | None) -> Item:
    return {
        "id": task["id"],
        "title": task.get("title", ""),
        "status": task.get("status", "pending"),
        "area": area,
        "subtasks": [_sub_json(s) for s in task.get("subtasks") or []],
    }


def _issue_json(issue: Item, area: str | None) -> Item:
    subs = issue.get("subtasks") or []
    return {
        "id": issue["id"],
        "number": issue.get("number"),
        "title": issue.get("title", ""),
        "type": issue.get("type", ""),
        "priority": issue.get("priority", ""),
        "done": sum(s.get("status") == "done" for s in subs),
        "total": len(subs),
        "area": area,
        "subtasks": [_sub_json(s) for s in subs],
    }


def plan_json(data: Item, areas: Sequence[_config.Area]) -> Item:
    """The plan as data (`--json`): phase / task / subtask with status and Area. Reads
    the phase verdicts under progress/, so it runs from the project root."""
    by_unit = plan_areas(data, areas)
    phases = []
    for phase in data.get("phases", []):
        pid = str(phase["id"])
        subs = _subs(data, pid)
        tasks = [t for t in data.get("features", []) if t["phase"] == pid]
        phases.append(
            {
                "id": pid,
                "title": phase.get("title", ""),
                "verdict": _verdict(_harness.phase_review(pid)),
                "done": sum(_complete(s, pid) for s in subs),
                "total": len(subs),
                "tasks": [_task_json(t, by_unit.get(str(t["id"]))) for t in tasks],
            }
        )
    issues = [_issue_json(i, by_unit.get(str(i["id"]))) for i in data.get("issues", [])]
    return {
        "schema": JSON_SCHEMA,
        "areas": [a.name for a in areas],
        "phases": phases,
        "issues": issues,
    }


def _summary(data: Item) -> str:
    subs = [s for t in data["features"] for s in t["subtasks"]]
    n = {st: sum(s["status"] == st for s in subs) for st in TAGS}
    base = f" · {n['baseline']} baseline" if n["baseline"] else ""
    return (
        f"{n['done']} done{base} · {n['in_progress']} in progress · {n['pending']} pending"
        f" · {n['blocked']} blocked  ({len(subs)} subtasks)"
    )


# ── issues lane ──────────────────────────────────────────────────────────────


def _issue_line(issue: Item) -> str:
    subs = issue["subtasks"]
    head = f"{issue['id']} {issue['title']}"
    tail = f"{issue['type']} · priority {issue['priority']}"
    if not subs:
        return f"{head} · planning · {tail}"
    done = sum(s["status"] == "done" for s in subs)
    if done == len(subs):
        state = paint("done", "OK", OUT)
    else:
        state = _gate_state(_harness.issue_review(issue["id"]), "ISSUE_APPROVED")
    return f"{head} · {state} · {done}/{len(subs)} done · {tail}"


def _issue_number(issue: Item) -> tuple[int, ...]:
    """The sort key of an issue: its GitHub number (ISS-9 before ISS-14)."""
    number = str(issue.get("number") or str(issue["id"]).rsplit("-", 1)[-1])
    return (int(number),) if number.isdigit() else (0,)


def _issues_tree(data: Item, areas: Sequence[_config.Area]) -> list[str]:
    """`make status-issues`: the issues lane in the project view's format: number
    order, a blank line between issues, each subtask with its own Area."""
    issues: list[Item] = sorted(data.get("issues", []), key=_issue_number)
    if not issues:
        return [NO_ISSUES]
    lines = ["Issues"]
    for index, issue in enumerate(issues):
        lines += [""] * bool(index) + [f"  {_issue_line(issue)}"]
        lines += [_sub_line(s, areas) for s in _subs_of(issue)]
    subs = [s for i in issues for s in i["subtasks"]]
    done = sum(s["status"] == "done" for s in subs)
    plural = "s" * (len(issues) != 1)
    lines += [RULE, f"{len(issues)} issue{plural} · {done}/{len(subs)} issue subtasks done"]
    return lines


def _issues_summary(data: Item) -> list[str]:
    """`make status`: one line for the issues lane (nothing without issues)."""
    issues: list[Item] = data.get("issues", [])
    if not issues:
        return []
    open_ = [i for i in issues if not (i["subtasks"] and _issue_done(i))]
    busy = sum(any(s["status"] == "in_progress" for s in i["subtasks"]) for i in open_)
    return ["", f"Issues: {len(open_)} open · {busy} in progress → make status-issues"]


def _issue_done(issue: Item) -> bool:
    return all(s["status"] == "done" for s in issue["subtasks"])


def github_queue() -> list[Item] | None:
    """Queued issues on GitHub (now, next, backlog), or None when gh is unreachable."""
    cmd = [GH, "issue", "list", "--state", "open", "--limit", "200"]
    cmd += ["--json", "number,title,labels,assignees"]
    try:
        res = subprocess.run(cmd, text=True, capture_output=True, check=False, timeout=15)
        found = json.loads(res.stdout) if res.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if not isinstance(found, list):
        return None
    queue = []
    for issue in found:
        labels = [lb["name"] for lb in issue.get("labels", [])]
        prio = [lb.split(":", 1)[1] for lb in labels if lb.startswith("priority:")]
        if prio and prio[0] in PRIORITIES and "status:in-progress" not in labels:
            queue.append({"number": issue["number"], "title": issue["title"], "priority": prio[0]})
    return sorted(queue, key=lambda i: (PRIORITIES.index(i["priority"]), i["number"]))


def _queue_lines(data: Item, queue: list[Item] | None) -> list[str]:
    if queue is None:
        if not data.get("issues"):
            return []  # a project that does not use issues: no noise
        return ["", "Issue queue (GitHub) unavailable (gh not reachable)"]
    if not queue and not data.get("issues"):
        return []
    lines = ["", "Issue queue (GitHub)"]
    lines += [f"  #{i['number']} {i['title']} · {i['priority']}" for i in queue] or ["  empty"]
    return lines


def _start_step(sid: str) -> str:
    return f"start subtask {sid} (leader: in_progress + make plan)"


def _untracked_lines(data: Item, step: str) -> list[str]:
    """The warning of the untracked files that the close of the current subtask, or of the
    one `step` starts, would refuse: said now, not when its work is done."""
    leaves = _harness.leaves(data)
    current = [leaf for leaf in leaves if leaf["status"] == "in_progress"]
    if not current and (start := RE_START.match(step)):
        current = [leaf for leaf in leaves if str(leaf["id"]) == start[1]]
    if len(current) != 1:
        return []
    texts = _close_scope.untracked_warnings(Path.cwd(), str(current[0]["id"]), current[0])
    return [tag("WARN", OUT) + text for text in texts]


def _git_line(*args: str) -> str | None:
    try:
        res = subprocess.run(
            ["git", *args], text=True, errors="replace", capture_output=True, check=False
        )
    except OSError:
        return None
    return res.stdout.strip() if res.returncode == 0 else None


def _done_issue_next(issue: Item) -> str | None:
    """A finished issue: merge its PR (on its branch), then resume an interrupted task."""
    branch = _git_line("branch", "--show-current") or ""
    on_issue = not branch or branch.split("/", 1)[-1].startswith(f"{issue['id']}-")
    resume = issue.get("interrupts")
    if on_issue:
        step = f"issue {issue['id']} is done: merge its PR (Closes #{issue['number']})"
        return f"{step}, then resume task {resume}: harness/issue.sh resume" if resume else step
    if resume and _git_line("merge-base", "--is-ancestor", "HEAD", str(resume)) is None:
        return f"resume task {resume}: harness/issue.sh resume"
    return None


def _issue_gate_next(iid: str) -> str | None:
    verdict = _verdict(_harness.issue_review(iid))
    if verdict != "ISSUE_APPROVED" and (capped := _capped("issue", iid)):
        return capped
    if verdict == "CHANGES_REQUESTED":
        return f"fix the breakdown of issue {iid} ({_harness.issue_review(iid)}), then issue gate"
    if verdict != "ISSUE_APPROVED":
        return f"issue gate: {GATE} issue {iid}"
    return _seal_failed("issue", iid, f"issue {iid}")


def _issue_next(data: Item, issue: Item) -> str | None:
    iid, subs = issue["id"], issue["subtasks"]
    if not subs:
        return f"break down issue {iid} into subtask specs"
    current = next((s for s in subs if s["status"] == "in_progress"), None)
    # Never work under an approved breakdown its gate failed to seal (issue #46).
    seal = _seal_failed("issue", iid, f"issue {iid}")
    if seal or current:
        return seal or _leaf_next(str(current["id"] if current else ""))
    if all(s["status"] == "done" for s in subs):
        return _done_issue_next(issue)
    gate = _issue_gate_next(iid)
    if gate:
        return gate
    finished = _complete_ids(data) | {s["id"] for s in subs if s["status"] == "done"}
    ready = [s for s in subs if s["status"] == "pending" and set(s["depends"]) <= finished]
    if ready:
        return _start_step(str(ready[0]["id"]))
    return f"resolve blocked subtask(s) of issue {iid}"


def _lane_next(data: Item, queue: list[Item] | None) -> str | None:
    """Issue steps that come before the phase flow: an issue planned on this branch,
    then a `now` issue waiting in the queue (it may interrupt a task, but only between
    subtasks). A task subtask in progress is left to the phase flow, exactly as before."""
    if any(s["status"] == "in_progress" for t in data["features"] for s in t["subtasks"]):
        return None
    for issue in data.get("issues", []):
        step = _issue_next(data, issue)
        if step:
            return step
    urgent = [i for i in queue or [] if i["priority"] == "now"]
    if urgent:
        n = urgent[0]["number"]
        return f"start issue #{n} (now): make issue-start N={n}"
    return None


# ── next step ────────────────────────────────────────────────────────────────


def _capped(gate: str, fid: str) -> str | None:
    """`needs human ...` once a gate hit [review] max_rounds (issue #42) or used its
    attempt budget (issue #46): the gate itself would refuse to launch."""
    try:
        capped = _pr.needs_human(gate, fid) if _pr.capped(gate, fid) else None
    except _config.ConfigError as exc:
        return f"fix {_config.CONFIG_FILE}: {exc}"
    return capped or _budget(gate, fid)


def _budget(step: str, fid: str) -> str | None:
    """`needs human (N failed attempts) ...` once a step used its budget (issue #46)."""
    try:
        return _resume.needs_human(step, fid)
    except _config.ConfigError as exc:
        return f"fix {_config.CONFIG_FILE}: {exc}"
    except _resume.LedgerError as exc:
        return f"needs human: {exc}"


def _manual() -> bool:
    try:
        return _config.load(Path.cwd()).codex_mode == "manual"
    except _config.ConfigError:
        return False  # _capped and _budget report it


def _approval(sid: str) -> str:
    """fresh | stale | missing | unknown: does the bound code approval cover the tree?"""
    runs = _resume.runs_dir()
    if runs is None:
        return "unknown"
    path = runs / f"code.approved_{sid}.json"
    if not path.is_file():
        return "missing"
    try:
        stale = _gate_run.is_stale(
            _gate_run.load_attempt(path), _gate_run.current_attempt(sid, 0, "")
        )
    except (ValueError, OSError):
        return "stale"
    return "stale" if stale else "fresh"


def _plan_next(sid: str, plan: str) -> str:
    if capped := _capped("plan", sid):
        return capped
    reason = _resume.last_failure_reason("plan", sid)
    if plan == "CHANGES_REQUESTED":  # the requested changes come first, a crash or not
        why = f" (last attempt: {reason})" if reason else ""
        return f"fix the spec of {sid} (progress/plan_review_{sid}.md), then plan gate{why}"
    if reason:
        return f"plan gate again (last attempt: {reason}): {GATE} plan {sid}"
    return f"plan gate: {GATE} plan {sid}"


def _seal_next(sid: str) -> str | None:
    """A plan gate (auto mode) that approved but did not seal: a seal failure since its
    last outcome (an older seal file may cover the old tests), or no seal at all after
    a failed attempt. Run it again so it seals. With no ledger evidence nothing changes
    (as before #46); manual mode records no attempt, the human seals there."""
    if error := _resume.ledger_error("plan", sid):  # its seal history cannot be trusted
        return f"needs human: {error}"
    reason = _resume.seal_failure("plan", sid)
    if reason is None and not Path(f"progress/acceptance_{sid}.sha256").is_file():
        reason = _resume.last_failure_reason("plan", sid)
    if reason is None:
        return None
    if _manual():  # the evidence predates a switch to manual mode: the human seals
        return f"needs human: seal the approved plan of {sid} (human only): {GATE} seal {sid}"
    return _budget("plan", sid) or (
        f"finish the seal of {sid} (PLAN_APPROVED, last attempt: {reason}): "
        f"plan gate again: {GATE} plan {sid}"
    )


def _code_next(sid: str, code: str) -> str:
    if capped := _capped("code", sid):
        return capped
    reason = _resume.last_failure_reason("code", sid)
    if reason and reason.startswith("check red"):
        return (
            f"fix {sid}: the check was red at its last code gate ({reason}), "
            f"then code gate: {GATE} code {sid}"
        )
    if code == "CHANGES_REQUESTED":  # the requested changes come first, a crash or not
        why = f" (last attempt: {reason})" if reason else ""
        return f"fix {sid} (progress/review_{sid}.md), then code gate{why}"
    if reason:
        return f"code gate again (last attempt: {reason}): {GATE} code {sid}"
    return f"implement {sid} (implementer), then code gate: {GATE} code {sid}"


def _close_next(sid: str) -> str:
    if _resume.last_failure_reason("code", sid):  # a later code attempt failed
        return _code_next(sid, "APPROVED")
    state = _approval(sid) if _resume.has_attempts("code", sid) else "unknown"
    if state in ("stale", "missing"):  # only with ledger evidence (else as before #46)
        why = "no longer covers the tree" if state == "stale" else "has no gate record"
        return _budget("code", sid) or (
            f"the code approval of {sid} {why}: code gate again: {GATE} code {sid}"
        )
    if budget := _budget("close", sid):
        return budget
    msg = Path(f"progress/close_{sid}.msg")
    reason = _resume.last_failure_reason("close", sid)
    # The documenter wrote the message, then the commit failed (or never ran): with a
    # failed close, or with an approval that still covers the tree (`doc` refuses
    # then), the step is to commit it.
    if msg.is_file() and (reason or _approval(sid) == "fresh"):
        why = f", last attempt: {reason}" if reason else ""
        return f"retry the close of {sid} ({msg} is waiting{why}): {GATE} close {sid}"
    why = f" (last attempt: {reason})" if reason else ""
    return f"close: {GATE} doc {sid}{why}"


def _leaf_next(sid: str) -> str:
    """The next step of the single in_progress leaf, from its artifacts (issue #46)."""
    plan = _verdict(Path(f"progress/plan_review_{sid}.md"))
    if plan != "PLAN_APPROVED":
        return _plan_next(sid, plan)
    code = _verdict(Path(f"progress/review_{sid}.md"))
    if _verdicts.plan_approval_problem(Path.cwd(), sid) and not (
        code == "APPROVED" and _approval(sid) == "fresh"  # no more code is to be written
    ):
        return _plan_next(sid, "")  # as if its gate had not run
    if seal := _seal_next(sid):
        return seal
    if code != "APPROVED":
        return _code_next(sid, code)
    if error := _resume.ledger_error("code", sid):  # its history cannot be trusted
        return f"needs human: {error}"
    return _close_next(sid)


DOC_REPAIRABLE = (
    "the reference doc fails the doc gate",
    "the changelog fragment of the close is missing or invalid",  # rel1rev #4
)


def _doc_repair_next(sid: str, reason: str) -> str | None:
    """Issue #133: a close red because of its reference doc (or, activated, its owed
    changelog fragment) is repaired by `doc`; a repair that went out of scope, or ran
    out, waits for the human."""
    if any(key in reason for key in ("outside the reference doc", "the repairs ran out")):
        return (
            f"needs human: the close of {sid} failed ({reason}): the human checks its "
            "reference doc, its changelog fragment and the tree"
        )
    if any(key in reason for key in DOC_REPAIRABLE):
        return _budget("close", sid) or f"close: {GATE} doc {sid} (last attempt: {reason})"
    return None


def _pending_close(leaves: list[Item], active: str) -> str | None:
    """Evidence of an interrupted close: the spec says done (the documenter's edit),
    no close commit, and the ledger says the close failed."""
    for leaf in leaves:
        sid = str(leaf["id"])
        error = _resume.ledger_error("close", sid) if leaf["status"] == "done" else None
        if error and not _harness.tagged_commits(sid):
            return f"needs human: {error}; {sid} says done but has no close commit"
        reason = _resume.last_failure_reason("close", sid)
        if not (leaf["status"] == "done" and reason) or _harness.tagged_commits(sid):
            continue
        msg = Path(f"progress/close_{sid}.msg")
        if active:
            return f"needs human: the close of {sid} failed ({reason}){active}"
        if _approval(sid) != "fresh":  # a retry would only be refused again
            return (
                f"needs human: the close of {sid} failed ({reason}) and its code approval no "
                "longer covers the tree, while its spec already says done"
            )
        if not msg.is_file():  # the documenter stopped after `status: done`, before its message
            return (
                f"needs human: the close of {sid} stopped before its commit ({reason}): its spec "
                "says done but no close commit and no message exist"
            )
        return (
            _doc_repair_next(sid, reason)
            or _budget("close", sid)
            or (
                f"retry the close of {sid} ({msg} is waiting, last attempt: {reason}): "
                f"{GATE} close {sid}"
            )
        )
    return None


RED_SUITE = ("check red after the close commit", "no green check for this exact state")


def _red_suite_next(tid: str, pid: str, reason: str) -> str | None:
    """Tiered suite: the full suite runs first for the PR of a finished task. Red there,
    a retry would only be red again: its task-close says what broke, and lets the subtask
    that repairs it through. None in any other case (the PR is retried)."""
    if reason not in RED_SUITE or tid.startswith("ISS-") or _harness.task_closed(tid, pid):
        return None
    if not _test_select.is_on(Path.cwd()):
        return None
    if not _test_select.last_close(Path.cwd(), tid):  # its verdict is older than the red PR
        return _capped("task-close", tid) or f"task-close gate: {GATE} task-close {tid}"
    return _close_gate_next("task-close", tid, _harness.task_close(tid), "TASK_CLOSE_APPROVED")


def _pending_pr(leaves: list[Item], active: str) -> str | None:
    for tid in _resume.failed_prs():
        owned = [leaf for leaf in leaves if str(leaf["id"]).rsplit(".", 1)[0] == tid]
        if not owned or not all(_harness.complete(leaf) for leaf in owned):
            continue
        reason = _resume.last_failure_reason("pr", tid) or "unreadable ledger"
        if active:
            return f"needs human: the PR of {tid} did not go through ({reason}){active}"
        if step := _red_suite_next(tid, str(owned[0]["phase"]), reason):
            return step
        return _budget("pr", tid) or (
            f"retry the PR of {tid} (last attempt: {reason}): {GATE} pr {tid}"
        )
    return None


def _resume_next(data: Item) -> str | None:
    """Steps that come before everything else (issue #46): a broken invariant, a close
    whose commit failed after the spec said done, a PR that did not go through."""
    if run := _resume.running():  # a gate, close or PR still at work: never a second one
        return _resume.wait_text(run)
    if _resume.index_stale():  # the specs moved on: derive nothing from the old index
        return _resume.STALE_INDEX
    leaves = _harness.leaves(data)
    started = [str(leaf["id"]) for leaf in leaves if leaf["status"] == "in_progress"]
    if len(started) > 1:
        return (
            f"needs human: {len(started)} subtasks are in_progress ({', '.join(started)}); "
            "exactly one may be: the human fixes their specs, then make plan"
        )
    active = f"; {started[0]} is in_progress meanwhile" if started else ""
    return _pending_close(leaves, active) or _pending_pr(leaves, active)


def _close_gate_next(gate: str, fid: str, path: Path, approved: str) -> str:
    verdict = _verdict(path)
    if verdict != approved and (capped := _capped(gate, fid)):
        return capped
    what = "task" if gate == "task-close" else "phase"
    # Tiered suite: no subtask can repair it until a run of this task-close counts.
    if what == "task" and _test_select.last_close(Path.cwd(), fid) == "void":
        return (
            f"commit or remove any loose change, then task-close gate again (its last run does "
            f"not count: no verdict, or a red check of no commit): {GATE} task-close {fid}"
        )
    if verdict == "CHANGES_REQUESTED":
        return (
            f"fix the gaps of {what} {fid} ({path}): new subtask(s) for them, "
            f"then {gate} gate: {GATE} {gate} {fid}"
        )
    return f"{gate} gate: {GATE} {gate} {fid}"


def _task_gate_next(tid: str) -> str | None:
    path = _harness.task_review(tid)
    verdict = _verdict(path)
    if verdict == "TASK_APPROVED":
        return _seal_failed("task", tid, f"task {tid}")
    if capped := _capped("task", tid):
        return capped
    if verdict == "CHANGES_REQUESTED":
        return f"fix the breakdown of task {tid} ({path}), then task gate: {GATE} task {tid}"
    return f"task gate: {GATE} task {tid} (then the user's OK)"


def _task_flow_next(data: Item, pid: str) -> str:
    """Task flow (issue #62): kickoff, task gate, subtasks, task-close; phase-close."""
    tasks = [t for t in data["features"] if t["phase"] == pid]
    previous = None
    for task in tasks:
        tid, subs = str(task["id"]), task["subtasks"]
        if subs and all(_complete(s, pid) for s in subs):
            if previous and not _harness.task_closed(previous, pid):
                path = _harness.task_close(previous)
                return _close_gate_next("task-close", previous, path, "TASK_CLOSE_APPROVED")
            previous = tid
            continue
        if previous and not _harness.task_closed(previous, pid):
            path = _harness.task_close(previous)
            return _close_gate_next("task-close", previous, path, "TASK_CLOSE_APPROVED")
        if not subs:
            after = f" (review what task {previous} delivered first)" if previous else ""
            return (
                f"kickoff task {tid}{after}: one question at a time if the plan no longer "
                "fits, then write its subtask specs + make plan (claude-planner)"
            )
        if _harness.task_approved(tid, pid):
            gate = _seal_failed("task", tid, f"task {tid}")
        else:
            gate = _task_gate_next(tid)
        return gate or _phase_next(data, pid)
    if previous and not _harness.task_closed(previous, pid):
        path = _harness.task_close(previous)
        return _close_gate_next("task-close", previous, path, "TASK_CLOSE_APPROVED")
    path = _harness.phase_close(pid)
    return _close_gate_next("phase-close", pid, path, "PHASE_CLOSE_APPROVED")


def _phase_next(data: Item, pid: str) -> str:
    subs = _subs(data, pid)
    current = next((s for s in subs if s["status"] == "in_progress"), None)
    if current:
        return _leaf_next(current["id"])
    finished = _complete_ids(data)
    ready = [s for s in subs if s["status"] == "pending" and set(s["depends"]) <= finished]
    if ready:
        return _start_step(str(ready[0]["id"]))
    blocked = [s["id"] for s in subs if s["status"] == "blocked"]
    return f"resolve blocked subtask(s): {', '.join(blocked) or 'see dependencies'}"


def _seal_failed(gate: str, fid: str, what: str) -> str | None:
    """An approved plan-level gate whose last attempt failed at the seal (issue #46):
    run the gate again so it seals (auto mode; manual mode records no attempt)."""
    if error := _resume.ledger_error(gate, fid):  # its seal history cannot be trusted
        return f"needs human: {error}"
    reason = _resume.seal_failure(gate, fid)
    if not reason:
        return None
    single = gate in ("roadmap", "stack")  # gates that take no id
    cmd = f"{GATE} {gate}" if single else f"{GATE} {gate} {fid}"
    if _manual():  # manual mode: only the human seals
        target = gate if single else f"{gate} {fid}"
        return f"needs human: seal {what} (human only): {GATE} seal {target}"
    return _budget(gate, fid) or (
        f"finish the seal of {what} (last attempt: {reason}): {gate} gate again: {cmd}"
    )


STACK_STEP = (
    "ask the leader to define the stack (stack step: one question at a time -> "
    "docs/stack.md), then stack gate"
)
STACK_NEXT = {
    _stack.CHANGED: f"docs/stack.md changed since STACK_APPROVED: stack gate again: {GATE} stack",
    _stack.REJECTED_STATE: f"fix the stack ({_stack.STACK_REVIEW}), then stack gate: {GATE} stack",
    _stack.MISSING: STACK_STEP,
    _stack.DRAFT: STACK_STEP,
    _stack.UNREVIEWED: f"stack gate: {GATE} stack",
}


def _stack_next() -> str | None:
    """The stack step (issue #115): before the discovery, and again whenever
    docs/stack.md changed after its approval. None when it does not apply."""
    root = Path(".")
    state = _stack.state(root) if _stack.required(root) else _stack.OK_STATE
    if state == _stack.OK_STATE:
        return None
    if state == _stack.UNSEALED:
        return _seal_failed("stack", "stack", "the stack") or (
            f"needs human: seal the stack (human only): {GATE} seal stack"
        )
    return _capped("stack", "stack") or STACK_NEXT[state]


def _roadmap_next(data: Item) -> str | None:
    """The step before any phase work, or None once the roadmap is approved."""
    if not data["phases"]:
        return "ask the leader to plan the project (discovery → PLAN.md + every phase)"
    roadmap = _verdict(_harness.ROADMAP_REVIEW)
    if roadmap != "ROADMAP_APPROVED" and (capped := _capped("roadmap", "roadmap")):
        return capped
    if roadmap == "CHANGES_REQUESTED":
        return f"fix the roadmap ({_harness.ROADMAP_REVIEW}), then roadmap gate: {GATE} roadmap"
    if roadmap != "ROADMAP_APPROVED":
        return f"roadmap gate: {GATE} roadmap"
    return _seal_failed("roadmap", "roadmap", "the roadmap")


def _current_phase(data: Item) -> Item | None:
    """The first phase that is not done (phases are worked one at a time)."""
    phases: list[Item] = data["phases"]
    for phase in phases:
        subs = _subs(data, phase["id"])
        if not subs or not all(_complete(s, phase["id"]) for s in subs):
            return phase
        if not _harness.phase_closed(str(phase["id"])):
            return phase
    return None


def _unbroken_next(data: Item, pid: str, flow: str) -> str | None:
    """The breakdown step of a phase not broken down yet, or None."""
    phase = next(p for p in data["phases"] if p["id"] == pid)
    if flow == _harness.TASK_FLOW and not phase["tasks"]:
        return (
            f"break down phase {pid} into tasks (tasks only: titles, goals, layers, order; "
            "no subtask specs), then phase gate"
        )
    if flow != _harness.TASK_FLOW and not _subs(data, pid):
        return f"break down phase {pid} into tasks and subtask specs"
    return None


def _breakdown_next(data: Item, pid: str) -> str:
    flow = _harness.phase_flow(pid)
    if unbroken := _unbroken_next(data, pid, flow):
        return unbroken
    verdict = _verdict(_harness.phase_review(pid))
    if verdict != "PHASE_APPROVED" and (capped := _capped("phase", pid)):
        return capped
    if verdict == "CHANGES_REQUESTED":
        return f"fix the breakdown of phase {pid} ({_harness.phase_review(pid)}), then phase gate"
    if verdict != "PHASE_APPROVED":
        return f"phase gate: {GATE} phase {pid}"
    if seal := _seal_failed("phase", pid, f"phase {pid}"):
        return seal
    task_flow = flow == _harness.TASK_FLOW or not _harness.phase_exempt(pid)
    return _task_flow_next(data, pid) if task_flow else _phase_next(data, pid)


def next_step(data: Item, queue: list[Item] | None = None) -> str:
    early = _resume_next(data) or _stack_next() or _lane_next(data, queue) or _roadmap_next(data)
    if early:
        return early
    phase = _current_phase(data)
    return _breakdown_next(data, phase["id"]) if phase else "all planned work is done"


def _load_areas() -> tuple[tuple[_config.Area, ...], _config.ConfigError | None]:
    """(the project's Areas, the error that voids them): never raises."""
    try:
        return _config.load_areas(Path.cwd()), None
    except _config.ConfigError as exc:
        return (), exc


def _args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="plan_status.py", description="make status")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--by-area", action="store_true", help="group the tasks by Area")
    mode.add_argument("--json", action="store_true", help="print the plan as data")
    mode.add_argument("--issues", action="store_true", help="the issues lane alone")
    return ap.parse_args(argv)


def _lane_queue() -> tuple[bool, list[Item] | None]:
    """(the project uses the issues lane, its GitHub queue). Only such a project
    (docs/plan/issues/, shipped with new projects and added by --migrate) asks GitHub:
    the others stay offline as before."""
    lane = (_harness.FEATURES_FILE.parent / "docs/plan/issues").is_dir()
    return lane, github_queue() if lane else None


def _text(
    data: Item, areas: tuple[_config.Area, ...], by_area: bool, notes: Sequence[str] = ()
) -> list[str]:
    """`make status` / `make status-area`: the NEXT STEP block between the status lines
    (`notes` last among them) and the first phase (or Area), the issues lane as one
    summary line."""
    status = [*_stack_lines(), *_release_lines()]
    _, queue = _lane_queue()
    step = next_step(data, queue)
    notes = [*notes, *_untracked_lines(data, step)]
    pair = _parallel_lines()
    if not data["phases"]:
        status, body = [*status, *pair, *notes], ["No phases planned yet."]
    else:
        tree = _area_tree(data, areas, plan_areas(data, areas)) if by_area else _tree(data, areas)
        status, body = [*status, _roadmap_line(), *pair, *notes], [*tree, RULE, _summary(data)]
    lines = [*status, *body, *_issues_summary(data)]
    return _with_next(lines, len(status), step)


def _issues_text(data: Item, areas: tuple[_config.Area, ...]) -> list[str]:
    """`make status-issues`: the issues lane alone, then the GitHub queue."""
    lane, queue = _lane_queue()
    return _issues_tree(data, areas) + (_queue_lines(data, queue) if lane else [])


def main(argv: list[str]) -> int:
    args = _args(argv)
    if not _harness.FEATURES_FILE.exists():
        print("No feature_list.json (run: make plan)", file=sys.stderr)
        return 1
    data = _harness.plan_data()
    data.setdefault("phases", [])
    data.setdefault("features", [])
    areas, error = _load_areas()
    if error and (args.json or args.by_area):  # fail closed: no Area rather than a wrong one
        print(f"[FAIL] {error}", file=sys.stderr)
        return 1
    if args.by_area and not areas:
        print(f"[FAIL] --by-area needs [[areas]] in {_config.CONFIG_FILE}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(plan_json(data, areas), indent=2))
        return 0
    # The plain views still guide the work, without any Area. Only an [[areas]] error
    # is named, above what lacks its Area: a file that cannot be read prints as before.
    notes = []
    if isinstance(error, _config.AreasError):
        notes = [paint(f"[FAIL] {error} (no Area shown until it is fixed)", "FAIL", OUT)]
    if args.issues:
        lines = [*notes, *[""] * bool(notes), *_issues_text(data, areas)]
    else:
        lines = _text(data, areas, args.by_area, notes)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    # A partial clone would fetch what it lacks while reading, with no time limit.
    os.environ["GIT_NO_LAZY_FETCH"] = "1"
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"  # read-only: git status does not write the index
    raise SystemExit(main(sys.argv[1:]))

# Usage

The full cycle on an installed project: what you tell the leader, what each
gate produces and what to check before approving the next step. Install first
(see the [README](../README.md#install)).

Open Claude Code at the project root. `CLAUDE.md` makes Claude act as the
**leader** (sonnet / medium: pass both flags, the main session does not take them from
`agents/leader.md`); it stops after every gate and waits for your OK.
The plan itself is written by the `claude-planner` subagent (Opus 5.5 / xhigh)
from the leader's brief; a model only changes when you say so.

```bash
cd /path/to/project && claude --model sonnet --effort medium
```

## 0. Create a new Python project (py-init, then the harness)

For a brand-new project, ask Claude to "init project <name>" (the `py-init`
skill). One guided flow, always in this order:

1. **py-init** scaffolds the Python project (uv, `src/` layout, tests, canonical
   `pyproject.toml`, Graphify, Archify). It writes no `CLAUDE.md`, `AGENTS.md`,
   `Makefile` or anything under `.claude/`: those belong to the harness.
2. It **offers `install.sh <project-dir>`** (with your OK, without `--python`, so
   py-init's `pyproject.toml` stays). On a repo without history this makes the
   single initial commit `chore: install harness` (scaffold + harness), switches
   to `chore/project-setup` and requires `make check` green.
3. On `chore/project-setup` it adds the CI workflows (`ci.yml` runs the same
   ruff / mypy / pytest commands as `make check`; empty suites are green) and
   opens the draft PR.

If the harness is already installed, py-init detects it
(`skills/py-init/scripts/detect_harness.sh`) and only scaffolds Python: no role
files, commits or branches. On a repo that already had history py-init never
commits; you commit through the usual authorised flow.

Archify is installed only under the project's `.agents/skills/archify/`
(`skills/py-init/scripts/install_archify.sh`), never through the shared
`.claude/skills` link. Claude does not load it automatically: ask
"Read `.agents/skills/archify/SKILL.md` and follow it".

## 1. Define the stack (before the discovery)

A new project starts with the **stack step** (issue #115): `make status` says
`ask the leader to define the stack`. The leader reads the code and its package
manifest first if there are any, then asks one question at a time: first the
project type (API, CLI, library, scraper, firmware, front end…) and the
language, then only the categories that answer makes relevant: architecture
(hexagonal, layered, none…), persistence, framework, toolchain (tests, lint,
types, build), deploy and key dependencies. Nothing is assumed: a category that
does not apply is recorded as `not applicable` with its reason.

`claude-planner` writes `docs/stack.md` (from `templates/docs/stack.md`: each
decision and why; exact versions stay in the package manifest or lock file) and
the leader runs the **stack gate**:

```bash
./harness/review_with_codex.sh stack
```

| Produces | Check before approving |
|----------|------------------------|
| `progress/stack_review.md` (`STACK_APPROVED` / `CHANGES_REQUESTED`) | the verdict line and the analysis |
| `progress/stack.sha256` (on approval) | the decisions match what you want |

Then the leader stops for your OK. `docs/stack.md` is versioned in git; the
discovery and `claude-planner` read it and never ask for the stack again.

- **Order.** Until `docs/stack.md` is `STACK_APPROVED` and intact, the roadmap
  gate refuses to run and `make check` fails as soon as a phase file
  (`docs/plan/phase-*.md`) exists.
- **Changes.** The stack can be edited (through `claude-planner`), but any change
  to `docs/stack.md` voids its approval: `make status` asks for the stack gate
  again, and `make check` fails once the discovery has started.
- **Dependencies.** For Python, `make check` warns (never fails) when the
  first-level `[project] dependencies` of `pyproject.toml` and the
  `## Key dependencies` list of `docs/stack.md` differ. Other manifests are not
  read yet.
- **Existing projects.** A project whose roadmap or plan (a phase) was approved
  before the stack step only gets a `make check` WARN, with or without
  `docs/stack.md`; it is never blocked. To adopt the step, copy the template to
  `docs/stack.md` and ask the leader for the stack step; from its first approval
  on, the rules above apply to it. Any other project, including one installed
  before the stack step that has no `docs/stack.md` and no approved plan yet,
  starts with the stack step.

With the stack approved, you can ask which checks and coding standards fit the project:
`make checks-propose`, and then `make checks-apply` in your own terminal
([how](configuration.md#a-proposal-for-your-project)). It is optional: without it the base checks
apply.

## 2. Plan the roadmap

Tell the leader what to build. It reads `docs/stack.md` and the repo first if
there is code, then asks one question at a time (never about the stack again):

```text
Let's plan a library with a single function slugify(text: str) -> str.
```

Then `claude-planner` writes `docs/plan/PLAN.md`, every phase file (title + goal only) and the
`## Project context` section of `CLAUDE.md`, and the leader runs the **roadmap gate**:

```bash
./harness/review_with_codex.sh roadmap
```

| Produces | Check before approving |
|----------|------------------------|
| `progress/roadmap_review.md` (`ROADMAP_APPROVED` / `CHANGES_REQUESTED`) | the verdict line and the analysis |
| `progress/plan_roadmap.sha256` (on approval) | `make check` green |

On `CHANGES_REQUESTED` the leader passes the verdict to `claude-planner`, which
fixes the plan, and re-runs the gate. From
here on the roadmap is sealed: editing it fails `make check` until the gate
approves the change again.

## 3. Break down the current phase (tasks only)

```text
OK, roadmap approved. Break down phase 01 and run the phase gate.
```

The leader has the `claude-planner` subagent write only the tasks into the phase file (title, layer, goal, in
order; no subtask specs yet), then runs:

```bash
./harness/review_with_codex.sh phase 01
```

| Produces | Check before approving |
|----------|------------------------|
| `progress/phase_review_01.md` (`PHASE_APPROVED`) | the tasks, in order, cover the phase goal |
| `progress/plan_phase_01.sha256` | each task has one clear goal and layer |

## 3b. Task kickoff and task gate

```text
OK, phase approved. Start the kickoff of task 1.1.
```

The leader reviews what the previous task delivered, asks you short questions
one at a time only if something no longer fits, and has `claude-planner` write one spec per subtask
of this task (`docs/plan/phase-01-<slug>/<N.M.K>-<slug>.md`: `files:` with 1-3
paths, or an empty `files:` only for a spec declaring
`Test-only verification (no production behaviour change)` that changes no
production file, acceptance criteria written `- ACn | <criterion> | <test file>`,
description, `## Context` with real paths), then runs:

```bash
./harness/review_with_codex.sh task 1.1
```

| Produces | Check before approving |
|----------|------------------------|
| `progress/task_review_1.1.md` (`TASK_APPROVED`) | every file the code needs is in `files:` (a missing one blocks the implementer later) |
| `progress/plan_task_1.1.sha256` | acceptance criteria are concrete examples, not prose, and none fixes the default value of a setting you can change (unless the spec says that value is the requirement) |
| `progress/task_migrations_1.1.json` (only with `migrates:`) | each listed oracle is a done subtask's criterion this task must change, and the spec says why |

**Changing a done subtask's oracle** (issue #149). When an approved change makes
an acceptance criterion of a done subtask obsolete, the spec that changes the
behaviour lists that oracle in `migrates:`:

```markdown
- migrates:
  - tests/acceptance/test_1.4.1.py
- acceptance:
```

The task gate freezes the lists; the subtask's plan gate checks each entry
(exists, sealed, untouched), Codex rewrites exactly those files
and the harness re-seals them (`progress/oracle_migrations/<id>.json`); the close
commits exactly those paths. Never edit the oracle or run `seal` on it by hand. If the
plan gate ends in `CHANGES_REQUESTED` with those files already rewritten, relaunch it as
they are: the next round checks them and re-seals them only with the approval.

**Repairing sealed tests that are already red.** A done subtask broke them, or the code of the
subtask in progress did. The pending or in-progress subtask that repairs them lists them in `migrates:`, and the sealed tests that only run one of
them in a child process in `reruns:`:

```markdown
- migrates:
  - tests/acceptance/test_1.4.1.py
- reruns:
  - tests/acceptance/test_1.4.6.py
- acceptance:
```

`./harness/review_with_codex.sh task 1.5` then runs the check a third time without exactly those
files, and can approve if the rest is green and Codex ties each failure to the spec. They must be
oracles of done subtasks, unchanged since their seals, and apart from the plan, the notes and the
work of the subtask in progress (its `files:` and its unit tests, uncommitted as they are) the tree must be the last commit (no stray files either, nor a `.py`, `.c` or `.h`
that git ignores; build products such as `.o` do not matter); the prompt says why a file was not
left out. With a subtask in progress, run its plan gate next: it rewrites the `migrates:`. Once
the subtask is built, its code gate and close run them again, `reruns:` included.

Before calling Codex the gate (like `make check`) runs the
[plan lint](architecture.md#plan-lint-and-spec-budget): fix what it reports in the
specs.

## 4. Plan gate for a subtask

```text
OK, phase approved. Start the first subtask and run its plan gate.
```

The leader switches to the task branch (`feat/<N.M>-<slug>` by default, or the
project's pattern in `harness.toml` `[git]`, see [configuration](configuration.md#git-conventions-harnesstoml-git);
created from `main` for the first subtask of a task), sets the subtask to `in_progress`, runs
`make plan`, records it in `progress/current.md` and runs:

```bash
./harness/review_with_codex.sh plan 1.1.1
```

| Produces | Check |
|----------|-------|
| `tests/acceptance/test_1.1.1.py`, one test per acceptance criterion, **red** (or already passing under a confirmed marker) | the tests match the spec |
| `progress/plan_review_1.1.1.md` (`PLAN_APPROVED`) | the verdict line |
| `progress/acceptance_1.1.1.sha256` | `sha256sum -c progress/acceptance_1.1.1.sha256` |

`make check` is **red** from here until the code exists: the acceptance tests
fail by design, unless the spec declares a confirmed marker (structural refactor
or test-only verification), whose tests may already pass. The advisory Stop hook warns that there is no green full check; that is
expected, not a harness fault.

## 5. Implement and code gate

```text
OK. Launch the implementer, then the code gate. Stop before the close.
```

The `implementer` subagent does inner TDD (`tests/unit/` + the declared `src/`
files) until `make verify` is green and writes `progress/impl_1.1.1.md`. It
does not commit or mark the subtask done. When it stops, a hook runs the full check on
that tree (`make verify` in a project with its own `check`), and the code gate reuses its
green run if nothing changed since. The leader then runs:

```bash
./harness/review_with_codex.sh code 1.1.1
```

| Produces | Check |
|----------|-------|
| `progress/review_1.1.1.md` (`APPROVED` / `CHANGES_REQUESTED`) | findings, if any, were addressed |
| | `git diff --stat HEAD -- src` lists only the declared files |
| | `make check` green |

## 6. Close

```text
OK, run the close.
```

```bash
./harness/review_with_codex.sh doc 1.1.1
```

Codex writes `docs/reference/1.1.1-<slug>.md`, sets `status: done` in the spec,
runs `make plan`, updates `progress/current.md` and `progress/history.md` and
writes the commit message to `progress/close_1.1.1.msg`. The harness then runs
`make check` outside Codex's sandbox and, if it is green, makes **one commit**
on the task branch:

```text
feat(domain): add slugify function [1.1.1]

Provide pure Unicode-aware slug normalization through the package API.

Plan: docs/plan/phase-01-slugify/1.1.1-slugify-function.md
```

Check it:

```bash
git log -1 --format=full          # your identity, Plan: footer, no attribution
git status --short                # clean
make status                       # the subtask is [DONE]
```

If the reference doc fails the doc gate (missing frontmatter keys or section
anchors), the harness commits nothing and repairs it: in auto mode it runs the
documenter again in *repair mode*, where only that doc may change (up to 2 repairs
per run, each one attempt of the `close` step). A close left pending that way shows
in `make status` as `close: ./harness/review_with_codex.sh doc 1.1.1 (last attempt:
…)`: `doc` repairs the doc and the close reuses the waiting
`progress/close_1.1.1.msg` (manual mode prints the repair prompt, then `close
1.1.1`). A tree snapshot (`.git/harness-doc-repair-1.1.1.json`) is checked after
each repair and before the commit: if anything else changed, the close stops with
`needs human`; check the paths it lists and remove the snapshot to go on. In an
activated project (§11) the same repair covers a last close that forgot its
`changelog.d/<N.M | ISS-n>.md` (or wrote an invalid one): only that fragment, plus
the doc if it also fails, may change.

The first close commit also carries every plan file that was never committed
(`docs/plan/`, verdicts, seals), since Claude cannot commit them earlier.

**After coupled re-gates (§3b, WORKFLOW «Coupled re-gates»).** The close commit carries
only the bookkeeping of its own chain. If the close fails with `outside the close
manifest` on paths of another, already closed target (a sibling task's
`progress/task_review_N.M.md`, its `verdict_…sha256` receipt,
`progress/plan_task_N.M.sha256`, `progress/review_history/N.M.md`, the specs under
`docs/plan/` its seal lists) or on `CLAUDE.md`, commit them yourself first, outside Claude:

```bash
git add -- CLAUDE.md progress/plan_task_1.3.sha256 progress/review_history/1.3.md \
  progress/task_review_1.3.md progress/verdict_task_review_1.3.md.sha256 \
  docs/plan/phase-01-<slug>/1.3.1-<slug>.md
git diff --cached --name-only      # exactly the blocked paths, nothing else
git commit -m "docs(plan): re-gate task 1.3"
./harness/review_with_codex.sh close 1.5.4   # not `doc` again
```

Never edit or seal anything by hand to get past it.

## 7. Task pull request

When a close finishes the **last subtask of a task** `N.M`, Codex also writes
`progress/pr_N.M.md` (overview, approach, decisions, issues resolved and open,
follow-ups, branch notes, where to start reviewing). After the commit the
harness pushes the task branch and opens **one PR for the task** with `gh`:

- title `feat: <task title> [N.M]`;
- body rendered from the PR template: Codex's narrative plus a subtask table
  (commit, spec, Codex reviews, reference note), the files the branch adds or
  changes (without `progress/` and other harness bookkeeping), and the head,
  base and task dependencies;
- no test output (CI shows it on the PR) and no agent attribution.

If `gh` is missing, the push fails or a PR for the branch already exists, the
close still succeeds: the harness warns (or just pushes the new commits) and
prints the retry command, `./harness/review_with_codex.sh pr N.M`. Merging is
always yours. Turn it off per project with `auto_pr = false` in `harness.toml`
(see [configuration](configuration.md)).

The "issues resolved" part comes from `progress/review_history/`: every gate
verdict (roadmap, phase, plan, code) is appended there, so rounds a gate
rejected survive the next verdict that overwrites the review file.

## 7b. Task close and phase close

After the last close of a task, the leader runs the task-close gate:

```bash
./harness/review_with_codex.sh task-close 1.1     # → progress/task_close_1.1.md
./harness/review_with_codex.sh phase-close 01     # after the last task of the phase
```

Codex checks the delivered work against the task goal and its specs (the phase
goal in `PLAN.md`, for a phase) and writes a traceability matrix: one row per
goal point and acceptance criterion, with its test and `met` or `gap`. Any gap
is `CHANGES_REQUESTED`; the harness also refuses an approval without a matrix or
with a gap row. The next task's kickoff needs `TASK_CLOSE_APPROVED`, and the
next phase's breakdown needs `PHASE_CLOSE_APPROVED`; `make status` shows both.

Both gates reuse the green `make check` of the last close when nothing changed
since (no second full run) and give Codex only the specs, the implementation
and review reports and the diff of the close commits. Cost: see the toolkit's
`docs/design/task-flow.md`.

A phase broken down whole before this flow keeps working (no task gate); only
its tasks not yet done when `make plan` first saw it
(`progress/task_flow_legacy_NN.json`, sealed) need a task-close.

## 8. Next subtask, next phase

The leader shows `make status` and waits. When a task's PR is merged, the next
task starts from `main`. When a phase is done, the leader breaks down the next
one (step 3).

`make status` starts with the state lines (stack, changelog, releases, roadmap),
then the `NEXT STEP` block, the one action to take now (orange on a terminal), then
phases, tasks and subtasks in number order, with a blank line between phases. With
[Areas](configuration.md#plan-areas-harnesstoml-areas) in `harness.toml`, each
subtask also names its own Area (from its own `files:`), upper case and, on a
terminal, in the Area's color:

```
Stack      STACK_APPROVED
Changelog  activated · 6 fragment(s) to consolidate
Releases   docs/releases.md not filled in yet
Roadmap    ROADMAP_APPROVED

NEXT STEP
  start subtask 2.3.4 (leader: in_progress + make plan)

Phase 01 — Setup and walking skeleton · done · 23/23 done · close: PHASE_CLOSE_APPROVED
  1.1 Stack setup transition · done · task gate: TASK_APPROVED · close: TASK_CLOSE_APPROVED
    [DONE]  [GENERAL] 1.1.1 Toolchain manifest, lockfile and lint configuration
  1.3 Pipeline contracts and orchestrator · done · …
    [DONE]  [CORE]    1.3.1 Models package and project error base

Phase 02 — Generic core · …
────────────────────────────────────────────────────────────
45 done · 0 in progress · 2 pending · 0 blocked  (47 subtasks)

Issues: 1 open · 0 in progress → make status-issues
```

Above `NEXT STEP`, a warning names the **untracked files that the close would refuse**: those
outside the manifest of the subtask in progress, or of the one to start. The plan gate says
the same. It uses the rule of the close, so you know before the work is done:

```
[WARN]  the close of 3.4.1 will refuse 12 untracked file(s) that are not in its manifest: 12 files in 'assets/drones/'
        before the work goes on, the human commits them (outside Claude), ignores them in the file that …
```

Commit them on the task branch from your terminal; or ignore them, with a line such as
`/assets/drones/` (from the top of the repository, not of a project inside it) in the file
that `git rev-parse --git-path info/exclude` prints (this clone only; a `.gitignore` works
once its change is committed); or move them out. A file that is part of the subtask goes in its `files:`, one exact path each (a
folder admits nothing), and its gate runs again. It never blocks: only the close does, as
before. Without such files the output does not change.

While a pair of parallel lines is registered in origin, the state lines also show
both, with their owner, branch and state (`active`, `reserved (not joined)`,
`provisional`, `abandoned`, `paused by ISS-n`, `closed in origin/main`):

```
Parallel   1.3 · ana · feat/1.3-a · active
           1.5 · bea · feat/1.5-b · reserved (not joined)
```

It only reads, and without a pair the output does not change. `closed in origin/main`
is what your last `git fetch` saw. If origin cannot be reached, a clone that has seen
the pair says `Parallel   unknown: cannot reach origin`; any other says nothing.

The issues lane (§9) takes one line there, only when issues are planned on the
branch. Three more views:

```bash
make status-area     # whole tasks grouped by Area, General last
make status-issues   # the issues alone, in the same format, then the GitHub queue
make status-json     # the plan as data: phases, tasks (area), subtasks, issues
```

`make status-issues` lists the issues planned on the branch in number order, a
blank line between them, each subtask as the tasks above (its own Area with
`[[areas]]`), then the GitHub queue in priority order. Without planned issues it
says so in one line, followed by the queue when it holds any.

`make status-area` (same state lines, NEXT STEP block and issues line) puts each
task, with all its subtasks, under its Area (the one that gathers most of its
files), with one subtitle per phase that has tasks of that Area (the phase counts
are for the whole phase):

```
Area CORE · 2 tasks
  Phase 01 — Setup and walking skeleton · done · 23/23 done
    1.3 Pipeline contracts and orchestrator · done
      [DONE]  [CORE]    1.3.1 Models package and project error base
  Phase 02 — Generic core · PHASE_APPROVED · 21/24 done
    2.3 Graph · in progress
```

## 8a. A whole task unattended (`make orchestrate`)

In a [herdr](https://herdr.dev) pane, at the project root, `make orchestrate` turns that pane
into the `orchestrator` session (`agents/orchestrator.md`, sonnet / medium). Tell it "do task
1.2" and leave:

1. **Kickoff** of the task in a clean session, if it has no approved subtasks yet.
2. **One clean session per subtask**, each in its own tab, in the order of their `depends:`,
   up to its close commit. The model and effort are those of `harness.toml [sessions]`. One at
   a time; two tasks in parallel only when you ask (the rules of a pair of parallel lines).
3. **It stops before the task-close** and tells you what was done, what was decided without
   you and why, unstable tests and doubts, and how to try it by hand.
4. **With your OK**: task-close, PR, merge **only with a green CI**, and cleaning (its tabs, the
   task branch here and in origin). The OK is for the commit you were shown: if anything else
   is committed after it, it asks again.

With `auto_pr` (the default) the PR is already open at step 3, because the last close opens it:
what waits for you is the task-close and the merge.

**What it decides alone.** Where a session would ask you and recommends an option, that option
is taken and recorded with its reason, the kickoff included. It asks before anything
irreversible.

**When it stops and tells you**: a permission dialog in a session (it never answers one: do it in
that tab), a quota that does not say when it comes back (with an hour, it waits and goes on), a
gate that rejects twice with no way out or reaches its cap, a red CI (its failed GitHub Actions
jobs run again once, and that is told as a doubt), a PR with no CI or that GitHub does not let
in, the guard, a session that went away, or one that works for hours without progress.

**If you close the window**, open another with `make orchestrate` and name the task: the state
is git and the plan, and it goes on with the session, the merge or the cleaning that was half
done. There is one orchestrator per project. It closes only the tabs it opened, once their
session is over; one where you started something else is yours.

```bash
python3 harness/_orchestrate.py next 1.2      # where the task is (any terminal)
python3 harness/_orchestrate.py summary 1.2   # what was done, decided and doubted
python3 harness/_orchestrate.py log 1.2       # everything it recorded, in order
```

The record and the gate logs are in `.git/harness-orchestrator/`: local, out of git. Without
herdr it says so and does nothing. With Claude's Bash sandbox on it only warns: herdr may be
out of its reach.

## 8b. Resume after an interruption

After a crash, a closed session or a failed step, nothing has to be remembered:

```bash
make status                  # the whole plan; its NEXT STEP is the next action
python3 harness/_resume.py   # the same action, classified (add --json for tools)
```

`_resume.py` reads only the artifacts: the specs (the single `in_progress` leaf),
the verdicts, the seals, the code-gate records and the attempt ledger. It prints
`Resume: <kind> · <step>` and then either `Run: <command>` or `Wait for the human`.
A command appears only for what the human already authorized: the cycle of the
subtask in progress (plan gate, fix, implement, code gate, close, a retry of its
close or PR, finishing an unfinished seal) and the review gates. Starting a
subtask, a kickoff, a breakdown, new subtasks for a close gate's gaps, a merge, a
seal in manual mode, an old close or PR retry while another subtask is in progress,
or any cap waits for the human: resume never takes a human OK for granted.
A phrase `_resume.py` does not recognise also waits (fail safe).

Recoverable states it names (besides the usual gate steps):

| State in the artifacts | Next action |
|---|---|
| last code gate stopped on a red check | `fix <id>: the check was red ...`, then the code gate |
| last gate run crashed or was killed | `<plan\|code> gate again (last attempt: ...)` |
| `PLAN_APPROVED`, no acceptance seal, gate stopped before sealing | `finish the seal ...` (plan gate again); manual mode: the human seals |
| `APPROVED`, but the bound approval no longer covers the tree, the toolkit, or the standards or checks of the subtask | `the code approval of <id> ...: code gate again` |
| `progress/close_<id>.msg` waiting and the ledger says the close failed, or the code approval still covers the tree (`doc` would refuse); a stale approval with code-gate attempts in the ledger, or a used-up close budget, comes first | `retry the close of <id> (...): ... close <id>` |
| close pending, its reference doc fails the doc gate (issue #133) or its changelog fragment is missing (activated) | `close: ... doc <id> (last attempt: ...)` (repair mode) |
| a doc repair changed files outside the doc, or the repairs ran out | `needs human: the close of <id> failed ...` |
| last PR attempt failed | `retry the PR of <N.M>: ... pr <N.M>` |
| more than one leaf `in_progress` | `needs human: ...` |
| a step used its attempt budget | `needs human (N failed attempts) ...` |

With `docs/plan/` present, `feature_list.json` is checked against the specs first: a
stale index resumes as `make plan` and nothing else (a gate run still in progress
comes first: resume waits for it). A project with no `docs/plan/`
(one older than docs/plan, or a test fixture) has nothing to check it against, so
`_resume.py` prints a `WARN` on stderr naming the missing source and then the same
action, taken from `feature_list.json` alone. `--json` lists that warning in
`warnings` (an empty list when the specs exist). This is WARN only for now (plan
rule 0.5); it may become a FAIL later.

The attempt budget is in [configuration](configuration.md#attempt-budget-harnesstoml-review).

## 9. Issues lane (a GitHub issue at any point)

An issue never becomes a task of a phase: it has its own lane, with the same
gates (design: [design/issues-lane.md](design/issues-lane.md)).

```bash
make issue N=14                      # queue it (PRIORITY=now|next|backlog, default next)
make status-issues                   # the planned issues and the queue (from GitHub)
harness/issue.sh intake 14           # duplicates, missing info, scope (read only)
harness/issue.sh ask 14              # with the user's OK: post the question, park (needs-info)
harness/issue.sh unblock 14          # the author answered: back to the queue
make issue-start N=14                # claim it: assigned, status:in-progress,
                                     # branch <type>/ISS-14-<slug>, header in docs/plan/issues/
# the leader breaks it down with you: ISS-14.1, ISS-14.2… (one spec at a time)
make plan && make check
./harness/review_with_codex.sh issue ISS-14        # issue gate → ISSUE_APPROVED
# per subtask, the usual cycle: plan ISS-14.1 → implementer → code ISS-14.1 → doc ISS-14.1
# the last close opens one PR with "Closes #14"; you merge it
harness/issue.sh resume              # after a `now` issue is merged: back to the task
```

- **Type** comes only from the issue's label (`bug`, `refactor`, `enhancement`,
  `documentation`); fix the label if `make issue` refuses.
- **`N`** is only digits (`N=14`, not `#14`) and the **`PRIORITY`** of `make issue`
  only `now`, `next` or `backlog` (empty: `next`): with any other value `make` stops
  before a line of the recipe runs. Without `N` the recipe itself refuses.
- **`now`** may interrupt a task only between subtasks, and must be started
  from that task's branch; **`next`** waits until the task is merged.
- **Give it back** before any work: `harness/issue.sh release 14`.
- **A new issue**: `make issue-new` (draft in `progress/issue_draft.md`) →
  `./harness/review_with_codex.sh issue-draft` → `DRAFT_APPROVED` → your OK →
  `harness/issue.sh publish`.

## 10. Existing projects: migrate the copied harness files

Copied files (`Makefile`, `CLAUDE.md`, `AGENTS.md`, `docs/plan/issues/README.md`)
do not follow the toolkit; they change only through a migration. These commands
are **human-only**: run them from your own shell, never ask Claude to run them.

```bash
~/.claude-codex-harness/install.sh <project> --migrate            # dry-run: diff only
~/.claude-codex-harness/install.sh <project> --migrate --apply    # write (asks y/N)
~/.claude-codex-harness/install.sh <project> --rollback <id>      # dry-run of the undo
~/.claude-codex-harness/install.sh <project> --rollback <id> --apply
```

- **Dry-run by default.** `--migrate` prints the diff of every file it would
  write and touches nothing. `--yes` skips the y/N question (only for scripts
  with no terminal, such as the C0 runner).
- **Links are never touched.** The links (`.claude/agents`, `.claude/codex`,
  `.claude/skills`, `.claude/settings.json`, `harness`) must already point into
  the toolkit; a missing or wrong one stops the migration with the command to
  fix it (`make harness-link`; their shape is `--migrate-links`'s, below). In a project with one link per
  skill ([standards](configuration.md#standards-harnesstoml-standards)) that
  goes for each of them.
- **Only harness-owned parts.** `docs/plan/issues/README.md` is the harness's
  whole file; in `Makefile`, `CLAUDE.md` and `AGENTS.md` only the harness
  fragment is managed (the `include harness/harness.mk` block, the
  `@.harness/WORKFLOW.md` import, the WORKFLOW pointer). Your targets and text
  are never compared nor rewritten. A customised harness part stops the whole
  migration (a 3-way diff for a whole file); nothing is written. `src/`,
  `tests/` and any other file are never written.
- **All or nothing.** Every file is backed up first in
  `.harness/migrations/<id>/`; any failure restores all of them. `--rollback
  <id>` restores the backups and deletes the files the migration created, and
  stops if one of them was edited since.
- **The record** `.harness/templates.json` lists the version of each managed
  file and the project's migration level. Commit it with the migrated files
  (the migration never commits). The first migration of a project installed
  before it registers what is there; unknown content stops it.
- **Backups stay out of git.** Fresh installs add `.harness/migrations/` to the
  generated `.gitignore`. In an existing project the migration adds
  `/<path>/.harness/migrations/` to `.git/info/exclude` (local, not a project
  file; your `.gitignore` is never edited; works in monorepo subdirs and
  worktrees). Outside git nothing is written; add the entry yourself if you run
  `git init` later.
- **Migration level.** `make check` reports it; below the level the toolkit
  requires it is a WARN (never a FAIL in this version) with the command to run.
- Claude cannot write `.harness/` (guards).

### The workflow copy (each clone)

`CLAUDE.md` imports the shared rules as `@.harness/WORKFLOW.md`: a real copy of
`harness/WORKFLOW.md`, one per clone and out of git. Claude Code drops, without a
message, an import whose file resolves outside the project, and `harness/` is a link to
the toolkit.

- **Who keeps it equal:** the `SessionStart` hook (`workflow_sync.sh`), at every start,
  resume, `/clear` and compaction; also `install.sh`, `make harness-link`, `--migrate
  --apply` and `make parallel-start`. By hand: `bash harness/workflow_sync.sh`.
- **After a toolkit update** the next session gets the new rules. A `claude -p` run
  may read `CLAUDE.md` before the hook ends, so the hook also tells the session to read the
  file it has just updated.
- **It never dirties the tree:** a new install ignores it in `.gitignore`, any other clone
  in `.git/info/exclude`. A copy that git tracks, or that an ignore rule re-includes, is
  not written: the hook says why.
- **`make check` WARNs** (never a FAIL, and it writes nothing) when `CLAUDE.md` does not
  import the copy, still has the old import, or the copy is missing or differs.
- **A project installed before this** imports `@harness/WORKFLOW.md`. Updating the toolkit
  changes none of its files: it loads the rules only if its external imports were approved
  once, as before, and now each session is also told to read `harness/WORKFLOW.md`. Move it
  once with `--migrate` (above), which changes that line, and commit `CLAUDE.md` and
  `.harness/templates.json`; `--rollback` puts the line back and removes the copy.
- Edit `lib/WORKFLOW.md` in the toolkit, never the copy (the guards block it for Claude).

### Portable links (each clone, each machine)

The five harness links are versioned **relative** to one machine-local anchor,
`.harness/toolkit -> <toolkit>`, which git ignores:

| Link (same in every clone) | Target |
|---|---|
| `harness` | `.harness/toolkit/lib` |
| `.claude/agents`, `.claude/codex`, `.claude/skills` | `../.harness/toolkit/<agents \| codex \| skills>` |
| `.claude/settings.json` | `../.harness/toolkit/settings.json` |

- **Each clone, worktree or machine** runs `make harness-link` once (the toolkit
  at `~/.claude-codex-harness`; elsewhere `make harness-link HARNESS_HOME=<toolkit>`;
  the same as `install.sh <project> --link`). It creates the anchor and any link
  git does not track, keeps them out of git (`.gitignore` or
  `.git/info/exclude`), and lets Claude read the toolkit's skills and packs
  ([two rules](configuration.md#standards-harnesstoml-standards) in
  `.claude/settings.local.json`, also out of git). It changes nothing else: the tree stays clean. Until
  then `make status`, `make check`… say `harness/ is not linked on this machine:
  run make harness-link`, and the guards and hooks are not loaded (no
  `.claude/settings.json`): link before opening Claude Code there.
- **With packs chosen** in `harness.toml`, `.claude/skills` is a folder with one
  link per skill and per pack, and `.claude/rules/` has a notice per pack:
  [standards](configuration.md#standards-harnesstoml-standards). `make
  harness-link` also updates them after a change of packs. A project that has the single
  link moves to that folder with [`--migrate-skills`](configuration.md#from-the-single-link-to-one-link-each).
- **A tracked link is never rewritten by `make harness-link`.** A project
  installed before this versions them with one machine's absolute paths
  (`/home/<login>/.claude-codex-harness/…`): broken in every other clone. `make
  check` WARNs about it, and `make harness-link` fails there naming the
  migration. Move it once (**human-only**, from your own shell):

  ```bash
  ~/.claude-codex-harness/install.sh <project> --migrate-links          # dry-run: the plan
  ~/.claude-codex-harness/install.sh <project> --migrate-links --apply  # write (asks y/N)
  ```

  It retargets the tracked links, adds
  `.harness/toolkit` to the project's `.gitignore` and creates the anchor; it
  refuses a tracked anchor, a linked `.gitignore`, uncommitted changes in those
  files and an agent session, and never commits. If the committed Makefile's
  harness block predates `make harness-link` it WARNs: run `--migrate` (above)
  right after (it needs links that resolve, which `--migrate-links` just gave
  this clone) and commit both together, apart from any other change, on the
  base branch, before the next close. It refuses to run with anything else
  staged and prints the steps: `git add` of what it wrote, `git add -p` of what
  you review (files `--migrate` wrote or an earlier run left), a plain commit; then merge the
  base branch into open branches (git only changes the links' targets there,
  never deletes them) and every teammate pulls and runs `make harness-link`. To
  undo before committing: `git checkout -- <the links> .gitignore`.
- **CI** has no anchor: the harness targets fail as above and the project's own
  targets (`make verify`…) run, as before.
- Claude cannot write the anchor, the links nor the notices, nor run `install.sh --link`,
  `--migrate-links` or `--migrate-skills` (guards); `make harness-link` and the Python entry points
  also refuse an agent session. A fresh install (`install.sh <new project>`, as `py-init` runs
  it) may create the links, never retarget existing ones.

## 11. Changelog and releases

Design: [`docs/design/releases.md`](design/releases.md). This version covers the
changelog and the release plan; bumping the version and publishing a release come
later.

- **New projects** get `CHANGELOG.md`, `changelog.d/`, a `docs/releases.md`
  template and the record `.harness/changelog.json` (the changelog is
  *activated*). They belong to the project: no install overwrites them, not even
  `--force`.
- **Projects installed before** keep working as they are; `make check` only warns
  with the command that activates it (human-only, from your own terminal: `--apply`
  refuses a call with no terminal or from an agent session, `!` in the Claude
  console included):

  ```bash
  ~/.claude-codex-harness/install.sh <project> --changelog                 # dry-run: the plan
  ~/.claude-codex-harness/install.sh <project> --changelog --apply         # asks before applying and before merging
  ~/.claude-codex-harness/install.sh <project> --changelog --apply --yes   # no questions
  ```

  It works in a temporary worktree of `main` (your checkout is never touched):
  branch `chore/harness-changelog`, the files (an existing `CHANGELOG.md` is kept:
  it prints the lines to add), one commit with no agent attribution, a PR, and the
  merge only once every check is green, pinned to the commit it pushed. A repo
  with no CI checks is never merged: it prints the `gh pr merge` for you. Relaunch
  it after a red check or an interruption: it reuses the branch, the commit and the PR. Tasks and issues
  finished before it need no fragment; those in flight get one at their last close.
- **Per task or issue**: the specs declare `- changelog:` and `- incompatible:` at
  the kickoff (the task and issue gates require them; the phase gate for a phase
  broken down whole; never a spec already done or approved before the activation); Codex writes
  `changelog.d/<N.M | ISS-n>.md` at the last close, inside the PR. `make check`
  refuses that close without a valid fragment.
- **Consolidation** (the release, human or Codex; never Claude):
  `python3 harness/_changelog.py consolidate` shows the new `## [Unreleased]`
  section; `--apply` writes it and empties `changelog.d/`. Running it twice changes
  nothing.
- **Release plan**: after the roadmap, while the `Releases` line of `make status`
  says `no docs/releases.md` (or `not filled in yet`), the leader proposes the
  release discovery, which blocks nothing. Each planned release is one milestone
  (the MVP, a big release) grouping one or more phases. The leader reads your plan and
  asks you, one question at a time and with a recommended answer, what the MVP is
  and how many big releases you want; claude-planner proposes the table
  `| release | phases | goal |` (`phases` like `01, 02`, every phase in exactly one
  release) and a `## Why these releases` section; Codex debates it
  (`./harness/review_with_codex.sh releases`, `RELEASES_APPROVED`, sealed); the user
  decides: you see the table with each reason and approve it or ask for a change (a
  new round). A later change, a roadmap change or an unplanned incompatible change
  only warns in `make check`.

## 12. GitHub Project mirror (`make project-sync`)

Optional: a GitHub Project that shows the plan (phases, tasks and subtasks, one row
each in the plan's order, with their status, gates, PRs and dates). One way, 0 tokens; details in
[configuration](configuration.md#github-project-mirror-harnesstoml-project). Step by
step, with a test Project first:

1. Give gh the Project scope (once per machine, by hand): `gh auth refresh -s
   project` (then `gh auth status` lists `project`).
2. `make project-init` (in your terminal: it asks). It checks the scope, asks the
   owner (Enter: your gh login; or an organization), the title (Enter: the repo
   name) and a confirmation, then creates the Project, leaves its `Status` field with
   exactly Planned (gray), In progress (blue), In review (yellow), Done (green),
   Closed (purple) and Superseded (red), and appends `[project]` (`owner`,
   `number`) to `harness.toml`, leaving the rest of the file as it was. Commit
   `harness.toml`: the team shares that one Project.
   - Without questions (scripts, CI): `make project-init PROJECT_INIT_FLAGS="--yes
     --owner=<org> --title=<title>"`. Without a terminal it needs `--yes`.
   - `harness.toml` already has `[project]`: it creates nothing and says so.
   - A failure after the Project was created prints how to resume it: `make
     project-init PROJECT_INIT_FLAGS="--owner=<owner> --number=<n>"` configures that
     Project instead of creating a second one (also for a Project you created by
     hand: with items, it never replaces their Status options).
   - If GitHub refuses to change the `Status` options, it says so and writes
     nothing: set them by hand in the field's settings (rename *Todo* to *Planned*,
     add the rest), then resume with `--number`.
3. `make plan`, then look first: `make project-sync PROJECT_SYNC_FLAGS=--dry-run`
   (it lists the fields and items it would create, and writes nothing).
4. `make project-sync`: it creates the fields and one item per phase, task and
   subtask, listed in the plan's order (phase, its tasks, each task's subtasks). It
   also keeps a local map in `progress/project_items/` (this clone's memory, never
   committed: the directory ignores itself in git); every clone finds the same items
   in the Project by itself.
   Each task's draft (and each subtask's) gets in *Assignees* the author of the
   task's PR or, with no PR yet and the task under way on your branch, you (the login
   gh runs as); an assignee already there is never changed, and phases get none.
   A large plan's first sync takes minutes (one gh call per field of every row):
   run it by hand, not from a gate.
5. Run it again: `Project ... is up to date` (no write). Arrange the views (board by
   Status, group by Area or Phase…) by hand in the web; the sync never touches them.
6. Releases (optional): once the release plan is approved and sealed
   (`docs/releases.md`, `applies: yes`), the next `make project-sync` adds the
   `Release` field (the release of each phase and task), one milestone per release
   (`<release> — <goal>`), gives each task's PR without a milestone the one of its
   phase, and closes a milestone once all its phases are *Closed*. Look first with
   `--dry-run`. With the changelog activated, the `Changelog` field says whether each
   task has its fragment. Details in
   [configuration](configuration.md#github-project-mirror-harnesstoml-project).

**What a card says.** Open a task or a subtask in the Project and its text tells, without
jargon, what it does and what for, when it is done and how to try it; then its files
(each with its link), what it depends on and what it unblocks, how often Codex asked for
changes and why, the links to its commit, PR and reference doc, its layer and risk, and
its changelog line. claude-planner writes the plain words in the plan when it plans the
work (`- plain:`, `- done_when:`, `- try_it:`); specs approved before that are not
touched, their cards use their goal, description and criteria. Links appear once the
work is on GitHub (after the push): before, they would lead nowhere.

A Project mirrored before subtasks were rows: its *Level* field lacks `Subtask`, and
the sync warns and mirrors phases and tasks only until you add it in the web (once):
open the Project, `⋯` (top right) > *Settings* > *Level* (under *Custom fields*) >
*Add option* > `Subtask` > *Save options*, leaving `Phase` and `Task` as they are;
then `make project-sync` creates the subtask rows. The sync never edits a field's
options itself.

A project already under way works the same: the first run rebuilds every item from
the plan, `progress/` (verdicts, review rounds) and git (close commits, branches,
merges). After a re-plan, run it again: renumbered tasks keep their items (paired by
PR, title, then branch). A planned task or subtask that the plan dropped disappears from
the Project (its card is deleted, no trace kept; a task, only if nobody had started any of
its subtasks); a phase, and a task or subtask that somebody had started or touched by hand,
turn *Superseded* instead (in a team, only under the
conditions below). A deletion cannot be undone, so in doubt (a checkout behind `origin`,
a re-plan not approved or not pushed yet, the subtask still in the base) the card stays
*Superseded* and a later sync deletes it once the doubt is gone. Cards that an
earlier release left *Superseded* stay until you clean them up yourself:

1. `git fetch`, on an up-to-date checkout of the base: `make project-clean`. It writes
   nothing: it lists the cards it would delete and the ones it keeps, with the reason.
2. Review the list. `no fingerprint` marks the cards of which this clone has no record:
   open them in the Project if in doubt. To keep one, write anything in it or assign it to
   yourself, and list again.
3. To delete exactly that list, run the command it ends with: `make project-clean
   PROJECT_CLEAN_FLAGS="--delete=<code>"`. If anything changed since the list, it deletes
   nothing and you list again. It cannot be undone.

**A team** (two or more people, each in their own clone and on their own task
branch, one Project): every clone's gates sync, and none moves another person's work
back.

- Your sync rewrites only the task of the branch you are on, and the tasks your
  checkout has as *Closed* whose close is already in the base. Another person's card
  it only creates if it is missing and fills where a field is empty.
- Phases never go back: only a sync that sees the phase further along updates it.
- A task worked on a branch with another name (not its `[git] branch`, see `make
  branch`) is nobody's own: its card waits for the merge.
- A re-plan on your branch renumbers or renames only your own task's card; new tasks
  get their cards at once. A card turns *Superseded* only if it is your own task's,
  or once the base's plan dropped it and nobody started it. The same goes for a deleted
  task or subtask, and a clone whose plan is behind does not create its card again
  (`[SKIP] project-sync: 1.2.3 has no card and gets none from here…`: fetch and merge).
- Two cards for one task (two clones created it at the same instant: GitHub has no
  lock): a `[WARN]` names them and both are left alone. Delete the extra one in the
  Project.
- A project that committed `progress/project_items/` with an earlier release keeps
  working. To make the map local, run `git rm -r --cached progress/project_items`
  once and commit.

From then on the gates run it themselves after each final verdict (an approved plan,
every code verdict, every task-close and phase-close) and after every subtask close,
within 120 s and as a WARN at most: a failure never changes a gate nor a close. If a gate prints `[WARN] project-sync: … run
make project-sync` (no network, gh logged out, a first sync too large for 120 s), run
`make project-sync` when you can: it resumes without duplicates. The map is local and
never reaches a commit. Details in
[configuration](configuration.md#github-project-mirror-harnesstoml-project).

## Checking that Codex really ran

Every gate is a `codex exec` session with the project as its working dir. Its
log is under `~/.codex/sessions/<yyyy>/<mm>/<dd>/rollout-*.jsonl`, and its start
time matches the verdict file's mtime. Look from a shell of yours: the hooks
[close those sessions](configuration.md#claude-cannot-open-the-checks) to Claude.

```bash
ls -lt ~/.codex/sessions/$(date +%Y/%m/%d)/ | head
```

Claude cannot fake a verdict: writing any Codex-owned file in `progress/` is
blocked by `guard_write.sh` and `guard_bash.sh`.

## Verdict receipts

A gate succeeds, records and seals only on a valid verdict written during that
run: the previous verdict is set aside first and restored byte-identical if the
reviewer fails or writes no valid verdict for that gate. Each accepted verdict
gets a receipt, `progress/verdict_<verdict-file>.sha256`
(`<sha256>  <path>  <gate>`). In manual mode the printed steps include the
human-only `python3 harness/_verdict.py receipt <gate> <id>`.

`make check` reports, as WARN only (the exit code does not change), a receipt
that does not exactly match its verdict, verdicts without a matching receipt
(one summary line) and receipts without a verdict. The remedy is to re-run that
gate. Legacy items are exempt while the legacy inventory verifies.

Known limits:

- After a SIGKILL of the gate, an orphaned reviewer can still write a verdict
  later. It is reported if it lacks a matching receipt; a verdict byte-identical
  to the previous one still matches the previous receipt.
- A crash between accepting a verdict and sealing it leaves an approved verdict
  unsealed. The seal checks report it; re-running the gate fixes it.
- In a linked worktree the verdict slot lives outside the project root, so the
  guards do not protect it.
- A receipt detects later byte changes; it does not prove who wrote the bytes.

## Existing project: register what is already built

On a repository that already has working code, the first phases record that
work, so the plan holds the whole history and new work can depend on it:

```text
Read the code and docs/, and plan what is already built as the first phases,
by area, with its subtasks as baseline. Then plan the pending work.
```

Each implemented subtask is written with `status: baseline` instead of `pending`:

```markdown
# 1.1.1 Settings loaded from the environment
- status: baseline
- layer: infrastructure
- depends: none
- files:
  - app/core/config.py
- acceptance:
  - AC1 | rejects a missing JWT secret | tests/unit/test_core_config.py::test_missing_secret

## Description
Pydantic settings, validated at startup. Documented in docs/backend/configuration.md.
```

| | `pending` / `done` | `baseline` |
|---|---|---|
| Reviewed by | task (or phase), plan and code gates | the task gate (the phase gate, for a phase broken down whole), against the code |
| Needs a code review and `docs/reference/` | yes (at the close) | no |
| Counts as done for phases and `depends` | when `done` | once its task is `TASK_APPROVED` (its phase `PHASE_APPROVED`, for a phase broken down whole) |
| Acceptance tests | new, in `tests/acceptance/` | existing tests |

The task (or phase) gate requests changes for a baseline subtask the code does not
implement, or only partly implements; that one is `pending`. After the
approval, `status: baseline` is sealed: turning a subtask into baseline (or
back) fails `make check`.

## Legacy inventory

On a project that already passed gates before a newer rule existed, the legacy
inventory records what was approved or done at one commit, so later rules (I1, I4,
I16) can tell old work from new. It is **human-only**: no make target, and Claude's
hooks block `create`, `review` and `seal` (it may only run `verify` and read the files).

```bash
harness/legacy_inventory.sh create --at <commit>   # build from the tree at <commit>
harness/legacy_inventory.sh review                 # Codex (read-only); needs network
harness/legacy_inventory.sh seal                   # needs INVENTORY_APPROVED
harness/legacy_inventory.sh verify                 # OK | WARN not created | FAIL <reason>
```

| File | Written by |
|---|---|
| `progress/legacy_inventory.json` | `create` (from `git archive <commit>`, never the working tree) |
| `progress/legacy_inventory_review.md` | `review`, from the captured Codex output |
| `progress/legacy_inventory.sha256` | `seal`, only if the review says `INVENTORY_APPROVED` for this exact JSON hash |

The inventory is closed: `create` refuses while any of the three files exists, and
nothing rewrites it. An item stops being legacy as soon as its files change. Without
an inventory, `make check` is unchanged.

## Manual Codex mode

With `[codex] mode = "manual"` in `harness.toml` (see [configuration](configuration.md)), each
gate prints the exact `codex exec …` command, the prompt and the verdict file
instead of running Codex. After an approved stack, roadmap, phase or plan gate,
**you** seal what was approved; the Bash guard blocks Claude from doing it:

```bash
./harness/review_with_codex.sh seal stack
./harness/review_with_codex.sh seal roadmap
./harness/review_with_codex.sh seal phase 01
./harness/review_with_codex.sh seal task 1.1
./harness/review_with_codex.sh seal 1.1.1
```

## Hooks

`settings.json` wires six hooks, each with an explicit `timeout` (seconds) so a
hung hook cannot stall a session for Claude Code's 600 s default:

| Event | Matcher | Script | Timeout | On failure / timeout |
|---|---|---|---|---|
| PreToolUse | `Edit\|Write\|MultiEdit\|NotebookEdit` | `guard_write.sh` | 15 | blocks (`onFailure: "block"`) |
| PreToolUse | `Bash` | `guard_bash.sh` | 15 | blocks (`onFailure: "block"`) |
| PreToolUse | `Read\|Grep\|Glob` | `guard_read.sh` | 15 | blocks (`onFailure: "block"`) |
| PostToolUse | `Edit\|Write\|MultiEdit\|NotebookEdit` | `post_write.sh` | 120 | never blocks (feedback only) |
| Stop | — | `stop_gate.sh` | 15 | never blocks (advisory) |
| SessionStart | — | `workflow_sync.sh` | 15 | never blocks (see [the workflow copy](#the-workflow-copy-each-clone)) |

`post_write.sh` runs `make lint`. If the project `Makefile` declares a
`LINT_FILES` variable (for example `LINT_FILES ?= .` used by the `lint`
recipe), it runs `make lint LINT_FILES=<written file>` instead; without it, or
when the payload has no plain path inside the project, the full lint runs.
An optional `LINT_EXTS` (for example `LINT_EXTS := .py .pyi`) limits the
scoping to files with those extensions, so a docs edit is not passed to the
linter; other files get the full lint.

The Python template (`templates/Makefile`) declares both (`LINT_FILES ?= .`,
`LINT_EXTS := .py .pyi`), so plain `make lint` still checks the whole project.
`install.sh <project> --migrate` upgrades the exact pre-#92 template `lint`
recipe (dry-run, `--apply`, `--rollback`); a customised `lint` recipe is left
as is, with a `[WARN]` that says how to scope it by hand. The C template does
not support it: its `lint` (clang-format, cppcheck, clang-tidy) runs over the
whole tree, so every write gets the full lint.

## Stop hook

Claude Code runs the Stop hook at the end of **every** assistant turn, not only
when the session closes, so `stop_gate.sh` is advisory and cheap:

- **What it does:** computes the working-tree fingerprint (about a second) and
  compares it with the last green full-check record (`.git/harness-check.ok`).
- **What it says:** `last green full check matches this exact state`, or
  `no green full check for this state`, or `unknown` when the fingerprint cannot
  be computed (never reported as green).
- **What it never does:** run `make check`/`check.sh` or block the stop.

The real full `make check` runs at the gates, at close and before a PR. Gates
and close write the green record only after a clean, green check of an
unchanged tree; the PR path blocks unless that record matches the exact current
state. The code gate, the close and the task-close and phase-close gates, on a tree and an
environment that were already green, reuse that run
and says `reused the green record`; to run the suite anyway:

```bash
HARNESS_FRESH_CHECK=1 ./harness/review_with_codex.sh code 1.1.1
```

Do so when a test depends on the hour, the network or a database, or fails now and then
([what is compared](architecture.md#reusing-a-green-check)). After each Edit/Write/MultiEdit/NotebookEdit, `post_write.sh` runs only `make lint` (feedback,
never blocks).

## Tiered suite: when the task-close is red

With [the tiered suite](configuration.md#tiered-suite) on, a subtask closes with the tests of
its task. If it broke something in another zone, the full suite finds it after the last close:
the PR is not opened and `make status` points to the task-close. Then:

1. `./harness/review_with_codex.sh task-close <N.M>`: red, `CHANGES_REQUESTED`, with each
   failure in its verdict.
2. claude-planner adds a subtask that repairs it, then
   `./harness/review_with_codex.sh task <N.M>`. This gate runs only the tests of the task, and
   only because step 1 was red.
3. The usual cycle of that subtask. Its close opens the PR once the full suite is green.
4. The task-close again, whole.

The task-close also runs the `integration` and `e2e` tests, which `make test` leaves out and no
other step runs. One that fails has the same way out; the PR may be open by then, so do not
merge it before the task-close is green. If it is red only because a service is not running
(a database, the network), there is nothing to repair: start it and run the task-close again.

## Recovery when a hook blocks Claude

The three guards (`guard_write.sh`, `guard_bash.sh`, `guard_read.sh`) fail closed: if they cannot
start, crash, time out or get an unreadable payload, the tool call is blocked
(`BLOCKED: harness hook … failed` / `harness guard error`). Claude Code
>= 2.1.295 is required for the start-up and timeout cases (`onFailure: "block"`
in `settings.json`). A broken toolkit therefore blocks Claude in every linked
project until you restore it. The toolkit adds no env var, flag or file to
turn the guards off. Claude Code's own `disableAllHooks` setting would switch
off every harness hook (guards, post-write feedback, stop gate), so it is not
a recovery path: do not use it to get past a block. Restore the toolkit
instead, yourself, from a shell outside Claude:

1. Find the root of the toolkit checkout the project uses. The `harness` link
   points to its `lib/`:

   ```bash
   TOOLKIT="$(git -C "$(readlink -f <project>/harness)" rev-parse --show-toplevel)"
   ```

   Normally this is `~/.claude-codex-harness`; during development it may be a worktree.
2. Find the last good commit. There are no tags yet: take the previous merge
   commit on `main` (`git -C "$TOOLKIT" log --merges --oneline`).
3. Restore only the code paths. Leave `skills/`, `packs/` and `catalog/` alone,
   so no skill link dangles:

   ```bash
   git -C "$TOOLKIT" checkout <good> -- lib settings.json agents codex install.sh link-global.sh
   ```

   Or revert the bad merge (`git -C "$TOOLKIT" revert -m 1 <merge>`) and push it.
   That needs no local restore.
4. Check that the guards answer a harmless payload with exit 0:

   ```bash
   cd <project>
   echo '{"tool_input":{"command":"ls"}}' | bash harness/guard_bash.sh; echo $?
   echo "{\"tool_input\":{\"file_path\":\"$PWD/notes.md\"}}" | bash harness/guard_write.sh; echo $?
   echo "{\"tool_name\":\"Read\",\"tool_input\":{\"file_path\":\"$PWD/notes.md\"}}" | bash harness/guard_read.sh; echo $?
   ```

5. Once a fix is merged, return to normal. Drop the temporary restore first:
   it is staged in those paths and would block the pull.

   ```bash
   git -C "$TOOLKIT" checkout HEAD -- lib settings.json agents codex install.sh link-global.sh
   git -C "$TOOLKIT" status --porcelain   # must print nothing
   git -C "$TOOLKIT" pull
   ```

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `BLOCKED: there is no in_progress feature` on a `src/` write | no subtask started | let the leader start one (step 4) |
| `BLOCKED: '<path>' is NOT in the declared 'files:'` | the code needs a file the plan did not declare | the leader adds it to the spec, `make plan`, and the plan gate runs again |
| ``BLOCKED: `make issue` runs outside the sandbox or without a prompt …`` (also `plan`, `parallel-*`) | Claude added an option, another variable or an environment assignment | Claude runs the form the message shows, alone; anything else you run yourself |
| `[FAIL] … no longer matches its seal` | a sealed acceptance test or plan file changed | revert it, or re-run the gate that approved it |
| `make check` red right after the plan gate | acceptance tests are red until the code exists (unless under a confirmed marker) | expected; continue to step 5 |
| The close says `blocked -> see progress/current.md` | Codex could not finish the close | fix the cause recorded there, then re-run `doc <N.M.K>` |
| `<N.M.K> is already closed (status: done)` on `doc` | the close already ran (even if it looked interrupted) | do not close again; if only the PR is missing, `./harness/review_with_codex.sh pr <N.M>` |
| `<N.M.K> has no APPROVED code review` on `doc` | the close needs the code gate first | run `./harness/review_with_codex.sh code <N.M.K>` |
| `… is red after the close of <N.M.K>: nothing committed` | `make check` failed after Codex closed | fix it (log path in the message), then `./harness/review_with_codex.sh close <N.M.K>` |
| `the reference doc fails the doc gate` on `close` | the doc of the close lacks frontmatter keys or section anchors | `./harness/review_with_codex.sh doc <N.M.K>` (repair mode: only that doc changes) |
| `the changelog fragment of the close is missing or invalid` on `close` | an activated project's last close of a task or issue has no valid `changelog.d/<N.M \| ISS-n>.md` | `./harness/review_with_codex.sh doc <N.M.K>` (repair mode: only that fragment changes) |
| `the repair changed files outside the reference doc` | a doc repair touched another file | needs human: check the paths listed, restore them, remove `.git/harness-doc-repair-<N.M.K>.json` |
| `[git] no git identity … root commit skipped` at install | `user.name`/`user.email` unset | set them and run `install.sh` again |

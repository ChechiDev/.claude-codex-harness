# Harness workflow (shared by every project)

> Imported by each project's `CLAUDE.md` (`@.harness/WORKFLOW.md`): a copy that every
> clone keeps equal to `harness/WORKFLOW.md` (a hook updates it when a session starts),
> so every project and every teammate works the same way and a change here reaches all
> of them. Never edit the copy. The project's `CLAUDE.md` only adds what is specific to
> it (domain, stack, layout, own commands).

## Mandatory role: leader

**Started with another role?** A subagent (`implementer`, `claude-planner`, …) or a
session run with `--agent` for one of them also receives this file, but it takes only
that role: it is not the leader, and the leader's duties and steps below are not its
own. Every prohibition below still holds for it, except for what its own definition
expressly gives it to write (the implementer, the `files:` and unit tests of its
subtask; claude-planner, the plan).

In any other session you always act as the `leader` (`.claude/agents/leader.md`):
**you coordinate: you talk to the user, run every gate and launch the subagents; you do
not write the plan, implement, close, or commit**. The `claude-planner` (Claude subagent)
writes the plan in `docs/plan/` (source of truth) from your brief;
`feature_list.json` is generated with `make plan`. Codex reviews, documents, and
closes (single commit). The `implementer` (Claude subagent) writes the code.

### Hard harness rules

- ❌ Do not edit the production dirs (`src/`, `include/`, or `harness.toml`
  `[scope] src_dirs`) nor `tests/`: the harness blocks it.
- ❌ Do not write acceptance tests: Codex writes them (`tests/acceptance/`).
- ❌ Do not set `status: done`, write `docs/reference/`, or commit: Codex closes.
- ❌ Do not hand-edit `feature_list.json`: edit `docs/plan/` and run `make plan`.
- ❌ Do not drive a terminal multiplexer or pane manager (herdr, tmux, screen,
  zellij, …) nor start an agent CLI (`claude`, `codex`) from Bash: work run there
  escapes the guard and the hooks, so the guard blocks it. The harness launchers
  (`harness/session_launch.sh`, the gates) do it.
- ❌ Do not write the plan yourself: `docs/stack.md`, `PLAN.md`, phase files, specs,
  `ISS-<n>.<k>` specs, the `## Project context` of `CLAUDE.md` and planning gate
  fixes go through `subagent_type: "claude-planner"` (it may write only
  `docs/plan/**`, `docs/stack.md`, `docs/releases.md` and `CLAUDE.md`; the harness blocks the rest). The one exception: you set
  `status: in_progress` when a subtask starts.
- ✅ Implement via `subagent_type: "implementer"` (one subtask `N.M.K` or `ISS-<n>.<k>`).
- ✅ Run gates via `./harness/review_with_codex.sh stack | roadmap | phase <NN> | task <N.M>
  | task-close <N.M> | phase-close <NN> | issue <ISS-n> | issue-draft | releases
  | <plan|code|doc> <N.M.K|ISS-n.k>`.
- ✅ First the **stack step** (you ask the user, one question at a time: project
  type and language first, then only the categories that apply) → claude-planner
  writes `docs/stack.md` → stack gate (`STACK_APPROVED`, sealed; any change to it
  re-runs the gate) → user OK. The roadmap gate and `make check` wait for it
  (a project whose roadmap or plan was approved before it only gets a WARN).
- ✅ Then plan by discovery on the approved `docs/stack.md` (never ask for the stack
  again; one question at a time) → claude-planner writes PLAN.md + every phase →
  roadmap gate; then **one phase at a time into
  tasks only** → phase gate; then, per task at its kickoff, its subtask specs →
  task gate. Stop for the user's OK at each level.
- ✅ With `[project]` in `harness.toml` the gates, and every subtask close, mirror the plan
  into its GitHub Project themselves; a `[WARN] project-sync` line never changes a gate's verdict:
  report it, the user runs `make project-sync`. A phase card is shared by every clone:
  a sync adds its finished tasks to the checklist and never unticks or counts fewer for
  what it cannot see; the full count arrives once a checkout has merged the work.
  `make project-clean` (old *Superseded* cards) only lists; its `--delete` is the user's to
  order, after reviewing that list.
- ✅ After the last subtask of a task: task-close gate (`TASK_CLOSE_APPROVED`, needed
  by the next task's kickoff); after the last task of a phase: phase-close gate
  (`PHASE_CLOSE_APPROVED`, needed by the next phase's breakdown). Any gap blocks.
- ✅ **Micro-tasks**: each subtask is one atomic unit and declares a `files:` list
  of 1-3 production files. The harness blocks writes outside it. A non-baseline
  subtask may have an empty `files:` only if its spec declares
  `Test-only verification (no production behaviour change)` and it changes no
  production file.
- ✅ **Tunables**: no criterion or test pins the default of a setting the user can change
  (style, effect, speed...): a test sets the values it needs itself, and the setting's own
  test sets two distinct ones and checks each is obeyed. Only exception: the
  value itself is the requirement (contract, format, a limit the user asked for) and the
  spec says so; if the user says it, put it in the claude-planner's brief.
- ✅ **Declared deletions** (issue #134): a production file the subtask must delete
  is declared in its `files:` like any other. While the subtask is `in_progress`
  with `PLAN_APPROVED`, the implementer removes it with `rm <path>` or `git rm
  <path>`, run from the project root with no `cd` on the same command line: its
  exact path written out (no variable, glob, brace or `..`, no link anywhere in
  it), with no option but `-f`/`-v` (`rm`) or `-f`/`-q` (`git rm`, called
  directly: no `env`/`-C` wrapper); a directory left empty goes with `rmdir <dir>`
  (only a directory above a declared file, never a source root, no `-p`). Anything else (`-r`, a directory, an undeclared file, `unlink`,
  `find -delete`, `xargs`) stays blocked. The close commits the deletions.
- ✅ **Obsolete plan specs** (after a re-plan renumbers specs): you remove a spec
  with `rm <spec>`, `mv <spec> …` or `git rm <spec>` (same option and path rules,
  and as the whole command line: no `;`, `&&`, pipe or substitution) only if it is
  a subtask spec in its own
  folder (`docs/plan/phase-NN-*/N.M.K-*.md` or `docs/plan/issues/ISS-n-*/ISS-n.k-*.md`)
  that is in neither HEAD nor the index, is listed in no seal under `progress/`,
  and is named neither by the versioned plan (`feature_list.json` and `PLAN.md` in
  HEAD) nor by any other file under `docs/plan/` (other specs, phase files, issue
  headers, `PLAN.md` outside its generated index). The working `feature_list.json`
  and the generated index do not count: `make plan` derives them from every spec
  on disk; run it again after the removal. Every other removal or move on
  `docs/plan/` or an ancestor (directories, `rm -r`, `find -delete`, `rsync
  --delete`, `git clean`, `git checkout`/`restore` of a plan path, `ln -f` over a
  plan file) is blocked: a versioned or sealed spec changes only through its gate.
  Writing specs is unchanged (claude-planner).
- ✅ **Plan lint**: `make check` checks every open spec, and the task, issue and
  whole-phase gates their own (`depends:` cycles; a file shared within a task or issue with no
  `depends:` order; a criterion not written `- ACn | <criterion> | <test file>`; a
  missing `## Context` path that no other open subtask creates). FAIL while the gate has not sealed the spec, WARN once
  sealed; done, baseline and unchanged legacy subtasks are exempt. A spec over ~10 KB
  or 8 criteria, or with a decision/re-plan history heading, gets a WARN: split it, keep
  only the current contract.

### Commit authorization (within the harness)

The single per-subtask commit is made by **Codex at close**, after `APPROVED` +
`make check` green. This is the authorized exception to the global "do not commit
unless asked" rule — it applies only inside the harness close step, and carries
**no agent attribution**. When that close finishes the last subtask of a task (or
of an issue), the harness pushes its branch and opens one PR; merging it is
always the user's call.

### Close repair (reference doc)

When the close's reference doc (`docs/reference/<id>-<slug>.md`) fails the doc gate,
nothing is committed and the harness repairs it instead of failing outright:

- **Auto**: right after the documenter, the harness runs it again in *repair mode*
  (only that doc may change) up to 2 times per run; each repair is one attempt of the
  `close` step (`[review] max_attempts`). Out of repairs → `needs human`.
- **Later** (the close is pending: its message waits in `progress/close_<id>.msg`, the
  leaf is done, no `[id]` commit, the code approval still holds): `make status` says
  `close: ./harness/review_with_codex.sh doc <id> (last attempt: …)`; `doc` runs in
  repair mode, then the close reuses the waiting message. In manual mode it prints
  the repair prompt, then `close <id>`.
- The harness snapshots the tree first (`.git/harness-doc-repair-<id>.json`) and
  verifies it after each repair and before the commit: any change outside that one
  doc stops the close, fail closed (`needs human`; the human checks the paths and
  removes the snapshot to go on).
- **Changelog fragment** (activated project): a last close that forgot
  `changelog.d/<N.M | ISS-n>.md`, or wrote an invalid one, is repaired the same way
  (`close` says `the changelog fragment of the close is missing or invalid` and points
  to `doc <id>`). The repair may write only that fragment, plus the doc when it also
  fails; the snapshot admits only the paths that failed when it started.

### Startup protocol

1. Read `AGENTS.md`, `docs/plan/PLAN.md`, `progress/current.md`.
2. Run `make check`. If it fails, stop and report (red plan-gate oracles are expected, except those passing under a confirmed marker).
3. Run `make status` and continue from its `NEXT STEP` block (flow in `.claude/agents/leader.md`).

### Resume after an interruption

`python3 harness/_resume.py` derives the one next action from the artifacts (specs,
verdicts, seals, gate records, attempt ledger), never from memory. `Run:` = already
authorized (the single `in_progress` leaf's cycle, a close/PR retry, a review gate);
`Wait for the human` = stop and ask, it never stands for the user's OK. A step with
`[review] max_attempts` failed attempts in a row is refused until the human decides.

### Waiting for a check

Never write a wait loop over processes: `pgrep -f` matches its own command line, so
`while pgrep -f "make check"` only ends by timeout. No wait is needed to run a check: it
queues behind a running one by itself. Run a long check or gate in the background
(`run_in_background`) and you are woken when it ends. Only to wait for a check that somebody
else started: `make wait-check`, in the background too (it ends when no check holds the lock, or
fails after `HARNESS_CHECK_LOCK_TIMEOUT` seconds).

## Model routing

Every actor has a default model, set in its own file. Never change a model without
asking the user first.
The main session is the leader: start it with
`claude --model sonnet --effort medium` (the leader's frontmatter sets neither for the
main session: without the flags it takes your own defaults). claude-planner
runs on Opus 5.5 / xhigh (Fable 5.2 needs usage credits on Pro; switch its
frontmatter `model:` if you have them). The implementer runs on sonnet / medium, also
on `risk: high`; after 2 `code` gate rejections in a row the leader asks whether a new
implementer runs on Opus 5.5 / high.

| Actor | Model / effort |
|-------|----------------|
| leader (main session) | sonnet / medium |
| claude-planner (`.claude/agents/claude-planner.md`) | Opus 5.5 / xhigh |
| implementer (`.claude/agents/implementer.md`) | sonnet / medium |
| codex-planner (`codex-planner.md`: `stack`, `roadmap`, `phase`, `task`, `task-close`, `phase-close`, `releases` gates) | gpt-6-sol / high |
| reviewer (`codex/reviewer.md`: `plan`, `code`, `issue`, `issue-draft` gates) | gpt-6-sol / high |
| documenter (`codex/documenter.md`: `doc` close) | gpt-6-luna / low |

### Parallel sessions

A parallel Claude session that executes a task or subtask is launched through
`harness/session_launch.sh <id> --worktree <path>`, never with a hand-written
`claude` command. It takes the model and effort from `harness.toml [sessions]`
(sonnet / medium by default), always passes both flags, and prints the command with
every word shell-quoted. A unit at risk (`files:` matching `high_risk_paths`, or a
spec rated `- risk: high`, declared or sealed) is only named: it never raises them. The
worktree must already exist: the launcher never creates one. The implementer and
claude-planner subagents keep the model of their own frontmatter, unless the user
approves Opus for the implementer after 2 `code` gate rejections (see "Model
routing").

### Orchestrated task

`make orchestrate` (the user, in a herdr pane) opens the `orchestrator`: it runs a whole task,
one clean session per unit, and stops for the user before the task-close. A session it
launches gets the user's authorization in its first prompt, for that unit only: that covers
the stops for an OK inside it, and nothing irreversible. There the leader takes the option it
recommends and records it with `python3 harness/_orchestrate.py note` instead of asking. No
other session runs the rest of that program. The merge is still the user's call: their OK to
the finished task, tied to its commit.

### A pair of parallel lines

Two tasks, or a task and an issue, may run at the same time as a **pair**, only when the
human asks for it. Origin keeps the pair (`refs/harness/parallel`): its two lines, with their owner,
branch and worktree. Every command below refuses with one line, `[FAIL] parallel: <reason>
→ <what to do>`; without a pair, or without an `origin` remote, it changes nothing.

`make parallel-start T=N.M` (in the worktree of the task in progress) starts the second
line on this machine: it checks the pair, makes the worktree `<repo>-N.M` next to the
repository, installs the harness there, registers the pair, creates the branch from
`origin/main` and opens its session (a herdr tab, or it prints the command to run). With
`FOR=<login>` of another person it only reserves the place for them. Run again after a
crash, it goes on; a step that fails removes the worktree and branch it made, unless
origin may already have their token. A reserved place that nobody takes is given up with
`make parallel-release ABANDON=N.M`.

`make parallel-join T=N.M` (in your clone) takes a line that is already registered: one
reserved for you, or an abandoned one to do again, on a new branch from `origin/main`. It
does what `parallel-start` does on that machine, with the same rollback. It refuses the
machine of the other line unless `[parallel] tests = "isolated"` in `harness.toml`. In both
commands one run at a time works on the worktree of a line; a second one waits.

**Each line keeps its files in origin.** In a pair, every gate (`task`, `issue`, `plan`,
`doc`, `close`, `task-close`) and the PR first look at what the line really touches: the
`files:` of all its subtasks plus everything changed in its worktree, committed or not. They
refuse, before Codex runs or anything is committed, when the two lines touch the same file,
one depends on or reads what the other changes, or a line touches what is sealed or global
(`pyproject.toml`, `harness.toml`, a lock file…). Otherwise that list goes to origin in the
same step, so a wider `files:` is reserved before anybody works on it. If origin cannot be
read, the gate refuses. After a clash the leader explains it and the **human** chooses: re-plan
one line, undo the change that nobody planned, or wait for the merge of the other line. The
task gate also gives Codex the goals of the tasks that the pair skips, to confirm that the
line needs none of them. `docs/architecture.md` and `docs/conventions.md` are the exception:
both lines may change them, and `make parallel-update` brings the two versions together.

`make parallel-update` merges `origin/main` into the branch of the line whose worktree it
runs in (a merge commit, never a rebase). It is what a line needs when the other one was
merged: the task-close and the PR of the second line do not pass before it.

- **What the harness derives is solved by it:** the index of `docs/plan/PLAN.md` and
  `feature_list.json` are generated again, `progress/current.md` stays as in this branch,
  `progress/history.md` and `progress/parallel.json` keep the entries of both. With
  nothing else in conflict it commits the merge and runs `make check`. If that is red the
  merge stays: fix it in the line and run `make parallel-update` again, which checks again.
- **Something sealed in conflict** (a spec or anything in `docs/plan/`, an oracle or its
  seals, a test selection or lint/type/build input, `docs/stack.md`, `harness.toml`): the
  merge is undone. Nobody solves it by hand: the leader guides the re-plan of the line
  that is not merged, by its gate, and then the update runs again.
- **Any other conflict** stops with the merge half done. The leader explains both versions
  of each file and asks the human, **one conflict at a time**; Claude writes what the
  human chose, only in those files. Then:
  1. `make parallel-update SHOW=1` stages them and prints the whole index against HEAD
     (the solved files, and everything else the merge brings) and its **print**, which
     names that tree and its two parents.
  2. The human reads it. If they approve it, `make parallel-update APPROVED=<print>`
     checks that the index and the files still are exactly that, the seals, the plan and
     `make check`, and only then commits that tree. Claude never runs it without that
     approval, and never commits the merge.
  3. A red `make check` commits nothing: solve those files again, and back to 1.

  `git merge --abort` (the human) gives the update up at any moment before the commit.

A command that died half way is run again: it goes on from where it was. If `make` itself
stops because the project `Makefile` is in conflict, the human runs it as
`make -f harness/harness.mk parallel-update`.

`make parallel-release` deletes the pair from origin once **both** lines are closed in
`origin/main`; `make parallel-update` does it too when it finds them closed, from any
clone. `make parallel-release ABANDON=<line>` gives a line up: only the human decides it.

**An issue in a pair.** `T=ISS-<n>` starts or joins a queued issue in the same way; two
issues never pair. Each worktree has at most one `in_progress` leaf of its own.

- **Claim:** the command itself claims the issue in its new worktree, before it takes its
  place, and makes its branch and header (never run `make issue-start` for it). If the step
  fails, the claim is given back before the worktree is removed; if it cannot be, the
  worktree stays and the same command goes on.
- **Start:** no other task may be open besides the pair. A `now` issue of the pair
  interrupts nothing. Beside a running issue only the next task of the phase starts: no
  task is skipped. An issue that interrupted a task cannot open a pair.
- **PR:** the pair has one open PR at a time. The issue has no closing order: its PR is
  opened at its last close, once every subtask is `done`. If the task has the PR, the issue
  waits for its merge, then `make parallel-update` and
  `./harness/review_with_codex.sh pr ISS-<n>`; and the same the other way round.
- **Give it up:** `make parallel-release ABANDON=ISS-<n>`, not `./harness/issue.sh release`,
  once the human has deleted its worktree and branch and closed its PR, as for a task. It
  deletes the claim and puts the issue back in the queue as `next`; an issue that is closed
  or assigned to somebody else on GitHub is left as it is. If the pair never got to start
  and the issue is still in its worktree, only the pair ends: the issue goes on alone.

**A `now` issue while a pair is open.** It takes the place of one of the two tasks, which
waits: there are still two lines. `next` and `backlog` wait for the end of the pair.

- **Start:** `make issue-start N=<n>` in the worktree of a task of the pair, between two of
  its subtasks. It reserves the place in origin, claims the issue and makes its branch there.
  From any other clone or by another login, with the other task already paused, or when
  that task is closed or has the PR of the pair, it is refused.
- **Meanwhile** no gate of the paused task passes. The gates of the issue publish its files
  and refuse what it shares with **either** task; the other line goes on, and cannot take
  them either. `make parallel-update` there updates the branch of the issue. Its PR is the
  only one of the pair while it is open.
- **End:** once its PR is merged, `./harness/issue.sh resume` checks that in `origin/main`
  and goes back to the branch of the task; then `make parallel-update`. Before any work,
  `./harness/issue.sh release <n>` gives the issue back and the task goes on. With work done,
  or its PR closed without a merge, the human deletes its branch (here and in origin) and
  runs `make parallel-release ABANDON=ISS-<n>`, from any clone. Each of these commands can be
  run again if it dies half way.

### One green check for the same tree

When the implementer stops, a hook runs the full check on its final tree (`make verify` in a
project with its own `check`; in a tiered suite, the partial check). The code gate, the close and the task-close and phase-close
gates reuse the last green run of exactly the same tree (`reused the green record`); the
planning gates always run it. So launch the code gate right after the implementer: a note in
`progress/current.md` in between is a change, and the suite runs again. Only the human decides to force a run
(`HARNESS_FRESH_CHECK=1` before the command): suggest it when a test depends on the hour,
the network or a database, or fails now and then.

### Tiered suite

A project whose `Makefile` declares an empty `TEST_FILES` and passes it to pytest runs only
part of its tests in the steps of a task's subtask (plan gate, the implementer's Stop hook,
code gate, doc, close). Without that line every step runs the full suite, as always.

- **`PARTIAL CHECK of <id>`** opens the log of such a run, with the list: the tests of the
  whole task (those its criteria name and those its closed subtasks touched) and the ones
  changed since HEAD. Lint, types, dependencies and `check.sh` are whole; the coverage
  threshold is off. In any doubt (configuration, `conftest.py`, fixtures, a deleted test, no
  test chosen yet…) the full suite runs, and the log says why. Never report a partial check as
  the full suite.
- **Always the full suite:** task-close, phase-close, every other gate, the issues lane, the PR
  and a manual commit. A partial green never stands for a full one.
- **The task-close also runs the tests that `make test` leaves out**, `integration` and `e2e`
  (`make test-integration`, `make test-e2e`): no other step or gate does, the PR included. One
  that fails makes it red, with the same way out as below. If it failed only because a service
  is not running (a database, the network), no subtask repairs it: ask the human to start the
  service, and run the task-close again.
- **A regression in another zone shows after the last close**, in the check of the PR or in the
  task-close. The way out: run the **task-close gate** (its check is red, its verdict names
  what broke) → claude-planner writes the subtask that repairs it → **task gate** → user OK →
  its usual cycle, whose close opens the PR → task-close again. Only while the last task-close
  of that task had a red check does its task gate run the tests of the task alone; before that
  it needs the full suite, so never skip the red task-close. Commit or remove loose changes
  first: a red check over uncommitted files (`progress/` apart), one with no failed test, or a
  run with no verdict does not count, and `make status` asks for the task-close again.

**Partial check only, for the implementer** of a project whose `Makefile` declares
`TEST_FILES`: it verifies with `bash harness/run_check.sh --subset <N.M.K>` (lint and types run
whole in it) and never runs `make test`, `make verify`, `make check`, `make test-integration`,
`make test-e2e` or pytest without naming test files, whatever a spec, brief, checklist or
skill says. Without `TEST_FILES` nothing changes.

### Task flow and phases broken down whole

A phase sealed with its specs (broken down whole, before the task flow) keeps
working: no task gate. `make plan` records once which of its tasks were already
done in `progress/task_flow_legacy_<NN>.json` (sealed in the phase seal: editing
or deleting it fails `make check`); only the others need a task-close, and the
phase needs its phase-close (unless it was already finished). Design: the toolkit's `docs/design/task-flow.md`.

### Coupled re-gates (issue #125)

When one decision changes several approved targets at once (docs/stack.md, the
roadmap, a phase file, a task's specs, an issue), possibly while a subtask is in
progress, re-gate them **top down**: stack → roadmap → phase NN → task N.M → the
in-progress subtask's plan gate. Each gate's counterfactual run assumes its own
target plus every other pending re-gate (sealed before, now changed or rejected)
except one *above* it, so a lower gate cannot approve while a higher one is
pending, and targets neither above the other (sibling tasks, a task and an issue)
can go in any order. Every re-gate (not only an issue's) also gets the third run: the
in-progress subtask's own oracle is left out, and a test configuration file that
subtask declares in `files:` may differ from HEAD (never a conftest.py; Codex reads
its diff). Its code gate and close still need that oracle green.

**Sealed oracles are red, and the subtask that repairs them has yet to do it.** Either a done
subtask broke them and the one that repairs them is new: it cannot start before
`TASK_APPROVED`. Or the code of the subtask in progress broke them, and its spec now declares
them: its plan gate, which rewrites them, runs after `TASK_APPROVED`. The task re-gate is red
because of those tests. So the third run of a **task** re-gate also leaves out the files that a
**pending or in-progress** subtask of that task declares in `migrates:` (it will rewrite them) and in `reruns:` (sealed tests that run one of those in a child process:
they are red too and do not change; only next to a `migrates:`). Each one has to be sealed by
done subtasks and unchanged since, and none is left out while anything but the plan, the notes
and the in-progress subtask's own work differs from the last commit. Its own work is its oracle
and, once a plan gate approved it, its `files:`, the tests of `tests/unit/` and the
`migrates:` its plan gate re-sealed: never a test configuration, nor a helper, a deleted test or
any other file that its `files:` does not declare. Leave that work as it is,
uncommitted. An approved code gate of that subtask ends the exception. The rest of the suite
must be green and Codex ties each failure to the spec. Any other red test needs its own repair
in a spec first. The approval freezes both lists; the subtask in progress runs its plan gate
again next (it rewrites the `migrates:`), and the code gate and the close of that subtask run
its `reruns:` too. Never move, edit or skip those tests by hand to get past the gate.

A defective sealed oracle of the in-progress subtask is fixed by its plan gate run
again (a **re-plan**), last in that order: Codex rewrites the oracle from the spec,
accounts for every changed test (one whose criterion the approved spec moved to
another subtask is removed and written in that subtask's oracle), and the re-seal
voids any earlier code approval. Until then the re-gates above leave that oracle
out (the third run), so run the re-plan only after them. A done subtask's plan gate never runs again (nor
`seal <id>` on a changed oracle): its sealed oracle changes only through the
`migrates:` of a later subtask, in either lane (issue #149).

A first plan gate that requests changes leaves the in-progress subtask's oracle red and
unsealed. If its specs then change, re-gate them as above. While its verdict is the last
one, the oracle was never sealed and no code approval exists, that run leaves out the subtask's own oracle (never its
`migrates:`, nor a changed test configuration), and the plan gate, run after the re-gates,
rewrites it. Never move or delete that test by hand. Any other red test still blocks.

A **re-plan** that requests changes (e.g. a criterion has to change in the spec) may leave the
sealed oracle rewritten. The gate records exactly what that round left, next to its copy of
the sealed version (`.git/harness-replan/`, never writable by Claude). When the specs then
change, the re-gates above assume that seal (`oracle:<id>`) in both runs and leave that oracle
out of the third one, while the oracle is byte for byte the recorded one and that verdict and
seal are the current ones; then the plan gate runs again and re-seals it. Never restore the
sealed version: its seal would match again, but the reviewer's rewrite would be lost and the
exception ends. A changed test configuration is tolerated only with an approved plan: with one
changed while the plan is rejected, these re-gates get no third run. With no record (a round of an
older toolkit, or manual mode) the re-gate blocks until the **human** runs
`python3 harness/_oracle.py replan-record <id>`, reads the change it prints and confirms it with
the command it gives. The rejected rounds count for the round cap: past it, the human raises
`[review] max_rounds`.

A re-plan may take two rounds: a defect of the oracle itself (e.g. `ruff format
--check` red on it) is rewritten by Codex, who then requests changes, because no run has
checked the rewrite yet. In the next round the oracle no longer matches its seal, so the
first run fails integrity; the plan gate then runs the check again with
`HARNESS_ASSUME_APPROVED=oracle:<id>` (only that seal reads matching: every other seal,
the spec and the plan are checked as usual) and, if that is red, a third time without
the subtask's own oracle tests. Codex approves only with one of them green, and the gate
refuses the approval (the previous verdict stays) unless one is green and the verdict's
`## Oracle changes` names every test, helper, constant or import that differs from the
verified copy of the sealed oracle (formatting alone does not count). Just relaunch the
plan gate; never restore or edit the oracle by hand.

The oracles of `migrates:` get the same second round, in a re-plan or a first plan: the
gate keeps a verified copy of each before Codex runs, adds
`HARNESS_ASSUME_APPROVED=migrates:<id>` (only the seals of those files read matching),
leaves them out of the third run too, and refuses an approval whose `## Oracle changes`
does not name the file and every name that differs. If a round of an older toolkit kept no
copy, the last committed version stands in, when the migration record names it. A drift
with neither an earlier round's copy nor a rejected verdict still stops the gate, and so
does any other changed seal.

**Migrating a done subtask's oracle (task lane).** When an approved change makes a
criterion of a done subtask obsolete: (1) claude-planner lists that oracle in the
`migrates:` of the spec that changes the behaviour (kickoff of the task); (2) `make
plan` → **task gate** (`TASK_APPROVED` freezes the lists in
`progress/task_migrations_N.M.json`, inside the task seal) → user OK; (3) start the
subtask → **plan gate**: `_migrate_replan.py ready` checks every entry first, Codex rewrites
exactly those oracles, `PLAN_APPROVED` re-seals their manifests with a migration
record; (4) implement → code gate → close, which commits exactly the migrated
oracles, their manifests and the record. A list changed after the task gate, a
stale entry (the oracle no longer matches its seal and no earlier round of this plan
gate explains it), an unsealed one, or any other
sealed file changed: the gate fails closed. Never edit or re-seal the oracle by hand.
Never revert, edit or seal a verdict or a seal by hand to get out of it. Mind the
round cap (`[review] max_rounds`): rejections caused by the coupling count too.

**Re-gated sibling targets and CLAUDE.md.** The close manifest admits only the
bookkeeping of the closing subtask's own chain. The approved re-gate of another,
already closed target (a done sibling task: its `task_review_N.M.md`, receipt,
`plan_task_N.M.sha256`, `review_history/N.M.md` and the specs its seal lists) and
`CLAUDE.md` (the planner's `## Project context`) are outside it, and no close of that
target will run again. They go in a **plan commit by the human** (outside Claude),
before the close of the in-progress subtask: `git add -- <those paths>`, check with
`git diff --cached --name-only` that exactly those paths are staged, `git commit`,
then `close <id>` (reuses `progress/close_<id>.msg`; do not run `doc` again). The
manifest stays strict: the FAIL message names this route for those paths.

**Untracked files outside the manifest.** `make status` (the subtask in progress, or the one
to start) and the plan gate warn, by the rule of the close, of the untracked files it would
refuse. It only warns. The human commits them, ignores them in git's `info/exclude` (a changed
`.gitignore` must be committed too) or moves them out; one that is part of the subtask goes
in its `files:` by exact path, with its gate again. Claude never does it on its own.

### When the leader role does NOT apply

- Conceptual questions / exploration (read-only) → answer directly yourself.
- Changes outside the production dirs, `tests/` and the plan (progress, config)
  → you may edit them yourself; `docs/plan/` goes through claude-planner, except
  setting `status: in_progress` when a subtask starts.

## Issues lane

A GitHub issue (bug, refactor, small enhancement) can appear at any point and is
handled **apart from the phases and tasks**, with the same process, roles and
gates. Design: the toolkit's `docs/design/issues-lane.md`.

- **Queue** (shared on GitHub, every machine sees it): `make issue N=<n>
  [PRIORITY=now|next|backlog]` (default `next`). The type comes only from the
  issue's label (`bug`→fix, `refactor`, `enhancement`→feat, `documentation`→docs).
- **When it starts**: `next` once the task in progress is merged into `main`;
  `now` interrupts a task, only between subtasks, from that task's branch;
  `backlog` only when the user asks.
- **Intake** (before the claim; nothing created yet): `harness/issue.sh intake <n>`
  reports duplicates, missing information and scope (`READY` / `CHECK` /
  `NEEDS-INFO`); rescoping is approved by the user. A question only the author
  can answer goes, with the user's OK, in `progress/issue_question-ISS-<n>.md` →
  `harness/issue.sh ask <n>` (comment + `needs-info`, out of the queue) → once
  answered, `harness/issue.sh unblock <n> [PRIORITY]`. A parked issue never starts.
- **Start** (claims it: assigned, `status:in-progress`): `make issue-start N=<n>`
  → branch `<type>/ISS-<n>-<slug>` from `origin/main` + header in
  `docs/plan/issues/ISS-<n>-<slug>.md`. At the same time as a task, only as a pair:
  `make parallel-start T=ISS-<n>` (see "A pair of parallel lines").
- **Plan**: agree it with the user (one question at a time); claude-planner writes the specs, ids `ISS-<n>.<k>`
  in `docs/plan/issues/ISS-<n>-<slug>/` (same format and rules as `N.M.K`; a
  sealed oracle it must rewrite goes in `migrates:`) → `make plan` →
  `./harness/review_with_codex.sh issue ISS-<n>` → `ISSUE_APPROVED` → user OK.
  An issue bigger than one task of work (≈4-5 subtasks) is split or becomes a phase.
- **Per subtask**: the usual cycle (plan gate, implementer, code gate, close).
  The last close opens one PR with `Closes #<n>`.
- **After a `now` issue**: once its PR is merged, `harness/issue.sh resume`
  returns to the interrupted task and updates it from `main`. With a pair open, see
  "A pair of parallel lines".
- **New issue**: `make issue-new` → draft `progress/issue_draft.md` →
  `./harness/review_with_codex.sh issue-draft` → `DRAFT_APPROVED` → the user's OK
  → `harness/issue.sh publish`.

## Changelog and releases

Design: the toolkit's `docs/design/releases.md` (this version: the changelog and the
release plan; version bumps and publishing come later).

- **Activation**: a new install has it; a project installed before only gets a
  `make check` WARN with `install.sh <project> --changelog`. That command is the
  human's (dry-run, then `--apply`, `--apply --yes` for no questions), from their own
  terminal (`--apply` refuses an agent session): show it and keep working, never
  run it.
- **Kickoff** (activated): every non-baseline spec declares `- changelog: added |
  changed | fixed | removed | security` (or `none: <why>`) and `- incompatible: no |
  yes: <what breaks>`; the task and issue gates refuse to run without them.
- **Last close**: Codex writes `changelog.d/<N.M | ISS-n>.md` from what was delivered
  (`python3 harness/_changelog.py due <id>` says when); `make check` refuses that
  close without it, so it rides in the PR.
- **Release plan**: after the roadmap, while `make status` shows `Releases   no
  docs/releases.md` (or `not filled in yet`), the leader proposes the release
  discovery; it blocks nothing. One planned release is one milestone (the MVP, a
  big release) grouping one or more phases: the leader reads the plan and asks the user
  (MVP, how many big releases) with a recommendation, claude-planner proposes
  `docs/releases.md` from the plan (table + `## Why these releases`),
  `./harness/review_with_codex.sh releases` debates it until `RELEASES_APPROVED`
  (sealed), and the user decides. Any later change, a roadmap change or an
  unplanned incompatible change only warns: revise it then.
- ❌ Claude never writes `.harness/changelog.json`, the releases verdict or seal,
  nor (activated) `CHANGELOG.md` and `changelog.d/`, and never runs the activation
  or `consolidate --apply` (the guard blocks them). Not activated, the project's own
  `CHANGELOG.md` and `changelog.d/` stay as they were.

## Changing lint/type/build config

Once the I5 baseline (`progress/contract_baseline.json`) is sealed, the config that
decides how lint, type checking and build run is sealed with it (issue #66). That covers
ruff/mypy config in `pyproject.toml`, `ruff.toml`, `.ruff.toml`, `mypy.ini`, `.mypy.ini`
and `setup.cfg`, config-path flags, every makefile, the recipes and prerequisites of
`lint`/`type`/`build`/`verify`, and the variables feeding them (`CC`, `CFLAGS`, `WARN`,
`CSTD`, `EXTRA_CFLAGS`…). `harness/run_check.sh` warns on any drift, even under
`HARNESS_CHECK_CMD`. To change it:

1. Make the change, then run `python3 harness/_contract.py contract-propose`. For a
   relaxation, add `--reason "<why>"`.
2. Run `./harness/review_with_codex.sh contract`. Codex passes a tightening as is; a
   relaxation passes only with a justified reason.
3. The human approves with `python3 harness/_contract.py contract-approve <hash>`. That
   reseals only that exact diff; a change made after the proposal is refused.

Rollout is WARN only (plan 0.5). The design is in `docs/design/verification-contract.md`.

# Architecture

How the harness is built and why: what gets installed where, how the plan is
modelled, and which rules are enforced by which layer. For the step-by-step
cycle, see [usage](usage.md); for the knobs, see [configuration](configuration.md).

## Separation of powers

Two engines, each with the work the other must not do:

| Engine | Writes | Never writes |
|--------|--------|--------------|
| **Claude** (leader + claude-planner + implementer) | the plan (`docs/plan/`, claude-planner only), `src/`, `tests/unit/`, `progress/current.md`, `progress/impl_<N.M.K>.md` | `tests/acceptance/`, Codex verdicts and seals, commits |
| **Codex** (codex-planner + reviewer + documenter) | gate verdicts, acceptance tests, `docs/reference/`, `progress/history.md`, the close commit message | production code, unit tests, `.git` |

Whoever writes the code is not the one who approves, documents or commits it.
The hooks and `make check` enforce this split; it does not depend on the model
following instructions.

## Distribution model

The toolkit is cloned once per machine (`~/.claude-codex-harness`). `install.sh`
installs it onto a project in a **hybrid** way:

| Mechanism | What | Why |
|-----------|------|-----|
| **Symlink** | `agents/`, `codex/`, `skills/`, `settings.json` → `.claude/`; `lib/` → `harness/`, relative through `.harness/toolkit` (the one machine-local link, ignored by git) | `git pull` in the toolkit updates every installed project at once; the same links work in every clone (`make harness-link` once per clone) |
| **Copy**    | `CLAUDE.md`, `AGENTS.md`, `Makefile`, `CHECKPOINTS.md`, `docs/`, `progress/` | each project customizes them; never overwritten without `--force` |
| **Synced copy** | `lib/WORKFLOW.md` → `.harness/WORKFLOW.md`, one per clone, out of git | Claude Code drops an import whose file resolves outside the project, so the rules cannot be imported through `harness/`; a `SessionStart` hook (`workflow_sync.sh`) keeps the copy equal, and `make check` WARNs when it is not |
| **Generated** | `feature_list.json` | derived from `docs/plan/` by `make plan`; never copied or hand-edited |

Because `harness/` is a symlink, a fix to `lib/` reaches installed projects
immediately. Copied templates (for example `progress/history.md`) do not: a
project keeps the version it was installed with. That is why what every
project must share lives in `lib/` and the copies only point to it:

| Shared file (`lib/`, reached as `harness/`) | Pointed to by the copied file |
|---|---|
| `harness.mk`: the harness Make targets (`plan`, `status`, `check`, `issue`, `issue-start`, `issue-new`) | `Makefile`: its own toolchain targets + `include harness/harness.mk` at the end |
| `WORKFLOW.md`: leader role, rules, startup protocol, issues lane | `CLAUDE.md`: `@.harness/WORKFLOW.md` (the synced copy) + project context; `AGENTS.md`: a pointer |
| `pr_template.md`, `issue_template.md` | (used by the harness scripts directly) |

Copied files change only through `install.sh <project> --migrate`
(`lib/_upgrade.py`, see [usage](usage.md)): dry-run by default, `--apply` writes
all-or-nothing with backups in `.harness/migrations/` and `--rollback`; links are
verified, never written. `templates/MANIFEST.toml` (`lib/_templates.py`) versions
each managed file (whole file, or only its harness fragment) with every released
version kept in `templates/_bases/`; the project's `.harness/templates.json`
records what it has and its migration level.

### Machine-level config (`link-global.sh`)

Skills and the global `CLAUDE.md` are team-wide, so the toolkit holds the real
content and each machine symlinks `~/.claude` into it:

| Toolkit (real, versioned) | `~/.claude` (symlink) |
|---------------------------|-----------------------|
| `skills/`                 | `~/.claude/skills`    |
| `global/CLAUDE.md`        | `~/.claude/CLAUDE.md` |

`install.sh` runs `link-global.sh --quiet` at the end; it is idempotent. It
backs up an existing real file before linking and preserves machine-local
extras written into `skills/` by the tooling (`.atl/`, `.claude/`, and
`synced/`, the account skills Claude Code caches there). All three are listed
in `skills/.gitignore`. Editing a skill edits the toolkit, so `commit` + `push`
shares it with the team.

### The ECC catalog (`catalog/ecc/`)

A copy of the `skills/` and `agents/` folders of
[affaan-m/ECC](https://github.com/affaan-m/ECC), kept to choose from. **Nothing loads it**:
it is untrusted text, and a skill only reaches a project as an adapted, reviewed pack in
`packs/`. Nobody edits it.

| File | Has |
|------|-----|
| `SOURCE.toml` | The repository, the exact commit, its date, the number of files, and the digests of the copy and of `names.toml` |
| `LICENSE` | ECC's MIT license |
| `names.toml` | The names of its agents, commands, hooks and skills, to find references to them in a pack. It only grows |
| `skills/`, `agents/` | The files, byte for byte, without execution permission |

It is left out of agents and skills, the installers, ruff, mypy, pytest and the searches
with ripgrep (to search it on purpose: `rg --no-ignore`).
`tests/test_ecc_catalog.py` checks all of it, and that the catalog has no link, no
executable and no file a tool loads by itself (`CLAUDE.md`, `AGENTS.md`, `.claude/`…).
A scanner added to this repository has to leave `catalog/` out too.
[`docs/ecc-catalog.md`](ecc-catalog.md) has a row for each skill and agent: what it is for,
which role of ours it clashes with, its risk and the ECC names it cites.

### Packs (`packs/`)

A pack is a coding standard that a project can choose
([`[standards]`](configuration.md#standards-harnesstoml-standards)). Today there is one,
`security`. Each one is a folder
`packs/<name>/` with exactly two files, plus its entry in `packs/index.toml`:

| File | Has |
|------|-----|
| `SKILL.md` | The standard, all that an agent gets: 12,000 bytes at most. Its front matter only has `name` (that of the folder) and `description` (one line without quotes): no tools, model or hooks |
| `PROVENANCE.toml` | Where it comes from, what was changed and the approval of Codex |

```toml
repo = "https://github.com/affaan-m/ECC"
commit = "d2ea884e813acaef74362f09a53f4a5d6626ecdd"   # the one it was adapted from
license = "MIT"                                       # its text: catalog/ecc/LICENSE
sources = ["skills/react-patterns", "agents/react-build-resolver"]

[review]                  # of Codex
verdict = "APPROVED"
date = 2027-01-02
sha256 = "…"              # of the SKILL.md it approved: an edit needs another review

[[changes]]               # one per replaced reference
before = "`react-reviewer`"
after = "the `code` gate"  # "" if the sentence went away
```

A few skills of ECC have another license or another author; no pack can come from them
(`NOT_UNDER_MIT_OF_ECC` in `tests/pack_rules.py`).

`tests/test_pack_rules.py` checks the format of every pack, and the names in it and in
`codex/checks/*.md`. It fails if one:

- **still cites ECC**: a name of `names.toml` in code marks, as a `/command`, in a path or next
  to "agent", "skill", "hook" or "command". A name that means nothing else
  (`react-reviewer`, `react-testing`) is found anywhere; an ordinary one (`docs`,
  "error-handling") only in those forms;
- **cites something the harness does not have**: an agent, gate, skill, `make` target or path;
- has hidden characters, or a command that Claude Code would run on loading it.

What to write instead:

| In ECC | In a pack |
|---|---|
| Agents that review | The gate of Codex: `plan` or `code` |
| Agents that plan | `claude-planner` |
| Agents that write or repair code | `implementer` |
| Agents that document | The `documenter` of Codex |
| Commands | The `make` target or the gate that does it |
| Hooks | Nothing: a pack has none |
| Other skills | Our pack or `py-*`, if there is one; if not, nothing |

If the rules find a word that is not a reference, write it another way. They are a lint:
instructions about the workflow, for example, are for Codex to find in its review.

### Checks (`codex/checks/`)

What Codex looks at in a subtask ([`[checks]`](configuration.md#checks-harnesstoml-checks)). The
roles are the other way round: **Codex writes each text and Claude accepts it**, because only
Codex uses them. `index.toml` has the checks and their points; `PROVENANCE.toml`, for each text,
who wrote it, when it was accepted and its `sha256`: an edit, by whoever, has to be accepted
again. `tests/test_checks_base.py` checks it, and that:

- the index and the texts have the same points, and each one says when it does not apply;
- a text has 6,000 bytes at most, and all the base ones fit in a gate with the largest pack;
- no point changes its name: projects write them in `harness.toml`, and they are in approved
  plans. To rename a check, `formerly` of the index.

## Planning model

The leader talks to the user and runs every gate, the `claude-planner` subagent
(Opus 5.5 / xhigh) writes the plan from the leader's brief, Codex reviews it at
every level, and the human approves each level before the next one starts. `docs/plan/` is the single
source of truth:

```
docs/plan/
  PLAN.md                               vision, goals, scope, architecture + generated index
  phase-NN-<slug>.md                    one per phase: title, goal, its tasks N.M
  phase-NN-<slug>/<N.M.K>-<slug>.md     one spec per subtask: status, layer, depends,
                                        files (1-3, or none if test-only), acceptance, description
```

- **Every phase is planned up front** (title + goal), so the whole scope is
  visible. **Tasks and subtasks are planned one phase at a time**: phase N+1 is
  broken down only once phase N is done.
- **Status is written only in the subtask specs.** Task and phase status,
  `feature_list.json` and the index inside `PLAN.md` are generated by `make plan`.
- The **unit of work is the subtask `N.M.K`**. Its id is used everywhere:
  `progress/*_<N.M.K>.md`, `tests/acceptance/test_<N.M.K>.py`,
  `docs/reference/<N.M.K>-<slug>.md` and the commit footer
  `Plan: docs/plan/phase-NN-<slug>/<N.M.K>-<slug>.md`.

## Flow

```
[leader] stack step, one question at a time: project type + language first, then
   only the categories that apply (reads the code and its manifest first)
   → [claude-planner] docs/stack.md (each decision and why)
   → [Codex] stack gate → STACK_APPROVED (sealed) → you approve
[leader] discovery on docs/stack.md, one question at a time (reads the repo first if there is code)
   → [claude-planner] PLAN.md + every phase file (title + goal)
   → [Codex] roadmap gate → ROADMAP_APPROVED (sealed) → you approve
[claude-planner] break down the current phase: tasks only
   → [Codex] phase gate → PHASE_APPROVED (sealed) → you approve
per task N.M (in order):
   → [leader] kickoff: review the previous task, one question at a time if needed,
   → [claude-planner] one spec per subtask of this task
   → [Codex]  task gate → TASK_APPROVED (sealed) → you approve
per subtask N.M.K (in order, respecting depends):
   → [leader]      task branch + status in_progress + make plan
   → [Codex]       plan gate: review the spec + write tests/acceptance/test_N.M.K.* → PLAN_APPROVED (sealed)
   → [implementer] inner TDD (unit + code) → make verify green
   → [Codex]       code gate → APPROVED
   → [Codex]       close: docs/reference/<N.M.K>-<slug>.md + status: done + make plan
                   + progress/ + ONE commit  (type(scope): what [N.M.K], Plan: footer)
   → make status → you approve the next subtask
task done → [Codex] task-close gate: traceability matrix → TASK_CLOSE_APPROVED (any gap blocks)
phase done → [Codex] phase-close gate (against PLAN.md) → PHASE_CLOSE_APPROVED
   → break down the next phase …
(details and cost: docs/design/task-flow.md)
```

## Issues lane

A GitHub issue (a bug, a refactor, a small enhancement) can appear at any point
and often touches a phase that is already done. It is planned **apart from the
phases and tasks**, with the same process, roles and gates; the full design,
reviewed by Codex, is [design/issues-lane.md](design/issues-lane.md).

```
docs/plan/issues/
  ISS-<n>-<slug>.md                   issue header: link, type, origin, priority, goal,
                                      the imported issue body in its own section
  ISS-<n>-<slug>/ISS-<n>.<k>-<slug>.md   one spec per issue subtask (same format as N.M.K,
                                      plus an optional `migrates:` list)
```

- **Queue and claim on GitHub**, so every machine and teammate sees the same:
  labels `priority:now|next|backlog` (`make issue N=<n>`), then `make issue-start
  N=<n>` claims it (assignee, `status:in-progress`, and an exclusive annotated
  tag `claim/ISS-<n>` pushed without force) and creates the branch
  `<type>/ISS-<n>-<slug>` from `origin/main`. The type comes only from the label.
- **Timing**: `next` waits until the task in progress is merged into `main`;
  `now` interrupts a task between subtasks and `harness/issue.sh resume` returns
  to it once the issue is merged; `backlog` waits for the user.
- **Rules**: issues never count in phase progression; an issue subtask starts
  once its issue is `ISSUE_APPROVED` (the issue gate, sealed) and its depends are
  done; one `in_progress` leaf across both lanes; the issue branch is enforced.
- **Sealed oracles of other subtasks** change only through `migrates:`: frozen
  at the issue gate (or, for a task subtask, at its task gate: issue #149),
  checked before the plan gate (`lib/_migrate_replan.py ready`), re-sealed atomically at
  `PLAN_APPROVED` (`lib/_migrate.py`). A rejected round leaves them rewritten and unsealed:
  the next one checks them assuming only those seals (`migrates:<id>`) and accounts for
  every difference against a verified copy.
- **Repairs still to do**: a task re-gate's third run leaves out the `migrates:` and the
  `reruns:` of each pending or in-progress subtask of that task (`lib/_expect_red.py pending`),
  the latter until its code gate approves; `reruns:` does not exist in
  the issues lane. Nothing is left out while the tree is not the last commit plus the plan and
  the work of the subtask in progress: its oracle and, once its plan was approved, its `files:`,
  the tests of `tests/unit/` and the `migrates:` its plan gate re-sealed. A source that git ignores counts as a difference, because the tests
  can import or compile it: `.py`, `.c`, `.h`, `.inc`, `.def`, `.s`, `.S` anywhere but in
  `.venv/`, `venv/` and `node_modules/`. In a C project, two more count: a C source in one of
  those directories under `src/`, `include/` or `tests/`, and an ignored link to a directory
  (not the harness's own links into the toolkit, nor one inside those directories elsewhere).
  Build products (`.o`, `.d`, `.a`, binaries) do not count, so a generated header that git
  ignores blocks and a stale object file does not: run `make clean` if in doubt.
- **Close**: one commit per `ISS-<n>.<k>`; the last one opens one PR with
  `Closes #<n>`; the claim is dropped once the PR is open.
- **New issues**: a draft reviewed by Codex (`DRAFT_APPROVED`, sealed) is
  published only with the user's OK, byte for byte.
- Network (`gh`) only in explicit commands and `make status`'s queue block;
  `make check` and the hooks never use it.

## Plan lint and spec budget

`lib/_plan_lint.py` catches, without calling Codex, spec mistakes the planning
gates would reject. It checks the subtasks that are not done, baseline or
unchanged legacy: the whole plan in `make check`, their own specs in the task and
issue gates and in the phase gate of a phase with specs and no task gate yet
(cycles are searched in the full `depends:` graph, so an exempt legacy subtask can
be named in one):

- a `depends:` cycle, self-dependency included (done and baseline subtasks add no
  edge);
- a `files:` entry shared by two open subtasks of the same task or issue with no
  `depends:` order between them, direct or transitive;
- no acceptance criterion, or one not written
  `- ACn | <criterion> | <test file>[::<selector>]` with a project-relative test
  file (it need not exist yet);
- a path in a `## Context` bullet that is outside the project, or neither exists nor
  is declared (itself, or a file under it) in another open subtask's `files:`. Read
  from local markdown links, backticked spans and prose words with a `/` and an
  extension or trailing `/`, plus backticked bare file names with a known
  extension; URLs, globs, placeholders and absolute paths in prose or code are
  skipped.

A finding **fails** while any subtask it names has a spec its phase, task or issue
gate has not sealed (an unreadable seal counts as unsealed), and only **warns**
once sealed, so work in flight is not blocked. The spec budget always warns: over
~10 KB, more than 8 criteria (split the subtask), or a decisions, history,
`Re-plan` or `Round N` heading (only headings are matched; the spec states the current contract; history stays
in the verdict files and git).

`claude-planner` follows the same checklist and never reads `harness/` or
`.claude/codex/`: this is an instruction in its role, not a guard.

## Harness rules

Enforced by the hooks in `settings.json` and by `make check`:

0. **Stack before the plan** (issue #115). While `docs/stack.md` is not
   `STACK_APPROVED` with its seal (`progress/stack.sha256`) matching, the roadmap
   gate refuses to run and `make check` fails once a phase file exists; any
   change to `docs/stack.md` voids the approval (stack gate again). Projects
   whose roadmap or plan (a phase) was approved before the stack step only get a
   WARN, with or without `docs/stack.md`. Dependency drift between `pyproject.toml`
   `[project] dependencies` and `docs/stack.md` is a WARN (`lib/_stack.py`).
   **Plan gates.** No phase is broken down without `progress/roadmap_review.md` =
   `ROADMAP_APPROVED`; phases are broken down one at a time; no subtask starts
   without `progress/phase_review_<NN>.md` = `PHASE_APPROVED` and its `depends`
   done. What Codex approved is **sealed** (`progress/plan_roadmap.sha256`,
   `progress/plan_phase_<NN>.sha256`): editing it, except `status`, fails
   `make check` until the gate approves the change.
1. **No code before the plan gate.** Claude does not write to `src/` without
   `progress/plan_review_<N.M.K>.md` whose `**Verdict:**` line is exactly
   `PLAN_APPROVED`. A review that merely mentions the word does not count.
2. **Micro-tasks.** A write to `src/` (or `include/` for C headers, or the dirs
   in `harness.toml`, see [configuration](configuration.md)) must target
   a file declared in the subtask's `files:` (1-3 files; none for a test-only subtask). Paths are resolved
   (symlinks, `..`, `./`) before matching. Anything else is blocked until the
   plan is updated and re-approved.
3. **The oracle is read-only.** Claude never writes to `tests/acceptance/` or
   to the Codex-owned verdicts and seals in `progress/`.
4. **Claude never commits.** The Bash guard parses the command (git global
   options, wrappers such as `env`/`command`, `bash -c`, `eval`, git aliases);
   it does not match substrings (coverage and limits: "Commits and publication"
   below). See `HARNESS_ALLOW_COMMIT` in
   [configuration](configuration.md) for the escape valve.
5. **No `done` without proof.** `progress/review_<N.M.K>.md` = `APPROVED`, a
   complete `docs/reference/<N.M.K>-<slug>.md` (`doc_gate`) and `make check` green.
6. **No agent attribution in commits.** Codex writes the close message;
   `review_with_codex.sh` commits it only after `make check` is green, and
   refuses a message with attribution or without `[N.M.K]`.

### Two layers of enforcement

| Layer | What | Limits |
|-------|------|--------|
| **Per call** (`PreToolUse`) | `guard_read.sh` (`Read/Grep/Glob`) and `guard_bash.sh` keep the text of `codex/checks/`, and the sessions of Codex that have it, for Codex ([what they cover](configuration.md#claude-cannot-open-the-checks)); `guard_write.sh` covers `Edit/Write/MultiEdit/NotebookEdit`; `guard_bash.sh` blocks shell writes to protected paths (redirections, `tee`, `sed -i`, `cp/mv/rm`, `find -delete`, `git checkout/restore/clean/apply`, `patch`, interpreters writing files; the literal arguments of a plain `python3 harness/<script>.py …` of the installed toolkit are text, not code, except for `_session_launch.py`, which starts the program they name), and treats an operation on a protected state directory as a whole (remove, replace, move, a recursive `cp`/`rsync` writing a tree into it or into an ancestor) like one on its files (issue #162). Two removals pass: `rm`/`git rm` of exactly a declared `files:` path of the in-progress subtask with its plan approved, plus `rmdir` of a directory it left empty (issue #134); and `rm`/`mv`/`git rm` of an obsolete plan spec, one not versioned, sealed nor referenced by the plan (any other destructive operation on `docs/plan/` is blocked). It also refuses delegated execution (a multiplexer or pane manager, an agent CLI: their work runs where no hook sees it) and sealing calls in any form it can read (globs, substitutions, `xargs`/`find -exec`, inline interpreter code, project scripts and copies of a sealer) | The Bash guard is a best-effort parser: an arbitrary program can always write a file, or reach a sealer (a Makefile recipe, obfuscated code), in a way no parser sees. The backstops: the opt-in sandbox, and the changelog's `activate --apply` refuses to run outside a human's terminal. |
| **Outcome** (`make check` → `_guard.py integrity`, also run by the Stop hook) | Every `src/` change vs `HEAD` must be in the declared `files:` of the in_progress subtask, or of the subtask being closed (done in the tree, not yet in `HEAD`, code `APPROVED`); sealed acceptance tests must be byte-identical; sealed plan files must be unchanged | Needs git history (skipped with a warning before the first commit). |

### Commits and publication: what the guard covers and where it stops

The harness makes the single commit of a subtask (the close) and pushes the
branch / opens the PR (`review_with_codex.sh pr`); only the human merges.

| Operation in a Claude Bash call | Decision |
|---|---|
| `git commit`, also behind wrappers and their options (`env`, `command -p`, `exec -a`, `nice -n`, `timeout -k … DURATION`, `stdbuf -o0`, `sudo -u`, `time -p`, `setsid`, `ionice`, `flock FILE CMD` / `flock -c`, `script -c`, `uv run`), `bash -lc` / `sh -c` / `eval`, `xargs git …`, `find -exec git …`, a project shell script run by the call (`bash f.sh`, `./f.sh`, `source f.sh`), and git aliases from the repo config, `-c alias.X=…`, `--config-env`, `GIT_CONFIG_PARAMETERS` / `GIT_CONFIG_COUNT`, or a `git config alias.X …` earlier on the same line | **BLOCK** (escape valve: `HARNESS_ALLOW_COMMIT=1` in the environment Claude Code starts with) |
| An alias whose value the guard cannot know (dynamic value, `include.path`, a config file written earlier on the line) | **BLOCK**, fail closed |
| `git commit-tree`, `update-ref`, `revert`, `cherry-pick`, `pull`, `merge`, `rebase` (not with `--abort`/`--quit`/`--no-commit`) | **WARN** (plan 0.5): allowed, the hook tells Claude and the user |
| `git push` (not `--dry-run`), `gh pr create`, `gh pr merge` | **WARN** (plan 0.5) |
| `git am`, `git apply`, `patch`, the sealers | **BLOCK** (unchanged); also in the `permissions.deny` list of `settings.json` |

`settings.json` allows without a prompt only the harness `make` targets and
`uv run pytest|ruff|mypy`; any other `make …` (`make -f other.mk`) or
`uv run <program>` asks first. The deny list holds only what the guard always
blocks with no valve, so it never removes a legitimate path.

**Manual commits** (issue #61, item 5). A session started with
`HARNESS_ALLOW_COMMIT=1` may commit only a tree the harness has seen green: the
guard compares the green record (`.git/harness-check.ok`, written only by
`harness/run_check.sh --record` after a clean green check of an unchanged tree)
with the fingerprint of the tree at the moment of the call — the same check as the
PR barrier of #55, index flags included. A missing, stale or unverifiable record is
a **WARN** for now (the commit goes ahead) and becomes a **BLOCK** in the WARN→FAIL
calendar. `HARNESS_ALLOW_COMMIT=force` is the human valve: it skips the record check
and appends one line (UTC time, `HEAD`, fingerprint; never the command) to
`.git/harness-commit-force.log`, which Claude's tools cannot write. Limits: the
fingerprint is taken before the command runs, so a `git add` in a *separate* call
before the commit moves the status and makes the record stale (stage and commit in
one call, or re-run the check after staging); an edit made earlier on the same line
(`echo x > f && git commit -a`) is not seen; a `git -C <other>` commit is compared with
the project's own tree.

**Outcome check.** `make check` (`_guard.py integrity`) lists the commits on the
branch past its base (`origin/HEAD`, else `main`) that the close did not make —
a close commit has a subject ending in `[<leaf>]` and is the commit that marks
that leaf `done` in `feature_list.json` — and reports each one as a WARN; a
merge that only brings the base in is not reported. It never changes the exit
code yet (plan 0.5).

**Residual limits** (documented, not covered): any program the guard does not
parse can run git (`python -c "subprocess.run(['git','commit'])"`, a script in
another language, a `make` recipe, a git hook or `core.hooksPath`); a shell
script outside the project; wrappers not listed above; `gh api` calls; a forged
close (a `[<leaf>]` subject on the commit that marks the leaf done) is
indistinguishable from the real one; commits on the base branch itself are
seen only when `origin/<base>` exists. Interpreters and shell-in-shell variants
beyond the listed wrappers belong to I3c.

**Fail-closed side** (a block where git would not commit): a project script is
read whole, so a `git commit` in a branch that never runs (`if false; then …`,
an uncalled function) blocks it, as it already does on the command line; a
non-builtin git subcommand blocks when the config git would read is unknown
(a `cd`/`env -C`/`sudo -D` to an unresolved or wrapped directory, a dynamic
`-c` value, `include.path`, a `source`d file, a git config file written earlier
on the line); a same-line `git config --global alias.X …` counts even if a
local alias of the same name would win.

### Working-tree fingerprint

`_guard.py fingerprint` is the key of the green record: the Stop hook, the PR
barrier, the gates' record reuse and the manual-commit check above compare it with
`.git/harness-check.ok`. It hashes `HEAD`, `git status`, the diff against `HEAD`, the
contents, permissions and link target of untracked (not ignored) files, the toolkit behind the `harness` and
`.claude/settings.json` links, and (issue #61, item 4) a fixed list of files that
drive the check, by content, whether git tracks, ignores or never sees them:
`Makefile`, `GNUmakefile`, `makefile`, `harness.toml`, `feature_list.json`, the whole
`docs/plan/` tree, `pyproject.toml`, `setup.cfg`, `tox.ini`, `pytest.ini`, the root
`conftest.py`, `uv.lock` and `.python-version`. An ignored file outside that list does not count. Anything it cannot
read (a dangling link, an untraversable directory, an unreadable file) gives no
fingerprint, so nothing is green. Files under `.git/` are not part of it (the record
itself, the attempt ledger, the force log, the close message the harness sets aside
as `.git/harness-close-<id>.msg`) unless a listed input is a link into `.git/`.
Limits: every file under `docs/plan/` counts, ignored ones included, so a tool that
writes there during the check (a cache, a coverage file) keeps the record from being
written; inputs are read whole into memory.
The toolkit has no bytecode: `lib/__pycache__` is a plain file that git tracks, so no
Python, however it is started (a hook, a gate, `make`, a person, another version, `-O`),
can read or write a `.pyc` there. Each script of `lib/`, run by its path as the harness
always does (never `python3 -m`), also drops `PYTHONPYCACHEPREFIX` before it imports
another one: that cache would hold code that runs and that no
fingerprint sees. So the harness always runs the sources that the fingerprint hashes, and
an import never changes it. The price is that each run compiles the modules it imports.
Do not delete that file. If it is missing, any `.pyc` counts again, unless it is exactly
what this Python compiles from its source.
When the list changes every existing record stops matching once; the next gate,
close or `pr` (or `harness/run_check.sh --record`) writes a fresh one.

### Reusing a green check

`run_check.sh --record --reuse` does not run `make check` again on a state it was already
green on. There is one mechanism, the green record, in two files that only
`run_check.sh --record` writes and that are read together:

- `.git/harness-check.ok`, the fingerprint above: the tree and the inputs of the check;
- `.git/harness-check.log` (`_green_seal.py`), the fingerprint again, a digest of the raw
  bytes and permissions of every file git lists (it reports them after its line-ending and
  filter conversions), the files behind links included, and of the environment, and the whole output of that run with a hash of it all. The
  environment is every
  variable the check sees (values only as part of the digest), the resolved `make`, `uv`,
  `python3`, `git` and compilers, the interpreter and installed packages of the project's
  virtualenv, and the size and time of the root `.env*` files (never read). Variables that
  only tell Claude's shell, its hooks and the gates apart (`CLAUDE_CODE_*`, `TERM`,
  `SHLVL`…) are left out by a fixed list.

| Step | Takes a saved green run |
|------|-------------------------|
| implementer's Stop hook, `code`, `doc`, `close`, `task-close`, `phase-close` | yes |
| `pr` and the PR after a close | as before: `pr` runs the check only without a matching record |
| `plan`, `stack`, `roadmap`, `releases`, `phase`, `task`, `issue`, `issue-draft` | never: they always run the check |
| counterfactual and third runs, a `HARNESS_CHECK_CMD` override, a direct `make check` | never |

The step says `reused the green record`, and the log it hands to Codex holds the real
output of the run, with its time. One byte of difference (a new `HEAD` included), a
missing or damaged file, hidden index flags, a startup hook in the tree, a repository inside
the tree (a submodule, or an untracked one), a link to a directory outside
the project, a package installed as editable from outside it, a run whose sealed oracles had
no execution evidence, or anything that cannot be read: the check runs. A red run, also a
direct `make check`, deletes both files. `HARNESS_FRESH_CHECK=1` forces
the run.

### Partial checks (tiered suite)

`run_check.sh --subset <N.M | N.M.K | current>` runs the check with only some test files, in
a project whose Makefile declares `TEST_FILES` ([how to turn it on](configuration.md#tiered-suite)).
`_test_select.py` makes the list; any doubt means the full suite.

| Step | Tests |
|------|-------|
| `plan`, implementer's Stop hook, `code`, `doc`, `close` of a task's subtask, with their counterfactual and third runs | those of the task and the touched ones |
| `task`, only while the last `task-close` of that task had a red check | the same |
| any other `task` gate, `phase-close`, the issues lane, the other gates, `pr`, `HARNESS_ALLOW_COMMIT=1` | all of `make test` |
| `task-close` | all of `make test`, then the `integration` and `e2e` ones it leaves out |

A partial green is its own record, `.git/harness-check-partial.log`, bound to the list, the
tree and the environment. Only a partial check of the same list takes it (or a full green);
nothing that needs the full check reads it.

The last row is `run_check.sh --left-out`, after the check and in the same log (from the line
`LEFT-OUT TESTS`): the `test-integration` and `test-e2e` targets whose marker `TEST_SELECT`
deselects, unless `make verify` runs them. It takes the check lock, runs every time (no green
record speaks of these tests, and it neither writes nor drops one) and makes the check of the
gate red if one fails. A target that is missing or does nothing is red too, with the reason. An
approval over a red one is refused, because no later check would run them; in manual mode the
gate only tells the human not to write its receipt.

`.git/harness-gate-runs/task-close-red_<N.M>` holds the commit on which the full check of the
task-close was red. `review_with_codex.sh` writes it, never with a `HARNESS_CHECK_CMD`
override; after a green one it says `green`, and a red PR of the task removes it. A red check
says nothing of the commit, and the file only `no commit`, when its log shows no failed test
nor coverage under the threshold (a lock timeout, a `test` target that refuses to start), when
an invariant is red, or there were changes not committed, ignored or hidden (the notes of
`progress/` apart), or when the reviewer gave no verdict (in manual mode, until the verdict
file is a new one): the task gate stays whole and `make status` asks for the task-close again.
The task gate also ignores a commit that is not in the branch. Claude's tools and Codex's
sandbox cannot write there. Without it a red task-close would have no way out: the subtask that
repairs the regression needs a task gate, and the full suite keeps that red.

### The check of the implementer's hook

The implementer's hook used to run `make verify`. It runs the recorded `make check` only
when `run_check.sh --covers-verify` finds that `check` is the one of `harness.mk`, which
runs the project's whole `verify`, whatever it holds, and then the invariants. In any other
project (its own `check`, no include) the hook still runs `make verify`, and records nothing.

Limits. The saved run says what the check said then: a test that depends on the hour, the
network, a database or another service, or that fails now and then, could give another
result today on the same tree. Neither does it see an ignored file outside the list above
(a makefile that git ignores, local test data), a red `make verify` or `pytest` run by
hand, or a tool other than those named that is replaced in place. In those cases use
`HARNESS_FRESH_CHECK=1`. CI always runs the suite. Every step that writes a tracked or
untracked file moves the tree: the code verdict is such a file, so the first `doc` after an
approval, and the close after the documenter, still run the check.

The attempt ledger of `harness/resume` (`.git/harness-gate-runs/attempts_*.json`) is
written only by the harness steps: `_resume.py begin|end` is a sealer for the Bash
guard (`budget` and the read-only next action stay open), so Claude cannot reset an
attempt budget.

The outcome layer is what makes the rules hold regardless of *how* a file was
written. The close window exists because the documenter marks the subtask
`done` and the harness runs `make check` before the commit; once that commit lands, the
subtask is `done` in `HEAD` and its files are closed again.

Clean code (bounded function size, complexity and arguments) is enforced by
the ruff caps (C90 + PLR09xx) shipped in the canonical `pyproject.toml`
(`skills/py-style/assets/pyproject.toml`), so a violation fails `make verify`
before Codex can approve.

## Language variants

The orchestration core (agents, Codex gates, hooks, plan model, `sync_plan`,
`gate`, `doc_gate`) is language-agnostic. Only the toolchain and the template
set differ:

| Language | Templates | Scaffold | Toolchain behind `make verify` |
|----------|-----------|----------|--------------------------------|
| **Python** (default) | `templates/` | `lib/scaffold_python.sh` | ruff + strict mypy + pytest |
| **C** | `templates-c/` | `lib/scaffold_c.sh` | `gcc/clang -Wall -Wextra -Werror -pedantic` + an `assert.h` test runner; `clang-format`/`cppcheck`/`clang-tidy` when installed |

C projects use `include/<name>/` (public headers) + `src/` (core, adapters,
interfaces). The "type" gate is a strict warning-clean compile; clean code is
enforced by `clang-tidy` when present and always by the Codex review.
Acceptance tests are `tests/acceptance/test_<N.M.K>.c`. `make env-check`
compiles and runs `harness/probes/smoke.c` with the project's strict flags in a
temp dir, without writing to the project.

## On-disk state contract

```
docs/stack.md                      # the stack: each decision and why (claude-planner, versioned)
progress/stack_review.md           # STACK_APPROVED | CHANGES_REQUESTED (Codex)
progress/stack.sha256              # seal of the approved docs/stack.md
docs/plan/PLAN.md                  # vision… + generated index (claude-planner / make plan)
docs/plan/phase-NN-<slug>.md       # one phase: title, goal, tasks (claude-planner)
docs/plan/phase-NN-<slug>/<N.M.K>-<slug>.md  # subtask spec + status (source of truth)
progress/roadmap_review.md         # ROADMAP_APPROVED | CHANGES_REQUESTED (Codex)
progress/plan_roadmap.sha256       # seal of the approved roadmap
progress/phase_review_<NN>.md      # PHASE_APPROVED | CHANGES_REQUESTED (Codex)
progress/plan_phase_<NN>.sha256    # seal of the approved phase breakdown
progress/current.md                # live session, gate checklist, blockers
progress/plan_review_<N.M.K>.md    # PLAN_APPROVED | CHANGES_REQUESTED (Codex)
tests/acceptance/test_<N.M.K>.py   # independent oracle (Codex, read-only for Claude)
progress/acceptance_<N.M.K>.sha256 # seal of the oracle, verified by make check
progress/impl_<N.M.K>.md           # implementer report (Claude)
progress/review_<N.M.K>.md         # APPROVED | CHANGES_REQUESTED (Codex)
docs/reference/<N.M.K>-<slug>.md   # output documentation (Codex), same name as the spec
progress/history.md                # append-only log (Codex, at close)

# issues lane (every <N.M.K> file above also exists for an ISS-<n>.<k> subtask)
docs/plan/issues/ISS-<n>-<slug>.md            # issue header (make issue-start)
docs/plan/issues/ISS-<n>-<slug>/ISS-<n>.<k>-<slug>.md  # issue subtask spec + status
progress/issue_review_ISS-<n>.md   # ISSUE_APPROVED | CHANGES_REQUESTED (Codex)
progress/plan_issue_ISS-<n>.sha256 # seal of the approved issue breakdown
progress/issue_migrations_ISS-<n>.json  # migrates: lists frozen at the issue gate
progress/oracle_migrations/<leaf>.json  # complete record of one oracle migration
progress/task_migrations_<N.M>.json     # task lane: migrates: lists frozen at the task gate
progress/issue_draft.md            # draft of a new issue (leader, make issue-new)
progress/issue_draft_review.md     # DRAFT_APPROVED | CHANGES_REQUESTED (Codex)
progress/issue_draft.sha256        # seal of the approved draft (published byte for byte)
progress/pr_ISS-<n>.md             # issue PR narrative (Codex, at the last close)
$(git rev-parse --git-path harness-claim-ISS-<n>)  # local claim token (per working copy)
```

The plan seals hash `PLAN.md` without its generated index and every spec
without its `- status:` line, so `sha256sum -c` on `plan_roadmap.sha256` or
`plan_phase_<NN>.sha256` reports a mismatch: `make check` is their verifier.
Acceptance seals are plain hashes (`sha256sum -c progress/acceptance_<N.M.K>.sha256`
works).

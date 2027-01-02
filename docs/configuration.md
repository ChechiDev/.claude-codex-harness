# Configuration

Every knob the harness reads: `install.sh` options, environment variables and
the per-role Codex settings. Defaults are least privilege; each opt-out is
explicit.

## `install.sh` options

```bash
~/.claude-codex-harness/install.sh <project-path> [--force] [--lang python|c] [--python <pkg> | --c <name>] [--src-dirs a,b]
```

| Option | Effect |
|--------|--------|
| `--python <pkg>` | Python template set + `lib/scaffold_python.sh`: canonical `pyproject.toml`, `src/<pkg>/__init__.py`, `src/<pkg>/py.typed`, `README.md`, `tests/unit/` (only what is missing). `<pkg>` must be snake_case. |
| `--c <name>` | C template set + `lib/scaffold_c.sh`: `src/`, `include/<name>/`, `tests/unit/`. |
| `--lang python\|c` | Template set only, no scaffold (existing project). Default `python`. |
| `--src-dirs a,b` | Write `harness.toml` with these production-code dirs (see below). Never overwrites an existing one without `--force`. |
| `--force` | Overwrite the copied templates (and scaffold files) that already exist. |

Without `--python`, a Python project needs its own `pyproject.toml` with ruff,
mypy and pytest; if there is none, the final `make check` is skipped.

### Installing into an existing repo

When the project already has git history, or is a subdirectory of another repo
(a monorepo), `install.sh` only adds files:

- no `git init` (a monorepo subdir never gets a nested repo) and no commit;
- the symlinks (`.claude/agents`, `.claude/codex`, `.claude/skills`,
  `.claude/settings.json`, `harness`, relative through the anchor
  `.harness/toolkit`) and the anchor itself are excluded **locally** in
  `.git/info/exclude`; shared `.gitignore` files are not touched for them. Every
  other clone runs `make harness-link`, which creates them and excludes them the
  same way. To share them instead, commit the five links and add
  `.harness/toolkit` to the project's `.gitignore` (they are relative: the same
  on every machine);
- everything else (`CLAUDE.md`, `AGENTS.md`, `Makefile`, `docs/`, `progress/`,
  `harness.toml`) is meant to be committed: you commit the install yourself.

Open Claude Code in the directory you installed into (for a monorepo, the
subdir), so its hooks load.

## Production-code dirs (`harness.toml`)

The guards and `make check` protect production code: writes need the plan gate
and must be declared in the subtask's `files:`. By default that is any path with
a `src/` or `include/` segment. For another layout, declare the dirs, relative
to the project root; the list replaces the default:

```toml
[scope]
src_dirs = ["app", "scripts"]
```

`harness.toml` is human-owned: Claude's guards block any write to it, since
removing a dir would switch its protection off. If the file is unreadable or
`src_dirs` is not a non-empty list, every guarded write is blocked and
`make check` fails until it is fixed. Point the copied `Makefile`'s `type`
target at the same dirs (for example `uv run mypy app scripts`).

## Git conventions (`harness.toml` `[git]`)

Each project can follow its team's branch and commit conventions. The values
live in the project's `harness.toml`, so two projects can use different ones:

```toml
[git]
branch = "feature/{ticket}-{slug}"     # default: "feat/{task}-{slug}"
commit_prefix = "{ticket} "            # default: "" (no prefix)
setup_branch = "chore/project-setup"   # default: "chore/project-setup"
auto_pr = true                         # default: true (open the task PR at its last close)
pr_template = ".github/harness_pr.md"  # default: the harness's lib/pr_template.md
```

| Placeholder | Value | Example |
|-------------|-------|---------|
| `{task}` | the task id | `1.1` |
| `{slug}` | the task title in kebab-case | `tenant-isolation` |
| `{ticket}` | the task's `- ticket:` line in its phase file | `GUAK-042` |

When a pattern uses `{ticket}`, every task carries one:

```markdown
## 1.1 Tenant isolation
- ticket: GUAK-042
- layer: domain
- goal: enforce the organization scope on every query
```

What uses it:

| Who | How |
|-----|-----|
| Leader | creates the task branch from `python3 harness/_harness.py branch <N.M>` instead of writing a name |
| Codex (close) | starts the commit subject with `python3 harness/_harness.py commit-prefix <N.M.K>`: `GUAK-042 feat(tenant): enforce organization scope [1.1.1]` |
| `make check` | fails if a pattern is invalid, a task lacks a required ticket, or the in_progress subtask is not on its task branch |
| Leader, before a subtask | `python3 harness/_guard.py setup-pending` fails while `setup_branch` has changes `main` lacks; squash merges count as merged |

Without a `[git]` section nothing is enforced and the defaults apply, so
projects installed earlier keep working on the branches they already use.

### Task pull request

With `auto_pr` on (the default, also without a `[git]` section), the close of
the last subtask of a task pushes the task branch and opens its PR with `gh`
(details in [usage](usage.md), step 7). `pr_template` points to a Markdown file,
relative to the project root, that replaces the default body. It may use these
placeholders, each as many times as it likes, and leave out any of them:

| Placeholder | Filled by | Content |
|-------------|-----------|---------|
| `{task}`, `{title}` | harness | task id and title |
| `{overview}`, `{approach}`, `{decisions}` | Codex | from `progress/pr_<N.M>.md` |
| `{issues_resolved}`, `{issues_open}`, `{follow_ups}`, `{review_order}` | Codex | from `progress/pr_<N.M>.md` |
| `{subtasks}` | harness | table: subtask, commit, spec, Codex reviews, reference note |
| `{files}` | harness | files added/modified/deleted on the branch, without harness bookkeeping |
| `{branch}` | harness + Codex | head and base, task dependencies, Codex's branch notes |
| `{attention}` | harness + Codex | "For the human": base drift (commits behind `origin/<base>`, `git merge-tree` conflicts; information only, nothing is rebased), changed dependency / migration / CI / auth paths (path heuristic), and Codex's `## For the human` note |

Before pushing, the PR step checks the branch (issue #80): it never pushes the
base, `main` or `master`; it refuses a branch other than the one the task or
issue lives on (for tasks only with a `[git]` section; without one it warns);
and it refuses a branch that contains commits of the local base that
`origin/<base>` does not have. A refusal pushes nothing and exits non-zero.

A missing `pr_template` file fails the PR step with a warning (never the close).

### Issues lane (fixed conventions, not configurable)

Issues follow the same conventions in every project, so these are not part of
`[git]`:

| What | Convention |
|------|------------|
| Branch | `<type>/ISS-<n>-<slug>` from `origin/main`, enforced while an issue subtask is in progress (with or without `[git]`) |
| Type | from the issue's GitHub label only: `bug`→`fix`, `refactor`→`refactor`, `enhancement`→`feat`, `documentation`→`docs`; zero or several known labels → `make issue` refuses |
| Queue labels | `priority:now`, `priority:next`, `priority:backlog`; set only by the harness |
| Claim | assignee + label `status:in-progress` + annotated tag `claim/ISS-<n>` on `origin` |
| Commit | subject ends in `[ISS-<n>.<k>]`, footer `Plan: docs/plan/issues/…`; no `commit_prefix` (no ticket) |
| PR | same template as a task PR (`{task}` is `ISS-<n>`), titled with the issue type, ending with `Closes #<n>` |

The labels are created on first use (`gh label create --force`). `gh` must be
logged in for `make issue`, `make issue-start`, `harness/issue.sh`, the PR step
and the queue block of `make status`; `make check` and the hooks never call it.

## Review round cap (`harness.toml` `[review]`)

```toml
[review]
max_rounds = 3   # default: 3; 0 = no cap
```

After `max_rounds` consecutive `CHANGES_REQUESTED` verdicts of one gate on one id
(stack, roadmap, phase `NN`, issue `ISS-n`, issue draft, or the `plan` / `code` gate of
one subtask), counted from `progress/review_history/`, `review_with_codex.sh`
refuses to launch that review (non-zero exit, nothing written) and `make status`
shows `needs human (N rounds) ...` as its NEXT STEP. The subtask stays `in_progress`. An
approval of that gate resets the count; a red check in code mode never makes a
round, so it never counts. Each gate and id has its own counter.

Only the human sets the cap: there is no environment variable for it, so an agent
cannot lift it. To resume after deciding what to do, raise `max_rounds` (or set it
to `0`) in `harness.toml`. A value that is not an integer `>= 0` fails closed.

## Attempt budget (`harness.toml` `[review]`)

```toml
[review]
max_attempts = 3   # default: 3; 0 = no cap
```

The round cap counts rejections; the attempt budget counts runs that ended with
**no outcome** (issue #46). Every attempt of a step on one id is recorded in
`.git/harness-gate-runs/attempts_<step>_<id>.json` (outside the tree, never
committed). The steps are every Codex gate (in `auto` mode), the close (`doc` and
`close <N.M.K>`) and the PR (`pr <N.M|ISS-n>`). An attempt fails when the check is
red at a code gate, the reviewer or documenter exits non-zero, the verdict is
invalid, the seal or the close commit fails, the push or `gh pr create` fails, or
the run stops before any outcome (killed, interrupted). A final verdict, the close
commit or an open PR ends an attempt well and resets the count. A refusal by a
precondition (the gate's prerequisite not approved, a stale code approval at `doc`,
the round cap) is not an attempt: it launches nothing and names its own cause.

After `max_attempts` failed attempts in a row, `review_with_codex.sh` refuses that
step before it launches anything (no check, no Codex, no commit, no push), and
`make status` shows `needs human (N failed attempts) ...` (NEXT STEP) with the last
reason and the ledger path. Each step and id has its own count (a cap above the 20
entries the ledger keeps still works). The budget check and the start of an
attempt are one locked step, and a ledger that cannot be read or written stops the
step (fail closed). The count started with this ledger: code-gate records from
before it never count.

Only the human sets the budget (no environment variable). To resume after fixing
the cause, raise `max_attempts` (or set it to `0`) in `harness.toml`, or remove the
ledger file named in the message. A value that is not an integer `>= 0` fails
closed. Manual mode records no gate attempt: the human runs Codex there.

The numbered code-gate records next to the ledger (`code.<n>_<id>.json`) are
rotated: only the newest 5 of each subtask stay, plus the record of a run still in
progress. The approved record
(`code.approved_<id>.json`), which the close needs, is never removed.

## Review effort and checklists by risk (`harness.toml` `[review.risk]`, `[review.surfaces]`)

A subtask spec may rate itself, among its `- key: value` lines:

```markdown
# 2.1.3 Login rate limit
- status: pending
- risk: high                 # low | medium | high (optional)
- surfaces: security, data   # optional; or: none
```

The rating sets the Codex reasoning effort and adds review checklists to that
subtask's `plan` and `code` gates (issue #44). The phase, task and issue gates, which
approve the specs before any plan gate, take the strictest rating among their
subtasks (issue #107): their reviewer applies the checklists to those specs, and an
open subtask with an invalid rating stops the gate (done/baseline ones are exempt,
as in `make check`). The built-in table, which
`harness.toml` overrides per field and extends with new surfaces:

```toml
[review.risk.high]
codex_effort = "xhigh"          # low | medium | high | xhigh
checklists = ["high-risk"]      # codex/checklist-<name>.md

[review.surfaces.security]
codex_effort = "xhigh"
checklists = ["security"]
paths = ["src/*/auth/**"]       # optional: these files add the surface by themselves

[review.surfaces.data]
checklists = ["data"]

[review.surfaces.migrations]
codex_effort = "xhigh"
checklists = ["migrations"]
```

`risk.low` and `risk.medium` add nothing by default. A level applies with every
level below it (`high` also gets what `medium` and `low` give), so a higher risk never
reviews lighter than a lower one. A new surface
(`[review.surfaces.payments]`) can reuse any built-in checklist; checklists are
toolkit files (`codex/checklist-high-risk.md`, `-security`, `-data`, `-migrations`),
so an agent cannot rewrite one inside a project.

The policy is conservative, so a low rating never buys a lighter review:

- **Never below the role.** The effort is the highest of `reviewer.md`'s
  `codex_effort` and every rule that applies; `risk: low`, or a rule with a lower
  effort, keeps the role's.
- **Files raise it.** A `files:` entry matching `[sessions] high_risk_paths` makes
  the risk `high`, and one matching a surface's `paths` adds that surface, whatever
  the spec declares. `make check` warns when an open subtask's spec understates what
  its files imply.
- **Sealed with the plan.** The phase, task or issue gate reviews the ratings (an
  understated one is `CHANGES_REQUESTED`) and seals them with the specs: the seal
  gets a `rating:<spec>` line for each rated spec (unrated specs get none, so older
  seals stay valid). The sealed rating is a floor for the subtask's gates. Raising
  it in the plan gate is fine and its re-seal keeps the raise; lowering it fails
  `make check` until the phase/task/issue gate approves it again or the human
  re-seals (`review_with_codex.sh seal …`).
- **Fails closed.** An invalid `risk:`, a malformed or unknown surface, a missing
  checklist file or an invalid table makes `make check` fail and the gate stop
  before Codex runs. Done and baseline subtasks are exempt from that check (their
  specs may predate the fields); a seal written before issue #44 has no `rating:`
  lines and stays valid while its specs are unchanged. Such a seal approved no
  rating, so it gives no floor: the first plan-gate re-seal records the spec's rating
  from then on.

With a rating, the gate prompt gets a `Review policy` paragraph (effort, why, and
the checklist paths); the reviewer adds a `## Checklists` section to its verdict
(one line per item: met, gap, n/a; any gap is `CHANGES_REQUESTED`). A subtask
without a rating, and no matching `paths`, is reviewed exactly as before. The
reviewer is always Codex.

## Codex and PR controls (`harness.toml` `[codex]`, `[pr]`)

```toml
[codex]
mode = "auto"               # auto (default) | manual: print the codex exec command and prompt
sandbox = "workspace-write" # workspace-write (default) | read-only | danger-full-access
network = false             # true: network inside workspace-write

[pr]
auto = true                 # false: the last close keeps the branch local (no push, no PR)
gh = "gh"                   # the GitHub CLI the PR step and the issue cleanup use
```

`[pr] auto = false` and `[git] auto_pr = false` both turn the PR step off. A value
outside these fails closed: the gate exits non-zero before doing anything.

Only the human sets them (issue #90). `review_with_codex.sh` ignores the old
environment overrides `HARNESS_CODEX_MODE`, `HARNESS_CODEX_SANDBOX`,
`HARNESS_CODEX_NETWORK`, `HARNESS_GH` and `HARNESS_AUTO_PR`: each one found
prints a warning naming it and pointing here, and is dropped before any child
script runs. The Bash guard blocks a command that assigns one of them inline next
to a gate (`review_with_codex.sh` or `make`). `harness/issue.sh`, `_issue.py` and
`plan_status.py` (not decision runs) still read `HARNESS_GH`.

## Parallel sessions (`harness.toml` `[sessions]`)

```toml
[sessions]
model = "sonnet"            # a session that executes a task/subtask (default)
effort = "medium"           # low | medium | high | xhigh | max
high_risk_paths = []        # globs, e.g. ["migrations/**", "src/*/auth/**"]
```

`harness/session_launch.sh <id> [--worktree <path>] [--prompt <text>] [--exec | --hook <prog>]`
prints `cd <worktree> && claude --model … --effort … --permission-mode auto "<prompt>"`
for a subtask, a task or an issue (a task or issue uses the files and specs of
all its subtasks), every word shell-quoted. It always passes `--model` and
`--effort`, from `model` / `effort`: **risk never raises them** (a stronger model is
your call). A `high_risk_paths` match, or a spec rated `- risk: high` (declared in the
spec or sealed by its phase/task/issue gate: the sealed rating is a floor, as for the
review gates), is only named on stderr (`sonnet/medium, risk high: <why>`). An invalid
rating or an unknown surface fails closed, as at its gates. The plan, specs and seals
are read in the current checkout, not in `--worktree`. A subtask whose
`feature_list.json` record has no `spec` (or no owning `phase` / issue `id`) is
reported as high risk, with a WARN naming the missing key. In a glob `*` and `?` stay
within one path segment and `**` crosses them; a glob that matches a directory covers
the files under it. An unknown key or invalid value fails closed. `high_risk_model`
and `high_risk_effort` are **obsolete**: still accepted, ignored, with a WARN from the
launcher; remove them when convenient. The launcher never creates the worktree.

## Plan Areas (`harness.toml` `[[areas]]`)

Opt-in. Each Area is a name and the path globs it owns, in order (the order breaks
ties). They label the plan's subtasks in `make status`, group its tasks in
`make status-area`, and fill the Area field of the GitHub Project mirror
(`make project-sync`, below):

```toml
[[areas]]
name = "Input"
paths = ["src/parser/**", "src/validator/**"]

[[areas]]
name = "Core"
paths = ["src/graph/**", "src/models/**"]

[[areas]]
name = "CLI"
paths = ["src/cli/**", "main.py"]
```

A task's Area comes from the `files:` of its subtasks (the plan format does not
change, there is no override in it):

- each distinct file counts once, for the first Area whose `paths` match it;
  files under `tests/` and paths outside the project are ignored;
- the Area with most files wins; a tie goes to the Area listed first;
- no file matches (only tests, only files outside every Area's `paths`, or no
  subtasks yet): `General`.

Globs work as in `[sessions] high_risk_paths`: `*` and `?` stay within one path
segment, `**` crosses them, a glob that names a directory covers the files under it;
only `*`, `?` and `**` are glob syntax. Issues of the issues lane get an Area by the
same rule (in `make status-json`). A subtask's own Area is the same rule applied to
its own `files:` alone.

Without `[[areas]]` nothing changes: no Area in `make status`, `make status-area` is
refused. With them:

- `make status` labels each subtask with its own Area, upper case, after its status
  (`[DONE]  [INPUT]   2.1.5 Map grammar`; `[GENERAL]` when none matches). On a
  terminal each Area has a fixed color from its place in the list (General a
  neutral grey); captured output stays plain (unless `FORCE_COLOR`) and `NO_COLOR`
  always wins, as for every status color.
  The order is still by number, whatever the Area;
- `make status-area` (`plan_status.py --by-area`) groups whole tasks by their Area
  (in the configured order, General last, empty Areas omitted; the Area name upper
  case and colored). Inside each Area, one subtitle per phase that has tasks of that
  Area, with the same text and state as the plain view's phase header, and the tasks
  below it, in number order, each with all its subtasks;
- `make status-json` (`plan_status.py --json`) prints the plan as data (phases,
  tasks with `area`, subtasks with `files`, issues; `area` is `null` without Areas).

**Fails closed.** `[[areas]]` must be an array of tables with exactly `name` and
`paths`: a one-line name of 1-50 characters (no surrounding spaces), unique ignoring
case (and as the upper-case label `make status` prints) and never `General`; a non-empty list of project-relative globs. Anything
else (an empty `areas = []`, an unknown key, `[..]`/`{..}` in a glob, `/abs` or
`..`), a name with a line break, or a `harness.toml` that cannot be read (a
dangling link included) is a config error: `make status-area` and `make status-json` fail
(`plan_status.py --by-area` / `--json` exit 1) with `[FAIL]`; the plain `make status` still prints, without any Area, and names an
`[[areas]]` error (a file that cannot be read prints as before). As
every section, invalid `[[areas]]` make the gates that read `harness.toml` fail
closed too.

## Standards (`harness.toml` `[standards]`)

Opt-in. The coding standards (packs) the project chooses, by name:

```toml
[standards]
packs = ["security"]
```

The packs that exist are the ones in the toolkit's `packs/index.toml`: for each, a
one-line summary, the globs of the files it applies to, the Codex gates that get it, its
size and its former names. Today there is one: `security` (9 KB), how to write code that
handles untrusted input, identity, secrets, files and other systems. The
`py-*` skills are not packs and are not listed here.

**How Claude gets them.** A project that chooses packs has, instead of the single link
`.claude/skills`:

| Path | What it is |
|---|---|
| `.claude/skills/<name>` | One relative link per skill of the toolkit's `skills/` (the `py-*` too) and per chosen pack, e.g. `react -> ../../.harness/toolkit/packs/react` |
| `.claude/rules/harness-packs-<pack>.md` | A short generated notice per pack: Claude Code loads it when it reads a file of the pack's globs, and it asks to load the skill |

- **New project:** write `harness.toml` with the packs before running `install.sh`.
- **After changing `packs`,** or in a new clone or worktree: `make harness-link`, from
  your terminal. It adds what is missing and removes the links and notices of the packs
  you dropped. Without packs the folder stays, with the general skills only.
- **Git:** like the other harness links of the project. If they are versioned, these are
  too, and the command prints the `git add` to commit them with `harness.toml`; if not,
  they stay out of git (`.git/info/exclude`).
- **A project installed with the single link keeps it** until you convert it
  ([below](#from-the-single-link-to-one-link-each)); `make check` and `make harness-link`
  warn that the chosen packs do not reach Claude, with the command.
- **What is yours is not touched:** real folders and links of your own in
  `.claude/skills/`, and rules without the harness's `Generated by` line. One in the place
  of a toolkit skill, a chosen pack or its notice stops `make harness-link` before any
  change: move it away.
- **A skill added to the toolkit later** needs `make harness-link` once (with the single
  link it appeared by itself); `make check` says so.
- Claude cannot write the links nor the notices (hooks and `settings.json`).
- **In a subtask,** the implementer asks `harness/_standards.py for <id>` which standards
  its `files:` get, loads them with the Skill tool before writing (the four `py-*` too, about
  9k tokens, if it has a `.py`) and names them in `progress/impl_<id>.md`.

**Reading their files.** Claude Code opens a file through a link only if the path asked for
and the real one are both allowed. `settings.json` allows the first: `.claude/skills/` of the
project and `~/.claude/skills/`, where Claude Code announces a skill that is in both. The second is this machine's path to the toolkit, so
`install.sh` and `make harness-link` add it to `.claude/settings.local.json`: two `Read(...)`
rules, for `skills/` and `packs/`, shown before they are written and after what the file has.
They only allow reading. The file stays out of git; if git tracks it, or it cannot be
understood, it is left as it is with a `[WARN]` that says the rules. A clone linked before
this gets them with `make harness-link`; until then `make check` warns. Without them the
skills load all the same: only their `assets/` cannot be read. Claude Code ignores the rules
of `settings.json` in a folder you have not trusted.

**How Codex gets them.** The `plan` and `code` gates of a subtask, in auto and in manual
mode, add to the prompt the exact path of each standard its `files:` get; Codex does not
search. The other gates get none.

- A chosen pack goes only to the gates its index entry lists. The four `py-*` go to both with
  any `.py`, about 9k tokens per session. They are the ones the reviewer's role already asks
  for, so the prompt says to read each file once.
- **Size limits:** 12,000 bytes per pack and 30,000 per gate, adding up its packs; the `py-*`
  do not count. Over a limit the gate prints a `[WARN]` with the names of the packs that are
  over, and goes on: Codex gets them all, whole.
- **A chosen name without a pack,** or an invalid `[standards]`, stops both gates before the
  check runs, with the fix. Correct it in `harness.toml`. A `py-*` that the toolkit lacks
  only warns.
- A subtask that gets no standard has the same prompt as before.
- **A code approval holds only for the standards it was given with.** Its record keeps a
  digest of their names and of every file in their folders. If that changes before the close
  (you choose another pack for those files, or the toolkit updates one of them or a `py-*`),
  the close refuses: `the code approval is stale (its standards or checks changed since)`. Run
  the code gate again. A pack the subtask does not use, or that only the `plan` gate gets, never
  matters, nor does the order of `packs`. If the list changes while the check of the code
  gate runs, that gate stops before the review. A file of those standards that cannot be
  read stops it before the check, with its path.

### From the single link to one link each

For a project installed before it chose its packs. **Human-only**, from your own terminal
and best with no subtask in progress:

```bash
~/.claude-codex-harness/install.sh <project> --migrate-skills                  # dry-run: the plan
~/.claude-codex-harness/install.sh <project> --migrate-skills --apply          # write (asks y/N)
~/.claude-codex-harness/install.sh <project> --migrate-skills --undo [--apply] # the single link again
```

- **No skill is lost:** each skill Claude has through the single link (the `py-*` too)
  must be the same file through its own link, checked before anything is replaced.
- **Whole or not at all:** on an error everything is put back.
- **Links versioned in git:** it prints the `git add`; commit it with `harness.toml`. The
  other clones get it with `git pull`.
- **Links out of git:** nothing to commit, but each clone or worktree that already has the
  single link runs it once. New ones only need `make harness-link`.
- **`--undo`** deletes the links and the notices, before or after the commit, and leaves
  `harness.toml` as it is. With several worktrees, the entries of the notices stay in
  `.git/info/exclude`, which they share.
- **It stops, with nothing changed,** if the project chooses no packs or a name the toolkit
  does not have, if a notice of an earlier selection is left, if git tracks only some of
  the harness links, or if they are not
  [portable](usage.md#portable-links-each-clone-each-machine) yet. `--undo` stops if you
  added something of your own to `.claude/skills/`.

`make check` (section 7, `Integrity`) warns about links and notices that are missing, left
over, out of date or lead to another skill. A link that leaves the toolkit's `packs/` and
`skills/`, as written or in reality, is a `[FAIL]` (only a `[WARN]` without `[standards]`).
With a name in `packs` that the toolkit does not have, nothing is taken for left over.

With the section, `make check` prints a `Standards` block:

| In `packs` | `make check` |
|---|---|
| Names in the index | `[OK]` with their list |
| A name the index does not have | `[WARN]` with the available names, and the closest one if it looks like a typo; a renamed pack, with its new name; while the index is empty, only that there are no packs. It never fails the check |
| Not a list of strings, or another key in the section (`pack = …`) | `[FAIL]` |

If the toolkit's own index cannot be read, it is a `[WARN]`. An invalid `[standards]`
does not stop the hooks. Without `[standards]` the output of `make check` does not change.

`python3 harness/_standards.py for <N.M.K>` (or `ISS-<n>.<k>`) prints the standards of a
subtask, one name per line:

- the chosen packs whose globs match one of its `files:`;
- with any `.py` in its `files:`, `py-style`, `py-typing`, `py-pydantic` and `py-pytest`,
  chosen or not and also without `[standards]`.

It prints nothing when none applies. If a chosen name has no pack, or `[standards]`, the
index or the plan is wrong, it prints no list: `[FAIL]` with the reason and exit 1. A pack
with the name of a skill of `skills/` makes the index wrong: the skill wins.
`python3 harness/_standards.py gate <plan|code> <id>` is the one the gates use: the paths
that gate gets, with the size warnings.

## Checks (`harness.toml` `[checks]`)

What Codex has to check in this project, by name:

```toml
[checks]
# use = ["<name>"]           # on top of the base ones; today all are base
off = ["lint"]               # a base one this project does without

[checks.not_applicable]
"stability.timeouts" = "waits for nothing outside the process"   # point = reason
```

They are the ones in the toolkit's `codex/checks/index.toml`, whose header explains the format.
Each has named points, and each point says for what kind of project it is. Today there are 14,
all of them base:

| Text | Checks and their points |
|---|---|
| `tests-base` | `unit` (`behaviour`, `edges`), `functional` (`entry`), `component` (`states`, `interaction`), `integration` (`boundary`), `acceptance` (`criteria`), `regression` (`bug`, `contract`), `smoke` (`start`), `coverage` (`branches`) |
| `static` | `static-analysis` (`types`, `flow`), `lint` (`suppressions`, `conventions`) |
| `security` | `penetration` (`injection`, `access`, `destinations`, `decoding`, `exposure`), `threat-model` (`entries`, `abuse`), `config` (`secrets`, `defaults`, `validation`) |
| `stability` | `stability` (`errors`, `timeouts`, `retries`, `concurrency`, `resources`, `partial`, `exit`, `interruption`) |

`component` is only for files that can hold an interface (`.tsx`, `.vue`, `.html`, `.ts`,
`.js`…), and says itself that it does not apply to code without one; the rest, for any subtask.
**In a project that was already running** they only look at what the subtask adds or changes:
old faults are not findings, and what the project does not have (a runner of screen tests, a
coverage threshold) is not asked for. All of it is for Codex to read, no tool is run. In each
`plan` and `code` gate of a subtask they add about 4,500 tokens to what Codex reads.

- **The base checks always apply,** without listing them and without the section.
- **Only you take one away.** Claude cannot write `harness.toml`. `off` removes a whole base
  check; `[checks.not_applicable]` only one point of a check, and needs the reason. A point
  nobody decided on applies.
- The quotes of `"<check>.<point>"` are needed: without them TOML reads another table.

With the section, `make check` prints a `Checks` block:

| In `[checks]` | `make check` |
|---|---|
| Names in the index | `[OK]` with the base and the chosen ones, then what is off and what does not apply, with its reason |
| A check or a point the index does not have | `[WARN]` with the available names, and the closest one if it looks like a typo; a renamed check, with its new name. It never fails the check |
| In `off`, a check that is not a base one | `[WARN]`: it is not in use, there is nothing to take away |
| A wrong type, another key, an empty reason, or the same check in `use` and in `off` | `[FAIL]` |

If the toolkit's own index cannot be read, it is a `[WARN]`. An invalid `[checks]` does not
stop the hooks. Without `[checks]` the output of `make check` does not change.

`python3 harness/_checks.py for <N.M.K>` (or `ISS-<n>.<k>`) prints the checks of a subtask,
one per line: the base ones, then the chosen ones, each followed by its points that apply
(`stability`, `stability.errors`…). The globs of each check are compared with the `files:` of
the subtask; a check for `**` applies to every subtask, also to one without `files:`. One that
only runs at `releases` is of no subtask. The `files:` are those of `feature_list.json`: after
changing the plan, run `make plan` first. If the subtask or a name is unknown, or the section,
the index or `feature_list.json` cannot be read, it prints no list: `[FAIL]` with the reason
and exit 1.

### A proposal for your project

Instead of choosing by hand, ask Codex what fits. Two steps, the second only yours:

```bash
make checks-propose   # Codex reads the project and leaves a proposal; harness.toml does not change
make checks-apply     # in your own terminal: shows each change, asks, and writes harness.toml
```

**`checks-propose`** runs Codex in a read-only sandbox, whatever `[codex] sandbox` says, with the
names, summaries and points of the two indexes (checks and packs), `docs/stack.md` and the
dependency manifests it finds. It prints a reason for each yes and each no, and the points that do
not apply here:

```
Based on: docs/stack.md; pyproject.toml; the files of the project

Base checks (they always apply):
  yes stability: reading the file can fail
        does not apply: stability.timeouts: the command makes no network calls
Checks to choose:
  no  contract: it has no API
```

- **Without `docs/stack.md`** it works from the manifests and the files, and the proposal says so.
  It also says when `docs/stack.md` is not approved.
- A check that only runs at releases is offered only if there is a `docs/releases.md`.
- **The proposal** is a TOML file outside your commits (`.git/harness-checks/proposal.toml`, one per
  project in a monorepo; the command prints the path). You can edit it before applying it.
- If Codex fails or its answer breaks a rule, there is no new proposal and the earlier one stays.
- With `[codex] mode = "manual"` it prints the command and the prompt. Save the answer of Codex and
  bring it with `python3 harness/_checks_propose.py import <file>`.
- Claude can run `make checks-propose`, exactly like that. With the
  [sandbox](design/I3c-sandbox.md) on, run it yourself: it has no exception there.

**`checks-apply`** writes `[checks]` and `[standards]`, and the rest of the file stays as it was:

| | What it does |
|---|---|
| A check or a pack that the proposal uses | Adds it |
| A point that does not apply | Adds it with its reason. If you had given one, yours stays |
| A point you had left out and the proposal says does apply | Takes it out of `[checks.not_applicable]`, and shows it |
| A check or a pack you chose and the proposal does not | It stays, and says so |
| `off` | Never touched. Only you take a base check away, by hand |
| A base check left without any point | `[WARN]`: nothing of it will be checked |

- **The proposal is not trusted.** It is checked again when it is applied: an unknown name or
  point, a base check taken away, or a point of "any project" left out, and nothing is written.
  If the toolkit has a check that the proposal does not mention, run `make checks-propose` again.
- **Claude can neither apply it nor write it:** the hooks refuse it, and the command does not run
  in an agent session nor without a terminal.
- If the section has comments of yours, or is written inline, it changes nothing and prints what to
  write.
- After new packs, follow the command it prints (`make harness-link`, or `--migrate-skills` in a
  project with the single link). Then commit `harness.toml`.

### The short list of a plan

Only Codex reads the text of a check. What Claude knows of them is a short list that Codex
writes when it approves the plan of a subtask, in `progress/plan_review_<id>.md`:

```markdown
## Will be checked
- stability.errors: an unknown product raises CartError, not KeyError
- stability.timeouts: the price request gives up after its limit
- regression.contract: the reply of GET /cart keeps its fields
```

| Gate | What its prompt says of the checks |
|---|---|
| `plan` | The path of each check of the subtask, whatever its `gates`, the names of its points and the request of the list. What you marked as not applicable goes with its reason, and is not listed |
| `task`, `issue` | Only names and summaries, of the checks of any of its subtasks: the specs have to bring the criteria they will need |
| `code` | The path of each check whose `gates` have `code`, with its points and what you marked as not applicable; and the approved list. See [below](#the-checks-in-the-code-gate) |
| The rest | Nothing |

**Without a right list the approval is not valid.** The section has to be there once, with 3
to 6 lines and nothing else, and each line starts with a point of this subtask, or with the
check if it has no points; a name can be repeated. The harness
turns an approval without it into a `CHANGES_REQUESTED` that says what is wrong and keeps what
Codex wrote: the gate in auto mode, `_verdict.py receipt plan` in manual mode, where `seal`
refuses it too. Until the plan gate runs again and approves, Claude cannot write the code. The
spec does not have to change. In a re-plan the sealed tests are put back as they were, and what
Codex made of them is kept in `.git/harness-replan/<id>/refused/` until the next approval. A
rejection needs no list, and checks that cannot be known change no verdict: nothing is accepted
until they are fixed.

- **If no check applies, nothing changes:** same prompts, and no list is asked for.
- **A wrong name in `[checks]` stops these four gates** before the suite, with its fix.
- **A text over 6,000 bytes,** or texts that with the packs of the gate add up to more than
  30,000, are a `[WARN]`; Codex gets them whole.
- **The list follows the checks.** A subtask in progress whose approval has no list, or names
  a point that is not there any more, has to repeat its plan gate before more code is written:
  when its project gets its first checks, or when you change `[checks]` in the middle of it.
  One that is done or `baseline` needs no list.
- `docs/plan/` and `feature_list.json` have to say the same of the subtask: after changing a
  spec, run `make plan`.

`python3 harness/_checks.py gate <plan|code|task|issue> <id>` prints what the prompt gets.

### The checks in the code gate

Claude answers the list in its report, `progress/impl_<id>.md`, one line per line of the list
(the `implement` skill asks for it):

```markdown
## Will be checked
- stability.errors: find() turns KeyError into CartError (src/shop/cart.py:31; test_unknown_product)
```

Codex reads the texts of the checks for code review and compares each line of the list with the
code. It requests changes when the code does not meet a line, when a line has no answer or an
untrue one, and when it finds a serious failure that was not in the list. That last finding
starts with `[not announced]` and the name of the point. Many of them mean that the lists of
the plan gate have to get better: `grep -rF '[not announced]' progress/review_history/`.

- **Without an approved list the code gate does not start:** it stops before the suite and asks
  for the plan gate. A finished subtask is the exception: its plan gate never runs again, so
  Codex reviews it without a list.
- **A code approval holds only for the checks and the list it was given with.** If you change
  `[checks]` (or the reason of a point), or the plan is approved again with another list,
  before the close, the close refuses and the code gate has to run again. A check that is not
  for the code review does not matter while the list stays right.
- If they change while the check of the code gate runs, that gate stops before the review.
- **Claude does not see the session of Codex.** Codex prints its prompt and the files it reads.
  When the prompt of a `plan` or `code` gate has paths of checks, the gate writes that session
  to a temporary file and prints only where it is: follow it with `tail -f` if you want to. In
  manual mode the gate has to print the prompt, paths included, for you to launch it.

### Claude cannot open the checks

In an installed project the hooks refuse any call of Claude, or of a subagent, that reaches
`codex/checks/`. Nothing has to be run for it: it comes with the toolkit. Codex and the scripts
of the harness read the folder as before, and so can a session opened in the toolkit itself,
where Claude reviews what Codex writes.

| Refused | Still allowed |
|---|---|
| `Read` of a file in it, through a link (`.claude/codex`, `.harness/toolkit`, `harness/..`) or by its real path | The rest of the toolkit: `harness/`, the skills, `.claude/codex/reviewer.md` |
| `Grep` and `Glob` in it or in a folder above it: the whole toolkit, `.claude/codex`, your home | `Grep` and `Glob` in the project: they do not follow its links |
| A Bash line that names it, or gets there with `cd`, a variable, a glob or a nested shell | Lines that do not go near the toolkit |
| A search or copy of all that is below such a folder, also through links: `grep -R x .`, `zip -r x.zip .` | `grep -r x .` |
| What prints the content of the toolkit's git history: `show`, `diff`, `log -p`, `grep` | `status`, `log --oneline`, `pull` |
| The sessions of Codex, which have what it read: the file where a gate leaves one (`harness-codex-…` in the temporary folder), and `sessions/`, `archived_sessions/` and the `*.sqlite*` databases of `~/.codex` and of `$CODEX_HOME` | The rest of `~/.codex`: `config.toml`, `skills/` |
| A search or copy of all `~/.codex`, or of a folder above it, such as your home | `ls ~/.codex`, `grep -r x ~/.codex/skills` |

A Bash line that only mentions `codex/checks` as text is refused too, and so is code given on
the line (`python3 -c`) with `codex` and `checks` as whole strings or as parts of a path, even
of two different paths. The same goes for `.codex/sessions`.

If `$CODEX_HOME` is inside the project, a search of the whole project reaches the sessions and is
refused: search `src/` or another folder. To look at a session of Codex, use a
shell of yours ([how](usage.md#checking-that-codex-really-ran)).

**What stays open.** The hooks look at the call, not at what a program does once it runs:

- a test or a `make` recipe; a script of the project that builds the path in pieces or searches
  a folder above, or code on the line that searches all your home; a list of paths kept in a file; a line that hides the path on purpose (base64);
- a `$CODEX_HOME` that Claude Code does not have: the hooks know the one in the environment of Claude Code;
- the files that you mention with `@` in a message: Claude Code adds them without any hook;
- tools of other MCP servers that read files, and the web page of the toolkit's repository;
- copies under another name, if they were made outside Claude.

There is no `Read(...)` rule in `permissions.deny`: Claude Code may also apply those to its
[sandbox](design/I3c-sandbox.md), and there the scripts of the harness could not read the folder.

## GitHub Project mirror (`harness.toml` `[project]`)

Opt-in. `make project-sync` mirrors the plan into a GitHub Project (Projects v2):
one way (plan in git → Project; it never reads the Project to change the plan),
deterministic, no model and 0 tokens.

```toml
[project]
owner = "acme"     # the Project's owner: a user or organization login
number = 7         # github.com/users/acme/projects/7 (or orgs/acme/projects/7)
timeout = 30       # seconds per gh call (1-600, default 30)
```

The `gh` it runs is `[pr] gh`; it needs the `project` scope (`gh auth refresh -s
project`). Without `[project]`, `make project-sync` says so and exits 0.

`make project-init` writes this section for you (run it in your terminal; it asks
the owner and title, Enter takes the gh login and the repo name): it creates the
Project, sets its `Status` options (with colors) and appends `[project]` (`owner`,
`number`) at the end of `harness.toml`, atomically, leaving the rest byte for byte
(the file is created if missing). With `[project]` already there it creates nothing.
Flags (`PROJECT_INIT_FLAGS`): `--yes` (no questions), `--owner`, `--title`,
`--number N` (configure an existing Project instead of creating one: the resume
after a failure half way), `--timeout`, `-v`. Steps in
[usage](usage.md#12-github-project-mirror-make-project-sync).

**Items** are the plan's phases, tasks and subtasks: one draft item each, with
*Level* `Phase`, `Task` or `Subtask` (no real issues nor sub-issues). A task keeps its
`- [x]`/`- [ ]` checklist of subtasks in its body and the `Subtasks` field (`3/5`).
Issues of the issues lane (and their `ISS-<n>.<k>` subtasks) are not mirrored (they
already are GitHub issues).

**The card's text** (tasks and subtasks; a phase keeps its checklist). Written by the
sync from the repository, 0 tokens:

| Part | From |
|---|---|
| What it does | `- plain:` in the spec (a task: in its section of the phase file); without it, the first paragraph of `## Description` (a task: its `goal:`) |
| Done when | `- done_when:`; without it, the acceptance criteria (subtasks) |
| How to try it | `- try_it:`; without it, the paths of the acceptance tests. Python projects: also the exact command (below) |
| Files | `files:` (a task: every subtask's), each with its link |
| Depends on, Unblocks | `depends:`, both ways (a task: through its subtasks) |
| How it went | `progress/review_history/`: how often Codex asked for changes, and the first reason of each of the last 5 (one sentence, from the verdict's `## Summary`) |
| Links | the close commit (`[N.M.K]`), the PR, `docs/reference/<spec name>.md` |
| Layer, Risk | the plan's `layer:`; the rating its gates use (a task: the highest) |
| Changelog | a task: its fragment, or its lines once in `CHANGELOG.md`; a subtask: its declaration. Only with the changelog activated |

In a Python project (a `pyproject.toml`, not the C templates) every task and subtask
card also gives the exact command to try it, in a block to copy: `uv run pytest` with its
acceptance tests (a task: every subtask's), each once, quoted for the shell. It goes under
the `- try_it:` steps, or replaces the list of files. The command is never shortened: when
the test names are too long (over 1000 characters) or cannot be written in a command, it
runs their whole files and says so in one sentence; when not even the files can be given,
the card is as in other projects. Other projects are unchanged.

claude-planner writes the three plain fields (one line each) when it plans new work in a
project with `[project]`. They are optional, no check requires them, and a spec sealed
without them is never edited for it. The `docs/plan/PLAN.md` of a new project documents
them (*Plain words for the GitHub Project*); one installed before keeps its own.
Links point to the web address of `origin` (no
credential in it is ever copied; a local path or an ssh host alias gives no links),
pinned to the close commit, and only when this clone knows that `origin` has it: until
the task's branch is pushed a closed subtask shows plain paths. A file of an open
subtask links to the base branch when it already exists there. A *Planned* card from an
earlier release gets its text from any clone's sync, unless somebody edited it; a started one from its owner's; a
*Closed* one is not rewritten by another clone only because its *Unblocks* or
*Changelog* line would differ, nor by one that does not hold all of the base's work.

**Order.** The Project lists each phase, then its tasks, and under each task its
subtasks, in the plan's order (`01`, `1.1`, `1.1.1`, `1.1.2`, `1.2`, `1.2.1`…): the
order a view without a sort shows (a view sorted or grouped by hand keeps its own).
The sync moves the fewest cards it can (`updateProjectV2ItemPosition`, one GraphQL
call each): the longest run of cards already in order stays where it is, every other
card goes right after the one before it in the plan; a list in order costs no write,
and items that are not the mirror's (and *Superseded* or ambiguous cards) keep their
place. New drafts are placed after the run reads the Project's order again (GitHub
does not say where a new draft lands). Only a run whose plan is the base's (the same
phases, tasks and subtasks with the same titles, in the same order: statuses aside)
and whose base is origin's tip right now (`git ls-remote`; without an `origin`, the
local base), or one person's outside git, moves cards: a branch with a re-plan, or a
clone that has not fetched the latest merge, leaves the order alone, so two plans
never move cards back and forth. `--dry-run` lists the moves (new drafts included).

**A Project mirrored before subtasks were rows.** Its *Level* field has only
`Phase` and `Task`. The sync never rewrites a field's options (GitHub's API replaces
them whole: an option sent without its id is recreated, and every item loses that
value): it keeps phases and
tasks in sync, creates no subtask row, and warns on every run
(`[WARN] project-sync: field "Level" lacks the option Subtask: …`). Add the option by
hand, once, in the web:

1. Open the Project (`https://github.com/users/<owner>/projects/<number>`, or
   `orgs/<owner>/…` for an organization).
2. `⋯` (top right) > *Settings*.
3. Under *Custom fields*, pick *Level*.
4. *Add option*, type `Subtask` (exactly), and *Save options*. Leave `Phase` and
   `Task` as they are (the sync finds its options by name).
5. `make project-sync`: the subtask rows are created and placed under their tasks.

A new Project (no *Level* field yet) gets `Phase`, `Task` and `Subtask` from the
first run.

**Fields**, created when missing (never removed; the views are yours, set by hand in
the web):

| Field | Type | Value |
|---|---|---|
| Title | (item) | `1.2 <task title>` / `1.2.3 <subtask title>` / `Phase 01 — <title>` |
| Status | single select | Planned, In progress, In review, Done, Closed, Superseded |
| Level | single select | Phase, Task, Subtask |
| Phase | text | the phase id |
| Subtasks | text | complete/total (phases and tasks; empty on a subtask) |
| Gate | text | the last gate round in `progress/review_history/` (`code 1.2.3: APPROVED`) |
| PR | text | `#12`: the task branch's latest PR in this repo (`gh pr list`; forks ignored), or the merge commit's; a subtask shows its task's |
| Started | date | a task: the first commit of its branch or its first close commit (git), or its earliest subtask's date if that is earlier; a subtask: its first gate round (`progress/review_history/<id>.md`) or its first commit (`[N.M.K]`), the earlier one (under an id a re-plan reused, only what came after the other unit's last commit); empty while it is *Planned*, and until one of the two exists; a shallow clone never clears it nor moves it forward |
| Finished | date | merge commit of the branch on the base, else the task-close / phase-close commit (git); a subtask: its latest close commit (`[N.M.K]`) in this checkout's history, else on any branch (an id a re-plan reused keeps the new one's) |
| Rounds | number | review rounds recorded in `progress/review_history/` |
| Plan ID | text | `01`, `1.2`, `1.2.3` |
| Area | single select | the `[[areas]]` names + `General` (a task: its subtasks' files; a subtask: its own `files:`, as `make status` shows it); only with `[[areas]]` (a Project mirrored when it was `Unassigned`: rename that option to `General` in the field's settings; the sync stops and names it until then) |
| Release | text | the release of the item's phase in `docs/releases.md`; only with an approved, sealed release plan (`applies: yes`) |
| Changelog | single select | `yes` / `no` on a task (empty on phases and subtasks): its fragment `changelog.d/<N.M>.md` exists (or is already consolidated into `CHANGELOG.md`); only in a project with the changelog activated |
| Assignees | (GitHub's own) | on tasks and subtasks: the author of the task's PR; with no PR yet and the task (or the subtask) *In progress* or *In review* on the run's own branch, the login gh runs as (see below) |

**Status.** A task: *Planned* (no subtask started) · *In progress* · *In review*
(every subtask complete; its task-close gate pending or its PR open) · *Done*
(closed, not merged yet) · *Closed* (closed and merged, or no branch left to merge).
A phase: the same with its phase-close gate; *Closed* once every task is Closed.
A subtask: *Planned* (pending, blocked, or an unapproved baseline) · *In progress* ·
*Done* (complete: done, or an approved baseline) · *Closed* once its task is.
*Superseded*: an item the plan no longer has (that of a task or subtask that was only
planned is deleted instead).

**Assignees.** GitHub's built-in field, on the drafts of tasks and subtasks (phases
and items that are not drafts are never touched; a subtask follows its task's rule,
with its own status). A task gets the author of its latest
PR in this repository (`gh pr list --json=…,author`); with no PR yet and the task *In
progress* or *In review* on the branch the run is on (its own task), the login gh runs
as (the GraphQL `viewer`: on each machine, whoever runs the sync or the gate). *Planned* or finished without a PR, a PR by a bot
or with an unreadable author, or a PR list gh could not read: nobody. It is written
only on a draft with no assignee: one already there (set by hand, or by an earlier
run) is never changed nor removed, and a draft created by the run gets it in the same
run. No login is written in the code or in `harness.toml`. Each assignment is two
`gh api graphql` calls with the values as `-f` variables: one reads the user's node id
(`user(login:)`) and the draft again (`node(id:)`: an assignee set since the Project
was read stays; GitHub has no assign-if-empty, so only an edit in that very instant
can be lost), then `updateProjectV2DraftIssue(assigneeIds:)`, whose answer is checked.
A failure (no such user, no access to the Project, gh) is a WARN naming the task and
the login, and the sync goes on (the next run tries again); a used-up `--budget`
stops the run as usual.

**Identity (from the Project).** Each card is recognized from the Project itself:
the hidden marker at the end of its body (`<!-- project-sync: Task 1.2
branch=feat/1.2-graph -->`; a subtask's carries its task's branch and its task's card,
`<!-- project-sync: Subtask 1.2.1 branch=feat/1.2-graph parent=PVTI_… -->`; a phase's
has no branch), or, when the body cannot be read
(a draft turned into an issue), its *Level* and *Plan ID* fields. An item with
neither is not the mirror's and is never touched. A plan unit pairs with a card by
1) the task's PR, 2) its title at the same level, 3) the task's branch (a task renamed
on a stable `feat/{ticket}` branch), 4) for a card whose title the Project does not
show, its Plan ID (the PR and the branch pair tasks only: a task's subtasks share
them). Each key is tried over the whole plan at once, closest first (a live card
before a *Superseded* one, then, for a subtask, a card of the branch its task's card
carries, then the same Plan ID). Phases and tasks pair first; then a subtask pairs
only with a card under its own task's card (the `parent=` of its marker: the card's
item id, which no renumbering, rename or cut-short run changes), and a subtask of a
task that gets a new card takes no card at all: two tasks' subtasks often share a
title (`Tests`), and a renumbering can hand one task's subtask id to another task.
A subtask moved to another task is new work there (a new card; the old one is deleted or
turns *Superseded* by the usual rule). A subtask whose task is ambiguous (the WARN above) is left
alone too, and so are the cards under that task's candidate cards (none is paired,
created nor superseded until you fix the extra task card). A subtask card whose marker
is gone (a draft turned into an issue: only its *Level* and *Plan ID* remain) is never
touched (`[WARN] project-sync: item … is a subtask card without its marker`), and the
subtask it could be gets no second card meanwhile: delete it, or make it a draft
again. Markers that disagree only on `parent=` are a card with several identities, as
above (wherever the pasted marker is, the cards under it are held). A subtask is never
created without its task's card: when the task's card is someone's *Superseded* one
(this run cannot revive it), its subtasks wait for the plans to meet (none is created,
rewritten, filled nor moved). A task named by a card with several markers is
ambiguous even when a clean card would take it. A Plan ID alone with
another title never pairs, and a card whose title is another unit's exact title goes
to that unit only. A unit with two equally close cards, a card two units claim
equally, or a card whose body carries several different markers (pasted by hand: its
own WARN too): `[WARN] project-sync: Task 1.2 matches several cards (…)`, those units
and cards are left alone (never a failure), and you delete or fix the extra card. A
branch template without `{slug}` nor `{ticket}` (`feat/{task}`) reuses branch names
when tasks are renumbered: a PR found by such a branch can belong to the task that
had the number before.

**Teams: who updates what.** Several clones (each person on their own task branch)
sync into the same Project; the rule is "owner by branch, forward only":

| Card | A sync on branch `B` |
|------|----------------------|
| the task whose `[git] branch` is `B` | rewrites it (title, body, every field); if the card carries another branch (a renumbering), only when `B` holds that branch's work |
| a task *Closed* in this checkout whose close record (`progress/task_close_<N.M>.md`, unchanged since its last commit, that commit in the base's history) | rewrites it |
| any other task | creates it if missing; otherwise fills only its empty fields (and, once finished here, moves *Started* back when its first work was earlier: never forward; until then a subtask whose date would come before its task's waits for its owner) |
| a phase | rewrites it only if it sees it further along (Status, then done subtasks; *Closed* too); else fills its empty fields: it never goes back |
| a subtask | as its task: rewritten by its task's branch (or once its task is *Closed* with its close in the base); else only its empty fields |
| a *Superseded* card | left as it is (only its owner's plan revives a task's) |

A task worked on a branch with another name (not its `[git] branch`) is nobody's
own: its card waits for the merge. A detached HEAD owns no task. Outside a git
repository (one person, no branches) every unit is the run's own. The runner
(`Assignees`) is given only to tasks of its own branch. Two clones syncing at the same
instant can still race (GitHub has no lock): a card created by both is then a WARN
until you delete one; a field filled from an older view in that instant is set right
by the owner's next sync. A rewrite writes *Subtasks* and then *Status* last, so a run
cut short is finished by the next one.

**Dropped tasks and subtasks are deleted.** The card of a planned task or subtask that no
plan unit takes leaves the Project (`gh project item-delete`). Phases never do. A task goes
after its subtasks, and only when none of their cards is left: one that somebody started,
touched, or that is in doubt keeps the task's card too (*Superseded*). A deletion
cannot be undone, so all of this must hold; short of it the card follows the *Superseded*
rule below, and a later sync looks again (a git command that fails is never a proof):

- **nobody worked on it or touched it**: Status empty or *Planned* (or *Superseded* by
  this same clone while it was so); no Gate, Rounds, PR, Started nor Finished (a task whose
  breakdown a gate already reviewed has a Gate: it stays), on a task no subtask done nor
  changelog fragment; still a
  draft (one turned into an issue may have comments), not archived; no assignee; no value
  in a field the mirror does not write there; title, text and field values
  exactly as this clone's sync last left them
  (their fingerprint is in the map). It is read again right before: any change since, and
  it stays. Once a sync of this clone sees it started (on the card or in the plan here), the
  map says so for good: it stays even if the card goes back to *Planned*.
- **the approved plan dropped it**: roadmap, phase and task seals present and matching
  `docs/plan/` as it is on disk (a half-written, unapproved or emptied plan deletes
  nothing; nor does a phase left without tasks, nor any plan while a plan gate is open), and the base's plan has no unit of that level and title, under any number (while it
  does, the other clones would create it again: it waits for the merge).
- **this checkout is up to date**: the base is `origin`'s tip and, on the task's own
  branch, `origin` has nothing of that branch missing here (`git ls-remote`; no answer: no
  deletion).
- **git shows the drop**: on the task's own branch, this checkout's history had the
  subtask, or no commit anywhere did (planned and dropped before the first close). From any
  other branch, the base's history had it, and its task is *Closed*, or not started and
  with no work on its branch. A task: always this second way (its own branch, if it exists,
  means that somebody began it). Either way the task's branch is not on `origin`, or its
  plan there no longer has the unit (push the re-plan first).
- **git and `progress/` show no work on it**, whatever the card says (a sync may have
  failed): no plan of any branch, nor of a deleted one this clone still has, where it (a
  task: any of its subtasks) was started; no commit (`[N.M.K]`) and no gate round of its own.
- this clone had the card in its map. Outside a git repository, or in a shallow clone,
  nothing is deleted. A card an earlier release left *Superseded* has no fingerprint: the
  sync keeps it; `make project-clean` (below) lists those.

A refusal by GitHub is a WARN. So that no clone brings it back, a missing subtask card
under a task that has its card (or a missing task card, once the Project mirrors the plan) is
not created by a run whose plan may be behind: `origin`
has newer work of its branch (its own task) or of the base, or does not answer, or the
base or the task's branch once had that unit and no longer does, or that branch had a PR
and is gone, or the clone is shallow and the base's plan does not list the unit
(`[SKIP] project-sync: 1.2.3 has no card and gets none from here…`). A unit that the base,
at `origin`'s tip, still lists gets its card from any clone, and so does a merged one. A
clone with no base to compare with (`--single-branch`, no `origin/HEAD`) cannot tell, and
may create it again.

**Old *Superseded* cards: `make project-clean`.** By hand, never from a gate. It reads the
Project, git and the plan, and lists every *Superseded* card in two groups, writing
nothing:

- *Would be deleted*: in this clone's map with the same branch (run it from the clone that
  mirrored the card), a draft, not assigned nor archived; no Gate, Rounds, PR, Started nor
  Finished, no subtask done, no value in a field the mirror does not write; its title and
  text exactly as the mirror wrote them (this clone's fingerprint or, only without one, the text
  of the releases before 2026-12-28 for a plan that is in git); no unit of its level and
  title in the plan here (approved and sealed), in the base's (`origin`'s tip) nor in its
  branch's; no plan of any branch where it was started, no commit nor gate round of its
  own (under a number another unit has now, a round from before git had that unit counts as
  the card's); without a fingerprint, *Subtasks*, and *Area* and *Release* if it has them,
  as the plan gives them; a task: also no branch, no PR and no subtask card that stays.
- *Kept*: any other, each with every reason. Phases always stay. A shallow clone,
  an unreadable history, a base behind `origin` or a folder outside git keep them all; any
  other git or GitHub query that fails keeps the cards it was about.

`no fingerprint` marks a card this clone has no record of: nothing shows that anybody
edited it, but your review of the list stands in for that proof. The list ends with the
command to delete exactly those cards, `make project-clean
PROJECT_CLEAN_FLAGS="--delete=<code>"`. The code is a digest of all the *Superseded* cards
(the kept ones too), of what the list says of each, of the plan here and of the base's
commit: when anything changed since, it
fails and deletes nothing. Each card is read again right before its deletion (subtasks
first); one that changed in that instant, or a refusal by GitHub, stops the run and says
how many were deleted. There is no way to delete one of the kept cards from here: do it in
the web. Other flags: `--timeout N`, `-v`.

**Re-plans.** Any other card no plan unit takes becomes *Superseded* (the unit,
if any, gets a new card) only when this clone had it in its map and either it is the
run's own task (the branch in the card's marker is the run's), or the base's plan
(`git show <base>:feature_list.json`, read whole) has no unit of that level with its
title (a task the base replaced under the same Plan ID counts as dropped), the base's history had a unit of that level and title once (`git log -S`, then
those plans parsed: dropped there, not never added), and nobody started it (no
Started, PR or done subtask on the card, no PR nor branch of its own on GitHub or in
git, also one pushed to `origin` and not fetched yet (`git ls-remote`), Status empty
or *Planned*; a PR list gh could not read, or an `origin` that does not answer, counts
as started). The base's plan is compared by level and title: a dropped subtask whose
title another subtask of the base still has (`Tests`) is not superseded by that rule
(the safe side: nobody's live card turns *Superseded*); its task's own branch still
supersedes it. A *Closed* task's licence holds only while the card is still that task
(same Plan ID and branch): a card renumbered elsewhere is never taken back. Plan IDs
read from the Project are plain text only (`[A-Za-z0-9._-]`); anything else is not
the mirror's card. So a re-plan on one branch never supersedes another person's card, and a
new card of another branch's re-plan is never touched. Outside a git repository, a card
of this clone's map that no unit takes is superseded.

**The map is local.** `progress/project_items/<item>.json` (one file per item) is
each clone's own memory of what it paired, used only for the two rules above: the
directory ignores itself in git (project-sync writes `progress/project_items/.gitignore`
with `*` on every run that writes, and replaces it atomically when it holds anything
else; a directory there stops the sync), so you never edit your `.gitignore` and the close never sees it. Only
project-sync writes it: the guard keeps Claude's tools off its files and the directory
itself (like the verdicts). A project that committed it with an earlier release keeps
working: git keeps tracking those files, and the close still admits their changes (see
below); `git rm -r --cached progress/project_items` and a commit make them local too.

**Releases and milestones.** Only from the release plan the user approved:
`docs/releases.md` with `applies: yes`, `RELEASES_APPROVED` and sealed
(`progress/releases.sha256` matching). Without `docs/releases.md` nothing changes;
with `applies: no` or a plan not approved and sealed yet, a line says so and there is
no Release field nor milestone; a plan changed after its seal warns and leaves the
Release values and the milestones as they are until the releases gate approves it
again. With an approved plan, from the `## Planned releases` table
([its format](design/releases.md#5-release-discovery-and-its-gate)):

- one GitHub milestone per row, in the repository of the current directory, titled
  `<release> — <goal>`. The only milestone titled `<release> — …` is adopted (also a
  closed one), and renamed when the goal changed; with none it is created. Two or
  more with that prefix (even one with the exact title): WARN, that release is left
  to you (no close, no PR assignment) until you rename the extra ones out of that
  prefix (closing them is not enough: closed milestones count too).
- closed once every phase of its row is *Closed*. Never reopened, never deleted: a
  release removed from the table leaves its milestone as it is, with a WARN.
- given to each task's latest open or merged PR (from this repository) by the task's
  phase, only when the PR has no milestone: one set by hand (or another) stays.
  GitHub drops a milestone silently without push access: the sync checks the answer
  and fails if it was dropped. Issues of the issues lane get none, and the Project
  items are drafts (no milestone).
- a row off the grammar (an old table: `01-03`, a goal over 60 characters…) is a WARN
  and is skipped; so are a phase in no release, in two (it gets none) or not in the
  roadmap. Never a failure.

The repository is the one of the current directory, as `gh pr list` resolves it
(`gh repo view --json=nameWithOwner,url`; with several remotes, `gh repo set-default`
first), pinned once: every milestone call is `gh api --method=… --hostname=<its host>
repos/<owner>/<name>/…`. Reads `GET …/milestones` (every page); writes `POST
…/milestones`, `PATCH …/milestones/<n>` (title, `state=closed`) and `PATCH
…/issues/<pr>` (`milestone`). The repository and its milestones are read before any
write (a failure there: exit 1, nothing written); a failed write stops the run with
exit 1 and the next run converges.

**Idempotent and safe.** A run with nothing to change makes no write call.
`PROJECT_SYNC_FLAGS=--dry-run` prints what it would do (fields, items, milestones,
PR assignments and `would assign <task> to <login>`) and writes nothing;
`--timeout N` overrides `timeout`; `--budget N` bounds the whole run (the next gh call
gets what is left; once used up the run stops with exit 1); `-v` logs each call. One
run at a time per checkout (a lock in the git dir: a second run stops at once and says
so); a run first removes the temporary map files a killed run left. A gh failure stops the run
with exit 1, and the next run resumes without duplicates: an item created on GitHub
whose answer was lost (a timeout) is found again by its hidden marker. A partial read of the Project (GraphQL errors, a missing page)
fails before any write. If `gh pr list` fails, the PR field and any Status that
depends on an open PR are left as they are (WARN). Plan text is untrusted: titles
become one line, `@mentions` are neutralized, checklist titles are escaped (no
Markdown links or images), every value goes to gh as `--flag=value` (no shell), and
the map directory must not be a symbolic link.

**Fails closed.** `[project]` must have exactly `owner` (a login), `number` (an
integer ≥ 1) and optionally `timeout`; anything else, a stale `feature_list.json`
(run `make plan`), an invalid map file (a corrupt file in your local map: remove it),
a field of the wrong type, or a single
select field missing an option (a new Project's `Status` has only Todo / In Progress
/ Done: add Planned, In review, Closed and Superseded in the web first) stops the
sync with `[FAIL]` and exit 1 before any write. An Area name with a comma or a `"`
cannot be created by gh: create the option by hand or rename the Area.

**Run by the gates.** With `[project]`, `review_with_codex.sh` runs it itself (the
script, never a model) once a gate's verdict is final, recorded and sealed: after an
approved roadmap, phase, task or subtask plan gate, after every code verdict
(`APPROVED` or `CHANGES_REQUESTED`: the Gate and Rounds fields follow), after every
subtask close (once its commit and its PR step are done, so the card gets its *Done*, its
links and its PR) and after every
task-close and phase-close verdict. Never for the issues lane (its issues are not
mirrored), the stack and releases gates, a rejected planning gate, a close in a project
that still has a committed map (below: writing it would dirty the tree for a `pr` retry;
the next gate syncs) nor manual mode (no verdict is final in that run: run `make
project-sync` after recording it). It runs as `project_sync.py --gate --budget 120`:

- a WARN at most: a failure, a timeout or another run in progress prints
  `[WARN] project-sync: <reason> — the gate's verdict stands; run make project-sync`;
  the verdict, its seal and the gate's exit code never change.
- bounded: 120 s for the whole run; each gh call gets its `timeout` and each git query
  no more than what is left, and a watchdog 2 s later stops any other stall. A
  first sync of a large plan (hundreds of writes) may be cut: `make project-sync`
  finishes it, without duplicates (the hidden markers above). Measured on the fake
  (`tests/test_project_sync_subtasks.py`): 3 phases × 4 tasks × 5 subtasks (75 rows)
  cost 403 gh calls the first time (a create and one call per non-empty field, per
  row; at ~1 s a call, about 7 minutes: run the first sync of a large plan by hand,
  `make project-sync`, it has no budget), then 2 calls and no write (one page of the
  Project per 100 items, and the PR list). After a gate, only the rows that changed
  are written (the subtask, its task and its phase: a few calls).
- never while a close repair is pending (`.git/harness-doc-repair-<id>.json`: a map
  write would break its snapshot) nor while another gate run of the project is alive
  (`make project-sync` by hand during a gate, too): it warns and writes nothing. The
  other way round, a close, a PR step or a `doc` gate that finds a project-sync running
  in the same checkout stops and says to retry (`close <id>`, `pr <N.M>`, `doc <id>`).
- without `[project]`: nothing runs and nothing is printed (the gates behave and print
  exactly as before; with no `project` text in `harness.toml` not even Python is
  launched). A signal during the sync (Ctrl-C, a hangup, a TERM to the gate) stops only
  the sync and the gh call it was running.
- where: in the gate script, outside Claude's sandbox (the gates are excluded
  commands) and outside Codex's, with your `gh` and its credentials, like the PR step.
  No agent gets a new permission.

The map is local (it ignores itself in git): the close never sees it. Only map files a
project committed with an earlier release still reach git, with the next subtask
close: the close manifest admits `progress/project_items/<item>.json` only with
`[project]`, only a regular file
(no link, in a plain directory) holding a valid entry of that Project, or the deletion
of one whose HEAD version was such an entry; anything else there (a `files:` entry
included) stays a foreign path that blocks the close. After `git add`, the close checks
the index again (mode and content of each staged map file) before it commits.
`make project-sync` by hand keeps working as before.

## Environment variables

| Variable | Values | Default | Read by |
|----------|--------|---------|---------|
| `HARNESS_CHECK_CMD` | a shell command | `make check` | `review_with_codex.sh`: the check it runs outside the sandbox before each gate and before the close commit (test fixtures only: a decision run warns) |
| `HARNESS_ALLOW_COMMIT` | `1` \| `force` | unset | `guard_bash.sh`: lets Claude run `git commit` for a conscious manual commit. With `1` the tree being committed should have a green record (`.git/harness-check.ok`, see below); with `force` that check is skipped and the use is logged |
| `HARNESS_FRESH_CHECK` | any value | unset | `run_check.sh`: run the check even when the green record is of this exact tree and environment ([reuse](architecture.md#reusing-a-green-check)). Works inline, before a gate's command |
| `HARNESS_GH` | a path | `gh` | `_issue.py`, `plan_status.py` and `issue.sh` outside the gates; the gates use `[pr] gh` |

Set them for the whole Claude Code session, not inline on one command. The
guard reads the environment of the hook process, so `HARNESS_ALLOW_COMMIT=1 git commit`
typed as a command is still blocked:

```bash
HARNESS_ALLOW_COMMIT=1 claude          # this session may commit
```

With `HARNESS_ALLOW_COMMIT=1` the guard also checks that the green record matches
the tree at the moment of the commit, the same check as the PR barrier (issue #61).
A missing or stale record is a WARN for now (the commit still runs; it becomes a
block in the WARN→FAIL calendar) that tells you to run
`bash harness/run_check.sh --record` and commit that same state. Stage and commit in
one call: a separate `git add` changes the fingerprint after the check.
`HARNESS_ALLOW_COMMIT=force` is the valve for a human who knowingly commits without
a green record: no record check, one line (UTC time, `HEAD`, fingerprint) appended to
`.git/harness-commit-force.log`. Any other value keeps commits blocked.

### Tiered suite

Off unless the project's `Makefile` declares an empty `TEST_FILES` and passes it to pytest.
Then the steps of a subtask run only the tests of its task, and the task-close, the PR and
every other gate run them all, but the task gate that follows a red task-close ([which step runs what](architecture.md#partial-checks-tiered-suite)).
The task-close also runs the tests that `TEST_SELECT` takes out of `make test` ([below](#integration-and-e2e-tests-in-the-task-close)).
New Python projects have it. To turn it off, delete the `TEST_FILES :=` line **and** the
`$(TEST_FILES)` of the pytest command: with only the line gone the harness takes the name for
one of the project's own, and an inherited variable would shorten a full run. C projects do
not support it.

`install.sh --migrate` does not touch the `Makefile` targets of an installed project: edit
them by hand, between two tasks, in a commit of your own. In the template's `Makefile` it is
one line and one word:

```make
TEST_FILES :=
test:
	… uv run pytest … -m "$(TEST_SELECT)" $(TEST_FILES) || rc=$$?; …
```

A `test` target with two passes (some files alone, in serial) has to split the list, and to
skip a pass the list has nothing for, because pytest without files runs everything:

```make
TIMING_TESTS := tests/acceptance/test_1.3.1.py
TEST_FILES :=
POOL_TESTS := $(filter-out $(TIMING_TESTS),$(TEST_FILES))
ALONE_TESTS := $(if $(TEST_FILES),$(filter $(TIMING_TESTS),$(TEST_FILES)),$(TIMING_TESTS))
RUN_POOL := $(if $(TEST_FILES),$(POOL_TESTS),all)
test:
	@status=0; \
	if [ -n "$(RUN_POOL)" ]; then \
	  uv run pytest -n auto $(addprefix --ignore=,$(TIMING_TESTS)) $(POOL_TESTS) || status=$$?; \
	fi; \
	if [ -n "$(ALONE_TESTS)" ]; then uv run pytest -n 0 $(ALONE_TESTS) || status=$$?; fi; \
	exit $$status
```

Declare it plainly: not under a condition, nor with a value of its own, and with `:=`, so that
an inherited variable cannot shorten a run. Leave pytest its final summary (no `-qq`): it is how the harness knows that a task-close was red because of a test. If the `test` target
has a coverage threshold, drop it when `HARNESS_NO_COV_THRESHOLD=1` (a partial check sets it).
Then check it, with the id of a task of the plan:

```bash
python3 harness/_test_select.py on; echo $?       # 0: on; 1: off, or in doubt
python3 harness/_test_select.py select <N.M>      # the files, or why the full suite runs
```

A file that git ignores under `tests/`, or a test it ignores in the sources, always means the
full suite.

#### Integration and e2e tests in the task-close

With the tiered suite on, the task-close runs `make check` and then `make test-integration` and
`make test-e2e`: the ones whose marker the `TEST_SELECT` of the `Makefile` deselects. It adds
nothing when there is no `TEST_SELECT` (`make test` runs every test already) or when `make
verify` runs that target too, and it is green when there is no such test. No other step runs
them. The coverage threshold is still the one of `make test` alone.

An installed project needs the target of each of the two markers that `TEST_SELECT` deselects,
green when it has no test (exit 5 of pytest); one that is missing or does nothing makes the
task-close red. By hand, as above:

```make
TEST_SELECT := not integration and not e2e
test-integration:
	@rc=0; uv run pytest -m integration || rc=$$?; [ $$rc -eq 5 ] || exit $$rc
test-e2e:
	@rc=0; uv run pytest -m e2e || rc=$$?; [ $$rc -eq 5 ] || exit $$rc
```

A `test` target that deselects them with no `TEST_SELECT` variable (`-m "not e2e"` in the recipe,
or in the `addopts` of `pyproject.toml`) hides them from the task-close: name the variable. Tests that `make test` leaves out by any
other marker (`not slow`) are the project's own business: the task-close does not look for them.
Leave pytest its summary in these targets too (no `-qq`), or a red one opens no repair. Check
it with `python3 harness/_test_select.py left-out`, which prints the targets it will run.

**A service that is not running** (a database, the network) makes the task-close red, and it does
not approve until the human starts it and runs the gate again. Let the tests fail then: one that
skips itself (`pytest.skip("no database")`) leaves the run green, and only the reviewer, who
reads the reason in the log, can refuse. A project can start it from its own target instead:

```make
test-integration:
	@docker compose up -d --wait db
	@rc=0; uv run pytest -m integration || rc=$$?; [ $$rc -eq 5 ] || exit $$rc
```

### Codex sandbox

Under `workspace-write`, Codex can write the project (plus the uv cache) but
not `.git`, and has no network. With the network off the sandbox also blocks
local sockets, so test clients such as FastAPI's `TestClient` hang inside it.
The suite therefore never runs in the sandbox:

| Step | Who | Where |
|------|-----|-------|
| `make check` before every gate | `review_with_codex.sh` | outside the sandbox; Codex gets the exit code and the log |
| Close: reference doc, `status: done`, tracking, commit message | Codex | sandbox, writes `progress/close_<N.M.K>.msg` |
| `make check` + the close commit | `review_with_codex.sh` | outside the sandbox; no commit if red, or if the message lacks `[N.M.K]` or carries attribution |

In manual mode, run `./harness/review_with_codex.sh close <N.M.K>` after Codex
writes the message.

Network is needed only if uv must download dependencies during a gate. Run
`uv sync --all-groups` before the gates instead of setting `[codex] network = true`.

Claude's own Bash can run in Claude Code's native sandbox: opt-in per project with `{"sandbox": {"enabled": true}}` in `.claude/settings.local.json` (off by default; WARN phase; `make env-check` reports it once on): [design/I3c-sandbox.md](design/I3c-sandbox.md#switching-it-on-in-a-project).

## Codex model and effort per role

Each Codex role prompt starts with a YAML header that `review_with_codex.sh`
passes to the CLI as `--model` and `-c model_reasoning_effort=…`:

```yaml
---
codex_model: gpt-6-sol
codex_effort: high
---
```

| Role file | Model / effort | Used by gates |
|-----------|----------------|---------------|
| `codex/codex-planner.md` | `gpt-6-sol` / `high` | `stack`, `roadmap`, `phase`, `task`, `task-close`, `phase-close`, `releases` |
| `codex/reviewer.md` | `gpt-6-sol` / `high` | `plan`, `code`, `issue`, `issue-draft` |
| `codex/documenter.md` | `gpt-6-luna` / `low` | `doc` |

`codex-planner.md` sets its own model and effort in its header; the review itself is
defined once for both roles. `reviewer.md` holds the common part (criteria, risk rating,
hard rules) and each mode has its own file, `codex/<mode>-mode.md` (`close-mode.md` for
`task-close` and `phase-close`), which the gate prompt names. Two files are shared:
`spec-checks.md` (the checks of a subtask spec, for `phase`, `task` and `issue`) and
`regate-rules.md` (read only when a re-gate reports a counterfactual run). A review gate
reads its role, its mode's file and what the prompt lists, never the other modes
(`doc` reads `documenter.md` alone); no gate reads
`feature_list.json`, `progress/history.md`, `progress/review_history/` or
`harness/WORKFLOW.md` unless its prompt names one (the roles' "What not to read").

`codex_effort` accepts `low`, `medium`, `high` or `xhigh`; any other value is
not passed. The header effort is the minimum: the risk rating may raise it (to
`xhigh` with the built-in table) at the `plan`, `code`, `phase`, `task` and `issue`
gates, never lower it (see "Review effort and checklists by risk"). The files are
symlinked into every project, so a change here applies to all of them.

## Hooks and permissions

`settings.json` (symlinked as `.claude/settings.json`) wires the hooks and a
small allowlist:

| Hook | Script | Effect |
|------|--------|--------|
| `PreToolUse` `Edit\|Write\|MultiEdit\|NotebookEdit` | `harness/guard_write.sh` | blocks protected and out-of-scope writes; a call from the `claude-planner` subagent (`agent_type` in the hook payload) may write only `docs/plan/**` and `CLAUDE.md` |
| `PreToolUse` `Bash` | `harness/guard_bash.sh` | blocks commits, attribution, shell writes to protected paths and reads of the toolkit's `codex/checks/` or of the sessions of Codex |
| `PreToolUse` `Read\|Grep\|Glob` | `harness/guard_read.sh` | blocks reads of the toolkit's `codex/checks/` or of the sessions of Codex ([above](#claude-cannot-open-the-checks)) |
| `PostToolUse` `Edit\|Write` | `harness/post_write.sh` | `make lint` only after each write; never blocks |
| `SessionStart` | `harness/workflow_sync.sh` | makes `.harness/WORKFLOW.md`, the rules `CLAUDE.md` imports, equal to the toolkit's; writes nothing in a project not migrated; never blocks |
| `Stop` | `harness/stop_gate.sh` | advisory, every turn: warns when there is no green record (`.git/harness-check.ok`) for the current state; never blocks, never runs `make check` |

The full `make check` runs at the review gates, at `close` and before a PR:
gates and `close` write the green record after a real, clean, green run whose
fingerprint did not change during the run (a plain `make check` you run by hand
writes nothing). `review_with_codex.sh pr`, and the PR the last close of a task
opens, push only a committed tree (no uncommitted or untracked changes) whose
green record matches its exact state; without one, `pr` runs that clean check
itself and blocks if it is red. The code, doc and close steps reuse that record, with the
output of its run, when the tree and the environment are exactly the same. With the
[tiered suite](#tiered-suite) the steps of a subtask run a partial check, which never writes
that record.

Allowed without a prompt: `make *`, `uv run *`, `./harness/review_with_codex.sh *`,
`./harness/check.sh`.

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

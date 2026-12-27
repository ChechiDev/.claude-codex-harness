# harness.mk — the harness Make targets, shared by every project through the
# harness/ symlink (a new target here reaches all projects with no edit).
#
# The project Makefile includes it LAST (so its own first target stays the
# default goal) and owns the toolchain targets this file calls:
#   verify   lint + type + test, the "all green" gate (required)
#   env-check  toolchain presence, used by harness/check.sh (required)
# A target is defined in exactly one of the two files: never redefine these here.
.PHONY: plan status status-area status-json status-issues status-export check issue issue-start issue-new harness-link

# Link this clone to the toolkit on this machine (install.sh --link): the anchor
# .harness/toolkit and any harness link git does not track. Linked, it relinks to
# the toolkit harness/ reaches; HARNESS_HOME=<toolkit> moves it to another. The
# project Makefile's fallback (harness/ not linked) runs the same command.
HARNESS_HOME ?= $(abspath $(realpath harness)/..)

harness-link:
	@if [ -n "$${CLAUDECODE:-}$${CLAUDE_CODE_ENTRYPOINT:-}$${CODEX_SANDBOX:-}$${CODEX_SANDBOX_NETWORK_DISABLED:-}" ]; then echo "make harness-link is the human's: refused inside an agent session" >&2; exit 1; fi
	@[ -f "$(HARNESS_HOME)/install.sh" ] || { echo "no harness toolkit at $(HARNESS_HOME): clone it there, or run make harness-link HARNESS_HOME=<toolkit>" >&2; exit 1; }
	@bash "$(HARNESS_HOME)/install.sh" "$(CURDIR)" --link

# Regenerate the derived feature_list.json from docs/plan/ (source of truth).
plan:
	python3 harness/sync_plan.py

# The whole plan at a glance: done / in progress / pending, gates, next step.
# With [[areas]] in harness.toml each subtask also names its Area.
status:
	@python3 harness/plan_status.py

# The plan grouped by Area (needs [[areas]] in harness.toml), and the plan as data.
status-area:
	@python3 harness/plan_status.py --by-area

status-json:
	@python3 harness/plan_status.py --json

# The issues lane alone (make status shows one summary line): the issues planned on
# this branch in the plan's format, then the GitHub queue.
status-issues:
	@python3 harness/plan_status.py --issues

# Read-only static status view (issue #47): gates, attempts, timings, evidence
# links, optional token cost. Writes only to stdout or --out; never a gate.
# e.g. make status-export STATUS_ARGS="--out status.html --transcripts DIR"
status-export:
	@python3 -B harness/_status_export.py $(STATUS_ARGS)

# Single entry point for agent and hooks: toolchain + harness invariants.
# Decisions (gates, close, PR) run it only through harness/run_check.sh (issue
# #64), which sets HARNESS_RUN_CHECK; a direct `make check` says it decides nothing.
# Both halves always run (-k keeps verify going past a red step), so one run
# reports every failure; the result is red if either half is red.
# Serialized per repo (issue #52): the Stop hook and the gates must never build
# the same tree at once. A flock on harness-check.lock in the git dir (outside
# the work tree) makes a second run wait its turn, up to
# HARNESS_CHECK_LOCK_TIMEOUT seconds. The lock holder re-enters `make check`
# with HARNESS_CHECK_LOCK_HELD=1, which runs the body without locking again.
# No -o: the lock fd is inherited, so it stays held while any child of the check
# still runs, even if the flock process itself dies.
# A red direct run drops the green record (harness-check.ok, .log) and the partial one
# (harness-check-partial.log): a tree seen red is never reused as green. A run of run_check.sh keeps or drops it itself.
HARNESS_CHECK_LOCK_TIMEOUT ?= 1800

check:
	@if [ -z "$${HARNESS_RUN_CHECK:-}" ] && [ "$${HARNESS_CHECK_LOCK_HELD:-}" != 1 ]; then \
	  echo "make check: convenience run, it reports but decides nothing; gates, close and PRs use harness/run_check.sh" >&2; \
	fi; \
	if [ "$${HARNESS_CHECK_LOCK_HELD:-}" = 1 ]; then \
	  rc=0; \
	  $(MAKE) --no-print-directory -k verify || rc=1; \
	  ./harness/check.sh || rc=1; \
	  exit $$rc; \
	fi; \
	if ! lock="$$(git rev-parse --git-path harness-check.lock 2>/dev/null)"; then \
	  echo "make check: not a git repository; running unlocked (no gate or hook runs here)" >&2; \
	  HARNESS_CHECK_LOCK_HELD=1 $(MAKE) --no-print-directory check; exit $$?; \
	fi; \
	command -v flock >/dev/null 2>&1 || { \
	  echo "make check: flock not found; it serializes concurrent checks (install util-linux)" >&2; exit 2; }; \
	HARNESS_CHECK_LOCK_HELD=1 flock -E 75 -w "$(HARNESS_CHECK_LOCK_TIMEOUT)" "$$lock" \
	  $(MAKE) --no-print-directory check; rc=$$?; \
	if [ $$rc -eq 75 ]; then \
	  echo "make check: timed out after $(HARNESS_CHECK_LOCK_TIMEOUT)s waiting for $$lock (another check is running; HARNESS_CHECK_LOCK_TIMEOUT sets the wait)" >&2; \
	elif [ $$rc -ne 0 ] && [ -z "$${HARNESS_RUN_CHECK:-}" ]; then \
	  rm -f -- "$${lock%.lock}.ok" "$${lock%.lock}.log" "$${lock%.lock}-partial.log"; \
	fi; \
	exit $$rc

# Issues lane (GitHub): queue an issue, claim and start it, draft a new one.
#   make issue N=14 [PRIORITY=now|next|backlog]   make issue-start N=14   make issue-new
PRIORITY ?= next

issue:
	@[ -n "$(N)" ] || { echo "make issue: N=<issue number> is required" >&2; exit 2; }
	harness/issue.sh queue $(N) $(PRIORITY)

issue-start:
	@[ -n "$(N)" ] || { echo "make issue-start: N=<issue number> is required" >&2; exit 2; }
	harness/issue.sh start $(N)

issue-new:
	harness/issue.sh new

# Doctor check of Claude Code's native Bash sandbox (I3c, WARN phase: it never
# fails). A prerequisite-only rule: env-check's recipe stays the project
# Makefile's, this only runs the check before it. The target is named through a
# variable so install.sh --migrate (_upgrade._blocks, which reads the rules
# here as harness-owned recipes) never takes env-check for a harness target.
.PHONY: sandbox-check
HARNESS_ENV_CHECK := env-check
$(HARNESS_ENV_CHECK): sandbox-check

sandbox-check:
	@python3 -B harness/_sandbox_check.py || true

# Mirror the plan into a GitHub Project (opt-in: [project] in harness.toml; one
# way, plan -> Project, 0 tokens). Without [project] it says so and exits 0.
# e.g. make project-sync PROJECT_SYNC_FLAGS="--dry-run" (or --timeout 20, -v)
.PHONY: project-sync
project-sync:
	@python3 -B harness/project_sync.py $(PROJECT_SYNC_FLAGS)

# Create the GitHub Project, set its Status options and write [project] into
# harness.toml (run by the human: it asks; --yes/--owner/--title/--number skip it).
# e.g. make project-init PROJECT_INIT_FLAGS="--yes --owner=acme"
.PHONY: project-init
project-init:
	@python3 -B harness/project_init.py $(PROJECT_INIT_FLAGS)

# A pair of parallel lines (docs: WORKFLOW.md "A pair of parallel lines"):
#   make parallel-start T=1.5 [FOR=<login>] start the second line: worktree, pair, session
#   make parallel-join T=1.5                take your line of a pair: worktree, session
#     (T=ISS-14 in both: an issue, which they also claim)
#   make parallel-update                    merge origin/main into the branch of this line
#   make parallel-update SHOW=1             show the resolution of its conflicts, and its print
#   make parallel-update APPROVED=<print>   commit exactly that, if make check is green
#   make parallel-release [ABANDON=1.5]     release a pair that is over, or give up a line
#     (ABANDON=ISS-14 also gives up a `now` issue that pauses a task of the pair)
# The program reads the variables from the environment (make exports the ones of its
# command line) and checks them: no value goes through the shell of a recipe, and a
# SHELL= or a PYTHONPATH= on the command line does not run them.
.PHONY: parallel-start parallel-join parallel-update parallel-release
parallel-start parallel-join parallel-update parallel-release: override SHELL := /bin/sh
parallel-start parallel-join parallel-update parallel-release: override .SHELLFLAGS := -c

parallel-start:
	@python3 -B -E -s harness/_parallel_launch.py make

parallel-join:
	@python3 -B -E -s harness/_parallel_launch.py make-join

parallel-update:
	@python3 -B -E -s harness/_parallel_update.py make

parallel-release:
	@python3 -B -E -s harness/_parallel_update.py make-release

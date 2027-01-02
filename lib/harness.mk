# harness.mk — the harness Make targets, shared by every project through the
# harness/ symlink (a new target here reaches all projects with no edit).
#
# The project Makefile includes it LAST (so its own first target stays the
# default goal) and owns the toolchain targets this file calls:
#   verify   lint + type + test, the "all green" gate (required)
#   env-check  toolchain presence, used by harness/check.sh (required)
# A target is defined in exactly one of the two files: never redefine these here.
.PHONY: plan status status-area status-json status-issues status-export check issue issue-start issue-new harness-link

# Variables of the command line (issue #135). A value the user passes must reach a recipe
# as text, never as Make or shell code: it is read unexpanded ($(value)), checked against
# what it may hold, and quoted. Setting it again with `override X := $(value X)` matters
# even where no recipe uses it: make expands the variables of its command line to export
# them to each recipe, and that alone would run a $(shell ...).
# STATUS_ARGS, PROJECT_SYNC_FLAGS and PROJECT_INIT_FLAGS are not covered: they are
# argument lists, which the shell of the recipe splits on purpose. Nor is what make runs
# before it reads this file: --eval, `N:=$(shell ...)`, `N!=...`, or (make 4.4 and later)
# a $(shell ...) of the project Makefile, which gets the command-line variables too.
# Not empty if the variable $1 comes from the command line or the environment. One that a
# makefile of the project defines is its own code: it is left as it is.
override harness_typed = $(filter command environment,$(origin $1))
override define harness_newline :=


endef
override harness_comma := ,
# The text as one shell word. A newline would start another line of the recipe: refused.
override harness_quote = $(if $(findstring $(harness_newline),$1),$(error make $@: a value has a newline),'$(subst ','\'',$1)')
# The text if it holds only ASCII digits, else nothing.
override harness_digits = $(if $(subst 0,,$(subst 1,,$(subst 2,,$(subst 3,,$(subst 4,,$(subst 5,,$(subst 6,,$(subst 7,,$(subst 8,,$(subst 9,,$1)))))))))),,$1)
# A project with a bare `export` would expand these for every recipe.
unexport harness_typed harness_newline harness_comma harness_quote harness_digits
unexport harness_issue_n harness_issue_known harness_issue_priority

# Link this clone to the toolkit on this machine (install.sh --link): the anchor
# .harness/toolkit and any harness link git does not track. Linked, it relinks to
# the toolkit harness/ reaches; HARNESS_HOME=<toolkit> moves it to another. The
# project Makefile's fallback (harness/ not linked) runs the same command.
HARNESS_HOME ?= $(abspath $(realpath harness)/..)
ifneq ($(call harness_typed,HARNESS_HOME),)
override HARNESS_HOME := $(value HARNESS_HOME)
endif

harness-link:
	@if [ -n "$${CLAUDECODE:-}$${CLAUDE_CODE_ENTRYPOINT:-}$${CODEX_SANDBOX:-}$${CODEX_SANDBOX_NETWORK_DISABLED:-}$${CODEX_SESSION_ID:-}$${CODEX_THREAD_ID:-}" ]; then echo "make harness-link is the human's: refused inside an agent session" >&2; exit 1; fi
	@[ -f $(call harness_quote,$(HARNESS_HOME)/install.sh) ] || { printf '%s\n' $(call harness_quote,no harness toolkit at $(HARNESS_HOME): clone it there$(harness_comma) or run make harness-link HARNESS_HOME=<toolkit>) >&2; exit 1; }
	@bash $(call harness_quote,$(HARNESS_HOME)/install.sh) $(call harness_quote,$(CURDIR)) --link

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
# Seconds, with decimals or not. Anything else becomes a text that flock refuses and
# shows: a red check, never a command.
ifneq ($(call harness_typed,HARNESS_CHECK_LOCK_TIMEOUT),)
override HARNESS_CHECK_LOCK_TIMEOUT := $(value HARNESS_CHECK_LOCK_TIMEOUT)
override HARNESS_CHECK_LOCK_TIMEOUT := $(if $(call harness_digits,$(subst .,,$(HARNESS_CHECK_LOCK_TIMEOUT))),$(HARNESS_CHECK_LOCK_TIMEOUT),HARNESS_CHECK_LOCK_TIMEOUT-must-be-a-number)
endif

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

# Wait for a check that somebody else started: it ends when nothing holds the check lock.
# Never a loop over processes: `pgrep -f` matches its own command line. It decides nothing.
.PHONY: wait-check
wait-check:
	@lock="$$(git rev-parse --git-path harness-check.lock)" || exit 2; \
	command -v flock >/dev/null 2>&1 || { echo "make wait-check: flock not found (install util-linux)" >&2; exit 2; }; \
	flock -E 75 -w "$(HARNESS_CHECK_LOCK_TIMEOUT)" "$$lock" true; rc=$$?; \
	if [ $$rc -eq 75 ]; then echo "make wait-check: a check still runs after $(HARNESS_CHECK_LOCK_TIMEOUT)s" >&2; fi; \
	exit $$rc

# Issues lane (GitHub): queue an issue, claim and start it, draft a new one.
#   make issue N=14 [PRIORITY=now|next|backlog]   make issue-start N=14   make issue-new
# N is ASCII digits and PRIORITY one of the three (empty: next). A value that is not
# stops make while it expands the recipe, before any line of it runs. An empty N is not
# such a value: the recipe refuses it in the shell, so its dry run (make -n issue) ends
# well and shows the check. Tests of installed projects need that.
PRIORITY ?= next
ifneq ($(call harness_typed,N),)
issue issue-start issue-new: export override N := $(value N)
endif
ifneq ($(call harness_typed,PRIORITY),)
issue issue-start issue-new: export override PRIORITY := $(value PRIORITY)
endif

override harness_issue_n = $(if $(N),$(or $(call harness_digits,$(N)),$(error make $@: N must be the issue number (digits only))))
# The one of the three that is the same text as $1: each contains the other (the x on both
# sides keep the blanks around the value).
override harness_issue_known = $(strip $(foreach p,now next backlog,$(if $(findstring x$1x,x$(p)x),$(if $(findstring x$(p)x,x$1x),$(p)))))
override harness_issue_priority = $(if $(PRIORITY),$(or $(call harness_issue_known,$(PRIORITY)),$(error make $@: PRIORITY must be now|next|backlog)),next)

issue:
	@[ -n "$(harness_issue_n)" ] || { echo "make issue: N=<issue number> is required" >&2; exit 2; }
	harness/issue.sh queue $(call harness_quote,$(harness_issue_n)) $(call harness_quote,$(harness_issue_priority))

issue-start:
	@[ -n "$(harness_issue_n)" ] || { echo "make issue-start: N=<issue number> is required" >&2; exit 2; }
	harness/issue.sh start $(call harness_quote,$(harness_issue_n))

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

# List the Superseded cards of the GitHub Project that could be deleted, and why the rest
# stay (it writes nothing). To delete exactly what it listed, run by the human after
# reviewing it: make project-clean PROJECT_CLEAN_FLAGS="--delete=<code of that list>"
.PHONY: project-clean
project-clean:
	@python3 -B harness/project_clean.py $(PROJECT_CLEAN_FLAGS)

# Create the GitHub Project, set its Status options and write [project] into
# harness.toml (run by the human: it asks; --yes/--owner/--title/--number skip it).
# e.g. make project-init PROJECT_INIT_FLAGS="--yes --owner=acme"
.PHONY: project-init
project-init:
	@python3 -B harness/project_init.py $(PROJECT_INIT_FLAGS)

# The checks and coding standards that fit this project, according to Codex (read-only): it
# leaves a proposal and harness.toml does not change. checks-apply takes it there: run by the
# human in a terminal, it shows each change and asks.
.PHONY: checks-propose checks-apply
checks-propose checks-apply: override SHELL := /bin/sh
checks-propose checks-apply: override .SHELLFLAGS := -c

checks-propose:
	@python3 -B -E -s harness/_checks_propose.py propose

checks-apply:
	@python3 -B -E -s harness/_checks_apply.py apply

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

# The orchestrator of a whole task (agents/orchestrator.md): the user runs it in a pane of
# herdr and says "do task N.M" to the session it becomes. The logic: _orchestrate.py.
.PHONY: orchestrate
orchestrate: override SHELL := /bin/sh
orchestrate: override .SHELLFLAGS := -c

orchestrate:
	@python3 -B -E -s harness/_orchestrate.py open

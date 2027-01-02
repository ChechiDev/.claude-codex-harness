# Makefile — single source of truth for the commands. Always uv.
# Customize it per project (add docker, scraping targets, etc.), but keep
# lint/type/test/verify/env-check: the harness targets (plan, status, check,
# issue…) come from harness/harness.mk, included at the end, and call them.
# The project's CI calls these same targets (it has no harness/ link).
.PHONY: lint type test test-integration test-e2e deps verify fix audit hooks env-check install-dev

# Colored status tags (ok/skip/warn/fail); a plain fallback where harness/ is missing.
STATUS := $(if $(wildcard harness/status.sh),./harness/status.sh,printf '[%s] %s\n')

# Scoped lint (#76): the post-write hook runs `make lint LINT_FILES=<written file>`
# for files with a LINT_EXTS extension; plain `make lint` checks the whole project.
LINT_FILES ?= .
LINT_EXTS := .py .pyi

lint:
	uv run ruff check -- $(LINT_FILES)
	uv run ruff format --check -- $(LINT_FILES)

type:
	uv run mypy src

# Tests run in parallel (pytest-xdist): TEST_JOBS workers, `auto` = one per CPU.
# Serial run: `make test TEST_JOBS=0` (also test-integration/test-e2e, e.g. when
# integration tests share one database). Only auto, logical or a number is
# accepted: the value reaches pytest's command line, so nothing else may.
TEST_JOBS ?= auto
# Read unexpanded ($(value)): an inherited TEST_JOBS never runs make functions.
TEST_JOBS_RAW := $(value TEST_JOBS)
TEST_JOBS_N := $(if $(filter 1,$(words $(TEST_JOBS_RAW))),$(or $(filter auto logical,$(TEST_JOBS_RAW)),$(if $(subst 0,,$(subst 1,,$(subst 2,,$(subst 3,,$(subst 4,,$(subst 5,,$(subst 6,,$(subst 7,,$(subst 8,,$(subst 9,,$(TEST_JOBS_RAW))))))))))),,$(TEST_JOBS_RAW))))
CHECK_TEST_JOBS := $(if $(TEST_JOBS_N),:,$(STATUS) fail "TEST_JOBS must be auto, logical or a number (0 = serial)"; exit 2)

# Test selection, the one place it is defined (CI runs `make test` too): every test
# except the integration and e2e markers, which run in their own jobs below. The
# markers are the only criterion (conftest.py enforces them).
TEST_SELECT := not integration and not e2e
# Tiered suite: empty = every test above. The steps of a subtask pass the test files of its
# task here (harness/run_check.sh --subset); the task-close, the PR and the CI run them all.
# `:=`, so that only the command line can shorten a run, never an inherited variable. To turn
# it off (every step runs the full suite) delete this line and the TEST_FILES of the
# pytest command below, both: that variable would count again.
TEST_FILES :=
# Coverage of that selection (pytest-cov: it follows the xdist workers, which
# `coverage run` would miss); the threshold is [tool.coverage.report] fail_under,
# applied by `coverage report` below (pytest-cov's own copy of it is set to 0).
# - exit 5 (nothing collected, or only integration/e2e tests) is green; conftest.py
#   turns a run emptied by any other deselection red.
# - HARNESS_NO_COV_THRESHOLD=1 keeps the measure and drops only the threshold: the
#   harness sets it when it runs the check without some tests (TEST_FILES, a re-gate).
# - COVERAGE_XML=<file> also writes the XML report (the CI's coverage comment).
# - --rcfile/--cov-config: the configuration is pyproject.toml, never an inherited
#   COVERAGE_RCFILE.
# - erase first (also the workers' fragments): the report reads this run's data only,
#   never a previous run's (--no-cov or --cov-append would otherwise reuse it).
COVERAGE_XML ?=
COVERAGE := uv run coverage
# `coverage erase` leaves the workers' .coverage.* fragments unless the configuration
# is parallel: erase them too (pyproject.toml's data file, as the report reads it).
COVERAGE_ERASE := uv run python -c 'import coverage; c = coverage.Coverage(config_file="pyproject.toml"); c.config.parallel = True; c.erase()'

test:
	@$(CHECK_TEST_JOBS)
	@rc=0; erased=1; $(COVERAGE_ERASE) || erased=0; \
	REQUIRE_SELECTED_TESTS=1 uv run pytest -n $(TEST_JOBS_N) --cov --cov-config=pyproject.toml --cov-report= --cov-fail-under=0 -m "$(TEST_SELECT)" $(TEST_FILES) || rc=$$?; \
	[ $$erased = 1 ] || { $(STATUS) fail "coverage erase failed: the report could show a previous run's data"; exit 1; }; \
	if [ $$rc -eq 5 ]; then $(STATUS) ok "no tests selected (none yet, or only integration/e2e)"; exit 0; fi; \
	[ $$rc -eq 0 ] || exit $$rc; \
	[ -z "$(COVERAGE_XML)" ] || $(COVERAGE) xml --rcfile=pyproject.toml --fail-under=0 -q -o "$(COVERAGE_XML)" || exit 1; \
	if [ "$${HARNESS_NO_COV_THRESHOLD:-}" = 1 ]; then \
	  $(STATUS) warn "coverage threshold off (HARNESS_NO_COV_THRESHOLD=1): measured only"; \
	  $(COVERAGE) report --rcfile=pyproject.toml --fail-under=0; \
	else \
	  $(COVERAGE) report --rcfile=pyproject.toml; \
	fi

# Integration (real services: the CI job provides them) and e2e. No coverage threshold;
# exit 5 (none yet) is green. In a tiered suite (TEST_FILES above) the task-close gate runs
# both, and a service that is not running makes it red: start it here if you can (docker
# compose up --wait), so that nobody has to remember.
test-integration:
	@$(CHECK_TEST_JOBS)
	@rc=0; uv run pytest -n $(TEST_JOBS_N) -m integration || rc=$$?; \
	if [ $$rc -eq 5 ]; then $(STATUS) ok "no integration tests yet"; exit 0; fi; exit $$rc

test-e2e:
	@$(CHECK_TEST_JOBS)
	@rc=0; uv run pytest -n $(TEST_JOBS_N) -m e2e || rc=$$?; \
	if [ $$rc -eq 5 ]; then $(STATUS) ok "no e2e tests yet"; exit 0; fi; exit $$rc

# Declared vs imported dependencies (missing, unused, transitive, misplaced dev).
# Strict, with one exception: while src/ holds no module (only __init__.py), the
# profile's pydantic/pydantic-settings are unused yet, so their DEP002 is tolerated
# with a warning. Any other finding fails; the first module makes deptry fully strict.
DEPTRY_SCAFFOLD_IGNORES := DEP002=pydantic|pydantic-settings

deps:
	@if [ -n "$$(find -L src -type f \( -name '*.py' -o -name '*.pyi' \) ! -name '__init__.py' ! -name '__init__.pyi' -print 2>/dev/null | head -n 1)" ]; then \
	  echo "uv run deptry src"; uv run deptry src; \
	elif out="$$(uv run deptry src 2>&1)"; then \
	  printf '%s\n' "$$out"; \
	else \
	  echo "uv run deptry src --per-rule-ignores '$(DEPTRY_SCAFFOLD_IGNORES)'  (src/ has no module yet)"; \
	  uv run deptry src --per-rule-ignores '$(DEPTRY_SCAFFOLD_IGNORES)' || exit $$?; \
	  $(STATUS) warn "deptry: DEP002 pydantic/pydantic-settings unused, tolerated (no module in src/): expected until src/ imports pydantic"; \
	fi

# The "all green" the harness requires before approving/closing.
verify: lint type test deps

# Safe autofixes and formatting (never unsafe fixes). The post-write hook stays
# check-only: run this yourself.
fix:
	uv run ruff check --fix -- $(LINT_FILES)
	uv run ruff format -- $(LINT_FILES)

# Known vulnerabilities in the locked dependencies (pip-audit). Outside verify: it
# needs the network (or a prepared pip-audit cache); the project's CI runs it in its
# own job.
audit:
	@req="$$(mktemp)" || exit 1; trap 'rm -f "$$req"' EXIT; \
	uv export --format requirements-txt --all-groups --no-emit-project --quiet -o "$$req" && \
	uvx pip-audit --disable-pip -r "$$req"

# Opt-in pre-commit hooks (.pre-commit-config.yaml: lint + type, check-only). An
# existing hook that is not pre-commit's is kept unless FORCE=1 replaces it.
FORCE ?=

hooks:
	@hook="$$(git rev-parse --git-path hooks/pre-commit)" || exit 1; \
	if [ -e "$$hook" ] && ! grep -q "File generated by pre-commit" "$$hook"; then \
	  if [ "$(FORCE)" != 1 ]; then \
	    $(STATUS) fail "$$hook exists and is not pre-commit's: kept (make hooks FORCE=1 replaces it)"; \
	    exit 1; \
	  fi; \
	  $(STATUS) warn "replacing $$hook (FORCE=1)"; \
	  uv run pre-commit install --overwrite; \
	else \
	  uv run pre-commit install; \
	fi

# Toolchain presence check, used by harness/check.sh (language-agnostic entry point).
env-check:
	@command -v uv >/dev/null 2>&1 || { $(STATUS) fail "uv not found"; exit 1; }
	@$(STATUS) ok "uv -> $$(uv --version)"

install-dev:
	uv sync

# Harness targets, shared by every project (keep this block last). harness/ is a
# link to this machine's toolkit: where it is not linked (a CI checkout, a new clone
# or machine) only these targets fail, the project's own targets above still run,
# and `make harness-link` links this clone (HARNESS_HOME: where the toolkit lives).
ifneq ($(wildcard harness/harness.mk),)
include harness/harness.mk
else
HARNESS_HOME ?= $(HOME)/.claude-codex-harness
.PHONY: plan status check issue issue-start issue-new harness-link
plan status check issue issue-start issue-new:
	@echo "harness/ is not linked on this machine: run make harness-link (toolkit: $(HARNESS_HOME); elsewhere: make harness-link HARNESS_HOME=<toolkit>)" >&2; exit 1
harness-link:
	@if [ -n "$${CLAUDECODE:-}$${CLAUDE_CODE_ENTRYPOINT:-}$${CODEX_SANDBOX:-}$${CODEX_SANDBOX_NETWORK_DISABLED:-}$${CODEX_SESSION_ID:-}$${CODEX_THREAD_ID:-}" ]; then echo "make harness-link is the human's: refused inside an agent session" >&2; exit 1; fi
	@[ -f "$(HARNESS_HOME)/install.sh" ] || { echo "no harness toolkit at $(HARNESS_HOME): clone it there, or run make harness-link HARNESS_HOME=<toolkit>" >&2; exit 1; }
	@bash "$(HARNESS_HOME)/install.sh" "$(CURDIR)" --link
endif

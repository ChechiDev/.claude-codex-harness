# Makefile — C variant. Single source of truth for the commands.
# Keep lint / type / test / verify / env-check: the harness targets (plan, status,
# check, issue…) come from harness/harness.mk, included at the end, and call them.
# Customize freely below that.
.PHONY: lint type test verify env-check clean

CC      ?= gcc
CSTD    := -std=c11
WARN    := -Wall -Wextra -Werror -pedantic
CFLAGS  := $(CSTD) $(WARN) -Iinclude $(EXTRA_CFLAGS)
# Colored status tags (ok/skip/warn/fail), plain when not on a terminal.
STATUS  := ./harness/status.sh

SRC   := $(shell find src -name '*.c' 2>/dev/null)
OBJ   := $(SRC:.c=.o)
HDR   := $(shell find include src -name '*.h' 2>/dev/null)
TESTS := $(shell find tests -name 'test_*.c' 2>/dev/null)

%.o: %.c
	$(CC) $(CFLAGS) -c $< -o $@

# Lint / static analysis — optional tools, run only when installed (degrade
# gracefully so the gate still works on a bare gcc+make box).
lint:
	@if command -v clang-format >/dev/null 2>&1; then \
	  echo "clang-format --dry-run -Werror"; clang-format --dry-run -Werror $(SRC) $(HDR) $(TESTS); \
	else $(STATUS) skip "clang-format not installed"; fi
	@if command -v cppcheck >/dev/null 2>&1; then \
	  echo "cppcheck"; cppcheck --enable=warning,style --error-exitcode=1 --quiet -Iinclude src; \
	else $(STATUS) skip "cppcheck not installed"; fi
	@if command -v clang-tidy >/dev/null 2>&1 && [ -n "$(SRC)" ]; then \
	  echo "clang-tidy"; clang-tidy $(SRC) -- $(CFLAGS); \
	else $(STATUS) skip "clang-tidy not installed (SOLID/clean-code enforced by review)"; fi

# C has no separate type checker: a strict warning-clean compile IS the gate.
type: $(OBJ)
	@$(STATUS) ok "compiles clean ($(WARN))"

# Quiet on success; a test that fails to build or run is reported by name. Each test
# is rebuilt from its source in this run; under harness/run_check.sh it also logs
# "<source> <sha256> <exit>" to HARNESS_ORACLE_CLOG, the execution evidence of the
# sealed oracles (issue #65). An empty TESTS with sealed oracles is reported there.
test: $(OBJ)
	@if [ -z "$(TESTS)" ]; then $(STATUS) ok "no tests yet"; else \
	  for t in $(TESTS); do \
	    bin=$${t%.c}.bin; \
	    $(CC) $(CFLAGS) $$t $(OBJ) -o $$bin || { $(STATUS) fail "$$t (build)"; exit 1; }; \
	    ./$$bin; rc=$$?; \
	    [ -z "$$HARNESS_ORACLE_CLOG" ] || { printf '%s\t%s\t%s\n' "$$t" \
	      "$$(sha256sum "$$t" 2>/dev/null | cut -d' ' -f1)" "$$rc" \
	      >>"$$HARNESS_ORACLE_CLOG"; } 2>/dev/null || true; \
	    [ $$rc -eq 0 ] || { $(STATUS) fail "$$t"; exit 1; }; \
	  done; \
	  $(STATUS) ok "tests passed"; \
	fi

verify: lint type test

env-check:
	@command -v $(CC) >/dev/null 2>&1 || { $(STATUS) fail "$(CC) not found"; exit 1; }
	@command -v make  >/dev/null 2>&1 || { $(STATUS) fail "make not found"; exit 1; }
	@tmp="$$(mktemp -d)"; trap 'rm -rf "$$tmp"' EXIT; \
	$(CC) $(CSTD) $(WARN) harness/probes/smoke.c -o "$$tmp/probe" 2>/dev/null && "$$tmp/probe" \
	  || { $(STATUS) fail "$(CC) cannot compile and run a C11 program"; exit 1; }; \
	$(STATUS) ok "C toolchain: $(CC) $$($(CC) -dumpfullversion -dumpversion) (compiles and runs)"

clean:
	@find . \( -name '*.o' -o -name '*.bin' \) -delete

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

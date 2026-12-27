#!/usr/bin/env bash
# run_check.sh — the trusted check launcher (issue #64). Exposed to projects as
# harness/run_check.sh. Gates, close and the PR barrier decide only through it; a
# direct `make check` is a convenience run that reports but decides nothing.
#
#   harness/run_check.sh [--decision] [--record [--reuse]] [--assume <target>] [--log <file>]
#   harness/run_check.sh --validate        findings only, the check does not run
#   harness/run_check.sh --covers-verify   exit 0 when `make check` is the harness's own,
#                                          so it runs the project's whole `make verify`
#
# It (1) validates the effective Makefile: no GNUmakefile or lowercase makefile
# shadowing Makefile, `include harness/harness.mk` present, every harness target
# defined only there, `check` with no extra prerequisites; (2) runs the check in a
# controlled environment: no command-line assignments, the _clean_env.sh drops, plus
# interpreter/loader startup variables (PYTHONPATH, PYTHONSTARTUP, PYTHONUSERBASE,
# PYTHONHOME, LD_PRELOAD…) and the lock bypass HARNESS_CHECK_LOCK_HELD, with the user
# site disabled (PYTHONNOUSERSITE=1); startup hooks in the tree (sitecustomize.py,
# usercustomize.py, a .pth outside site-packages) are reported; (3) with --record, is
# the only writer of the green record .git/harness-check.ok (issue #55).
#
# WARN rollout (plan 0.5): every finding is a [WARN] with its remedy and never changes
# the exit code, which is always the check's own. Variables outside the allowlist
# still pass, listed by name only (never values). Blocking is the I4a-fail issue.
#
# --decision  a gate/close/PR run: a HARNESS_CHECK_CMD override warns (test fixtures
#             that write no record or approval may still use it quietly).
# --record    write the green record on a clean green run of the default command
#             whose fingerprint did not move; remove it on any other outcome. Next to
#             it goes harness-check.log, the environment and the output of that run
#             (_green_seal.py), unless the run left something in doubt (an interpreter
#             startup hook in the tree, an oracle without evidence).
# --reuse     with --record: when both are of exactly this tree and environment, say so,
#             give the output of that run and do not run the check again. In any doubt it
#             runs. HARNESS_FRESH_CHECK=1 (the human's way) always runs it.
# --assume T  the gate's counterfactual run: HARNESS_ASSUME_APPROVED=T (issue #27).
# --log F     check output and findings go to F; findings also go to stderr.
set -uo pipefail
for _f in $(builtin compgen -A function); do builtin unset -f "$_f"; done; builtin unset _f
if [ -n "$(builtin compgen -A function)" ]; then
  echo "[FAIL] inherited shell functions remain: refusing to run" >&2; exit 1
fi

HARNESS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HARNESS_DIR/_colors.sh"
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$PWD}"
cd "$PROJECT_DIR" || exit 1

DECISION=0; RECORD=0; REUSE=0; VALIDATE=0; COVERS=0; ASSUME=""; LOG=""; IGNORED=()
while [ $# -gt 0 ]; do
  case "$1" in
    --decision) DECISION=1 ;;
    --record)   RECORD=1 ;;
    --reuse)    REUSE=1 ;;
    --validate) VALIDATE=1 ;;
    --covers-verify) COVERS=1 ;;
    --assume)   ASSUME="${2:-}"; shift ;;
    --log)      LOG="${2:-}"; shift ;;
    *)          IGNORED+=("$1") ;;
  esac
  shift
done

FINDINGS=()
finding() { FINDINGS+=("$*"); }

# ── command line ─────────────────────────────────────────────────────────────
if [ ${#IGNORED[@]} -gt 0 ]; then
  finding "run_check: command-line arguments ignored (${IGNORED[*]}): the check takes" \
    "no assignments, -f or targets — fix: run harness/run_check.sh with no arguments"
fi

# ── environment ──────────────────────────────────────────────────────────────
. "$HARNESS_DIR/_clean_env.sh"   # CLEAN_ENV=(env -u …) for the gate's drops
ALLOW_RE='^(PATH|HOME|USER|LOGNAME|SHELL|PWD|OLDPWD|SHLVL|_|TERM|COLORTERM|TZ|TMPDIR|LANG|LANGUAGE|LC_[A-Z_]+|XDG_[A-Z_]+|NO_COLOR|FORCE_COLOR|COLUMNS|LINES|CI|CLAUDE_PROJECT_DIR|HARNESS_[A-Z_]+|UV_[A-Z_]+|SSH_AUTH_SOCK|DOCKER_HOST|DOCKER_CONFIG|HOSTNAME)$'
ENVCMD=("${CLEAN_ENV[@]}")
OTHERS=()
while IFS= read -r -d '' _kv; do
  _v="${_kv%%=*}"
  case "$_v" in
    MAKELEVEL|MAKE_TERMOUT|MAKE_TERMERR) ;;  # set by any parent make: harmless
    MAKE*|GNUMAKE*|MFLAGS|TESTS|PYTEST_*)
      # Dropped by CLEAN_ENV; warn only when the value could change what runs (a
      # parent make sets MAKEFLAGS to bare flags such as "w" or "s").
      _val="${_kv#*=}"
      # pytest sets PYTEST_CURRENT_TEST/PYTEST_VERSION itself: dropped quietly.
      [[ "$_v" != PYTEST_* || "$_v" == PYTEST_ADDOPTS || "$_v" == PYTEST_PLUGINS ]] || _val=""
      if [ -n "$_val" ] && { [[ "$_v" != MAKEFLAGS && "$_v" != MFLAGS ]] ||
          [[ "$_val" == *=* || "$_val" =~ (^|[[:space:]])-?[a-zA-Z]*[fIC] ||
             "$_val" == *--file* || "$_val" == *--eval* || "$_val" == *--include* ]]; }; then
        finding "run_check: $_v is set: it could change what make or pytest runs;" \
          "dropped — fix: unset $_v"
      fi
      unset _val ;;
    PYTHONPATH|PYTHONSTARTUP|PYTHONUSERBASE|PYTHONHOME|PYTHONINSPECT|PYTHONEXECUTABLE|\
    PYTHONPLATLIBDIR|PERL5LIB|PERL5OPT|PERLLIB|RUBYOPT|RUBYLIB|NODE_OPTIONS|NODE_PATH|\
    LD_PRELOAD|LD_LIBRARY_PATH|LD_AUDIT|DYLD_*)
      ENVCMD+=(-u "$_v")
      finding "run_check: $_v is set: it runs or loads code outside the project's tools;" \
        "dropped — fix: unset $_v" ;;
    HARNESS_CHECK_LOCK_HELD)
      ENVCMD+=(-u "$_v")
      finding "run_check: HARNESS_CHECK_LOCK_HELD is set: it would skip the check lock;" \
        "dropped — fix: unset HARNESS_CHECK_LOCK_HELD" ;;
    HARNESS_RUN_CHECK) ENVCMD+=(-u "$_v") ;;
    *) [[ "$_v" =~ $ALLOW_RE ]] || OTHERS+=("$_v") ;;
  esac
done < <("${CLEAN_ENV[0]}" -0)
unset _kv _v
ENVCMD+=(PYTHONNOUSERSITE=1 HARNESS_RUN_CHECK=1)
[ -z "$ASSUME" ] || ENVCMD+=(HARNESS_ASSUME_APPROVED="$ASSUME")

if [ "$DECISION" = 1 ] && [ -n "${HARNESS_CHECK_CMD+set}" ]; then
  finding "run_check: HARNESS_CHECK_CMD overrides the check in a decision run (it is" \
    "for test fixtures only) — fix: unset HARNESS_CHECK_CMD"
fi

# ── startup hooks in the tree ────────────────────────────────────────────────
STARTUP=0
while IFS= read -r -d '' _p; do
  case "$_p" in */site-packages/*.pth) continue ;; esac
  finding "run_check: ${_p#./} can run code at interpreter startup — fix: remove it" \
    "(or move the code into the project's tools)"
  STARTUP=1
done < <(find . \( -name .git -o -name node_modules \) -prune -o \
  \( -name sitecustomize.py -o -name usercustomize.py -o -name '*.pth' \) -print0 2>/dev/null)
unset _p

# ── effective Makefile ───────────────────────────────────────────────────────
HARNESS_TARGETS=(plan status check issue issue-start issue-new)
if [ -e GNUmakefile ]; then
  finding "run_check: GNUmakefile is read by make before Makefile — fix: git rm GNUmakefile"
fi
if [ -e makefile ] && ! [ makefile -ef Makefile ]; then
  finding "run_check: lowercase makefile is read by make before Makefile — fix: git rm makefile"
fi
if [ ! -e Makefile ]; then
  finding "run_check: no Makefile — fix: install.sh <project>"
else
  # Parse as the real run sees it: MAKECMDGOALS=check (a conditional on the goal
  # must not hide a redefinition), but with a dummy goal so no recipe runs (a
  # recursive $(MAKE) line would run even under -n). stderr keeps make's
  # "overriding recipe" warnings: they show a harness target defined twice, in
  # either order around the include.
  _err="$(mktemp "${TMPDIR:-/tmp}/run-check-db.XXXXXX")"
  _db="$("${ENVCMD[@]}" make -pn --no-print-directory __harness_none__ MAKECMDGOALS=check \
    2>"$_err" </dev/null)"
  _over="$(grep -oE "overriding recipe for target '[^']+'" "$_err" | sed -E "s/.*'(.*)'/\1/")"
  rm -f "$_err"
  if ! printf '%s\n' "$_db" | grep -E '^MAKEFILE_LIST :?= .*(^| )harness/harness\.mk( |$)' \
      >/dev/null; then
    finding "run_check: the Makefile does not include harness/harness.mk — fix:" \
      "install.sh --migrate <project> (adds \`include harness/harness.mk\` last)"
  else
    _origins="$(printf '%s\n' "$_db" | awk '
      /^[A-Za-z0-9_.-]+:/ { t = $0; sub(/:.*/, "", t); deps = $0; sub(/^[^:]*:+ */, "", deps)
                            cur = t; dep[t] = deps; next }
      /^#  *recipe to execute \(from / && cur != "" {
        s = $0; sub(/.*\(from \047/, "", s); sub(/\047.*/, "", s); org[cur] = s }
      END { for (t in dep) printf "%s\t%s\t%s\n", t, org[t], dep[t] }')"
    for _t in "${HARNESS_TARGETS[@]}"; do
      if printf '%s\n' "$_over" | grep -Fx -- "$_t" >/dev/null; then
        finding "run_check: target $_t has a second recipe besides harness/harness.mk" \
          "(make: overriding recipe) — fix: delete the project's $_t rule"
      fi
      _line="$(printf '%s\n' "$_origins" | awk -F'\t' -v t="$_t" '$1 == t')"
      _org="$(printf '%s' "$_line" | cut -f2)"
      _dep="$(printf '%s' "$_line" | cut -f3)"
      if [ -n "$_line" ] && [ "$_org" != "harness/harness.mk" ]; then
        finding "run_check: target $_t is redefined in ${_org:-the Makefile} (it must come" \
          "only from harness/harness.mk) — fix: delete that $_t rule"
      fi
      if [ "$_t" = check ] && [ -n "${_dep// /}" ]; then
        finding "run_check: target check has extra prerequisites ($_dep) — fix: remove" \
          "them; put project steps in verify"
      fi
    done
    unset _origins _line _org _dep _t
  fi
  unset _db _over
fi

# Without a finding, `check` is the one of harness.mk: the whole `make verify` of the
# project, whatever it holds, plus the invariants.
if [ "$COVERS" = 1 ]; then
  [ ${#FINDINGS[@]} -eq 0 ] && [ -z "${HARNESS_CHECK_CMD+set}" ]
  exit $?
fi

# ── report ───────────────────────────────────────────────────────────────────
report() {
  local f
  for f in "${FINDINGS[@]}"; do warn "$f"; done
  if [ ${#OTHERS[@]} -gt 0 ]; then
    echo "note: run_check: ${#OTHERS[@]} variable(s) outside the allowlist passed through" \
      "(WARN rollout): ${OTHERS[*]}"
  fi
}
if [ -n "$LOG" ]; then
  report >"$LOG"
  [ ${#FINDINGS[@]} -eq 0 ] || report | grep '^\[WARN\]' >&2
  # (colors off in the log: report() is not on a terminal there)
else
  report >&2
fi
[ "$VALIDATE" = 0 ] || exit 0

# ── the check ────────────────────────────────────────────────────────────────
GREEN_RECORD="$(git rev-parse --git-path harness-check.ok 2>/dev/null)"
GREEN_LOG="$(git rev-parse --git-path harness-check.log 2>/dev/null)"
# The fingerprint runs in the check's environment, with -E -s: an inherited
# PYTHONPATH or a user site must not shape the state the record vouches for.
fingerprint() { "${ENVCMD[@]}" python3 -E -s "$HARNESS_DIR/_guard.py" fingerprint 2>/dev/null; }
# Index flags hide edits from git status and the fingerprint (issue #55).
index_flags_clear() {
  local flags
  flags="$(git ls-files -v 2>&1)" || return 1
  ! printf '%s\n' "$flags" | grep -E '^([a-z]|S)' >/dev/null
}
run() {
  if [ -n "${HARNESS_CHECK_CMD+set}" ]; then
    "${ENVCMD[@]}" bash -c "$HARNESS_CHECK_CMD" </dev/null
  else
    "${ENVCMD[@]}" make check </dev/null
  fi
}

# The environment half of the record and the saved output (_green_seal.py), always read in
# the environment as it is here: the per-run paths added below are not part of it.
SEAL_ENV=("${ENVCMD[@]}")
green_seal() { "${SEAL_ENV[@]}" python3 -E -s "$HARNESS_DIR/_green_seal.py" "$@" 2>/dev/null; }
# This run may leave, or take, a reusable green check: the default command, nothing
# assumed or excluded, and no startup hook (git may ignore it, so no record describes it;
# the other findings are of the tree, or of variables dropped here: the same every time).
reusable() {
  [ "$RECORD" = 1 ] && [ -z "${HARNESS_CHECK_CMD+set}" ] && [ -z "$ASSUME" ] &&
    [ -z "${HARNESS_EXPECT_RED:-}" ] && [ "$STARTUP" = 0 ]
}

before=""; before_env=""
if [ "$RECORD" = 1 ]; then
  # The fingerprint hashes the toolkit's bytecode too, and Python writes a missing .pyc
  # on first import: one compiled during the check (a cold cache, the first run after a
  # toolkit update) would void the record, or a later reader would no longer match it.
  # Compile the toolkit up front so the cache is complete; best effort (read-only: then
  # no import writes either). It covers this python3 at its default optimisation: the
  # one the harness scripts run with; another interpreter or -O may still add a .pyc.
  "${ENVCMD[@]}" python3 -E -s -m compileall -q -l "$HARNESS_DIR" >/dev/null 2>&1 || true
  before="$(fingerprint)" || before=""
  if reusable; then before_env="$(green_seal env)" || before_env=""; fi
fi

# ── reuse ────────────────────────────────────────────────────────────────────
# The output of the green run of exactly this state, into file $1; exit 1 in any doubt.
saved_green_run() {
  [ "$REUSE" = 1 ] && [ -z "${HARNESS_FRESH_CHECK:-}" ] && reusable || return 1
  [ -n "$before" ] && [ -n "$before_env" ] && [ -f "$GREEN_RECORD" ] || return 1
  printf '%s' "$before" | cmp -s - "$GREEN_RECORD" && index_flags_clear || return 1
  green_seal read "$before" "$before_env" >"$1"
}
if [ "$REUSE" = 1 ] && SAVED="$(mktemp "${TMPDIR:-/tmp}/run-check-reuse.XXXXXX")"; then
  if saved_green_run "$SAVED"; then
    _said="$(ok "reused the green record: make check already passed on this exact tree and" \
      "environment, so it was not run again (HARNESS_FRESH_CHECK=1 forces a run)")"
    # A log that cannot take the whole output is no evidence: then the check runs.
    if [ -z "$LOG" ]; then
      printf '%s\n' "$_said"; cat -- "$SAVED"; rm -f -- "$SAVED"; exit 0
    elif printf '%s\n' "$_said" 2>/dev/null >>"$LOG" && cat -- "$SAVED" 2>/dev/null >>"$LOG"; then
      printf '%s\n' "$_said"; rm -f -- "$SAVED"; exit 0
    fi
  fi
  rm -f -- "$SAVED"
fi

# Oracle execution evidence (issue #65, I4b, WARN): pytest writes node-level results
# (junit xunit1) and the C template a run log; _oracle.py checks every sealed oracle
# of a live leaf ran (done: passed, not skipped). Set after the CLEAN_ENV drops, so an
# inherited PYTEST_ADDOPTS never reaches the check. Inactive without the I4 baseline.
# Instrumented only once the I4 baseline is sealed: before that the check runs exactly
# as it did. The junit path is quoted for pytest's shlex split (spaces in TMPDIR).
EVID=""
if [ -f progress/oracle_baseline.json ] && [ -f progress/oracle_baseline.sha256 ]; then
  # Best effort: without a temp dir or the quoting the check runs uninstrumented and
  # the evidence step reports "cannot establish".
  if EVID="$(mktemp -d "${TMPDIR:-/tmp}/run-check-oracle.XXXXXX" 2>/dev/null)" &&
      [ -d "$EVID" ] &&
      _q="$(python3 -E -s -c 'import shlex,sys; print(shlex.quote(sys.argv[1]))' \
        "$EVID/junit.xml")" && [ -n "$_q" ]; then
    ENVCMD+=(PYTEST_ADDOPTS="--junitxml=$_q -o junit_family=xunit1"
      HARNESS_ORACLE_CLOG="$EVID/c.log")
  else
    [ -z "$EVID" ] || [ ! -d "$EVID" ] || rm -rf -- "$EVID"
    EVID=""
  fi
  unset _q
fi
# The re-gate's expected-red set is never taken from the environment here: the gate's
# third run (review_with_codex.sh) passes its validated set to _oracle.py itself.
if [ -n "${HARNESS_EXPECT_RED:-}" ]; then
  warn "run_check: HARNESS_EXPECT_RED is set: ignored for the oracle evidence (only the" \
    "gate's third run omits its validated set) — fix: unset HARNESS_EXPECT_RED" >&2
fi
oracle_evidence() {
  local args=()
  if [ -n "$EVID" ]; then
    [ -f "$EVID/junit.xml" ] && args+=(--junit "$EVID/junit.xml")
    [ -f "$EVID/c.log" ] && args+=(--clog "$EVID/c.log")
  fi
  "${ENVCMD[@]}" python3 -E -s "$HARNESS_DIR/_oracle.py" evidence "${args[@]}" 2>&1
}

# Without --log, a copy of the output is kept for the saved run.
CAPTURE=""
if [ -n "$LOG" ]; then
  run >>"$LOG" 2>&1; rc=$?
elif [ -n "$before_env" ] && CAPTURE="$(mktemp "${TMPDIR:-/tmp}/run-check-out.XXXXXX")"; then
  run 2>&1 | tee -- "$CAPTURE"; _rcs=("${PIPESTATUS[@]}")
  rc=${_rcs[0]}
  [ "${_rcs[1]}" -eq 0 ] || before_env=""  # an incomplete copy is not the output
else
  run; rc=$?
fi
_ev="$(oracle_evidence)" || before_env=""
# An oracle that nobody can show ran: green, but no later step may take this run as its
# own evidence.
[[ "$_ev" != *"[WARN]"* ]] || before_env=""
[ -z "$EVID" ] || rm -rf -- "$EVID"
if [ -n "$_ev" ]; then
  if [ -n "$LOG" ]; then
    printf '%s\n' "$_ev" >>"$LOG"
    printf '%s\n' "$_ev" | grep '\[WARN\]' >&2
  else
    printf '%s\n' "$_ev" >&2
    [ -z "$CAPTURE" ] || printf '%s\n' "$_ev" >>"$CAPTURE"
  fi
fi
unset _ev
# Verification contract (issue #66, I5, WARN): the lint/type/build config graph vs the
# sealed I5 baseline. Always runs, whatever HARNESS_CHECK_CMD says; the check's own
# environment, so an inherited CC or EXTRA_CFLAGS is seen as make would see it.
_ct="$("${ENVCMD[@]}" python3 -E -s "$HARNESS_DIR/_contract.py" check 2>&1)" || before_env=""
if [ -n "$_ct" ]; then
  if [ -n "$LOG" ]; then
    printf '%s\n' "$_ct" >>"$LOG"
    printf '%s\n' "$_ct" | grep '\[WARN\]' >&2
  else
    printf '%s\n' "$_ct" >&2
    [ -z "$CAPTURE" ] || printf '%s\n' "$_ct" >>"$CAPTURE"
  fi
fi
unset _ct
if [ "$RECORD" = 1 ] && [ -n "$GREEN_RECORD" ]; then
  after="$(fingerprint)" || after=""
  if [ "$rc" -eq 0 ] && [ -z "${HARNESS_CHECK_CMD+set}" ] && [ -z "$ASSUME" ] &&
      [ -z "${HARNESS_EXPECT_RED:-}" ] &&
      [ -n "$before" ] && [ "$before" = "$after" ] && index_flags_clear; then
    printf '%s' "$after" >"$GREEN_RECORD" ||
      warn "could not write the green record $GREEN_RECORD" >&2
    # Its output too, if the environment held still; without it nothing is reused.
    if [ -z "$before_env" ] || [ ! -f "${LOG:-$CAPTURE}" ] ||
        [ "$(green_seal env)" != "$before_env" ] ||
        ! green_seal write "$after" "$before_env" "${LOG:-$CAPTURE}"; then
      rm -f -- "$GREEN_LOG"
    fi
  else
    rm -f -- "$GREEN_RECORD" "$GREEN_LOG"
  fi
elif [ "$rc" -ne 0 ] && [ -n "$GREEN_RECORD" ] && [ -z "${HARNESS_CHECK_CMD+set}" ] &&
    [ -z "$ASSUME" ] && [ -z "${HARNESS_EXPECT_RED:-}" ]; then
  rm -f -- "$GREEN_RECORD" "$GREEN_LOG"  # the check itself was red: no green stands
fi
[ -z "$CAPTURE" ] || rm -f -- "$CAPTURE"
exit "$rc"

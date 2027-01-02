#!/usr/bin/env bash
# PreToolUse hook (matcher: Read|Grep|Glob; for Bash the same rule is in guard_bash.sh).
# One rule: the checks of the toolkit (codex/checks/) are only for Codex, so no call of
# Claude in an installed project may reach them, by any path. It never allows what another
# hook or a permission refuses.
# The decision logic lives in _read_guard.py.
set -uo pipefail

# Fail closed (I9): Claude Code only blocks a PreToolUse call on exit 2, so every
# other failure (python3 missing, import/syntax error, signal) is mapped to exit 2.
# settings.json also sets onFailure: "block" for failures before this script runs.
HOOK="guard_read.sh"
if ! HARNESS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; then
  echo "BLOCKED: harness hook $HOOK cannot resolve its directory. Report it; do not work around it." >&2
  exit 2
fi
python3 "$HARNESS_DIR/_read_guard.py"
rc=$?
if [ "$rc" -ne 0 ] && [ "$rc" -ne 2 ]; then
  echo "BLOCKED: harness hook $HOOK failed (exit $rc). Report it; do not work around it." >&2
  exit 2
fi
exit "$rc"

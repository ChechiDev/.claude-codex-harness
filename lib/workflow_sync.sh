#!/usr/bin/env bash
# SessionStart hook (issue #137): keeps .harness/WORKFLOW.md, the copy of the workflow
# rules that CLAUDE.md imports, equal to the toolkit's. Claude Code does not load the
# import through the harness/ link: that file is outside the project.
#   - Equal already: it writes and says nothing.
#   - CLAUDE.md does not import the copy (a project not migrated): it writes nothing.
#   - What it prints goes into the session: which file to read when the rules may have
#     loaded late (a `claude -p` run may read CLAUDE.md before this hook) or not at all.
# NEVER blocks (always exit 0): `make check` warns about what it could not do. Also by hand:
#   bash harness/workflow_sync.sh
set -uo pipefail
HARNESS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$PWD}"
[ -t 0 ] || cat >/dev/null  # the payload is not needed

python3 "$HARNESS_DIR/_upgrade.py" sync-workflow "$PROJECT_DIR" 2>&1 ||
  echo "[harness] the workflow rules were not checked: read harness/WORKFLOW.md"
exit 0

#!/usr/bin/env bash
# install.sh — installs the harness onto a target project (Model B).
#
#   install.sh <project-path> [--force] [--python <package-name>] [--src-dirs a,b]
#   install.sh <project-path> --migrate [--apply] [--yes]   (existing project, see below)
#   install.sh <project-path> --rollback <migration> [--apply] [--yes]
#   install.sh <project-path> --changelog [--apply] [--yes]  (activate the changelog)
#   install.sh <project-path> --link                         (link a clone: make harness-link)
#   install.sh <project-path> --migrate-links [--apply] [--yes]  (portable links, once)
#   install.sh <project-path> --migrate-skills [--undo] [--apply] [--yes]  (one link per skill)
#
# --python delegates to lib/scaffold_python.sh (minimal Python layer) so the
# project runs `make check` green without manual pyproject editing. install.sh
# itself stays harness-only; the Python logic lives in its own script.
#
# SYMLINK (generic, updated via `git pull` in the toolkit). Relative, so they are the
# same in every clone, through one machine-local anchor ignored by git:
#   <target>/.harness/toolkit      -> <toolkit>   (this machine only)
#   <target>/.claude/agents        -> ../.harness/toolkit/agents
#   <target>/.claude/codex         -> ../.harness/toolkit/codex
#   <target>/.claude/skills        -> ../.harness/toolkit/skills
#   <target>/.claude/settings.json -> ../.harness/toolkit/settings.json
#   <target>/harness               -> .harness/toolkit/lib
# If the target's harness.toml already chooses packs ([standards]), .claude/skills is a
# folder with one link per skill and per pack, and each pack has a generated notice in
# .claude/rules/ (lib/_skill_links.py). An existing single link is not converted here:
# --migrate-skills does it once the project chooses packs, and --undo puts the single link
# back (lib/_migrate_skills.py): a dry-run unless --apply, human-only, whole or not at all.
# --link (make harness-link) links one clone on this machine: the anchor and any link
# git does not track, kept out of git; nothing else (lib/_upgrade.py link). A project
# whose links were versioned with absolute paths (installed before) moves to this
# shape once with --migrate-links: a dry-run unless --apply, human-only; then commit.
#
# COPY (customizable per project, NOT overwritten unless --force):
#   CLAUDE.md AGENTS.md Makefile CHECKPOINTS.md docs/ progress/
#
# SYNCED COPY (this machine only, out of git): .harness/WORKFLOW.md, the workflow rules
# that CLAUDE.md imports. Claude Code does not load an import through the harness/ link
# (the file is outside the project), so each clone has a real copy; the SessionStart hook
# (lib/workflow_sync.sh) keeps it equal to lib/WORKFLOW.md. Only where CLAUDE.md imports
# it: a project installed before it changes nothing until --migrate.
#
# LOCAL SETTINGS (this machine only, out of git): .claude/settings.local.json gets two
# Read(...) rules, this toolkit's skills/ and packs/, after what it has, and they are shown
# (lib/_read_rules.py). --link adds them too.
#
# GENERATED (never copied): feature_list.json is produced from docs/plan/.
#
# CHANGELOG (docs/design/releases.md): a new install (the harness never installed
# there) also gets CHANGELOG.md, changelog.d/README.md, docs/releases.md and the
# activation record .harness/changelog.json. They belong to the project: never
# overwritten, not even with --force, and not managed in MANIFEST.toml. A started
# project activates it with --changelog: dry-run (the plan) unless --apply; with
# --apply it confirms, works in a temporary worktree of the base branch (branch,
# files, commit, PR) and merges only with every check green; --yes asks nothing.
# Relaunchable. Human-only (lib/_changelog.py activate): --apply runs only from a
# terminal outside an agent session, --yes included.
#
# SHARED through the harness/ symlink: the harness Make targets (lib/harness.mk,
# included by the copied Makefile) and the workflow rules (lib/WORKFLOW.md, through the
# synced copy above), so a change there reaches every project.
# --migrate moves a project installed before that to this shape: it drops the
# harness targets copied into its Makefile (only when unchanged), adds the include
# and the import, and verifies the result (lib/_upgrade.py). It is a dry-run (diff
# only) unless --apply; it never creates, deletes or retargets a link (the links
# must already be right); an applied migration is all-or-nothing, backed up under
# .harness/migrations/, and undone with --rollback <migration>. Human-only.
# Idempotent; a customised harness target stops it untouched.
#
# --src-dirs writes harness.toml ([scope] src_dirs) for code outside src/.
# Inside an existing repo (history, or a monorepo subdir) nothing is committed
# and the symlinks and the anchor are excluded via .git/info/exclude.
set -euo pipefail

TOOLKIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

DEST="${1:-}"; shift || true
FORCE=0
MIGRATE=0
CHANGELOG=0
LINK=0
MIGRATE_LINKS=0
MIGRATE_SKILLS=0
UNDO=0
ROLLBACK=""
APPLY=()          # --apply / --yes, passed to lib/_upgrade.py
TPL_LANG="python"   # template set (python | c). Not LANG: that is the exported locale.
PYPKG=""            # --python <pkg>: scaffold a Python layer (implies lang=python)
CNAME=""            # --c <name>:     scaffold a C layer       (implies lang=c)
SRC_DIRS=""         # --src-dirs a,b: production-code dirs when they are not src/
while [ $# -gt 0 ]; do
  case "$1" in
    --force)  FORCE=1 ;;
    --migrate) MIGRATE=1 ;;
    --changelog) CHANGELOG=1 ;;
    --link) LINK=1 ;;
    --migrate-links) MIGRATE_LINKS=1 ;;
    --migrate-skills) MIGRATE_SKILLS=1 ;;
    --undo) UNDO=1 ;;
    --rollback) shift; ROLLBACK="${1:-}"
      [ -n "$ROLLBACK" ] || { echo "error: --rollback needs a migration id" >&2; exit 2; } ;;
    --apply|--yes) APPLY+=("$1") ;;
    --lang)   shift; TPL_LANG="${1:-}" ;;
    --python) shift; PYPKG="${1:-}"; TPL_LANG="python" ;;
    --c)      shift; CNAME="${1:-}"; TPL_LANG="c" ;;
    --src-dirs) shift; SRC_DIRS="${1-}"
      # Root-relative dirs only: no absolute paths, no .., no quoting tricks.
      if ! printf '%s' "$SRC_DIRS" | grep -qE '^[A-Za-z0-9_][A-Za-z0-9_./-]*(,[A-Za-z0-9_][A-Za-z0-9_./-]*)*$' ||
         printf '%s' ",$SRC_DIRS," | grep -qE '(^|[,/])\.\.([,/]|$)'; then
        echo "error: --src-dirs needs comma-separated project-relative dirs (got '$SRC_DIRS')" >&2; exit 2
      fi ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift || true
done
if [ -z "$DEST" ]; then
  echo "usage: install.sh <project-path> [--force] [--lang python|c] [--python <pkg> | --c <name>] [--src-dirs a,b]" >&2; exit 2
fi
case "$TPL_LANG" in python|c) ;; *) echo "error: --lang must be python or c" >&2; exit 2 ;; esac
for v in "$PYPKG" "$CNAME"; do
  case "$v" in --*) echo "error: --python/--c needs a name argument" >&2; exit 2 ;; esac
done
if [ "$UNDO" -eq 1 ] && [ "$MIGRATE_SKILLS" -eq 0 ]; then
  echo "error: --undo only goes with --migrate-skills" >&2; exit 2
fi
# These act on a clone that exists: they never create the dir.
CLONE_MODES=$((LINK + MIGRATE_LINKS + MIGRATE_SKILLS))
if [ "$CLONE_MODES" -gt 0 ] && [ ! -d "$DEST" ]; then
  echo "error: $DEST is not a directory (--link / --migrate-links / --migrate-skills need the project's clone)" >&2; exit 2
fi
# Template set: Python uses templates/, C uses templates-c/.
TPLSUB="templates"; [ "$TPL_LANG" = "c" ] && TPLSUB="templates-c"
mkdir -p "$DEST"
DEST="$(cd "$DEST" && pwd)"

if [ "$TOOLKIT" = "$DEST" ]; then
  echo "error: the target cannot be the toolkit itself" >&2; exit 2
fi

# --- Migration / rollback of an existing project: no link, copy or commit step runs ---
MODES=$((MIGRATE + CHANGELOG + CLONE_MODES))
if [ "$MODES" -gt 1 ] || { [ -n "$ROLLBACK" ] && [ "$MODES" -gt 0 ]; }; then
  echo "error: --migrate, --rollback, --changelog, --link, --migrate-links and --migrate-skills are exclusive" >&2; exit 2
fi
if [ "${#APPLY[@]}" -gt 0 ] && [ $((MIGRATE + CHANGELOG + MIGRATE_LINKS + MIGRATE_SKILLS)) -eq 0 ] && [ -z "$ROLLBACK" ]; then
  echo "error: --apply/--yes only go with --migrate, --rollback, --changelog, --migrate-links or --migrate-skills" >&2; exit 2
fi
if [ "$CLONE_MODES" -gt 0 ]; then
  if [ "$FORCE" -eq 1 ] || [ -n "$PYPKG$CNAME$SRC_DIRS" ] || [ "$TPL_LANG" != python ]; then
    echo "error: --link, --migrate-links and --migrate-skills take no other option (but --apply/--yes)" >&2; exit 2
  fi
fi
if [ "$LINK" -eq 1 ]; then
  exec python3 "$TOOLKIT/lib/_upgrade.py" link "$DEST"
fi
if [ "$MIGRATE_LINKS" -eq 1 ]; then
  exec python3 "$TOOLKIT/lib/_upgrade.py" migrate-links "$DEST" "${APPLY[@]}"
fi
if [ "$MIGRATE_SKILLS" -eq 1 ]; then
  STEP=convert; [ "$UNDO" -eq 1 ] && STEP=undo
  exec python3 "$TOOLKIT/lib/_migrate_skills.py" "$STEP" "$DEST" "${APPLY[@]}"
fi
if [ "$CHANGELOG" -eq 1 ]; then
  exec python3 "$TOOLKIT/lib/_changelog.py" activate "$DEST" "${APPLY[@]}"
fi
if [ "$MIGRATE" -eq 1 ]; then
  exec python3 "$TOOLKIT/lib/_upgrade.py" migrate "$DEST" "${APPLY[@]}"
fi
if [ -n "$ROLLBACK" ]; then
  exec python3 "$TOOLKIT/lib/_upgrade.py" rollback "$DEST" "$ROLLBACK" "${APPLY[@]}"
fi

. "$TOOLKIT/lib/_colors.sh"
# Output: one line per step (items collected, printed together).
COPIED=(); KEPT=()

copy() {  # copy <path-in-template-set> <path-in-dest>
  local src="$TOOLKIT/$TPLSUB/$1" dest="$DEST/$2"
  mkdir -p "$(dirname "$dest")"
  if [ -e "$dest" ] && [ "$FORCE" -ne 1 ]; then KEPT+=("$2"); return; fi
  cp -R "$src" "$dest"
  COPIED+=("$2")
}

echo "Installing harness ($TPL_LANG) into $DEST"

# A new install (the harness was never installed here) starts with the changelog
# activated; an existing one is activated only by the human (--changelog).
# Harness-owned evidence only: its record, its generated plan, its link, or its
# docs/plan/PLAN.md + progress/current.md pair (a project's own docs/plan/ is not).
FRESH=1
for f in .harness/templates.json feature_list.json harness; do
  { [ -e "$DEST/$f" ] || [ -L "$DEST/$f" ]; } && FRESH=0
done
[ -e "$DEST/docs/plan/PLAN.md" ] && [ -e "$DEST/progress/current.md" ] && FRESH=0

# --- Symlinks (generic; relative, through the machine-local anchor) ---
python3 "$TOOLKIT/lib/_upgrade.py" link "$DEST" --installer
row "$GREEN" "[symlink]" ".claude/agents .claude/codex .claude/skills .claude/settings.json harness (via .harness/toolkit)"

# --- Copies (customizable) ---
copy CLAUDE.md          CLAUDE.md
copy AGENTS.md          AGENTS.md
copy Makefile           Makefile
copy CHECKPOINTS.md     CHECKPOINTS.md
copy docs               docs
copy progress           progress
# --src-dirs: the human-owned scope config (Claude's guards never let it edit it).
if [ -n "$SRC_DIRS" ]; then
  if [ -e "$DEST/harness.toml" ] && [ "$FORCE" -ne 1 ]; then
    KEPT+=("harness.toml")
  else
    toml="$(printf '%s' "$SRC_DIRS" | sed 's/,/", "/g')"
    printf '[scope]\nsrc_dirs = ["%s"]\n' "$toml" > "$DEST/harness.toml"
    COPIED+=("harness.toml")
  fi
fi
# Versions of the harness-managed copied files (lib/_templates.py, M0a).
python3 "$TOOLKIT/lib/_upgrade.py" register "$DEST" "$TPLSUB"
COPIED+=(".harness/templates.json")
# The changelog (project-owned, never overwritten): new installs only.
if [ "$FRESH" -eq 1 ]; then
  read -r -a CHANGELOG_FILES <<<"$(python3 "$TOOLKIT/lib/_changelog.py" install "$DEST" "$TPLSUB")"
  COPIED+=("${CHANGELOG_FILES[@]}")
fi
[ ${#COPIED[@]} -gt 0 ] && row "$GREEN" "[copy]" "${COPIED[*]}"
[ ${#KEPT[@]} -gt 0 ] && row "$ORANGE" "[SKIP]" "${KEPT[*]} (exist; --force to overwrite)"

# --- Language layer (delegated; keeps install.sh harness-only) ---
SCAFFOLD_ARGS=(); [ "$FORCE" -eq 1 ] && SCAFFOLD_ARGS=(--force)
if [ -n "$PYPKG" ]; then
  bash "$TOOLKIT/lib/scaffold_python.sh" "$DEST" "$PYPKG" "${SCAFFOLD_ARGS[@]}"
fi
if [ -n "$CNAME" ]; then
  bash "$TOOLKIT/lib/scaffold_c.sh" "$DEST" "$CNAME" "${SCAFFOLD_ARGS[@]}"
fi

# --- Generated (derived from docs/plan/; a fresh install has an empty plan) ---
( cd "$DEST" && python3 "$TOOLKIT/lib/sync_plan.py" >/dev/null )

# --- .gitignore: secrets and build artifacts never reach a commit ---
# Migration backups and the toolkit anchor are machine-local (M0a, portable links).
IGNORES=(.env .harness/migrations/ .harness/toolkit)
if [ "$TPL_LANG" = "c" ]; then
  IGNORES+=("*.o" "*.bin")
else
  IGNORES+=(.venv/ __pycache__/ .pytest_cache/ .mypy_cache/ .ruff_cache/ "pyproject.toml.bak.*"
            .coverage ".coverage.*" coverage.xml htmlcov/)
fi
# A new install ignores the synced copy here; an existing project's .gitignore is not
# edited for it (parallel-start refuses a worktree that changes): sync-workflow uses
# .git/info/exclude there.
# The local settings have this machine's path to the toolkit (below): the same.
[ "$FRESH" -eq 1 ] && IGNORES+=(.harness/WORKFLOW.md .claude/settings.local.json)
touch "$DEST/.gitignore"
# A last line without its newline would swallow the first appended entry.
[ -s "$DEST/.gitignore" ] && [ -n "$(tail -c 1 "$DEST/.gitignore")" ] && printf '\n' >> "$DEST/.gitignore"
for entry in "${IGNORES[@]}"; do
  grep -qxF -- "$entry" "$DEST/.gitignore" || printf '%s\n' "$entry" >> "$DEST/.gitignore"
done
row "$GREEN" "[gen]" "feature_list.json .gitignore"

# --- The copy of the workflow rules that CLAUDE.md imports (now that git ignores it) ---
python3 "$TOOLKIT/lib/_upgrade.py" sync-workflow "$DEST" --installer

# --- Python deps (before the root commit, so uv.lock is part of it) ---
CHECK=1
if [ "$TPL_LANG" = "python" ]; then
  if [ ! -f "$DEST/pyproject.toml" ]; then
    CHECK=0
  elif out="$(cd "$DEST" && uv sync --all-groups --quiet 2>&1)"; then
    row "$GREEN" "[uv]" "uv sync --all-groups"
  else
    printf '%s\n' "$out"
    row "$RED" "[FAIL]" "uv sync --all-groups"
    exit 1
  fi
fi

# --- Git base: root commit on main + setup branch (fresh repos only) ---
# The harness needs a base commit: the src/ scope backstop diffs against HEAD and
# every subtask branches from main. Existing history is never touched, and a
# project inside another repo (a monorepo subdir) never gets a nested one.
DEST_REAL="$(cd "$DEST" && pwd -P)"
TOP="$(git -C "$DEST" rev-parse --show-toplevel 2>/dev/null || true)"
[ -n "$TOP" ] || { git init -q -b main "$DEST"; TOP="$DEST_REAL"; }
SETUP_BRANCH="chore/project-setup"
GIT_KEPT=0
INNER=0; [ "$TOP" = "$DEST_REAL" ] || INNER=1
exclude_symlinks() {  # machine-local links: kept out of a shared repo, locally only
  local rel="${DEST_REAL#"$TOP"}" file entry entries
  file="$(git -C "$DEST" rev-parse --git-path info/exclude)"
  case "$file" in /*) ;; *) file="$DEST_REAL/$file" ;; esac
  mkdir -p "$(dirname "$file")"; touch "$file"
  entries="$(python3 "$TOOLKIT/lib/_upgrade.py" local-entries "$DEST")"
  for entry in $entries; do
    grep -qxF -- "$rel/$entry" "$file" || printf '%s\n' "$rel/$entry" >> "$file"
  done
  python3 "$TOOLKIT/lib/_upgrade.py" unshared "$DEST"
}
git_identity() {  # name + email from env or config; never guessed
  local name="${GIT_AUTHOR_NAME:-$(git -C "$DEST" config user.name || true)}"
  local email="${GIT_AUTHOR_EMAIL:-$(git -C "$DEST" config user.email || true)}"
  [ -n "$name" ] && [ -n "$email" ]
}
# The anchor is this machine's: git must ignore it before anything is committed.
if ! (cd "$DEST" && git check-ignore -q .harness/toolkit); then
  row "$RED" "[FAIL]" ".harness/toolkit is not ignored by git (an ignore rule re-includes it): drop that rule, then re-run"
  exit 1
fi
# Claude may read, never write, the toolkit's skills and packs. Once there is a repository,
# and before the root commit: the file has this machine's path, and git must ignore it.
python3 "$TOOLKIT/lib/_upgrade.py" allow-reading "$DEST"
if git -C "$DEST" rev-parse -q --verify HEAD >/dev/null; then
  GIT_KEPT=1
  exclude_symlinks
  row "$ORANGE" "[git]" "existing history kept · harness symlinks excluded locally (.git/info/exclude; version them to share)"
elif [ "$INNER" -eq 1 ]; then
  exclude_symlinks
  row "$ORANGE" "[git]" "inside an existing repo ($TOP) with no commits: no commit made"
elif ! git_identity; then
  row "$ORANGE" "[git]" "no git identity (user.name/user.email): root commit skipped"
else
  git -C "$DEST" symbolic-ref HEAD refs/heads/main
  # Never the local settings nor what a killed write left of them, whatever the ignore rules
  # say: this machine's path, and secrets. (git refuses to exclude what it already ignores.)
  ADD=(.)
  LOCAL_FILES=(.claude/settings.local.json .claude/.settings.local.json.tmp)
  for f in "${LOCAL_FILES[@]}"; do
    if [ -e "$DEST/$f" ] && ! git -C "$DEST" check-ignore -q -- "$f"; then ADD+=(":(exclude)$f"); fi
  done
  git -C "$DEST" add -A -- "${ADD[@]}"
  git -C "$DEST" rm -qf --cached --ignore-unmatch -- "${LOCAL_FILES[@]}"  # staged before
  if git -C "$DEST" commit -q -m "chore: install harness"; then
    git -C "$DEST" switch -q -c "$SETUP_BRANCH"
    row "$GREEN" "[git]" "root commit on main · on $SETUP_BRANCH"
    python3 "$TOOLKIT/lib/_upgrade.py" unshared "$DEST"
  else
    row "$ORANGE" "[git]" "git commit failed: root commit skipped"
  fi
fi

# --- Machine-level config (idempotent; links ~/.claude into the toolkit) ---
bash "$TOOLKIT/link-global.sh" --quiet

# --- Final gate: the project must start green ---
if [ "$CHECK" -eq 0 ]; then
  row "$ORANGE" "[SKIP]" "make check: no pyproject.toml (use --python <pkg>)"
  exit 0
fi
# Captured to stay quiet when green; colors kept if it is replayed on a terminal.
REPLAY_COLOR=""; [ -t 1 ] && [ -z "${NO_COLOR:-}" ] && REPLAY_COLOR=1
if out="$(cd "$DEST" && FORCE_COLOR="$REPLAY_COLOR" make -s --no-print-directory check 2>&1)"; then
  row "$GREEN" "[OK]" "harness ready · make check green"
else
  printf '%s\n' "$out"
  hint=""; [ "$GIT_KEPT" -eq 1 ] && hint="; uncommitted install files count as changes: commit them"
  row "$RED" "[FAIL]" "harness installed but make check is red (output above)$hint"
  exit 1
fi

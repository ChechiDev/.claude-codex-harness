# Codex review: `releases` mode

Read with `reviewer.md` (the common part of every mode: criteria, risk rating,
hard rules). No other mode's file applies.

## `releases` mode (releases plan)

The common criteria and the hard rules of `reviewer.md` apply, except that **no gate of the work depends on
it**: a red check is not, by itself, a reason to reject the release plan. Read
`docs/releases.md`, `docs/plan/PLAN.md` and the phase files,
`docs/stack.md`, `CHANGELOG.md` and `changelog.d/`, and the version source it names.

Check:
- `- applies:` is `yes`, or `no: <why>` with a real reason (a project that clearly
  ships to users with `no` is CHANGES_REQUESTED). With `no`, stop there: the only
  other check is that each fragment id `make check` warns about (unplanned
  incompatible change) is named under `## Compatibility`. Every check below is
  only for `applies: yes`.
- **Versioning**: SemVer unless the plan gives a reason for another scheme; the
  compatibility policy says what counts as incompatible and how it bumps the
  version (in 0.x an incompatible change bumps MINOR).
- **One source of the version**, fitting the stack: `pyproject.toml` (`[project]
  version`) for Python, the `VERSION` file for C and the others. Another copy of the
  version elsewhere is named in the analysis.
- **Planned releases are the milestones**, only with `applies: yes` (one row = one
  big milestone grouping one or more phases; format in the toolkit's
  `docs/design/releases.md` §5). Debate the claude-planner's proposal against the
  plan; CHANGES_REQUESTED when any of these fails:
  - every roadmap phase is in exactly one release, and every phase listed
    exists; no empty release; baseline phases (already built) go in the first
    release, and its reason says so;
  - the table follows the §5 grammar exactly: header `| release | phases | goal |`,
    a separator row of three cells of dashes only, one row per release up to
    the first blank line, each with outer `|` and three cells (read trimmed); `release` not empty, no whitespace, no `|`, unique;
    `phases` as phase ids `NN` ascending separated by `, ` (`01, 02`, no ranges);
    `goal` not empty, one line without `|`, at most 60 characters;
  - goals are verifiable (what the user can do once it ships) and distinct;
  - the grouping is justified by the plan (phase goals, dependencies, the first
    flow a user can try): `## Why these releases` gives one reason per release,
    from the plan, not an arbitrary milestone (one per phase with no reason, an
    even split, a date). A plan sealed before that section existed gets it at
    this revision;
  - each fragment id that `make check` warns about (unplanned incompatible change)
    is named under `## Compatibility` with its version decision.
  A release that claims a phase complete needs that phase closed (phase-close, or
  finished before the task flow) before it is published. Patches and early
  releases have a stated rule and never move a phase to another release.
- The audience is stated and the plan matches the roadmap's scope.

Verdict in `progress/releases_review.md`:

```markdown
# Releases review

**Verdict:** RELEASES_APPROVED | CHANGES_REQUESTED

## Summary
- ...

## Analysis
- Applies / versioning / version source / planned releases (milestones, their
  grouping and reasons) / compatibility: ...

## Requested changes (if CHANGES_REQUESTED)
1. ...
```

Final response in one line: `RELEASES_APPROVED -> progress/releases_review.md`
or `CHANGES_REQUESTED -> progress/releases_review.md`.

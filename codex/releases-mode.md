# Codex review: `releases` mode

Read with `reviewer.md` (the common part of every mode: criteria, risk rating,
hard rules). No other mode's file applies.

## `releases` mode (releases plan)

The common criteria and the hard rules of `reviewer.md` apply, except that **no gate of the work depends on
it**: a red check is not, by itself, a reason to reject the release plan. Read
`docs/releases.md`, `docs/plan/PLAN.md` and the phase files,
`docs/stack.md`, `CHANGELOG.md` and `changelog.d/`, and the version source it names.

Check:
- `- applies:` is `yes`, or `no: <why>` with a real reason (then nothing else is
  needed; a project that clearly ships to users with `no` is CHANGES_REQUESTED).
- **Versioning**: SemVer unless the plan gives a reason for another scheme; the
  compatibility policy says what counts as incompatible and how it bumps the
  version (in 0.x an incompatible change bumps MINOR).
- **One source of the version**, fitting the stack: `pyproject.toml` (`[project]
  version`) for Python, the `VERSION` file for C and the others. Another copy of the
  version elsewhere is named in the analysis.
- **Planned releases** map to roadmap phases that exist (phases mark *planned*
  releases, they are not mandatory); a release that declares it completes a phase
  needs that phase's phase-close before it is published. Patches and early releases
  have a stated rule.
- The audience is stated and the plan matches the roadmap's scope.

Verdict in `progress/releases_review.md`:

```markdown
# Releases review

**Verdict:** RELEASES_APPROVED | CHANGES_REQUESTED

## Summary
- ...

## Analysis
- Applies / versioning / version source / planned releases / compatibility: ...

## Requested changes (if CHANGES_REQUESTED)
1. ...
```

Final response in one line: `RELEASES_APPROVED -> progress/releases_review.md`
or `CHANGES_REQUESTED -> progress/releases_review.md`.

# Codex review: `code` mode

Read with `reviewer.md` (the common part of every mode: criteria, risk rating,
hard rules). No other mode's file applies.

## `code` mode

Input: the files changed by the implementer (see `progress/impl_<N.M.K>.md`).

1. Read the harness check (exit code and log in the prompt). If it is not 0 →
   `CHANGES_REQUESTED` citing the failure, no further analysis.
2. Review each file against the common criteria. Are the unit tests real or trivial?
   Check **DRY/SOLID** actively (duplicated or misplaced logic → `CHANGES_REQUESTED`
   citing `file:line`).
3. **Scope check**: the changed **`src/` files** must match the subtask's declared
   `files:` (1-3, or none for a confirmed test-only subtask: then no production file may
   change). Unit tests under `tests/unit/` are expected and not part of the
   declared scope. If the implementation touched **`src/`** files outside the plan
   → `CHANGES_REQUESTED`.
4. **Weakened verification** → `CHANGES_REQUESTED`, citing `file:line`, when the
   diff makes the checks easier to pass instead of making the code correct:
   - existing tests that were deleted, skipped or marked expected-to-fail
     (`skip`, `skipif`, `xfail`, commented out), removed or loosened asserts, or a
     test or production path special-cased to satisfy one input;
   - a new `# type: ignore` or `noqa` (or a C warning pragma) without a stated,
     unavoidable reason.
5. **Verification config out of scope** → `CHANGES_REQUESTED` for any change to
   `conftest.py`, the `[tool.*]` sections of `pyproject.toml` (ruff, mypy, pytest,
   coverage settings) or the `Makefile` that the subtask's spec does not put in
   scope, even when it does not loosen anything.
6. **Stray files**: list any changed or new file that nothing authorizes. Authorized
   are the declared `files:`, its unit tests under `tests/unit/`, the oracles listed
   in an approved `migrates:`, config the spec puts in scope, and the harness's own
   artifacts (`progress/`, the impl report). Anything else (scratch scripts, logs,
   generated output, editor files) → `CHANGES_REQUESTED`.
7. Walk through `CHECKPOINTS.md` marking `[x]`/`[ ]` with a reason.

Verdict in `progress/review_<N.M.K>.md`:

```markdown
# Code review — subtask <N.M.K>

**Verdict:** APPROVED | CHANGES_REQUESTED

## Summary
- 3-5 bullets: the verdict's reasons, most important first.

## Checkpoints
- C1: [x]
- C3: [ ]  ← Reason: src/domain/user.py imports sqlalchemy (violates layers)

## Findings (cite file:line)
1. ...

## Requested changes (if CHANGES_REQUESTED)
1. ...

## Finding → fix (re-review only)
- <finding of the previous round> → fixed at <file:line> | still open
```

Final response in one line: `APPROVED -> progress/review_<N.M.K>.md`
or `CHANGES_REQUESTED -> progress/review_<N.M.K>.md`.

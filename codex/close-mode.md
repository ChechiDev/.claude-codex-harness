# Codex review: `task-close` and `phase-close` modes

Read with `reviewer.md` (the common part of every mode: criteria, risk rating,
hard rules). No other mode's file applies.

## `task-close` and `phase-close` modes

Input: ONLY what the prompt lists (cost limit): the goal (the task in its phase
file; for `phase-close` also the phase goal in `docs/plan/PLAN.md`), every
subtask spec, the `progress/impl_<id>.md` and `progress/review_<id>.md` reports,
and the diff of the close commits (`git show`). Do not read other files.

Check that the delivered work meets the goal and every acceptance criterion.
Write a **traceability matrix**: one row per goal point (split the goal into its
points) and per acceptance criterion of every spec, each with the test that
proves it and its status, `met` or `gap`. For `phase-close`, the points are the
phase goal and the goal of each task. A point with no test, a test that does
not prove it, or work missing from the diff is a `gap`. **Any gap means
`CHANGES_REQUESTED`**; the harness rejects an approval without a matrix or with
a `gap` row.

A red check → `CHANGES_REQUESTED`. Its log, in the prompt, is part of your input: one `gap`
row per failure (the failing test and what broke), and under `## Gaps` the subtask that would
repair it. In a tiered suite (the steps of a subtask run only the tests of its task) this is
where a failure in another zone shows first, and the only gate that runs the `integration` and
`e2e` tests, when the prompt says so. Of those, one that was skipped proves nothing; and one
that failed, or was skipped, only because a service is not running is a `gap` row that names the
service, with no subtask: the human starts it and the gate runs again.

Verdict in `progress/task_close_<N.M>.md` (`progress/phase_close_<NN>.md`):

```markdown
# Task close — task <N.M>        (or: # Phase close — phase <NN>)

**Verdict:** TASK_CLOSE_APPROVED | PHASE_CLOSE_APPROVED | CHANGES_REQUESTED

## Traceability

| Point | Test | Status |
|---|---|---|
| goal: <point> | tests/acceptance/test_1.1.1.py::test_ac1_x | met |
| 1.1.2 AC1: <criterion> | tests/acceptance/test_1.1.2.py::test_ac1_y | met |

## Gaps (if CHANGES_REQUESTED)
1. <point>: what is missing, and the subtask that would cover it
```

Final response in one line: `<TOKEN> -> <verdict file>`.

# Codex review: `phase` mode

Read with `reviewer.md` (the common part of every mode: criteria, risk rating,
hard rules) and, only when the phase has subtask specs, `spec-checks.md` (the
checks of every subtask spec). No other mode's file applies.

## `phase` mode

Input: the phase file `docs/plan/phase-NN-<slug>.md` (its tasks `## N.M`). The
phase breakdown is **tasks only** (issue #62): each task's subtask specs are
written at its kickoff and reviewed by the `task` mode. Only a phase broken down
whole (before the task flow, or re-gated after it) also has every subtask spec in
`docs/plan/phase-NN-<slug>/`; then review them too with `spec-checks.md`.

Check:
- **Tasks**: titles, goals, layers and order; together they deliver the phase
  goal, with no gap and no overlap; each task is one coherent unit of work
  (≈4-5 subtasks) with one goal sentence.
- **Coverage** (with specs): the subtasks deliver each task.
- **Every subtask spec**: the checks of `spec-checks.md` (scope, claims,
  dependencies, acceptance, baseline).
- **Phase discipline**: only this phase is broken down; later phases keep only
  their title + goal.

Verdict in `progress/phase_review_<NN>.md`:

```markdown
# Phase review — phase <NN>

**Verdict:** PHASE_APPROVED | CHANGES_REQUESTED

## Analysis
- Coverage / scope / dependencies / acceptance: ...

## Per subtask
- 1.1.1: ok | <issue>   (baseline: say what in the code proves it)

## Requested changes (if CHANGES_REQUESTED)
1. ...
```

Final response in one line: `PHASE_APPROVED -> progress/phase_review_<NN>.md`
or `CHANGES_REQUESTED -> progress/phase_review_<NN>.md`.

A red check: the re-gate exceptions are in `regate-rules.md`; read it only when
the prompt reports a counterfactual run or lists a changed test configuration.

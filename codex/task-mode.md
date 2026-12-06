# Codex review: `task` mode

Read with `reviewer.md` (the common part of every mode: criteria, risk rating,
hard rules) and `spec-checks.md` (the checks of every subtask spec). No other
mode's file applies.

## `task` mode

Input: the task `## N.M` in the phase file (its goal and layer), the phase goal,
and every subtask spec of this task in `docs/plan/phase-NN-<slug>/<N.M.K>-*.md`.
Earlier tasks are already built: their specs and `progress/task_close_*.md` say
what they delivered.

Check, for every subtask of this task, the checks of `spec-checks.md` (micro-task
scope, refactor and test-only claims, dependencies, acceptance, baseline, and the
changelog declaration), plus:
- **Task coverage**: the subtasks together deliver the task goal; nothing of a
  later task is pulled in.
- **Fit**: the specs build on what the earlier tasks actually delivered.
- **`migrates:`** (sealed oracles of other, usually done, subtasks that a spec of
  this task must rewrite, issue #149): every listed file is a real
  `tests/acceptance/test_<id>.<ext>` sealed today, the change of behaviour that
  forces it is stated in the spec and approved (the phase or this task), and no
  other sealed oracle needs to change. A contradicted criterion with no `migrates:`
  entry → `CHANGES_REQUESTED`. Your approval freezes the lists; the subtask's plan
  gate then rewrites exactly those files.

Verdict in `progress/task_review_<N.M>.md`:

```markdown
# Task review — task <N.M>

**Verdict:** TASK_APPROVED | CHANGES_REQUESTED

## Analysis
- Coverage / fit / scope / dependencies / acceptance / migrates: ...

## Per subtask
- <N.M.K>: ok | <issue>   (baseline: say what in the code proves it)

## Requested changes (if CHANGES_REQUESTED)
1. ...
```

Final response in one line: `TASK_APPROVED -> progress/task_review_<N.M>.md`
or `CHANGES_REQUESTED -> progress/task_review_<N.M>.md`.

A red check: the re-gate exceptions are in `regate-rules.md`; read it only when
the prompt reports a counterfactual run or lists a changed test configuration.

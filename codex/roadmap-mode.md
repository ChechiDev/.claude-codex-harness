# Codex review: `roadmap` mode

Read with `reviewer.md` (the common part of every mode: criteria, risk rating,
hard rules). No other mode's file applies.

## `roadmap` mode

Input: `docs/plan/PLAN.md` (vision, goals, scope, architecture) and the title +
goal of **every** `docs/plan/phase-NN-<slug>.md`. Phases are not broken down yet.

Check:
- **Coverage**: every goal in PLAN.md is delivered by some phase; nothing in the
  phases is outside the stated scope.
- **Order and dependencies**: each phase builds on the previous ones (domain
  before adapters before interfaces, foundations first); no phase needs a later one.
- **Size**: each phase is a coherent, shippable increment — neither a single
  micro-task nor "the whole project".
- **Architecture**: the overview respects the layers in `docs/architecture.md`;
  risky choices (stack, integrations, data) are named, not hidden.

Verdict in `progress/roadmap_review.md`:

```markdown
# Roadmap review

**Verdict:** ROADMAP_APPROVED | CHANGES_REQUESTED

## Analysis
- Coverage / order / size / architecture: ...

## Requested changes (if CHANGES_REQUESTED)
1. ...
```

Final response in one line: `ROADMAP_APPROVED -> progress/roadmap_review.md`
or `CHANGES_REQUESTED -> progress/roadmap_review.md`.

In `roadmap` mode, also read `docs/stack.md` when it exists: the PLAN.md
architecture overview and the phases must build on it, never contradict it.

A red check: the re-gate exceptions are in `regate-rules.md`; read it only when
the prompt reports a counterfactual run or lists a changed test configuration.

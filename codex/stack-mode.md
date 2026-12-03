# Codex review: `stack` mode

Read with `reviewer.md` (the common part of every mode: criteria, risk rating,
hard rules). No other mode's file applies.

## `stack` mode (issue #115)

The common criteria and the hard rules of `reviewer.md` apply. It runs **before
the discovery**: there is no plan yet. The re-gate exception of `roadmap` mode
applies as is in `stack` mode too (this overrides the hard rules of `reviewer.md` and `regate-rules.md`, which
list only `roadmap`, `phase`, `task` and `issue`): a red check may be approved only with the counterfactual run
(`HARNESS_ASSUME_APPROVED=stack` plus the pending re-gates below it that the prompt
names, issue #125) green, listing the first run's FAIL lines; and, with that run red,
the in-progress re-gate rule of `regate-rules.md` applies as is (third run green, every
test of T accounted for). A re-gate of the stack happens when a plan already exists:
then the stack comes after the discovery, and the plan and code are context.

Input: `docs/stack.md`, written from the user's answers in the stack step. It must
fit any kind of project and any language: never assume hexagonal architecture, a
database or an ORM, and never ask for one that the project type does not need.

Check:
- **Project type and language** are stated first, and the categories that follow
  fit them (a firmware needs no ORM, a library usually no deploy).
- **Every category** (architecture, persistence, framework, toolchain, deploy, key
  dependencies) has a decision **and its why**. A category that does not apply says
  `not applicable` **with its reason**; an empty, vague or invented choice is
  CHANGES_REQUESTED.
- **Consistency**: the decisions do not contradict each other nor the existing
  code and its package manifest (a framework or dependency the code does not use,
  or one it uses that is missing; for Python, `[project] dependencies` against
  `## Key dependencies`).
- **No exact versions** (they live in the manifest or lock file), no secrets.
- Risky choices (an unmaintained dependency, a stack that does not fit the
  project type) are named in the analysis.

Verdict in `progress/stack_review.md`:

```markdown
# Stack review

**Verdict:** STACK_APPROVED | CHANGES_REQUESTED

## Summary
- ...

## Analysis
- Project type / categories / consistency / risks: ...

## Requested changes (if CHANGES_REQUESTED)
1. ...
```

Final response in one line: `STACK_APPROVED -> progress/stack_review.md`
or `CHANGES_REQUESTED -> progress/stack_review.md`.

A red check: the re-gate exceptions are in `regate-rules.md`; read it only when
the prompt reports a counterfactual run or lists a changed test configuration.

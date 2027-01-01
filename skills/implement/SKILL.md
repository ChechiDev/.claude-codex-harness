---
name: implement
description: "Claude only: Trigger: implement subtask, start implementation, code, subtask N.M.K, ISS-n.k. Load it with the Skill tool BEFORE any other action on a subtask, also as the harness implementer agent: this is the loop its instructions tell it to follow. Implementation loop: read the subtask, load its standards, test-first, code, verify, write the impl report."
license: Apache-2.0
metadata:
  author: "chechidev"
  version: "2.0"
---

## Activation Contract

> **Harness projects:** when the project has `harness/WORKFLOW.md`, the harness
> `implementer` agent and `harness/WORKFLOW.md` rule; this skill only applies to
> projects without the harness. On any conflict, the harness wins. Loading the standards
> (step 2 of the loop), naming them under `## Standards` of the report (step 6) and answering
> the `## Will be checked` of the plan review in the report (steps 1 and 6) are done also in
> harness projects: the implementer always does the three.

Claude only. Load when receiving a subtask `N.M.K` to implement from the leader.
An issue subtask `ISS-<n>.<k>` (issues lane) follows the same loop: read `N.M.K` as
`ISS-<n>.<k>` and `docs/plan/phase-NN-<slug>/` as `docs/plan/issues/ISS-<n>-<slug>/`.

Standards: the project's `docs/conventions.md` and `docs/architecture.md` (authoritative).
The skills with the standards of the subtask's files are loaded in step 2 of the loop;
C projects follow the C conventions (C11, warning-clean compile, explicit error/ownership).

## Hard Rules

1. **One subtask per session.** Never batch multiple subtasks.
2. **Plan approved first.** No `PLAN_APPROVED` in `progress/plan_review_<N.M.K>.md` → stop
   (the harness blocks writes to `src/` anyway).
3. **Read only the subtask and its declared `files:`.** Reading the plan file and the
   acceptance test is not scanning. Never edit `docs/plan/` or `feature_list.json`.
4. **Test first.** Write the unit test, confirm it fails, then implement.
5. **Scope is the subtask.** Write under `src/` only the files in its `files:` list; unit
   tests go in `tests/unit/`. Needing another file → stop, report `blocked`.
6. **Acceptance tests are read-only** (`tests/acceptance/`, the Codex oracle). If one looks
   wrong → stop, report `blocked`.
7. **No git, no status.** The leader owns the branch and `in_progress`; Codex sets `done`
   and makes the single commit at close.
8. **Never touch CI files** (`.github/workflows/`) unless the subtask lists them.

## Implementation Loop

1. **Read the subtask spec** `docs/plan/phase-NN-<slug>/<N.M.K>-<slug>.md`: its `files:`,
   `depends`, `acceptance:` and `## Description`, plus `tests/acceptance/test_<N.M.K>.*`.
   Read also the section `## Will be checked` of `progress/plan_review_<N.M.K>.md`, if it has
   one: what Codex will look at in your code, one point per line. Build with it from the start.
   It is all there is for you: the full text of those checks is only for Codex, do not look
   for it. No section → nothing to answer.
2. **Load the standards**: write no file, tests included, until this is done (the reason of a
   `blocked` in `progress/current.md` is the exception). In a project
   with `harness/` run `python3 harness/_standards.py for <N.M.K>` as a command of its own (in
   a longer one its output gets lost): it prints the skills that apply to the subtask's
   `files:`, one name per line. Load every one with the Skill tool, then follow them.
   - It prints nothing → no standard applies: go on.
   - It fails (`[FAIL]`) → stop, report `blocked` with its message, which says the fix.
   - The Skill tool does not have one of the names → go on without it and say so in the report.

   Without `harness/`: in a Python project load `py-pytest`, `py-style`, `py-pydantic`,
   `py-typing`.
3. **Write the unit test** in `tests/unit/` and run it: it must **fail**. If it already
   passes, the behavior exists → stop, report `blocked`.
4. **Implement** in the declared `files:` only.
5. **Verify**: `make verify` (lint + type + tests: acceptance and unit). Without `TEST_FILES`
   in the `Makefile` only; a tiered suite has the rule below. Fix until green; refactor while
   green.

   **Partial check only (the `Makefile` declares `TEST_FILES`).** Run `bash
   harness/run_check.sh --subset <N.M.K>` (lint and types whole, the tests of the task and the
   touched ones). You never run `make test`, `make verify`, `make check` or pytest without naming
   test files, whatever another document or the brief says.
6. **Report**: write `progress/impl_<N.M.K>.md` with the files touched, the decisions
   taken (non-obvious choices, discarded alternatives) and the real output of step 5. Under
   `## Standards`, name the skills loaded in step 2 (`none` if no one applied) and any that
   could not be loaded.
   If the plan review has `## Will be checked`, the report has a section with that same title
   that answers it point by point: one line per line of the list, in its order and with its
   name, `- <name>: <how the code meets it> (<file:line>; <the test that proves it>)`. Without
   a test say `no test` and why. Answer what the code does, never what it should do: Codex
   compares each answer with the code, and a missing or untrue one is a rejection. A point you
   cannot meet inside the subtask → stop, report `blocked`. After a rejection bring the
   answers up to date; a finding marked `[not announced]` was not in the list: fix it as any
   other.
7. **Reply** to the leader with the Output Format and return control.

## Output Format

A single line:

```
done -> subtask <N.M.K> implemented; see progress/impl_<N.M.K>.md (pending Codex review)
```
or
```
blocked -> see progress/current.md
```

Never return the diff in chat.

## Blocked Protocol

Write the reason in `progress/current.md` and reply `blocked` when:
- The spec is ambiguous and cannot be resolved from the subtask text alone.
- Implementing it requires files not listed in `files:`.
- An acceptance test looks wrong, or the check of step 5 fails for an out-of-scope reason.
- A dependency (another subtask) is not yet `done`.

Never guess. Never expand scope.

## References

- `../py-pytest/SKILL.md`, `../py-style/SKILL.md`, `../py-pydantic/SKILL.md`,
  `../py-typing/SKILL.md` — Python standards
- `docs/conventions.md`, `docs/architecture.md` — project standards (all languages)

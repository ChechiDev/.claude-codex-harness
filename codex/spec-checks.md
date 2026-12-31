# Codex review: the checks of a subtask spec

Read by the `phase` (when it has subtask specs), `task` and `issue` modes, for every
subtask spec they review; their mode file adds its own checks.
An issue subtask has the id `ISS-<n>.<k>` where these say `N.M.K`.

## Subtask checks

- **Micro-task scope** (common criteria of `reviewer.md`) for **every** subtask: atomic,
  1-3 declared `files:` (or the confirmed test-only exception below), no bundled
  concerns, no file claimed by two subtasks without an explicit `depends`.
- **`Structural refactor (no behaviour change)`**: if a spec claims it, confirm
  nothing observable changes; its oracles are regression tests.
- **`Test-only verification (no production behaviour change)`**: if a spec claims
  it, confirm it changes no production file and nothing observable changes; its
  oracles are regression tests. For non-baseline subtasks, an empty `files:` is
  permitted only for a confirmed test-only claim; otherwise the 1-3 `files:` limit
  applies.
- **Dependencies** (`phase` and `task` modes; `issue` mode has its own rule):
  `depends` form no cycles and follow the layers.
- **Acceptance**: every subtask has observable criteria, one test path each
  (`tests/acceptance/test_<id>.<ext>`); no criterion that only an
  implementation detail could check, or that pins a default (Tunables in `reviewer.md`).
- `plain:`, `done_when:`, `try_it:`: optional, but never false.
- **Baseline** (`phase` and `task` modes; `status: baseline`: work that existed before the harness; it
  will skip the plan, code and doc gates, so this is its only review): read the
  declared `files:` and the tests its `acceptance:` names, and request changes
  for any baseline subtask that the code does not actually implement, that is
  only partly built (it must be `pending`), or whose tests do not exist. The
  1-3 `files:` limit and the `tests/acceptance/` path do not apply to it.

## Changelog declaration (releases)

In `task` and `issue` modes, when the project's changelog is activated
(`.harness/changelog.json` exists), every spec that is not `status: baseline` (in `issue` mode, every spec)
declares, before `acceptance:`, `- changelog: added | changed | fixed | removed |
security` (comma-separated) or `- changelog: none: <why>`, and `- incompatible: no |
yes: <what breaks for users>` (the harness refuses the gate while one is missing or
malformed; an issue's label type does not replace it). Check that it is
**plausible for what the spec changes**: a user-visible change declared `none`, a
behaviour removed but not declared `removed`, or a broken interface, format or
default declared `incompatible: no` is CHANGES_REQUESTED, naming the declaration it
needs. Codex writes the fragment from it at the task's last close.

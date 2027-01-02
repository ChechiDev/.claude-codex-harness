# Base test checks

## How to apply

- Apply to behavior this subtask adds or changes; count an old fault only if worsened or newly reachable.
- In `plan`, make criteria and `## Will be checked` concrete; in `code`, read code first, then available tests.
- A runner, tool, dependency, entry, or server is available when the project has it or this subtask's spec gives it. Only an unavailable one is outside review: its absence is never a finding or requested change; mention it in at most one Summary line of the verdict. Without an available runner for this file kind, judge code by reading.
- When fewer than three points apply, give several `## Will be checked` lines to an applicable point, each checking a different observable thing; never name a point that does not apply.
- An acceptance test that proves a case needs no second unit test. Report a fault shared by several points once, under the closest.
- Use "Does not apply" for the kind of change or project, never for a correct implementation; omit inapplicable points from findings and lists.
- Cite input or state, wrong result, and file:line; a missing test needs a fault it would catch. For a written-rule violation, cite the document and rule.
- Acceptance tests are sealed after `plan`. Request fixes only in declared `files:`, `tests/unit/`, or spec-scoped files; otherwise return to planning. Do not run code, services, or scanners.

## unit

- **behaviour** - Inspect existing unit and acceptance tests for changed logic: would an asserted output, state, or error differ if it were wrong? Mock calls and "does not raise" alone do not prove it. Name changed logic whose wrong result no available unit or acceptance test would catch, and cite that result. Does not apply: no test runner exists for this file kind, or the change is non-executable prose or metadata.
- **edges** - Check new limits, empty and invalid inputs, and error paths that can change the result; identify a case with a wrong result. Input partitions belong here; `coverage.branches` covers other decisions. Does not apply: the change handles no variable input or failure path.

## functional

- **entry** - In `plan`, name the entry for each new behavior and an observable result; in `code`, trace the behavior through the entry this subtask owns, including an inner piece's public function. Do not require another subtask's endpoint. Does not apply: the change is non-executable documentation or metadata.

## component

- **states** - First inspect changed interface code for a reachable loading, empty, error, or disabled state and its display or action; then check whether an available test catches a wrong state. Cite the faulty screen first. Does not apply: the change has no rendered interface behavior, including a server, library, or script with no interface.
- **interaction** - Check that changed actions work in the interface, then whether an available test performs the action and asserts what users see; locate controls by role or text where available. Does not apply: the change is static interface content with no user action, or a server, library, or script with no interface.

## integration

- **boundary** - For changed database, file system, queue, or HTTP behavior, check an available test uses a real boundary or faithful fake that can fail in the relevant way; name a concrete failure an always-successful mock misses. Keep implementer tests in `tests/unit/`. Does not apply: the change is pure computation or presentation with no boundary responsibility.

## acceptance

- **criteria** - In `plan`, each criterion needs an observable result and a falsifying case; for a subtask with no runtime outcome, use what can be seen in files or test output. Write the sealed acceptance test from it. In `code`, show the work satisfies it; a defective or absent sealed test calls for replanning, not an edit to that test. Does not apply: never; every subtask spec has acceptance criteria.

## regression

- **bug** - For a fix, check an acceptance or unit test fails on the reported pre-fix input and passes with the fix; cite the wrong pre-fix result a weak test misses. Does not apply: this subtask fixes no bug.
- **contract** - Check a changed public entry preserves an existing caller-visible result for a concrete old input, unless the spec explicitly changes that contract. Does not apply: the change only adds a new entry with no existing callers or modifies non-executable material.

## smoke

- **start** - Trace only routes, commands, exports, or adapters the spec assigns this subtask to wire, from real entry to new code; cite a required entry left disconnected. If the spec assigns no wiring and no entry reaches the code, mention it in at most one Summary line, not as a finding. Does not apply: the spec assigns no wiring to this subtask, or it changes only prose.

## coverage

- **branches** - For each new or changed decision route, find an available test that enters it and catches a wrong outcome. Do not demand a percentage; use `unit.edges` for input boundaries. Does not apply: the change is declarative data or straight-line code with no decision route.

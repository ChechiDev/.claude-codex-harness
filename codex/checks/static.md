# Static code checks

## How to apply

- Apply to behavior this subtask adds or changes; count an old fault only if worsened or newly reachable.
- In `plan`, make criteria and `## Will be checked` concrete; in `code`, read code first, then available tests.
- A runner, tool, dependency, entry, or server is available when the project has it or this subtask's spec gives it. Only an unavailable one is outside review: its absence is never a finding or requested change; mention it in at most one Summary line of the verdict. Without an available runner for this file kind, judge code by reading.
- When fewer than three points apply, give several `## Will be checked` lines to an applicable point, each checking a different observable thing; never name a point that does not apply.
- An acceptance test that proves a case needs no second unit test. Report a fault shared by several points once, under the closest.
- Use "Does not apply" for the kind of change or project, never for a correct implementation; omit inapplicable points from findings and lists.
- Cite input or state, wrong result, and file:line; a missing test needs a fault it would catch. For a written-rule violation, cite the document and rule.
- Acceptance tests are sealed after `plan`. Request fixes only in declared `files:`, `tests/unit/`, or spec-scoped files; otherwise return to planning. Do not run code, services, or scanners.

## static-analysis

- **types** - Trace a new cast, `Any`/`any`, unchecked null, or narrowing to its use. Identify a possible runtime value that escapes the claimed type and gives a wrong result. Does not apply: the change contains no type-sensitive use of variable data.
- **flow** - Follow changed control and data flow for unreachable or unused code, use before assignment, or a missing case in a match, switch, or union; cite a reachable omission or promised path that cannot run. Does not apply: the change is prose or declarative metadata without executable flow.

## lint

- **suppressions** - A new rule suppression must state an unavoidable reason beside it and cover one rule on one line; cite the concrete bad value or action hidden by a broader silence. The role already rejects unjustified silences. Does not apply: the change adds no suppression.
- **conventions** - Read the project's written conventions and check changed code for rules the linter does not enforce. A violation is enough: cite the document, rule, and file:line; no behavior failure is needed. Does not apply: the project has no written conventions relevant to this kind of change.

# Stability code checks

## How to apply

- Apply to behavior this subtask adds or changes; count an old fault only if worsened or newly reachable.
- In `plan`, make criteria and `## Will be checked` concrete; in `code`, read code first, then available tests.
- A runner, tool, dependency, entry, or server is available when the project has it or this subtask's spec gives it. Only an unavailable one is outside review: its absence is never a finding or requested change; mention it in at most one Summary line of the verdict. Without an available runner for this file kind, judge code by reading.
- When fewer than three points apply, give several `## Will be checked` lines to an applicable point, each checking a different observable thing; never name a point that does not apply.
- An acceptance test that proves a case needs no second unit test. Report a fault shared by several points once, under the closest.
- Use "Does not apply" for the kind of change or project, never for a correct implementation; omit inapplicable points from findings and lists.
- Cite input or state, wrong result, and file:line; a missing test needs a fault it would catch. For a written-rule violation, cite the document and rule.
- Acceptance tests are sealed after `plan`. Request fixes only in declared `files:`, `tests/unit/`, or spec-scoped files; otherwise return to planning. Do not run code, services, or scanners.

## stability

- **errors** - Follow a possible failure to the caller; an error must remain distinguishable from a valid empty or default result and retain its cause. Name the failure and misleading result. Does not apply: the change is non-executable material or a total computation with no failing input, dependency, or operation.
- **timeouts** - For a new wait on a service, device, process, or other external actor, find a limit and the result when it expires; name a wait that otherwise never ends. Does not apply: the change contains no wait on an external actor.
- **retries** - Trace new retries: the action must be safe to repeat, attempts bounded and paused, and retryable errors distinguished from permanent ones. Name the repeated action and wrong result. Does not apply: the change adds no retry behavior.
- **concurrency** - Inspect changed shared state, check-then-act steps, writes, async calls, and late responses for lost updates, stale overwrite, or blocking; name an interleaving and wrong result. Abuse of ordering to bypass a rule belongs to `threat-model.abuse`. Does not apply: the change has no concurrent or asynchronous path or shared state.
- **resources** - Trace new opened resources through success and failure cleanup. Check input, list, and queue size only when someone outside can choose it or it grows without bound over time; name who chooses the size or what accumulates, how much it can grow, and the exhaustion or leak. Does not apply: the change owns no resource and has no externally chosen size or unbounded growth.
- **partial** - Trace a new multi-step write or update after a middle step fails; name the half-written file or half-applied state left visible. Does not apply: the change makes no multi-step persistent change.
- **exit** - For every added or changed command, check its possible failures end with a non-zero status and a useful stderr message; name a failure that otherwise looks successful. Does not apply: the change defines no command.
- **interruption** - Trace a stop by signal, cancelled task, or closed screen through cleanup and error handling; name a resource or state left behind or a swallowed cancellation. Does not apply: the change is non-running configuration or a synchronous value calculation.

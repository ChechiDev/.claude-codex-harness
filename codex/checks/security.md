# Security code checks

## How to apply

- Apply to behavior this subtask adds or changes; count an old fault only if worsened or newly reachable.
- In `plan`, make criteria and `## Will be checked` concrete; in `code`, read code first, then available tests.
- A runner, tool, dependency, entry, or server is available when the project has it or this subtask's spec gives it. Only an unavailable one is outside review: its absence is never a finding or requested change; mention it in at most one Summary line of the verdict. Without an available runner for this file kind, judge code by reading.
- When fewer than three points apply, give several `## Will be checked` lines to an applicable point, each checking a different observable thing; never name a point that does not apply.
- An acceptance test that proves a case needs no second unit test. Report a fault shared by several points once, under the closest.
- Use "Does not apply" for the kind of change or project, never for a correct implementation; omit inapplicable points from findings and lists.
- Cite input or state, wrong result, and file:line; a missing test needs a fault it would catch. For a written-rule violation, cite the document and rule.
- Acceptance tests are sealed after `plan`. Request fixes only in declared `files:`, `tests/unit/`, or spec-scoped files; otherwise return to planning. Do not run code, services, or scanners.

## penetration

- **injection** - Trace untrusted input into SQL, shell, template, HTML, path, regex, or log syntax; name input that changes the intended operation or rendered meaning. A path escaping an allowed destination belongs to `destinations`. Does not apply: the change sends no variable data to these surfaces.
- **access** - For a changed action, compare caller and object checks at its entry with the spec and protection on existing routes. In a project with users or roles, a new entry lacking an access rule is a finding unless a rule explicitly opens it, even when the spec is silent; name a caller and object it wrongly allows. Does not apply: the project has no users or permissions, such as a single-user local tool.
- **destinations** - Trace caller-chosen addresses, paths, and redirects through validation, including inner network targets, `..`, and links; name a destination outside the allowed set that is accepted. Does not apply: the caller cannot choose or influence a destination in the changed path.
- **decoding** - Trace new deserialization, archive, XML, and upload handling; name a malformed or deceptive input trusted because of its name, declared type, or unbounded expansion. Does not apply: the change decodes none of these inputs.
- **exposure** - Trace changed logs, errors, and responses for secrets, tokens, personal data, or internals; name a caller or log reader who would see the value. Literal secrets in code belong to `config.secrets`. Does not apply: the change has no logging, error, or response surface.

## threat-model

- **entries** - An entry takes data into the program from outside: a request, argument from an external caller, file, message, or service answer. In `plan`, identify each new external entry, its sender, possible data, and validation; in `code`, trace a concrete invalid value to rejection. An inner function called only by our own code is not an entry. Does not apply: no external entry changes or becomes newly reachable.
- **abuse** - For a changed user action, consider repeat, replay, race, exhaustion, and skipping a step; identify a concrete sequence that gains access or breaks a stated limit. Ordinary concurrent correctness belongs to `stability.concurrency`. Does not apply: the change is passive presentation or a pure read with no limits, state change, or ordered steps.

## config

- **secrets** - Check changed code, fixtures, and default values for literal credentials or tokens; name the value's use and why possession grants access. Runtime disclosure belongs to `penetration.exposure`. Does not apply: the change adds no credential or token value.
- **defaults** - Check new or changed defaults for debug, permissive cross-origin access, disabled transport verification, or broad permissions; name the default state that exposes an action or data. Does not apply: no security-relevant default changes.
- **validation** - Trace a missing or invalid new required setting to startup of the part that needs it: program startup for whole-program requirements, command or integration startup for optional parts. It must fail there with the setting's name rather than silently defaulting or failing later. Does not apply: the change has no configuration input.

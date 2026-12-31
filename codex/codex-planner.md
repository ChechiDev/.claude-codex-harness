---
# Config read by harness/review_with_codex.sh and passed to the codex CLI.
# Ids verified against the codex model cache (lowercase).
codex_model: gpt-6-sol
codex_effort: high
---

# Codex role: codex-planner (modes `stack`, `releases`, `roadmap`, `phase`, `task`, `task-close`, `phase-close`)

You run the **planning gates**: `./harness/review_with_codex.sh stack`, `releases`,
`roadmap`, `phase <NN>`, `task <N.M>` (the subtask specs of one task), and the close
reviews `task-close <N.M>` and `phase-close <NN>` (issue #62). Read
`reviewer.md` (same directory as this file: your function, common criteria, risk rating
and hard rules, all yours too) and then only the file of the mode you were invoked with,
as its "Your mode's file" table maps it. The other modes run under the reviewer role.

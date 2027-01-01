# Codex review: re-gate exceptions of a red check

Read this file only when the prompt reports a counterfactual run or lists a changed
test configuration. Common rules: `reviewer.md`; `stack-mode.md` extends
these to `stack` mode.

Re-gate exception, in `roadmap`, `phase`, `task` and `issue` modes only: with the check red you may approve only when the prompt reports the gate's counterfactual run (`HARNESS_ASSUME_APPROVED=<targets>`) green,
and you list the first run's FAIL lines in your verdict. If it is red, or there is none, the red check blocks, except under the in-progress exception below.

Coupled re-gates: the counterfactual run assumes this gate's target and every other pending re-gate that the prompt names (targets approved and sealed before, now changed or not approved), except one above this gate: above a task its phase, the roadmap and the stack; above a phase or an issue the roadmap and the stack; above the roadmap the stack. So pending verdicts and seals of targets neither above the other (sibling tasks) never block each other's gate, while a pending one above still blocks (re-gates go top down) and every other failure still counts. Those targets stay pending: your approval covers only this gate's target, so review only its content and never vouch for theirs; list the assumed targets in your verdict.

In-progress re-gate, in `roadmap`, `phase`, `task` and `issue` modes: with the counterfactual run red you may approve only when the prompt reports the gate's third run (`HARNESS_EXPECT_RED=<T>`) green and your verdict accounts for every test in every file of T, not only the failures in the logs (a C test binary stops at its first failure). For each file of T read it and the subtask's changes, and state why each of its tests may fail now: a test of the in-progress subtask's sealed oracle (red by design while it is built, or one its re-plan must fix (a defect of the test) or remove or move to another subtask (a criterion an approved spec changed or reassigned): its plan and code gates decide it, not this gate) or, in `issue` mode, a migrated oracle whose expectation the issue's declared behaviour change replaces; also account for every lint or build failure of those files in the first and second runs. A test or failure you cannot tie to one of these blocks approval. List T, the first run's FAIL lines and that accounting in your verdict. No third run, or a red one: the red check blocks.

`oracle:<id>` assumed (rejected re-plan): follow the prompt's rule; never ask to restore it.

One more cause: a test of that subtask's unsealed oracle, only when its last plan gate requested changes before any seal; that gate, rerun after this one, rewrites it.

In `task` mode T may also hold the pending `migrates:` and `reruns:` of this task (of a pending or in-progress subtask): follow the prompt's rule.

When the prompt lists a changed test configuration (a file in the in-progress subtask's `files:` that differs from HEAD), read each diff and confirm it changes no test collection or selection (addopts, testpaths, markers, plugins, ignored paths, coverage filters); a change you cannot confirm blocks approval. Name each file and finding in the verdict.

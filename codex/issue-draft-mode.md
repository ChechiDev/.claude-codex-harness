# Codex review: `issue-draft` mode

Read with `reviewer.md` (the common part of every mode: criteria, risk rating,
hard rules). No other mode's file applies.

## `issue-draft` mode

Input: `progress/issue_draft.md`, the leader's draft of a new GitHub issue: a
front matter (`title`, `labels`, `priority`) and a body following
`harness/issue_template.md`. Nothing is published until you approve it and the
user agrees; what you approve is sealed and published byte for byte.

Check:
- **Problem**: what is wrong or missing, and why it matters, is stated
  concretely (steps to reproduce for a bug).
- **Template**: every section of `harness/issue_template.md` is present, in
  future tense (it describes intended work).
- **Labels**: exactly one type label (`bug`, `refactor`, `enhancement`,
  `documentation`); `priority` is `now`, `next` or `backlog`.
- **Size**: it fits one issue, at most one task of work (≈4-5 subtasks);
  otherwise it is a phase.
- **No agent attribution** anywhere in the text.

Verdict in `progress/issue_draft_review.md`:

```markdown
# Issue draft review

**Verdict:** DRAFT_APPROVED | CHANGES_REQUESTED

## Analysis
- Problem / template / labels / size: ...

## Requested changes (if CHANGES_REQUESTED)
1. ...
```

Final response in one line: `DRAFT_APPROVED -> progress/issue_draft_review.md`
or `CHANGES_REQUESTED -> progress/issue_draft_review.md`.

# Releases

> Written in the **release discovery** (after the roadmap; leader ↔ user, one
> question at a time) by the claude-planner, reviewed by Codex
> (`./harness/review_with_codex.sh releases` → `progress/releases_review.md`) and
> approved by the user. Any change voids the approval (a WARN only: no gate of the
> work depends on it; publishing a release will).
>
> - `applies: no: <why>` when the project never ships releases (nothing else then,
>   but the fragment ids of incompatible changes under `## Compatibility`).
> - SemVer by default; in 0.x an incompatible change bumps MINOR.
> - One planned release = one milestone (the MVP, a big release) grouping one or
>   more roadmap phases; every phase in exactly one release. The planner proposes
>   it from the plan, Codex debates it, the user decides.
> - `release`: no whitespace; `phases`: phase ids `NN` separated by `, ` (`01, 02`),
>   no ranges; `goal`: one line, no `|`, at most 60 characters, verifiable (the
>   milestone title is `<release> — <goal>`). The reasons go in `## Why these
>   releases`, one bullet per release, never in the table.
> - Patches and early releases are allowed outside the table.

- applies: ‹yes | no: <why>›
- versioning: ‹semver | <scheme>: <why>›
- version source: pyproject.toml
- audience: ‹who receives the releases and how›

## Planned releases
| release | phases | goal |
|---------|--------|------|
| ‹0.1.0› | ‹01, 02› | ‹what the user gets› |

## Why these releases
- ‹0.1.0› (MVP): ‹why these phases go together, from the plan›

## Compatibility
‹the version policy: what counts as incompatible and how it bumps the version›

## Patches and early releases
‹when a patch or an early release is cut›

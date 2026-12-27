# Architecture (C)

> What "good work" means in this repo. The architecture is the project's choice,
> recorded in `docs/stack.md` `## Architecture` (`decision:` starts with `hexagonal`,
> `layered`, `none` or another name). Read it first:
>
> - **hexagonal**, or **no answer** (no `docs/stack.md`, or a project
>   started before the stack step): the layers below apply, adapted to C:
>   dependencies point toward the core; I/O and platform code sit at the edges.
> - **layered / another**: replace the layers below with the project's own rules.
> - **none**: no layering or dependency rules are enforced; delete the layers.
>   Modules, memory and ownership rules below still apply.

## Layers (dependencies point inward)

- **core** — pure logic and data structures. No I/O, no syscalls, no globals.
  Deterministic, trivially testable. (`src/core/`, public API in `include/<name>/`.)
- **adapters** — I/O, files, sockets, OS, third-party libraries. They depend on
  core, never the other way round. (`src/io/`, `src/platform/`…)
- **interfaces** — the entry points: CLI `main`, a library's public API, a daemon.

Rule: core does not `#include` adapter headers. Dependencies are injected by
passing **opaque structs + function pointers** (the C way to define a "port").

## Modules

- One responsibility per module = one `.c` (+ private header) and, if public, one
  header under `include/<name>/`. No circular includes.
- Opaque types: expose `typedef struct foo foo_t;` in the header, keep the struct
  definition in the `.c`. Callers hold a pointer and use the module's functions.

## Memory & ownership

- Every allocation has a documented owner and a single free path.
- Prefer caller-allocates / callee-fills for hot paths; document the contract in
  the header.

## ‹Bounded contexts / modules of this project ›

- ‹module: what it owns, its public header, its dependencies›

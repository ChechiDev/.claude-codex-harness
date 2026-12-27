# Architecture — what "good work" means

> The architecture is the project's choice, recorded in `docs/stack.md`
> `## Architecture` (`decision:` starts with `hexagonal`, `layered`, `none` or
> another name). Read that decision first:
>
> - **hexagonal**, or **no answer** (no `docs/stack.md`, or a project started
>   before the stack step): everything below applies as written.
> - **layered / another**: the hexagonal sections below do **not** apply. Replace
>   them with the project's own layers and dependency rules (write them under
>   *Project-specific decisions*); the review checks those.
> - **none**: no layering or dependency rules are enforced. Delete the hexagonal
>   sections; the other criteria (`docs/conventions.md`, security, tests) stay.

**Hexagonal** architecture (when the stack decision is hexagonal, or there is no
answer). Dependencies point **toward the domain**.

## Layers

| Layer | Content | May import |
|-------|---------|------------|
| **domain** | Entities, value objects, business logic. Pure Python. | nothing external |
| **application** | Use cases; they define **ports** (`Protocol`/ABC). | domain |
| **infrastructure** | Adapters: ORM, HTTP, queues, scraping, external clients. | domain, application |
| **interfaces** | API (FastAPI/Django), CLI, workers. | application (and infra DI) |

`src/` layout:

```
src/
  <package>/
    domain/
    application/
    infrastructure/
    interfaces/
```

## Dependency rules (verified by Codex)

- `domain/` does **not** import FastAPI, Django, SQLAlchemy, infra Pydantic, or external clients.
- Ports are defined in `application/` as `Protocol`/ABC; `infrastructure/` implements them.
- **DI through the constructor**, not global singletons.
- The **ORM model is not the domain entity**: it is mapped in `infrastructure/`.
- Boundary validation (`interfaces/`): Pydantic v2 / serializers. External data = untrusted.

## ‹Project-specific decisions›

- ‹ORM: SQLAlchemy 2.x async | Django ORM›
- ‹Context boundaries / bounded contexts›
- ‹External integrations and their adapters›

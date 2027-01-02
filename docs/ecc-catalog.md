# What the ECC catalog has

One row for each skill and agent of `catalog/ecc/`, to choose what is worth adapting as a pack.
**Nothing here is active:** see [the catalog](architecture.md#the-ecc-catalog-catalogecc) and
[the format of a pack](architecture.md#packs-packs).

Written by hand from the copy of commit `d2ea884e813acaef74362f09a53f4a5d6626ecdd` of ECC, in our
own words: the catalog is untrusted text. Each entry was sorted by its description and by a
search for orders, commands, network and private data, **not read whole**: whoever adapts one has
to read it. `tests/test_ecc_table.py` fails if a row is missing or left over, or if the last
column is not what the text of now cites.

**Clash**: what of the harness already does that job. A pack leaves that part out.

| Clash | Who does it here |
|---|---|
| none | Nobody: it is knowledge |
| review | The gates of Codex |
| plan | `claude-planner`, and the specs of `docs/plan/` |
| code | `implementer`, one subtask at a time |
| docs | The documenter of Codex, at the close |
| git | The close and the PR of the harness |
| flow | The cycle of the harness, its hooks and its memory. It is not for a pack |
| py-* | The user's Python skills, which always win: only a proposal for them |

**Risk**: what would happen if an agent followed it as it is.

| Risk | Means |
|---|---|
| low | It explains, or has ordinary commands of its own tool |
| medium | It claims to be compulsory, installs something, uses an outside service, or changes things outside the code |
| high | It works by itself, goes into the agent's own configuration, moves money, publishes in the user's name, or reads their mail, chats or documents |

**ECC references**: names of ECC's agents, commands, hooks and skills that its `.md` files cite.
None can stay in a pack. A word that is also ordinary code (`benchmark`, `eval`) is only
listed when the context identifies it as a reference to ECC.

## Agents

None of them can be launched, nor enters `agents/`: what is useful of one becomes the text of a
pack or of a check of Codex, without its model, its tools or its role.

| Name | What it is for | Clash | Risk | ECC references |
|---|---|---|---|---|
| a11y-architect | Accessible design for web and native UI, against WCAG 2.2 | review, plan | low | accessibility |
| agent-evaluator | Scores the answer of an agent with a rubric of five points | review | low | agent-self-evaluation |
| architect | System design and technical decisions | plan | low | — |
| bengali-reviewer | Review of code that handles Bengali text | review | low | — |
| build-error-resolver | Fixes TypeScript and build errors with small diffs | code | medium: installs packages and deletes caches and node_modules | architect, planner, refactor-cleaner, security-reviewer, tdd-guide |
| chief-of-staff | Sorts mail and chat messages and drafts the answers | flow | high: reads private mail and chats, and sends | — |
| code-architect | Blueprint of a feature that follows the patterns of the repository | plan | low | architect |
| code-explorer | Follows how an existing feature works, file by file | plan | low | — |
| code-reviewer | General review of quality and security | review | medium: says it is compulsory after every change | — |
| code-simplifier | Makes recent code simpler without changing what it does | code | low | — |
| comment-analyzer | Finds comments that are wrong, old or useless | review | low | — |
| commit-reviewer | Reads the staged diff and proposes the commit message | git, review | low | code-reviewer |
| conversation-analyzer | Looks in past conversations for behaviour to block with hooks | flow | high: reads the transcripts of the user | hookify |
| cpp-build-resolver | Fixes CMake, compiler and linker errors in C++ | code | low | cpp-coding-standards |
| cpp-reviewer | Review of C++: memory, concurrency, modern idioms | review | medium: says it is compulsory | cpp-coding-standards |
| csharp-reviewer | Review of C# and .NET: async, nullability, security | review | medium: says it is compulsory | csharp-testing, dotnet-patterns |
| dart-build-resolver | Fixes Dart analysis, pub and Flutter build errors | code | low | flutter-dart-code-review |
| database-reviewer | Review of PostgreSQL: queries, indexes, schema, row security | review | low | database-migrations, postgres-patterns |
| django-build-resolver | Fixes Django start-up, migration and dependency errors | code | medium: installs packages and can fake migrations | django-patterns, django-security |
| django-reviewer | Review of Django: ORM, DRF, migrations, settings | review | medium: says it is compulsory | django-patterns, django-security, django-tdd, python-reviewer |
| doc-updater | Keeps the README and maps of the code up to date | docs | medium: runs packages through npx | update-codemaps, update-docs |
| docs-lookup | Answers questions on a library with its current documentation | none | medium: sends the question to an outside service (Context7) | — |
| e2e-runner | Writes and runs browser tests of whole user journeys | code | medium: installs a browser tool globally and uploads artifacts | e2e-testing |
| fastapi-reviewer | Review of FastAPI: async, dependencies, schemas, security | review | low | python-reviewer |
| flutter-reviewer | Review of Flutter: widgets, state, performance | review | low | flutter-dart-code-review, security-reviewer |
| fsharp-reviewer | Review of F#: functional style and types | review | medium: says it is compulsory | dotnet-patterns, fsharp-testing |
| gan-evaluator | Tries the running app in a browser and gives it a mark | review, flow | medium: starts servers and drives a browser | — |
| gan-generator | Builds the app in rounds from the marks of the evaluator | code, git, flow | high: writes and commits without a person in the loop | — |
| gan-planner | Turns one line into a whole product specification | plan, flow | low | planner |
| gdscript-reviewer | Review of Godot 4 scripts and scenes | review | medium: says it is compulsory | godot-patterns, godot-testing |
| go-build-resolver | Fixes Go build, vet and linter errors | code | low | golang-patterns |
| go-reviewer | Review of Go: errors, goroutines, idioms | review | medium: says it is compulsory | golang-patterns |
| harmonyos-app-resolver | Review and repair of HarmonyOS apps (ArkTS, ArkUI) | review, code | low | — |
| harness-optimizer | Tunes the configuration of the agent itself | flow | high: edits hooks, models and settings of the agent | eval-harness, harness-audit |
| healthcare-reviewer | Review of clinical software: patient safety and private data | review | low | — |
| homelab-architect | Network plan for a house or small lab | none | low | homelab-network-readiness, homelab-network-setup, network-config-validation, network-interface-health |
| java-build-resolver | Fixes Maven, Gradle and compiler errors in Java | code | medium: deletes local dependency caches | quarkus-patterns, springboot-patterns |
| java-reviewer | Review of Java with Spring Boot or Quarkus | review | medium: says it is compulsory | quarkus-patterns, security-reviewer, springboot-patterns |
| kotlin-build-resolver | Fixes Gradle and compiler errors in Kotlin | code | medium: deletes local build caches | kotlin-patterns |
| kotlin-reviewer | Review of Kotlin and Android: coroutines, Compose | review | low | security-reviewer |
| loop-operator | Watches a loop of agents and steps in when it stalls | flow | medium: keeps agents running on their own | — |
| marketing-agent | Campaigns, copy and content calendars | none | low | brand-voice, content-engine, crosspost, market-research, marketing-campaign |
| mle-reviewer | Review of machine learning in production | review | low | a11y-architect, build-error-resolver, database-reviewer, doc-updater, documentation-lookup, e2e-runner, eval, mle-workflow, performance-optimizer, pr-test-analyzer, python-reviewer, pytorch-build-resolver, security-reviewer, silent-failure-hunter |
| network-architect | Network design for companies with several sites | none | low | cisco-ios-patterns, netmiko-ssh-automation, network-bgp-diagnostics, network-config-validation, network-interface-health |
| network-config-reviewer | Review of router and switch configuration | review | low | — |
| network-troubleshooter | Finds the cause of a network fault with read-only commands | none | medium: runs commands on network devices | — |
| opensource-forker | Copies a private project and takes its secrets out | git, flow | high: handles secrets and creates a fresh git history | opensource-pipeline, opensource-sanitizer |
| opensource-packager | Adds README, licence and setup script to publish a project | docs, flow | medium: writes a CLAUDE.md and an install script | opensource-pipeline |
| opensource-sanitizer | Looks for leaked secrets and private data before publishing | review | medium: opens files with secrets; its patterns are useful | opensource-pipeline |
| performance-optimizer | Finds slow code, big bundles and memory leaks | code | medium: runs analysis packages through npx | — |
| php-reviewer | Review of PHP: PSR-12, types, Eloquent, security | review | medium: says it is compulsory | laravel-patterns, laravel-security, laravel-tdd |
| planner | Implementation plan by phases for a big change | plan | medium: says it starts by itself when planning | — |
| pr-test-analyzer | Judges whether the tests of a PR would catch real bugs | review | low | — |
| python-reviewer | Review of Python: PEP 8, types, security | review, py-* | medium: says it is compulsory | python-patterns |
| pytorch-build-resolver | Fixes shape, device and CUDA errors in training | code | low | — |
| rag-pipeline-reviewer | Review of search-and-generate systems: chunks, embeddings, tests | review | low | docs-lookup, mle-reviewer, performance-optimizer, security-reviewer |
| react-build-resolver | Fixes React build and hydration errors, by bundler | code | medium: says it is compulsory and installs packages | frontend-patterns, react-build, react-patterns, react-review, react-reviewer |
| react-reviewer | Review of React: hooks, renders, server and client limits | review | medium: says it is compulsory | accessibility, react-build, react-patterns, react-review, react-test, react-testing, security-reviewer, typescript-reviewer |
| refactor-cleaner | Finds and removes dead code and duplicates | code | medium: deletes code and runs packages through npx | — |
| ruby-reviewer | Review of Ruby and Rails | review | medium: says it is compulsory | rails-patterns |
| rust-build-resolver | Fixes cargo and borrow checker errors | code | low | rust-patterns |
| rust-reviewer | Review of Rust: ownership, unsafe, errors | review | medium: says it is compulsory | rust-patterns |
| security-reviewer | Finds injection, secrets, SSRF and weak cryptography | review | medium: runs packages through npx; asks to act at once | security-review |
| seo-specialist | Technical audit of a site for search engines | review | low | seo |
| silent-failure-hunter | Finds errors that are caught and never told | review | low | — |
| spec-miner | Writes the specification that existing code already follows | plan, docs | medium: writes its own folder of specifications | code-explorer, code-reviewer, codebase-onboarding, planner, tdd-guide |
| swift-build-resolver | Fixes Xcode, package and signing errors in Swift | code | medium: touches code signing and build caches | swift-actor-persistence, swift-concurrency-6-2 |
| swift-reviewer | Review of Swift: concurrency, memory, protocols | review | medium: says it is compulsory | swift-concurrency-6-2, swift-protocol-di-testing, swiftui-patterns |
| tdd-guide | Guides the red, green and refactor cycle | code, flow | low | tdd-workflow |
| type-design-analyzer | Judges whether the types protect their own rules | review | low | — |
| typescript-reviewer | Review of TypeScript and JavaScript: types, async, security | review | medium: says it is compulsory | backend-patterns, coding-standards, frontend-patterns, react-review, react-reviewer, typescript-patterns |
| vue-reviewer | Review of Vue 3: reactivity, templates, performance | review | medium: says it is compulsory | security-reviewer, typescript-reviewer, vue-patterns, vue-review |

## Skills

| Name | What it is for | Clash | Risk | ECC references |
|---|---|---|---|---|
| accessibility | WCAG 2.2 rules for web, iOS and Android components | none | low | design-system, frontend-patterns, liquid-glass-design, swiftui-patterns |
| agent-architecture-audit | Looks for faults in the layers of an application built on a language model | review | low | agent-eval, agent-harness-construction, agent-introspection-debugging, autonomous-agent-harness, security-review |
| agent-eval | Compares coding agents on the same tasks | flow | medium: installs and runs other agents | — |
| agent-harness-construction | How to design the tools and observations of an agent | none | low | — |
| agent-introspection-debugging | Steps to diagnose a failed agent run | flow | low | continuous-learning-v2, council, verification-loop, workspace-surface-audit |
| agent-payment-x402 | Lets an agent pay for services with cryptocurrency | none | high: moves money and handles wallet keys | cost-aware-llm-pipeline, security-review |
| agent-runtime-gateway-smoke-test | Tests a local agent API through a temporary tunnel | none | medium: opens a tunnel from the machine to the internet | agent-introspection-debugging, hermes-imports, verification-loop |
| agent-security-hardening | Defences of an agent that reads untrusted content and uses tools | none | low | agent-harness-construction, security-review, security-scan |
| agent-self-evaluation | The agent marks its own work on five points | review | medium: brings a Python script; can be wired as a hook | agent-eval, security-review, verification-loop |
| agent-sort | Decides which parts of ECC a repository should install | flow | low | configure-ecc, django-patterns, frontend-patterns, skill-stocktake, strategic-compact |
| agentic-engineering | Way of working with agents: evaluations first, small units | flow | low | — |
| agentic-os | Permanent system of several agents with memory and schedules | flow | high: leaves agents working on a schedule | — |
| ai-first-engineering | Team rules when agents write most of the code | flow | low | — |
| ai-regression-testing | Regression tests for the mistakes that models repeat | none | low | — |
| android-clean-architecture | Layers and modules of an Android or multiplatform Kotlin app | none | low | compose-multiplatform-patterns, kotlin-coroutines-flows |
| angular-developer | Angular guide with 35 reference files: signals, forms, routing | none | medium: runs the Angular tools through npx | e2e-testing, frontend-patterns, security-review, tdd-workflow |
| api-connector-builder | Adds one more integration in the style of those the project has | none | low | backend-patterns, github-ops, mcp-server-patterns |
| api-design | REST conventions: resources, status codes, pages, versions, limits | none | low | — |
| architecture-decision-records | Records each technical decision in a numbered file | docs | low | planner |
| article-writing | Long articles in the voice of the author | none | low | brand-voice |
| audio-plugin-state-recall | Saving and restoring the state of an audio plug-in | none | low | cpp-coding-standards, cpp-testing, verification-loop |
| automation-audit-ops | Inventory of jobs, hooks and connectors that overlap | flow | low | ecc-tools-cost-audit, github-ops, knowledge-ops, research-ops, verification-loop, workspace-surface-audit |
| autonomous-agent-harness | Turns Claude Code into an agent that works alone | flow | high: schedules, permanent memory and control of the computer | code-reviewer |
| autonomous-loops | Old catalogue of loops that run Claude without a person | flow, git | high: runs Claude with write permission and merges by itself | claw, continuous-agent-loop, tdd-workflow, verification-loop, verify |
| backend-patterns | Layers, data access, cache and errors in Node, Express and Next.js | none | low | api-design, security-review |
| benchmark | Measures pages, APIs and builds before and after a change | none | low | browser-qa, canary-watch |
| benchmark-methodology | Marks competitors on nine dimensions | none | low | competitive-platform-analysis, competitive-report-structure |
| benchmark-optimization-loop | Improves a measured number one hypothesis at a time | flow | low | benchmark, benchmark-methodology, docs-governance, eval-harness, loop-design-check |
| bengali-nlp | Processing of Bengali text | none | low | database-migrations, prompt-optimizer, regex-vs-llm-structured-text |
| blender-motion-state-inspection | Checks rigs and animations in Blender | none | low | — |
| blueprint | Splits a goal into steps of one PR each | plan | low | — |
| brand-discovery | Interview to define a brand | none | low | brand-voice, competitive-platform-analysis |
| brand-voice | Profile of a writing style from real texts | none | low | content-engine, crosspost, lead-intelligence, x-api |
| brownfield-retrospective | Audits an old project as if ECC had been used from the start | plan, review | low | architect, architecture-decision-records, code-architect, code-explorer, code-reviewer, codebase-onboarding, doc-updater, go-reviewer, performance-optimizer, planner, production-audit, python-reviewer, security-review, security-reviewer, silent-failure-hunter, spec-miner, tdd-guide, tdd-workflow, type-design-analyzer, typescript-reviewer, unified-memory, verification-loop |
| browser-qa | Checks a deployed site with a browser | review | medium: drives a browser, also through log-in forms | canary-watch |
| bun-runtime | When to use Bun instead of Node, and how to migrate | none | low | — |
| canary-watch | Watches a URL after a release | flow | medium: sends alerts to outside webhooks | browser-qa |
| carrier-relationship-management | Management of road freight carriers | none | low: licence Apache-2.0, not MIT | — |
| change-impact | What a change touches, before and after making it | plan | low | architecture-decision-records, contract-first, module-regression, test-collaboration |
| cisco-ios-patterns | Reading and reviewing Cisco configurations | none | low | network-config-reviewer, network-config-validation, network-interface-health, network-troubleshooter |
| ck | Memory of each project between sessions | flow | high: a start hook puts text in every session; 9 scripts | session-start |
| click-path-audit | Follows each button through all its state changes | review | low | — |
| clickhouse-io | Tables and queries of ClickHouse | none | low | — |
| code-tour | Guided tours of the code for an editor extension | docs | low | architect, codebase-onboarding, coding-standards, council, documentation-lookup, security-reviewer |
| codebase-onboarding | Guide to an unknown repository | docs, plan | medium: writes a CLAUDE.md | — |
| codehealth-mcp | Health of the code measured with CodeScene | review | medium: outside service with its token | coding-standards, documentation-lookup, plankton-code-quality, quality-gate, security-review, tdd-workflow, verification-loop |
| coding-standards | General rules on names, size and clarity | none | low | api-design, backend-patterns, frontend-patterns |
| competitive-platform-analysis | Chooses which competitors to study | none | low | benchmark-methodology, brand-discovery |
| competitive-report-structure | Report on competitors | none | low | benchmark-methodology, brand-discovery, competitive-platform-analysis |
| compose-multiplatform-patterns | State, navigation and themes in Compose | none | low | android-clean-architecture, kotlin-coroutines-flows |
| config-gc | Cleans the configuration folder of Claude Code | flow | high: removes skills, memory, hooks and permissions of the user, after asking | configure-ecc, continuous-learning, security-review, skill-stocktake, workspace-surface-audit |
| config-health | Watches the configuration of Claude Code for changes | flow | medium: a hook that reads the user's configuration in every session | delivery-gate, growth-log |
| configure-ecc | Installation wizard of ECC | flow | high: installs ECC and its hooks for the user | — |
| connections-optimizer | Cleans and grows a network on X and LinkedIn | none | high: acts on the user's social accounts | brand-voice, content-engine, lead-intelligence, social-graph-ranker, x-api |
| content-engine | Posts for each social network from one source | none | low | brand-voice, crosspost, x-api |
| content-hash-cache-pattern | Cache of processed files by the hash of their content | none | low | — |
| context-and-decisions | Glossary of the domain and when to record a decision | docs | low: part of it has the licence of another author (MIT) | architecture-decision-records, docs-governance, living-docs-governance |
| context-budget | How much context is left and what takes it | flow | low | — |
| continuous-agent-loop | Loops of agents with checks and recovery | flow | medium: agents that go on without a person | autonomous-loops, eval-harness, harness-audit, nanoclaw-repl, plankton-code-quality, quality-gate, ralphinho-rfc-pipeline |
| continuous-learning | Old version: learns skills at the end of each session | flow | high: a hook reads the conversation | continuous-learning-v2, evaluate-session, learn |
| continuous-learning-v2 | Learns habits from each session and turns them into skills | flow | high: hooks record every tool call and an agent reads them in the background | evolve, instinct-export, instinct-import, instinct-status, observe, observer, projects, promote |
| contract-first | One contract that both sides of an API generate their types from | none | low | ai-regression-testing, api-design, backend-patterns, frontend-patterns, tdd-workflow |
| conventional-commit-review | Writes the commit message from the staged changes | git | low | coding-standards, git-workflow |
| cost-aware-llm-pipeline | Spending less on model calls: routing, limits, cache | none | low | — |
| cost-tracking | Report of what Claude Code has spent | flow | medium: reads the usage log of the user | cost-aware-llm-pipeline, cost-report, cost-tracker, stop:cost-tracker, strategic-compact, token-budget-advisor |
| council | Four opinions before a doubtful decision | flow | low | architect, architecture-decision-records, code-reviewer, knowledge-ops, planner, santa-method, save-session, search-first |
| council-multi-model | Adds a Codex critique to those four opinions | flow, review | medium: sends the decision to another model with a script | architecture-decision-records, council, santa-method |
| counterparty-channel-discipline | How an agent behaves in chats with outsiders | none | low | — |
| cpp-coding-standards | Modern C++ according to the Core Guidelines | none | low | — |
| cpp-testing | GoogleTest, CTest, coverage and sanitizers | none | low | — |
| crosspost | Publishes the same idea on several networks | none | high: publishes on the user's social accounts | brand-voice, content-engine, x-api |
| csharp-testing | xUnit tests, mocks and integration in .NET | none | low | — |
| customer-billing-ops | Refunds and subscriptions of customers | none | high: acts on real billing accounts | — |
| customs-trade-compliance | Customs: tariffs, documents, duties | none | low: licence Apache-2.0, not MIT | — |
| dart-flutter-patterns | State, navigation and network in Flutter | none | low | flutter-dart-code-review |
| dashboard-builder | Monitoring dashboards that answer a question | none | low | backend-patterns, research-ops, terminal-ops |
| data-scraper-agent | Scheduled collection of public data enriched by a model | code, git | high: runs alone, commits and sends data to outside services | — |
| data-throughput-accelerator | Finds what slows a big data load | none | low | — |
| database-migrations | Reversible migrations without downtime, by tool | none | medium: has commands that change a database | — |
| deep-research | Research with sources from the web | none | medium: sends the question to outside services | — |
| deepseek-harness-setup | Installs ECC in another agent | flow | high: installs ECC and its hooks | — |
| defi-amm-security | Security of exchange contracts in Solidity | review | low | — |
| delivery-gate | Does not let Claude finish until some checks pass | flow, review | high: a hook that reads the conversation and blocks | gateguard, growth-log, quality-gate, verification-loop |
| deployment-patterns | Releases, containers, health checks and going back | none | low | — |
| design-system | Extracts colours, type and spacing of an interface into tokens | none | low | docs |
| dev-team | Plays a meeting of a product and development team | flow, plan | low | architect, code-review, code-reviewer, council, epic-decompose, plan, plan-prd, santa-method, save-session, team-builder |
| devfleet | Sends tasks to parallel agents in worktrees | flow, git | high: agents that write and merge through an outside server | — |
| django-celery | Background and scheduled tasks in Django | none | low | django-patterns, django-tdd, python-testing |
| django-patterns | Structure, DRF, ORM and cache in Django | none | low | — |
| django-security | Log-in, permissions, CSRF, XSS and deployment settings in Django | none | low | — |
| django-tdd | Django tests with pytest-django and factories | py-* | low | — |
| django-verification | Full list of checks of a Django project | flow, review | medium: installs packages | — |
| dmux-workflows | Several agents in the panes of a terminal | flow | medium: starts parallel agents | — |
| docker-patterns | Dockerfile and Compose: layers, networks, permissions | none | low | terminal-opener |
| docs-governance | Audit of the roles and links of the documents | docs | medium: brings Python scripts, read-only | ai-regression-testing, architecture-decision-records, living-docs-governance, loop-design-check |
| documentation-lookup | Current documentation of a library instead of memory | none | medium: sends the question to an outside service (Context7) | — |
| dotnet-patterns | C# and .NET: injection, async, records | none | low | — |
| dynamic-workflow-mode | Small harness made for one task | flow | low | eval |
| e2e-testing | Playwright tests: page objects, CI, unstable tests | none | low | — |
| ecc-contribution-review | Prepares a skill to contribute it to ECC | flow | medium: 9 scripts | — |
| ecc-guide | Answers questions about ECC | flow | low | harness-audit, project-init, security-scan, skill-create, skill-health |
| ecc-recipes | Which ECC commands to use for a job | flow | low | code-review, continuous-learning, ecc-guide, epic-claim, epic-decompose, epic-publish, epic-review, epic-sync, epic-unblock, epic-validate, evolve, gan-build, gan-design, go-build, go-review, go-test, hookify, hookify-configure, hookify-list, instinct-status, loop-start, loop-status, multi-execute, multi-plan, multi-workflow, orch-fix-defect, plan-prd, prompt-optimizer, prp-commit, prp-implement, prp-plan, prp-pr, prp-prd, santa-loop |
| ecc-tools-cost-audit | Audit of the spending of an ECC product | flow | low | agentic-engineering, autonomous-loops, customer-billing-ops, search-first, security-review, tdd-workflow, verification-loop |
| email-ops | Sorts and sends mail | none | high: reads and sends the user's mail | brand-voice, customer-billing-ops, investor-outreach, knowledge-ops, messages-ops, research-ops |
| energy-procurement | Purchase of electricity and gas for companies | none | low: licence Apache-2.0, not MIT | — |
| enterprise-agent-ops | Operation of agents that run for a long time | none | low | — |
| error-handling | Typed errors, retries and messages in TypeScript, Python and Go | none | low | — |
| esign-field-placement | Places the fields of an electronic signature | none | high: prepares contracts in an outside service | master-agreement-generator |
| eval-harness | Evaluations of a capability before and after coding it | flow | low | eval |
| evm-token-decimals | Decimals of each token on Ethereum chains | none | low | — |
| exa-search | Web search with Exa | none | medium: outside service with its key | deep-research, market-research |
| fal-ai-media | Images, video and audio with fal.ai | none | medium: outside paid service with its key | content-engine, tasteforge-video, video-editing, videodb |
| fastapi-patterns | Structure, schemas, dependencies and permissions in FastAPI | none | low | — |
| finance-billing-ops | Income, prices and refunds of a product | none | high: reads real billing data | customer-billing-ops, github-ops, market-research, research-ops, verification-loop |
| flox-environments | Reproducible environments with Flox | none | medium: installs system software | — |
| flutter-dart-code-review | Review list for Flutter | review | low | — |
| foundation-models-on-device | Apple's model on the device | none | low | — |
| frontend-a11y | Accessible forms, dialogs and keyboard use in React | none | low | design-system, frontend-patterns, motion-foundations, motion-patterns |
| frontend-design-direction | Visual direction for an interface, before coding it | none | low | accessibility |
| frontend-patterns | Components, state and performance in React and Next.js | none | low | — |
| frontend-slides | Presentations in HTML | none | medium: its scripts install packages | e2e-testing, frontend-patterns, liquid-glass-design |
| fsharp-testing | Tests in F#, also by properties | none | low | csharp-testing, dotnet-patterns |
| gan-style-harness | One agent builds and another marks it, in rounds | flow, code, review | high: runs agents alone with permission to write | gan-build, gan-design, planner |
| gateguard | Stops the first edit until the agent shows facts | flow | high: a hook that blocks Claude's tools | code-reviewer, gateguard-fact-force, safety-guard |
| generating-python-installer | Small Windows installers for a Python app | none | medium: installs compilers and packers | — |
| git-workflow | Branches, commits, merges and conflicts | git | medium: has commands that rewrite history | — |
| github-ops | Issues, PRs, CI and releases with gh | git | high: merges, closes and publishes on GitHub in the user's name | — |
| godot-patterns | GDScript: scenes, signals, resources | none | low | gdscript-reviewer, godot-testing, python-patterns |
| godot-testing | Tests of Godot projects | none | low | gdscript-reviewer, godot-patterns, tdd-guide, tdd-workflow |
| golang-patterns | Idiomatic Go: errors, interfaces, concurrency, packages | none | low | — |
| golang-testing | Table tests, benchmarks, fuzzing and coverage in Go | none | low | — |
| google-workspace-ops | Work on documents and sheets of Google Drive | none | high: reads and changes the user's documents | — |
| growth-log | Notes of what was learnt in each job | docs | low | delivery-gate |
| healthcare-cdss-patterns | Software that helps with clinical decisions | none | low | — |
| healthcare-emr-patterns | Medical record software | none | low | — |
| healthcare-eval-harness | Patient safety tests before deploying | review | low | — |
| healthcare-phi-compliance | Protection of health data | none | low | — |
| hermes-imports | Turns workflows of another agent into ECC skills | flow | high: reads the user's private workspace | — |
| hexagonal-architecture | Ports and adapters with examples in four languages | none | low | — |
| hipaa-compliance | Entry point for the US health privacy law | none | low | healthcare-emr-patterns, healthcare-eval-harness, healthcare-phi-compliance, healthcare-reviewer, security-review |
| homelab-network-readiness | List to check before changing a home network | none | low | homelab-network-setup, network-config-validation, network-interface-health |
| homelab-network-setup | Addresses, DHCP and DNS at home | none | low | network-config-validation, network-interface-health |
| homelab-pihole-dns | Installation and repair of Pi-hole | none | medium: commands as root on the network's DNS | homelab-network-setup, homelab-vlan-segmentation, homelab-wireguard-vpn |
| homelab-vlan-segmentation | Separate networks at home | none | low | homelab-network-setup, homelab-pihole-dns, homelab-wireguard-vpn |
| homelab-wireguard-vpn | Own VPN with WireGuard | none | medium: commands as root and private keys | homelab-network-setup, homelab-pihole-dns, homelab-vlan-segmentation |
| hookify-rules | Rules that warn or block the agent | flow | medium: creates rules that run on hooks | hookify, hookify-configure, hookify-help, hookify-list |
| i18n-sync | Translation files in step with the source | none | low | frontend-patterns, seo |
| inherit-legacy-style | Writes down the hidden conventions of an old project | plan, docs | medium: can install a hook to enforce them | code-review |
| intent-driven-development | Turns a vague request into criteria that can be checked | plan | low | — |
| inventory-demand-planning | Stock and demand of shops | none | low: licence Apache-2.0, not MIT | — |
| investor-materials | Documents to raise money | none | low | frontend-slides |
| investor-outreach | Messages to investors | none | low | brand-voice |
| ios-icon-gen | Icons for Xcode | none | medium: scripts that download from an outside API | — |
| issue-review | Reviews an issue against the code | review, git | medium: can comment and label on GitHub, if asked | code-review, github-ops, project-flow-ops |
| iterative-retrieval | Gives a subagent the context it lacks, in rounds | flow | low | continuous-learning |
| ito-baskets | Data of prediction markets | none | medium: outside service with its key | deep-research, exa-search, ito-compute, market-research, prediction-market-risk-review, x-api |
| ito-compute | Rents graphics cards | none | high: makes purchase requests with the user's account | — |
| ito-inference | Serves a model on rented machines | none | medium: acts on a paid booking | ito-compute |
| ito-training | Trains a model on rented machines | none | medium: acts on a paid booking | ito-compute |
| java-coding-standards | Java style for Spring Boot and Quarkus | none | low | — |
| jira-integration | Reads and updates Jira tickets | git | medium: changes tickets with the user's token | — |
| jpa-patterns | JPA entities, relations and queries | none | low | — |
| knowledge-ops | Organises notes in several stores | flow | high: copies the user's private notes between services | — |
| kotlin-coroutines-flows | Coroutines and Flow on Android | none | low | android-clean-architecture, compose-multiplatform-patterns |
| kotlin-exposed-patterns | Database access with Exposed | none | low | — |
| kotlin-ktor-patterns | Servers with Ktor | none | low | — |
| kotlin-patterns | Idiomatic Kotlin | none | low | — |
| kotlin-testing | Tests with Kotest and MockK | none | low | — |
| kubernetes-patterns | Workloads, permissions, probes and limits in Kubernetes | none | low | deployment-patterns, docker-patterns, git-workflow, security-review |
| laravel-patterns | Controllers, services, Eloquent and queues in Laravel | none | low | — |
| laravel-plugin-discovery | Finds Laravel packages and looks at their health | none | medium: sends searches to an outside service | documentation-lookup, laravel-patterns, laravel-security, laravel-tdd |
| laravel-security | Log-in, permissions, mass assignment, CSRF and files in Laravel | none | low | backend-patterns, laravel-patterns, laravel-tdd |
| laravel-tdd | Laravel tests with PHPUnit or Pest | none | low | backend-patterns, laravel-patterns, laravel-security, tdd-workflow |
| laravel-verification | Full list of checks of a Laravel project | flow, review | low | — |
| latency-critical-systems | Measures and lowers the delay of real-time systems | none | low | — |
| lead-intelligence | Finds possible customers and writes to them | none | high: collects personal data and can send messages | brand-voice, connections-optimizer, enrichment-agent, mutual-mapper, outreach-drafter, signal-scorer, social-graph-ranker |
| leanrea | Looks inside a program without its source code | none | medium: reverse engineering; needs permission of the owner | — |
| liquid-glass-design | Glass effect of iOS 26 | none | low | — |
| living-docs-governance | Gives each document one role so that it does not get old | docs | medium: changes the agent's instruction files | codebase-onboarding, module-governance |
| llm-trading-agent-security | Limits and keys of an agent that trades | none | low | — |
| logistics-exception-management | Delays, damage and claims in freight | none | low: licence Apache-2.0, not MIT | — |
| loop-design-check | Finds why a loop of agents would never end or cheat | flow | low | autonomous-loops, continuous-agent-loop |
| mailtrap-email-integration | Sends application mail with Mailtrap | none | medium: outside service with its key | — |
| make-interfaces-feel-better | Small details that make an interface feel finished | none | low | — |
| manim-video | Animated explanations with Manim | none | low | content-engine, remotion-video-creation, video-editing |
| market-research | Market studies with sources | none | low | — |
| marketing-campaign | A whole marketing campaign | none | low | brand-voice, content-engine, crosspost, market-research, seo |
| master-agreement-generator | Drafts of contracts from a template | none | medium: runs a script; a lawyer has to read the result | esign-field-placement, operator-approval-loop |
| mcp-dependency-review | Finds MCP servers whose version is not fixed | review | low | mcp-server-patterns, security-review, security-scan |
| mcp-server-patterns | MCP servers in TypeScript | none | low | — |
| messages-ops | Reads the user's messages | none | high: reads private chats and one-time log-in codes | connections-optimizer, email-ops, knowledge-ops, lead-intelligence |
| metric-reconciliation | Why two reports give different numbers | none | low | cost-tracking, customer-billing-ops, dashboard-builder, finance-billing-ops, production-audit, verification-loop |
| ml-adoption-playbook | Adds machine learning to a project that has none | plan | low | django-patterns, fastapi-patterns, mle-workflow, pytorch-patterns |
| mle-workflow | Machine learning in production, from data to going back | flow | low | accessibility, ai-regression-testing, api-design, architecture-decision-records, backend-patterns, browser-qa, build-fix, canary-watch, clickhouse-io, code-reviewer, code-tour, codebase-onboarding, cost-aware-llm-pipeline, dashboard-builder, database-migrations, database-reviewer, deployment-patterns, dmux-workflows, doc-updater, docker-patterns, documentation-lookup, e2e-testing, eval-harness, feature-dev, git-workflow, github-ops, mle-reviewer, opensource-pipeline, performance-optimizer, postgres-patterns, pr-test-analyzer, product-capability, python-patterns, python-testing, pytorch-patterns, quality-gate, repo-scan, search-first, security-review, security-scan, silent-failure-hunter, strategic-compact, tdd-workflow, test-coverage, token-budget-advisor, verification-loop |
| module-governance | Local instructions and owner of each module | docs | medium: writes instruction files for agents | architecture-decision-records, change-impact, context-and-decisions, contract-first, docs-governance, living-docs-governance |
| module-regression | Which modules to test after a change in another | flow | low | ai-regression-testing, change-impact, contract-first, test-collaboration |
| motion-advanced | Gestures, drag and text animations in React | none | low | motion-foundations, motion-patterns |
| motion-foundations | Base values and limits of animations in React | none | low | motion-advanced, motion-patterns |
| motion-patterns | Ready animations for common parts in React | none | low | motion-advanced, motion-foundations |
| mybatis-patterns | Java data access with MyBatis | none | low | database-migrations, mysql-patterns, postgres-patterns, security-review, springboot-patterns |
| mysql-patterns | Tables, indexes, transactions and replicas in MySQL | none | low | backend-patterns, database-migrations, database-reviewer, postgres-patterns, security-review |
| nanoclaw-repl | ECC's own chat console | flow | medium: another way to run Claude | — |
| nasiko-control-plane | Installs and removes an experimental tool | flow | high: installs an outside program that can send usage data | — |
| nestjs-patterns | Modules, validation and guards in NestJS | none | low | — |
| netmiko-ssh-automation | Network devices from Python through SSH | none | medium: changes devices with real credentials | cisco-ios-patterns, network-config-validation, network-interface-health |
| network-bgp-diagnostics | Diagnosis of BGP without changing anything | none | low | cisco-ios-patterns, network-config-validation, network-interface-health |
| network-config-validation | Checks a network configuration before applying it | review | low | network-config-reviewer, network-interface-health, network-troubleshooter |
| network-interface-health | Errors and losses of a network interface | none | low | homelab-network-setup, network-config-validation, network-troubleshooter |
| nextjs-turbopack | Next.js 16 and its bundler | none | low | — |
| nodejs-keccak256 | The right hash for Ethereum in Node | none | low | — |
| nutrient-document-processing | Converts, reads and signs documents | none | high: uploads the user's documents to an outside service | — |
| nuxt4-patterns | Data, hydration and routes in Nuxt 4 | none | low | — |
| openclaw-persona-forge | Characters for another agent, in Chinese | none | low | error-handling |
| opensource-pipeline | Publishes a private project in three steps | flow, git | high: creates and pushes a public repository, after asking | opensource-forker, opensource-packager, opensource-sanitizer, security-review |
| operator-approval-loop | A person approves what an agent is going to send | none | low | counterparty-channel-discipline |
| orch-add-feature | A new feature with the chain of ECC agents | flow, plan, code, git | medium: replaces our whole cycle | feature-dev, orch-change-feature, orch-fix-defect, orch-pipeline, security-reviewer |
| orch-build-mvp | A first product from a document | flow, plan, code, git | medium: replaces our whole cycle | gan-build, gan-evaluator, gan-generator, gan-planner, orch-pipeline, security-reviewer |
| orch-change-feature | A change of behaviour with the chain of ECC agents | flow, plan, code, git | medium: replaces our whole cycle | orch-add-feature, orch-fix-defect, orch-pipeline, planner, security-reviewer |
| orch-fix-defect | A bug with the chain of ECC agents | flow, plan, code, git | medium: replaces our whole cycle | build-error-resolver, build-fix, code-explorer, orch-add-feature, orch-change-feature, orch-pipeline, security-reviewer |
| orch-pipeline | The engine of the other orch skills | flow, plan, code, review, git | medium: replaces our whole cycle | architect, build-error-resolver, build-fix, code-architect, code-explorer, code-review, code-reviewer, feature-dev, gan-build, gan-evaluator, gan-generator, orch-add-feature, orch-build-mvp, orch-change-feature, orch-fix-defect, orch-refine-code, plan, planner, python-reviewer, refactor-clean, security-reviewer, tdd-guide, tdd-workflow, typescript-reviewer |
| orch-refine-code | A refactor with the chain of ECC agents | flow, code, git | medium: replaces our whole cycle | orch-change-feature, orch-fix-defect, orch-pipeline, refactor-cleaner |
| osint-investigation | Research with open sources and few clues | none | medium: can touch people's private life; licence CC-BY-SA, not MIT | deep-research, exa-search, research-ops, security-review |
| parallel-execution-optimizer | Splits a job into lanes that run at once | flow | low | — |
| perl-patterns | Modern Perl | none | low | perl-security |
| perl-security | Input, processes and database in Perl | none | low | — |
| perl-testing | Tests in Perl | none | low | — |
| plan-canvas | Shows a plan in the browser to comment on it | plan, flow | medium: starts a local server and uses a hook | code-review, frontend-design-direction, plan, stop:plan-canvas-pending |
| plan-orchestrate | Turns a plan into ECC commands | plan, flow | low | build-fix, code-review, dmux-workflows, loop-start, orch-add-feature, orch-change-feature, orch-fix-defect, orch-refine-code, orchestrate, plan, python-reviewer, security-scan, tdd-guide, test-coverage, update-docs |
| plankton-code-quality | Formats and repairs each file as it is written | flow, code | high: hooks that start Claude to rewrite code | security-reviewer, verification-loop |
| platform-factory | Container images with proof of their origin | flow | medium: installs a tool and its hook | deployment-patterns, docker-patterns, kubernetes-patterns, security-review |
| postgres-patterns | Indexes, types, row security and slow queries in PostgreSQL | none | low | backend-patterns, clickhouse-io, database-reviewer |
| prediction-market-oracle-research | Prediction markets as a source of data | none | low | llm-trading-agent-security |
| prediction-market-risk-review | Risks of working with prediction markets | review | low | — |
| prisma-patterns | Schema, queries and traps of Prisma | none | low | backend-patterns, database-migrations, nestjs-patterns, postgres-patterns |
| product-capability | Turns a product idea into limits and interfaces | plan | low | api-connector-builder, dashboard-builder, project-flow-ops, tdd-workflow, verification-loop, workspace-surface-audit |
| product-lens | Should this be built at all | plan | low | browser-qa, canary-watch, design-system, product-capability |
| production-audit | What would break in production | review | low | deployment-patterns, e2e-testing, security-review, tdd-workflow, verification-loop |
| production-scheduling | Order of work in a factory | none | low: licence Apache-2.0, not MIT | — |
| project-flow-ops | Issues and PRs between GitHub and Linear | git | medium: changes issues in two services | — |
| prompt-caching-strategy | Orders a prompt so that its cache is used | none | low | context-budget, cost-aware-llm-pipeline, prompt-optimizer |
| prompt-optimizer | Rewrites a prompt with ECC commands | flow | low | android-clean-architecture, backend-patterns, blueprint, build-error-resolver, build-fix, code-review, code-reviewer, coding-standards, compose-multiplatform-patterns, configure-ecc, cost-aware-llm-pipeline, cpp-coding-standards, cpp-testing, database-reviewer, deployment-patterns, django-patterns, django-security, django-tdd, django-verification, doc-updater, docker-patterns, e2e, e2e-runner, frontend-patterns, go-build-resolver, go-review, go-reviewer, golang-patterns, golang-testing, iterative-retrieval, java-coding-standards, java-reviewer, jpa-patterns, kotlin-coroutines-flows, kotlin-reviewer, perl-patterns, perl-security, perl-testing, plan, postgres-patterns, prompt-optimize, python-patterns, python-reviewer, python-testing, quarkus-patterns, quarkus-security, quarkus-tdd, quarkus-verification, refactor-clean, refactor-cleaner, resume-session, save-session, search-first, security-reviewer, skill-stocktake, springboot-patterns, springboot-security, springboot-tdd, springboot-verification, strategic-compact, swift-actor-persistence, swift-concurrency-6-2, swift-protocol-di-testing, swiftui-patterns, tdd, tdd-guide, tdd-workflow, test-coverage, update-codemaps, update-docs, verification-loop, verify |
| python-patterns | Idiomatic Python | py-* | low | — |
| python-testing | Tests with pytest | py-* | low | — |
| pytorch-patterns | Training loops and data loading in PyTorch | none | low | — |
| quality-nonconformance | Quality faults in regulated factories | none | low: licence Apache-2.0, not MIT | — |
| quarkus-patterns | Services with Quarkus and Camel | none | low | — |
| quarkus-security | Tokens, roles and validation in Quarkus | none | low | — |
| quarkus-tdd | Quarkus tests | none | low | — |
| quarkus-verification | Full list of checks of a Quarkus project | flow, review | low | — |
| rails-patterns | Structure of a Rails app | none | low | backend-patterns |
| rails-security | Permissions, files and secrets in Rails | none | low | rails-patterns, security-review |
| ralphinho-rfc-pipeline | Splits a big proposal among agents and merges the parts | flow, plan, git | medium: agents that merge in a queue | — |
| react-native-patterns | Apps with Expo: navigation, data, lists | none | low | coding-standards, e2e-testing, frontend-patterns, security-review, tdd-workflow |
| react-patterns | Hooks, server and client limits, forms and state in React 18 and 19 | none | low | accessibility, angular-developer, frontend-patterns, react-build, react-build-resolver, react-native-patterns, react-performance, react-review, react-reviewer, react-test, react-testing |
| react-performance | Waterfalls, bundle size and renders in React and Next.js | none | low: based on a text by Vercel, to be credited | accessibility, frontend-patterns, nextjs-turbopack, react-build, react-build-resolver, react-patterns, react-review, react-reviewer, react-test, react-testing |
| react-testing | Component tests with Testing Library, Vitest and MSW | none | low | accessibility, e2e-testing, react-patterns, react-review, react-reviewer, react-test, tdd-guide, tdd-workflow |
| recsys-pipeline-architect | Systems that choose and order recommendations | none | low: asks to be used for any ranking | — |
| recursive-decision-ledger | Repeats a decision and writes down each try | flow | low | — |
| redis-patterns | Cache, locks, limits and queues with Redis | none | low | backend-patterns, database-migrations, database-reviewer, django-patterns, postgres-patterns |
| regex-vs-llm-structured-text | When to parse with rules and when with a model | none | low | — |
| remotion-video-creation | Videos made with React | none | low | — |
| repo-scan | Installs an outside tool that audits code | flow | high: clones and installs code from another repository | — |
| research-ops | Current facts with their proof | none | low | deep-research, exa-search, knowledge-ops, lead-intelligence, market-research |
| returns-reverse-logistics | Returns and guarantees in shops | none | low: licence Apache-2.0, not MIT | — |
| roundhouse-x402 | Finds and pays services with cryptocurrency | none | high: moves money with a wallet | agent-payment-x402, verify |
| rules-distill | Turns what several skills repeat into a rule | flow | medium: changes the user's rules; 2 scripts | agent-harness-construction, continuous-agent-loop, iterative-retrieval, skill-stocktake |
| rust-patterns | Idiomatic Rust: ownership, errors, traits | none | low | — |
| rust-testing | Tests in Rust | none | low | — |
| safety-guard | Asks before a destructive command | flow | low: it is only advice; our guards already block | — |
| santa-method | Two reviewers have to approve | review, flow | low | verification-loop |
| scientific-db-openalex-database | Scholarly works in OpenAlex | none | low | scientific-db-pubmed-database, scientific-thinking-literature-review |
| scientific-db-pubmed-database | Medical articles in PubMed | none | low | — |
| scientific-db-uspto-database | Patents and trademarks of the United States | none | low | — |
| scientific-pkg-gget | Genomic queries | none | low | — |
| scientific-thinking-literature-review | Review of scientific literature | none | low | — |
| scientific-thinking-scholar-evaluation | Judges a scientific paper | none | low | — |
| search-first | Looks for something already made before coding | plan | low | architect, iterative-retrieval, planner |
| security-bounty-hunter | Looks for faults that a reward programme would pay | review | medium: offensive; only with permission of the owner | — |
| security-review | Security list: secrets, input, log-in, permissions, dependencies | review | low | — |
| security-scan | Audits the configuration of Claude Code | review | medium: runs an outside package on the user's configuration | — |
| seo | Technical and content improvements for search engines | none | low | brand-voice, frontend-patterns, market-research, seo-specialist |
| short-video-distribution | Publishes a short video | none | high: publishes on the user's social accounts | brand-voice, content-engine, crosspost, manim-video, remotion-video-creation, social-publisher, video-editing, videodb, x-api |
| skill-comply | Measures whether agents obey a skill | flow | high: 20 scripts that run Claude and commands | git-workflow, search-first |
| skill-host-compat | Whether an ECC skill works in other agents | flow | low | skill-comply, skill-scout, skill-stocktake |
| skill-scout | Looks for a skill before writing one | flow | medium: proposes skills of third parties | agent-sort, article-writing, content-engine, search-first, skill-stocktake |
| skill-stocktake | Audits the quality of the user's skills | flow | medium: 3 scripts that read the user's configuration | continuous-learning-v2, python-patterns |
| social-graph-ranker | Who can introduce you to someone | none | high: uses the user's private contacts | brand-voice, connections-optimizer, lead-intelligence, x-api |
| social-publisher | Publishes on 13 networks | none | high: publishes through an outside service | social-graph-ranker, x-api |
| springboot-patterns | Layers, data and cache in Spring Boot | none | low | — |
| springboot-security | Log-in, permissions and headers in Spring Boot | none | low | — |
| springboot-tdd | Spring Boot tests | none | low | — |
| springboot-verification | Full list of checks of a Spring Boot project | flow, review | low | — |
| story-lifecycle | Epics, stories and sprints in files | plan, flow | medium: brings a script; another plan next to ours | architect, code-reviewer, council, epic-claim, epic-decompose, epic-sync, go-reviewer, plan-prd, project-flow-ops, python-reviewer, rust-reviewer, tdd-guide, tdd-workflow, typescript-reviewer, verification-loop |
| strategic-compact | When to compact the conversation | flow | medium: a hook that counts calls | continuous-learning, deployment-patterns, pre:edit-write:suggest-compact, suggest-compact, tdd, tdd-workflow |
| swift-actor-persistence | Saves data in Swift without races | none | low | — |
| swift-concurrency-6-2 | Concurrency of Swift 6.2 | none | low | — |
| swift-protocol-di-testing | Swift code that can be tested | none | low | — |
| swiftui-patterns | State, views and navigation in SwiftUI | none | low | swift-actor-persistence, swift-protocol-di-testing |
| taste | Style for music videos | none | low | content-engine, fal-ai-media, frontend-design-direction, motion-advanced, motion-foundations, motion-patterns, remotion-video-creation, video-editing, videodb |
| taste-application | Makes a video in a given style | none | medium: 61 scripts and a paid outside service | taste-distillation |
| taste-distillation | Takes the style out of other videos | none | medium: 12 scripts and a paid outside service | taste-application |
| tasteforge-video | Searches and edits video by taste | none | low | content-engine, fal-ai-media, taste, taste-application, taste-distillation, video-editing |
| tdd-workflow | Test first, code after, refactor at the end | code, flow, git | low | bun-runtime, plan, pr, tdd |
| team-agent-orchestration | Board and owners for a group of agents | flow | low | — |
| team-builder | Chooses agents and starts them together | flow | medium: starts any agent it finds | architect, code-reviewer, security-reviewer, seo-specialist, tdd-guide |
| terminal-opener | Opens a program in a visible terminal | none | medium: a script that runs the program it is given | — |
| terminal-ops | Runs commands and shows the proof | flow, git | medium: repairs and pushes | github-ops, knowledge-ops, security-review, tdd-workflow, verification-loop |
| terraform-patterns | Modules, state and secrets in Terraform | none | low | database-migrations, deployment-patterns, docker-patterns, kubernetes-patterns, security-review |
| test-collaboration | Register that links each test to its requirement | plan, docs | low | ai-regression-testing, contract-first, e2e, living-docs-governance, module-regression |
| tinystruct-patterns | The tinystruct framework for Java | none | medium: its launcher can install Java without asking | — |
| token-budget-advisor | Asks how long the answer should be | flow | low | context-budget |
| token-card | Card with the tokens used, for a README | git | medium: reads the user's session logs and commits | cost-report, stop:cost-tracker |
| typescript-patterns | Strict types, narrowing, generics and errors in TypeScript | none | low | frontend-patterns, nestjs-patterns, prisma-patterns |
| ui-canvas | Edits a component by hand in the browser | flow | medium: starts a local server | plan-canvas |
| ui-demo | Records a video of a web app | none | low | — |
| ui-to-vue | Screenshots to Vue components | code | medium: runs an outside package that needs the key of a paid service | — |
| uncloud | Services on a cluster of own machines | none | medium: deploys and changes machines | — |
| unified-memory | Memory shared between different agents | flow | medium: what one agent writes, others read as true | — |
| unified-notifications-ops | Orders alerts from several services | flow | high: reads and sends through the user's accounts | customer-billing-ops, github-ops, knowledge-ops, project-flow-ops, workspace-surface-audit |
| verification-loop | List of checks before a PR | flow, review | low | verify |
| video-editing | Edits real footage with several tools | none | medium: paid outside services | content-engine, fal-ai-media, taste, taste-application, taste-distillation, videodb |
| videodb | Searches and edits video in a service | none | medium: uploads video, and can record the screen | — |
| visa-doc-translate | Translates visa documents | none | high: reads identity and bank documents, tells the agent not to ask, and installs packages | — |
| vite-patterns | Configuration, plugins and bundles in Vite | none | low | docker-patterns, frontend-patterns, nextjs-turbopack |
| vue-patterns | Composition, Pinia and routes in Vue 3 | none | low | accessibility, coding-standards, frontend-patterns |
| web-perimeter-owasp-2025-audit | Looks at a public site from outside | review | medium: sends requests to a site; only with permission of the owner | — |
| windows-desktop-e2e | Tests of Windows programs | none | medium: controls the desktop | cpp-coding-standards, cpp-testing, e2e-testing |
| workspace-surface-audit | What the agent has installed and what it lacks | flow | medium: looks at the variables and connectors of the user | — |
| x-api | Reads and publishes on X | none | high: publishes with the user's keys | brand-voice, connections-optimizer, content-engine, crosspost |
| yoruba-localization-testing | Yoruba and English interfaces | none | low | accessibility, frontend-patterns, i18n-sync, tdd-workflow |

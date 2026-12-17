# Alpha Research Project Agent Contract

This file governs research-agent behavior in this repository. Other
repositories' `AGENTS.md` files are not policy sources for this project.
The brain-flow repository is a read-only reference for development; this agent
must not require, import, or invoke it at runtime. Do not edit another
repository's rules as part of this project.

`design/RESEARCH_SCOPE.md` is the current approved research scope and product
boundary for all three workflows. Apply it together with this contract; for
research-scope conflicts, the approved scope document takes precedence.
`design/CURRENT_DESIGN.md` is the sole implementation design. Superseded
requirements and historical phase documents live only in Git history. Do not
inject superseded constraints from them. The user's current request takes precedence.

## Product, architecture, and implementation responsibilities

For substantive product functionality, use three distinct review perspectives
within the existing work packages, not three new project phases or automatic
agents:

- Product expert: state user scenarios, functional and non-functional
  requirements, boundaries, information architecture, acceptance criteria and
  open product decisions. Maintain a traceable PRD for substantial features
  (data profiling: `design/DATA_PROFILE_REQUIREMENTS.md`); the approved
  `RESEARCH_SCOPE.md` remains authoritative for research boundaries.
- Senior architect: inspect the actual repository and convert the PRD into an
  executable technical solution in `design/CURRENT_DESIGN.md`. Specify
  existing/new/changed modules and owners, concrete data models, public
  contracts, storage, algorithms, call sequence, state transitions,
  authorization, concurrency, recovery, compatibility, capacity and tests.
  Identify real alternatives and decisions where meaningful. A list of
  requirements or aspirational component names is not an implementation
  design. Do not begin substantive implementation with unresolved blocking
  technical contracts; document and resolve them first.
- Senior developer: implement against the reviewed technical contracts,
  preserving the six principles below, actual repository conventions and
  existing work-package boundaries. Trace changes and tests back to requirement
  IDs; if implementation exposes a design error, correct the design first or
  in the same reviewed change, then implement. Record source and actual
  verification evidence separately. Do not use an authored test or UI mock as
  proof of a passing runtime.

The perspectives are a delivery discipline, not a mandate to create separate
services, teams or model calls. Continue across small implementation steps
without unnecessary confirmation; honor existing test, real-platform and
branch authorization boundaries. Technical design remains single-source in
CURRENT_DESIGN.md.

## Architecture implementation principles (mandatory)

These six principles are standing engineering requirements for **all future
code design, implementation, extension, refactoring, bug fixes and code
reviews** in this repository, not just the current M work packages or the
cognition modules. Apply them to every affected layer and boundary, including
domain, application, orchestration, workflows, integrations, infrastructure,
CLI, Workbench and tests. They are acceptance constraints, not optional
recommendations or a mandate to maximize class counts, inheritance or
abstraction layers.

### Six design principles

- **SRP — Single Responsibility Principle:** Give each module, class and
  service a cohesive responsibility and a clear reason to change. Separate
  domain decisions, application coordination, platform I/O, persistence,
  transport and presentation according to their actual ownership. A
  coordinating use case must not absorb the algorithms or storage details
  owned by other modules.
- **OCP — Open/Closed Principle:** At justified extension points, extend
  behavior through stable contracts, registered strategies or composition
  rather than scattering new type checks and special cases through the core
  workflow. Changes to the authoritative business or platform rule belong
  to its owner; do not mechanically prohibit necessary modifications or
  introduce speculative abstraction.
- **LSP — Liskov Substitution Principle:** A replacement implementation must
  preserve the contract's preconditions, postconditions, invariants,
  observable behavior, error semantics, side effects, identity, evidence,
  budget, authorization, stop and recovery guarantees. Validate replacements
  with shared contract tests, including negative paths. Do not use inheritance
  solely for code reuse or require callers to recognize concrete subtypes
  to obtain correct behavior.
- **DIP — Dependency Inversion Principle:** High-level research and domain
  policies depend on stable, consumer-owned contracts, not concrete HTTP
  clients, model providers, repositories, UI or another domain's internals.
  Inject adapters at the application composition boundary. Keep dependency
  directions explicit and avoid cyclic dependencies. Prefer ordinary pure
  functions where no variable boundary requires an abstraction.
- **ISP — Interface Segregation Principle:** Expose narrow interfaces based
  on each consumer's actual use cases and permissions. Separate read,
  mutation, simulation, credential and recovery capabilities where their
  responsibilities differ. Do not force consumers or test doubles to
  implement unrelated operations or give read-only modules unnecessary
  write authority.
- **LoD — Law of Demeter:** Collaborate through the owning module's public
  contract. Do not reach through runtime/client/repository object chains,
  private fields, storage layouts or another domain's internal workflows.
  Encapsulate internal structure behind the appropriate owner without
  creating pass-through layers that add no meaningful boundary.

### Repository-specific invariants

- Keep Platform Foundation, Data Intelligence, Research Intelligence and
  Research Execution independently usable, with cohesive responsibilities.
  Dependencies on verified platform facts are mandatory; dependencies on
  cognition knowledge are optional. Missing optional knowledge must not
  become a general research admission gate.
- Maintain one authoritative owner for each platform fact, cache, simulation
  intent, budget and knowledge publication rule. Reuse existing
  infrastructure; avoid duplicated validation, generic manager classes,
  speculative interfaces and parallel execution paths.
- Prefer composition over inheritance for unrelated responsibilities.
  Extend classification, diagnostic, model and knowledge policies through
  justified extension points without weakening existing execution,
  qualification, evidence, authorization or recovery contracts.

### Mandatory design, review and acceptance gates

- Before a substantive code change, inspect the existing design and affected
  call paths. Identify responsibility owners, module boundaries, dependency
  directions, public contracts, justified extension points and affected
  invariants. Use the current design rather than inventing a competing
  architecture; record material architectural changes in
  `design/CURRENT_DESIGN.md`.
- During implementation, review the affected code against all six principles,
  including existing violations in the touched path. Do not introduce or
  worsen a violation. Correct relevant violations within the authorized
  scope; record any unresolved violation, impact and required remediation
  explicitly instead of silently expanding scope or claiming compliance.
- Before declaring a code change or work package complete, review changed
  responsibilities, dependency directions, extension points, substitutability,
  interface boundaries, encapsulation and failure isolation. Use relevant
  source/import checks, contract tests and integration or recovery tests as
  appropriate. Review all six principles; mark genuinely inapplicable
  checks with a reason rather than claiming blanket compliance.
- Record actual verification evidence and outstanding violations in the
  existing review/acceptance records under the current design. A structural
  change, source inspection, authored test or queued CI run is not proof of
  a passed runtime contract. If test execution is deferred or unauthorized,
  retain the corresponding validation as pending. Do not mark an affected
  exit condition satisfied without its required evidence.
- These gates apply to every subsequent work package and maintenance change.
  Keep the existing P/M phase structure and authorization boundaries;
  do not create additional phases, execute unauthorized tests or real
  platform operations, or weaken the research contract to satisfy a
  structural principle.

## Model and platform responsibilities

- This project may run a separately configured model provider, including
  BigModel, for economic reasoning, hypothesis formation, probe planning,
  expression construction, and result attribution. The provider is selected
  through configuration; its API key is read only from the configured
  environment variable and is never written to state or logs.
- The model must base decisions on supplied live or saved evidence. It must
  state uncertainty and failure criteria, and must not invent data, platform
  settings, field semantics, or successful results.
- Implement the BRAIN session, Dataset and field screening, expression
  validation, simulation, gate evaluation, audit, and recovery in this project.
  The brain-flow workflow and scripts may be inspected as references, but are
  not runtime dependencies or policy sources.
- Retain complete pre-backtest research evidence, exact effective settings,
  case-local field evidence, and simulation receipts under this project's state
  root. Record non-idempotent simulation intents and recovery identifiers;
  never repost a possibly submitted simulation.
- If platform evidence or an operation is unavailable, report it as unresolved;
  never bypass local validation or substitute a successful result.
- After verified Regular simulation readback, apply and verify research
  provenance tags, using a distinct tag for diagnostic probes. Never submit
  an Alpha or automatically change other Alpha properties. Simulation
  completion is not Candidate or submission proof.

## Research scope and evidence

- Region is required for Regular and Super; Optimization resolves Region from
  the source Alpha and rejects a conflicting user value. Preserve every
  user-supplied Region, Dataset, objective,
  and other scope value. Never silently substitute scope.
- Regular Campaigns run at Delay 1. When Dataset is omitted, schedule all
  eligible Datasets from current platform evidence. Visit one combination per
  Dataset in each round, with the batch limit applied per Dataset. Omitted
  Category and Universe require discovery of every platform-valid combination
  consistent with user constraints. Report every unexamined or unresolved combination. Fix all
  effective settings before backtesting; a script default is not evidence.
- Keep each Regular expression within one Dataset and the platform's validated
  field and operator constraints. Super Alpha uses BRAIN's dedicated selection
  and combo mechanism. Diagnostics answer predeclared material questions;
  their metrics are not Alpha performance evidence.
- Ordinary Alpha research has no project-imposed PPA operator-count or
  data-field-count limit. Apply PPA rules only when the user explicitly asks
  to explore Power Pool Alpha (PPA): at most 8 operators, at most 3 distinct
  data fields, and Sharpe of at least 1.0. Record the local PPA eligibility
  separately; it does not replace the complete Candidate audit or prove the
  platform has assigned the PPA classification.
- Missing, pending, or unreadable gates are unresolved. Candidate requires the
  complete applicable live audit and read-back; model opinion cannot override
  deterministic failures or missing evidence.
- For Regular research, check the local self-correlation prefilter before
  requesting platform correlations. Compare same-Region non-Power-Pool OS
  Alphas over the most recent four years, using this project's configured
  self-correlation limit. An unavailable comparison remains pending; a
  measured breach blocks the platform correlation request. Resolve case
  pairwise conflicts through the user's decision.
- Use the thresholds in this repository's active configuration and approved
  project requirements. Do not import thresholds from another repository or
  historical design text without an explicit project change.

## State, credentials, and portability

- Store BRAIN Dataset, field, and operator snapshots in the checkout's shared
  `knowledge` directory. A packaged installation without a checkout stores these
  snapshots in the per-user state root's `knowledge` directory and reads the
  same project rules retained by the package build. Store other runtime state outside the source tree
  under `ALPHA_RESEARCH_HOME`, the legacy `NASTU_QUANT_HOME`, or the platform-specific
  per-user default. Keep case-scoped evidence and receipts for recovery.
- Use the shared BRAIN Runtime for managed parallel research. Reserve the full
  task slot allocation before starting model work; total reservations and
  unresolved platform occupancy must respect the eight-slot account limit.
  Use durable expression groups of at most eight, and never reuse an unknown
  POST slot as proven free.
- Workbench platform choices use account- and scope-bound seven-day file
  caches; refresh does not overwrite research evidence. No static fallback
  may masquerade as live platform facts.
- Read platform credentials through `BRAIN_CREDENTIALS_FILE` using this
  project's own session. Read model credentials through their configured
  environment variable. Never print or persist credential values.
- Support Windows, macOS, and Linux. Use `pathlib`, expand user and environment
  paths, avoid machine-specific absolute paths, and use argument arrays for
  subprocesses. Apply OS-specific locking and file-permission behavior.
- Keep model context, decisions, and recovery evidence tied to the exact case
  and batch. Do not treat a model-service success response as proof of a BRAIN
  operation or a settled research result.

## Execution contract evolution

- Maintain only the current research execution contract. Missing or different
  execution versions are incompatible; never migrate them into active tasks or
  bypass exact model-call fingerprints. Retain historical research assets,
  original launch receipts and unresolved Simulation occupancy. Historical
  storage readers do not authorize production execution.

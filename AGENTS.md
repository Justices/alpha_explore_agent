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

## Architecture implementation principles

- Apply SRP, OCP, LSP, DIP, ISP and the Law of Demeter to new or modified
  modules. Treat these as design and review acceptance constraints, not a
  mandate to maximize class counts, inheritance or abstraction layers.
- Keep Platform Foundation, Data Intelligence, Research Intelligence and
  Research Execution independently usable, with cohesive responsibilities.
  Dependencies on verified platform facts are mandatory; dependencies on
  cognition knowledge are optional. Missing optional knowledge must not
  become a general research admission gate.
- Define consumer-owned, narrow protocols for volatile boundaries; inject
  implementations at the application composition boundary. Domain code
  must not depend on Workbench, a concrete provider, storage implementation,
  or another domain's private workflow. Do not traverse another object's
  internal runtime/client/repository chain across a boundary.
- Extend classification, diagnostic, model and knowledge policies through
  justified extension points. Preserve existing contracts, including error,
  identity, evidence, budget, stop and recovery behavior for substitutes.
  Prefer composition over inheritance for unrelated responsibilities.
- Maintain one owner for each platform fact, cache, simulation intent,
  budget and knowledge publication rule. Reuse existing infrastructure;
  avoid duplicated validation, generic manager classes, speculative
  interfaces and parallel execution paths.
- Before closing an existing M work package, review changed responsibilities,
  dependency directions, extension points, substitutability and failure
  isolation; record actual static/contract-test evidence and outstanding
  violations under the current design. Do not create additional P/M phases.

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

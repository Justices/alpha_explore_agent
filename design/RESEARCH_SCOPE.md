# Research Scope V1.1 and Product Boundaries

Status: approved research scope V1.1 and product boundary, not a statement
that all workflows are implemented. This document records the confirmed
decisions. It does not set numeric thresholds. For research-scope conflicts
with older files, this document takes precedence as stated in the
[agent contract](../AGENTS.md). The [README](../README.md) is the project entrypoint. The implementation design and verification boundaries are defined in [Current Design](CURRENT_DESIGN.md). Superseded requirements,
original design and original knowledge design remain available in Git history,
not as active policy documents.

## 1. Product purpose and workflows

The product researches BRAIN Alphas within an explicit user scope, preserving
evidence and presenting auditable results. V1.1 has three workflows:

1. **Regular Alpha Research:** investigate one or more Datasets in a Region;
   optionally apply a PPA Profile.
2. **BRAIN-native Super Alpha Research:** research Super Alphas using BRAIN's
   dedicated mechanism and its platform-defined eligible input scope.
3. **Alpha Optimization:** investigate independent candidate branches derived
   from a specified existing Regular or Super Alpha.

A workflow is research and evaluation, not a guarantee of a valid, eligible,
submittable, submitted, or active Alpha. The current contract prohibits automatic Alpha submission and property mutation, except the approved Regular research provenance tags.

## 2. Inputs and scope resolution

| Workflow | Required input | Optional inputs and resolution |
| --- | --- | --- |
| Regular Research | Region | Dataset ID(s), Category, Delay, Universe, objective, PPA Profile, budgets and other permitted settings. Dataset may be user-specified or agent-selected. |
| Super Research | Region | Objective, budgets and other inputs supported by BRAIN's Super mechanism. Eligible Dataset/input scope comes entirely from that mechanism. |
| Optimization | Alpha ID | Objective, budgets and compatible constraints. Read the original Alpha's type and settings from platform evidence; support both Regular and Super. |

Region is mandatory for research campaigns. For Optimization the Alpha ID is
mandatory; resolve and record the source Region from the Alpha and reject any
conflicting user-supplied Region. Do not infer missing source facts.

User-specified scope values are hard constraints. Validate them against current
platform evidence and each other; an invalid, unavailable, inaccessible or
conflicting value must be reported, never silently replaced or broadened.
Changing an established scope requires the approval required by the agent
contract. Other effective settings must be supported by evidence and fixed
before each backtest.

Regular Research runs at Delay 1. Omitted Category or Universe means the **full set
of platform-valid combinations** consistent with the Region, Dataset and other
user constraints. This is a coverage obligation, not permission to invent a
Cartesian product: validate combinations against current platform evidence.
Plan and record the eligible set, the order of work, and any unavailable
evidence. Configured budgets may limit what is actually explored; report the
unexplored or unresolved remainder and do not call a budget-limited run
exhaustive. When Dataset is omitted, a Regular Campaign schedules all verified
eligible Datasets by ID. Each round visits one combination per Dataset before
returning for the next combination. The batch limit applies per Dataset. A
fixed Dataset with no valid combination is reported as such. An empty or
unverifiable eligible set is unresolved, and the Campaign retains its scope
evidence.

## 3. Regular Research and Campaign boundary

A Campaign can cover multiple user-specified or agent-selected Datasets. Each
Dataset is an independent subtask with its own identity, admission evidence,
scope combinations, hypotheses, batches, status, results and failure history.
A subtask may contain multiple valid Category/Delay/Universe combinations;
each backtest has one fixed effective combination. Record parent Campaign and
Dataset lineage. Aggregate progress without merging or misattributing evidence
or claiming that one Dataset's result represents another. A failure or stop in
one subtask must be visible independently; Campaign-level limits and stops
still apply. Dataset scheduling follows the approved round-robin coverage contract. Task-level parallelism and simulation concurrency are governed by the shared slot allocation contract in [Current Design](CURRENT_DESIGN.md); multiple Datasets do not independently acquire additional slots.

Each Regular expression remains within one Dataset and validated field and
operator constraints, as required by the agent contract. Dataset admission,
field semantics, settings and applicable checks require current evidence.
Model hypotheses and diagnostics are not evidence of Alpha performance.
For each Campaign Dataset and effective scope, use all admissible fields up to
100. If more are available, sample 100 distinct fields uniformly. Persist the
pool before research and reuse it for later batches and recovery.

Within the selected Dataset and effective scope, expression production and
simulation consumption run independently. Review the entire fixed field pool,
select economically justified predictive hypotheses, and record unselected
fields without requiring a production simulation for every field. Replenish a
bounded queue ahead of available simulation slots.
Completing a simulation group consumes the next queued group; it does not
reselect the Dataset, settings or fields. Move to the next eligible Dataset
after the current queue has finished and its receipts have been reconciled.
Interrupted generation resumes from its saved cursor and captured catalogs.
Unknown submissions remain unresolved and keep their original occupancy;
they do not count as a completed Dataset queue.

Within that fixed pool, signal research is hypothesis-driven. A standalone
signal or a single-/multi-field comparison family must declare its economic
mechanism, predicted direction, horizon, evidence basis and failure criterion.
A justified simple expression is allowed; coverage or metadata alone is not a
production signal. Conditional operators, arithmetic and transformations may
be used when supported by live operator and field constraints and an exact
expression-bound signal declaration. A comparison requires all of its planned
members; an invalid family must not silently degrade to its baseline. Compare
incremental components using verified readback; report missing controls and
unexamined relationships. Expression length and an in-sample improvement do
not establish effectiveness or replace qualification. Previously frozen
batches retain their original plan and recovery identity as historical evidence;
only the current execution contract may resume.

### Optional PPA Profile

PPA is an explicitly requested Profile inside Regular Research, not a separate
workflow or a default restriction on ordinary Regular research. Apply the
project's current PPA rules only when requested; preserve the distinction
between local PPA qualification, complete Regular Candidate eligibility and
platform-assigned classification. A local result does not establish platform
classification or substitute for the full applicable Candidate audit.
Missing evidence remains pending. Platform rules and the project contract may
change; do not derive a new threshold from this scope document.

## 4. BRAIN-native Super Alpha Research

Use BRAIN's dedicated Super Alpha mechanism, including its platform-defined
construction, eligible input/Dataset scope, settings and checks. Region is
required. Do not treat Super as a Regular expression, apply Regular Dataset
selection or one-Dataset assumptions to it, or invent a replacement mechanism.
Validate user constraints against the actual Super mechanism; unsupported or
unverifiable constraints remain blocked or unresolved. Capture the mechanism,
platform evidence, effective inputs, candidate lineage, simulation results
and applicable checks. The exact platform interface and eligibility rules
require discovery and validation; this scope does not assert their details.

## 5. Alpha Optimization

A Regular Campaign closes each Dataset after its scheduled backtest attempts.
It attributes the saved results and records any gaps in the evidence. The
Dataset review may select one measured source Alpha with a concrete improvement
to test, then launch one independent optimization branch in the same scope.
Record the reason when no source is selected. Resume incomplete attribution
from the saved receipts and reconcile an existing optimization intent before
taking further action on it.

Resolve the required Alpha ID and confirm whether the source is Regular or
Super before planning. Capture a read-only source snapshot, effective settings,
available diagnostics and evidence; report inaccessible or ambiguous sources.
Respect the user's objective and constraints and the rules applicable to the
source type. A proposed modification is an independent candidate branch with
its own identity, source ID and snapshot reference, rationale, changed elements,
settings, pre-simulation evidence, results and audit. The original Alpha and
its properties remain unchanged. Each branch is evaluated on its own evidence;
a simulated branch is not automatically a Candidate or submission.

Optimization feedback distinguishes overlapping performance, correlation and
robustness observations from unavailable evidence. Low performance is not proof
of an inherently invalid signal; complexity or instability alone is not proof
of overfitting. New proposals identify the observed problem, supporting
evidence, expected effect, acceptable tradeoffs and falsification criteria.
Compact model summaries retain references to full saved evidence. Annual
measurements and bounded parameter-perturbation plans are explanatory research
evidence; they neither grant qualification nor authorize extra simulations.
This enhancement introduces no new Candidate/Preferred threshold, general
operator-count limit or fixed signed-power exponent policy.

This workflow is broader than the existing evidence-linked remedy process.
It does not override that process's approved restrictions or authorize
unbounded parameter sweeps, changing locked scope to improve scores, or
automatic mutation of the source. How to reconcile specific optimization
actions and branch limits with existing requirements is an implementation
decision requiring review.

## 6. Preferred Selection (second-stage Candidate selection)

Candidate qualification is the prerequisite, not a synonym for Preferred.
The existing Candidate gate remains authoritative: a result must satisfy
the configured Sharpe threshold, readable RA checks with zero failures,
production/self correlation limits, pairwise de-duplication and all existing
evidence requirements before it receives Candidate status.

Only a result whose final status is exactly `CANDIDATE` enters Preferred
Selection. The initial `preferred-v1` policy applies these additional
criteria:

- Sharpe >= 1.25;
- Fitness >= 1.0;
- Turnover between 0.01 and 0.70 inclusive;
- maximum weight <= 0.10;
- `LOW_SUB_UNIVERSE_SHARPE` platform check is PASS.

A failed criterion yields `NOT_PREFERRED`; missing or unsettled evidence
yields `PENDING_PREFERRED`. A non-Candidate is `NOT_CANDIDATE` and is not
evaluated for Preferred. Preferred selection never changes Candidate status,
does not bypass the Candidate gate, and does not submit an Alpha.

Drawdown and Coverage are retained as informational metrics in the Preferred
record. Their thresholds are not fixed in this policy and must not be inferred.
Preferred thresholds are explicit configuration under `preferred`; changes
require policy approval and a configuration change record.

## 7. Outputs and evidence

Each run should produce a reviewable record containing:

- request, workflow, constraints, objective, budgets, effective settings and
  their provenance; platform evidence and observation time;
- Campaign/subtask or source/branch lineage, selection and scheduling rationale,
  eligible, completed, skipped, blocked and unexamined scope;
- hypotheses and pre-backtest evidence, simulation intent and receipts,
  recovery identifiers, results and applicable check outcomes;
- separate states for draft, simulated, pending, failed, Candidate, Preferred and, only
  when independently evidenced, submitted or active; PPA qualification and
  platform classification are separate fields when applicable;
- stop reason, budget consumption, failures, unknowns and actionable next steps.

Preserve case-local evidence and exact settings. Unreadable, missing, stale or
pending evidence is unresolved, not a pass. Existing Candidate gates,
correlation rules and user resolution of pairwise conflicts remain in force
where applicable. Never repost a possibly submitted simulation; recover and
reconcile it under the existing contract.

**AR-11 / AR-12 · Regular research feedback.** A researcher revisiting the
same case must be able to tell which earlier observation influenced a new
experiment and why a repeat was skipped. Each attribution must receive the
original objective, hypothesis, failure criterion and verified measurements
for precisely its own members. Keep model interpretations separate from
observations and current qualification. Missing measurements and technical
interruptions cannot refute a hypothesis.

On a subsequent visit, use the last completed batch with verified readback in the same
research, case and frozen field pool. Present only relevant field history,
identify changed settings and record the sources and omissions. An empty
history, unavailable interpretation or absent profile permits independent
research. Reject identical platform requests within the new plan and against
that batch before simulation. Keep comparison families intact. After an
interruption reuse the frozen inputs and sealed groups. A scope mismatch or
inconsistent receipt blocks reuse. These decisions cannot change coverage,
budgets, eligibility or permissions. Completing a plan does not establish
that a free-text objective was met.

## 8. Budgets, stopping and completeness

Configure bounded resources before execution, including applicable simulation
or batch limits and any time, cost, concurrency or per-subtask limits. Record
the effective limits, allocation, consumption, scheduling decisions and
remaining work. A budget is an execution limit, not a change to the requested
scope. Stop starting new work when a limit is reached, a user stop is received,
a required rule or evidence blocks safe progress, or the configured goal is
met. Handle in-flight operations and recovery according to the existing
contract; a stop does not imply cancellation of a platform operation.

An explicitly requested continuous Regular Campaign may omit a total batch or
simulation cap while retaining its bounded task slot allocation and expression
queue. In that mode, completing current scope coverage schedules another
Dataset round informed by verified results. Existing explicit budgets remain
binding, and unresolved submissions retain their occupancy and recovery identity.
User stop and evidence or infrastructure blockers still take precedence.

Distinguish completed coverage, budget-limited partial coverage, user-stopped,
blocked, pending and evidence-backed research exhaustion. Poor results,
technical failures, inaccessible platform information or a budget stop do not
by themselves establish exhaustion. Do not count pending or failed work as a
completed Candidate. Bounded-loop and stop behavior is described in [Current Design](CURRENT_DESIGN.md); this document does not change it or establish new default
budget values or automatic stopping targets.

## 9. Dependencies and exclusions

Live BRAIN evidence governs available Regions, Datasets, Category/Delay/
Universe combinations, fields, operators, simulation settings, Super
mechanisms, account access, checks and platform classification. Retain the
evidence and its observation time; revalidate when needed. A platform response
or local aggregate flag does not replace applicable project gates. The model
must not invent platform facts or override deterministic failures. A valid seven-day catalog cache may supply discovery choices; it does not replace applicable execution-time evidence or authorization.

Excluded: automatic Alpha submission, automatic Alpha property changes except the explicitly approved Regular provenance tags,
modification of the source Alpha, silently changing user constraints, using
another repository as a runtime dependency or policy source, and treating
diagnostic probes as performance evidence. This scope supersedes conflicting
historical research-scope rules; it does not set numeric thresholds or claim
an unverified platform capability or implementation.

## 10. Shared qualification and audit boundary

All three workflows use the shared Candidate qualification service. The RA
failure count must be zero, with complete terminal checks, before correlation.
The required local self-correlation prefilter precedes platform correlation.
PC and SC must each be strictly below 0.70 under the current approved policy.
Candidate and Preferred evaluation records retain failed and pending outcomes;
pool membership includes only the corresponding passing status. Pairwise
conflicts remain subject to the approved user-resolution contract. Never
treat a missing correlation as zero or a completed simulation as qualification.

The current implementation, task allocation, cache, state and recovery
contracts, and release boundaries are maintained in [Current Design](CURRENT_DESIGN.md).

For newly captured signal plans, field identity, Dataset membership, supported
storage type and platform/operator constraints remain mandatory. Descriptions,
coverage statistics when absent, units, update timing, six-dimensional probes,
and derived field profiles are optional research enrichment, not completeness
gates. Known violations of the approved screening limits still exclude a field.
Bind available source text exactly; represent missing excerpts as null and
state uncertainty. Do not invent economic facts from an identifier or assume
alignment, publication timing or a directional signal. Where an executable,
falsifiable conditional experiment can be designed, missing enrichment alone
must not prevent expression generation or admission. Explicit contradictions,
invalid expressions, unknown submission safety and Candidate qualification
requirements remain blocking. Previously captured plans retain their contract.

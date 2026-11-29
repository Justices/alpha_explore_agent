# P7.5–P7.8 Local acceptance

This is an acceptance checklist, not a certificate of live BRAIN execution.
Run against the current feature branch in the same local environment and
state-root that the workbench uses. Keep historical receipts and budgets.
Do not submit an Alpha or mutate a source Alpha.

## Offline regression

```sh
python -m unittest discover -s tests -p 'test_p7_acceptance.py' -v
python -m unittest discover -s tests -p 'test_recovery_coordinator.py' -v
python -m unittest discover -s tests -p 'test_research_agent.py' -v
python -m unittest discover -s tests -p 'test_workbench*.py' -v
```

Run the full suite before release. These tests must not use real model or
BRAIN calls. A passing mock test is not live acceptance.

## Live acceptance (explicit local operation)

| Gate | Workbench input | Required evidence |
| --- | --- | --- |
| P7.5 Regular | One eligible Dataset, Region USA, D1, TOP3000 if supported, one batch per Dataset, PPA off | Fixed effective settings, saved field/plan/preregistration evidence, Simulation Intent and readback, Alpha IDs, gate/attribution records, Dataset review, Campaign budget and coverage |
| P7.6 Super | Region and Delay verified by native Super preparation, one iteration | Eligible submitted input pool evidence, native selection/combo, preregistration, intent, one verified readback, independent audit, iteration outcome |
| P7.7 Optimization | One existing verified Alpha ID, one iteration; run separately for Regular and Super sources | Read-only source snapshot digest, independent branch and candidate ID, unchanged source definition, actual readback, comparison/audit and iteration outcome |
| P7.8 Runtime | Stop a local research task cooperatively; restart the workbench; inspect the saved launch and any intent | No second overlapping local writer; reattach or restore from child lease and exit receipt; unresolved POST remains unresolved; no automatic duplicate POST; verify platform receipts independently |

Regular PPA is an optional additional verification using an explicitly
requested profile. Do not treat any below-threshold result as a failure of
the execution pipeline when the deterministic qualification is correctly
recorded. Do not treat a research completion or a successful HTTP request as
Candidate, Preferred, submission or exhaustive coverage proof.

Inspect `GET /api/status`, `GET /api/launch`, and the referenced local records.
For every check record the commit, state-root, actual workflow, scope, observed
run/branch/Campaign ID, result and evidence paths. Stop if a model or budget
error blocks progress. An unknown submission remains tied to its active
reservation; reconcile before continuation. A workbench exit only establishes
local process state, not remote Simulation completion.

The existing Campaign-wide model governance limit (80 calls / 250,000
reported tokens by default) is intentionally unchanged. Large-scope resource
management and budget decomposition belong to P8, not this acceptance run.

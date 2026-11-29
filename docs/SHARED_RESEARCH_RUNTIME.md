# Shared research runtime — first implementation

The workbench's parallel mode is opt-in. It owns a single account session and
a global eight-slot allocation pool. It does not automatically submit Alphas.

## Start locally

On Windows, in the repository with the normal virtual environment and
BRAIN_CREDENTIALS_FILE configured:

```powershell
python workbench/serve.py --state-root D:\quant\alpha_explore_agent\.alpha-runtime --credentials-from-config --parallel
```

Open the printed loopback URL. Use the existing launch forms. Regular/PPA
requests 1–8 slots; Super and specified-Alpha optimization currently reserve
one slot each. For example, start Regular with 3 slots and Regular with 4 slots,
then request another 2-slot task. The third task waits without starting a CLI
or model call until its full allocation fits.

## State and scheduling

- Task manifests live under state/research_tasks/<task_id>/task.json.
- Each task has a separate workspace, config, registry, CLI execution lock,
  research evidence and candidate records.
- Shared Runtime owns authentication, platform transport and the global
  eight-worker executor; synchronous workflows use that executor too.
- Reservations are held from pre-launch until the child exits and its runtime
  connection has drained. Remote POST markers remain authoritative even when
  a reservation is released.
- Ordinary tasks use FIFO. Explicit recovery of orphaned occupied slots can
  bypass a blocked head when necessary to recover capacity.
- Waiting manifests survive restart; resume the waiting queue explicitly
  from the UI. Running tasks with missing terminal receipts are not replayed.
- Regular field generation publishes immutable groups of up to 8 expressions
  to a durable plan index, with a bounded in-memory reference queue (2 × task
  slots). A dedicated dispatch thread submits/collects groups; shared runtime
  workers poll concurrently. Qualification remains serial after the group
  dispatcher drains to preserve existing evidence order and RA gates.
- A failed/aborted producer stops new dispatch and drains only in-flight work.
  Explicit Campaign resume is required to start previously published groups.
- The workbench task panel exposes allocation, pending remote POSTs, group
  counts, task state, events and individual research status.

## Boundaries

This is a local single-account first version. Super and optimization are
single-slot serial within the common runtime; they do not yet use the
multi-expression field producer. Per-task candidate indexes are intentionally
isolated. Account-wide completed backtest cache and unresolved POST evidence
are shared. Unresolved legacy root simulations must be reconciled with the
existing recovery CLI while the shared workbench is stopped.

## Offline verification

```powershell
python -m unittest tests.test_shared_research_scheduler tests.test_simulation_pipeline
```

No real Simulation, Alpha submission or credential login is needed for these
unit tests. Full repository regression and local integration are separate
acceptance steps.

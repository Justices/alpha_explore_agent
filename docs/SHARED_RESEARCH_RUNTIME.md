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

## Platform-driven workbench controls

In parallel mode the launch form reads the authenticated platform's EQUITY
settings through GET /api/catalog/settings and its paginated dataset catalog
through GET /api/catalog/datasets. Regular/PPA currently fixes Delay=1.
Region determines Universe; Region + Universe determine available categories;
Category filters the dataset list. Dataset checkboxes support search and multiple
selection. An empty Universe or Category is an unconstrained scope; an empty
Dataset selection means automatic exploration. No static list is substituted
when a platform read fails. The workbench persists successful reads for seven days under
`state/platform/workbench-catalog/<account namespace>/<origin hash>/`.
It reads valid files before contacting BRAIN, across service restarts.
On a missing dataset cache it first tries the existing account-validated
`knowledge/datasets/<region>/<delay>/<universe>.json` research snapshot,
preserving its original fetch time and never changing research evidence.
The refresh action bypasses the workbench cache; expired, damaged or mismatched
files are not served, and a failed fetch does not overwrite valid files. On launch, the server validates
scope and selected dataset IDs against the platform-backed catalog, before
creating a research task. Detailed scope admission remains in the research CLI.

GET /api/slots exposes effective available slots, actual pending POSTs, and
reservations without starting a research task or allocating a slot. The Regular
form now defaults to one slot, with explicit choices 1–8. Super and optimization
show a fixed single slot in this first version. Admission is always decided by
the task manager, not by the browser's capacity preview. Waiting is normal.

The new catalog UI requires --credentials-from-config --parallel, to preserve
one shared account session. Catalog reads do not consume simulation slots.

Both the **新建研究记录** and **启动 Regular** forms use the same platform
scope selector. Dataset selection is the final field, after all scope and
research conditions. The manual record form serializes multiple selections
into its existing comma-separated storage format; saving a record does not
start a simulation or reserve slots. Standalone HTML retains explicitly labeled
offline manual entry. Existing locked research records remain unchanged.

Cache entries store original UTC fetch time, complete payload, account and query
identity and integrity checksum. Category filtering is local to the full
Region/Delay/Universe dataset list; changing categories does not fetch it again.
No credential secret is stored in a catalog cache. Seven-day TTL is measured
from platform fetch, not from reading the file or restarting the service.

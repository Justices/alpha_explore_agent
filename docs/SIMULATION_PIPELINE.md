# Shared BRAIN session and bounded Regular simulation pipeline

## Runtime contract

The ordinary Regular Campaign field-research path is now a streaming producer
and bounded consumer. The model remains serial and owns expression design;
validated groups of up to eight expressions are published with immutable group
files and a parent index before the driver can submit them. The driver submits
one batch per remote slot and polls in a pool of at most eight workers. A
worker has a separate case context but shares the same WorldQuantClient and
requests.Session. The client serializes individual HTTP requests and
authentication (not the remote simulation duration). An expired read can be
authenticated and retried; an uncertain POST is never retried.

The global cap is eight pending BRAIN POST markers for the same account and
state root. The submission gate protects capacity checking and POST-marker
publication. All submission entrypoints (including synchronous Regular, probes,
canaries, Super and Optimization) use that cap. Unknown outcomes occupy a
slot until the saved runner is reconciled. The count is conservative and not a
query of remote account-wide capacity. Manual platform simulations, other
machines or different state roots are not visible to this ledger. Do not run
the same account from several independent state roots when relying on this cap.

The Regular consumer uses first-completed collection, bounded backpressure and
the existing runner receipt. It keeps all Agent model, Case, candidate and
correlation mutations serial. On stop/failure it drains only already-submitted
jobs. Explicit Campaign resume first recovers submitted groups; only then may
it submit saved, proven-unsubmitted groups. An interrupted generation is
reported as partial rather than inventing missing fields. The old single-target
orchestration/pilot and old v1 field plans retain serial execution. Super,
PPA and explicit Optimization still use their respective existing synchronous
paths; they are counted against the global slot cap, not parallelized.

## Configure

The workbench Regular launch form has a 1–8 simulation-slot allocation
(default 8). CLI example:

```sh
python -m alpha_research --state-root "$STATE_ROOT" --lead deepseek --executor deepseek \
  run-campaign --region USA --delay 1 --universe TOP3000 --dataset analyst10 \
  --objective "Research validated analyst signals" --max-batches 1 --simulation-slots 4
```

The Campaign checkpoint records the allocation; resume retains it unless
explicitly overridden by CLI. The environment variable ALPHA_SIMULATION_SLOTS
sets a fallback for a new Campaign without the explicit option.

The existing single-writer Agent lock and workbench admission still permit
one active research task per state root. This change parallelizes remote
backtests *within* the ordinary Regular field research, not concurrent
Campaign admission. It intentionally does not share credentials or sessions
across separate Driver processes/launches.

## Offline and live acceptance

```sh
python -m unittest discover -s tests -p 'test_simulation_pipeline.py' -v
python -m unittest discover -s tests -p 'test_research_agent.py' -v
python -m unittest discover -s tests -p 'test_gateway.py' -v
python -m unittest discover -s tests -p 'test_workbench*.py' -v
```

These fixtures verify one authentication under concurrent reads, POST
non-replay, the eighth/ninth slot boundary, first-completed collection,
durable producer publication, allocation validation and backpressure.
They do not validate real BRAIN capacity.

For explicit local live acceptance, start a fresh ordinary Regular Campaign
with a supported single Dataset, sufficient fields and two slots. Verify
the workbench shows submitted groups while later model construction is
still in progress. Verify the slot count never exceeds two, then repeat
with eight slots and enough validated groups. Inspect runner progress and
post_started records rather than counting only local threads. Stop
cooperatively and verify no new POST occurs after stop. Preserve all
unresolved runner evidence; never delete the ledger to regain capacity.

A full group holds up to eight expressions: 8 slots times 8 expressions
equals a theoretical maximum of 64 concurrently in-flight expressions,
not a measured throughput claim. No model budget policy, qualification
threshold, PPA limit or Alpha submission permission changed.

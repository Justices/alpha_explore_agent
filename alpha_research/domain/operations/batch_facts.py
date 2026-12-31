"""Read a frozen schedule, its receipts and dispatch history within one account."""

from collections import defaultdict
from operator import itemgetter
from uuid import uuid4

from .common import Facts, Records, digest, encoded, require
from .profile_state import UNSETTLED_CALLS, probe_claim_open

UNFINISHED_INTENTS = {"PUBLISHED", "PREPARED", "STOPPED_BEFORE_SUBMISSION",
                      "POSTING", "OUTCOME_UNKNOWN", "RESPONSE_RECEIVED"}


def combination_progress(db: Facts, **filters):
    """Aggregate the same per-combination coverage for campaign reads and restore verification."""
    runs = db.rows("visible_run", columns=("research_id",), **filters)
    ids = [r["research_id"] for r in runs]
    grouped = defaultdict(list)
    for row in db.rows("research_batch", research_id=ids,
                       columns=("research_id", "combination_id", "status", "settled_at")):
        grouped[row["research_id"], row["combination_id"]].append(row)
    columns = ("account_id", "research_id", "subtask_id", "dataset_id", "combination_id",
               "item_index", "region", "delay", "universe", "category_id")
    for combo in db.rows("research_combination", research_id=ids, columns=columns):
        batches = grouped[combo["research_id"], combo["combination_id"]]
        settled = [b["settled_at"] for b in batches if b["settled_at"] is not None]
        yield dict(combo, attempts=len(batches), charged_batches=len(settled),
                   held_positions=sum(b["status"] == "held" for b in batches),
                   unresolved_batches=sum(b["status"] in ("reserved", "running", "pending") for b in batches),
                   latest_settlement=max(settled, default=None))


def require_settle_ready(db: Facts, bid):
    require(not probe_claim_open(db, bid))
    require(not db.exists("model_call", batch_id=bid, status=UNSETTLED_CALLS))
    units = db.rows("simulation_intent", batch_id=bid)
    pending = {u["intent_id"] for u in units if u["status"] in UNFINISHED_INTENTS}
    if pending:
        failed = db.rows("submission_attempt", intent_id=pending, status="TERMINAL_FAILURE",
                         columns=("intent_id",))
        require(pending == {a["intent_id"] for a in failed})
    return units


def attribution_parts(db: Facts, readback_id):
    unit = db.one("simulation_intent", readback_id=readback_id, kind="regular", status="READ_BACK")
    if not unit:
        return []
    results = db.rows("alpha_result", unit_id=unit["unit_id"], readback_id=readback_id,
                      columns=("member_no", "result_id", "alpha_id"))
    if len(results) != unit["member_count"]:
        return []
    parts = defaultdict(list)
    for result in sorted(results, key=itemgetter("member_no")):
        parts[(result["member_no"] - 1) // 4 + 1].append(result)
    return [
        {"part_no": n, "position_key": f"attribution/{readback_id}/{n}",
         "manifest": {"readback_id": readback_id, "part_no": n, "members": members}}
        for n, members in parts.items()
    ]


def _outstanding(units, events):
    done = {(e["batch_id"], e["stream_id"]) for e in events if e["kind"] == "attribution.complete"}
    return any(i["kind"] == "regular" and i["status"] == "READ_BACK"
               and (i["batch_id"], i["readback_id"]) not in done for i in units)


def batch_attribution_outstanding(db: Facts, bid):
    """Check one batch or a collection of batch IDs at the same research boundary."""
    units = db.rows("simulation_intent", batch_id=bid, kind="regular", status="READ_BACK",
                    columns=("batch_id", "kind", "status", "readback_id"))
    return bool(units) and _outstanding(units, db.rows(
        "research_event", batch_id=bid, stream_kind="attribution", kind="attribution.complete",
        columns=("batch_id", "kind", "stream_id")))


def _attribution(snapshot, units, events, failed):
    if snapshot is None:
        return None
    if not _outstanding(units, events):
        return "complete"
    if snapshot == "unresolved" or failed:
        return "unresolved"
    return "partial" if events else "pending"


def _attribution_states(db, snapshots, units, events):
    failed = {m["batch_id"] for m in db.rows("model_call", batch_id=list(snapshots), call_task="attribute_results",
                                             status=("UNKNOWN", "ERROR"), columns=("batch_id",))}
    return {bid: _attribution(state, units[bid], events[bid], bid in failed) for bid, state in snapshots.items()}


def effective_attributions(db: Facts, batches):
    snapshots = {b["batch_id"]: b["attribution_status"] for b in batches}
    if not snapshots:
        return {}
    units = db.rows("simulation_intent", batch_id=list(snapshots),
                    columns=("batch_id", "kind", "status", "readback_id"))
    events = db.rows("research_event", batch_id=list(snapshots), stream_kind="attribution",
                     columns=("batch_id", "kind", "stream_id"))
    return _attribution_states(db, snapshots, _index(units, "batch_id"), _index(events, "batch_id"))


def _continuous(db, run, datasets):
    if run["mode"] != "campaign" or run["campaign_batch_limit"] is not None:
        return False
    if any(d["attempt_limit"] is not None for d in datasets):
        return False
    if run["continuous"]:
        return True
    return any(l["authorization_id"] and l["session_status"] != "prepared"
               for l in db.rows("task_execution", task_id=run["task_id"],
                                research_id=run["research_id"], command_kind="continue"))


def campaign_is_continuous(db: Facts, rid):
    run = db.one("research_run", research_id=rid)
    return bool(run) and _continuous(db, run, db.rows("dataset_subtask", research_id=rid))


def _index(rows, key):
    result = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


class Schedule:
    """One read of the ordered positions, shared by allocation, completion and pagination."""

    def __init__(self, db: Facts, run):
        self.run = run
        rid = run["research_id"]
        self.positions = sorted(db.rows("research_batch", research_id=rid), key=itemgetter("attempt_no"))
        self.visits = _index(self.positions, "subtask_id")
        self.datasets = {}
        self.combinations = {}
        if run["mode"] == "campaign":
            datasets = db.rows("dataset_subtask", research_id=rid)
            self.datasets = {d["subtask_id"]: d for d in sorted(datasets, key=itemgetter("position"))}
            combinations = db.rows("research_combination", research_id=rid)
            self.combinations = {c["combination_id"]: c for c in sorted(combinations, key=itemgetter("item_index"))}
        self.choices = _index(self.combinations.values(), "subtask_id")
        self.active = [sub for sub in self.datasets if sub in self.choices]
        self.continuous = _continuous(db, run, self.datasets.values())

    def expected(self, sub):
        require(sub in self.datasets)
        cap = self.run["campaign_batch_limit"]
        dataset = self.datasets[sub]
        limit = dataset["attempt_limit"]
        if not self.choices[sub]:
            return 0
        if limit is None:
            return sum(cap is None or c["item_index"] < cap for c in self.choices[sub])
        if cap is None:
            return limit
        # Binary-search the last visit whose round-robin rank fits under the task cap.
        low, high = 0, min(limit, cap)
        while low < high:
            n = (low + high + 1) // 2
            rank = 0
            for other in self.active:
                peer = self.datasets[other]
                rank += min(peer["attempt_limit"], n - 1)
                rank += peer["position"] <= dataset["position"] and peer["attempt_limit"] >= n
            if rank <= cap:
                low = n
            else:
                high = n - 1
        return low

    def complete(self, db, sub):
        if self.continuous:
            return False
        positions = self.visits[sub]
        if len(positions) != self.expected(sub):
            return False
        if not self.choices[sub]:
            d = self.datasets[sub]
            return (d["reason"] == "NO_VALID_COMBINATION" and db.exists(
                "research_evidence", project_id=self.run["project_id"], evidence_id=d["admission_id"],
                kind="empty_scope", contract="empty_scope_v1", owner_kind="subtask", owner_id=sub,
                parent_id=self.run["request_id"], usage_key="no-combination",
            ) and db.doc(d["admission_id"]) == {
                "research_id": self.run["research_id"], "dataset_id": d["dataset_id"],
                "reason": d["reason"], "combinations": [],
            })
        return all(b["round_no"] == n and b["settled_at"] is not None
                   and b["status"] in ("completed", "failed", "stopped")
                   for n, b in enumerate(positions, 1))


def dataset_positions_complete(db: Facts, rid, sub):
    return Schedule(db, db.require("research_run", research_id=rid)).complete(db, sub)


def _measured(db, rid, bids):
    if not bids:
        return [], []
    units = db.rows("simulation_intent", research_id=rid, batch_id=bids, kind="regular",
                    status="READ_BACK", columns=("unit_id", "readback_id", "settings_sha", "batch_id", "kind", "status"))
    by_unit = {u["unit_id"]: u for u in units}
    sources = []
    if units:
        results = db.rows("alpha_result", research_id=rid, unit_id=list(by_unit), columns=(
            "unit_id", "tag_receipt_id", "result_id", "alpha_id", "readback_id",
            "sharpe", "fitness", "margin", "turnover", "drawdown"))
        for result in results:
            unit = by_unit[result.pop("unit_id")]
            if result["readback_id"] == unit["readback_id"]:
                eligible = result.pop("tag_receipt_id") is not None and (
                    result["sharpe"] is not None or result["fitness"] is not None)
                sources.append(dict(result, batch_id=unit["batch_id"], settings_sha=unit["settings_sha"],
                                    eligible=eligible))
    return units, sorted(sources, key=itemgetter("alpha_id"))


def dataset_review_manifest(db: Facts, rid, sub):
    run = db.require("visible_run", research_id=rid, project_id=db.project_id, mode="campaign",
                     status=("running", "recovering"), stop_code=None)
    schedule = Schedule(db, run)
    require(schedule.datasets.get(sub, {}).get("status") == "completed" and schedule.complete(db, sub))
    batches = schedule.visits[sub]
    completed = {b["batch_id"]: b["round_no"] for b in batches if b["status"] == "completed"}
    units, sources = _measured(db, rid, list(completed))
    require(len({x["alpha_id"] for x in sources}) == len(sources))
    events = db.rows("research_event", research_id=rid, batch_id=list(completed), stream_kind="attribution",
                     columns=("batch_id", "stream_id", "operation_id", "proof_id", "event_sha", "kind")) if completed else []
    require(not _outstanding(units, events))
    events.sort(key=lambda e: (completed[e["batch_id"]], e["stream_id"], e["operation_id"]))
    return {
        "dataset_id": schedule.datasets[sub]["dataset_id"],
        "positions": [[b["round_no"], b["batch_id"], b["combination_id"], b["status"], b["revision"]]
                      for b in batches],
        "attribution": [[e["batch_id"], e["stream_id"], e["operation_id"], e["proof_id"], e["event_sha"]]
                        for e in events],
    }


def dataset_review_context(db: Facts, rid, sub, manifest):
    bids = [b["batch_id"] for b in db.rows("research_batch", research_id=rid, subtask_id=sub,
                                           status="completed", columns=("batch_id",))]
    _, sources = _measured(db, rid, bids)
    return {
        "dataset_id": manifest["dataset_id"], "manifest": manifest,
        "sources": sources, "eligible_sources": [s["alpha_id"] for s in sources if s["eligible"]],
        "attributions": [db.doc(a[3]).get("summary") for a in manifest["attribution"]],
    }


def charged_by_task(db: Facts, tids):
    totals = dict.fromkeys(tids, 0)
    runs = {r["research_id"]: r["task_id"] for r in db.rows(
        "research_run", task_id=list(totals), columns=("research_id", "task_id"))}
    if runs:
        for unit in db.rows("simulation_intent", research_id=list(runs),
                            columns=("research_id", "member_count", "charged_at")):
            if unit["charged_at"] is not None:
                totals[runs[unit["research_id"]]] += unit["member_count"]
    return totals


def charged_expressions(db: Facts, tid):
    return charged_by_task(db, [tid])[tid]


def require_batch_dispatch(db: Facts, rid, bid, launch=None):
    selector = {} if launch is None else {"launch_id": launch}
    events = db.rows("research_event", research_id=rid, batch_id=bid, stream_kind="execution", **selector)
    require(any(e["dispatch_id"] and db.exists(
        "task_execution", task_id=e["task_id"], launch_id=e["launch_id"],
        execution_id=e["execution_id"], closed_at=None) for e in events))


def record_batch_dispatch(db: Records, run, batch, worker, did, event_kind):
    """Append proof and journal entry in the same authorized transaction as the dispatch."""
    tid = run["task_id"]
    launch = db.require("task_execution", launch_id=worker["launch_id"], task_id=tid, closed_at=None)
    resume = event_kind in ("regular.batch_resumed", "batch.resumed")
    require(resume or event_kind in ("regular.batch_started", "super.batch_started",
                                     "optimization.batch_started", "batch.started"))
    require(resume or launch["command_kind"] not in ("batch", "prestudy"))
    require(batch["status"] in ("reserved", "running") or (batch["status"] == "pending" and resume))
    require(launch["research_id"] in (run["research_id"], run["parent_research_id"]))
    require(isinstance(did, str) and did.strip() and batch["research_id"] == run["research_id"])
    document = {"execution_id": launch["execution_id"], "research_id": run["research_id"],
                "batch_id": batch["batch_id"], "kind": event_kind,
                "operation_id": db.require("research_task", task_id=tid)["operation_id"]}
    proof = db.proof("dispatch", did, "dispatch", "batch_dispatch", document, launch["authorization_id"])
    stream = db.rows("research_event", stream_kind="execution", stream_id=tid, columns=("seq", "event_sha"))
    previous = max(stream, key=itemgetter("seq"), default={})
    fields = dict(document, dispatch_id=did, task_id=tid, launch_id=launch["launch_id"],
                  previous_sha=previous.get("event_sha"), seq=previous.get("seq", 0) + 1,
                  occurred_at=db.now(), proof_id=proof)
    details = dict(fields, revision=batch["revision"])
    db.insert("research_event", **fields, event_id=str(uuid4()), stream_kind="execution", stream_id=tid,
              event_sha=digest(encoded(details)), details=details)


def batch_views(db: Facts, schedule, batches):
    """Fetch facts for a page in sets to avoid per-position network round trips."""
    if not batches:
        return []
    rid = schedule.run["research_id"]
    bids = [b["batch_id"] for b in batches]
    cases = {c["case_id"]: c for c in db.rows("research_case", research_id=rid)}
    units = _index(db.rows("simulation_intent", batch_id=bids, research_id=rid,
                           columns=("batch_id", "kind", "status", "group_key", "readback_id")), "batch_id")
    events = db.rows("research_event", research_id=rid, batch_id=bids,
                     stream_kind=("execution", "attribution"), columns=(
                         "batch_id", "stream_kind", "stream_id", "kind", "dispatch_id",
                         "launch_id", "execution_id", "seq"))
    dispatches = {}
    attributions = defaultdict(list)
    for event in events:
        bid = event["batch_id"]
        if event["stream_kind"] == "attribution":
            attributions[bid].append(event)
        elif event["dispatch_id"] and event["seq"] > dispatches.get(bid, {}).get("seq", 0):
            dispatches[bid] = event
    snapshots = {b["batch_id"]: b["attribution_status"] for b in batches}
    states = _attribution_states(db, snapshots, units, attributions)
    page = []
    for b in batches:
        bid = b["batch_id"]
        sub = b["subtask_id"]
        case = cases.get(b["case_id"], {})
        combination = schedule.combinations.get(b["combination_id"], {})
        dispatch = dispatches.get(bid, {})
        decision = (b["outcome"] or {}).get("iteration_decision")
        ready = dataset_ready = None
        if b["status"] == "completed":
            if sub is not None:
                dataset_ready = b["round_no"] == schedule.expected(sub) and schedule.complete(db, sub)
            elif case:
                limit = schedule.run["campaign_batch_limit"]
                ready = (schedule.run["mode"] in ("case", "batch") and limit is not None
                         and b["attempt_no"] >= limit)
        row = {k: b[k] for k in ("batch_id", "research_id", "case_id", "attempt_no", "round_no",
                                  "revision", "status", "started_at", "settled_at", "pool_id",
                                  "combination_id", "native_run_id", "platform_batch_id")}
        row.update(
            reason=b["reason_code"] or (decision or {}).get("reason"),
            iteration_decision=decision, source_properties_sha=b["properties_sha"],
            frozen_pool_id=b["pool_id"] or combination.get("pool_id"),
            case_key=case.get("case_key"), platform_run_id=case.get("platform_run_id"),
            item_index=combination.get("item_index"), dataset_id=combination.get("dataset_id", case.get("dataset_id")),
            universe=combination.get("universe", case.get("universe")),
            region=combination.get("region") or case.get("region") or b["region"],
            delay=combination.get("delay", case.get("delay")),
            has_closed_groups=any(i["status"] in ("BLOCKED", "CANCELLED_UNSENT") for i in units[bid]),
            dispatch_id=dispatch.get("dispatch_id"), launch_id=dispatch.get("launch_id"),
            execution_id=dispatch.get("execution_id"), cursor=b["generation_cursor"],
            attribution=states[bid],
            attribution_snapshot=b["attribution_status"], case_closed=case["status"] == "completed" if case else None,
            regular_scope_ready=ready, dataset_ready=dataset_ready,
            groups=sorted(i["group_key"] for i in units[bid]),
        )
        page.append(row)
    return page


def batch_view(db: Facts, b):
    schedule = Schedule(db, db.require("research_run", research_id=b["research_id"]))
    return batch_views(db, schedule, [b])[0]

"""Project-scoped read projections for paged Workbench reports and browser collections."""

from collections import Counter, defaultdict
import json

from alpha_research.domain.pagination import page_rows, validate_page, validate_search
from alpha_research.domain.task_execution import DATABASE_REPORTS

from .batch_facts import effective_attributions
from .catalog import catalog_fresh_at
from .profile_state import admitted_targets
from .publications import current_field_profiles
from .reviews import assessments
from .common import Facts, digest, encoded, require, wire
from .workbench_campaigns import CAMPAIGN_AREAS, campaign_rows
from .workbench_reviews import evaluation_rows
from .workbench_tasks import TASK_AREAS, latest_attempts, task_progress, task_rows

_SCOPE = ("region", "delay", "universe")
_CATALOG = ("scopes", "themes", "operators", "datasets", "fields")
_SHARED = ("events", "scopes", "datasets", "simulations", "diagnostics")


def _pick(row, *fields):
    return {k: row.get(k) for k in fields}


def _record(task, stamp, identity, label, state, attrs, proof=None):
    return dict(task=task, stamp=stamp, identity=identity, label=label, state=state, attrs=attrs, proof=proof)


def _runs(db, tid):
    filters = {"task_id": tid} if tid is not None else {}
    return {r["research_id"]: r for r in db.rows("visible_run", project_id=db.project_id, **filters)}


def _events(db, runs):
    for row in db.rows("research_event", research_id=list(runs)):
        attrs = dict(**_pick(row, "seq", "stage", "batch_id"), reason=row["reason_code"])
        yield _record(runs[row["research_id"]]["task_id"], row["occurred_at"], row["event_id"], row["kind"],
                      row["status"] or row["stream_kind"], attrs, row["proof_id"])


def _usage(db, runs):
    usage = {u["call_id"]: u for u in db.rows("model_usage", research_id=list(runs))}
    calls = db.rows("model_call", research_id=list(runs), call_id=list(usage),
                    columns=("research_id", "reserved_at", "call_id", "call_task", "status", "duration_ms", "error_code"))
    for call in calls:
        row = usage[call["call_id"]]
        attrs = dict(input=row["effective_in"], output=row["effective_out"], corrected_at=row["applied_at"],
                     dataset_id=row["dataset_id"], batch_id=row["batch_id"], duration_ms=call["duration_ms"],
                     reason=call["error_code"])
        yield _record(runs[call["research_id"]]["task_id"], call["reserved_at"], call["call_id"],
                      call["call_task"], call["status"], attrs)


def _case_records(db, runs, area):
    cases = {c["case_id"]: c for c in db.rows("case_scope", research_id=list(runs))}
    batches = db.rows("research_batch", research_id=list(runs))
    if area == "cases":
        last = {}
        for b in sorted(batches, key=lambda b: b["attempt_no"]):
            last[b["case_id"]] = b
        for cid, case in cases.items():
            batch = last.get(cid, {})
            run = runs[case["research_id"]]
            attrs = dict(**_pick(case, *_SCOPE, "case_id"), **_pick(batch, "batch_id", "attempt_no"))
            yield _record(run["task_id"], batch.get("updated_at", run["created_at"]), cid, case["dataset_id"],
                          batch.get("status", "unstarted"), attrs)
        return
    attribution = effective_attributions(db, batches)
    for batch in batches:
        case, bid = cases.get(batch["case_id"], {}), batch["batch_id"]
        decision = (batch["outcome"] or {}).get("iteration_decision")
        attrs = dict(**_pick(batch, "batch_id", "attempt_no", "round_no", "generation_cursor"),
                     reason=batch["reason_code"] or (decision or {}).get("reason"), iteration_decision=decision,
                     region=batch["region"] or case.get("region"), attribution=attribution[bid],
                     attribution_snapshot=batch["attribution_status"])
        label = case.get("dataset_id") or batch["native_run_id"] or bid
        yield _record(runs[batch["research_id"]]["task_id"], batch["updated_at"], bid, label, batch["status"],
                      attrs, batch["generation_id"])


def _pending(unit, attempt):
    return bool((attempt and not attempt["settled_at"]) or (
        unit["status"] in ("PREPARED", "POSTING", "STOPPED_BEFORE_SUBMISSION", "OUTCOME_UNKNOWN", "RESPONSE_RECEIVED")
        and attempt.get("status") != "TERMINAL_FAILURE"))


def _simulations(db, runs, area):
    units = db.rows("simulation_intent", research_id=list(runs), columns=(
        "research_id", "unit_id", "kind", "status", "intent_id", "batch_id", "group_key", "member_count",
        "region", "universe", "reason", "readback_id", "updated_at"))
    if area != "pending":
        units = [u for u in units if u["kind"] != "diagnostic"]
    attempts = latest_attempts(db, [u["unit_id"] for u in units])
    results = defaultdict(list)
    for row in db.rows("alpha_result", project_id=db.project_id,
                       unit_id=[u["unit_id"] for u in units if u["status"] == "READ_BACK"],
                       columns=("unit_id", "result_id", "alpha_id", "sharpe", "fitness", "turnover", "tag_receipt_id")):
        results[row["unit_id"]].append(row)
    for unit in units:
        uid = unit["unit_id"]
        attempt = attempts.get(uid, {})
        if area == "pending" and not _pending(unit, attempt):
            continue
        for result in results[uid] or [{}]:
            attrs = dict(**_pick(unit, "batch_id", "kind", "intent_id", "group_key", "status", "region", "universe", "reason"),
                         **_pick(result, "alpha_id", "sharpe", "fitness", "turnover"), attempt_no=attempt.get("attempt_no"),
                         members=unit["member_count"], tagged=bool(result.get("tag_receipt_id")), location=attempt.get("location_path"))
            yield _record(runs[unit["research_id"]]["task_id"], unit["updated_at"], result.get("result_id", uid),
                          result.get("alpha_id", unit["group_key"]), attempt.get("status", unit["status"]),
                          attrs, unit["readback_id"])


def _diagnostics(db, runs):
    tasks = {b["batch_id"]: runs[b["research_id"]]["task_id"] for b in db.rows(
        "research_batch", research_id=list(runs), columns=("batch_id", "research_id"))}
    observations = db.rows("probe_observation", batch_id=list(tasks))
    results = {x["result_id"]: x for x in db.rows(
        "alpha_result", project_id=db.project_id, result_id=[o["result_id"] for o in observations if o["result_id"]],
        columns=("result_id", "long_count", "short_count"))}
    for obs in observations:
        counts = _pick(results.get(obs["result_id"], {}), "long_count", "short_count")
        attrs = dict(**_pick(obs, "dimension", "batch_id", "ttl_days", "expires_at", "reason"), **counts)
        stamp = obs["closed_at"] or obs["reused_at"] or obs["claimed_at"]
        yield _record(tasks[obs["batch_id"]], stamp, obs["observation_id"], obs["field_id"], obs["status"], attrs, obs["plan_id"])


def _reviews(db, runs, latest):
    opts = {}
    if latest:
        opts["review_id"] = [r["review_id"] for r in assessments(db, latest=True, columns=("review_id",))]
    for row in assessments(db, research_id=list(runs), **opts):
        attrs = dict(**_pick(row, "review_no", "region", "workflow", "sharpe", "fitness", "prod_corr", "self_corr"),
                     preferred=row["preferred_status"])
        yield _record(runs[row["research_id"]]["task_id"], row["reviewed_at"], row["review_id"], row["alpha_id"],
                      row["candidate_status"], attrs, row["audit_id"])


def _profiles(db):
    bodies = db.rows("research_evidence", kind="profile_body", project_id=db.project_id, columns=("evidence_id",))
    profiles = {p["profile_id"]: p for p in db.rows(
        "data_profile", body_id=[e["evidence_id"] for e in bodies],
        columns=("profile_id", "body_id", "status", "entity_id", "dataset_id", "kind", "profile_sha", *_SCOPE))}
    for event in db.rows("profile_publication", profile_id=list(profiles)):
        profile = profiles[event["profile_id"]]
        seq = event["publication_no"]
        status = "CONFLICT" if event["decision"] == "CONFLICT" else profile["status"]
        attrs = dict(**_pick(profile, *_SCOPE, "dataset_id", "kind", "profile_sha"), publication_no=seq)
        yield _record(None, event["recorded_at"], event["profile_id"] + ":" + str(seq), profile["entity_id"], status,
                      attrs, profile["body_id"])


def _plans(db, tid):
    targets = defaultdict(list)
    for target in admitted_targets(db):
        targets[target["plan_id"]].append(target)
    for plan in db.rows("research_plan", project_id=db.project_id):
        for target in targets[plan["plan_id"]] or [{}]:
            task = None if target.get("task_deleted") else target.get("task_id")
            if tid is not None and task != tid:
                continue
            state = "admitted" if task else plan["preview_status"] or "pending"
            if target.get("task_deleted"):
                state = "deleted"
            identity = plan["plan_id"] + ":" + str(target.get("position", 0))
            attrs = dict(**_pick(plan, "kind", "target_count"), **_pick(target, "position", "simulation_limit"),
                         reason=target.get("reason_code"))
            yield _record(task, plan["created_at"], identity, target.get("dataset_id") or plan["kind"], state, attrs)


def _datasets(db, scope, ref, cached_only):
    filters = _pick(scope, *_SCOPE) if scope is not None else {}
    if ref:
        filters["dataset_id"] = ref
    datasets = db.rows("current_dataset", **filters)
    cached = [d["dataset_key"] for d in datasets if d["fields_at"]]
    counts = Counter(f["dataset_key"] for f in db.rows("platform_field", dataset_key=cached, columns=("dataset_key",)))
    for dataset in datasets:
        field_status = None
        if dataset["fields_at"]:
            field_status = "CACHED" if dataset["fields_fresh"] and dataset["source_consistent"] else "EXPIRED"
        if cached_only and field_status != "CACHED":
            continue
        attrs = dict(**_pick(dataset, *_SCOPE, "name", "field_count", "description", "coverage", "alpha_count"),
                     category=dataset["category_name"] or dataset["category_id"], observed_at=dataset["datasets_at"],
                     fields_observed_at=dataset["fields_at"], fields_status=field_status,
                     cached_field_count=counts[dataset["dataset_key"]] if dataset["fields_at"] else None)
        status = "current" if dataset["dataset_fresh"] and dataset["scope_fresh"] else "expired"
        yield _record(None, dataset["fields_at"], dataset["dataset_key"], dataset["dataset_id"], status, attrs)


def _catalog(db, area):
    if area == "scopes":
        for scope in db.rows("current_scope_options"):
            attrs = _pick(scope, "instrument_type", *_SCOPE, "neutralizations", "expires_at")
            yield _record(None, scope["observed_at"], scope["scope_id"], scope["region"] + " · " + scope["universe"],
                          "current" if scope["scope_fresh"] else "expired", attrs)
    elif area == "datasets":
        yield from _datasets(db, None, None, False)
    elif area == "fields":
        for field in current_field_profiles(db, diagnostics=True):
            attrs = dict(**_pick(field, "dataset_id", *_SCOPE, "coverage", "description"),
                         type=field["storage_type"], diagnostic_at=field["diagnostic_observed_at"])
            yield _record(None, field["observed_at"], field["dataset_key"] + ":" + field["field_id"], field["field_id"],
                          field["profile_state"] if field["catalog_fresh"] else "expired", attrs)
    else:
        key = area + "_at"
        stamp = db.require("platform_account", columns=(key,))[key]
        state = "current" if catalog_fresh_at(stamp, db.now(), "choice") else "expired"
        if area == "themes":
            for theme in db.rows("platform_theme"):
                attrs = dict(**_pick(theme, "multiplier", "power_pool", "start_date", "end_date", "requirements"),
                             description=theme["multiplier_description"], recommendations=theme["recommended_datasets"])
                yield _record(None, stamp, theme["theme_id"], theme["name"], state, attrs)
        else:
            for operator in db.rows("platform_operator"):
                name = operator["operator_name"]
                attrs = _pick(operator, "category", "scopes", "definition", "description")
                yield _record(None, stamp, name + "#" + operator["definition_sha"], name, state, attrs)


def _records(db, area, tid):
    if area == "tasks":
        for _, doc in task_rows(db, area, tid, {}, report=True):
            attrs = {k: v for k, v in doc.items() if k not in ("id", "task_id", "updated_at", "status", "label")}
            yield _record(doc["task_id"], doc["updated_at"], doc["id"], doc["label"], doc["status"], attrs)
    elif area == "plans":
        yield from _plans(db, tid)
    elif area == "profiles":
        if tid is None:
            yield from _profiles(db)
    elif area in _CATALOG:
        if tid is None:
            yield from _catalog(db, area)
    else:
        runs = _runs(db, tid)
        if area == "events":
            yield from _events(db, runs)
        elif area == "usage":
            yield from _usage(db, runs)
        elif area in ("cases", "batches"):
            yield from _case_records(db, runs, area)
        elif area in ("simulations", "pending"):
            yield from _simulations(db, runs, area)
        elif area in ("reviews", "latest"):
            yield from _reviews(db, runs, area == "latest")
        elif area == "diagnostics":
            yield from _diagnostics(db, runs)


def _rank(records, key, descending):
    # Stable ties always follow the immutable identifier. Missing measurements sort last.
    rows = sorted(records, key=lambda entry: entry[0])
    present, missing = [], []
    for entry in rows:
        (missing if entry[1].get(key) is None else present).append(entry)
    present.sort(key=lambda entry: entry[1][key], reverse=descending)
    return present + missing


def workbench_page(db: Facts, area, tid, skip_rows, take_rows):
    require(area in DATABASE_REPORTS and skip_rows >= 0 and 1 <= take_rows <= 100, "22023")
    ranked = _rank(((r["identity"], r) for r in _records(db, area, tid)), "stamp", True)
    rows = [entry for _, entry in ranked[skip_rows:skip_rows + take_rows]]
    if area == "tasks":
        progress = task_progress(db, {r["task"]: r["attrs"]["mode"] for r in rows})
        for row in rows:
            row["attrs"].update(progress[row["task"]])
    for n, row in enumerate(rows, 1):
        row["n"] = n
    return dict(rows=rows, more=len(ranked) > skip_rows + take_rows, offset=skip_rows, limit=take_rows)


def _shared_rows(db, area, tid, ref, opts):
    if area == "datasets":
        records = _datasets(db, opts["scope"], ref, opts.get("cached") is True)
    elif area == "events" and tid is None:
        return
    else:
        records = _records(db, area, None if area == "scopes" else tid)
    for row in records:
        identity, label = row["identity"], row["label"]
        doc = dict(id=identity, updated_at=row["stamp"], status=row["state"], label=label, **{
            k: v for k, v in row["attrs"].items() if k != "status"})
        if area not in ("scopes", "datasets"):
            doc.update(task_id=row["task"], evidence_id=row["proof"])
        if area == "events":
            doc.update(occurred_at=row["stamp"], kind=label)
        elif area == "simulations":
            if opts.get("verified") is True and doc["alpha_id"] is None:
                continue
            ids = opts.get("ids")
            if ids is not None and identity not in ids and doc["alpha_id"] not in ids:
                continue
            doc.update(result_id=identity, workflow=doc["kind"], status=row["attrs"]["status"])
        elif area == "diagnostics":
            doc["field_id"] = label
        elif area == "datasets":
            doc["id"] = label
        yield identity, doc


def _browser_rows(db, area, tid, ref, opts):
    if area in TASK_AREAS:
        yield from task_rows(db, area, tid, opts)
    elif area == "evaluations":
        yield from evaluation_rows(db, _runs(db, tid), opts)
    elif area in _SHARED:
        yield from _shared_rows(db, area, tid, ref, opts)
    else:
        require(area in CAMPAIGN_AREAS and ref, "22023")
        roots = [r for r in _runs(db, tid).values() if not r["parent_research_id"]
                 and ref in (r["campaign_id"], r["research_id"])]
        require(len(roots) == 1, "P0002")
        yield from campaign_rows(db, roots[0], area)


def browser_page(db: Facts, area, tid, ref, opts):
    size, number = opts["page_size"], opts["page"]
    validate_page(number, size)
    needle = validate_search(opts.get("q", ""), opts["direction"])
    rows = list(_browser_rows(db, area, tid, ref, opts))
    extra = {}
    if area == "events":
        extra["task_missing"] = not db.exists("research_task", task_id=tid, project_id=db.project_id, deleted_at=None)
    elif area == "scopes":
        extra["scopes"] = [_pick(doc, *_SCOPE) for _, doc in _rank(rows, "updated_at", True)]
    if needle:
        rows = [(k, doc) for k, doc in rows if needle in json.dumps(wire(doc), ensure_ascii=False).casefold()]
    options = {k: v for k, v in opts.items() if k not in ("page", "progress")}
    revisions = [digest(encoded(doc)) for _, doc in sorted(rows, key=lambda entry: entry[0])]
    version = digest(encoded([area, tid, ref, options, revisions]))
    ranked = _rank(rows, opts["sort"], opts["direction"] == "desc")
    page = page_rows([doc for _, doc in ranked], page=number, page_size=size)
    if area == "tasks" and opts.get("progress") is True:
        progress = task_progress(db, {item["task_id"]: item["mode"] for item in page["items"]})
        for item in page["items"]:
            item.update(progress[item["task_id"]])
    return dict(page, page_version=version, **extra)

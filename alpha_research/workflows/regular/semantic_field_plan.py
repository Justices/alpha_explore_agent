"""Versioned independent field decisions, frozen cache admission and bounded packets.

Only decisions explicitly requested under this contract may populate the cache.
The cached result is a source-bound inference, not verified predictive power.
"""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context

from alpha_research.agents.model_contracts import ModelError
from alpha_research.agents.parallel_calls import FIELD_WORKERS
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.workflows.regular.contracts import FIXED_FIELD_PACKET_SIZE
from alpha_research.workflows.regular.errors import FieldPacketModelError, ResearchError
from alpha_research.progress import write_pipeline_progress
from alpha_research.workflows.regular.semantic_knowledge import (
    FIELD, DATASET, enrich_request, project_pack, checked_environment,
)
from alpha_research.workflows.regular.semantic_contracts import (
    FIELD_ATTRIBUTES, _diagnostic_projection, _fields, _dataset,
    _dataset_request, stable_semantic_inputs, _ordered_fields,
)

POLICY = "independent_field_semantics_v2"
CACHE_CONTRACT = "semantic_independent_field_v2"
ADAPTIVE_MAX_FIELDS = 8
FIXED_PACKING = "fixed_10_v1"
TARGET_BYTES = 16384
INDEPENDENCE = (
    "Analyze each target field independently using its own supplied definition, "
    "its own diagnostics, and the frozen Dataset analysis. Do not compare, rank "
    "or infer one field from another field in this packet or from previous turns. "
    "Cross-field relationships belong to the later relationship graph stage."
)


def _request(inputs, dataset, ids, index, environment=None):
    fields = {row["id"]: row for row in inputs["fields"]}
    request = {
        **{key: inputs[key] for key in ("dataset_id", "scope", "dataset_description", "field_metadata_policy") if key in inputs},
        "dataset_semantics": dataset, "fields": [fields[field] for field in ids],
        "target_field_ids": ids, "attribute_keys": list(FIELD_ATTRIBUTES),
        **_diagnostic_projection(inputs, ids), "round_index": index,
        "field_semantic_policy": POLICY, "field_independence_instruction": INDEPENDENCE,
    }
    return enrich_request(request, environment, FIELD)


def _dependency(request, field):
    """Exact logical per-field input; exclude only packet peers and position."""
    return {
        **{key: value for key, value in request.items()
           if key not in ("fields", "target_field_ids", "field_diagnostics", "round_index", "knowledge_pack")},
        **({"knowledge_pack": project_pack(request["knowledge_pack"], [field])}
           if "knowledge_pack" in request else {}),
        "fields": [row for row in request["fields"] if row["id"] == field],
        "target_field_ids": [field],
        **({"field_diagnostics": [row for row in request["field_diagnostics"] if row["field_id"] == field]}
           if "field_diagnostics" in request else {}),
    }


def _key(account, dependency):
    return fingerprint_json([CACHE_CONTRACT, account, dependency])


def _path(context, key):
    return context.batch_dir.parent / ".semantic_fields" / (key + ".json")


def _call_valid(call, task, ids):
    from alpha_research.workflows.regular.semantic_evidence import _text
    return (isinstance(call, dict) and call.get("task") == task
            and call.get("field_ids") == ids and _text(call.get("call_id"))
            and _text(call.get("session_id"))
            and ("repair_of_call_id" not in call or
                 (_text(call["repair_of_call_id"]) and call["repair_of_call_id"] != call["call_id"])))


def _check_cached(record, account, request, field):
    from alpha_research.workflows.regular.semantic_evidence import _text
    if not isinstance(record, dict) or record.get("contract") != CACHE_CONTRACT or record.get("account_namespace") != account:
        raise ResearchError("field semantic cache account or contract changed")
    origin = record.get("origin_request")
    call = record.get("origin_call")
    if (not isinstance(origin, dict) or origin.get("field_semantic_policy") != POLICY
            or origin.get("field_independence_instruction") != INDEPENDENCE
            or set(origin) != set(request)
            or type(origin.get("round_index")) is not int or origin["round_index"] < 0
            or not isinstance(origin.get("fields"), list)
            or not 1 <= len(origin["fields"]) <= max(ADAPTIVE_MAX_FIELDS, FIXED_FIELD_PACKET_SIZE)
            or any(not isinstance(row, dict) or not _text(row.get("id")) for row in origin["fields"])):
        raise ResearchError("field semantic cache origin request invalid")
    ids = [row["id"] for row in origin["fields"]]
    if (len(set(ids)) != len(ids) or ids != origin.get("target_field_ids") or field not in ids
            or not _call_valid(call, "analyze_field_semantics", ids)
            or call.get("field_request_sha256") != fingerprint_json(origin)
            or not _text(record.get("origin_research_id"))):
        raise ResearchError("field semantic cache origin call invalid")
    dependency = _dependency(request, field)
    if (_dependency(origin, field) != dependency
            or record.get("field_key") != _key(account, dependency)
            or record.get("row_sha256") != fingerprint_json(record.get("row"))):
        raise ResearchError("field semantic cache dependency changed")
    _fields([record.get("row")], dependency["fields"])
    return record


def _read(context, account, request, field):
    key = _key(account, _dependency(request, field))
    path = _path(context, key)
    try:
        if any(item.is_symlink() for item in (path, *path.parents)) or not path.is_file():
            return None
        return _check_cached(read_json(path), account, request, field)
    except (OSError, ValueError, TypeError, KeyError, ResearchError):
        return None


def _publish(context, account, request, row, call):
    key = _key(account, _dependency(request, row["field_id"]))
    path = _path(context, key)
    try:
        if any(item.is_symlink() for item in (path, *path.parents)):
            return
        with SingleWriterLock(path.with_suffix(".lock")):
            if path.exists() or path.is_symlink():
                return
            record = {"contract": CACHE_CONTRACT, "account_namespace": account,
                      "field_key": key, "origin_request": request, "origin_call": call,
                      "origin_research_id": context.research_id, "row": row,
                      "row_sha256": fingerprint_json(row)}
            _check_cached(record, account, request, row["field_id"])
            atomic_write_json(path, record)
    except (WriterLockError, OSError, ValueError, ResearchError):
        return


def _entries(inputs, dataset, hits, environment, *, packing):
    """Freeze cache hits first; pack only misses in source order.

    Only adaptive plans use a soft byte target. A large shared context must
    not fragment fixed packets or truncate a field.
    """
    ids = [row["id"] for row in inputs["fields"]]
    entries = [{"kind": "cached", "field_ids": [field], "evidence": hits[field]}
               for field in ids if field in hits]
    misses = [field for field in ids if field not in hits]
    if packing == FIXED_PACKING:
        entries.extend({"kind": "model", "field_ids": misses[i:i + FIXED_FIELD_PACKET_SIZE]}
                       for i in range(0, len(misses), FIXED_FIELD_PACKET_SIZE))
        return entries
    # Small pools can otherwise fit one request even with many independent
    # decisions. Large pools still benefit from bounded packet aggregation.
    limit = ADAPTIVE_MAX_FIELDS
    if packing == "parallel_v1":
        limit = min(limit, max(1, (len(misses) + FIELD_WORKERS - 1) // FIELD_WORKERS))
    pending = []
    for field in misses:
        trial = pending + [field]
        if pending and (len(trial) > limit or
                        len(canonical_json_bytes(_request(inputs, dataset, trial, len(entries), environment))) > TARGET_BYTES):
            entries.append({"kind": "model", "field_ids": pending})
            pending = []
        pending.append(field)
    if pending:
        entries.append({"kind": "model", "field_ids": pending})
    return entries


def _cached_call(entry):
    evidence = entry["evidence"]
    origin = evidence["origin_call"]
    return {**origin, "field_ids": entry["field_ids"],
            "origin_field_ids": origin["field_ids"],
            "field_cache_origin": evidence["origin_research_id"],
            "field_cache_key": evidence["field_key"]}


def validate_field_record(record, inputs, *, complete=False):
    from alpha_research.workflows.regular.semantic_evidence import _text
    environment = checked_environment(record, inputs)
    profile, calls = record.get("profile"), record.get("analysis_calls")
    if not isinstance(profile, dict) or not isinstance(calls, list) or not isinstance(profile.get("fields"), list):
        raise ResearchError("independent semantic checkpoint unreadable")
    rows, dataset = profile["fields"], profile.get("dataset")
    plan = record.get("field_plan")
    if dataset is None:
        if rows or calls or plan is not None or "field_plan_sha256" in record or record["complete"] or complete:
            raise ResearchError("independent semantic checkpoint lacks Dataset stage")
        return profile
    stable = stable_semantic_inputs(inputs)
    _dataset(dataset, inputs)
    if not calls or not _call_valid(calls[0], "analyze_dataset_semantics", []):
        raise ResearchError("independent Dataset call lineage invalid")
    if "dataset_cache_origin" in calls[0] or "dataset_request_sha256" in calls[0]:
        if (not _text(calls[0].get("dataset_cache_origin"))
                or calls[0].get("dataset_request_sha256") != fingerprint_json(enrich_request(_dataset_request(stable), environment, DATASET))):
            raise ResearchError("semantic Dataset reuse fingerprint changed")
    if plan is None:
        if rows or len(calls) != 1 or record["complete"] or complete or "field_plan_sha256" in record:
            raise ResearchError("independent semantic checkpoint lacks frozen field plan")
        return profile
    account = inputs["semantic_account_namespace"]
    if (not isinstance(plan, dict) or plan.get("account_namespace") != account
            or plan.get("contract") != POLICY or plan.get("dataset_sha256") != fingerprint_json(dataset)
            or not isinstance(plan.get("entries"), list)
            or record.get("field_plan_sha256") != fingerprint_json(plan)):
        raise ResearchError("independent semantic field plan changed")
    entries = plan["entries"]
    sources = {row["id"]: row for row in stable["fields"]}
    hits = {}
    seen = set()
    for index, entry in enumerate(entries):
        if (not isinstance(entry, dict) or not isinstance(entry.get("field_ids"), list)
                or not entry["field_ids"] or any(not isinstance(field, str) or field not in sources or field in seen
                                                  for field in entry["field_ids"])
                or len(set(entry["field_ids"])) != len(entry["field_ids"])):
            raise ResearchError("independent semantic field plan coverage invalid")
        ids = entry["field_ids"]
        seen.update(ids)
        if entry.get("kind") == "cached" and len(ids) == 1:
            hits[ids[0]] = _check_cached(entry.get("evidence"), account,
                _request(stable, dataset, ids, index, environment), ids[0])
        elif entry.get("kind") != "model":
            raise ResearchError("independent semantic field plan kind invalid")
    packing = plan.get("packing")
    if (packing not in (None, "parallel_v1", FIXED_PACKING) or seen != set(sources)
            or entries != _entries(stable, dataset, hits, environment, packing=packing)):
        raise ResearchError("independent semantic field plan differs from frozen packet rules")
    count = len(calls) - 1
    if count > len(entries):
        raise ResearchError("independent semantic call lineage exceeds plan")
    completed_ids = {field for entry in entries[:count] for field in entry["field_ids"]}
    expected_sources = [row for row in inputs["fields"] if row["id"] in completed_ids]
    _fields(rows, expected_sources)
    by_id = {row["field_id"]: row for row in rows}
    for index, (entry, call) in enumerate(zip(entries[:count], calls[1:])):
        ids = entry["field_ids"]
        if entry["kind"] == "cached":
            if call != _cached_call(entry) or by_id[ids[0]] != entry["evidence"]["row"]:
                raise ResearchError("independent cached field lineage changed")
        elif (not _call_valid(call, "analyze_field_semantics", ids)
              or call.get("field_request_sha256") != fingerprint_json(_request(stable, dataset, ids, index, environment))
              or any(key in call for key in ("field_cache_origin", "field_cache_key", "origin_field_ids"))):
            raise ResearchError("independent field request lineage changed")
    finished = count == len(entries)
    if record["complete"] != finished or (complete and not finished):
        raise ResearchError("independent semantic completion inconsistent")
    return profile


def finish_fields(context, inputs, record, decide, path, *, resumed, stopped, workflow,
                  validate_record, parallel=False, fixed=False):
    stable = stable_semantic_inputs(inputs)
    dataset = record["profile"]["dataset"]
    account = inputs["semantic_account_namespace"]
    environment = checked_environment(record, inputs)
    if "field_plan" not in record:
        hits = {}
        # Open checkpoints must never adopt new shared evidence in place of
        # a previously dispatched request. A new plan is durable before calls.
        if not resumed:
            for field in stable["fields"]:
                if stopped():
                    raise ResearchError("stopped before semantic analysis")
                fid = field["id"]
                cached = _read(context, account, _request(stable, dataset, [fid], 0, environment), fid)
                if cached is not None:
                    hits[fid] = cached
        packing = "parallel_v1" if parallel else None
        if fixed:
            packing = FIXED_PACKING
        plan = {"contract": POLICY, "account_namespace": account,
                "dataset_sha256": fingerprint_json(dataset),
                "entries": _entries(stable, dataset, hits, environment, packing=packing)}
        if packing is not None:
            plan["packing"] = packing
        record["field_plan"] = plan
        record["field_plan_sha256"] = fingerprint_json(plan)
        validate_record(record, inputs)
        atomic_write_json(path, record)
        if not resumed:
            write_pipeline_progress("语义字段缓存状态", phase="semantic_field_cache", workflow=workflow,
                metrics={"cache_hits": len(hits), "cache_misses": len(stable["fields"]) - len(hits),
                         "fields": len(stable["fields"])})
    entries = record["field_plan"]["entries"]
    cursor = len(record["analysis_calls"]) - 1

    def checkpoint(rows, calls, next_cursor):
        merged = {row["field_id"]: row for row in record["profile"]["fields"] + rows}
        record["profile"]["fields"] = [merged[row["id"]] for row in inputs["fields"] if row["id"] in merged]
        record["analysis_calls"].extend(calls)
        record["complete"] = next_cursor == len(entries)
        validate_record(record, inputs)
        atomic_write_json(path, record)

    # All cached entries precede model packets and have already been frozen.
    # Apply their rows and individual provenance together; no repeated fsync
    # or full-plan validation per hit, no external operation to reconcile.
    cached_rows, cached_calls = [], []
    while cursor < len(entries) and entries[cursor]["kind"] == "cached":
        if stopped():
            raise ResearchError("stopped before semantic analysis")
        entry = entries[cursor]
        cached_rows.append(entry["evidence"]["row"])
        cached_calls.append(_cached_call(entry))
        cursor += 1
    if cached_calls:
        checkpoint(cached_rows, cached_calls, cursor)

    def analyze(index):
        if stopped():
            raise ResearchError("stopped before semantic analysis")
        ids = entries[index]["field_ids"]
        request = _request(stable, dataset, ids, index, environment)
        rows, call = decide("analyze_field_semantics", request, ids,
                            lambda answer: _ordered_fields(answer, request["fields"]))
        call["field_request_sha256"] = fingerprint_json(request)
        return request, rows, call

    def commit(index, result):
        request, rows, call = result
        checkpoint(rows, [call], index + 1)
        for row in rows:
            _publish(context, account, request, row, call)

    run_field_packets(analyze, commit, cursor, len(entries), parallel=parallel,
                      dataset=stable["dataset_id"], workflow=workflow, stopped=stopped)


def run_field_packets(analyze, commit, cursor, end, *, parallel, dataset, workflow, stopped):
    """Run frozen independent requests concurrently and commit only a verified prefix."""
    if not parallel or end - cursor < 2:
        for index in range(cursor, end):
            try:
                result = analyze(index)
            except ModelError as exc:
                raise FieldPacketModelError({index: exc}, end) from exc
            commit(index, result)
        return

    count = min(FIELD_WORKERS, end - cursor)
    write_pipeline_progress(f"{dataset} · 并行分析字段 · {end - cursor} 包，最多 {count} 路",
                            phase="semantic_parallel", workflow=workflow,
                            metrics={"packets": end - cursor, "workers": count})
    # Call responses are already journaled. Only this owner may advance the
    # ordered checkpoint. Out-of-order successes replay after an interruption.
    ready = {}
    inflight = {}
    next_index = cursor
    failed = False
    with ThreadPoolExecutor(max_workers=count, thread_name_prefix="regular-field") as pool:
        while cursor < end:
            while not failed and next_index < end and len(inflight) < count:
                if stopped():
                    raise ResearchError("stopped before semantic analysis")
                future = pool.submit(copy_context().run, analyze, next_index)
                inflight[future] = next_index
                next_index += 1
            done, _ = wait(inflight, return_when=FIRST_COMPLETED)
            for future in done:
                ready[inflight.pop(future)] = future
                if future.exception() is not None:
                    failed = True
            while cursor in ready:
                error = ready[cursor].exception()
                if isinstance(error, ModelError):
                    # The executor already waits for dispatched calls on exit.
                    # Collect their failures before reporting the first gap.
                    if inflight:
                        break
                    failures = {i: exc for i, job in ready.items()
                                if isinstance(exc := job.exception(), ModelError)}
                    raise FieldPacketModelError(failures, end) from error
                commit(cursor, ready.pop(cursor).result())
                cursor += 1

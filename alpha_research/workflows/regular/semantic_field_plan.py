from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from contextvars import copy_context

from alpha_research.agents.model_contracts import ModelError

from alpha_research.agents.parallel_calls import FIELD_WORKERS

from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json

from alpha_research.workflows.regular.contracts import FIXED_FIELD_PACKET_SIZE

from alpha_research.workflows.regular.errors import FieldPacketModelError, ResearchError

from alpha_research.progress import write_pipeline_progress

from alpha_research.workflows.regular.semantic_knowledge import (
    FIELD, enrich_request, project_pack,
)

from alpha_research.workflows.regular.semantic_contracts import (
    FIELD_ATTRIBUTES, diagnostic_projection, validated_semantic_fields,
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
        **diagnostic_projection(inputs, ids), "round_index": index,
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

def _call_valid(call, task, ids):
    from alpha_research.workflows.regular.semantic_evidence import semantic_text
    return (isinstance(call, dict) and call.get("task") == task
            and call.get("field_ids") == ids and semantic_text(call.get("call_id"))
            and semantic_text(call.get("session_id"))
            and ("repair_of_call_id" not in call or
                 (semantic_text(call["repair_of_call_id"]) and call["repair_of_call_id"] != call["call_id"])))

def _check_cached(record, account, request, field):
    from alpha_research.workflows.regular.semantic_evidence import semantic_text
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
            or any(not isinstance(row, dict) or not semantic_text(row.get("id")) for row in origin["fields"])):
        raise ResearchError("field semantic cache origin request invalid")
    ids = [row["id"] for row in origin["fields"]]
    if (len(set(ids)) != len(ids) or ids != origin.get("target_field_ids") or field not in ids
            or not _call_valid(call, "analyze_field_semantics", ids)
            or call.get("field_request_sha256") != fingerprint_json(origin)
            or not semantic_text(record.get("origin_research_id"))):
        raise ResearchError("field semantic cache origin call invalid")
    dependency = _dependency(request, field)
    if (_dependency(origin, field) != dependency
            or record.get("field_key") != _key(account, dependency)
            or record.get("row_sha256") != fingerprint_json(record.get("row"))):
        raise ResearchError("field semantic cache dependency changed")
    validated_semantic_fields([record.get("row")], dependency["fields"])
    return record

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

"""Independently verify the owner snapshot, retaining counts rather than private inputs."""

from collections import Counter, defaultdict
import json
from operator import itemgetter

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.operations.batch_facts import charged_by_task
from alpha_research.domain.operations.catalog import SCOPE
from alpha_research.domain.operations.common import digest, encoded, require
from alpha_research.domain.operations.models import call_ticket, match_model_call, read_model_decision
from alpha_research.domain.operations.simulation_attempts import LOCATION
from alpha_research.domain.operations.simulation_facts import post_binding, submission_manifest, valid_send_marker
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from .records import ResearchRecords
from .sql import migration_evidence as sql
from .sql import migration_views as views


_CHECKS = (
    "blob", "manual", "missing_original", "member_count", "catalog_scope", "full_catalog", "knowledge_member",
    "field_raw", "catalog_source", "catalog_member", "catalog_subset", "model_invocation", "model_binding",
    "model_context", "model_pack", "model_order", "model_receipt", "event_order", "event_digest", "event_unverified",
    "submission_binding", "held_keys_or_history", "publication_predecessor", "frozen_sources", "task_budget",
    "group_members", "result_members", "conflicting_ack", "transport_conflict", "unclosed_launch",
    "unsettled_simulation", "retained_ack", "unsettled_model", "unclosed_probe", "deleted_task",
)
_INVALID = (CatalogStorageError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError)


def _canonical(raw):
    value = json.loads(raw)
    if canonical_json_bytes(value) != raw:
        raise ValueError("Unverifiable original encoding")
    return value


def _catalog_failure(kind, mode, count, checksum, payload, original, members):
    source = payload if mode == "FULL" else original
    if not source or digest(source) != checksum:
        return "catalog_source"
    document = _canonical(source)
    if kind == "settings":
        return None if mode == "FULL" and count == 1 and members == [("settings", 1, 1, checksum)] else "catalog_member"
    key = "rows" if kind == "datasets" else kind
    items = document[key] if isinstance(document, dict) else document
    if not isinstance(items, list) or len(items) != count:
        return "catalog_source"
    chosen = []
    for expected, (name, position, ordinal, definition) in enumerate(members, 1):
        if position != expected or not 1 <= ordinal <= count or (mode == "FULL" and position != ordinal):
            return "catalog_member"
        row = items[ordinal - 1]
        identity = row["name"] + "#" + definition if kind == "operators" else row["id"]
        if identity != name or fingerprint_json(row) != definition:
            return "catalog_member"
        chosen.append(row)
    if mode == "FULL" and len(chosen) != count:
        return "catalog_member"
    if mode == "SELECTED" and (not chosen or canonical_json_bytes(chosen) != payload):
        return "catalog_subset"


def _originals(queries, size, at, failures):
    for statement, key in ((sql.BLOBS, "blob"), (sql.MANUALS, "manual"), (sql.FIELD_RAW, "field_raw")):
        for rows in queries.batches(statement, size=min(size, 4)):
            for checksum, *counts, data in rows:
                failures[key] += digest(data) != checksum or bool(counts and counts[0] != len(data))
    for batch in queries.batches(sql.MISSING_ORIGINALS, size=size):
        failures["missing_original"] += len(batch)
    # Original catalog responses can be much larger than a normal row.
    for batch in queries.batches(sql.CATALOGS, size=min(size, 4)):
        for account, proof, *data in batch:
            db = ResearchRecords(queries, account, None, readonly=True, at=at)
            rows = db.rows("evidence_member", evidence_id=proof)
            members = [(m["member_key"], m["member_pos"], m["source_ordinal"], m["definition_sha"])
                       for m in sorted(rows, key=itemgetter("member_pos"))]
            try:
                problem = _catalog_failure(*data, members)
            except _INVALID:
                problem = "catalog_source"
            if problem:
                failures[problem] += 1


def _proofs(db, failures):
    counts = Counter(r["evidence_id"] for r in db.rows("evidence_member", columns=("evidence_id",)))
    for proof in db.rows("research_evidence"):
        ref = proof["evidence_id"]
        if proof["member_count"] is not None:
            failures["member_count"] += proof["member_count"] != counts[ref]
        mode = proof["selection_mode"]
        if mode in ("FULL", "SELECTED"):
            fields = [db.account_id, proof["kind"], *(proof[k] for k in SCOPE), proof["dataset_id"]]
            failures["catalog_scope"] += fingerprint_json(fields) != proof["query_sha"]
            failures["full_catalog"] += mode == "FULL" and proof["bytes_sha"] != proof["source_sha"]
        if mode == "MEMBERS" and proof["kind"] == "knowledge_pack":
            try:
                pack = db.doc(ref)
                for member in db.rows("evidence_member", evidence_id=ref):
                    failures["knowledge_member"] += member["definition_sha"] != fingerprint_json(pack[member["member_key"]])
            except _INVALID:
                failures["knowledge_member"] += 1
        if proof["owner_kind"] == "batch" and proof["usage_key"] in ("generation-input", "native-generation"):
            try:
                _verify_frozen(db, proof)
            except _INVALID:
                failures["frozen_sources"] += 1


def _model_failure(db, run, call):
    info = call["session_info"]
    identity = info.get("identity")
    if not isinstance(identity, dict) or fingerprint_json(identity) != call["invocation_sha"]:
        return "model_invocation"
    try:
        match_model_call(db, call_ticket(call))
        context = db.require("research_evidence", evidence_id=call["context_id"])
        pack = db.one("research_evidence", evidence_id=info.get("pack_id"))
        if info.get("pack_id"):
            require(pack and pack["project_id"] == db.project_id and pack["kind"] == "knowledge_pack"
                    and pack["owner_kind"] == "knowledge_pack" and pack["owner_id"] == pack["bytes_sha"])
        expected = {k: call[k] for k in ("research_id", "batch_id", "session_id", "item_id", "call_task",
                                         "position_key", "backend", "route_sha", "backend_sha")}
        expected.update(business_research_id=run["business_research_id"], role=call["role_name"],
                        context_sha=context["bytes_sha"], knowledge_pack_ref=pack["bytes_sha"] if pack else None,
                        campaign_dataset_id=call["dataset_id"] if run["mode"] == "campaign" else None)
        require(all(k in identity and identity[k] == v for k, v in expected.items()))
        task = db.require("research_task", task_id=run["task_id"], project_id=db.project_id)
        config = identity["configuration_sha"]
        require(config == task["configuration_sha"] or (task["workflow"] == "optimization"
                and db.doc(task["configuration_id"]).get("configuration_sha") == config))
        if call["item_id"]:
            item = db.require("research_item", research_id=call["research_id"], item_id=call["item_id"],
                              position_key=call["position_key"])
            require(context["parent_id"] == item["input_id"] and context["source_sha"] == item["item_sha"]
                    and context["canonical_sha"] == item["input_sha"] == context["bytes_sha"])
    except _INVALID:
        return "model_binding"
    document = _canonical(db.raw(call["context_id"]))
    if not isinstance(document, dict):
        return "model_context"
    knowledge = document.get("knowledge_pack")
    if knowledge is None:
        if pack is not None or identity["knowledge_pack_ref"] is not None:
            return "model_pack"
    elif not pack or canonical_json_bytes(knowledge) != db.raw(pack["evidence_id"]):
        return "model_pack"


def _model_receipt(db, call):
    record = read_model_decision(db, call_ticket(call))
    audit = record["audit"]
    require(all(audit[k] == call[k] for k in ("call_id", "status", "invocation_sha")))
    require(audit.get("response_sha") == record["response_sha"])
    require((call["response_id"] is None) == (call["status"] == "UNKNOWN"))
    if call["response_id"]:
        payload = record["response"]
        require(payload["status"] == call["status"].lower())
        require(all(payload.get(k) == call[k] for k in ("token_in", "token_out")))


def _models(queries, db, runs, failures):
    counts = Counter()
    for call in sorted(db.rows("model_call"), key=itemgetter("research_id", "reservation_no")):
        run = runs[call["research_id"]]
        # A fresh reader bounds the lifetime of provider response and knowledge-pack bytes.
        project = ResearchRecords(queries, db.account_id, run["project_id"], readonly=True, at=db.now())
        counts[run["research_id"]] += 1
        failures["model_order"] += call["reservation_no"] != counts[run["research_id"]]
        failures["unsettled_model"] += call["settled_at"] is None
        try:
            problem = _model_failure(project, run, call)
        except _INVALID:
            problem = "model_context"
        if problem:
            failures[problem] += 1
        if call["status"] != "IN_FLIGHT":
            try:
                _model_receipt(project, call)
            except _INVALID:
                failures["model_receipt"] += 1


def _event_digest(db, event):
    kind = event["stream_kind"]
    if kind == "execution" and event["dispatch_id"]:
        return digest(encoded(event["details"]))
    proof = db.require("research_evidence", evidence_id=event["proof_id"])
    if kind in ("offline_cycle", "remedy", "feedback", "operator_note", "field_note", "evidence_validity"):
        return digest((event["previous_sha"] or "").encode() + db.raw(event["proof_id"]))
    if kind in ("attribution", "task_cleanup"):
        return proof["bytes_sha"]
    if kind == "artifact_purge":
        return proof["source_sha"]


def _events(db, failures):
    positions, prior = Counter(), {}
    for event in sorted(db.rows("research_event"), key=itemgetter("seq")):
        stream = event["stream_kind"], event["stream_id"]
        positions[stream] += 1
        linked = event["stream_kind"] not in ("task_cleanup", "artifact_purge")
        failures["event_order"] += (event["seq"] != positions[stream]
                                    or linked and prior.get(stream) != event["previous_sha"])
        prior[stream] = event["event_sha"]
        try:
            computed = _event_digest(db, event)
        except _INVALID:
            computed = None
        failures["event_unverified"] += computed is None
        failures["event_digest"] += computed is not None and computed != event["event_sha"]


def _verify_attempt(db, run, unit, attempt, number, prior, manifest):
    require(number == attempt["attempt_no"] and attempt["task_id"] == run["task_id"]
            and attempt["intent_id"] == unit["intent_id"])
    ref = attempt["platform_request_id"]
    identity = dict(project_id=run["project_id"], source_sha=unit["request_sha"], canonical_sha=manifest)
    require(db.exists("research_evidence", **identity, evidence_id=ref, kind="platform_request",
                      owner_kind="intent", owner_id=attempt["intent_id"], parent_id=unit["request_id"]))
    post_binding(db, ref)
    if prior:
        require(prior["status"] == "PROVEN_UNSENT" and ref == prior["platform_request_id"])
    identity.update(owner_kind="submission_attempt", owner_id=attempt["attempt_id"])
    require(db.exists("research_evidence", **identity, evidence_id=attempt["admission_id"],
                      kind="recovery_authorization" if prior else "submission_admission",
                      usage_key=attempt["launch_id"], parent_id=prior["settlement_id"] if prior else ref))
    if attempt["marker_id"]:
        proof = db.require("research_evidence", **identity, evidence_id=attempt["marker_id"],
                           kind="post_started", usage_key="post:" + attempt["launch_id"], parent_id=ref)
        require(valid_send_marker(db, attempt, proof))


def _submissions(db, runs, units, attempts, failures):
    history = {(h["domain_key"], h["fingerprint"]) for h in db.rows(
        "backtest_fingerprint", contract="backtest_v2", columns=("domain_key", "fingerprint"))}
    groups = defaultdict(list)
    for attempt in attempts.values():
        groups[attempt["unit_id"]].append(attempt)
    results = Counter((x["unit_id"], x["readback_id"]) for x in db.rows(
        "alpha_result", columns=("unit_id", "readback_id")))
    expressions = defaultdict(list)
    for expression in db.rows("research_expression", columns=(
            "unit_id", "key_held", "history_fingerprint", "local_fingerprint")):
        expressions[expression["unit_id"]].append(expression)
    for uid, unit in units.items():
        run = runs[unit["research_id"]]
        failures["group_members"] += len(expressions[uid]) != unit["member_count"]
        if unit["status"] == "READ_BACK":
            failures["result_members"] += results[uid, unit["readback_id"]] != unit["member_count"]
        previous = None
        if groups[uid]:
            manifest = submission_manifest(db, uid)
            for number, attempt in enumerate(sorted(groups[uid], key=itemgetter("attempt_no")), 1):
                try:
                    _verify_attempt(db, run, unit, attempt, number, previous, manifest)
                except _INVALID:
                    failures["submission_binding"] += 1
                previous = attempt
        last = previous["status"] if previous else None
        held = last not in (None, "COMPLETE", "PROVEN_UNSENT")
        platform_key = last == "COMPLETE" and unit["effective_type"] == "REGULAR"
        workspace_key = unit["status"] == "READ_BACK" and unit["kind"] in ("regular", "diagnostic")
        for row in expressions[uid]:
            failures["held_keys_or_history"] += (
                row["key_held"] != held
                or platform_key and ("PLATFORM_REGULAR", row["history_fingerprint"]) not in history
                or workspace_key and ("WORKSPACE:" + run["workspace_id"], row["local_fingerprint"]) not in history
            )


def _verify_ack(db, ack, proof, attempt, unit, run):
    require(attempt["status"] != "PROVEN_UNSENT" and attempt["marker_id"])
    require(proof["kind"] == "transport_ack" and proof["usage_key"] == "ack"
            and proof["owner_kind"] == "submission_attempt" and proof["contract"] == "transport_ack_v1")
    require(proof["project_id"] == run["project_id"] and proof["parent_id"] == attempt["marker_id"]
            and proof["source_sha"] == unit["request_sha"])
    marker = db.require("research_evidence", evidence_id=attempt["marker_id"])
    launch = db.require("task_execution", launch_id=attempt["launch_id"], task_id=attempt["task_id"])
    require(launch["execution_id"] and proof["observed_at"] >= marker["observed_at"])
    if "binding" in marker["provenance"]:
        binding = marker["provenance"]["binding"]
        require(binding["launch_id"] == launch["launch_id"] and binding["execution_id"] == launch["execution_id"])
    require(set(ack) == {"location", "http_status"} and LOCATION.fullmatch(ack["location"])
            and ack["http_status"] in (200, 201, 202))
    if attempt["location_path"] is not None:
        require(attempt["location_path"] == ack["location"] and attempt["receipt"] == ack
                and attempt["ack_at"] >= proof["observed_at"])
    require(not db.exists("research_evidence", owner_kind="submission_attempt", owner_id=attempt["attempt_id"],
                          kind=("proven_unsent", "transport_observation")))


def _acknowledgements(db, runs, units, attempts, failures):
    addresses = defaultdict(set)
    saved, retained = set(), set()
    for proof in db.rows("research_evidence", owner_kind="submission_attempt", columns=("kind",)):
        failures["transport_conflict"] += proof["kind"] == "transport_conflict"
    acknowledgements = {r["evidence_id"]: r for r in db.rows("research_evidence", kind="transport_ack")}
    for proof in db.rows("research_evidence", owner_kind="submission_attempt", usage_key="ack"):
        acknowledgements[proof["evidence_id"]] = proof
    for proof in acknowledgements.values():
        aid = proof["owner_id"]
        saved.add(aid)
        if proof["kind"] == "transport_ack" and proof["owner_kind"] == "submission_attempt":
            retained.add(aid)
        try:
            ack = db.doc(proof["evidence_id"])
            addresses[ack["location"]].add(aid)
            attempt = attempts[aid]
            unit = units[attempt["unit_id"]]
            _verify_ack(db, ack, proof, attempt, unit, runs[unit["research_id"]])
        except _INVALID:
            failures["conflicting_ack"] += 1
    for aid, attempt in attempts.items():
        failures["unsettled_simulation"] += attempt["settled_at"] is None
        failures["retained_ack"] += attempt["ack_at"] is None and aid in retained
        if attempt["location_path"] is not None:
            addresses[attempt["location_path"]].add(aid)
            failures["conflicting_ack"] += aid not in saved
    failures["conflicting_ack"] += sum(len(ids) > 1 for ids in addresses.values())


def _approval(db, record, previous_no):
    proof = db.require("research_evidence", evidence_id=record["proof_id"], kind="profile_approval",
                       owner_kind="profile", owner_id=record["profile_id"])
    labels = proof["provenance"]
    require(labels["mode"] == record["mode"] and labels.get("expected_sha") == record["expected_sha"])
    if "expected_publication" in labels:
        require(db.doc(proof["evidence_id"])["expected_publication"] == labels["expected_publication"] == previous_no)


def _publications(db, failures):
    profiles = {r["profile_id"]: r["profile_sha"] for r in db.rows("data_profile", columns=("profile_id", "profile_sha"))}
    versions, counts = {}, Counter()
    for publication in sorted(db.rows("profile_publication"), key=itemgetter("publication_no")):
        key = publication["key_sha"]
        prior = versions.get(key)
        pid = prior["profile_id"] if prior else None
        counts[key] += 1
        try:
            require(counts[key] == publication["publication_no"] and pid == publication["previous_id"])
            require((publication["decision"] == "PUBLISHED") == (profiles.get(pid) == publication["expected_sha"]))
            if publication["mode"] in ("MANUAL", "REPAIR"):
                _approval(db, publication, prior["publication_no"] if prior else None)
        except _INVALID:
            failures["publication_predecessor"] += 1
        if publication["decision"] == "PUBLISHED":
            versions[key] = publication


def _verify_frozen(db, proof):
    doc = db.doc(proof["evidence_id"])
    bid = proof["owner_id"]
    native = proof["usage_key"] == "native-generation"
    batch = db.require("research_batch", batch_id=bid)
    run = db.require("research_run", research_id=batch["research_id"], project_id=proof["project_id"])
    require(proof["contract"] == proof["kind"] + "_v1")
    require(proof["parent_id"] and proof["parent_id"] == (batch["inputs_id"] if native else batch["pool_id"]))
    owner = dict(project_id=proof["project_id"], owner_kind="batch", owner_id=bid)
    members = {}
    if native:
        require(proof["kind"] == "native_generation_input")
        require(db.exists("research_evidence", **owner, evidence_id=batch["inputs_id"], kind="native_inputs"))
    else:
        require(proof["kind"] == "generation_input" and doc["pool_id"] == batch["pool_id"]
                and doc["policy"] == "field_packets_10_v1")
        for kind in ("operators", "settings"):
            require(db.exists("research_evidence", **owner, kind=kind, usage_key=kind, evidence_id=doc[kind + "_id"]))
        members = {m["member_key"]: m for m in db.rows("evidence_member", evidence_id=batch["pool_id"])}
    refs = doc["knowledge_sources"]
    require(isinstance(refs, list))
    sources = {r["profile_id"]: r for r in refs}
    relations = db.rows("profile_relation", batch_id=bid, relation="consumed_by")
    require(len(relations) == len(refs) == len(sources) == len({t["profile_id"] for t in relations}))
    order, fields = [], {}
    for relation in relations:
        pid = relation["profile_id"]
        require(relation["research_id"] == batch["research_id"]
                and relation["consumption_input_id"] == (batch["pool_id"] or batch["inputs_id"]))
        profile = db.require("data_profile", profile_id=pid)
        body = db.require("research_evidence", evidence_id=profile["body_id"], project_id=proof["project_id"],
                          bytes_sha=profile["profile_sha"])
        event = db.require("profile_publication", key_sha=profile["key_sha"], profile_id=pid,
                           publication_no=sources[pid]["publication_no"], decision="PUBLISHED")
        require(event["recorded_at"] <= proof["observed_at"])
        ref = dict(profile_id=pid, key_sha=profile["key_sha"], profile_sha=profile["profile_sha"],
                   publication_no=event["publication_no"])
        packet = db.doc(body["evidence_id"])
        if native:
            require(event["mode"] == "MANUAL" and profile["kind"] == "native_research_feedback"
                    and profile["status"] == "HISTORICAL" and packet["body"] == profile["content"])
            observation = profile["content"]["feedback"]
            require(observation["workflow"] == run["workflow"] and observation["research_id"] != run["research_id"]
                    and observation.get("source_alpha_id") == run["source_alpha_id"])
            feedback = dict(sha256=profile["profile_sha"], advisory_only=True, qualification_authority=False,
                            observation=observation)
            order.append(((-profile["created_at"].timestamp(), pid), ref, feedback))
        else:
            member = members[profile["entity_id"]]
            require(profile["kind"] == "field_semantics" and profile["status"] == "PROPOSED"
                    and member["definition_sha"] == profile["definition_sha"])
            fields[profile["entity_id"]] = packet
            order.append((member["member_pos"], dict(ref, entity_id=profile["entity_id"]), None))
    order.sort(key=itemgetter(0))
    require(refs == [x[1] for x in order])
    if native:
        require(len(order) <= 8 and doc["advisory_feedback"] == [x[2] for x in order])
    else:
        require(doc["evidence"] == fields)


def integrity_checks(queries, *, size, at):
    """Return independent invariant violations and counts of outstanding but legitimate work."""
    failures = dict.fromkeys(_CHECKS, 0)
    _originals(queries, size, at, failures)
    for account in queries.named(views.ACCOUNTS):
        db = ResearchRecords(queries, account["account_id"], None, readonly=True, at=at)
        runs = {r["research_id"]: r for r in db.rows("research_run")}
        tasks = db.rows("research_task")
        used = charged_by_task(db, [t["task_id"] for t in tasks])
        failures["task_budget"] += sum(t["expression_limit"] is not None and t["expression_limit"] < used[t["task_id"]]
                                       for t in tasks)
        failures["deleted_task"] += sum(t["deleted_at"] is not None for t in tasks)
        failures["unclosed_probe"] += sum(p["claimed_at"] is not None for p in db.rows("probe_observation", closed_at=None))
        failures["unclosed_launch"] += sum(l["reserved_slots"] is not None or l["status"] != "queued"
                                           for l in db.rows("task_execution", closed_at=None))
        _proofs(db, failures)
        _events(db, failures)
        _models(queries, db, runs, failures)
        _publications(db, failures)
        units = {u["unit_id"]: u for u in db.rows("simulation_intent")}
        attempts = {t["attempt_id"]: t for t in db.rows("submission_attempt")}
        _submissions(db, runs, units, attempts, failures)
        _acknowledgements(db, runs, units, attempts, failures)
    return failures

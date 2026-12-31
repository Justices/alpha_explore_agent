"""Account-wide publication order and project-scoped, immutable knowledge versions."""

import json
from uuid import uuid4

from .catalog import project_freshness
from .task_facts import visible_run, visible_runs
from .common import Facts, Records, digest, encoded, require

_SCOPE = ("region", "delay", "universe")
_IDENTITY = (*_SCOPE, "kind", "entity_id", "dataset_id", "category_id")
_MANUAL = ("category_taxonomy", "scope_dataset_taxonomy", "dataset_taxonomy", "research_direction")


def _visible(db, profile):
    return db.evidence.exists(evidence_id=profile["body_id"], project_id=db.project_id)


def visible_versions(db: Facts, profiles):
    bodies = {row["evidence_id"] for row in db.evidence.find(project_id=db.project_id, evidence_id={p["body_id"] for p in profiles},
        kind="profile_body", columns=("evidence_id",))}
    return {p["profile_id"]: p for p in profiles if p["body_id"] in bodies}


def _latest(events):
    return max((v for v in events if v["decision"] == "PUBLISHED"), key=lambda v: v["publication_no"], default=None)


def publication_basis(db: Facts, key_sha):
    latest = _latest(db.publications.find(key_sha=key_sha))
    if not latest:
        return {"status": "EMPTY"}
    current = db.profiles.require(key_sha=key_sha, profile_id=latest["profile_id"])
    if not _visible(db, current):
        return {"status": "RESTRICTED"}
    return dict(status="AVAILABLE", sha256=current["profile_sha"], profile_id=current["profile_id"],
                publication_no=latest["publication_no"])


def profile_record(db: Facts, key_sha, version):
    basis = publication_basis(db, key_sha)
    current = basis.get("publication_no")
    result = dict(status="NOT_FOUND", sha256=None, write_basis=basis["status"] == "EMPTY",
                  current_publication_no=current)
    if basis["status"] == "RESTRICTED":
        result["reason"] = "LATEST_PUBLICATION_RESTRICTED"
    events = db.publications.find(key_sha=key_sha, decision="PUBLISHED")
    for event in sorted(events, key=lambda v: v["publication_no"], reverse=True):
        profile = db.profiles.require(profile_id=event["profile_id"])
        if version is not None and profile["profile_sha"] != version:
            continue
        if _visible(db, profile):
            result.update(status="AVAILABLE", sha256=profile["profile_sha"], record=db.doc(profile["body_id"]),
                          publication_no=event["publication_no"], write_basis=event["publication_no"] == current)
            break
    return result


def plan_catalog(db: Facts, sha):
    rows = db.evidence.find(project_id=db.project_id, owner_kind="plan", selection_mode="FULL",
                   bytes_sha=sha, kind=("datasets", "fields"), columns=("evidence_id",))
    return db.doc(rows[0]["evidence_id"]) if rows else None


def _require_identity(db, key, key_sha, source):
    require(digest(encoded(key)) == key_sha and source["project_id"] == db.project_id)
    require(db.accounts.exists(origin=key["origin"], account_namespace=key["account_namespace"]))
    require(source["instrument_type"] == "EQUITY" and all(source[k] == key[k] for k in _SCOPE))
    identity = {k: key.get(k) for k in _IDENTITY}
    for row in db.profiles.find(key_sha=key_sha, columns=_IDENTITY):
        require(all(row[k] == value for k, value in identity.items()))
    require(all(row["key_sha"] == key_sha for row in db.profiles.find(columns=("key_sha",), **identity)))
    return identity


def _definition(db, key, source):
    kind, entity, dataset = key["kind"], key["entity_id"], key.get("dataset_id")
    if kind == "native_research_feedback":
        require(source["kind"] == "native_readback")
    elif kind in ("scope_dataset_taxonomy", "category_taxonomy"):
        require(source["kind"] == "datasets")
    elif kind == "dataset_semantics" and source["kind"] == "datasets":
        require(entity == dataset and db.members.exists(evidence_id=source["evidence_id"], member_key=dataset))
    else:
        require(source["kind"] == "fields" and source["dataset_id"] == dataset)
        if kind == "field_semantics":
            return db.members.require(evidence_id=source["evidence_id"], member_key=entity)["definition_sha"]
    return None


def _seal_relations(db, profile, source, item_id):
    body = profile["content"]
    families = body.get("classified_profiles", {}).get("field_families", [])
    # A classification without a vocabulary carries its members on the frozen group.
    groups = {}
    if families and "classification" in body:
        groups = {(g["axis"], g["label"]): g["member_ids"] for g in body["classification"]["groups"]}
    links = []
    for family in families:
        require(source["kind"] == "fields" and source["dataset_id"] == profile["dataset_id"])
        members = family.get("member_ids")
        if members is None:
            members = groups.get((family["axis"], family["label"]))
        representatives = set(family.get("representative_ids", []))
        require(isinstance(members, list) and len(members) == family.get("member_count", len(members))
                and representatives.issubset(members))
        for member in members:
            links.append(dict(relation_id=str(uuid4()), profile_id=profile["profile_id"],
                              relation="family_member", member_source_id=profile["source_id"], member_id=member,
                              family_id=family["family_id"], representative=member in representatives))
    if links:
        db.relations.add_many(links)
    if not item_id:
        return
    for link in db.dependencies.find(item_id=item_id):
        dep = db.items.require(item_id=link["depends_on"])
        target = db.profiles.require(key_sha=dep["profile_key_sha"], profile_sha=dep["proposal_sha"])
        require(db.publications.exists(profile_id=target["profile_id"], decision="PUBLISHED")
                and all(profile[k] == target[k] for k in _SCOPE)
                and (not profile["dataset_id"] or not target["dataset_id"] or profile["dataset_id"] == target["dataset_id"]))
        db.relations.add(relation_id=str(uuid4()), profile_id=profile["profile_id"],
                  relation="depends_on", target_profile_id=target["profile_id"])


def store_profile(db: Records, key_sha, raw, source, input_sha, contract, *, status="PROPOSED",
                  call_id=None, item_id=None, rebound_from=None, reuse=False):
    """Insert content and its edges together, before its first publication decision."""
    sha = digest(raw)
    prior = db.profiles.get(key_sha=key_sha, profile_sha=sha)
    if prior:
        require(_visible(db, prior))
        return prior
    require(not reuse)
    record = json.loads(raw)
    key = record["key"]
    identity = _require_identity(db, key, key_sha, source)
    definition = _definition(db, key, source)
    if rebound_from:
        require(db.profiles.exists(key_sha=key_sha, profile_id=rebound_from, input_sha=input_sha, contract=contract)
                and db.publications.exists(profile_id=rebound_from, decision="PUBLISHED"))
    profile_id = str(uuid4())
    proof = db.proof("profile", profile_id, "body", "profile_body", raw, source["evidence_id"], input_sha, sha)
    profile = db.profiles.add(**identity, profile_id=profile_id, key_sha=key_sha, profile_sha=sha,
                        rebound_from=rebound_from, scope_sha=source["query_sha"], definition_sha=definition,
                        input_sha=input_sha, contract=contract, source_id=source["evidence_id"], body_id=proof,
                        call_id=call_id, status=status, content=record["body"], created_at=db.now())
    _seal_relations(db, profile, source, item_id)
    return profile


def publish_profile(db: Records, profile, expected, mode="AUTO", proof=None):
    """Return decision and exact receipt number, retaining conflicts in account order."""
    pid, key_sha = profile["profile_id"], profile["key_sha"]
    if mode in ("MANUAL", "REPAIR"):
        approval = db.evidence.require(project_id=db.project_id, evidence_id=proof,
                              kind="profile_approval", owner_kind="profile", owner_id=pid)["provenance"]
        require(approval["mode"] == mode and approval.get("expected_sha") == expected)
    else:
        require(mode == "AUTO" and proof is None)
    events = db.publications.find(key_sha=key_sha)
    latest = _latest(events)
    previous = latest["profile_id"] if latest else None
    current = db.profiles.require(profile_id=previous)["profile_sha"] if previous else None
    if previous == pid:
        require(current == expected, "CATALOG_CHANGED")
        return "UNCHANGED", latest["publication_no"]
    number = max((v["publication_no"] for v in events), default=0) + 1
    decision = "PUBLISHED" if current == expected else "CONFLICT"
    db.publications.add(key_sha=key_sha, profile_id=pid, expected_sha=expected, previous_id=previous,
              publication_no=number, decision=decision, mode=mode, proof_id=proof, recorded_at=db.now())
    return decision, number


def require_predecessor(db, key_sha, expected):
    prior = db.profiles.get(key_sha=key_sha, profile_sha=expected)
    if prior:
        require(len(db.publications.find(key_sha=key_sha, profile_id=prior["profile_id"],
                            decision="PUBLISHED")) <= 1, "CATALOG_CHANGED")


def publish_knowledge(db: Records, source, key_sha, raw, expected):
    record, sha = json.loads(raw), digest(raw)
    key = record["key"]
    src = db.evidence.require(evidence_id=source, project_id=db.project_id, selection_mode="FULL",
                     owner_kind="plan", bytes_sha=record["evidence"]["sha256"], kind=("datasets", "fields"))
    require(key["kind"] in _MANUAL and record["status"] == "PROPOSED" and isinstance(record["body"], dict)
            and all(src[k] == key.get(k) for k in (*_SCOPE, "dataset_id")))
    basis = publication_basis(db, key_sha)
    require(basis["status"] != "RESTRICTED")
    previous, number = basis.get("sha256"), basis.get("publication_no")
    stale = dict(status="CONFLICT", sha256=sha, current=previous, reason="STALE_PREDECESSOR")
    if isinstance(expected, dict):
        if type(expected.get("publication_no")) is not int or expected != dict(sha256=previous, publication_no=number):
            return stale
        expected = previous
    elif expected is not None:
        require_predecessor(db, key_sha, expected)
    if previous == sha:
        return dict(status="UNCHANGED", sha256=sha, publication_no=number) if expected == previous else stale
    profile = store_profile(db, key_sha, raw, src, src["bytes_sha"], "manual_knowledge_v1")
    approval = dict(mode="MANUAL", expected_sha=expected, expected_publication=number, sha256=sha,
                    producer=record.get("producer"))
    proof = db.proof("profile", profile["profile_id"], str(uuid4()), "profile_approval", approval,
                     source, src["bytes_sha"], metadata=approval)
    status, seq = publish_profile(db, profile, expected, "MANUAL", proof)
    if status == "CONFLICT":
        return dict(status=status, sha256=sha, publication_no=number, current=previous)
    return dict(status=status, sha256=sha, publication_no=seq, previous=previous)


def knowledge_history(db: Facts, key_sha, conflicts, start_at, size):
    require(start_at >= 0 and size >= 0)
    profiles = db.profiles.find(key_sha=key_sha, columns=("profile_id", "profile_sha", "body_id"))
    visible = visible_versions(db, profiles)
    digests = {p["profile_sha"] for p in visible.values()}
    events = db.publications.find(key_sha=key_sha)
    seen, entries = set(), []
    for event in sorted(events, key=lambda v: v["publication_no"], reverse=True):
        pid = event["profile_id"]
        if pid not in visible or (event["decision"] != "CONFLICT" if conflicts else pid in seen):
            continue
        seen.add(pid)
        entries.append(event)
    items = []
    page = entries[start_at:start_at + min(size, 50)]
    db.prefetch(visible[event["profile_id"]]["body_id"] for event in page)
    for event in page:
        profile, previous = visible[event["profile_id"]], visible.get(event["previous_id"])
        expected = event["expected_sha"]
        items.append(dict(sha256=profile["profile_sha"], publication_no=event["publication_no"],
                          expected=expected if expected in digests else None,
                          previous=previous["profile_sha"] if previous else None, record=db.doc(profile["body_id"])))
    latest = profile_record(db, key_sha, None)
    return dict(total=len(entries), current=latest["sha256"], current_publication_no=latest["current_publication_no"],
                items=items)


def _visible_feedback(db, choices, events):
    """A hidden task or ancestor withdraws its advisory from future research."""
    approvals = db.evidence.find(project_id=db.project_id, kind="profile_approval", owner_kind="profile",
                        evidence_id={e["proof_id"] for e in events if e["mode"] == "MANUAL"},
                        columns=("evidence_id", "owner_id", "parent_id"))
    decisions = {a["parent_id"]: a["owner_id"] for a in approvals}
    items = db.items.find(kind="feedback", status="PUBLISHED", output_id=list(decisions),
                    columns=("research_id", "batch_id", "position_key", "output_id"))
    visible = {r["research_id"] for r in visible_runs(db, project_id=db.project_id, workflow="regular",
               research_id={i["research_id"] for i in items}, columns=("research_id",))}
    pools = {b["batch_id"]: b["pool_id"] for b in db.batches.find(research_id=visible, batch_id={i["batch_id"] for i in items}, columns=("batch_id", "pool_id"))}
    eligible = set()
    for item in items:
        pid = decisions[item["output_id"]]
        profile = choices.get(pid)
        if (profile and item["research_id"] in visible and item["position_key"] == profile["entity_id"]
                and pools.get(item["batch_id"]) == profile["source_id"]):
            eligible.add(pid)
    return [e for e in events if e["mode"] == "MANUAL" and e["profile_id"] in eligible]


def knowledge_scan(db: Facts, params, after_id, size):
    require(size >= 0)
    filters = {k: params.get(k) for k in (*_SCOPE, "kind", "dataset_id")}
    feedback = filters["kind"] in ("research_feedback", "data_feedback")
    if feedback:
        filters.update(status="HISTORICAL", contract="regular_feedback_v1")
    profiles = db.profiles.find(**filters, columns=("key_sha", "entity_id", "profile_id", "source_id", "profile_sha"))
    choices = {p["profile_id"]: p for p in profiles if after_id is None or p["key_sha"] > after_id}
    if not choices:
        return []
    # A research pool stores a selection. The comparison catalog is its complete parent.
    checksum = "source_sha" if feedback else "bytes_sha"
    sources = db.evidence.find(project_id=db.project_id, evidence_id={p["source_id"] for p in choices.values()},
                      columns=("evidence_id", checksum))
    sources = {e["evidence_id"]: e[checksum] for e in sources}
    events = db.publications.find(decision="PUBLISHED", profile_id=list(choices))
    if feedback:
        events = _visible_feedback(db, choices, events)
    latest = {}
    for event in sorted(events, key=lambda e: e["publication_no"]):
        profile = choices[event["profile_id"]]
        if profile["source_id"] in sources:
            latest[profile["key_sha"]] = profile
    page = [latest[key] for key in sorted(latest)[:min(size, 51)]]
    contents = {p["profile_id"]: p["content"] for p in db.profiles.find(profile_id=[p["profile_id"] for p in page], columns=("profile_id", "content"))}
    return [dict(key_sha=p["key_sha"], entity_id=p["entity_id"], profile_sha=p["profile_sha"],
                 content=contents[p["profile_id"]], catalog_sha=sources[p["source_id"]]) for p in page]


def profile_scope_matches(db: Facts, profile, source, workflow):
    if source["instrument_type"] == "EQUITY" and all(profile[k] == source[k] for k in _SCOPE):
        return True
    if (workflow != "super" or profile["kind"] != "native_research_feedback"
            or profile["content"]["feedback"]["workflow"] != "super"
            or source["kind"] != "native_inputs" or source["owner_kind"] != "batch"
            or source["region"] != profile["region"] or source["delay"] is not None
            or source["universe"] is not None or source["instrument_type"] not in (None, "EQUITY")):
        return False
    inputs = db.doc(source["evidence_id"])["inputs"]
    delay = (inputs.get("request") or {}).get("delay")
    evidence = inputs.get("evidence") or {}
    universe = (evidence.get("fixed_settings") or {}).get("universe")
    if (delay is not None and str(delay) != str(profile["delay"])) or universe not in (None, profile["universe"]):
        return False
    return any(opt.get("InstrumentType") == "EQUITY" and opt.get("Region") == profile["region"]
               and str(opt.get("Delay")) == str(profile["delay"]) and profile["universe"] in opt.get("Universe", [])
               for opt in evidence.get("supported_combinations", []))


def _latest_publications(db, index, **filters):
    latest = {}
    for event in db.publications.find(decision="PUBLISHED", **filters,
                         columns=("profile_id", "publication_no", "key_sha")):
        key = event[index]
        if key not in latest or latest[key]["publication_no"] < event["publication_no"]:
            latest[key] = event
    return latest


def consume_profiles(db: Records, run, batch, profiles, source):
    """Pin each authorized version to the original batch input in one transaction."""
    if not profiles:
        return []
    rid = run["research_id"]
    require(batch["research_id"] == rid and batch["status"] == "running" and source["project_id"] == db.project_id
            and source["evidence_id"] == (batch["pool_id"] or batch["inputs_id"])
            and visible_run(db, project_id=db.project_id, research_id=rid))
    fields = profiles[0]["kind"] == "field_semantics"
    if fields:
        require(source["kind"] == "fields")
        events = _latest_publications(db, "key_sha", key_sha={p["key_sha"] for p in profiles})
        sources = {s["evidence_id"] for s in db.evidence.find(columns=("evidence_id",),
                   evidence_id={p["source_id"] for p in profiles}, source_sha=source["source_sha"])}
        members = {m["member_key"]: m["definition_sha"] for m in db.members.find(evidence_id=source["evidence_id"], columns=("member_key", "definition_sha"))}
    else:
        events = _latest_publications(db, "profile_id", profile_id=[p["profile_id"] for p in profiles], mode="MANUAL")
    refs, relations = [], []
    for profile in profiles:
        pid = profile["profile_id"]
        require(run["request_region"] in (None, profile["region"])
                and profile_scope_matches(db, profile, source, run["workflow"])
                and profile["dataset_id"] in (None, source["dataset_id"]))
        if fields:
            event = events.get(profile["key_sha"])
            require(event and event["profile_id"] == pid and profile["kind"] == "field_semantics"
                    and profile["status"] == "PROPOSED" and profile["source_id"] in sources
                    and profile["entity_id"] in members and members[profile["entity_id"]] == profile["definition_sha"])
        else:
            event = events.get(pid)
            require(event and profile["kind"] == "native_research_feedback" and profile["status"] == "HISTORICAL"
                    and profile["content"]["review"]["decision"] == "ACCEPT_AS_ADVISORY"
                    and profile["content"]["qualification_authority"] is False)
        relations.append(dict(relation_id=str(uuid4()), profile_id=pid, relation="consumed_by",
                              research_id=rid, batch_id=batch["batch_id"], consumption_input_id=source["evidence_id"]))
        refs.append(dict(profile_id=pid, profile_sha=profile["profile_sha"], key_sha=profile["key_sha"],
                         publication_no=event["publication_no"]))
    db.relations.add_many(relations)
    return refs


def _field_key(row, name):
    return (row["region"], row["delay"], row["universe"], row["dataset_id"], row[name])


def _field_heads(db, fields):
    """Resolve the account publication head before comparing the pool or local visibility."""
    matching = {_field_key(f, "field_id") for f in fields if f["instrument_type"] == "EQUITY"}
    if not matching:
        return {}
    columns = ("key_sha", "profile_id", "source_id", "definition_sha", "status", *_SCOPE, "dataset_id", "entity_id")
    candidates = db.profiles.find(kind="field_semantics", columns=columns,
                         dataset_id={key[3] for key in matching})
    profiles = [p for p in candidates if _field_key(p, "entity_id") in matching]
    latest = _latest_publications(db, "key_sha", key_sha={p["key_sha"] for p in profiles})
    heads = [p for p in profiles if latest.get(p["key_sha"], {}).get("profile_id") == p["profile_id"]]
    sources = {e["evidence_id"]: e["source_sha"] for e in db.evidence.find(evidence_id={p["source_id"] for p in heads}, columns=("evidence_id", "source_sha"))}
    return {_field_key(p, "entity_id"): dict(p, source_sha=sources[p["source_id"]]) for p in heads}


def current_field_profiles(db: Facts, *, diagnostics=False, **filters):
    fields = db.field_catalog.find(**filters)
    heads = _field_heads(db, fields)
    observations = {}
    if diagnostics:
        for obs in db.diagnostics.find(status=("OBSERVED", "VERIFIED", "PARTIAL")):
            key = (obs["instrument_type"], _field_key(obs, "field_id"), obs["definition_sha"])
            prior = observations.get(key)
            if not prior or obs["observed_at"] > prior:
                observations[key] = obs["observed_at"]
    now = db.now()
    for field in fields:
        key = _field_key(field, "field_id")
        profile = heads.get(key, {}) if field["instrument_type"] == "EQUITY" else {}
        field.update(profile_id=profile.get("profile_id"), profile_definition_sha=profile.get("definition_sha"),
                     profile_source_sha=profile.get("source_sha"), profile_status=profile.get("status"),
                     diagnostic_observed_at=observations.get((field["instrument_type"], key, field["definition_sha"])))
        yield project_freshness(field, now)


def field_profile_sources(db: Facts, keys):
    """Select the account head first. A hidden head never authorizes a local older version."""
    if not keys:
        return {}
    latest = _latest_publications(db, "key_sha", key_sha=keys)
    versions = db.profiles.find(profile_id=[e["profile_id"] for e in latest.values()],
                       columns=("profile_id", "key_sha", "body_id"))
    visible = visible_versions(db, versions)
    db.prefetch(p["body_id"] for p in visible.values())
    return {p["key_sha"]: db.doc(p["body_id"])["evidence"] for p in visible.values()}

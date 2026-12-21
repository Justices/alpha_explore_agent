"""Case-owned mechanism history backed by original verified simulation receipts."""
from pathlib import Path

from alpha_research.knowledge.mechanisms import MEMORY_CONTRACT, experiment_outcome
from alpha_research.qualification.diagnostics import ResearchDiagnostics
from alpha_research.simulation.matching import SETTING_KEYS, extract_expression
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json, file_sha256 as _sha, read_json
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.errors import BatchRecoveryRequired, ResearchError
from alpha_research.workflows.regular.semantic_analysis import semantic_definition_inputs
from alpha_research.workflows.regular.mechanism_history import (
    HISTORY_LIMIT, load_history as _load_history, read_history_snapshot,
)

HISTORY_SCAN_LIMIT = 24


def _child_observations(context, field_plan, child_entry):
    child = Path(child_entry["batch_dir"])
    if (child.parent != context.batch_dir / "execution" or child.is_symlink()
            or not child.is_dir()):
        raise ResearchError("mechanism evidence child is outside the original batch")
    repo = BatchRepository(child)
    batch = repo.get()
    group = batch.context.execution_group
    groups = {item["group"]: item for item in field_plan["groups"]}
    entry = groups.get(group)
    if (entry is None or batch.context.scope != context.scope
            or batch.context.dataset_id != context.dataset_id
            or batch.context.field_plan_sha256 != entry["sha256"]):
        raise ResearchError("mechanism evidence group lineage changed")
    group_path = context.batch_dir / "execution_plans" / f"{group:04d}.json"
    if (group_path.is_symlink() or _sha(group_path) != entry["sha256"]
            or Path(batch.context.field_plan_ref) != group_path):
        raise ResearchError("mechanism evidence group fingerprint changed")
    group_record = read_json(group_path)
    prereg = read_json(child / "prereg.json")
    result_path = child / "results.json"
    if (result_path.is_symlink() or batch.results_sha256 != _sha(result_path)
            or not isinstance(prereg, dict) or not isinstance(group_record, dict)
            or prereg.get("variants") != group_record.get("variants")
            or prereg.get("simulation_settings") != field_plan["simulation_settings"]):
        raise ResearchError("mechanism evidence preregistration or result changed")
    result = read_json(result_path)
    receipt = repo.production_receipt()
    rows = receipt.rows
    if (not isinstance(result, dict) or result.get("alpha_ids") != child_entry.get("alpha_ids")
            or result["alpha_ids"] != [row["alpha_id"] for row in rows]
            or len(rows) != len(prereg["variants"])):
        raise ResearchError("mechanism evidence readback identity changed")
    settings = field_plan["simulation_settings"]
    diagnostics = ResearchDiagnostics()
    observations = []
    for variant, receipt_row in zip(prereg["variants"], rows):
        alpha_id = receipt_row["alpha_id"]
        expression = variant["expression"]
        recorded = receipt_row.get("details")
        observation = (result.get("readback") or {}).get(alpha_id)
        details = observation.get("details") if isinstance(observation, dict) else None
        if (not isinstance(recorded, dict) or not isinstance(details, dict)
                or receipt_row.get("success") is False
                or recorded.get("id", alpha_id) != alpha_id or details.get("id") != alpha_id
                or extract_expression(details) != expression):
            continue
        # The locked original receipt may carry expression identity at row
        # level, with only summary metrics in details. Do not require the
        # receipt to duplicate the separately verified full Alpha readback.
        receipt_expressions = [value for value in (
            receipt_row.get("expression"), extract_expression(recorded)
        ) if value is not None]
        if not receipt_expressions or any(value != expression for value in receipt_expressions):
            continue
        original_settings = recorded.get("settings")
        if original_settings is not None and (
                not isinstance(original_settings, dict)
                or any(original_settings[name] != value
                       for key, value in settings.items()
                       for name in {key, SETTING_KEYS.get(key, key)} if name in original_settings)):
            continue
        observed_settings = details.get("settings")
        if not isinstance(observed_settings, dict):
            continue
        # Require actual readback of all explicit effective settings. Omitted
        # optional settings are not guessed.
        if any(not any(name in observed_settings for name in (key, SETTING_KEYS.get(key, key)))
               or any(observed_settings[name] != value
                      for name in {key, SETTING_KEYS.get(key, key)} if name in observed_settings)
               for key, value in settings.items()):
            continue
        evidence = variant.get("research", {}).get("relationship_evidence", {})
        key = evidence.get("mechanism_key")
        if not isinstance(key, str) or len(key) != 64:
            continue
        gate = (result.get("gate") or {}).get(alpha_id)
        observations.append({
            "mechanism_key": key, "hypothesis_id": evidence["hypothesis_id"],
            "stage": evidence["stage"], "expression": expression, "alpha_id": alpha_id,
            "metrics": diagnostics.metrics(details),
            "annual": diagnostics.annual(observation.get("yearly_stats")),
            "gate_status": gate.get("status") if isinstance(gate, dict) else None,
            "gate_failures": [value for value in (gate.get("failures") or []) if isinstance(value, str)]
                if isinstance(gate, dict) else [],
            "attribution_status": result.get("attribution_status"),
            "source_ref": str(result_path), "results_sha256": batch.results_sha256,
            "receipt_ref": str(receipt.receipt_ref), "receipt_sha256": _sha(receipt.receipt_ref),
        })
    return observations


def _experiments(hypothesis, variants, measured):
    """Evaluate alternatives separately, including a proposed but unread signal."""
    if hypothesis["design"] == "standalone":
        for_variant = [v for v in variants if v["comparison"]["relationship_id"] == hypothesis["id"]]
        if len(for_variant) > 1:
            for variant in for_variant:
                expression = variant["expression"]
                yield expression, [row for row in measured if row["expression"] == expression]
            return
    # Preserve the original identity and joint outcome of comparisons and
    # single-signal observations, including historical publications.
    yield None, measured


def build_memory(context, field_plan, structure, completed):
    source_sha = fingerprint_json(semantic_definition_inputs(context))
    observations, missing = [], []
    for child in completed:
        try:
            observations.extend(_child_observations(context, field_plan, child))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ResearchError):
            missing.append(child.get("batch_dir") if isinstance(child, dict) else None)
    records = []
    for hypothesis in structure["relationships"]:
        key = hypothesis["mechanism_key"]
        measured = [row for row in observations if row["mechanism_key"] == key
                    and row["hypothesis_id"] == hypothesis["id"]]
        identity = [context.research_id, context.batch_dir.name, key, hypothesis["id"]]
        for expression, observed in _experiments(hypothesis, field_plan.get("variants", []), measured):
            outcome = experiment_outcome(hypothesis, observed)
            records.append({"mechanism_key": key, "hypothesis_id": hypothesis["id"],
                            "field_ids": hypothesis["field_ids"], "mechanism": hypothesis["mechanism"],
                            "prediction_horizon": hypothesis["prediction_horizon"],
                            "expected_sign": hypothesis["expected_sign"],
                            "failure_criterion": hypothesis["failure_criterion"],
                            "evaluation_rule": hypothesis["evaluation_rule"],
                            **({"expression": expression} if expression else {}),
                            "experiment_id": fingerprint_json(identity + ([expression] if expression else [])),
                            "observations": observed, **outcome,
                            "conclusion_scope": "preregistered_experiment_only",
                            "general_effectiveness_proven": False, "out_of_sample": "unverified"})
    return {"contract": MEMORY_CONTRACT, "source_sha256": source_sha,
            "dataset_id": context.dataset_id, "scope": context.scope,
            "research_id": context.research_id, "experiments": records,
            "unverified_child_refs": missing}


def incremental_feedback(context, field_plan, structure, completed):
    """Bounded experiment feedback from verified child evidence, not a new gate."""
    if not completed or structure.get("mechanism_memory_contract") != MEMORY_CONTRACT:
        return []
    record = build_memory(context, field_plan, structure, completed)
    return project_incremental_experiments(record)


def project_incremental_experiments(record):
    rows = []
    for experiment in record["experiments"]:
        if not experiment["observations"]:
            continue
        rows.append({
            **{key: experiment[key] for key in (
                "mechanism_key", "hypothesis_id", "experiment_id", "field_ids",
                "evaluation_rule", "status", "reason", "measurements",
                "conclusion_scope", "general_effectiveness_proven", "out_of_sample",
            )},
            "source_sha256": record["source_sha256"],
            "observations": [
                {key: item[key] for key in (
                    "expression", "alpha_id", "stage", "metrics", "gate_status",
                    "gate_failures", "source_ref", "results_sha256", "receipt_sha256",
                )}
                for item in experiment["observations"]
            ],
        })
    return rows[-6:]


def record_memory(context, field_plan, structure, completed):
    record = build_memory(context, field_plan, structure, completed)
    path = context.batch_dir / "mechanism_memory.json"
    if path.is_symlink():
        raise BatchRecoveryRequired("mechanism memory path is symlinked")
    atomic_write_json(path, record)
    return {"ref": path.name, "sha256": fingerprint_json(record),
            "experiment_count": len(record["experiments"])}


_DYNAMIC_FIELD_KEYS = frozenset(("coverage", "dateCoverage", "userCount", "alphaCount", "valueScore"))


def _compatible_field_definitions(current, prior, field_ids):
    """Compare only stable, captured source definitions for the experiment's fields.

    A changed sample pool or refreshed screening statistics must not erase
    a historical observation. Missing or changed semantic metadata is not
    silently treated as equivalent. This is advisory compatibility, not proof
    that distributions or the data vintage are unchanged.
    """
    if (current["dataset_id"] != prior["dataset_id"]
            or current["scope"] != prior["scope"]
            or current["dataset_description"] != prior["dataset_description"]):
        return False
    def definitions(source):
        return {row["id"]: {key: value for key, value in row.items() if key not in _DYNAMIC_FIELD_KEYS}
                for row in source["fields"]}
    left, right = definitions(current), definitions(prior)
    return bool(field_ids) and all(
        field in left and field in right and left[field] == right[field]
        for field in field_ids)


def _verified_source(directory, context=None):
    from alpha_research.workflows.regular.structure_research import inspect_structure_plan
    path = directory / "mechanism_memory.json"
    if path.is_symlink():
        raise ResearchError("symlinked mechanism memory")
    stored = read_json(path)
    if not isinstance(stored, dict) or stored.get("contract") != MEMORY_CONTRACT:
        raise ResearchError("missing mechanism memory")
    batch = BatchRepository(directory).get()
    prior = batch.context
    if context is not None and (
            prior.scope != context.scope or prior.dataset_id != context.dataset_id
            or prior.research_type != context.research_type
            or (context.memory_account_namespace is not None
                and prior.memory_account_namespace != context.memory_account_namespace)):
        raise ResearchError("incompatible historical research identity")
    prior_inputs = semantic_definition_inputs(prior)
    prior_sha = fingerprint_json(prior_inputs)
    if stored.get("source_sha256") != prior_sha or stored.get("research_id") != prior.research_id:
        raise ResearchError("mechanism memory source changed")
    plan_path, result_path = directory / "field_research_plan.json", directory / "results.json"
    if (plan_path.is_symlink() or result_path.is_symlink()
            or batch.field_plan_sha256 != _sha(plan_path)
            or batch.results_sha256 != _sha(result_path)):
        raise ResearchError("historical plan or result changed")
    field_plan, result = read_json(plan_path), read_json(result_path)
    structure = inspect_structure_plan(prior, field_plan)
    if structure.get("mechanism_memory_contract") != MEMORY_CONTRACT:
        raise ResearchError("missing historical mechanism contract")
    record = build_memory(prior, field_plan, structure, result["child_batches"])
    return batch, prior_inputs, prior_sha, record, result


def publish_history(batch):
    from alpha_research.workflows.regular.mechanism_sharing import publish_reference
    verified, _, _, record, result = _verified_source(batch.context.batch_dir)
    if verified != batch:
        return False
    return publish_reference(batch, record, result)


def _history(context, source_sha):
    from alpha_research.workflows.regular.mechanism_sharing import published_sources, publication_valid
    current_inputs = semantic_definition_inputs(context)
    candidates = [(path, None, None) for path in context.batch_dir.parent.iterdir()]
    candidates.extend(published_sources(context))
    candidates.sort(key=lambda item: item[0].name, reverse=True)
    rows, visited, seen_experiments = [], 0, set()
    for directory, publication, owner in candidates:
        if directory == context.batch_dir or directory.is_symlink() or not directory.is_dir():
            continue
        path = directory / "mechanism_memory.json"
        if not path.is_file() or path.is_symlink():
            continue
        visited += 1
        if visited > HISTORY_SCAN_LIMIT:
            break
        try:
            prior_batch, prior_inputs, prior_sha, record, result = _verified_source(directory, context)
            if publication is not None and not publication_valid(owner, prior_batch, record, result, publication):
                continue
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ResearchError):
            continue
        for row in record["experiments"]:
            if (not row["observations"] or row["experiment_id"] in seen_experiments
                    or not _compatible_field_definitions(current_inputs, prior_inputs, row["field_ids"])):
                continue
            seen_experiments.add(row["experiment_id"])
            rows.append({key: row[key] for key in (
                "mechanism_key", "hypothesis_id", "experiment_id", "field_ids", "mechanism",
                "prediction_horizon", "expected_sign", "evaluation_rule", "status", "reason",
                "measurements", "conclusion_scope", "general_effectiveness_proven", "out_of_sample"
            )} | {"evidence_ref": str(path),
                "historical_source_sha256": prior_sha,
                **({"source_task_id": owner.task_id, "source_origin": "published_same_account"}
                   if publication is not None else {}),
                "source_match": "exact_snapshot" if source_sha == prior_sha else "compatible_field_definitions",
                "source_match_limitations": ["data_vintage_and_distribution_not_proven_equal"],
                "observations": [
                {key: observation[key] for key in (
                    "expression", "alpha_id", "stage", "metrics", "gate_status", "gate_failures",
                    "attribution_status", "source_ref", "receipt_sha256")}
                for observation in row["observations"]]})
            if len(rows) >= HISTORY_LIMIT:
                return rows
    return rows


def prepare_history(context):
    path = context.batch_dir / "mechanism_history_snapshot.json"
    source_sha = fingerprint_json(semantic_definition_inputs(context))
    if path.is_symlink():
        raise BatchRecoveryRequired("mechanism history path is symlinked")
    if path.exists():
        record = read_history_snapshot(context)
    else:
        record = {"contract": MEMORY_CONTRACT, "source_sha256": source_sha,
                  "research_id": context.research_id, "observations": _history(context, source_sha)}
        atomic_write_json(path, record)
    return record["observations"], fingerprint_json(record)


def load_history(context, expected_sha):
    return _load_history(context, expected_sha)

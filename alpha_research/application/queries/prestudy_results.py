"""Read sealed, task-owned field diagnostics without opening the platform."""
from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search, matches_query
from alpha_research.domain.field_diagnostics import diagnostic_progress
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.trusted_evidence import read_trusted_json
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.field_prestudy import inspect_result, published_plan
from alpha_research.workflows.regular.probe_groups import probe_groups, probe_intent_states
from alpha_research.workflows.regular.field_diagnostics import project_field_diagnostics


def count_prestudy_groups(binding, counts, plans):
    """Project the durable plan, including the tail outside the in-memory queue."""
    for path in plans:
        batch = path.parent
        try:
            if not FS.is_symlink_free(path):
                raise ValueError("untrusted diagnostic plan")
            raw = read_trusted_json(batch / "batch_context.json", label="field prestudy context")
            if not isinstance(raw, dict) or raw.get("field_prestudy") is None:
                continue
            if binding.layout == "shared" and raw.get("research_id") != binding.research_id:
                continue
            context = BatchRepository(batch).load_context()
            plan, _ = published_plan(context)
            groups = probe_groups(plan["probes"])
            counts["published_groups"] += len(groups)
            counts["published_expressions"] += len(plan["probes"])
            try:
                states = probe_intent_states(context, groups)
            except (OSError, ValueError, KeyError, RuntimeError, TypeError, AttributeError):
                # A broken prefix cannot be presented as safe, waiting work.
                counts["unresolved"] += max(1, len(groups))
                continue
            for group in groups:
                bucket = {
                    None: "waiting", "PREPARED": "waiting", "STOPPED_BEFORE_SUBMISSION": "waiting",
                    "POSTING": "submitted", "RESPONSE_RECEIVED": "submitted", "READ_BACK": "read_back",
                }.get(states.get(group.name), "unresolved")
                counts[bucket] += 1
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError):
            counts["unresolved"] += 1


def prestudy_page(tasks, *, task_id, page=1, page_size=20, q="", direction="desc"):
    validate_page(page, page_size)
    needle = validate_search(q, direction)
    row = tasks.load(task_id)
    if row.get("workflow") != "regular" or (row.get("args") or [])[:1] != ["prestudy-fields"]:
        raise ValueError("任务不是独立字段预研")
    binding = tasks.binding(task_id)
    rows, unreadable = [], 0
    runs = binding.root / "runs"
    if not FS.is_symlink_free(runs):
        return {**page_rows([], page=page, page_size=page_size), "task_id": task_id,
                "source": "LOCAL_PRESTUDY_EVIDENCE", "unreadable_count": 1}
    for path in FS.rglob(runs, "batch_context.json"):
        batch = path.parent
        identity = fingerprint_json({"task_id": task_id, "batch": str(batch)})
        base = {"id": identity, "task_id": task_id, "batch_id": batch.name,
                "field_id": None, "dataset_id": None, "scope": None, "diagnostics": {}}
        try:
            if not binding.owns(batch):
                continue
            raw = read_trusted_json(path, label="field prestudy context")
            if not isinstance(raw, dict):
                raise ValueError("invalid batch context")
            if raw.get("field_prestudy") is None:
                continue
            context = BatchRepository(batch).load_context()
            base.update(dataset_id=context.dataset_id, scope=context.scope)
            completion = batch / "field_prestudy_result.json"
            if not FS.path(completion).exists() and not FS.path(completion).is_symlink():
                rows.append({**base, "status": "PENDING_EVIDENCE"})
                continue
            result = inspect_result(context)
            profiles = project_field_diagnostics(context).get("field_diagnostics", [])
            if not isinstance(profiles, list) or not profiles:
                raise ValueError("field diagnostic profiles unavailable")
            # The task scope may contain production settings. Show the verified
            # probe settings independently, just as the profile reader does.
            probe_scope = platform_settings(context.scope, probe=True)
            definitions = {field["id"]: field for field in context.fields}
            projected = []
            for profile in profiles:
                field_id = profile["field_id"]
                if not isinstance(field_id, str) or not field_id or not isinstance(profile.get("diagnostics"), dict):
                    raise ValueError("invalid field profile")
                projected.append({**base, "id": fingerprint_json({"batch": identity, "field": field_id}),
                                  "field_id": field_id, "status": result["status"],
                                  "type": profile.get("storage_type"),
                                  "description": definitions[field_id].get("description"),
                                  "publication_lag": profile.get("publication_lag"),
                                  "diagnostic_progress": diagnostic_progress(
                                      context.memory_account_namespace, context.scope, context.dataset_id,
                                      definitions[field_id], profile["diagnostics"]),
                                  "profile_scope": probe_scope,
                                  "diagnostics": profile["diagnostics"],
                                  "profile_sha256": result["profile_sha256"],
                                  "batch_new_probes": result["new_probes"],
                                  "batch_reused_probes": result["reused_probes"],
                                  "batch_skipped": result["skipped"]})
            if len({item["field_id"] for item in projected}) != len(projected):
                raise ValueError("duplicate field profiles")
            rows.extend(projected)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            unreadable += 1
            rows.append({**base, "status": "UNVERIFIED"})
    # Count the entire frozen task before applying the user's search and pagination.
    progress = [row["diagnostic_progress"] for row in rows if "diagnostic_progress" in row]
    summary = {"complete": sum(p["status"] == "COMPLETE" for p in progress),
               "fields": len(progress), "unverified_batches": len(rows) - len(progress)}
    rows = [row for row in rows if matches_query(row, needle,
                                                ("field_id", "dataset_id", "batch_id", "status", "scope"))]
    rows.sort(key=lambda row: (row["batch_id"], row["field_id"] or "", row["id"]),
              reverse=direction == "desc")
    return {**page_rows(rows, page=page, page_size=page_size), "task_id": task_id,
            "source": "LOCAL_PRESTUDY_EVIDENCE", "unreadable_count": unreadable,
            "diagnostic_summary": summary}

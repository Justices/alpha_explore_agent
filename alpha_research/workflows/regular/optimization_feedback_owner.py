"""Prove the ownership of a Regular Campaign's independent optimization branch.

The Dataset review is mutable; only its frozen selection identity is projected.
Do not grant ownership by task workflow or by a matching filename alone.
"""
from pathlib import Path
import re

from alpha_research.simulation.settled_evidence import settled_platform_evidence
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import file_sha256
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.campaign.contracts import _key


def _owned(owner, path):
    path = Path(path)
    if (not path.is_absolute() or not path.is_relative_to(owner.root)
            or path.resolve() != path or not owner.owns(path)
            or any(p.is_symlink() for p in (path, *path.parents))):
        raise ValueError("campaign optimization source path is not owned")
    return path


def campaign_optimization_owner(owner, intent_path, *, run_id, dataset_id, source_alpha_id,
                                settings, account_namespace, source_expression):
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("invalid campaign optimization run identity")
    root = owner.root / "state/research_v1_1"
    expected = root / "optimization" / (run_id + "_simulation_intent.json")
    if _owned(owner, intent_path) != expected or not isinstance(dataset_id, str) or not dataset_id:
        raise ValueError("campaign optimization intent identity mismatch")
    review_root = _owned(owner, root / "campaign_runs/dataset_reviews")
    # Each Dataset has a deterministic directory inside its Campaign.
    # Limit actual review reads, and fail closed rather than claim uniqueness
    # after a partial scan. No catalog or platform call is made.
    candidates = sorted(review_root.glob("*/" + _key({"dataset_id": dataset_id}) + "/review.json"))
    if len(candidates) > 256:
        raise ValueError("campaign optimization ownership scan limit")
    matches = []
    for path in candidates:
        review = read_strict_object(_owned(owner, path), "dataset optimization review")
        if review.get("optimization_run_id") == run_id:
            matches.append((path, review))
    if len(matches) != 1:
        raise ValueError("campaign optimization requires one recorded Dataset selection")
    review_path, review = matches[0]
    campaign_id = review_path.parent.parent.name
    if not re.fullmatch(r"[0-9a-f]{32}", campaign_id):
        raise ValueError("invalid campaign owner identity")
    source = review["source"]
    if (review.get("schema_version") != 1 or review.get("dataset_id") != dataset_id
            or review.get("status") not in {"optimization_pending", "complete"}
            or review.get("optimization_intent_ref") != str(expected)
            or source.get("alpha_id") != source_alpha_id or source.get("dataset_id") != dataset_id
            or not isinstance(source.get("settings"), dict)
            or any(settings.get(k) != v for k, v in source["settings"].items())
            or review.get("attribution", {}).get("selection") != source_alpha_id):
        raise ValueError("campaign optimization selection differs from branch")
    source_batch = _owned(owner, source["batch_ref"])
    parent = source_batch.parent.parent if source_batch.parent.name == "execution" else source_batch
    if not parent.is_relative_to(owner.root / "runs") or str(parent) not in review.get("receipt_refs", []):
        raise ValueError("campaign optimization source not in reviewed receipts")
    campaign_path = _owned(owner, root / "campaign_runs" / (campaign_id + ".json"))
    campaign = read_strict_object(campaign_path, "campaign optimization owner")
    matches = [row for row in campaign.get("completed", []) if row.get("batch_dir") == str(parent)
               and row.get("dataset_id") == dataset_id and source_alpha_id in row.get("alpha_ids", [])]
    if (campaign.get("campaign_id") != campaign_id or campaign.get("deleted_at") or len(matches) != 1
            or campaign.get("request", {}).get("objective") != review.get("objective")):
        raise ValueError("campaign optimization source is not a completed campaign receipt")
    repository = BatchRepository(source_batch)
    context = repository.load_context()
    if context.dataset_id != dataset_id or context.memory_account_namespace != account_namespace:
        raise ValueError("campaign optimization source account or Dataset mismatch")
    receipt = repository.production_receipt()
    observed = [row for row in receipt.rows if row.get("alpha_id") == source_alpha_id]
    if len(observed) != 1 or observed[0].get("expression") != source_expression:
        raise ValueError("campaign optimization source definition differs")
    platform = settled_platform_evidence(owner.root, task_id=owner.task_id,
        account_namespace=account_namespace, binding=context.platform_binding,
        batch_id=source_batch.name, label="production", rows=receipt.rows)
    if platform["request"].get("settings") != source["settings"] or platform["request"].get("dataset_id") != dataset_id:
        raise ValueError("campaign optimization source settings differ")
    selection = {"campaign_id": campaign_id, "dataset_id": dataset_id, "run_id": run_id,
                 "source_alpha_id": source_alpha_id, "source_batch_ref": str(source_batch),
                 "settings": settings, "objective": review["objective"]}
    return {**selection, "selection_sha256": fingerprint_json(selection),
            "review_ref": str(review_path), "campaign_ref": str(campaign_path),
            "source_receipt": {"ref": str(receipt.receipt_ref), "sha256": file_sha256(receipt.receipt_ref)},
            "source_platform": platform["source_refs"]}

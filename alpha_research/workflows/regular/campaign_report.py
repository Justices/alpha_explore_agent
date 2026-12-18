"""Summaries of completed Campaign evidence for review and later research."""

from collections import Counter
from pathlib import Path

from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.campaign.funnel_report import (
    attempt_result, campaign_attempts, compact_funnel, generation_outcome, scope_funnel, recent_anchors,
)


def write_campaign_summary(state, path):
    completed = {row["item_index"]: row for row in state["completed"]}
    failures = {row["item_index"]: row for row in state.get("failures", [])}
    pending = {entry["item_index"]: entry for key in ("running_batches", "pending_batches")
               for entry in state.get(key, [])}
    rows = []
    for index, item in enumerate(state["items"]):
        receipt = pending.get(index) or completed.get(index) or failures.get(index)
        if receipt is None:
            continue
        row = {**item, "status": "completed" if index in completed and index not in pending else "unresolved"}
        batch_dir = receipt.get("batch_dir") or receipt.get("batch_ref")
        result = read_json(Path(batch_dir) / "results.json", default={}) if batch_dir else {}
        children = result.get("child_batches") or ([{"batch_dir": batch_dir}] if result else [])
        gates, checks, measured, attribution = Counter(), Counter(), [], []
        for child in children:
            child_result = read_json(Path(child["batch_dir"]) / "results.json", default={})
            prereg = read_json(Path(child["batch_dir"]) / "prereg.json", default={})
            expressions = {alpha_id: variant.get("expression") for alpha_id, variant in
                           zip(child_result.get("alpha_ids", []), prereg.get("variants", []))}
            for alpha_id, gate in child_result.get("gate", {}).items():
                gates[gate["status"]] += 1
                checks.update(gate.get("failures", []))
                metrics = child_result.get("readback", {}).get(alpha_id, {}).get("details", {}).get("is") or {}
                if type(metrics.get("sharpe")) in (int, float):
                    measured.append({"alpha_id": alpha_id, "expression": expressions.get(alpha_id),
                                     "sharpe": metrics["sharpe"],
                                     "fitness": metrics.get("fitness"), "gate": gate["status"]})
            analysis = child_result.get("attribution")
            if isinstance(analysis, dict) and analysis.get("summary"):
                attribution.append(analysis["summary"])
        row.update(alpha_count=len(receipt.get("alpha_ids", [])), gate_counts=dict(gates),
                   common_failures=dict(checks.most_common(5)),
                   best_sharpe=max(measured, key=lambda entry: entry["sharpe"], default=None),
                   attribution=attribution, attribution_status=result.get("attribution_status"),
                   field_failures=result.get("field_failures", []),
                   execution_failures=result.get("execution_failures", []))
        funnel = scope_funnel(result, item)
        if funnel is not None:
            row["research_funnel"] = funnel
            row["generation_outcome"] = generation_outcome(result, funnel)
        if receipt.get("reason"):
            row["reason"] = receipt["reason"]
        if item["dataset_id"] in state.get("dataset_blocks", {}):
            row.update(status="unresolved", reason=state["dataset_blocks"][item["dataset_id"]])
        rows.append(row)
    report = {"campaign_id": state["campaign_id"], "objective": state["request"]["objective"],
              "status": state["status"], "updated_at": state["updated_at"],
              "dataset_reviews": state.get("dataset_reviews", {}),
              "total_combinations": len(state["items"]), "combinations": rows,
              "alpha_count": sum(row["alpha_count"] for row in rows)}
    # Keep the legacy one-row-per-combination view for existing consumers;
    # never use it to count repeated attempts.
    attempts, funnel_totals = campaign_attempts(state)
    report.update(research_attempts=attempts, research_funnel_totals=funnel_totals)
    atomic_write_json(path, report)
    return report


def current_campaign_findings(state, item, limit=3):
    """Summarize recent completed rounds from this Campaign and exact scope."""
    if type(limit) is not int or limit < 1:
        raise ValueError("current Campaign feedback limit must be positive")
    from alpha_research.workflows.regular.structure_comparison import comparison_feedback
    keys = ("dataset_id", "region", "delay", "universe")
    target = tuple(item.get(key) for key in keys)
    rows = []
    items = state.get("items", [])
    receipts = list(state.get("completed", [])) + [
        {**row, "partial_readback": True} for row in state.get("pending_batches", [])
    ] + [
        {**row, "generation_failure": True} for row in state.get("failures", [])
    ]
    receipts.sort(key=lambda row: row.get("completed_at") or row.get("recorded_at") or "", reverse=True)
    for receipt in receipts:
        index = receipt.get("item_index")
        if type(index) is not int or not 0 <= index < len(items):
            continue
        saved_item = items[index]
        if tuple(saved_item.get(key) for key in keys) != target:
            continue
        batch_ref = receipt.get("batch_dir") or receipt.get("batch_ref")
        if not isinstance(batch_ref, str) or not batch_ref:
            continue
        batch = Path(batch_ref)
        result = attempt_result(batch_ref)
        funnel = scope_funnel(result, saved_item)
        outcome = generation_outcome(result, funnel)
        if receipt.get("generation_failure"):
            # Only scope-matched generation outcomes inform a new hypothesis.
            # A transport or budget failure cannot become economic evidence.
            if outcome not in {"generation_rejected", "no_selected_hypothesis"}:
                continue
            rows.append({
                "campaign_id": state.get("campaign_id"), "iteration": receipt.get("recorded_at"),
                "status": outcome, "objective": state.get("request", {}).get("objective"),
                "dataset_id": saved_item.get("dataset_id"),
                "research_funnel": funnel, "economic_effectiveness_proven": False,
                "evidence_ref": batch_ref,
            })
            if len(rows) >= limit:
                break
            continue
        gate_counts, failures, measured = Counter(), Counter(), []
        child_results = []
        for child in result.get("child_batches", []):
            child_path = Path(child["batch_dir"]).resolve()
            if not child_path.is_relative_to(batch.resolve()):
                raise ValueError("Campaign feedback child is outside its batch")
            child_results.append(read_json(child_path / "results.json", default={}))
        seen = set()
        for source in child_results or [result]:
            for alpha_id, verdict in (source.get("gate") or {}).items():
                if not isinstance(verdict, dict) or alpha_id in seen:
                    continue
                readback = (source.get("readback") or {}).get(alpha_id)
                if not isinstance(readback, dict):
                    continue
                seen.add(alpha_id)
                gate_counts[verdict.get("status", "UNKNOWN")] += 1
                failures.update(value for value in verdict.get("failures", []) if isinstance(value, str))
                metrics = readback.get("details", {}).get("is") or {}
                sharpe = metrics.get("sharpe")
                if type(sharpe) in (int, float):
                    measured.append({"sharpe": sharpe, "fitness": metrics.get("fitness")})
        if receipt.get("partial_readback") and not seen:
            continue
        attribution = result.get("attribution")
        summary = attribution.get("summary") if isinstance(attribution, dict) else None
        rows.append({
            "campaign_id": state.get("campaign_id"),
            "iteration": receipt.get("completed_at") or receipt.get("recorded_at"),
            "status": "partial_readback" if receipt.get("partial_readback") else "completed",
            "pending_group_count": len(result.get("pending_groups", [])),
            "objective": state.get("request", {}).get("objective"),
            "dataset_id": saved_item.get("dataset_id"),
            "alpha_count": len(seen) or len(receipt.get("alpha_ids", [])),
            "gate_counts": dict(gate_counts),
            "common_failures": dict(failures.most_common(5)),
            "best_metrics": max(measured, key=lambda row: row["sharpe"], default=None),
            **({"research_funnel": funnel, "generation_outcome": outcome} if funnel is not None else {}),
            **({"structure_comparisons": comparison_feedback(result["structure_comparisons"]),
                "structure_unresolved": result.get("structure_unresolved", [])}
               if "structure_comparisons" in result else {}),
            **recent_anchors(result, funnel),
            "attribution_status": result.get("attribution_status"),
            "attribution": summary[:350] if isinstance(summary, str) else None,
            "evidence_ref": batch_ref,
        })
        if len(rows) >= limit:
            break
    rows.sort(key=lambda row: row.get("iteration") or "", reverse=True)
    return rows[:limit]


def prior_campaign_findings(directory, current_id, items):
    scope_keys = ("dataset_id", "region", "delay", "universe")
    history = {tuple(item[key] for key in scope_keys): [] for item in items}
    reports = (read_json(path, default={}) for path in directory.glob("*_summary.json")
               if path.name != f"{current_id}_summary.json")
    for report in sorted((row for row in reports if isinstance(row, dict)),
                         key=lambda row: row.get("updated_at", ""), reverse=True):
        for row in report.get("combinations", []):
            matches = history.get(tuple(row.get(key) for key in scope_keys))
            if matches is None or len(matches) >= 3:
                continue
            dataset_summary = (report.get("dataset_reviews", {}).get(row["dataset_id"], {})
                               .get("attribution") or {}).get("summary")
            attribution = ([dataset_summary] if dataset_summary else []) + row["attribution"]
            funnel = compact_funnel(row.get("research_funnel"))
            matches.append({
                **({"research_funnel": funnel, "generation_outcome": row.get("generation_outcome")}
                   if funnel is not None else {}),
                "campaign_id": report["campaign_id"], "objective": report["objective"],
                "status": row["status"], "alpha_count": row["alpha_count"],
                "gate_counts": row["gate_counts"], "common_failures": row["common_failures"],
                "best_sharpe": row["best_sharpe"], "attribution_status": row["attribution_status"],
                "attribution": [text[:350] for text in attribution[:2]],
            })
    return history

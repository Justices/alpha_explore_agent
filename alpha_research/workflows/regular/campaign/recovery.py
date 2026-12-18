from alpha_research.workflows.regular.batch_evidence import BatchEvidenceInspector

"""Campaign active-batch reconciliation and failure recording."""
import json
from datetime import datetime
from pathlib import Path
from alpha_research.state.store import (
    read_json,
)
from alpha_research.progress import write_progress
from alpha_research.state.trusted_evidence import read_trusted_json
from alpha_research.workflows.regular.campaign.contracts import _now


class CampaignRecoveryService:
    def __init__(self, *, runs_root, batches):
        self.runs_root = Path(runs_root).resolve()
        self.batches = batches

    def owns_active_batch(self, state, batch):
        """Prove the failing batch belongs to this reservation before allowing siblings."""
        try:
            item = state["items"][state["active_item"]]
            directory = (self.runs_root / item["region"] / f"D{item['delay']}"
                         / item["universe"] / item["dataset_id"])
            path = Path(batch)
            if path.parent != directory or path.resolve().parent != directory:
                return False
            context = read_trusted_json(path / "batch_context.json", label="Campaign batch context")
            return (context["research_id"] == "regular:campaign:" + state["campaign_id"]
                    and context["objective"] == state["request"]["objective"]
                    and context["dataset_id"] == item["dataset_id"]
                    and all(context["scope"][k] == item[k] for k in ("region", "delay", "universe"))
                    and datetime.fromisoformat(context["started_at"]) >= datetime.fromisoformat(state["active_started_at"]))
        except (ValueError, TypeError, OSError, KeyError):
            return False

    def reconcile_running(self, campaign, blocked):
        """Recover interrupted workers before admitting any new Campaign work."""
        state = campaign.record
        # An interrupted foreground transition keeps its own reservation.
        active = {key: state.pop(key) for key in
                  ("active_item", "active_attempt", "active_batch_ref", "active_started_at")
                  if key in state}
        state["active_item"] = None
        # Preserve the cursor of other attempts even when no worker started.
        for running in list(state.get("running_batches", [])):
            entry = campaign.take_running(running["attempt"])
            dataset = campaign.items[entry["item_index"]]["dataset_id"]
            batch = self.reconcile(state, preserve_model_call=dataset in blocked)
            if batch is not None:
                campaign.defer(batch_dir=batch, reason="并行批次待按原回执恢复",
                               recovery_code="DATASET_RECOVERY_REQUIRED")
        state.update(active)

    def reconcile(self, state, recovery_batch=None, *, preserve_model_call=False):
        bound = state.get("active_batch_ref")
        if bound is not None:
            original = Path(bound).resolve()
            if recovery_batch is not None and recovery_batch.resolve() != original:
                raise ValueError("recovery batch differs from the reserved Campaign batch")
            recovery_batch = original
        index = state["active_item"]
        item = state["items"][index]
        directory = (
            Path(self.runs_root)
            / item["region"]
            / f"D{item['delay']}"
            / item["universe"]
            / item["dataset_id"]
        )
        if recovery_batch is not None and recovery_batch.parent != directory.resolve():
            raise ValueError(
                "bound recovery batch is outside the active Campaign scope"
            )
        context_paths = (
            directory.glob("*/batch_context.json")
            if recovery_batch is None
            else [recovery_batch / "batch_context.json"]
        )
        matches = []
        research_id = f"regular:campaign:{state['campaign_id']}"
        for context_path in context_paths:
            try:
                context = json.loads(context_path.read_text(encoding="utf-8"))
                started = datetime.fromisoformat(context.get("started_at", ""))
                active = datetime.fromisoformat(state["active_started_at"])
                if (
                    context.get("objective") == state["request"]["objective"]
                    and started >= active
                    and context.get("research_id") in (None, research_id)
                ):
                    matches.append((context_path.parent, context))
            except (OSError, ValueError):
                raise ValueError("interrupted Campaign context is unreadable")
        if len(matches) > 1:
            raise ValueError(
                "multiple possible interrupted batches; manual reconciliation required"
            )
        if matches and matches[0][1].get("research_id") == research_id:
            saved_batch = matches[0][0]
            if preserve_model_call:
                # Never retire the source of an unsettled request as an empty draft.
                if not self.owns_active_batch(state, saved_batch):
                    raise ValueError("unsettled model batch ownership is ambiguous")
                return saved_batch
            if (saved_batch / "field_research_plan.json").exists():
                return saved_batch
            if (
                (recovery_batch is None or bound is not None)
                and (saved_batch / "simulation_intent.json").exists()
            ):
                return saved_batch
        if matches and (recovery_batch is None or bound is not None):
            batch_dir, context = matches[0]
            if (
                context.get("research_id") == research_id
                and BatchEvidenceInspector(batch_dir).is_unsubmitted()
            ):
                if not (batch_dir / "void.json").exists():
                    self.batches.void_batch(
                        batch_dir, "Campaign retry after interruption before submission"
                    )
                write_progress(
                    f"已归档本 Campaign 未提交回测的草稿，将重新规划 · {batch_dir}"
                )
                matches.clear()
            elif context.get("research_id") == research_id:
                if BatchEvidenceInspector(batch_dir).has_only_completed_probes():
                    return batch_dir
                probe_intents = list(batch_dir.glob("probe_*_intent.json"))
                if probe_intents:
                    plan = read_json(batch_dir / "probe_plan.json", default={})
                    probes = plan.get("probes") if isinstance(plan, dict) else None
                    if isinstance(probes, list) and probes:
                        expected = {
                            f"probe_{i}_intent.json"
                            for i in range(1, (len(probes) + 7) // 8 + 1)
                        }
                        if all(
                            p.name in expected and p.is_file() and not p.is_symlink()
                            for p in probe_intents
                        ):
                            return batch_dir
        if not matches:
            if recovery_batch is not None:
                raise ValueError(
                    "bound recovery batch does not match the active Campaign item"
                )
            # No batch was started, or the matched draft never reached submission.
            attempt = state.get("active_attempt")
            budget = state["budget"]
            cursor = budget["used"]["batches"] + budget["reserved"]["batches"] + len(state.get("held_attempts", []))
            if attempt and attempt < cursor:
                state.setdefault("held_attempts", []).append(attempt)
            state["active_item"] = None
            state.pop("active_started_at", None)
            state.pop("active_attempt", None)
            state.pop("active_batch_ref", None)
            state["budget"]["reserved"]["batches"] -= 1
            state["status"] = "planned"
            state.pop("error", None)
            return
        batch_dir, _ = matches[0]
        intent_path = batch_dir / "simulation_intent.json"
        result_path = batch_dir / "results.json"
        try:
            intent = json.loads(intent_path.read_text(encoding="utf-8"))
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ValueError(f"interrupted batch requires recovery: {batch_dir}")
        if intent.get("status") != "READ_BACK":
            raise ValueError(f"interrupted batch requires recovery: {batch_dir}")
        state["completed"].append(
            {
                "item_index": index,
                "dataset_id": item["dataset_id"],
                "batch_dir": str(batch_dir),
                "alpha_ids": result.get("alpha_ids", []),
                "candidate_status": result.get("candidate_status") or "pending_reaudit",
                "completed_at": _now(),
                "reconciled": True,
                "attribution_status": result.get("attribution_status", "unresolved"),
                "attempt": state.get("active_attempt", state["budget"]["used"]["batches"] + state["budget"]["reserved"]["batches"]),
            }
        )
        state["active_item"] = None
        state.pop("active_attempt", None)
        state.pop("active_batch_ref", None)
        state.pop("active_started_at", None)
        state["budget"]["reserved"]["batches"] -= 1
        state["budget"]["used"]["batches"] += 1
        state["status"] = "active"
        state.pop("error", None)

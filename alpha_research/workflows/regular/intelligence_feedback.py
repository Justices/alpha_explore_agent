"""Adapter from existing verified Regular production readback to local proposals."""
import hashlib
from pathlib import Path
from alpha_research.knowledge.research_feedback import proposals, FeedbackProposalStore
from alpha_research.simulation.repository import IntentRepository
from alpha_research.state.store import read_json
from alpha_research.state.sealed import write_sealed_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.field_pipeline.feedback import observed_signal_rows, qualified_feedback_rows


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def regular_feedback_proposals(batch_dir, *, gate=None):
    batch_dir = Path(batch_dir).resolve()
    repository = BatchRepository(batch_dir)
    context = repository.load_context()
    if context.field_research_version != 3 or context.memory_account_namespace is None:
        return []
    # The established repository owns validation of the intent, original
    # preregistration, response identity and persisted receipt.
    receipt = repository.production_receipt()
    intent = IntentRepository(batch_dir).load(batch_dir / "simulation_intent.json").snapshot
    raw = {"alpha_results": receipt.rows}
    rows = observed_signal_rows(intent, raw, str(receipt.receipt_ref))
    if not rows:
        return []
    source = {"receipt_ref": str(receipt.receipt_ref), "receipt_sha256": _sha(receipt.receipt_ref),
              "request_sha256": intent["request_sha256"],
              "effective_settings": intent["settings"]}
    if gate is not None:
        path = batch_dir / "gate.json"
        if path.is_symlink() or read_json(path) != gate:
            raise ValueError("feedback gate differs from saved gate")
        source["gate_ref"], source["gate_sha256"] = str(path), _sha(path)
        rows = qualified_feedback_rows(rows, gate, str(path), source["gate_sha256"])
    return proposals(account_namespace=context.memory_account_namespace,
                       dataset_id=context.dataset_id,
                       scope={key: context.scope[key] for key in ("region", "delay", "universe")},
                       research_id=context.research_id, source=source, observations=rows,
                       variants=intent["request"]["variants"])

def stage_regular_feedback(batch_dir, *, gate=None):
    values = regular_feedback_proposals(batch_dir, gate=gate)
    store = FeedbackProposalStore(batch_dir)
    return {"status": "PENDING_REVIEW" if values else "NO_MATCHED_OBSERVATIONS",
            "proposals": [store.retain(value) for value in values]}


def attempt_regular_feedback(batch_dir, *, gate=None):
    """Persistent retry receipt; never change the research completion contract."""
    store = FeedbackProposalStore(batch_dir)
    phase = "qualified" if gate is not None else "readback"
    path = store.safe_path("retry-" + phase + ".json")
    with SingleWriterLock(store.root / (".retry-" + phase + ".lock")):
        try:
            result = stage_regular_feedback(batch_dir, gate=gate)
        except Exception as exc:
            result = {"status": "RETRY_REQUIRED", "reason": type(exc).__name__, "proposals": []}
        write_sealed_json(path, {"schema_version": 1, "phase": phase, **result})
        return result

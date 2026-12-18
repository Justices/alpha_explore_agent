"""Own one Regular batch, its immutable inputs and durable lifecycle."""

from alpha_research.simulation.ports import CaseBinding

from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.workflows.regular.contracts import saved_research_id

from pathlib import Path
from alpha_research.state.store import (
    atomic_write_json,
)
import json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.batch_context import BatchContext
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.writer_lock import SingleWriterLock
import hashlib
from dataclasses import fields
from alpha_research.workflows.regular.batch_state import RegularBatch
from alpha_research.simulation.repository import IntentRepository
from alpha_research.simulation.receipts import SimulationReceiptStore
from alpha_research.state.store import lock_prereg, verify_prereg


class BatchRepository:
    def __init__(self, batch_dir):
        self.batch_dir = Path(batch_dir).absolute()
        if any(path.is_symlink() for path in (self.batch_dir, *self.batch_dir.parents)):
            raise ResearchError("batch path is symlinked")

    def _context_record(self):
        batch_dir = self.batch_dir
        if any(path.is_symlink() for path in (batch_dir, *batch_dir.parents)):
            raise ResearchError("batch context path is symlinked")
        return read_strict_object(
            batch_dir / "batch_context.json", "batch context", error_type=ResearchError
        )

    def load_context(self):
        batch_dir = self.batch_dir
        record = self._context_record()
        inputs = None
        if record.get("execution_group") is not None and "fields" not in record:
            if batch_dir.parent.name != "execution":
                raise ResearchError("execution child is outside its parent batch")
            parent = BatchRepository(batch_dir.parent.parent).load_context()
            inputs = parent.to_record()
            for key in (
                "objective",
                "research_id",
                "dataset_id",
                "scope",
                "platform_case_key",
                "platform_run_id",
            ):
                if record.get(key) != inputs[key]:
                    raise ResearchError(
                        "execution child differs from its parent input evidence"
                    )
            plan = Path(record["field_plan_ref"]).absolute()
            if (
                not plan.is_relative_to(parent.batch_dir)
                or any(item.is_symlink() for item in (plan, *plan.parents))
                or hashlib.sha256(plan.read_bytes()).hexdigest()
                != record["field_plan_sha256"]
            ):
                raise ResearchError("execution child's field plan changed")
        return BatchContext.from_record(batch_dir, record, input_record=inputs)

    def capture_inputs(self, context):
        if (
            not isinstance(context, BatchContext)
            or context.batch_dir != self.batch_dir.resolve()
        ):
            raise TypeError("batch repository requires a captured BatchContext")
        path = context.batch_dir / "batch_context.json"
        with SingleWriterLock(context.batch_dir / ".context.lock"):
            if path.exists():
                if self.load_context() != context:
                    raise ResearchError("batch context is immutable after capture")
            else:
                if any(
                    item.name != ".context.lock" for item in context.batch_dir.iterdir()
                ):
                    raise ResearchError(
                        "cannot recreate missing inputs over existing batch evidence"
                    )
                atomic_write_json(path, context.to_record())
        self._transition(lambda batch: batch)
        return context

    def _transition(self, transition):
        """Serialize named aggregate commands against the latest durable revision."""
        context = self.load_context()
        path = context.batch_dir / "batch.json"
        context_digest = hashlib.sha256(
            json.dumps(
                context.to_record(), sort_keys=True, ensure_ascii=False, allow_nan=False
            ).encode()
        ).hexdigest()
        with SingleWriterLock(context.batch_dir / ".batch.lock"):
            current = self._load(context, context_digest)
            changed = transition(current)
            if not isinstance(changed, RegularBatch) or changed.context != context:
                raise ResearchError("batch transition changed its captured inputs")
            if changed != current or not path.exists():
                atomic_write_json(
                    path,
                    {
                        "schema_version": 1,
                        "context_sha256": context_digest,
                        **{
                            field.name: getattr(changed, field.name)
                            for field in fields(RegularBatch)
                            if field.name != "context"
                        },
                    },
                )
            return changed

    def _load(self, context, context_digest):
        path = self.batch_dir / "batch.json"
        if not path.exists():
            return RegularBatch(context)
        record = read_strict_object(path, "Regular batch", error_type=ResearchError)
        if (
            record.get("schema_version") != 1
            or record.get("context_sha256") != context_digest
        ):
            raise ResearchError("Regular batch input identity changed")
        return RegularBatch(
            context,
            **{
                field.name: record[field.name]
                for field in fields(RegularBatch)
                if field.name != "context"
            },
        )

    def record_diagnostics(self, plan):
        def capture(batch):
            path = batch.context.batch_dir / "probe_plan.json"
            if path.exists():
                original = read_strict_object(
                    path, "diagnostic plan", error_type=ResearchError
                )
                if original != plan:
                    if batch.probe_plan_sha256 or list(
                        batch.context.batch_dir.glob("probe_*_intent.json")
                    ):
                        raise ResearchError("locked diagnostic plan changed")
                    # The raw model plan predates deterministic validation.
                    # Preserve it before adopting the validated plan as the lock.
                    source = batch.context.batch_dir / "probe_plan_input.json"
                    if (
                        source.exists()
                        and read_strict_object(
                            source, "diagnostic input", error_type=ResearchError
                        )
                        != original
                    ):
                        raise ResearchError("unlocked diagnostic input changed")
                    if not source.exists():
                        atomic_write_json(source, original)
                    atomic_write_json(path, plan)
            else:
                atomic_write_json(path, plan)
            return batch.plan_diagnostics(hashlib.sha256(path.read_bytes()).hexdigest())

        return self._transition(capture)

    def record_field_plan(self):
        def capture(batch):
            path = batch.context.batch_dir / "field_research_plan.json"
            plan = read_strict_object(path, "field plan", error_type=ResearchError)
            if (
                plan.get("schema_version") == 2
                and plan.get("generation_complete") is not True
            ):
                return batch  # Open generation owns a mutable index, never a locked final plan.
            return batch.plan_fields(hashlib.sha256(path.read_bytes()).hexdigest())

        return self._transition(capture)

    def lock_preregistration(self, prereg):
        def capture(batch):
            if batch.context.field_research or batch.phase == "retired":
                raise ResearchError(
                    "this batch cannot accept a production preregistration"
                )
            root = batch.context.batch_dir
            path, state_path = root / "prereg.json", root / "state.json"
            if (
                prereg.get("scope") != batch.context.scope
                or prereg.get("dataset_id") != batch.context.dataset_id
            ):
                raise ResearchError("preregistration differs from captured scope")
            if path.exists():
                if (
                    read_strict_object(
                        path, "preregistration", error_type=ResearchError
                    )
                    != prereg
                ):
                    raise ResearchError("original preregistration cannot be replaced")
            else:
                if state_path.exists() or (root / "simulation_intent.json").exists():
                    raise ResearchError(
                        "missing preregistration has execution evidence"
                    )
                atomic_write_json(path, prereg)
            if state_path.exists():
                state = read_strict_object(
                    state_path, "preregistration lock", error_type=ResearchError
                )
                if not verify_prereg(path, state):
                    raise ResearchError("original preregistration fingerprint changed")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            else:
                if (root / "simulation_intent.json").exists():
                    raise ResearchError(
                        "submitted batch is missing its preregistration lock"
                    )
                state = {}
                digest = lock_prereg(path, state)
                atomic_write_json(state_path, state)
            return batch.preregister(digest)

        return self._transition(capture).prereg_sha256

    @staticmethod
    def _production_evidence(batch):
        root = batch.context.batch_dir
        prereg_path = root / "prereg.json"
        state = read_strict_object(
            root / "state.json", "preregistration lock", error_type=ResearchError
        )
        if not verify_prereg(prereg_path, state):
            raise ResearchError("readback preregistration fingerprint changed")
        digest = hashlib.sha256(prereg_path.read_bytes()).hexdigest()
        prereg = read_strict_object(
            prereg_path, "preregistration", error_type=ResearchError
        )
        if (
            prereg.get("scope") != batch.context.scope
            or prereg.get("dataset_id") != batch.context.dataset_id
        ):
            raise ResearchError("original preregistration differs from captured inputs")
        intents = IntentRepository(root)
        intent_path = root / "simulation_intent.json"
        intent = intents.load(intent_path).snapshot
        runner = intent["metadata"].get("runner", {})
        if (
            intent["metadata"].get("prereg_sha256") != digest
            or runner.get("case_key") != batch.context.platform_binding.case_key
            or runner.get("run_id") != batch.context.platform_binding.run_id
            or intent["batch_id"] != root.name
            or intent["request"].get("dataset_id") != batch.context.dataset_id
        ):
            raise ResearchError("readback differs from the original batch")
        _, receipt = SimulationReceiptStore(intents).readback(
            intent_path, expected_count=len(intent["request"]["variants"])
        )
        return digest, receipt, intent

    @staticmethod
    def _read_back(batch):
        digest, receipt, _ = BatchRepository._production_evidence(batch)
        return batch.preregister(digest).read_back(
            hashlib.sha256(receipt.receipt_ref.read_bytes()).hexdigest()
        )

    def production_receipt(self):
        return self._production_evidence(self.get())[1]

    def record_readback(self):
        return self._transition(self._read_back)

    def record_results(self):
        def capture(batch):
            root = batch.context.batch_dir
            path = root / "results.json"
            result = read_strict_object(path, "batch results", error_type=ResearchError)
            if (
                result.get("dataset_id") != batch.context.dataset_id
                or result.get("scope") != batch.context.scope
            ):
                raise ResearchError("batch results differ from captured scope")
            if not batch.context.field_research:
                digest, receipt, intent = self._production_evidence(batch)
                batch = batch.preregister(digest).read_back(
                    hashlib.sha256(receipt.receipt_ref.read_bytes()).hexdigest()
                )
                alpha_ids = [row["alpha_id"] for row in receipt.rows]
                if alpha_ids != result.get("alpha_ids") or (
                    intent.get("alpha_ids") is not None
                    and intent["alpha_ids"] != alpha_ids
                ):
                    raise ResearchError("batch results differ from verified readback")
            return batch.evaluate(
                hashlib.sha256(path.read_bytes()).hexdigest(),
                result_status=result.get(
                    "field_research_status", result.get("candidate_status")
                ),
                attribution_status=result["attribution_status"],
            )

        return self._transition(capture)

    def platform_binding(self):
        context = self._context_record()
        return CaseBinding(context["platform_case_key"], context["platform_run_id"])

    def decision_identity(self):
        context = self._context_record()
        return DecisionIdentity.for_research(
            saved_research_id(context), batch_dir=self.batch_dir, dataset_id=context.get("dataset_id")
        )

    def record_retirement(self, reason):
        record = read_strict_object(
            self.batch_dir / "void.json", "batch retirement", error_type=ResearchError
        )
        if record.get("status") != "VOID" or record.get("reason") != reason:
            raise ResearchError("batch retirement requires its explicit local record")
        return self._transition(lambda batch: batch.retire(reason))

    def get(self):
        context = self.load_context()
        digest = hashlib.sha256(
            json.dumps(
                context.to_record(), sort_keys=True, ensure_ascii=False, allow_nan=False
            ).encode()
        ).hexdigest()
        return self._load(context, digest)

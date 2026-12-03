"""Verify the authoritative owners behind an execution's operation references."""

from pathlib import Path

from alpha_research.simulation.repository import IntentRepository
from alpha_research.simulation.receipts import SimulationReceiptStore
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.sealed import is_sealed_state
from alpha_research.state.records import validate_record
from alpha_research.qualification.contracts import UNRESOLVED_STATUSES


class OperationEvidenceReader:
    def __init__(self, binding, *, model_budget, pool, policy_sha256):
        self.binding = binding
        self.root = binding.root
        self.model_budget = model_budget
        self.pool = pool
        self.policy_sha256 = policy_sha256
        self.intents = IntentRepository(self.root)
        self.receipts = SimulationReceiptStore(self.intents)

    def resolve(self, reference):
        path = Path(reference).absolute()
        if not path.is_relative_to(self.root) or any(
            item.is_symlink() for item in (path, *path.parents)
        ):
            raise ValueError("execution evidence is outside its workspace or symlinked")
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError("execution evidence escapes its workspace")
        return resolved

    def discover(self, research_id):
        for directory in (self.root / "runs", self.root / "state/research_v1_1"):
            pattern = (
                "*intent.json"
                if directory.name == "runs"
                else "*simulation_intent.json"
            )
            for path in directory.rglob(pattern):
                if self.binding.owns(path):
                    yield path, "simulation"
        research_ids = {research_id}
        for path in (self.root / "state/logs/model_calls").glob("*.record.json"):
            row = read_strict_object(path, "model call")
            if row.get("research_id") == research_id or any(
                isinstance(row.get(key), str)
                and Path(row[key]).is_absolute()
                and self.binding.owns(row[key])
                for key in ("batch_ref", "knowledge_pack_ref")
            ):
                yield path, "model"
                research_ids.add(row["research_id"])
        if self.model_budget is not None:
            for identity in sorted(research_ids):
                for call in self.model_budget.read(identity)["calls"]:
                    yield (
                        self.root
                        / "state/logs/model_calls"
                        / (call["call_id"] + ".record.json"),
                        "model",
                    )
        for path in (self.root / "state/research_v1_1/candidate").glob("*.json"):
            row = read_strict_object(path, "Candidate evaluation")
            if self.binding.includes_record(row):
                yield path, "evaluation"

    def settlement(self, reference, kind):
        path = self.resolve(reference)
        row = read_strict_object(path, "operation evidence")
        if kind == "simulation":
            record = self.intents.load(path).snapshot
            if record["status"] in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
                return fingerprint_json(record)
            if record["status"] != "READ_BACK":
                return None
            variants = record["request"].get("variants")
            self.receipts.readback(
                path, expected_count=len(variants) if isinstance(variants, list) else 1
            )
        elif kind == "model":
            if row.get("status") not in {"ok", "error"}:
                return None
            call_id = path.name.removesuffix(".record.json")
            response_path = self.resolve(row["response_ref"])
            if row.get("call_id") != call_id or response_path != path.with_name(
                call_id + ".response.json"
            ):
                raise ValueError("model response identity changed")
            response = read_strict_object(response_path, "model response")
            context_path = self.resolve(row["context_ref"])
            if context_path != path.with_name(call_id + ".context.json"):
                raise ValueError("model context identity changed")
            if fingerprint_json(
                read_strict_object(context_path, "model context")
            ) != row.get("context_sha256"):
                raise ValueError("model context evidence changed")
            if (
                not is_sealed_state(response)
                or fingerprint_json(response) != row.get("response_sha256")
                or response.get("status") != row["status"]
            ):
                raise ValueError("model response is not verified")
            if self.model_budget is not None:
                budget = self.model_budget.read(row["research_id"])
                matching = [
                    item for item in budget["calls"] if item["call_id"] == call_id
                ]
                if len(matching) != 1 or matching[0]["status"] != (
                    "OK" if row["status"] == "ok" else "ERROR"
                ):
                    return None
                if any(
                    matching[0].get(left) != row.get(right)
                    for left, right in (
                        ("task", "task"),
                        ("role", "agent_role"),
                        ("backend", "agent_backend"),
                        ("token_in", "token_in"),
                        ("token_out", "token_out"),
                    )
                ):
                    raise ValueError(
                        "model budget settlement differs from the recorded call"
                    )
            if any(
                response.get(key) != row.get(key) for key in ("token_in", "token_out")
            ):
                raise ValueError("model response usage differs from the recorded call")
        elif kind == "evaluation":
            validate_record("candidate", row)
            if row.get("status") == "EVALUATION_PENDING":
                return None
            companion = read_strict_object(
                self.resolve(path.parent.parent / "preferred" / path.name),
                "Preferred evaluation",
            )
            validate_record("preferred", companion)
            if any(
                row.get(key) != companion.get(key)
                for key in (
                    "candidate_id",
                    "alpha_id",
                    "workflow",
                    "candidate_ref",
                    "source_ref",
                    "evidence_sha256",
                    "policy_sha256",
                )
            ):
                return None
            if row.get("preferred_status") != companion["status"]:
                return None
            if not self.pool.publication_verified(self.policy_sha256):
                return None
        else:
            raise ValueError("unsupported operation evidence")
        return fingerprint_json(row)

    def research_pending(self, reference, kind):
        """A published assessment can still contain explicitly unresolved gates."""
        if kind != "evaluation":
            return False
        row = read_strict_object(self.resolve(reference), "Candidate evaluation")
        validate_record("candidate", row)
        companion = read_strict_object(
            self.resolve(self.pool.store.path_for("preferred", row["candidate_id"])),
            "Preferred evaluation",
        )
        validate_record("preferred", companion)
        return (
            bool(row.get("pending"))
            or row["status"] in UNRESOLVED_STATUSES
            or bool(companion.get("pending"))
            or companion["status"] in UNRESOLVED_STATUSES
        )

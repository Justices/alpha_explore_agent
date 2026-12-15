"""Execution-local index of durable operations; never an account capacity ledger."""

from pathlib import Path
from threading import RLock

from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state.fingerprint import fingerprint_json


class InFlightRegistry:
    def __init__(self, *, identity, directory, evidence):
        self.identity = identity
        self.path = Path(directory) / (identity.execution_id + ".operations.json")
        self.evidence = evidence
        self.lock = RLock()
        self.revision = None

    def _read(self):
        if any(item.is_symlink() for item in (self.path, *self.path.parents)):
            raise ValueError("execution operation registry is symlinked")
        if not self.path.exists():
            if self.revision is not None:
                raise ValueError("execution operation registry disappeared")
            return {
                "schema_version": 1,
                "execution_id": self.identity.execution_id,
                "research_id": self.identity.research_id,
                "operations": [],
            }
        row = read_strict_object(self.path, "execution operation registry")
        if (
            row.get("schema_version") != 1
            or row.get("execution_id") != self.identity.execution_id
            or row.get("research_id") != self.identity.research_id
            or not isinstance(row.get("operations"), list)
        ):
            raise ValueError("execution operation identity changed")
        if self.revision is not None and fingerprint_json(row) != self.revision:
            raise ValueError("execution operation registry changed outside its owner")
        references = set()
        for item in row["operations"]:
            if (
                not isinstance(item, dict)
                or item.get("kind") not in {"model", "simulation", "evaluation"}
                or not isinstance(item.get("reference"), str)
                or item["reference"] in references
            ):
                raise ValueError(
                    "execution operation registry contains invalid entries"
                )
            references.add(item["reference"])
            self.evidence.resolve(item["reference"])
        return row

    def _save(self, row):
        atomic_write_json(self.path, row)
        self.revision = fingerprint_json(row)

    def register(self, reference, kind):
        reference = self.evidence.resolve(reference)
        if kind not in {"simulation", "model", "evaluation"}:
            raise ValueError("unsupported execution operation")
        with self.lock, SingleWriterLock(self.path.with_suffix(".lock")):
            row = self._read()
            found = [
                item
                for item in row["operations"]
                if item["reference"] == str(reference)
            ]
            if found and found[0]["kind"] != kind:
                raise ValueError("execution operation kind changed")
            if not found:
                row["operations"].append({"reference": str(reference), "kind": kind})
                self._save(row)

    def restore(self):
        with self.lock, SingleWriterLock(self.path.with_suffix(".lock")):
            self._save(self._read())
        for reference, kind in self.evidence.discover(self.identity.research_id):
            self.register(reference, kind)

    def settle(self, reference):
        reference = self.evidence.resolve(reference)
        with self.lock, SingleWriterLock(self.path.with_suffix(".lock")):
            row = self._read()
            matching = [
                item
                for item in row["operations"]
                if item["reference"] == str(reference)
            ]
            if len(matching) != 1:
                raise ValueError("settlement has no registered operation")
            proof = self.evidence.settlement(reference, matching[0]["kind"])
            if proof is None:
                raise ValueError("operation settlement evidence is unresolved")
            matching[0]["verified_sha256"] = proof
            self._save(row)

    def snapshot(self):
        with self.lock:
            row = self._read()
            unresolved = []
            for item in row["operations"]:
                try:
                    proof = self.evidence.settlement(item["reference"], item["kind"])
                except (OSError, ValueError, KeyError, TypeError):
                    proof = None
                if proof is None:
                    unresolved.append(item["reference"])
            return tuple(sorted(set(unresolved)))

    def pending_research(self):
        with self.lock:
            return tuple(
                item["reference"]
                for item in self._read()["operations"]
                if self.evidence.research_pending(item["reference"], item["kind"])
            )

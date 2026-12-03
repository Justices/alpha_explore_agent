"""Revision-checked storage for native runs, source evidence and branches."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path

from alpha_research.domain.native_execution import advanced_time
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state import native_codec as codec
from alpha_research.workflows.optimization.aggregate import (
    OptimizationRun,
    SourceIdentity,
)


class RunRepository:
    def __init__(self, records):
        self.records = records
        self.root = records.root.parent.parent

    def evidence_path(self, value):
        path = Path(value).absolute()
        if not path.is_relative_to(self.root) or not path.resolve().is_relative_to(
            self.root
        ):
            raise ValueError("native evidence is outside its workspace")
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("native evidence path is symlinked")
        return path

    def read_evidence(self, ref):
        return read_strict_object(self.evidence_path(ref), "native research evidence")

    def write_evidence(self, ref, value):
        path = self.evidence_path(ref)
        atomic_write_json(path, value)
        return path

    def save_super(self, run):
        row = codec.super_record(run)
        run = self._save("super_run", run, row)
        # This file is a read projection. Failure cannot erase the authoritative
        # run; a later save/recovery regenerates it from the canonical record.
        projection = {
            **codec.super_record(run),
            "alpha_id": run.execution.candidate_alpha_id,
        }
        self.write_evidence(run.platform_record_ref, projection)
        return run

    def load_super(self, run_id):
        row = self.records.get("super_run", run_id)
        # New records carry their complete scope, so a partial projection write
        # never makes a valid canonical run unreadable.
        scope = (
            row
            if "active_submitted_pool" in row
            else self.read_evidence(row["platform_record_ref"])
        )
        return codec.read_super(row, scope)

    def save_branch(self, branch):
        return self._save("candidate_branch", branch, codec.branch_record(branch))

    def load_branch(self, branch_id):
        return self._read_branch(self.records.get("candidate_branch", branch_id))

    def branch_for_intent(self, intent_ref, *, run_id):
        path = self.evidence_path(intent_ref)
        rows = [
            row
            for row in self.records.list("candidate_branch")
            if row.get("simulation_intent_ref") == str(path)
        ]
        if len(rows) != 1:
            raise ValueError("optimization branch is not uniquely linked to its intent")
        return self._read_branch(rows[0], intent_run_id=run_id)

    def _read_branch(self, record, *, intent_run_id=None):
        row = dict(record)
        prereg_ref = row.get("prereg_ref")
        if prereg_ref:
            prereg = self.read_evidence(prereg_ref)
            proposal = prereg["proposal"]
            source = prereg["source"]
            if (
                fingerprint_json(proposal) != row.get("proposal_sha256")
                or prereg["settings"] != row["effective_settings"]
                or source["source_id"] != row["source_id"]
                or source["alpha_id"] != row["source_alpha_id"]
                or source["details_sha256"] != row["source_snapshot_sha256"]
                or source["source_properties_sha256"] != row["source_properties_sha256"]
            ):
                raise ValueError(
                    "branch preregistration differs from its locked source or proposal"
                )
            for field, value in (
                ("hypothesis", proposal["hypothesis"]),
                ("dataset_id", prereg["dataset_id"]),
            ):
                if row.get(field) is not None and row[field] != value:
                    raise ValueError(
                        f"branch {field} conflicts with its preregistration"
                    )
                row[field] = value
        if row.get("report_ref"):
            report = self.read_evidence(row["report_ref"])
            identity = {
                "candidate_branch_id": row["branch_id"],
                "source_alpha_id": row["source_alpha_id"],
                "source_properties_sha256": row["source_properties_sha256"],
                "source_snapshot_sha256": row["source_snapshot_sha256"],
            }
            if any(report.get(key) != value for key, value in identity.items()):
                raise ValueError(
                    "optimization report belongs to different source evidence"
                )
            for field in ("hypothesis", "dataset_id"):
                if report.get(field) is not None:
                    if row.get(field) is not None and row[field] != report[field]:
                        raise ValueError(f"optimization report changed {field}")
                    row[field] = report[field]
        return replace(
            codec.read_branch(row, intent_run_id=intent_run_id),
            revision=fingerprint_json(record),
        )

    def source_ref(self, source):
        return str(self.records.path_for("optimization_source", source.source_id))

    def branch_ref(self, branch):
        return str(self.records.path_for("candidate_branch", branch.branch_id))

    def save_optimization(self, run):
        return self._save("optimization_run", run, codec.optimization_record(run))

    def load_optimization(self, run_id):
        return codec.read_optimization(self.records.get("optimization_run", run_id))

    def run_for_branch(self, branch):
        try:
            run = self.load_optimization(branch.run_id)
        except FileNotFoundError:
            # A v1 branch already establishes this run through its verified
            # intent. Materialize its aggregate without changing signed evidence.
            run = OptimizationRun(
                branch.run_id,
                branch.research_id,
                branch.source,
                branch.objective,
                branch.settings_json,
                branch.dataset_id,
                branch.execution.created_at,
                advanced_time(branch.execution.updated_at),
                evidence_origin=branch.evidence_origin,
            )
            return self.save_optimization(run.register_branch(branch))
        run._verify_branch(branch)
        if branch.branch_id not in run.branch_ids:
            # A crash may have saved a branch just before its run projection.
            run = self.save_optimization(run.register_branch(branch))
        return run

    def save_branch_outcome(self, branch):
        branch = self.save_branch(branch)
        run = self.run_for_branch(branch)
        self.save_optimization(run.record_branch_outcome(branch))
        return branch

    def capture_source(self, record, details):
        if fingerprint_json(details) != record["details_sha256"]:
            raise ValueError("source snapshot digest differs from its record")
        path = self.evidence_path(record["snapshot_ref"])
        if path.exists():
            raise ValueError("source snapshots are immutable")
        self.write_evidence(path, details)
        return self.records.put("optimization_source", record)

    def source_from_ref(self, source_ref):
        path = self.evidence_path(source_ref)
        expected = self.records.path_for("optimization_source", path.stem)
        if path != expected:
            raise ValueError("source record does not belong to this repository")
        row = self.records.get("optimization_source", path.stem)
        source = SourceIdentity(
            row["source_id"],
            row["alpha_id"],
            row["source_type"],
            row["snapshot_ref"],
            row["details_sha256"],
            row["source_properties_sha256"],
        )
        if row["status"] != "captured":
            raise ValueError("source record is not captured")
        return source, self.source_details(source)

    def source_details(self, source):
        from alpha_research.workflows.optimization.contracts import (
            _source_properties_digest,
        )

        details = self.read_evidence(source.snapshot_ref)
        if (
            fingerprint_json(details) != source.snapshot_sha256
            or details.get("id") != source.alpha_id
            or _source_properties_digest(details) != source.properties_sha256
        ):
            raise ValueError("source snapshot identity or definition changed")
        return details

    def _save(self, kind, aggregate, row):
        identity = row["branch_id"] if kind == "candidate_branch" else row["run_id"]
        path = self.records.path_for(kind, identity)
        with SingleWriterLock(path.with_suffix(".aggregate.lock")):
            try:
                previous = self.records.get(kind, identity)
            except FileNotFoundError:
                if aggregate.revision is not None:
                    raise ValueError("native aggregate disappeared before save")
                previous = None
            if (
                previous is not None
                and fingerprint_json(previous) != aggregate.revision
            ):
                raise ValueError("native aggregate changed since it was read")
            fixed = (
                "run_id",
                "research_id",
                "objective",
                "rationale",
                "changes",
                "hypothesis",
                "dataset_id",
                "effective_settings",
                "proposal_sha256",
                "candidate_definition_sha256",
                "platform_record_ref",
                "platform_super_schema",
                "active_submitted_pool",
                "requested_delay",
                "allowed_delays",
                "observed_at",
            )
            for field in fixed:
                if (
                    previous is not None
                    and previous.get(field) is not None
                    and row.get(field) != previous[field]
                ):
                    raise ValueError(f"native {field} cannot change after it is locked")
            if previous is not None and datetime.fromisoformat(
                row["updated_at"]
            ) <= datetime.fromisoformat(previous["updated_at"]):
                raise ValueError(
                    "native aggregate transition must advance its revision"
                )
            self.records.put(
                kind,
                row,
                expected_updated_at=previous["updated_at"] if previous else None,
            )
            saved = self.records.get(kind, identity)
        return replace(
            aggregate,
            revision=fingerprint_json(saved),
            evidence_origin=saved.get("evidence_origin"),
        )

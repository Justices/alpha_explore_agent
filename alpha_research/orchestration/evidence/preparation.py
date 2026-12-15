"""Own the sealed preparation record and its read-only evidence projection."""

import json
from pathlib import Path
from alpha_research.errors import ResearchControlError
from alpha_research.state.sealed import is_sealed_state, write_sealed_json
from alpha_research.orchestration.evidence.manifest import inspect_generated_manifest
from alpha_research.orchestration.execution.runtime import inspect_runtime_attempt


PREPARATION_SCHEMA_VERSION = 1
_ROOT_FOLDER = "research_preparation"
PREPARATION_COMPLETED = "RESEARCH_PREPARED_OFFLINE"
_ALLOWED = {"super", "optimization"}
_JOURNAL_FIELDS = frozenset(
    {
        "schema_version",
        "task_id",
        "workflow",
        "request_sha256",
        "mode",
        "status",
        "manifest_sha256",
        "failure_type",
        "model_response_sha256",
        "catalog_reads",
        "state_sha256",
    }
)


class PreparationEvidence:
    def __init__(self, control):
        self.control = control

    def save(self, task_id, record):
        path = self.path_for(task_id)
        self.assert_safe(path)
        if record.get("task_id") != task_id:
            raise ResearchControlError("preparation journal task identity changed")
        write_sealed_json(path, record)

    def path_for(self, task_id):
        orchestrator = self.control
        orchestrator.tasks.path_for(task_id)
        return (
            Path(orchestrator.state_root)
            / "state"
            / "research_v1_1"
            / _ROOT_FOLDER
            / (task_id + ".json")
        )

    @staticmethod
    def assert_safe(path):
        if path.parent.is_symlink() or path.is_symlink():
            raise ResearchControlError("research preparation journal is symlinked")
        if path.parent.exists() and not path.parent.is_dir():
            raise ResearchControlError("research preparation journal parent unsafe")

    def read(self, task_id):
        path = self.path_for(task_id)
        try:
            self.assert_safe(path)
            # A hostile or accidentally corrupted journal must not allocate
            # unbounded memory merely because an operator inspected the Task.
            if not path.is_file() or not 0 < path.stat().st_size <= 65_536:
                raise ValueError("research journal absent or exceeds size limit")
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ResearchControlError(
                "research preparation journal unreadable; manual reconciliation required"
            ) from exc
        if (
            not isinstance(report, dict)
            or set(report) != _JOURNAL_FIELDS
            or not is_sealed_state(report)
            or type(report["schema_version"]) is not int
            or report["schema_version"] != PREPARATION_SCHEMA_VERSION
            or report["task_id"] != task_id
            or report["mode"] != "offline_domain_mock"
            or report["workflow"] not in _ALLOWED
            or not isinstance(report["request_sha256"], str)
            or len(report["request_sha256"]) != 64
            or report["status"]
            not in {
                "PREPARING",
                "BLOCKED_MANUAL_REVIEW",
                PREPARATION_COMPLETED,
            }
            or not isinstance(report["catalog_reads"], list)
            or any(not isinstance(v, str) for v in report["catalog_reads"])
            or (
                report["failure_type"] is not None
                and not isinstance(report["failure_type"], str)
            )
        ):
            raise ResearchControlError(
                "research preparation journal identity/integrity drift; manual review required"
            )
        if report["status"] == PREPARATION_COMPLETED:
            if (
                not isinstance(report["manifest_sha256"], str)
                or len(report["manifest_sha256"]) != 64
                or not isinstance(report["model_response_sha256"], str)
                or len(report["model_response_sha256"]) != 64
                or not report["catalog_reads"]
                or report["failure_type"] is not None
            ):
                raise ResearchControlError(
                    "research preparation terminal journal incomplete; manual review required"
                )
        elif (
            report["manifest_sha256"] is not None
            or report["model_response_sha256"] is not None
            or report["catalog_reads"]
        ):
            raise ResearchControlError(
                "unfinished research preparation contains terminal evidence"
            )
        return report

    def inspect(self, task_id):
        """Read-only state inspection, never displays Alpha expressions."""
        orchestrator = self.control
        task = orchestrator.load(task_id)
        path = self.path_for(task_id)
        self.assert_safe(path)
        if not path.exists():
            return {
                "schema_version": PREPARATION_SCHEMA_VERSION,
                "task_id": task_id,
                "status": "AWAITING_RESEARCH_PREPARATION",
                "mode": "offline_domain_mock",
                "task_status": task["status"],
                "permission_to_dispatch": False,
                "model_call_authorized": False,
                "brain_simulation_authorized": False,
                "alpha_submission_authorized": False,
                "automatic_retry_allowed": False,
                "brain_invoked": False,
                "provider_invoked": False,
            }
        report = self.read(task_id)
        if (
            report["workflow"] != task["workflow"]
            or report["request_sha256"] != task["request_sha256"]
        ):
            raise ResearchControlError(
                "research preparation task identity drift; manual review required"
            )
        if report["status"] == PREPARATION_COMPLETED:
            snapshot = inspect_generated_manifest(orchestrator, task_id)
            if "model_response_sha256" in report:
                attempt = inspect_runtime_attempt(orchestrator, task_id)
                if (
                    attempt["status"] != "MODEL_MOCK_COMPLETED"
                    or attempt["response_sha256"] != report["model_response_sha256"]
                ):
                    raise ResearchControlError(
                        "research model attempt evidence drift; reconciliation required"
                    )
            if snapshot["status"] != "GENERATED_LOCAL_NOT_AUTHORIZED" or report.get(
                "manifest_sha256"
            ) != snapshot.get("manifest_sha256"):
                raise ResearchControlError(
                    "research preparation snapshot mismatch; manual reconciliation required"
                )
        return {
            **report,
            "permission_to_dispatch": False,
            "model_call_authorized": False,
            "brain_simulation_authorized": False,
            "alpha_submission_authorized": False,
            "automatic_retry_allowed": False,
            "brain_invoked": False,
            "provider_invoked": False,
        }

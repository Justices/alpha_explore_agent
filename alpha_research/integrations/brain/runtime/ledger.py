"""SubmissionLedger owns its injected platform capabilities."""

from alpha_research.state.store import read_json
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.task_workspace import platform_roots
from alpha_research.state.workspaces import WorkspaceRegistry
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.evidence import read_platform_json
from alpha_research.integrations.brain.runtime.terminal_capacity import terminal_failure_settled


class SubmissionLedger:
    def __init__(self, shared_state):
        self.shared_state = shared_state
        self.workspaces = WorkspaceRegistry(shared_state.parent)

    def owner(self, path, marker):
        return self.workspaces.platform_owner(path, marker)

    def pending(self, account):
        for path, marker, settled in self.submissions(account):
            if not settled:
                yield path, marker

    def records(self, account):
        """Read retained markers, including completed attempts, for projections."""
        for marker_path in (
            marker
            for root in platform_roots(self.shared_state)
            for marker in LocalFileSystem.glob(
                root / "cases", "*/sessions/*/batches/*.post_started.json"
            )
        ):
            marker = read_platform_json(marker_path)
            if not isinstance(marker, dict):
                raise PlatformError("pending simulation marker is unreadable")
            if marker.get("account_namespace") not in (None, account):
                continue
            progress = read_json(
                marker_path.with_suffix("").with_suffix(".progress.json")
            )
            yield marker_path, marker, progress

    def submissions(self, account):
        """Keep failed submissions for replay protection after freeing capacity."""
        for marker_path, marker, progress in self.records(account):
            if (
                isinstance(progress, dict)
                and progress.get("status") == "COMPLETE"
                and progress.get("request_sha256") == marker.get("request_sha256")
                and marker.get("request_sha256")
            ):
                continue
            yield marker_path, marker, terminal_failure_settled(marker_path, marker, progress)

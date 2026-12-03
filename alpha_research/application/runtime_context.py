"""CLI-owned active research context; never constructs or starts providers.

The existing CLI remains responsible for credentials, Gateway.start(), the
single process-wide OS lock, model selection and the one ModelCallLedger
per domain Research ID. This object only transfers references after those
operations succeed; it is neither an authorization nor a second session.
"""

from dataclasses import dataclass
from pathlib import Path

from alpha_research.errors import ResearchControlError
from alpha_research.state.mock_workspace import marker_path
from alpha_research.state.mock_workspace import inspect_mock_workspace
from alpha_research.state.workspaces import WorkspaceRegistry


@dataclass(frozen=True)
class CliRuntimeContext:
    state_root: Path
    config: dict
    gateway: object
    model: object
    batches: object
    execution_lock_path: Path
    stop_signals: object = None
    simulation_slots: int | None = None
    identity: tuple | None = None

    @classmethod
    def from_active_cli(
        cls,
        root,
        config,
        gateway,
        model,
        batches,
        lock,
        *,
        stop_signals=None,
        simulation_slots=None,
        identity=None,
    ):
        root = Path(root).resolve()
        expected = (
            WorkspaceRegistry(identity[0]).load(identity[1]).execution_lock
            if identity
            else root / "state" / "agent.lock"
        )
        if (
            lock is None
            or Path(getattr(lock, "path", "")).resolve() != expected
            or getattr(lock, "handle", None) is None
        ):
            raise ResearchControlError(
                "CLI runtime requires the already-acquired global execution lock"
            )
        if gateway is None or not isinstance(config, dict):
            raise ResearchControlError("active CLI Gateway/config unavailable")
        marker = marker_path(root)
        if marker.exists() or marker.is_symlink():
            inspect_mock_workspace(root)
            if not getattr(gateway, "is_offline_mock", False) or not getattr(
                model, "is_offline_mock", False
            ):
                raise ResearchControlError(
                    "active live CLI runtime forbidden in offline mock workspace"
                )
        return cls(
            root,
            config,
            gateway,
            model,
            batches,
            expected,
            stop_signals,
            simulation_slots,
            identity,
        )

    def dispatch(self, command, args, *, dispatcher=None, execution_context=None):
        """Reuse the original domain Dispatch with existing CLI objects."""
        if dispatcher is None:
            from alpha_research.orchestration.execution.dispatch import (
                dispatch as dispatcher,
            )

        return dispatcher(
            command,
            args,
            self.config,
            self.state_root,
            self.gateway,
            self.batches,
            execution_context=execution_context,
            model=self.model,
            stop_signals=self.stop_signals,
        )

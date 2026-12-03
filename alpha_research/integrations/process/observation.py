"""Read process identity and leases without changing task or research state."""

from pathlib import Path

from alpha_research.state.launch_lifecycle import lifecycle_paths, read_receipt
from alpha_research.state.writer_lock import SingleWriterLock


class ProcessObserver:
    def inspect(
        self,
        workspace,
        launch_id,
        *,
        workflow=None,
        lease_held=False,
        execution_lock=None,
    ):
        workspace = Path(workspace)
        _, receipt, lease = lifecycle_paths(
            workspace / "state" / "logs" / "workbench", launch_id
        )
        unknown = {
            "status": "execution_unknown",
            "local_exit_verified": False,
            "recovery_required": True,
        }
        try:
            evidence = read_receipt(receipt, launch_id)
            busy = not lease_held and SingleWriterLock.is_held(lease)
            identity = (
                {
                    "child_pid": evidence["pid"],
                    "child_started_at": evidence["started_at"],
                }
                if evidence
                else {}
            )
            if busy:
                if evidence and evidence["status"] == "running":
                    return {
                        **identity,
                        "status": "running",
                        "process_state": "LIVE_LEASE",
                        "local_exit_verified": False,
                        "old_process_may_be_running": True,
                    }
                return {
                    **unknown,
                    **identity,
                    "process_state": "LEASE_OR_AGENT_LOCK_BUSY",
                    "old_process_may_be_running": True,
                }
            if evidence and evidence["status"] == "exited":
                if workflow is not None and evidence["outcome"]["workflow"] != workflow:
                    raise ValueError("child receipt workflow mismatch")
                return {
                    **identity,
                    "status": "exited",
                    "local_exit_verified": True,
                    "process_state": "EXIT_VERIFIED",
                    "finished_at": evidence["finished_at"],
                    "outcome": evidence["outcome"],
                    "recovery_required": False,
                }
            if not lease_held and SingleWriterLock.is_held(
                execution_lock or workspace / "state" / "agent.lock"
            ):
                return {
                    **unknown,
                    **identity,
                    "process_state": "LEASE_OR_AGENT_LOCK_BUSY",
                    "old_process_may_be_running": True,
                }
            return {
                **unknown,
                **identity,
                "process_state": "LEASE_RELEASED_NO_EXIT_RECEIPT"
                if evidence
                else "START_NOT_PROVEN",
            }
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {
                **unknown,
                "process_state": "EVIDENCE_INVALID",
                "receipt_error": type(exc).__name__,
            }

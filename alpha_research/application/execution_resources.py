"""Execution-scoped ownership of the writer lease and platform connection."""

from pathlib import Path

from alpha_research.state.writer_lock import SingleWriterLock


class ExecutionResources:
    """Acquire before assembly; release every resource even after partial startup.

    Providers currently own no persistent transport. A gateway connection is
    owned here; a shared account Runtime remains owned by its server.
    """

    def __init__(self, root, stop_signals, *, identity=None, execution_lock=None):
        self.root = Path(root).resolve()
        self.stop_signals = stop_signals
        self.identity = identity
        self.lock = SingleWriterLock(
            execution_lock or self.root / "state" / "agent.lock"
        )
        self.config = None
        self.model = None
        self.gateway = None
        self.batches = None
        self.agent = None
        self.research = None
        self.admitted = None
        self.binding = None
        self._opened = False
        self._closed = False
        self._drained = False

    def acquire(self):
        if self._opened or self._closed:
            raise RuntimeError("execution resources cannot be reopened")
        self.lock.__enter__()
        self._opened = True

    def start(self):
        if not self._opened or self._closed or self.gateway is None:
            raise RuntimeError("execution resources have not been assembled")
        return self.gateway.start()

    def close(self):
        if self._closed:
            return
        self._closed = True
        errors = []
        try:
            self.drain()
        except Exception as exc:
            errors.append(exc)
        if self._opened:
            try:
                self.lock.__exit__(None, None, None)
            except Exception as exc:
                errors.append(exc)
        if errors:
            # Keep every close failure without printing transport/credential data.
            raise ExceptionGroup("execution resource cleanup failed", errors)

    def drain(self):
        """Close the owned platform connection while retaining the workspace lease."""
        if self._drained:
            return
        if self.gateway is not None:
            self.gateway.shutdown()
        self._drained = True

"""Context-local offline adapter binding shared by mock collaborators."""
from contextvars import ContextVar

_RUNTIME = ContextVar("offline_research_runtime", default=None)

def active_offline_runtime():
    return _RUNTIME.get()

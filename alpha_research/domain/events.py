"""Execution event emission shared by domain services."""


def emit_execution_event(execution_context, event_type, **payload):
    if execution_context is not None:
        execution_context.emit(event_type, payload)

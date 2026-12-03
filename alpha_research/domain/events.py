"""Execution event emission shared by domain services."""


def emit_execution_event(execution_context, event_type, **payload):
    callback = (execution_context or {}).get("emit_event")
    if callable(callback):
        callback(event_type, payload)

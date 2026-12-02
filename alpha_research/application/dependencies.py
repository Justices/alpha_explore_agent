"""Explicit dependency bundle for the CLI composition root."""
from dataclasses import dataclass
from typing import Callable, Any


@dataclass(frozen=True)
class CliDependencies:
    gateway_factory: Callable[..., Any]
    model_client_factory: Callable[..., Any]
    model_probe: Callable[..., Any]
    verify_external_consent: Callable[..., Any]
    reserve_consent_for_audit: Callable[..., Any]
    control_command_dispatcher: Callable[..., Any]

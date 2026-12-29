"""Read-only local readiness checks. Never invoke an Agent or model API."""
import importlib.util
import os
import shutil
from urllib.parse import urlsplit

from alpha_research.agents.backend_validation import PROVIDERS
from alpha_research.agents.configuration import RoleRoutingConfig
from alpha_research.integrations.model.providers.executable import CliModelError
from alpha_research.integrations.model.providers.executable import resolve_cli_executable
from alpha_research.integrations.model.providers.cli_environment import (
    resolve_cli_environment, claude_endpoint_configuration,
)


def _sdk_present():
    try:
        return importlib.util.find_spec("google.antigravity") is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def _openai_sdk_present():
    try:
        return importlib.util.find_spec("openai") is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def check_registered_roles(model_config, *, environ=None,
                           which=None, sdk_present=None):
    """Return local readiness, not proof of a provider's remote availability.

    Environment variable values and resolved credentials are never returned.
    """
    routing = RoleRoutingConfig.parse(model_config)
    environment = os.environ if environ is None else environ
    find_cli = shutil.which if which is None else which
    has_sdk = _sdk_present if sdk_present is None else sdk_present
    rows = {}
    for role in sorted(routing.roles):
        backend_id = routing.roles[role]["backend"]
        spec = routing.backends[backend_id]
        provider = spec["provider"]
        declaration = PROVIDERS[provider]
        reason = None
        ready = False
        if declaration.transport == "fixture":
            ready = True
            reason = "offline fixture backend"
        elif declaration.transport == "cli":
            executable = spec.get("executable") or declaration.executable
            try:
                ready = bool(resolve_cli_executable(
                    provider, executable, environment, which=find_cli))
            except (CliModelError, OSError, ValueError, TypeError):
                ready = False
            reason = ("CLI available locally; authentication and behavior unverified"
                      if ready else "CLI executable not found")
            if ready and provider == "claude_cli":
                try:
                    route = claude_endpoint_configuration(resolve_cli_environment(provider, environment))
                except CliModelError:
                    ready = False
                    reason = "CLAUDE_USER_SETTINGS_UNREADABLE"
                else:
                    ready = route != "CUSTOM_ENDPOINT_MISSING_AUTH"
                    reason = (route + "; remote authentication and behavior unverified" if ready
                              else route + "; check Claude user settings or ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN")
        elif declaration.transport == "antigravity":
            env_name = spec["api_key_env"]
            has_key = bool(environment.get(env_name))
            installed = bool(has_sdk())
            ready = has_key and installed
            reason = ("SDK package and credential environment detected; remote access unverified"
                      if ready else "SDK package or API credential environment missing")
        elif declaration.transport == "openai":
            url = urlsplit(spec["base_url"])
            env_name = spec["api_key_env"]
            has_key = bool(environment.get(env_name))
            endpoint_valid = url.scheme == "https" and bool(url.hostname)
            installed = _openai_sdk_present()
            ready = endpoint_valid and has_key and installed
            missing = []
            if not installed:
                missing.append("OpenAI Python SDK not installed")
            if not endpoint_valid:
                missing.append("HTTPS base_url invalid")
            if not has_key:
                missing.append("model credential environment missing: " + env_name)
            reason = ("OpenAI Python SDK and model credential configured; remote access unverified"
                      if ready else "; ".join(missing))
        else:
            ready = False
            reason = "unsupported model provider"
        rows[role] = {
            "registered_backend": backend_id,
            "kind": declaration.kind,
            "provider": provider,
            "ready_local": bool(ready),
            "reason": reason,
        }
    return {
        "status": "READY_LOCAL" if all(r["ready_local"] for r in rows.values())
                  else "BLOCKED_LOCAL",
        "roles": rows,
        "provider_invoked": False,
        "brain_invoked": False,
        "remote_health_verified": False,
    }

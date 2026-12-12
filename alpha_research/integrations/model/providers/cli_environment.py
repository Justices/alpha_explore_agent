"""Explicit process environment policy for CLI model providers.

Only provider-owned variables are copied. Claude can reuse the selected
provider in its existing user settings without loading executable settings.
Credentials stay in the child environment and never enter research state.
"""

import json
import os
from pathlib import Path

from alpha_research.integrations.model.providers.executable import CliModelError

_CLI_ENVIRONMENT = {
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "CODEX_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_STATE_HOME",
    "LANG",
    "LC_ALL",
}

_CLAUDE_ENVIRONMENT = {
    "CLAUDE_CODE_GIT_BASH_PATH",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL",
}


_CLAUDE_ROUTE = {
    "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
}
_CLAUDE_PROVIDER_SETTINGS = _CLAUDE_ENVIRONMENT - {"CLAUDE_CODE_GIT_BASH_PATH"}


def _claude_user_settings(environ):
    """Read only the existing Claude settings; never execute helpers or hooks."""
    values = {key.upper(): value for key, value in environ.items()}
    home = (values.get("USERPROFILE") or values.get("HOME") if os.name == "nt"
            else values.get("HOME") or values.get("USERPROFILE"))
    if not home:
        return {}
    path = Path(home) / ".claude" / "settings.json"
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("oversized settings")
        settings = json.loads(raw)
        if not isinstance(settings, dict) or not isinstance(settings.get("env", {}), dict):
            raise ValueError("invalid settings shape")
        selected = {}
        for key, value in settings.get("env", {}).items():
            if key in _CLAUDE_PROVIDER_SETTINGS:
                if not isinstance(value, str) or "\0" in value:
                    raise ValueError("invalid provider setting")
                selected[key] = value
        # Top-level model is also maintained by CC Switch.
        model = settings.get("model")
        if isinstance(model, str) and model.strip() and "\0" not in model:
            selected.setdefault("ANTHROPIC_MODEL", model)
        return selected
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, UnicodeError, RecursionError):
        # Do not disclose the file contents or silently route to another backend.
        raise CliModelError("CLAUDE_USER_SETTINGS_UNREADABLE") from None


def resolve_cli_environment(provider, environ):
    allowed = _CLI_ENVIRONMENT | (_CLAUDE_ENVIRONMENT if provider == "claude_cli" else set())
    result = {key: value for key, value in environ.items() if key.upper() in allowed}
    if provider != "claude_cli":
        return result
    selected = _claude_user_settings(environ)
    if _CLAUDE_ROUTE.intersection(selected):
        # An explicitly selected provider is atomic. Never pair its endpoint
        # with credentials/model overrides left over from another Shell route.
        result = {key: value for key, value in result.items()
                  if key.upper() not in _CLAUDE_PROVIDER_SETTINGS}
        result.update(selected)
    elif not any(key.upper() in _CLAUDE_ROUTE and value.strip()
                 for key, value in result.items()):
        # Native login with user-selected model; Shell-only routes stay intact.
        for key, value in selected.items():
            if not any(existing.upper() == key for existing in result):
                result[key] = value
    return result


def claude_endpoint_configuration(environ):
    """Return a fixed local diagnostic, not credentials, URL or remote proof."""
    values = {key.upper(): value for key, value in environ.items()}
    endpoint = bool(values.get("ANTHROPIC_BASE_URL", "").strip())
    has_auth = any(values.get(key, "").strip()
                   for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"))
    if endpoint:
        return "CUSTOM_ENDPOINT_CONFIGURED" if has_auth else "CUSTOM_ENDPOINT_MISSING_AUTH"
    if has_auth:
        return "API_AUTH_CONFIGURED"
    if values.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip():
        return "OAUTH_TOKEN_CONFIGURED"
    return "CLI_LOGIN_UNVERIFIED"

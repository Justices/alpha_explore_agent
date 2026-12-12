"""Explicit process environment policy for CLI model providers.

Only provider-owned variables are copied. Credentials are consumed from the
parent environment at invocation time and never stored in research state.
"""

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


def resolve_cli_environment(provider, environ):
    allowed = _CLI_ENVIRONMENT | (_CLAUDE_ENVIRONMENT if provider == "claude_cli" else set())
    return {key: value for key, value in environ.items() if key.upper() in allowed}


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

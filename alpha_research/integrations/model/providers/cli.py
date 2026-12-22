"""Run local CLI model tools and normalize their decision envelopes."""

from alpha_research.agents.model_contracts import ProviderReceipt, ProviderResponse

import json
import math
import re
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID


from alpha_research.integrations.model.providers.executable import CliModelError
from alpha_research.integrations.model.providers.executable import (
    resolve_cli_executable,
)
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.json import decode_decision
from alpha_research.integrations.model.prompt_layout import render_prompt, prompt_metadata
from alpha_research.observability import get_logger, failure_detail
from alpha_research.integrations.model.providers.cli_environment import (
    resolve_cli_environment, claude_endpoint_configuration,
)

logger = get_logger(__name__)


CLI_COMMANDS = {
    "codex_cli": "codex",
    "claude_cli": "claude",
}


def _diagnostic_tail(value):
    if isinstance(value, bytes):
        return value[-65536:].decode("utf-8", errors="replace")
    return value[-65536:] if isinstance(value, str) else ""


def _cli_failure_text(stdout):
    """Prefer the final CLI error event. Decision text is not an error signal."""
    plain = []
    last_error = ""
    for line in _diagnostic_tail(stdout).splitlines():
        if not line.lstrip().startswith("{"):
            plain.append(line)
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind in ("turn.failed", "error") or (kind is None and "error" in event):
            detail = event.get("error", event)
            if isinstance(detail, dict):
                detail = " ".join(detail[key] for key in ("code", "type", "message")
                                  if isinstance(detail.get(key), str))
            if isinstance(detail, str) and detail.strip():
                last_error = detail
        elif kind == "result" and event.get("is_error") and isinstance(event.get("result"), str):
            last_error = event["result"]
    return last_error or "\n".join(plain)


def _cli_failure_kind(stderr, stdout):
    """Classify provider failures locally; never emit raw provider output."""
    return (_classify_failure(_cli_failure_text(stdout))
            or _classify_failure(_diagnostic_tail(stderr)) or "CLI_EXIT_UNCLASSIFIED")


def _classify_failure(message):
    message = message.casefold()
    for markers, kind in (
        (("claude_code_git_bash_path", "requires git-bash", "requires git bash",
          "git bash not found", "git-bash not found"), "GIT_BASH_UNAVAILABLE"),
        (("not logged in", "please run /login", "please run claude auth login",
          "authentication failed", "invalid api key", "invalid_api_key",
          "authentication_error", "unexpected status 401"), "AUTHENTICATION_REQUIRED_OR_FAILED"),
        (("unknown option", "unknown argument", "unrecognized option",
          "unrecognized arguments"), "CLI_ARGUMENT_UNSUPPORTED"),
        (("rate_limit_error", "rate limit exceeded", "rate_limit_exceeded", "hit your limit",
          "hit your usage limit", "usage_limit_reached", "unexpected status 429",
          "overloaded_error"), "PROVIDER_LIMIT_OR_OVERLOAD"),
        (("unexpected status 500", "unexpected status 502", "unexpected status 503",
          "unexpected status 504"), "PROVIDER_SERVICE_ERROR"),
        (("stream disconnected before completion", "stream closed before response.completed"),
         "STREAM_INTERRUPTED"),
        (("certificate verify failed", "self signed certificate", "econnrefused",
          "econnreset", "enotfound", "unable to connect", "network error",
          "error sending request for url", "connection reset by peer"),
         "NETWORK_OR_TLS_FAILURE"),
    ):
        if any(marker in message for marker in markers):
            return kind
    return None


def _command(
    provider, executable, prompt
):
    if provider == "claude_cli":
        return [
            executable,
            "--print",
            "--output-format",
            "json",
            "--no-session-persistence",
            "--setting-sources",
            "",
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--tools",
            "",
        ], prompt
    command = [executable, "-a", "never", "exec", "--sandbox", "read-only"]
    command.extend(["--json", "--ignore-user-config", "--skip-git-repo-check"])
    command.append("--ephemeral")
    return command, prompt


def _thread_from_output(stdout):
    if isinstance(stdout, bytes):
        stdout = stdout.decode("utf-8", errors="replace")
    for line in (stdout or "").splitlines():
        try:
            event = json.loads(line)
            if event.get("type") == "thread.started":
                thread_id = event["thread_id"]
                if str(UUID(thread_id)) == thread_id:
                    return thread_id
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return None


def _response(provider, stdout):
    if provider == "claude_cli":
        result = json.loads(stdout)
        if (
            result["type"] != "result"
            or result["subtype"] != "success"
            or result.get("is_error")
        ):
            raise CliModelError("Claude CLI did not complete a decision")
        return result["result"], result.get("usage"), result.get("model")
    events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
    (completed,) = [event for event in events if event.get("type") == "turn.completed"]
    messages = [
        event["item"]["text"]
        for event in events
        if event.get("type") == "item.completed"
        and event["item"].get("type") == "agent_message"
    ]
    return messages[-1] if messages else "", completed.get("usage"), completed.get("model")


class LocalCliModelTool:
    def __init__(self, config, environ):
        self.config = config
        self.environ = environ

    def invoke(self, prompt):
        # Each request carries its frozen context. The reservation and receipt are
        # the sole source of call identity, accounting and retry decisions.
        provider = self.config["provider"]
        if provider not in CLI_COMMANDS:
            raise CliModelError(f"unsupported CLI runtime: {provider}")
        name = self.config.get("executable") or CLI_COMMANDS[provider]
        if not isinstance(name, str):
            raise CliModelError("local model executable must be a path or program name")
        timeout = self.config.get("timeout_seconds", 180)
        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise CliModelError("local model timeout must be positive")
        model = self.config.get("model")
        if model is not None and (not isinstance(model, str) or not model.strip()):
            raise CliModelError("local model name must be nonempty")
        try:
            env = resolve_cli_environment(provider, self.environ)
        except CliModelError:
            logger.error("CLI runtime unavailable provider=%s reason=CLAUDE_USER_SETTINGS_UNREADABLE", provider)
            raise
        if provider == "claude_cli":
            route = claude_endpoint_configuration(env)
            if route == "CUSTOM_ENDPOINT_MISSING_AUTH":
                logger.error("CLI runtime unavailable provider=%s reason=%s", provider, route)
                raise CliModelError("Claude custom endpoint requires ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN")
            logger.info("Claude CLI authentication configuration mode=%s (remote unverified)", route)
        try:
            executable = resolve_cli_executable(provider, name, env)
        except CliModelError:
            logger.error("CLI runtime unavailable provider=%s reason=EXECUTABLE_UNAVAILABLE", provider)
            raise
        try:
            with TemporaryDirectory(
                prefix="alpha-model-", ignore_cleanup_errors=True
            ) as directory:
                workspace = Path(directory)
                args, stdin = _command(provider, executable, prompt)
                if model:
                    args.extend(["--model", model])
                if provider == "codex_cli":
                    args.append("-")
                process = subprocess.run(
                    args,
                    input=stdin,
                    cwd=workspace,
                    env=env,
                    encoding="utf-8",
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=timeout,
                )
        except subprocess.TimeoutExpired as exc:
            logger.error("CLI runtime failed provider=%s reason=TIMEOUT timeout_s=%s", provider, timeout)
            raise CliModelError(f"{provider} timed out", reason="TIMEOUT") from exc
        except (OSError, UnicodeError) as exc:
            logger.error("CLI runtime failed provider=%s reason=EXECUTION_ERROR error=%s",
                         provider, failure_detail(exc))
            raise CliModelError(f"{provider} could not execute") from exc
        thread_id = _thread_from_output(process.stdout) if provider == "codex_cli" else None
        if process.returncode:
            reason = _cli_failure_kind(getattr(process, "stderr", None), process.stdout)
            logger.error("CLI runtime failed provider=%s exit_code=%s reason=%s",
                         provider, process.returncode, reason)
            raise CliModelError(f"{provider} exited with code {process.returncode} ({reason})",
                                reason=reason, exit_code=process.returncode)
        try:
            message, usage, reported_model = _response(provider, process.stdout)
            return message, usage, reported_model, thread_id
        except (AttributeError, KeyError, IndexError, ValueError, TypeError) as exc:
            logger.error("CLI runtime failed provider=%s reason=INVALID_DECISION_ENVELOPE error=%s",
                         provider, failure_detail(exc))
            raise CliModelError(
                f"{provider} returned an invalid decision envelope"
            ) from exc


class CliModelProvider:
    def __init__(self, config, *, tool):
        self.config = dict(config)
        self.tool = tool

    def complete(self, invocation):
        task, context = invocation.task, invocation.context
        prompt = render_prompt(task, context, forbid_tools=True)
        try:
            message, usage, model, thread_id = self.tool.invoke(prompt)
        except CliModelError as exc:
            raise ModelError(str(exc), reason=exc.reason, exit_code=exc.exit_code) from exc
        receipt = ProviderReceipt.capture(
            model=model, usage=usage, response_text=message, thread_id=thread_id,
            request_metadata=prompt_metadata(prompt)
        )
        stage = "JSON_DECODE"
        try:
            # A CLI continuation fragment is not a complete decision, even if
            # a fenced object happens to be present. Never strip this marker
            # and pretend the interrupted call completed.
            if (self.config.get("provider") == "claude_cli"
                    and isinstance(message, str)
                    and re.search(r"(?m)^<system-reminder>\s*Output token limit hit\.", message)):
                stage = "OUTPUT_TOKEN_LIMIT"
                raise ValueError("Claude output token limit reached")
            result = decode_decision(message)
            stage = "DECISION_NOT_OBJECT"
            if not isinstance(result, dict):
                raise ValueError("model decision must be a JSON object")
            stage = "DECISION_SERIALIZATION"
            return ProviderResponse.create(result, receipt=receipt)
        except Exception as exc:
            # Never expose response text or arbitrary decoder messages. The
            # original receipt and usage still belong to the failed call.
            if stage == "JSON_DECODE":
                reason = ("EMPTY_RESPONSE" if isinstance(message, str) and not message.strip()
                          else "INVALID_JSON_SYNTAX" if isinstance(exc, json.JSONDecodeError)
                          else "INVALID_JSON_INPUT")
            else:
                reason = stage
            logger.error(
                "CLI decision rejected provider=%s reason=%s response_chars=%s "
                "json_line=%s json_column=%s json_position=%s error=%s",
                self.config.get("provider"), reason,
                len(message) if isinstance(message, str) else None,
                exc.lineno if isinstance(exc, json.JSONDecodeError) else None,
                exc.colno if isinstance(exc, json.JSONDecodeError) else None,
                exc.pos if isinstance(exc, json.JSONDecodeError) else None,
                type(exc).__name__,
            )
            raise ModelError(
                ("local CLI returned an invalid JSON decision (OUTPUT_TOKEN_LIMIT)"
                 if reason == "OUTPUT_TOKEN_LIMIT" else "local CLI returned an invalid JSON decision"),
                receipt=receipt
            ) from exc

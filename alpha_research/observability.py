"""One process-local logging policy. Diagnostic logs are not research evidence."""

import json
import logging
import os
import re
import sys
import traceback
from contextlib import contextmanager
from contextvars import ContextVar
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_LEVEL_ENV = "ALPHA_LOG_LEVEL"
WIRE_ENV = "ALPHA_RUNTIME_LOG_WIRE"
WIRE_PREFIX = "@ALPHA_RUNTIME_LOG@"
MAX_WIRE_BYTES = 32768
_ROOT = logging.getLogger("alpha_runtime")
_ROOT.propagate = False
_ROOT.addHandler(logging.NullHandler())
_context = ContextVar("alpha_runtime_log_context", default={})
_FIELDS = ("task_id", "launch_id", "workflow")
_ENV_FIELDS = {
    "task_id": "ALPHA_RESEARCH_TASK_ID",
    "launch_id": "ALPHA_RESEARCH_TASK_LAUNCH_ID",
    "workflow": "ALPHA_RESEARCH_WORKFLOW",
}
_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_SENSITIVE = re.compile(
    r"(?i)\b(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|secret|token)\b"
    r"['\"]?\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^,\s;}]+)"
)
_HEADERS = re.compile(r"(?i)\b(?:authorization|proxy-authorization|cookie|set-cookie)\b['\"]?\s*[:=][^\r\n]*")
_BEARER = re.compile(r"(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9+/_.=-]+")
_KEY = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}")
_MODULE = re.compile(r"^(?:alpha_research|workbench)(?:\.[A-Za-z0-9_]+)*$")
_SECRET_NAME = re.compile(r"(?:API_KEY|PASSWORD|PASSWD|SECRET|TOKEN|ACCESS_KEY|PRIVATE_KEY)$", re.I)


def redact_text(value):
    """Defense in depth for safe, application-authored diagnostic text.

    Callers must not pass request bodies, model prompts/responses, provider
    exceptions, headers, raw subprocess output, or credentials to the logger.
    """
    if not isinstance(value, str):
        value = str(value)
    for name, secret in os.environ.copy().items():
        if _SECRET_NAME.search(name) and len(secret) >= 4:
            value = value.replace(secret, "[REDACTED]")
    value = _HEADERS.sub("[REDACTED HEADER]", value)
    value = _SENSITIVE.sub("[REDACTED SECRET]", value)
    value = _BEARER.sub("[REDACTED AUTH]", value)
    value = _KEY.sub("[REDACTED KEY]", value)
    # Logs are single-line; control characters cannot fabricate log entries.
    value = "".join(ch if ch.isprintable() else " " for ch in value)
    return value[:1800]


def failure_detail(exc):
    """Only exception type and code location, never its untrusted message."""
    if exc is None:
        return "unknown"
    frames = traceback.extract_tb(exc.__traceback__)
    if frames:
        frame = frames[-1]
        return f"{type(exc).__name__} at {Path(frame.filename).name}:{frame.lineno}"
    return type(exc).__name__


def get_logger(module):
    return logging.getLogger("alpha_runtime." + module)


@contextmanager
def log_context(**values):
    token = _context.set({**_context.get(), **{k: v for k, v in values.items() if k in _FIELDS}})
    try:
        yield
    finally:
        _context.reset(token)


def bind_log_context(callback):
    """Carry only diagnostic context into a new worker, not business contextvars."""
    captured = dict(_context.get())

    def invoke(*args, **kwargs):
        with log_context(**captured):
            return callback(*args, **kwargs)

    return invoke


class _SafeContext(logging.Filter):
    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:
            message = "unreadable log message"
        if record.exc_info:
            message += " error=" + failure_detail(record.exc_info[1])
        record.msg, record.args = redact_text(message), ()
        record.exc_info = record.exc_text = record.stack_info = None
        context = _context.get()
        for field in _FIELDS:
            value = getattr(record, field, None) or context.get(field) or os.environ.get(_ENV_FIELDS[field])
            setattr(record, field, redact_text(value)[:128] if value else "-")
        record.source_pid = getattr(record, "source_pid", record.process)
        record.source_thread = redact_text(getattr(record, "source_thread", record.threadName))[:100]
        record.source_module = record.name.removeprefix("alpha_runtime.")
        return True


class _ConsoleHandler(logging.StreamHandler):
    def handleError(self, record):
        # An unavailable console must not change the research outcome.
        pass


class _FileHandler(RotatingFileHandler):
    def handleError(self, record):
        # Do not print raw handler errors or recursively log.
        pass


class _WireFormatter(logging.Formatter):
    def format(self, record):
        return WIRE_PREFIX + json.dumps(
            {
                "level": record.levelname,
                "module": record.source_module,
                "message": record.getMessage(),
                "pid": record.source_pid,
                "thread": record.source_thread,
            },
            ensure_ascii=True,
            separators=(",", ":"),
        )


def _human_formatter():
    return logging.Formatter(
        "%(asctime)s %(levelname)-8s [%(source_module)s] "
        "pid=%(source_pid)s thread=%(source_thread)s task=%(task_id)s "
        "launch=%(launch_id)s workflow=%(workflow)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _attach(handler, formatter):
    handler.addFilter(_SafeContext())
    handler.setFormatter(formatter)
    _ROOT.addHandler(handler)


def configure_logging(*, log_path=None, wire=False, stream=None, level=None):
    """Configure only our logger namespace, once at each process entrypoint.

    A service owns its rotating file; child processes forward records over a
    dedicated diagnostic stream. No rotating file has multiple process owners.
    CLI stdout remains machine-readable JSON.
    """
    selected = str(level or os.environ.get(LOG_LEVEL_ENV, "INFO")).upper()
    if selected not in _LEVELS:
        selected = "INFO"
    for handler in tuple(_ROOT.handlers):
        _ROOT.removeHandler(handler)
        handler.close()
    _ROOT.setLevel(selected)
    _attach(_ConsoleHandler(sys.stderr if stream is None else stream),
            _WireFormatter() if wire else _human_formatter())
    if log_path is not None:
        path = Path(log_path)
        try:
            if any(p.is_symlink() for p in (path, *path.parents)):
                raise ValueError("unsafe log path")
            path.parent.mkdir(parents=True, exist_ok=True)
            _attach(_FileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=5,
                                 encoding="utf-8", errors="backslashreplace"),
                    _human_formatter())
        except (OSError, ValueError) as exc:
            get_logger(__name__).warning("运行日志文件不可用，仅输出控制台 error=%s", failure_detail(exc))


def forward_child_record(raw, *, task_id, launch_id, workflow):
    """Accept only application diagnostic frames; never echo arbitrary stderr."""
    prefix = WIRE_PREFIX.encode("ascii")
    if len(raw) > MAX_WIRE_BYTES or not raw.startswith(prefix):
        return False
    try:
        row = json.loads(raw[len(prefix):].decode("ascii"))
        if (not isinstance(row, dict)
                or set(row) != {"level", "module", "message", "pid", "thread"}
                or row["level"] not in _LEVELS
                or not isinstance(row["module"], str)
                or len(row["module"]) > 160
                or not _MODULE.fullmatch(row["module"])
                or type(row["pid"]) is not int or row["pid"] <= 0
                or not isinstance(row["thread"], str)
                or not isinstance(row["message"], str)
                or len(row["message"]) > 1800):
            return False
    except (ValueError, TypeError, UnicodeError, RecursionError):
        return False
    get_logger(row["module"]).log(
        getattr(logging, row["level"]), "%s", redact_text(row["message"]),
        extra={"task_id": task_id, "launch_id": launch_id, "workflow": workflow,
               "source_pid": row["pid"], "source_thread": row["thread"]},
    )
    return True

"""Optional launch progress for the Workbench. Callers supply safe text only."""

from datetime import datetime
import json
import os
from pathlib import Path
from contextlib import contextmanager
from contextvars import ContextVar

from alpha_research.observability import get_logger, redact_text, failure_detail

logger = get_logger(__name__)


PROGRESS_ENV = "ALPHA_RESEARCH_PROGRESS_FILE"
_progress_path = ContextVar("research_progress_path", default=None)


@contextmanager
def progress_destination(path):
    token = _progress_path.set(path)
    try:
        yield
    finally:
        _progress_path.reset(token)


def write_progress(message, path=None):
    message = redact_text(message)
    logger.info("%s", message)
    path = path or _progress_path.get() or os.environ.get(PROGRESS_ENV)
    if not path:
        return
    event = {"time": datetime.now().astimezone().isoformat(timespec="seconds"),
             "message": message}
    try:
        with Path(path).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError as exc:
        # An unavailable log must never change a platform operation's outcome.
        logger.warning("进度事件文件不可写 error=%s", failure_detail(exc))

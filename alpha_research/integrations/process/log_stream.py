"""Drain child diagnostics concurrently without exposing raw provider output."""

from contextlib import contextmanager
import os
import subprocess
from threading import Thread

from alpha_research.observability import MAX_WIRE_BYTES, forward_child_record, get_logger, failure_detail

logger = get_logger(__name__)


def _drain(fd, context):
    pending = b""
    oversized = False
    rejected = 0
    try:
        while chunk := os.read(fd, 4096):
            parts = chunk.split(b"\n")
            for index, part in enumerate(parts):
                complete = index < len(parts) - 1
                if not oversized:
                    if len(pending) + len(part) > MAX_WIRE_BYTES:
                        oversized = True
                        pending = b""
                    else:
                        pending += part
                if complete:
                    if oversized or not forward_child_record(pending.rstrip(b"\r"), **context):
                        rejected += 1
                    pending, oversized = b"", False
        if oversized or pending:
            if oversized or not forward_child_record(pending.rstrip(b"\r"), **context):
                rejected += 1
    except (OSError, ValueError) as exc:
        logger.warning("子进程日志读取中断 error=%s", failure_detail(exc), extra=context)
    finally:
        os.close(fd)
        if rejected:
            logger.warning("已抑制未结构化子进程诊断 lines=%s（可能含敏感信息）",
                           rejected, extra=context)


@contextmanager
def child_log_stream(*, task_id, launch_id, workflow):
    """Keep subprocess.run semantics and continuously drain a bounded OS pipe.

    The writer is inherited as stderr by the managed child, not stdout.
    The reader owns its descriptor and does not hold task/scheduler locks.
    """
    context = dict(task_id=task_id, launch_id=launch_id, workflow=workflow)
    try:
        read_fd, write_fd = os.pipe()
    except OSError as exc:
        logger.warning("子进程日志通道不可用 error=%s", failure_detail(exc), extra=context)
        yield subprocess.DEVNULL
        return
    writer = os.fdopen(write_fd, "wb", buffering=0)
    thread = Thread(target=_drain, args=(read_fd, context), daemon=True,
                    name="research-log-" + launch_id[:8])
    try:
        thread.start()
    except RuntimeError as exc:
        writer.close()
        os.close(read_fd)
        logger.warning("子进程日志线程不可用 error=%s", failure_detail(exc), extra=context)
        yield subprocess.DEVNULL
        return
    try:
        yield writer
    finally:
        writer.close()
        thread.join(timeout=2)
        if thread.is_alive():
            logger.warning("子进程诊断通道仍在排空", extra=context)

"""Read original requests or settle recorded dispositions without a dispatch capability."""

import re

from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.domain.tasks import task_display_name


def current_task(reader, task_id, *, launch_id=None, revision=None):
    row = reader.inspect(task_id)
    if ((launch_id is not None and row["launch_id"] != launch_id)
            or (revision is not None and row["revision"] != revision)):
        raise TaskStorageError("TASK_CHANGED")
    return row


class TaskControls:
    """Control a checked launch without a dispatch, account or model dependency."""

    def __init__(self, reader, writer, revoke=None):
        self._reader, self._writer = reader, writer
        self._revoke = revoke

    def rename_task(self, task_id, name, **expected):
        return self._writer.rename(current_task(self._reader, task_id, **expected), task_display_name(name))

    def stop(self, task_id, **expected):
        original = current_task(self._reader, task_id, **expected)
        try:
            stopped = self._writer.stop(original, reason="user requested stop")
        except TaskStorageError as exc:
            if self._revoke and exc.code in {"COMMIT_UNKNOWN", "DATABASE_COMMIT_UNKNOWN", "DATABASE_UNAVAILABLE"}:
                self._revoke(original)
            raise
        if self._revoke:
            self._revoke(original)
        return stopped

class TaskObservation:
    def __init__(self, reader, observe=None):
        self.reader = reader
        self._observe = observe

    def reconcile(self, task_id, *, workflow=None, **expected):
        row = current_task(self.reader, task_id, **expected)
        if workflow and row["workflow"] != workflow:
            raise ValueError("Workflow mismatch")
        if row["mode"] == "profile":
            return dict(row, model_usage=self.reader.model_totals(task_id))
        if (not row.get("closed_at") or row["contract_version"] != RESEARCH_CONTRACT_VERSION
                or not self.reader.capacity()["reconciled"] or self._observe is None):
            return dict(row, **self.reader.recovery(row), observation_status="RESTRICTED")
        return dict(row, **self._observe(row))


class TaskDispositions:
    def __init__(self, reader, dispose, settle):
        self.reader = reader
        self._dispose = dispose
        self._settle = settle

    def dispose(self, request):
        if self._dispose is None:
            raise TaskStorageError("DATABASE_ACCESS_DENIED")
        refuse_inline_secrets(request)
        op = request.get("operation_id")
        if not isinstance(op, str) or not re.fullmatch("[0-9a-f]{32}", op):
            raise TaskStorageError("PRECONDITION_REQUIRED")
        receipt = self._dispose(request)
        if receipt.get("new_disposition") and self._settle:
            try:
                row = current_task(self.reader, request["task_id"], launch_id=request["launch_id"], revision=request["revision"])
                return self._settle_receipt(row, receipt)
            except TaskStorageError as exc:
                receipt["pending_settlement"] = exc.code
        return receipt

    def _settle_receipt(self, snapshot, receipt):
        op = receipt["operation_id"]
        outcome = self._settle(dict(snapshot, disposition_operation_id=op))
        current = self.reader.disposition(snapshot["task_id"], op)
        if current.get("status") == "DELETED":
            return current
        return dict(receipt, settlement=outcome, current_batch=current["current_batch"],
                    pending_settlement=current["pending_settlement"])

    def settle_batch(self, task_id, operation_id):
        """Explicitly finish one recorded disposition, without repeating its original mutation."""
        if self._dispose is None or self._settle is None:
            raise TaskStorageError("DATABASE_ACCESS_DENIED")
        receipt = self.reader.disposition(task_id, operation_id)
        if not receipt.get("pending_settlement"):
            return receipt
        return self._settle_receipt(self.reader.inspect(task_id), receipt)

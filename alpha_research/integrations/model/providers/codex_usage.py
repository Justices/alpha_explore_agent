"""Durable per-call deltas for Codex CLI's cumulative thread counters."""
import re
from pathlib import Path
from uuid import UUID

from alpha_research.integrations.model.evidence import check_trusted_path, read_trusted_json
from alpha_research.integrations.model.providers.executable import CliModelError
from alpha_research.state.sealed import is_sealed_state, write_sealed_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state.filesystem import LocalFileSystem


class CodexUsageJournal:
    KEYS = ("input_tokens", "output_tokens")

    def __init__(self, thread_path):
        self.path = LocalFileSystem.resolve(thread_path).with_name("usage.json")

    def lease(self):
        check_trusted_path(self.path, label="Codex usage journal")
        return SingleWriterLock(self.path.with_suffix(".lock"))

    @staticmethod
    def _call_id(value):
        if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{32}", value) is None:
            raise CliModelError("Codex usage needs a stable call ID")

    @classmethod
    def _counts(cls, usage):
        if not isinstance(usage, dict):
            raise CliModelError("Codex cumulative usage unavailable")
        result = {key: usage.get(key) for key in cls.KEYS}
        if any(
            type(value) is not int or value < 0
            for value in result.values()
        ):
            raise CliModelError("Codex cumulative usage incomplete or invalid")
        return result

    @classmethod
    def _delta(cls, previous, current):
        result = {}
        for key in cls.KEYS:
            value, prior = current.get(key), previous.get(key)
            if value is None or (previous and prior is None):
                result[key] = None
            else:
                result[key] = value - (prior or 0)
                if result[key] < 0:
                    raise CliModelError("Codex cumulative counter decreased; reconciliation required")
        return result

    def _load(self):
        try:
            state = read_trusted_json(self.path, label="Codex usage journal")
        except FileNotFoundError:
            return None
        if (not isinstance(state, dict) or not is_sealed_state(state)
                or state.get("schema_version") != 1 or not isinstance(state.get("calls"), list)):
            raise CliModelError("Codex usage journal invalid; reconciliation required")
        try:
            if str(UUID(state["thread_id"])) != state["thread_id"]:
                raise ValueError()
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise CliModelError("Codex usage thread identity invalid") from exc
        previous = state.get("imported_baseline", {})
        if previous:
            previous = self._counts(previous)
        seen = set()
        for row in state["calls"]:
            if not isinstance(row, dict):
                raise CliModelError("Codex usage call invalid")
            self._call_id(row.get("call_id"))
            current = self._counts(row.get("cumulative"))
            if (row["call_id"] in seen or row.get("previous") != previous
                    or row.get("delta") != self._delta(previous, current)):
                raise CliModelError("Codex usage chain invalid; reconciliation required")
            seen.add(row["call_id"])
            previous = current
        return state

    def before_call(self, thread_id, call_id):
        self._call_id(call_id)
        state = self._load()
        if state is None:
            if thread_id is not None:
                raise CliModelError("Codex resumed thread has no usage baseline; reconciliation required")
            return {}
        if state["thread_id"] != thread_id:
            raise CliModelError("Codex usage belongs to a different thread")
        if state.get("blocked_call"):
            raise CliModelError("Codex usage observation requires reconciliation")
        if any(row["call_id"] == call_id for row in state["calls"]):
            raise CliModelError("Codex call usage already recorded; reconcile saved response")
        return (state["calls"][-1]["cumulative"] if state["calls"]
                else state.get("imported_baseline", {}))

    def record(self, call_id, thread_id, previous, usage):
        self._call_id(call_id)
        state = self._load() or {"schema_version": 1, "thread_id": thread_id, "calls": []}
        expected = self.before_call(thread_id, call_id) if LocalFileSystem.path(self.path).exists() else {}
        if state.get("thread_id") != thread_id or expected != previous:
            raise CliModelError("Codex usage baseline changed during call")
        try:
            current = self._counts(usage)
            delta = self._delta(previous, current)
        except CliModelError:
            state["blocked_call"] = call_id
            write_sealed_json(self.path, state)
            raise
        state["calls"].append({"call_id": call_id, "previous": previous,
                               "cumulative": current, "delta": delta,
                               "reported_usage": dict(usage)})
        write_sealed_json(self.path, state)
        return delta

    def evidence(self, call_id):
        state = self._load()
        row = next(row for row in state["calls"] if row["call_id"] == call_id)
        return {"schema_version": 1, "basis": "codex_thread_cumulative_delta",
                "thread_id": state["thread_id"], **row}

    def import_baseline(self, thread_id, cumulative, *, correction_id):
        """Explicit verified legacy import; never infer a missing baseline."""
        counts = self._counts(cumulative)
        if any(value is None for value in counts.values()):
            raise CliModelError("legacy Codex baseline requires complete usage evidence")
        if not isinstance(correction_id, str) or re.fullmatch(r"[0-9a-f]{64}", correction_id) is None:
            raise CliModelError("legacy Codex baseline requires correction evidence")
        state = self._load()
        if state is not None:
            if (state["thread_id"] == thread_id and state.get("imported_baseline") == counts
                    and state.get("correction_id") == correction_id):
                return
            raise CliModelError("Codex usage baseline already exists with different evidence")
        write_sealed_json(self.path, {"schema_version": 1, "thread_id": thread_id,
                          "calls": [], "imported_baseline": counts, "correction_id": correction_id})

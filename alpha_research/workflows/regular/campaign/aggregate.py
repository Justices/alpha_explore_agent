"""Campaign scheduling and batch budget transitions, without file or platform I/O."""
from copy import deepcopy
from collections import Counter

from alpha_research.workflows.regular.campaign.contracts import _now


class RegularCampaign:
    def __init__(self, record):
        self.record = deepcopy(record)
        self.items = self.record["items"]
        self.request = self.record["request"]
        self.attempt_limit = self.record["budget"]["limits"]["batches"]
        self.continuous = self.record.get("continuous") is True and self.request["max_batches"] is None
        continuation = self.record.get("continuation", {})
        if self.continuous:
            if self.attempt_limit is not None or not isinstance(continuation.get("schedule"), list):
                raise ValueError("continuous Campaign schedule is missing")
            self.attempt_limit = len(continuation["schedule"])
        if type(self.attempt_limit) is not int or self.attempt_limit < 1:
            raise ValueError("Campaign batch limit must be positive")
        used = self.record["budget"]["used"]["batches"]
        reserved = self.record["budget"]["reserved"]["batches"]
        if type(used) is not int or not 0 <= used <= self.attempt_limit:
            raise ValueError("Campaign consumed budget is invalid")
        pending = self.record.get("pending_batches", [])
        running = self.record.get("running_batches", [])
        if not isinstance(running, list):
            raise ValueError("Campaign running reservations are invalid")
        held = self.record.get("held_attempts", [])
        if (not isinstance(held, list) or any(type(n) is not int for n in held)
                or len(held) != len(set(held))):
            raise ValueError("invalid deferred Campaign schedule")
        if (not isinstance(pending, list) or type(reserved) is not int or reserved < 0
                or reserved != len(pending) + len(running) + int(self.record.get("active_item") is not None)
                or used + reserved + len(held) > self.attempt_limit
                or any(not 1 <= n <= used + reserved + len(held) for n in held)):
            raise ValueError("Campaign reservation is invalid")
        by_dataset = {}
        for index, item in enumerate(self.items):
            by_dataset.setdefault(item["dataset_id"], []).append(index)
        limit = self.request["max_batches"]
        self.schedule = (list(range(len(self.items))) if limit is None else [
            indices[round_number % len(indices)]
            for round_number in range(limit) for indices in by_dataset.values()
        ])[:self.attempt_limit]
        if self.continuous:
            initial = continuation.get("initial_batch_limit")
            if initial != len(self.items):
                raise ValueError("continuous Campaign initial coverage changed")
            self.schedule = list(range(initial))
            counts = {dataset: len(indices) for dataset, indices in by_dataset.items()}
            while len(self.schedule) < self.attempt_limit:
                for dataset, indices in by_dataset.items():
                    self.schedule.append(indices[counts[dataset] % len(indices)])
                    counts[dataset] += 1
            if self.schedule != continuation["schedule"]:
                raise ValueError("continuous Campaign scheduling order changed")
        if len(self.schedule) != self.attempt_limit:
            raise ValueError("Campaign schedule does not cover its budget")
        self.last_attempt = {self.items[index]["dataset_id"]: attempt
                             for attempt, index in enumerate(self.schedule, start=1)}
        attempts = set(held)
        if attempts.intersection(row.get("attempt") for row in
                                 self.record.get("completed", []) + self.record.get("failures", [])):
            raise ValueError("a completed Campaign attempt cannot be held")
        completed = {row.get("attempt") for row in
                     self.record.get("completed", []) + self.record.get("failures", [])}
        datasets = set()
        for entry in running:
            attempt = entry.get("attempt") if isinstance(entry, dict) else None
            if (type(attempt) is not int or not 1 <= attempt <= self.started_count
                    or attempt in attempts or attempt in completed
                    or type(entry.get("item_index")) is not int
                    or entry["item_index"] != self.schedule[attempt - 1]
                    or not isinstance(entry.get("started_at"), str) or not entry["started_at"]
                    or ("batch_dir" in entry and (not isinstance(entry["batch_dir"], str)
                                                 or not entry["batch_dir"]))):
                raise ValueError("Campaign running batch identity is invalid")
            dataset = self.items[entry["item_index"]]["dataset_id"]
            if dataset in datasets:
                raise ValueError("Dataset already has a running Campaign batch")
            datasets.add(dataset)
            attempts.add(attempt)
        for entry in pending:
            attempt = entry.get("attempt") if isinstance(entry, dict) else None
            if (type(attempt) is not int or not 1 <= attempt <= self.started_count
                    or attempt in attempts or entry.get("item_index") != self.schedule[attempt - 1]
                    or not isinstance(entry.get("batch_dir"), str) or not entry["batch_dir"]
                    or not isinstance(entry.get("started_at"), str)
                    or entry.get("recovery_code") not in {"SIMULATION_OUTCOME_UNKNOWN", "SIMULATION_READBACK_PENDING", "DATASET_RECOVERY_REQUIRED"}):
                raise ValueError("Campaign pending batch identity is invalid")
            attempts.add(attempt)
        if self.record.get("active_item") is not None:
            attempt = self.active_attempt
            if (type(attempt) is not int or not 1 <= attempt <= self.started_count
                    or attempt in attempts or self.record["active_item"] != self.schedule[attempt - 1]):
                raise ValueError("Campaign active attempt is invalid")

    def extend_schedule(self):
        """Append one Dataset round; never reinterpret an already reserved attempt."""
        if not self.continuous or self.started_count != self.attempt_limit:
            raise ValueError("only a fully started continuous schedule can advance")
        by_dataset = {}
        for index, item in enumerate(self.items):
            by_dataset.setdefault(item["dataset_id"], []).append(index)
        counts = Counter(self.items[index]["dataset_id"] for index in self.schedule)
        self.schedule.extend(indices[counts[dataset] % len(indices)] for dataset, indices in by_dataset.items())
        self.attempt_limit = len(self.schedule)
        self.record["continuation"]["schedule"] = list(self.schedule)
        self.last_attempt = {self.items[index]["dataset_id"]: attempt
                             for attempt, index in enumerate(self.schedule, 1)}

    @property
    def started_count(self):
        budget = self.record["budget"]
        # Cursor in the fixed schedule. Held positions are neither charged nor reserved.
        return budget["used"]["batches"] + budget["reserved"]["batches"] + len(self.record.get("held_attempts", []))

    def hold_next(self):
        if self.record.get("active_item") is not None or self.started_count >= self.attempt_limit:
            raise ValueError("no unstarted Campaign position to defer")
        self.record.setdefault("held_attempts", []).append(self.started_count + 1)

    def next_held(self, blocked):
        for attempt in self.record.get("held_attempts", []):
            if self.items[self.schedule[attempt - 1]]["dataset_id"] not in blocked:
                return attempt
        return None

    @property
    def active_attempt(self):
        return self.record.get("active_attempt", self.started_count)

    def settled_attempts(self):
        pending = {row["attempt"] for row in self.record.get("pending_batches", [])}
        pending.update(row["attempt"] for row in self.record.get("running_batches", []))
        pending.update(self.record.get("held_attempts", []))
        if self.record.get("active_item") is not None:
            pending.add(self.active_attempt)
        return set(range(1, self.started_count + 1)) - pending

    def dataset_ready(self, dataset_id):
        settled = self.settled_attempts()
        return all(attempt in settled for attempt, index in enumerate(self.schedule, 1)
                   if self.items[index]["dataset_id"] == dataset_id)

    def dispatch(self):
        """Transfer the active reservation without spending a second position."""
        state = self.record
        index = state.get("active_item")
        running = state.setdefault("running_batches", [])
        if index is None or any(self.items[row["item_index"]]["dataset_id"] ==
                                self.items[index]["dataset_id"] for row in running):
            raise ValueError("invalid parallel Campaign dispatch")
        entry = {"attempt": self.active_attempt, "item_index": index,
                 "started_at": state.pop("active_started_at")}
        if state.get("active_batch_ref"):
            entry["batch_dir"] = state.pop("active_batch_ref")
        running.append(entry)
        state.pop("active_attempt", None)
        state["active_item"] = None
        return entry["attempt"]

    def take_running(self, attempt):
        state = self.record
        if state.get("active_item") is not None:
            raise ValueError("another Campaign batch is active")
        running = state["running_batches"]
        entry = next(row for row in running if row["attempt"] == attempt)
        running.remove(entry)
        if not running:
            state.pop("running_batches")
        state.update(active_item=entry["item_index"], active_attempt=attempt,
                     active_started_at=entry["started_at"])
        if "batch_dir" in entry:
            state["active_batch_ref"] = entry["batch_dir"]
        return entry

    def defer(self, *, batch_dir, reason, recovery_code):
        state = self.record
        if state.get("active_item") is None:
            raise ValueError("only an active Campaign batch may await recovery")
        state.setdefault("pending_batches", []).append({
            "attempt": self.active_attempt, "item_index": state["active_item"],
            "batch_dir": str(batch_dir), "started_at": state["active_started_at"],
            "reason": reason, "recovery_code": recovery_code, "recorded_at": _now(),
        })
        state["active_item"] = None
        state.pop("active_attempt", None)
        state.pop("active_batch_ref", None)
        state.pop("active_started_at", None)
        state["status"] = "running"
        state["error"] = reason

    def activate_pending(self, attempt):
        state = self.record
        if state.get("active_item") is not None:
            raise ValueError("another Campaign batch is active")
        entry = next(row for row in state.get("pending_batches", []) if row["attempt"] == attempt)
        state["pending_batches"].remove(entry)
        state.update(active_item=entry["item_index"], active_attempt=entry["attempt"],
                     active_started_at=entry["started_at"], active_batch_ref=entry["batch_dir"], status="running")
        return entry

    def reserve(self, index, *, resuming, held_attempt=None):
        state = self.record
        if not 0 <= index < len(self.items):
            raise ValueError("Campaign item is outside the schedule")
        if state["budget"]["used"]["batches"] >= self.attempt_limit:
            raise ValueError("Campaign batch budget is exhausted")
        if state.get("active_item") is not None and state["active_item"] != index:
            raise ValueError("another Campaign item still owns the reservation")
        if not resuming:
            attempt = self.started_count + 1 if held_attempt is None else held_attempt
            if state.get("active_item") is not None or not 1 <= attempt <= self.attempt_limit:
                raise ValueError("Campaign has no unreserved attempt")
            if self.schedule[attempt - 1] != index:
                raise ValueError("Campaign scheduling order changed")
            if held_attempt is not None:
                state["held_attempts"].remove(attempt)
            state["active_attempt"] = attempt
            state["budget"]["reserved"]["batches"] += 1
        state["active_item"] = index
        if not resuming:
            state["active_started_at"] = _now()
        state["status"] = "running"

    def complete(self, receipt):
        state = self.record
        if state["active_item"] != receipt["item_index"] or state["budget"]["reserved"]["batches"] < 1:
            raise ValueError("Campaign receipt does not own an active reservation")
        state["completed"].append({**deepcopy(receipt), "attempt": self.active_attempt})
        self._settle()

    def fail(self, reason, batch_ref=None):
        state = self.record
        if state["active_item"] is None or state["budget"]["reserved"]["batches"] < 1:
            raise ValueError("Campaign failure has no reserved attempt")
        failure = {
            "item_index": state["active_item"],
            "attempt": self.active_attempt,
            "started_at": state.get("active_started_at"),
            "reason": reason, "recorded_at": _now(),
        }
        if batch_ref is not None:
            failure["batch_ref"] = str(batch_ref)
        state.setdefault("failures", []).append(failure)
        self._settle()

    def _settle(self):
        state = self.record
        state["active_item"] = None
        state.pop("active_attempt", None)
        state.pop("active_batch_ref", None)
        state.pop("active_started_at", None)
        state["budget"]["reserved"]["batches"] -= 1
        state["budget"]["used"]["batches"] += 1
        state.pop("error", None)
        state["status"] = "active"

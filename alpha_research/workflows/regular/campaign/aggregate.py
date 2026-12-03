"""Campaign scheduling and batch budget transitions, without file or platform I/O."""
from copy import deepcopy

from alpha_research.workflows.regular.campaign.contracts import _now


class RegularCampaign:
    def __init__(self, record):
        self.record = deepcopy(record)
        self.items = self.record["items"]
        self.request = self.record["request"]
        self.attempt_limit = self.record["budget"]["limits"]["batches"]
        if type(self.attempt_limit) is not int or self.attempt_limit < 1:
            raise ValueError("Campaign batch limit must be positive")
        used = self.record["budget"]["used"]["batches"]
        reserved = self.record["budget"]["reserved"]["batches"]
        if type(used) is not int or not 0 <= used <= self.attempt_limit:
            raise ValueError("Campaign consumed budget is invalid")
        if type(reserved) is not int or reserved not in (0, 1) or used + reserved > self.attempt_limit:
            raise ValueError("Campaign reservation is invalid")
        by_dataset = {}
        for index, item in enumerate(self.items):
            by_dataset.setdefault(item["dataset_id"], []).append(index)
        limit = self.request["max_batches"]
        self.schedule = (list(range(len(self.items))) if limit is None else [
            indices[round_number % len(indices)]
            for round_number in range(limit) for indices in by_dataset.values()
        ])[:self.attempt_limit]
        if len(self.schedule) != self.attempt_limit:
            raise ValueError("Campaign schedule does not cover its budget")
        self.last_attempt = {self.items[index]["dataset_id"]: attempt
                             for attempt, index in enumerate(self.schedule, start=1)}

    def reserve(self, index, *, resuming):
        state = self.record
        if not 0 <= index < len(self.items):
            raise ValueError("Campaign item is outside the schedule")
        if state["budget"]["used"]["batches"] >= self.attempt_limit:
            raise ValueError("Campaign batch budget is exhausted")
        if state.get("active_item") is not None and state["active_item"] != index:
            raise ValueError("another Campaign item still owns the reservation")
        state["active_item"] = index
        if not resuming:
            state["active_started_at"] = _now()
        state["budget"]["reserved"]["batches"] = 1
        state["status"] = "running"

    def complete(self, receipt):
        state = self.record
        if state["active_item"] != receipt["item_index"] or state["budget"]["reserved"]["batches"] != 1:
            raise ValueError("Campaign receipt does not own an active reservation")
        state["completed"].append(deepcopy(receipt))
        self._settle()

    def fail(self, reason, batch_ref=None):
        state = self.record
        if state["active_item"] is None or state["budget"]["reserved"]["batches"] != 1:
            raise ValueError("Campaign failure has no reserved attempt")
        failure = {
            "item_index": state["active_item"],
            "attempt": state["budget"]["used"]["batches"] + 1,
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
        state.pop("active_started_at", None)
        state["budget"]["reserved"]["batches"] = 0
        state["budget"]["used"]["batches"] += 1
        state.pop("error", None)
        state["status"] = "active"

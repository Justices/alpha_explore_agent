"""Read-only task slot observations from account-owned pending submissions."""
from hashlib import sha256
import json
import re
from threading import Lock

from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.capacity import recorded_submission_location
from alpha_research.state.trusted_evidence import open_trusted_evidence


def _observed_request(path, marker, account):
    """Read the original bytes once. Never expose the request or the recovery URL."""
    unknown = dict(state="unconfirmed", expressions=None, dataset_id=None, kind=None)
    if not account or marker.get("account_namespace") != account:
        return unknown
    try:
        request_path = path.with_suffix("").with_suffix(".request.json")
        with open_trusted_evidence(request_path, label="slot request") as stream:
            raw = stream.read()
        if sha256(raw).hexdigest() != marker.get("request_sha256"):
            return unknown
        request = json.loads(raw)
        label = request["label"]
        variants = request["variants"]
        if (request["case_key"] != path.parents[3].name or request["run_id"] != path.parents[1].name
                or path.name != f"{request['batch_id']}_{label}.post_started.json"
                or not isinstance(variants, list) or not 1 <= len(variants) <= GROUP_SIZE
                or not all(isinstance(v, dict) for v in variants)):
            return unknown
        dataset = request.get("dataset_id")
        if label == "super" and request.get("type") == "SUPER" and len(variants) == 1:
            kind, dataset = "super", None
        elif (isinstance(dataset, str) and re.fullmatch(r"[A-Za-z0-9_-]+", dataset)
              and re.fullmatch(r"production|probe_[1-9][0-9]*", label)):
            kind = "production" if label == "production" else "diagnostic"
        else:
            return unknown
        confirmed = recorded_submission_location(path, marker)
        return dict(state="submitted" if confirmed else "unconfirmed",
                    expressions=len(variants), dataset_id=dataset, kind=kind)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, PlatformError):
        return unknown


class TaskSlotDisplay:
    """Stable logical numbers while a submission is observed. Never grants capacity."""

    def __init__(self):
        self._numbers = {}
        self._lock = Lock()

    def rows(self, task_id, account, pending, occupied_tasks):
        # Keep numbers only for tasks still occupying the account. A peer
        # finishing must not renumber an in-flight group on the next refresh.
        ordered = sorted(pending, key=lambda item: (str(item[1].get("post_started_at")), str(item[0])))
        keys = [(path, str(marker.get("submission_attempt_id"))) for path, marker in ordered]
        with self._lock:
            self._numbers = {k: v for k, v in self._numbers.items() if k[0] == account and k[1] in occupied_tasks}
            previous = self._numbers.get((account, task_id), {})
            current = {key: previous[key] for key in keys if key in previous}
            for key in keys:
                if key not in current:
                    current[key] = next(n for n in range(1, len(keys) + 1) if n not in current.values())
            if current:
                self._numbers[account, task_id] = current
        return [{"number": current[key], **_observed_request(path, marker, account)}
                for key, (path, marker) in zip(keys, ordered)]

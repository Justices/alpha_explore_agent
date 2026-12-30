"""Bind Regular attribution and the next visit to the same immutable case evidence."""

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.simulation.members import verified_readback
from alpha_research.workflows.regular.batch_feedback import attribution_context, case_scope, historical_rows


class RegularFeedback:
    """Only batch references live in memory. Recovery visits the same ordered batch list."""

    def __init__(self, grant, business, objective, *, read_group, read_decision, check_stop):
        self._grant, self._business, self._objective = grant, business, objective
        self._read_group, self._read_decision, self._check_stop = read_group, read_decision, check_stop
        self._previous = {}

    def _request(self, batch, packet, part):
        identity = DecisionIdentity.for_research(self._business, dataset_id=batch["dataset_id"])
        context = attribution_context(batch, packet, part, self._objective)
        return DecisionRequest.create("attribute_results", context, identity=identity)

    def _groups(self, batch):
        for key in batch["groups"]:
            self._check_stop()
            packet = self._read_group(self._grant.research_id, key)
            if packet["group_key"] != key:
                raise TaskStorageError("GROUP_SCOPE_MISMATCH")
            yield verified_readback(packet)

    def requests(self, batch, pending, packets):
        sources = self._groups(batch) if packets is None else packets
        checked = {}
        for packet in sources:
            for part in verified_readback(packet)["parts"]:
                key = part["position_key"]
                if key in checked:
                    raise TaskStorageError("GROUP_MEMBER_MISMATCH")
                checked[key] = (packet, part)
        positions = [part["position_key"] for part in pending]
        if len(set(positions)) != len(positions) or any(
                key not in checked or checked[key][1] != part for key, part in zip(positions, pending, strict=True)):
            raise TaskStorageError("GROUP_MEMBER_MISMATCH")
        requests = []
        for key in positions:
            packet, part = checked[key]
            request = self._request(batch, packet, part)
            if packets is None and self._read_decision:
                # An already settled, unadopted v5 part may have only its original manifest.
                # Only a verified receipt can select that exact input for the ledger replay.
                original = DecisionRequest.create(request.task, {"part": part["manifest"]}, identity=request.identity)
                if self._read_decision(self._grant, batch, original, position=key):
                    request = original
            requests.append((key, request))
        return requests

    def remember(self, batch):
        if batch["status"] == "completed" and batch["groups"] and batch["attribution"] == "complete":
            self._previous[batch["case_id"]] = batch

    def snapshot(self, batch):
        prior = self._previous.get(batch["case_id"])
        scope = case_scope(batch)
        if prior is None:
            return {"scope": scope, "batch_id": None, "observations": [], "settings": None}
        if (case_scope(prior) != scope or prior["research_id"] != self._grant.research_id
                or prior["batch_id"] == batch["batch_id"]
                or prior["attempt_no"] >= batch["attempt_no"]):
            raise TaskStorageError("GROUP_SCOPE_MISMATCH")
        current = {**prior, "launch_id": self._grant.launch_id, "execution_id": self._grant.execution_id}
        rows, settings = [], None
        for packet in self._groups(prior):
            for part in packet["parts"]:
                request = self._request(prior, packet, part)
                context = request.context
                if settings is not None and settings != context["settings"]:
                    raise TaskStorageError("GROUP_SCOPE_MISMATCH")
                settings = context["settings"]
                recorded = (self._read_decision(self._grant, current, request, position=part["position_key"])
                            if self._read_decision else None)
                rows.extend(historical_rows(context, recorded))
        return {"scope": scope, "batch_id": prior["batch_id"], "observations": rows, "settings": settings}

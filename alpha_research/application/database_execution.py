"""One authorized database dispatch. A restart can observe a send but cannot replay it."""

from alpha_research.domain.task_execution import TaskStorageError


class DatabaseExecution:
    def __init__(self, schedule, calls, groups):
        self._schedule = schedule
        self._calls = calls
        self._groups = groups

    def regular(self, grant, *, batch_id, dispatch_id, select_fields, case_key, platform_run_id):
        """Select only after the stored schedule identifies the next exact combination."""
        self._schedule.freeze_scope(grant)
        position = self._schedule.reserve(grant, batch_id=batch_id)
        if not position.get("batch_id") or position.get("status") != "reserved":
            return position
        version, selected = select_fields(dict(position))
        return self._schedule.dispatch(grant, position, dispatch_id=dispatch_id, field_version=version,
                                       fields=selected, case_key=case_key, platform_run_id=platform_run_id)

    def decide(self, grant, batch, request, *, position, invoke):
        return self.decision(grant, batch, request, position=position, invoke=invoke)[0]

    def decision(self, grant, batch, request, *, position, invoke):
        with self._calls.provider_turn(grant, batch, request, position=position) as ticket:
            if ticket["new_reservation"]:
                try:
                    response = invoke(request, ticket["call_id"])
                except Exception:
                    self._calls.confirm_unknown(ticket, reason="provider response unavailable")
                    raise
                self._calls.settle(ticket, response=response)
            saved = self._calls.read(ticket)
        if saved["ticket"]["status"] != "OK":
            raise TaskStorageError("MODEL_RECONCILIATION_REQUIRED")
        if request.task == "attribute_results":
            self._calls.adopt_attribution(ticket)
        return saved["response"]["result"], ticket["call_id"]

    def submit_new(self, grant, batch, *, group_key, settings, variants, branch_id=None, diagnostic=False):
        packet = self._groups.publish(grant, batch, group_key=group_key, settings=settings,
                                      variants=variants, branch_id=branch_id, diagnostic=diagnostic)
        if not packet["new_publication"]:
            return self._groups.read(grant.research_id, group_key)
        prepared = self._groups.prepare(grant, batch, packet)
        charged = self._groups.charge(grant, batch, prepared)
        if not charged["charged_at"] or charged["attempt_id"] is not None:
            return charged
        return self._groups.submit(grant, charged)

    def reconcile(self, research_id, group_key):
        packet = self._groups.reconcile(research_id, group_key)
        if packet["status"] == "READ_BACK" and any(
                member["payload"]["type"] == "REGULAR" and not row["tag_receipt_id"]
                for member, row in zip(packet["group"]["members"], packet["results"], strict=True)):
            return self._groups.verify_tags(research_id, group_key)
        return packet

    def finish_batch(self, grant, batch, *, cursor, report, attribute, invoke):
        """Use the exact immutable attribution parts selected by the database."""
        closed = self._schedule.complete(grant, batch, cursor=cursor, report=report)
        for part in self._schedule.attributions(grant, closed):
            request = attribute(part["manifest"])
            if request.task != "attribute_results":
                raise ValueError("Attribution request required")
            self.decide(grant, closed, request, position=part["position_key"], invoke=invoke)
        return closed

    def finish_scope(self, grant, closed):
        return self._schedule.complete_scope(grant, closed)
